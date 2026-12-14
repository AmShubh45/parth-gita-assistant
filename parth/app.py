"""HTTP API and the web page.

GET  /                 the Gita Sarathi web app
POST /api/ask          {"question": "..."} -> grounded answer (JSON), with the pieces to speak it
POST /api/voice        {"audio": base64 WAV, "history": [...]} -> transcript + grounded answer, to be spoken
POST /api/speak        {"text", "lang", "sig"} -> WAV of a piece of an answer this server wrote (204: use the browser voice)
POST /api/live/token   ephemeral, config-locked token for a real-time Gemini Live session (beta)
GET  /api/recite       every verse with its signed recitation piece, for the YouTube live stream
                       (the stream's laptop sends X-Live-Token: it gets its own AI and TTS budgets)
GET  /api/verses?q=    verified verses for the voice model's find_verses tool (and the page's cards)
POST /api/triage       {"text": "..."} -> crisis check on what the person said
POST /api/live/event   voice-session milestones from the page, logged (no audio, no transcripts)
POST /api/feedback     {"question", "verse", "helpful"} -> only boolean logged
GET  /api/verse/x.y    one verse
GET  /healthz (liveness), /readyz (deployment readiness)
"""
from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager

import httpx
import io
import sqlite3
import time
import wave
import struct
from collections import OrderedDict
import base64
import hmac
import json
import logging
import os
from pathlib import Path
from typing import Literal, Annotated
from uuid import UUID

from fastapi import FastAPI, HTTPException, Request, Query
from fastapi.exceptions import RequestValidationError
from starlette.datastructures import MutableHeaders, Headers
from fastapi.responses import FileResponse, JSONResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field, ConfigDict, StringConstraints

from .engine import Answer, Engine, risk_answer
from .pilot_access import PilotAccess
from .metrics import MetricsMiddleware, record
from .guard import AnswerCache, DailyBudget, RateLimiter
from . import live, speech
from .kb import SPEAKER_HI, KnowledgeBase
from .lang import detect
from .llm import Gemini, LLMError
from .safety import triage

logging.basicConfig(level=os.environ.get("LOG_LEVEL", "INFO"))
log = logging.getLogger("parth")
STATIC = Path(__file__).resolve().parent / "static"

CLASSIC = os.environ.get("PARTH_ENABLE_CLASSIC", "1") == "1"
REQUIRE_AI = os.environ.get("PARTH_REQUIRE_AI", "0") == "1"
ANSWER_TIMEOUT = int(os.environ.get("PARTH_ANSWER_TIMEOUT", "60"))
MAX_INFLIGHT = int(os.environ.get("PARTH_MAX_INFLIGHT", "16"))
if min(ANSWER_TIMEOUT, MAX_INFLIGHT) <= 0:
    raise ValueError("Timeout and request capacity must be positive")


class PilotStatic(StaticFiles):
    async def get_response(self, path, scope):
        # Serve HTML through its dedicated routes with the intended content security policy.
        if path.lower().endswith(".html"):
            return Response(status_code=404)
        return await super().get_response(path, scope)


