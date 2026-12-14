"""Bounded aggregate instrumentation. No request bodies, raw URLs or client identifiers."""
import json
import logging
import time
from collections import Counter
from threading import Lock

log = logging.getLogger("parth.metrics")
_counts = Counter()
_lock = Lock()
_routes = {"/api/ask", "/api/voice", "/api/speak", "/api/recite", "/readyz", "/healthz"}
_steps = {"understand", "select", "compose", "verify", "listen", "tts"}


def record(event, value=1):
    with _lock:
        _counts[event] += value


def provider(step, status, usage=None):
    step = step if step in _steps else "other"
    record(f"provider.{step}.{status // 100}xx")
    if isinstance(usage, dict):
        for field in ("promptTokenCount", "candidatesTokenCount", "thoughtsTokenCount", "totalTokenCount"):
            count = usage.get(field)
            if type(count) is int and count >= 0:
                record(f"tokens.{step}.{field}", count)


def snapshot():
    with _lock:
        return dict(_counts)


class MetricsMiddleware:
    def __init__(self, app):
        self.app = app
        self.next_log = time.monotonic() + 60

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        path = scope.get("path")
        route = path if path in _routes else "other"
        start = time.monotonic()
        status = 500

        async def capture(message):
            nonlocal status
            if message["type"] == "http.response.start":
                status = message["status"]
            await send(message)
        try:
            await self.app(scope, receive, capture)
        finally:
            now = time.monotonic()
            ms = (now - start) * 1000
            bucket = next((n for n in (10, 50, 100, 250, 500, 1000, 3000, 10000, 30000) if ms <= n), "inf")
            record(f"http.{route}.{status // 100}xx")
            record(f"duration_ms.{route}.{bucket}")
            if now >= self.next_log:
                self.next_log = now + 60
                log.info("cumulative=%s", json.dumps(snapshot(), sort_keys=True))
