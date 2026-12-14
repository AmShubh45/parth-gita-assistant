"""Local, offline POST /voice -> /ask -> /speak. Network requests are prohibited."""
import asyncio
import base64
import json
import math
import os
import platform
import sys
import tempfile
from pathlib import Path
from time import perf_counter
from unittest.mock import patch

import httpx

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
WAV = base64.b64encode(bytes(24_000)).decode()
QUESTION = "I get angry very easily"
WAVES = 20
DELAY = 0.010


class LocalModel:
    async def json(self, step, *args, **kwargs):
        await asyncio.sleep(DELAY)
        return {
            "understand": {"transcript": QUESTION, "english": QUESTION, "topic": "life_question",
                           "situations": ["anger"], "risk": "none", "crisis": False},
            "select": {"verses": [{"id": "BG 2.62", "why": "anger"}]},
            "compose": {"id":"BG 2.62","meaning":"Desire can lead to anger.",
                       "application":"Notice the expectation behind the anger.","opening": "It sounds frustrating.", "closing": "What were you hoping for?",
                        "verses": [{"id": "BG 2.62", "meaning": "Desire can lead to anger.",
                                    "context": "Krishna is teaching Arjuna.",
                                    "application": "Notice the expectation behind the anger."}]},
            "verify": {"ok": True, "problems": []},
        }[step]


async def local_speech(self, request):
    if not request.url.path.endswith(":generateContent"):
        raise AssertionError("Unexpected network request")
    await asyncio.sleep(DELAY)
    part = {"inlineData": {"mimeType": "audio/L16;rate=24000", "data": WAV}}
    return httpx.Response(200, json={"candidates": [{"content": {"parts": [part]}}]})


async def main():
    from parth import app as api, speech

    api.engine.llm = LocalModel()
    # Build the HTTP client normally but route all provider requests to an in-process fixture.
    api.speaker.key = "local-test-only"
    audio = base64.b64encode(speech.wav(bytes(32000), 16000)).decode()
    expected = api._kb.verses["BG 2.62"].translation

    async def turn(address):
        transport = httpx.ASGITransport(app=api.app, client=(address, 12345))
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            start = perf_counter()
            result = await client.post("/api/voice", json={"audio": audio, "preview": True})
            transcript = result.raise_for_status().json()
            if transcript != {"transcript": QUESTION, "urgent": None}:
                raise AssertionError("Unexpected transcript")
            answer = await client.post("/api/ask", json={"mode": "guide", "question": transcript["transcript"]})
            data = answer.raise_for_status().json()
            if data["kind"] != "answer" or data["verses"][0]["translation"] != expected:
                raise AssertionError("Missing grounded answer")
            answered = perf_counter()
            spoken = await client.post("/api/speak", json={**data["speech"][0], "lang": "en"})
            if spoken.status_code != 200 or spoken.content[:4] != b"RIFF":
                raise AssertionError("Speech missing")
            return (answered - start)*1000, (perf_counter() - start)*1000

    def quantiles(values):
        ordered = sorted(values)
        return {f"p{q}": round(ordered[math.ceil(len(ordered)*q/100)-1], 2) for q in (50, 95)}

    summary = {"platform": platform.system(), "python": platform.python_version(), "waves": WAVES,
               "mock_delay_ms": DELAY * 1000, "provider_calls": 0, "measurements": []}
    with patch.object(httpx.AsyncHTTPTransport, "handle_async_request", local_speech):
        await turn("192.0.2.1")
        for n in (1, 5, 10):
            rows = []
            start = perf_counter()
            for batch in range(WAVES):
                rows.extend(await asyncio.gather(*(turn(f"198.18.{n}.{batch*n+i+1}") for i in range(n))))
            elapsed = perf_counter() - start
            summary["measurements"].append({
                "concurrency": n, "successful_turns": len(rows), "failed_turns": 0,
                "turns_per_second": round(len(rows)/elapsed, 2),
                "through_answer_ms": quantiles(row[0] for row in rows),
                "through_audio_ms": quantiles(row[1] for row in rows),
            })
    attempts = 1 + WAVES*(1+5+10)
    if api.budget.used != 2*attempts or api.speaker.used != attempts:
        raise AssertionError("Budget totals do not match completed turns")
    print(json.dumps(summary, indent=2))


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as directory:
        os.environ.update(PARTH_BUDGET_DB=str(Path(directory)/"usage.db"), GEMINI_API_KEY="",
                          PARTH_ENABLE_CLASSIC="0", PARTH_MAX_INFLIGHT="16", PARTH_LIVE_TOKEN="",
                          PARTH_DAILY_AI_LIMIT="1000", PARTH_DAILY_TTS_LIMIT="500",
                          PARTH_TTS_MODEL="mock-tts", LOG_LEVEL="WARNING")
        asyncio.run(main())