class ApiBoundary:
    """Limit request bytes before FastAPI parses them, including transfer-encoded input."""
    def __init__(self, app):
        self.app = app
        self.inflight = 0

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        path = scope["path"]
        api = path.startswith("/api/")
        sensitive = api or path in ("/healthz", "/readyz")
        async def secured(message):
            if message["type"] == "http.response.start":
                headers = MutableHeaders(scope=message)
                headers["X-Content-Type-Options"] = "nosniff"
                headers["Referrer-Policy"] = "no-referrer"
                headers["X-Frame-Options"] = "DENY"
                if sensitive:
                    headers["Cache-Control"] = "no-store"
                if message["status"] == 429:
                    headers.setdefault("Retry-After", "60")
            await send(message)

        async def reject(code, reason):
            await JSONResponse({"error": reason}, status_code=code)(scope, receive, secured)

        if not CLASSIC and (path == "/classic" or path.startswith("/api/live/") or
                            path in ("/api/recite", "/api/feedback", "/api/verses")):
            return await reject(404, "unavailable")
        if not api:
            return await self.app(scope, receive, secured)
        if self.inflight >= MAX_INFLIGHT:
            return await reject(503, "busy")
        self.inflight += 1
        try:
            headers = Headers(scope=scope)
            if headers.get("sec-fetch-site") == "cross-site":
                return await reject(403, "cross_site")
            if scope["method"] != "POST":
                return await self.app(scope, receive, secured)
            limit = 1_600_000 if path == "/api/voice" else 64_000
            if headers.get("content-encoding", "identity") != "identity":
                return await reject(415, "unsupported_encoding")
            size = headers.get("content-length")
            if size and (not size.isdecimal() or len(size) > 10 or int(size) > limit):
                return await reject(413, "body_too_large")
            body = bytearray()
            deadline = time.monotonic() + 15
            while True:
                try:
                    msg = await asyncio.wait_for(receive(), deadline - time.monotonic())
                except asyncio.TimeoutError:
                    return await reject(408, "upload_timeout")
                if msg["type"] == "http.disconnect":
                    return
                chunk = msg.get("body", b"")
                if len(body) + len(chunk) > limit:
                    return await reject(413, "body_too_large")
                body.extend(chunk)
                if not msg.get("more_body"):
                    break
            delivered = False
            async def replay():
                nonlocal delivered
                if delivered:
                    return await receive()
                delivered = True
                return {"type": "http.request", "body": bytes(body), "more_body": False}

            await self.app(scope, replay, secured)
        finally:
            self.inflight -= 1


class AttemptLimit:
    """One process per free instance. Count provider attempts including retries and speech."""
    def __init__(self):
        self.remaining = int(os.environ.get("PARTH_PROVIDER_ATTEMPTS", "-1"))
        self.used = 0

    async def reserve(self, request):
        if self.remaining == 0:
            raise httpx.RequestError("Pilot provider allowance exhausted", request=request)
        if self.remaining > 0:
            self.remaining -= 1
        self.used += 1


@asynccontextmanager
async def lifespan(app):
    # One pool per worker. No app user headers or cookies are copied to the provider.
    limits = httpx.Limits(max_connections=MAX_INFLIGHT, max_keepalive_connections=MAX_INFLIGHT, keepalive_expiry=40)
    app.state.attempts = AttemptLimit()
    async with httpx.AsyncClient(limits=limits, event_hooks={"request":[app.state.attempts.reserve]}) as client:
        _gemini.client = speaker.client = live_speaker.client = client
        try:
            yield
        finally:
            _gemini.client = speaker.client = live_speaker.client = None


app = FastAPI(lifespan=lifespan, title="Parth", version="2.1", docs_url=None, redoc_url=None, openapi_url=None)
app.add_middleware(ApiBoundary)
app.add_middleware(MetricsMiddleware)
app.add_middleware(PilotAccess)
app.mount("/static", PilotStatic(directory=STATIC), name="static")


@app.exception_handler(RequestValidationError)
async def invalid_input(request: Request, exc: RequestValidationError):
    # Pydantic's default includes raw input, including transcripts and malformed audio.
    return JSONResponse({"error": "invalid_input"}, status_code=422)


_kb = KnowledgeBase.load()
_gemini = Gemini(pilot=not CLASSIC)
engine = Engine(_kb, _gemini if _gemini.available else None)
from . import talk
talk.install(app, _gemini, engine)
budget, limiter, cache = DailyBudget(name="ai"), RateLimiter(), AnswerCache()
voice_budget = DailyBudget(int(os.environ.get("PARTH_DAILY_VOICE_LIMIT", "100")), name="voice")
voice_limiter = RateLimiter(per_minute=3)
event_limiter = RateLimiter(per_minute=60)
speaker = speech.Speaker(_gemini.key, cache_size=0)
turn_limiter = RateLimiter(per_minute=6)     # spoken questions per visitor per minute
speak_limiter = RateLimiter(per_minute=40)   # spoken answer pieces per visitor per minute
MAX_WAV = 1_100_000                           # about 34 s of 16 kHz mono 16-bit audio
# The YouTube live stream (live/ on the streaming laptop) identifies itself with this shared secret and gets
# separate budgets, so the stream never uses up website visitors' answers or voice, and vice versa.
LIVE_TOKEN = os.environ.get("PARTH_LIVE_TOKEN", "").strip()
live_budget = DailyBudget(int(os.environ.get("PARTH_LIVE_AI_LIMIT", "100")), name="live_ai")
live_speaker = speech.Speaker(_gemini.key, daily_limit=int(os.environ.get("PARTH_LIVE_TTS_LIMIT", "300")),
                              budget_name="live_tts", cache_size=0)
