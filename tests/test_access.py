import asyncio
import httpx
import pytest
from fastapi.testclient import TestClient
from parth.app import app, AttemptLimit
from parth.pilot_access import PilotAccess


def test_private_pilot(monkeypatch):
    monkeypatch.setattr(app,"middleware_stack",None)
    monkeypatch.setenv("PARTH_PRIVATE","1")
    monkeypatch.delenv("PARTH_PILOT_PASSWORD",raising=False)
    with pytest.raises(ValueError):
        PilotAccess(app)
    monkeypatch.setenv("PARTH_PILOT_PASSWORD","fixture-private-pilot")
    with TestClient(PilotAccess(app)) as c:
        for path in ("/","/api/pilot/usage","/static/pilot.js","/api/ask"):
            assert c.get(path).status_code == 401
        assert c.get("/readyz").status_code==200
        assert c.get("/", auth=("parth","fixture-private-pilot")).status_code==200


def test_outbound_limit(monkeypatch):
    monkeypatch.setenv("PARTH_PROVIDER_ATTEMPTS","2")
    async def run():
        budget = AttemptLimit()
        async with httpx.AsyncClient(event_hooks={"request":[budget.reserve]},
                  transport=httpx.MockTransport(lambda req:httpx.Response(503))) as client:
            for _ in range(2):
                assert (await client.post("https://provider.invalid/")).status_code == 503
            with pytest.raises(httpx.RequestError):
                await client.post("https://provider.invalid/")
        assert budget.used == 2
    asyncio.run(run())
