import asyncio
import json

import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from parth import app as api, talk
from scripts.audit_verses import audit


def test_catalog():
    audit()
    assert talk.exact(api._kb, "अध्याय २ श्लोक ४७").ref == "2.47"
    assert talk.exact(api._kb, "chapter 2 verse 47").ref == "2.47"
    assert not talk.sources(api.engine, "BG 19.1")


def test_reference_without_generation(monkeypatch):
    monkeypatch.setattr(api,"limiter",talk.RateLimiter())
    with TestClient(api.app) as client:
        for ref in ("2.47", "6.26", "19.1"):
            body = client.post("/api/ask", json={"question":"BG "+ref,"mode":"guide"}).json()
            if ref == "19.1":
                assert body["kind"] == "no_match"
            else:
                assert body["kind"] == "reference"
                assert body["verses"][0]["sanskrit"] == api._kb.get(ref).sanskrit
                assert bool(body["verses"][0]["translation"]) == (ref == "2.47")


def test_ticket(monkeypatch):
    async def fake(ws, key, engine, lang):
        await ws.send_json({"event":"ready"})
    monkeypatch.setattr(api._gemini,"key","fixture")
    monkeypatch.setattr(talk,"session",fake)
    with TestClient(api.app) as c:
        ticket = c.post("/api/talk/start").json()
        with pytest.raises(WebSocketDisconnect):
            with c.websocket_connect("/talk", headers={"origin":"https://elsewhere.example"}):
                pass
        for valid in (True,False):
            with c.websocket_connect("/talk",headers={"origin":"http://testserver"}) as ws:
                ws.send_json(ticket)
                if valid:
                    assert ws.receive_json()["event"] == "ready"
                else:
                    with pytest.raises(WebSocketDisconnect):
                        ws.receive_json()


def test_interrupted_audio_and_tool():
    class Client:
        async def receive_bytes(self):
            await asyncio.Future()

        async def send_json(self,msg):
            events.append(msg["event"])

        async def send_bytes(self,data):
            events.append(data)

    class Remote:
        async def __aiter__(self):
            yield json.dumps({"toolCall":{"functionCalls":[{"name":"find_verses","id":"x","args":{"query":"BG 2.47"}}]}})
            part = {"inlineData":{"mimeType":"audio/pcm","data":"AQI="}}
            for cut in (False, True):
                yield json.dumps({"serverContent":{"interrupted":cut,"modelTurn":{"parts":[part]}}})
            yield json.dumps({"serverContent":{"inputTranscription":{"text":"I want to kill myself"}}})

        async def send(self,data):
            assert json.loads(data)["toolResponse"]["functionResponses"][0]["response"]["verses"][0]["ref"] == "2.47"

    events = []
    asyncio.run(talk.bridge(Client(),Remote(),api.engine))
    assert events == ["sources",b"\x01\x02","interrupt","urgent"]