live_limiter = RateLimiter(per_minute=60)

RATE_MSG = {
    "en": "You're asking very quickly. Please wait a minute and try again.",
    "hi": "आप बहुत जल्दी-जल्दी पूछ रहे हैं। कृपया एक मिनट बाद फिर कोशिश करें।",
    "hinglish": "Aap bahut jaldi-jaldi pooch rahe hain. Please ek minute baad phir try kariye.",
}


class Input(BaseModel):
    model_config = ConfigDict(extra="forbid")


HistoryItem = Annotated[str, StringConstraints(max_length=2000)]


class Ask(Input):
    mode: Literal["classic", "listen", "guide"] = "classic"
    question: Annotated[str, StringConstraints(strip_whitespace=True, min_length=2, max_length=2000)]
    history: list[HistoryItem] = Field(default_factory=list, max_length=6)  # earlier questions, for follow-ups
    lang: str | None = Field(default=None, pattern="^(hi|hinglish|en)$")  # answer language; None: the question's own


class Voice(Input):
    reply_mode: Literal["guide", "listen"] | None = None
    preview: bool = False
    audio: str = Field(min_length=100, max_length=1_500_000)  # base64 WAV
    history: list[HistoryItem] = Field(default_factory=list, max_length=6)
    lang: str | None = Field(default=None, pattern="^(hi|hinglish|en)$")


class Speak(Input):
    text: str = Field(min_length=1, max_length=2500)
    lang: str = Field(pattern="^(en|hi|hinglish)$")
    sig: str = Field(max_length=64)


class Triage(Input):
    text: str = Field(max_length=4000)


LIVE_EVENTS = {"token_ok", "token_error", "start_error", "mic_denied", "setup_complete", "first_audio_sent",
               "first_server_content", "tool_call", "no_mic_level", "go_away", "closed", "turn_summary", "unknown_keys",
               "user_interrupt", "echo_ignored", "voice_error", "tts_fallback"}


class LiveEvent(Input):
    sid: str = Field(max_length=40)
    event: str = Field(max_length=40)
    detail: str = Field(default="", max_length=300)


class Feedback(Input):
    question: str = Field(max_length=2000)
    verse: str = Field(max_length=20)
    helpful: bool


def _client(request: Request) -> str:
    # Let Uvicorn validate forwarded addresses against its trusted peer list.
    return request.client.host if request.client else "?"


def _broadcaster(request: Request) -> bool:
    got = request.headers.get("x-live-token", "")
    return CLASSIC and bool(LIVE_TOKEN) and hmac.compare_digest(got.encode(), LIVE_TOKEN.encode())


def _history(items: list[str]) -> list[str]:
    return [h.strip()[:300] for h in items if h and h.strip()][-2:]


def _sign_key() -> str:
    return _gemini.key or "no-key"


def _cache_key(question: str, lang: str | None) -> str:
    return f"{lang} {question}" if lang else question


def _public(ans) -> dict:
    """An answer as the page receives it: no internal trace, plus the pieces to speak it aloud.
    A fallback says briefly why (shown only in the page's debug log)."""
    if ans.kind in {"answer", "fallback", "no_match", "listen", "off_topic", "crisis", "harm_others", "danger"}:
        record("answer." + ans.kind)
    out = ans.to_dict()
    out.pop("trace", None)
    if ans.kind == "fallback":
        out["why"] = "verified_verses_only"
    out["speech"] = speech.speech_items(out, _sign_key())
    return out


