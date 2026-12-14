"""Private pilot audio bridge. Binary 16 kHz mono in, 24 kHz mono out. No session storage."""
import asyncio
import base64
import json
import logging
import os
import re
import secrets
import time
from collections import OrderedDict

from fastapi import Request, WebSocket, WebSocketDisconnect
from fastapi.responses import JSONResponse
from websockets.asyncio.client import connect

from .guard import DailyBudget, RateLimiter
from .lang import detect
from .live import FIND_VERSES
from .safety import triage

log = logging.getLogger("parth.talk")
URL = "wss://generativelanguage.googleapis.com/ws/google.ai.generativelanguage.v1beta.GenerativeService.BidiGenerateContent"
MODEL = os.getenv("PARTH_TALK_MODEL", "gemini-3.1-flash-live-preview")
SECONDS = 300
LANG = {"en":"English","hi":"Hindi","hinglish":"Hinglish","auto":"the language the person speaks (English, Hindi or Hinglish)"}
RULES = """You are Parth, a compassionate AI listener, never a deity, therapist or human.
Listen first. Respond in LANGUAGE. Acknowledge a specific detail, then offer one thought or ask one gentle question.
Keep replies to one or two sentences. Respect interruptions and immediately follow the new direction.
Avoid dependency, diagnosis, pressure, unsafe confrontation, or medical, financial or legal advice.
For someone in danger, pause guidance and urge immediate human help. Never spiritualize harm.
Ordinary conversation needs no religious references. Before discussing any Gita teaching or verse,
call find_verses using just the reference like BG 2.47 if given, otherwise an English paraphrase. Use only a relevant returned passage.
If none fits, say so. Never invent, recite or quote scripture. Paraphrase briefly and refer to
the source card for exact text. For detailed explanations suggest Explore the Gita."""
def setup(language):
    return {"setup":{"model":"models/"+MODEL,
        "generationConfig":{"responseModalities":["AUDIO"],"speechConfig":{"voiceConfig":{
            "prebuiltVoiceConfig":{"voiceName":"Charon"}}}},
        "systemInstruction":{"parts":[{"text":RULES.replace("LANGUAGE",LANG[language])}]},
        "tools":[{"functionDeclarations":[dict(FIND_VERSES, description="Find related passages by reference or topic for paraphrasing only.")]}],
        "realtimeInputConfig":{"activityHandling":"START_OF_ACTIVITY_INTERRUPTS",
                               "automaticActivityDetection":{"disabled":False,"silenceDurationMs":650}},
        "inputAudioTranscription":{},"outputAudioTranscription":{}}}


REFERENCE = re.compile(
    r"(?:(?:bhagavad\s+gita|gita|bg|गीता)\s*)?(?:(?:chapter|अध्याय|adhyay)\s*)?"
    r"(\d{1,2})\s*(?:[.:]|,?\s*(?:verse|shloka?|श्लोक))\s*(\d{1,3})[?.!]?", re.I)


def exact(kb, query):
    match = REFERENCE.fullmatch(query.strip())
    if not match:
        return None
    return kb.get(f"{int(match[1])}.{int(match[2])}")


def sources(engine, query):
    if REFERENCE.fullmatch(query.strip()):
        v = exact(engine.kb, query)
        if not v or not v.answerable:
            return []
        return [dict(id=v.id, ref=v.ref, speaker=v.speaker, listener=v.addressed_to,
                     sanskrit=v.sanskrit, translation=v.translation)]
    candidates,_ = engine.retriever.search(query[:400],k=3)
    return [dict(id=c.verse.id, ref=c.verse.ref, speaker=c.verse.speaker, listener=c.verse.addressed_to,
                 sanskrit=c.verse.sanskrit, translation=c.verse.translation)
            for c in candidates if c.verse.answerable]


