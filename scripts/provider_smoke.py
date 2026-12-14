"""Opt-in provider integration test for Python 3.12. No raw output, audio or credentials on disk."""
import argparse
import asyncio
import base64
import io
import json
import os
import time
import wave
from pathlib import Path
from unittest.mock import patch

import httpx


async def run(path):
    if not os.environ.get("GEMINI_API_KEY"):
        raise SystemExit("Missing GEMINI_API_KEY")
    from parth.app import app, _kb
    from parth.engine import LISTEN_DEFAULT
    original = httpx.AsyncClient.send
    records = json.loads(path.read_text()) if path.exists() else []

    async def capped(client, request, **kwargs):
        if request.url.host == "testserver":
            return await original(client, request, **kwargs)
        if request.url.host != "generativelanguage.googleapis.com" or not request.url.path.endswith(":generateContent"):
            raise RuntimeError("Unexpected destination")
        model = request.url.path.split("/")[-1].split(":")[0]
        tts = "tts" in model
        if (len(records) >= 12 or (tts and any(r["tts"] for r in records))
                or (not tts and sum(not r["tts"] for r in records) >= 11)):
            raise httpx.ConnectError("Test limit reached", request=request)
        row = {"model":model, "tts":tts, "status":"attempted"}
        records.append(row)
        path.write_text(json.dumps(records, indent=2))
        start = time.monotonic()
        try:
            response = await original(client, request, **kwargs)
            row["status"] = response.status_code
            if response.is_success:
                body = response.json()
                usage = body.get("usageMetadata", {})
                row["usage"] = {k:v for k,v in usage.items() if type(v) is int}
                row["finish"] = [c.get("finishReason") for c in body.get("candidates", [])]
            return response
        except httpx.HTTPError as exc:
            row["status"] = type(exc).__name__
            raise
        finally:
            row["ms"] = round(1000*(time.monotonic()-start))
            path.write_text(json.dumps(records, indent=2))
            print(model, row["status"], row.get("finish"), row["ms"], flush=True)

    report = {}
    async with app.router.lifespan_context(app), httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://testserver") as c:
        with patch.object(httpx.AsyncClient, "send", capped):
            for mode,q in [("guide","I worry about my exam results even after studying hard. What can I do?"),
                           ("listen","I rehearsed my presentation all week but I still feel nervous.")]:
                start = time.monotonic()
                res = await c.post("/api/ask",json={"question":q,"lang":"en","mode":mode})
                res.raise_for_status()
                body = res.json()
                cards = body["verses"]
                report[mode] = {"kind":body["kind"],"ms":round((time.monotonic()-start)*1000),
                                "refs":[v["id"] for v in cards], "source_match":all(
                    _kb.get(v["id"]).translation==v["translation"] and _kb.get(v["id"]).sanskrit==v["sanskrit"]
                    and _kb.get(v["id"]).speaker==v["speaker"] for v in cards)}
                if mode=="listen":
                    report[mode]["generated"] = body["opening"] != LISTEN_DEFAULT["en"]
                print(mode,report[mode],flush=True)
            if body["speech"]:
                import audioop
                start = time.monotonic()
                audio = await c.post("/api/speak",json={**body["speech"][0],"lang":"en"})
                report["speech"]={"status":audio.status_code,"ms":round((time.monotonic()-start)*1000)}
                if audio.status_code==200:
                    from parth.speech import wav
                    with wave.open(io.BytesIO(audio.content)) as src:
                        pcm,_ = audioop.ratecv(src.readframes(src.getnframes()),2,1,src.getframerate(),16000,None)
                    report["speech"]["duration_s"]=round(len(pcm)/32000,2)
                    data=base64.b64encode(wav(pcm[:32*32000],16000)).decode()
                    preview=await c.post("/api/voice",json={"preview":True,"audio":data})
                    text=preview.json().get("transcript","")
                    import re
                    words=lambda s:set(re.findall(r"[a-z]+",s.lower()))
                    ref=words(body["speech"][0]["text"])
                    report["speech"]["word_set_recall"]=round(len(ref & words(text))/max(1,len(ref)),3)
    report["requests"]=len(records)
    print(json.dumps(report,indent=2))
    path.with_suffix(".summary.json").write_text(json.dumps(report,indent=2))
    return report


if __name__=="__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("--ledger",type=Path,required=True)
    parser.add_argument("--allow-generation",action="store_true",required=True)
    args=parser.parse_args()
    report=asyncio.run(run(args.ledger))
    if not (report["guide"]["kind"]=="answer" and report["guide"]["refs"] and report["guide"]["source_match"]
            and report["listen"]["kind"]=="listen" and report["listen"]["generated"]
            and report.get("speech",{}).get("word_set_recall",0)>=0.7):
        raise SystemExit("Incomplete provider smoke. Review aggregate report.")