def _pilot_reply(ans: Answer) -> dict:
    out = _public(ans)
    out.pop("why", None)
    if ans.kind in ("crisis", "danger", "harm_others"):
        out["speech"] = []
        return out
    if ans.kind == "fallback":
        out["opening"] = {
            "en": "A verse to explore",
            "hi": "चिंतन के लिए एक श्लोक",
            "hinglish": "Vichaar ke liye ek shlok",
        }[ans.lang]
    reflections = {
        "2.47": "Which part of the work is yours to do today, even if you can’t control the result?",
        "2.48": "What would it look like to give this your full attention, whether you succeed or fail?",
        "2.62": "What expectation were you holding on to when the anger started?",
        "2.63": "Before you respond, what might become clearer if you take a moment to pause?",
        "6.35": "What small practice could you return to when your attention wanders?",
        "3.35": "What is one responsibility that feels true to your own path?"
    }
    if ans.lang == "en" and ans.kind == "fallback" and ans.verses:
        reflection = reflections.get(ans.verses[0].ref)
        if reflection:
            out["opening"] = reflection
            out["note"] = "Verse reflection · Personalised guidance unavailable"
            out["reflection"] = True
    script = out["opening"] if out.get("reflection") else speech.script(out)
    if ans.kind == "answer" and ans.verses:
        # Don't announce chapter numbers or make interpretations sound like direct quotations.
        card = ans.verses[0]
        script = " ".join(t for t in (ans.opening, card.meaning, card.application) if t)
    if 0 < len(script) <= 2500:
        out["speech"] = [{"text": script, "sig": speech.sign(_sign_key(), ans.lang, script)}]
    for card in out["verses"]:
        card["recite"] = {"text": card["sanskrit"], "sig": speech.sign(_sign_key(), "hi", card["sanskrit"])}
    return out


@app.get("/")
def home() -> FileResponse:
    return FileResponse(STATIC / "pilot.html", headers={
        "Cache-Control": "no-store",
        "Content-Security-Policy": "default-src 'self'; media-src 'self' blob:; frame-ancestors 'none'; base-uri 'none'",
        "Permissions-Policy": "microphone=(self), camera=(), geolocation=()",
    })


@app.get("/classic")
def classic() -> FileResponse:
    return FileResponse(STATIC / "index.html", headers={"Cache-Control": "no-cache"})


@app.get("/api/pilot/usage")
def pilot_usage():
    if not os.getenv("PARTH_PILOT_PASSWORD") or not hasattr(app.state,"attempts"):
        raise HTTPException(404)
    return {"attempts":app.state.attempts.used,"remaining":app.state.attempts.remaining}


@app.get("/healthz")
def healthz() -> dict:
    status = {"ok": True, "answerable_verses": len(_kb.answerable), "model": bool(engine.llm)}
    if CLASSIC:
        try:
            status.update({"ai_answers_today": budget.used, "ai_daily_limit": budget.limit,
                           "tts_today": speaker.used, "live_stream": {"enabled": bool(LIVE_TOKEN),
                           "ai_today": live_budget.used, "tts_today": live_speaker.used}})
        except sqlite3.Error:
            status["budget_unavailable"] = True
    return status


@app.get("/readyz")
def ready():
    assets = ("pilot.html", "pilot.css", "pilot.js", "audio.js", "landscape.js", "capture.worklet.js", "talk.js")
    available = len(_kb.answerable) >= 480 and all((STATIC / name).is_file() for name in assets)
    try:
        _ = budget.used
    except sqlite3.Error:
        available = False
    ok = available and (not REQUIRE_AI or _gemini.available)
    return JSONResponse({"ready": ok, "model_configured": _gemini.available}, status_code=200 if ok else 503)


def _valid_audio(audio: bytes) -> bool:
    if not 8044 <= len(audio) <= MAX_WAV or int.from_bytes(audio[4:8], "little") != len(audio) - 8:
        return False
    try:
        with wave.open(io.BytesIO(audio), "rb") as src:
            frames = src.getnframes()
            return (src.getnchannels() == 1 and src.getframerate() == 16000 and src.getsampwidth() == 2
                    and src.getcomptype() == "NONE" and 4000 <= frames <= 34 * 16000
                    and len(src.readframes(frames)) == 2 * frames)
    except (wave.Error, EOFError, ValueError, struct.error, RuntimeError):
        return False


