"""HTTP boundary, privacy, independent limits and degraded operation. No provider traffic."""
import asyncio
import base64
import logging
from concurrent.futures import ThreadPoolExecutor

import pytest
from fastapi.testclient import TestClient

from parth import app as api, speech
from parth.guard import DailyBudget, RateLimiter


@pytest.fixture()
def client(monkeypatch):
    monkeypatch.setattr(api, "CLASSIC", False)
    monkeypatch.setattr(api, "REQUIRE_AI", False)
    monkeypatch.setattr(api._gemini, "key", "")
    monkeypatch.setattr(api.engine, "llm", None)
    monkeypatch.setattr(api, "budget", DailyBudget(4))
    for attr in ("limiter", "voice_limiter", "event_limiter", "turn_limiter", "speak_limiter"):
        monkeypatch.setattr(api, attr, RateLimiter(10))
    return TestClient(api.app)


def test_production_readiness(client, monkeypatch, tmp_path):
    assert client.get("/readyz").json() == {"ready": True, "model_configured": False}
    monkeypatch.setattr(api, "REQUIRE_AI", True)
    assert client.get("/readyz").status_code == 503
    assert client.get("/healthz").status_code == 200
    assert "ai_answers_today" not in client.get("/healthz").json()
    monkeypatch.setattr(api._gemini, "key", "fixture-only")
    assert client.get("/readyz").status_code == 200
    monkeypatch.setattr(api, "STATIC", tmp_path)
    assert client.get("/readyz").status_code == 503


def test_block_unavailable_routes(client):
    for path in ["/classic", "/static/index.html", "/static/pilot.html", "/api/recite", "/api/verses"]:
        assert client.get(path).status_code == 404
    assert client.post("/api/live/token").status_code == 404
    assert client.post("/api/ask", json={"question": "hello"}).status_code == 422
    assert client.post("/api/voice", json={"audio": "a"*100}).status_code == 422
    assert client.get("/").headers["x-frame-options"] == "DENY"
    assert client.get("/static/pilot.js").status_code == 200


def test_upload_and_request_bounds(client, monkeypatch):
    assert client.post("/api/ask", content=b"x"*64001).status_code == 413
    assert client.post("/api/ask", content=iter([b"x"*31000, b"y"*34000])).status_code == 413
    assert client.post("/api/ask", headers={"content-encoding": "gzip"}).status_code == 415
    assert client.post("/api/ask", headers={"sec-fetch-site": "cross-site"}).status_code == 403
    monkeypatch.setattr(api, "MAX_INFLIGHT", 0)
    assert client.post("/api/ask").status_code == 503
    assert client.get("/readyz").status_code == 200


@pytest.mark.parametrize("extra", [
    {"question": "   "}, {"history": ["x"*2001]}, {"history": ["x"]*7},
    {"mode": "bad-mode"}, {"debug": "private-words"},
])
def test_private_validation_errors(client, extra):
    r = client.post("/api/ask", json={"question": "private-words", "mode": "guide", **extra})
    assert r.status_code == 422
    assert r.json() == {"error": "invalid_input"}
    assert r.headers["cache-control"] == "no-store"


def test_feedback_privacy(client, caplog):
    participant = "9e51e871-e12f-4913-8d2a-48df761309d0"
    with caplog.at_level(logging.INFO):
        r = client.post("/api/pilot/event", json={"event": "yes", "verse": "2.47", "participant": participant})
    assert r.status_code == 200
    assert participant not in caplog.text and "2.47" not in caplog.text


def test_rate_limits_use_resolved_peer_and_preserve_urgent_messages(client, monkeypatch):
    monkeypatch.setattr(api, "limiter", RateLimiter(1))
    body = {"mode": "guide", "question": "I am angry"}
    assert client.post("/api/ask", json=body).status_code == 200
    r = client.post("/api/ask", json=body, headers={"X-Forwarded-For": "198.51.100.1"})
    assert r.status_code == 429 and r.headers["retry-after"] == "60"
    urgent = client.post("/api/ask", json={"question": "I might hurt myself"}).json()
    assert urgent["kind"] == "crisis" and not urgent["speech"] and not urgent["verses"]


