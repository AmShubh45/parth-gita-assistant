import asyncio
import json

import httpx
import pytest

from parth.engine import Engine, _VERIFY_SCHEMA
from parth.kb import KnowledgeBase, QUARANTINED
from parth.llm import Gemini, LLMError
from parth.metrics import snapshot


def test_quarantine():
    kb = KnowledgeBase.load()
    assert all(not kb.get(key).answerable for key in QUARANTINED)
    assert not set(v.id for v in kb.answerable).intersection(QUARANTINED)


@pytest.mark.parametrize("reply", [None, [], {"ok": "false", "problems": []}, {"ok": True},
                                   {"ok": True, "problems": [1]}, {"problems": [], "ok": 1}])
def test_verification_shape(monkeypatch, reply):
    def respond(req):
        return httpx.Response(200, json={"candidates": [{"content": {"parts": [{"text": json.dumps(reply)}]}}]})
    client = httpx.AsyncClient
    monkeypatch.setattr(httpx, "AsyncClient", lambda **kw: client(transport=httpx.MockTransport(respond)))
    with pytest.raises(LLMError):
        asyncio.run(Gemini("test").json("verify", "", "synthetic", _VERIFY_SCHEMA))


def test_model_outage_skips_further_calls_and_preserves_source(monkeypatch):
    calls = []
    def respond(req):
        calls.append(req)
        return httpx.Response(403, text="private upstream error")
    client = httpx.AsyncClient
    monkeypatch.setattr(httpx, "AsyncClient", lambda **kw: client(transport=httpx.MockTransport(respond)))
    engine = Engine(KnowledgeBase.load(), Gemini("test"))
    for mode in ("guide", "listen"):
        a = asyncio.run(engine.answer("I feel angry", mode=mode))
        assert a.kind == ("fallback" if mode == "guide" else "listen")
        assert "private upstream error" not in str(a)
    assert len(calls) == 2
    assert "private upstream error" not in str(snapshot())


def test_shared_provider_connections_are_closed():
    from fastapi.testclient import TestClient
    from parth import app as api
    with TestClient(api.app) as c:
        assert c.get("/healthz").status_code == 200
        pool = api._gemini.client
        assert pool and not pool.is_closed and pool is api.speaker.client
    assert pool.is_closed and api._gemini.client is None


def test_scaled_guidance_deadline(monkeypatch):
    """Compressed clock simulation of a 41s four-stage turn and a provider stall."""
    from parth import app as api
    from parth.engine import Answer
    from types import SimpleNamespace

    async def delayed(question, *, use_model):
        if not use_model:
            return Answer("fallback", "en", "local")
        for seconds in (10, 8, 16, 7):
            await asyncio.sleep(seconds * .005)
        return Answer("answer", "en", "verified")

    monkeypatch.setattr(api, "engine", SimpleNamespace(answer=delayed))
    monkeypatch.setattr(api, "ANSWER_TIMEOUT", 60 * .005)
    assert asyncio.run(api._bounded_answer("test", use_model=True)).kind == "answer"
    monkeypatch.setattr(api, "ANSWER_TIMEOUT", 2 * .005)
    assert asyncio.run(api._bounded_answer("test", use_model=True)).kind == "fallback"


@pytest.mark.parametrize("approve", [True, False])
def test_pilot_provider_pipeline(approve):
    """Real HTTP adapter and schema validation. Only the provider responses are fixtures."""
    calls = []
    outputs = {
        "topic":{"topic":"life_question","crisis":False,"risk":"none","english":"I worry about exam results",
                 "situations":["results_anxiety"]},
        "id":{"id":"BG 2.47","opening":"Exams can feel uncertain.","meaning":"Focus on your work.",
              "application":"Try a practice question."},
        "opening":{"opening":"Exams can feel uncertain.","verses":[{"id":"BG 2.47",
              "context":"Krishna speaks to Arjuna.","meaning":"You can choose what to work on.",
              "application":"Try a practice question."}],"closing":"What task is next?"},
        "ok":{"ok":approve,"problems":[] if approve else ["unsupported"]},
    }

    def handler(req):
        schema = json.loads(req.content)["generationConfig"]["responseSchema"]
        field = schema["required"][0]
        calls.append((field, req.url.path.split("/")[-1].split(":")[0]))
        if len(calls)==1:
            return httpx.Response(503)
        return httpx.Response(200,json={"candidates":[{"finishReason":"STOP",
            "content":{"parts":[{"text":json.dumps(outputs[field])}]}}]})

    async def run():
        provider = Gemini("test", pilot=True)
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            provider.client = client
            engine = Engine(KnowledgeBase.load(),provider)
            return await engine.answer("I worry about my exam results",mode="guide")
    result = asyncio.run(run())
    assert result.kind == ("answer" if approve else "fallback")
    assert result.verses[0].id == "BG 2.47"
    assert result.verses[0].translation == KnowledgeBase.load().get("2.47").translation
    assert bool(result.verses[0].meaning) == approve
    assert calls[0][1] != calls[1][1]
    assert len(calls) == (4 if approve else 6)
    assert calls[-2:] == [("id","gemini-3.1-flash-lite"),("ok","gemini-3.5-flash-lite")]


def test_truncated_response_retries_and_never_renders_unchecked_text():
    calls=[]
    def handler(req):
        calls.append(req)
        return httpx.Response(200,json={"candidates":[{"finishReason":"MAX_TOKENS"}]})
    async def run():
        provider=Gemini("test",pilot=True)
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as c:
            provider.client=c
            with pytest.raises(LLMError):
                await provider.json("compose","test","test",_VERIFY_SCHEMA)
    asyncio.run(run())
    assert len(calls)==2 and calls[0].url!=calls[1].url