async def bridge(client, remote, engine):
    async def input_audio():
        start = time.monotonic()
        total = 0
        while True:
            pcm = await client.receive_bytes()
            total += len(pcm)
            if not pcm or len(pcm)>8192 or len(pcm)%2 or total> (time.monotonic()-start+3)*33000:
                return
            await remote.send(json.dumps({"realtimeInput":{"audio":{
                "mimeType":"audio/pcm;rate=16000","data":base64.b64encode(pcm).decode()}}}))

    async def output_audio():
        heard = ""
        searches = 0
        async for raw in remote:
            msg = json.loads(raw)
            body = msg.get("serverContent",{})
            if body.get("interrupted"):
                await client.send_json({"event":"interrupt"})
            text = body.get("inputTranscription",{}).get("text","")
            if text:
                heard = (heard+text)[-2000:]
                risk = triage(heard, detect(heard))
                if risk.kind != "ok":
                    await client.send_json({"event":"urgent","text":risk.message})
                    return
                await client.send_json({"event":"heard","text":text})
            calls = msg.get("toolCall",{}).get("functionCalls",[])
            if calls:
                responses=[]
                for call in calls:
                    searches += 1
                    if searches>25:
                        return
                    q = call.get("args",{}).get("query","")
                    hits = sources(engine,q) if call["name"]=="find_verses" and isinstance(q,str) else []
                    responses.append({"id":call["id"],"name":call["name"],"response":{
                        "verses":[{k:v for k,v in hit.items() if k!="sanskrit"} for hit in hits]}})
                    if hits:
                        await client.send_json({"event":"sources","items":hits})
                await remote.send(json.dumps({"toolResponse":{"functionResponses":responses}}))
            if not body.get("interrupted"):
                for part in body.get("modelTurn",{}).get("parts",[]):
                    audio = part.get("inlineData",{})
                    if audio.get("mimeType","").startswith("audio/pcm"):
                        await client.send_bytes(base64.b64decode(audio["data"],validate=True))
                words = body.get("outputTranscription",{}).get("text")
                if words:
                    await client.send_json({"event":"said","text":words})
            if body.get("turnComplete"):
                heard = ""
                await client.send_json({"event":"turn"})
            if "goAway" in msg:
                return

    tasks=[asyncio.create_task(input_audio()), asyncio.create_task(output_audio())]
    try:
        done,_ = await asyncio.wait(tasks,return_when=asyncio.FIRST_COMPLETED)
        for job in done:
            job.result()
    finally:
        for job in tasks:
            job.cancel()
        await asyncio.gather(*tasks,return_exceptions=True)


async def session(client, key, engine, language):
    async with connect(URL,additional_headers={"x-goog-api-key":key},open_timeout=12,
                       close_timeout=2,compression=None,max_size=2**21) as remote:
        await remote.send(json.dumps(setup(language)))
        msg=json.loads(await asyncio.wait_for(remote.recv(),12))
        if "setupComplete" not in msg:
            raise RuntimeError("Live setup unavailable")
        await client.send_json({"event":"ready","seconds":SECONDS})
        await bridge(client,remote,engine)


def install(app, provider, engine):
    tickets=OrderedDict()
    limiter=RateLimiter(per_minute=4)
    budget=DailyBudget(int(os.getenv("PARTH_TALK_SESSIONS","8")),name="talk")
    slots=asyncio.Semaphore(2)

    @app.post("/api/talk/start")
    async def ticket(request:Request):
        if not provider.available or os.getenv("PARTH_ENABLE_TALK","1")!="1":
            return JSONResponse({"error":"offline"},503)
        if not limiter.allow(request.client.host if request.client else "?"):
            return JSONResponse({"error":"wait"},429)
        key=secrets.token_urlsafe(32)
        tickets[key]=time.monotonic()+25
        while len(tickets)>32:
            tickets.popitem(last=False)
        return {"ticket":key}

    @app.websocket("/talk")
    async def talk(ws:WebSocket):
        host=ws.headers.get("host")
        if not host or ws.headers.get("origin") not in ("https://"+host,"http://"+host):
            await ws.close(code=1008)
            return
        await ws.accept()
        try:
            hello=await asyncio.wait_for(ws.receive_json(),5)
            if not isinstance(hello,dict) or tickets.pop(str(hello.get("ticket","")),0)<=time.monotonic():
                await ws.close(code=1008)
                return
            lang=hello.get("lang","auto")
            if lang not in LANG or slots.locked() or not budget.take():
                await ws.send_json({"event":"unavailable"})
                return
            async with slots:
                await asyncio.wait_for(session(ws,provider.key,engine,lang),SECONDS)
        except WebSocketDisconnect:
            pass
        except Exception as exc:
            log.warning("Talk closed (%s)",type(exc).__name__)
        finally:
            try:
                await ws.close()
            except (WebSocketDisconnect,RuntimeError):
                pass