async def _bounded_answer(question: str, *, use_model: bool, **kwargs) -> Answer:
    try:
        return await asyncio.wait_for(engine.answer(question, use_model=use_model, **kwargs), ANSWER_TIMEOUT)
    except (asyncio.TimeoutError, LLMError):
        log.warning("Answer provider unavailable, serving local response")
        return await engine.answer(question, use_model=False, **kwargs)


_fallbacks: OrderedDict[str, tuple[int, float]] = OrderedDict()


@app.post("/api/ask")
async def ask(body: Ask, request: Request):
    lang = body.lang or detect(body.question)
    safety = triage(body.question, lang)
    if safety.kind != "ok":
        urgent = Answer(safety.kind, lang, safety.message)
        return _public(urgent) if CLASSIC and body.mode == "classic" else _pilot_reply(urgent)
    if not CLASSIC and body.mode == "classic":
        return JSONResponse({"error": "choose_listen_or_guide"}, status_code=422)
    live = _broadcaster(request) and body.mode == "classic"
    if not (live_limiter.allow("live") if live else limiter.allow(_client(request))):
        return JSONResponse({"kind": "rate_limited", "lang": lang,
                             "opening": RATE_MSG[lang], "verses": []}, status_code=429)
    if body.mode == "guide" and talk.REFERENCE.fullmatch(body.question.strip()):
        v = talk.exact(_kb, body.question)
        if not v:
            return _pilot_reply(Answer("no_match", lang, "Verse not found. Check the chapter and verse number."))
        card = engine._card(v)
        card.context = engine._auto_context(v, lang)
        return _pilot_reply(Answer("reference", lang, v.id, verses=[card],
                            note="" if v.answerable else "Translation under review. Showing the original text only."))
    history = _history(body.history)
    cached = None if history or not live else cache.get(_cache_key(body.question, body.lang))
    if cached:
        return cached
    use_model = bool(engine.llm) and (live_budget if live else budget).take()
    ans = await _bounded_answer(body.question, use_model=use_model, history=history, lang=body.lang, mode=body.mode)
    if body.mode == "guide" and ans.kind == "fallback":
        ans.verses = ans.verses[:1]
    if body.mode != "classic":
        return _pilot_reply(ans)
    out = _public(ans)
    if live and ans.kind == "answer" and not history:
        cache.put(_cache_key(body.question, body.lang), out)
    return out


@app.post("/api/voice")
async def voice(body: Voice, request: Request):
    """A spoken question: one model call transcribes and understands it, then the same grounded
    engine as typed questions answers it. The page speaks the answer with /api/speak."""
    if not body.preview and (not CLASSIC or body.reply_mode):
        return JSONResponse({"error": "preview_required"}, status_code=422)
    if not engine.llm:
        return JSONResponse({"error": "voice_unavailable"}, status_code=503)
    if not turn_limiter.allow(_client(request)):
        return JSONResponse({"error": "rate_limited"}, status_code=429)
    try:
        audio = base64.b64decode(body.audio, validate=True)
    except ValueError:
        return JSONResponse({"error": "bad_audio"}, status_code=400)
    if not _valid_audio(audio):
        return JSONResponse({"error": "bad_audio"}, status_code=400)
    if not budget.take():
        return JSONResponse({"error": "daily_limit"}, status_code=429)
    history = _history(body.history)
    try:
        u = await asyncio.wait_for(engine.understand_audio(audio, history), timeout=25)
        if not isinstance(u, dict) or not isinstance(u.get("transcript"), str):
            raise LLMError("Invalid transcript response")
    except (LLMError, asyncio.TimeoutError) as exc:
        log.warning("voice transcription failed: %s", type(exc).__name__)
        return JSONResponse({"error": "transcribe_failed"}, status_code=502)
    transcript = (u.get("transcript") or "").strip()[:2000]
    if len(transcript) < 2:
        return {"transcript": "", "error": "no_speech"}

    if body.preview:
        lang = body.lang or detect(transcript)
        check = triage(transcript, lang)
        risk = risk_answer(u, lang) if check.kind == "ok" else Answer(check.kind, lang, check.message)
        if body.reply_mode and not risk:
            # Explicit one-turn mode. The audio classifier already assessed this exact message.
            if not limiter.allow(_client(request)):
                return JSONResponse({"error": "rate_limited"}, status_code=429)
            ans = await _bounded_answer(transcript, use_model=budget.take(), understanding=u,
                                        history=history, lang=lang, mode=body.reply_mode)
            ans.verses = ans.verses[:1]
            return {"transcript": transcript, "answer": _pilot_reply(ans)}
        return JSONResponse({"transcript": transcript, "urgent": _pilot_reply(risk) if risk else None},
                            headers={"Cache-Control": "no-store"})

    async def lines():
        yield json.dumps({"transcript": transcript}, ensure_ascii=False) + "\n"
        ans = await _bounded_answer(transcript, use_model=True, understanding=u, history=history, lang=body.lang)
        out = _public(ans)
        yield json.dumps({"answer": out}, ensure_ascii=False) + "\n"

    return StreamingResponse(lines(), media_type="application/x-ndjson", headers={"Cache-Control": "no-store"})