def test_fallback_token_is_bound_to_one_ordered_retry(client, monkeypatch):
    monkeypatch.setattr(api, "CLASSIC", True)
    monkeypatch.setattr(api, "_fallbacks", api.OrderedDict())
    monkeypatch.setattr(api, "voice_budget", DailyBudget(1))
    monkeypatch.setattr(api._gemini, "key", "fixture-only")
    monkeypatch.setattr(api.live, "mint_token", lambda *args: "fake_token")
    path = "/api/live/token"
    assert client.post(path+"?attempt=-1").status_code == 422
    assert client.post(path+"?attempt=1").status_code == 429
    assert client.post(path).status_code == 200
    assert client.post(path+"?attempt=1").status_code == 200
    assert client.post(path+"?attempt=1").status_code == 429
    assert client.post(path).status_code == 429


def test_invalid_wav_preserves_quota(client, monkeypatch):
    monkeypatch.setattr(api.engine, "llm", object())
    good = speech.wav(bytes(16000), 16000)
    assert api._valid_audio(good)
    for sample in (speech.wav(bytes(16000), 48000), good[:-2], good[:12]+bytes(16032)):
        r = client.post("/api/voice", json={"preview": True, "audio": base64.b64encode(sample).decode()})
        assert r.status_code == 400
    assert api.budget.used == 0


def test_transcription_failure_and_timeout(client, monkeypatch):
    monkeypatch.setattr(api.engine, "llm", object())

    async def malformed(*args):
        return {"transcript": [1]}
    monkeypatch.setattr(api.engine, "understand_audio", malformed)
    body = {"audio": base64.b64encode(speech.wav(bytes(16000), 16000)).decode(), "preview": True}
    assert client.post("/api/voice", json=body).status_code == 502

    async def timeout(*args):
        raise asyncio.TimeoutError()
    monkeypatch.setattr(api.engine, "understand_audio", timeout)
    assert client.post("/api/voice", json=body).status_code == 502


def test_timeouts_degrade_to_local_answers_and_browser_speech(client, monkeypatch):
    monkeypatch.setattr(api.engine, "llm", object())
    original = api.engine.answer

    async def provider_timeout(*args, **kwargs):
        if kwargs["use_model"]:
            raise asyncio.TimeoutError()
        return await original(*args, **kwargs)
    monkeypatch.setattr(api.engine, "answer", provider_timeout)
    r = client.post("/api/ask", json={"mode": "guide", "question": "I am angry"}).json()
    assert r["kind"] == "fallback" and len(r["verses"]) == 1

    async def timeout(*args):
        raise asyncio.TimeoutError()
    monkeypatch.setattr(api.speaker, "speak", timeout)
    piece = {**r["speech"][0], "lang": r["lang"]}
    assert client.post("/api/speak", json=piece).status_code == 204
    assert client.post("/api/speak", json={**piece, "sig": "é"}).status_code == 403


def test_persistent_budget_concurrency_and_utc_rollover(tmp_path, monkeypatch):
    db = tmp_path/"usage.db"
    monkeypatch.setenv("PARTH_BUDGET_DB", str(db))
    a, b = DailyBudget(4, name="ai"), DailyBudget(4, name="ai")
    with ThreadPoolExecutor(4) as pool:
        assert sum(pool.map(lambda limit: limit.take(), [a,b]*12)) == 4
    assert a.used == b.used == 4 and not DailyBudget(4, name="ai").take()
    assert DailyBudget(4, name="tts").take()
    monkeypatch.setattr(DailyBudget, "_today", staticmethod(lambda: "2099-01-01"))
    assert a.used == 0 and b.take() and a.used == 1
    db.unlink()
    assert not a.take()


def test_limiter_memory_bound(monkeypatch):
    clock = [0]
    monkeypatch.setattr("parth.guard.time.monotonic", lambda: clock[0])
    limiter = RateLimiter(1, max_keys=2)
    assert limiter.allow("one") and limiter.allow("two")
    assert not limiter.allow("three") and not limiter.allow("two")
    clock[0] = 61
    assert limiter.allow("three") and len(limiter.hits) == 1