@app.post("/api/speak")
async def speak(body: Speak, request: Request):
    if not body.sig.isascii() or not hmac.compare_digest(body.sig, speech.sign(_sign_key(), body.lang, body.text)):
        return JSONResponse({"error": "unknown_text"}, status_code=403)
    live = _broadcaster(request)
    if not (live_limiter.allow("live-speak") if live else speak_limiter.allow(_client(request))):
        return JSONResponse({"error": "rate_limited"}, status_code=429)
    try:
        audio = await asyncio.wait_for((live_speaker if live else speaker).speak(body.text, body.lang), 35)
    except asyncio.TimeoutError:
        audio = None
    if not audio:
        return Response(status_code=204)  # the page reads it with the browser's own voice
    return Response(audio, media_type="audio/wav", headers={"Cache-Control": "no-store"})


@app.post("/api/live/token")
async def live_token(request: Request, attempt: int = Query(default=0, ge=0, lt=len(live.LIVE_MODELS))):
    if not _gemini.available:
        return JSONResponse({"error": "voice_unavailable"}, status_code=503)
    if not voice_limiter.allow(_client(request)):
        return JSONResponse({"error": "rate_limited"}, status_code=429)
    client = _client(request)
    if attempt == 0:
        if not voice_budget.take():
            return JSONResponse({"error": "daily_limit"}, status_code=429)
    else:
        ticket = _fallbacks.pop(client, None)
        if not ticket or ticket[0] != attempt or ticket[1] <= time.monotonic():
            return JSONResponse({"error": "start_new_session"}, status_code=429)
    # Each counted session permits one ordered attempt per fallback model.
    if attempt + 1 < len(live.LIVE_MODELS):
        _fallbacks[client] = (attempt + 1, time.monotonic() + 60)
        _fallbacks.move_to_end(client)
        while len(_fallbacks) > 1000:
            _fallbacks.popitem(last=False)
    model = live.LIVE_MODELS[attempt]
    try:
        token = await asyncio.wait_for(asyncio.to_thread(live.mint_token, _gemini.key, model), 15)
    except Exception as exc:  # the SDK raises several error types; the page falls back to typing
        log.warning("live token failed for %s: %s", model, type(exc).__name__)
        return JSONResponse({"error": "token_failed"}, status_code=502)
    return {"token": token, "model": model, "ws_url": live.WS_URL, "session_minutes": live.SESSION_MINUTES,
            "more_models": attempt + 1 < len(live.LIVE_MODELS)}


@app.get("/api/recite")
def recite() -> dict:
    """Every verse in order with what the live stream shows and says. No model call; speaking it still goes
    through /api/speak and its budgets."""
    out = []
    for v in sorted(_kb.verses.values(), key=lambda x: (x.chapter, int(x.ref.split(".")[1]))):
        ch = _kb.chapters[v.chapter]
        text = speech.recitation(v, ch["name_en"])
        out.append({"id": v.id, "ref": v.ref, "chapter": v.chapter, "verse": int(v.ref.split(".")[1]),
                    "chapter_name": ch["name_en"], "chapter_name_sanskrit": ch["name_sanskrit"],
                    "speaker": v.speaker, "addressed_to": v.addressed_to,
                    "speaker_hindi": SPEAKER_HI.get(v.speaker, v.speaker),
                    "listener_hindi": SPEAKER_HI.get(v.addressed_to, v.addressed_to),
                    "sanskrit": v.sanskrit, "transliteration": v.transliteration, "translation": v.translation or "",
                    "translation_source": "Swami Swarupananda (1909)" if v.translation else "",
                    "speech": [{"text": text, "lang": "en", "sig": speech.sign(_sign_key(), "en", text)}]})
    return {"count": len(out), "verses": out}


@app.get("/api/verses")
def verses(q: str = Query(max_length=500), k: int = Query(default=3, ge=1, le=5)) -> dict:
    """Verified verses for a situation: what the voice model may quote and what the page shows."""
    cands, sits = engine.retriever.search(q[:500], k=max(1, min(k, 5)))
    out = []
    for c in cands:
        card = engine._card(c.verse)
        ch = _kb.chapters[c.verse.chapter]
        out.append({**{f: getattr(card, f) for f in ("id", "ref", "chapter", "chapter_name", "chapter_name_sanskrit",
                                                    "speaker", "addressed_to", "sanskrit", "transliteration",
                                                    "translation", "translation_source")},
                    "chapter_theme": ch["meaning"], "speaker_hindi": SPEAKER_HI.get(card.speaker, card.speaker),
                    "listener_hindi": SPEAKER_HI.get(card.addressed_to, card.addressed_to)})
    return {"verses": out, "situations": sits,
            "note": ("The translation is English. In an English conversation quote it exactly as given. In a Hindi or "
                     "Hinglish conversation do not read the English aloud: explain the verse in simple Hindi in your own "
                     "words, faithful to it, and say the exact translation is on screen. If none fit, say the Gita does "
                     "not address this directly.")}


@app.post("/api/triage")
def check(body: Triage) -> dict:
    lang = detect(body.text)
    t = triage(body.text, lang)
    return {"kind": t.kind, "lang": lang, "message": t.message}


@app.post("/api/live/event")
async def live_event(request: Request):
    """Where a voice session got to, so Render's logs show the exact step a failing session stops at."""
    try:
        ev = LiveEvent.model_validate_json(await request.body())  # sendBeacon posts raw JSON
    except Exception:
        return JSONResponse({"ok": False}, status_code=422)
    if ev.event not in LIVE_EVENTS:
        return JSONResponse({"ok": False}, status_code=422)
    if not event_limiter.allow(_client(request)):
        return JSONResponse({"ok": False}, status_code=429)
    log.info("live_event event=%s", ev.event)
    return {"ok": True}


@app.post("/api/feedback")
def feedback(body: Feedback) -> dict:
    log.info("feedback helpful=%s", body.helpful)
    return {"ok": True}


@app.get("/api/verse/{ref}")
def verse(ref: str) -> dict:
    v = _kb.get(ref)
    if not v:
        raise HTTPException(404, "No such verse")
    return {"id": v.id, "speaker": v.speaker, "addressed_to": v.addressed_to, "sanskrit": v.sanskrit,
            "transliteration": v.transliteration, "translation": v.translation,
            "translation_status": "verified" if v.translation else "under review"}


class PilotEvent(Input):
    event: Literal["completed", "yes", "somewhat", "no", "unsafe", "incorrect", "irrelevant", "audio_error"]
    participant: UUID | None = None
    verse: str | None = Field(default=None, pattern=r"^\d{1,2}\.\d{1,3}$")


@app.post("/api/pilot/event")
async def pilot_event(body: PilotEvent, request: Request):
    if not event_limiter.allow(_client(request)):
        raise HTTPException(429, "Please try again later")
    log.info("pilot event=%s", body.event)
    return {"ok": True}
