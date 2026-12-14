"""Gemini calls that return JSON, with a model fallback chain (same approach as Samajh).

The engine talks to an `LLM` protocol, so tests use a scripted fake and production uses Gemini."""
from __future__ import annotations

import base64
import json
import logging
import os
import time
from typing import Any, Protocol

from contextlib import nullcontext

import httpx

from .metrics import provider

logger = logging.getLogger(__name__)
_API = "https://generativelanguage.googleapis.com/v1beta"
FAST_MODELS = ("gemini-3.5-flash-lite", "gemini-3.1-flash-lite", "gemini-flash-lite-latest", "gemini-2.5-flash-lite")
SMART_MODELS = ("gemini-3.8-flash", "gemini-3.7-flash", "gemini-3.5-flash", "gemini-flash-latest")
# The verifier should be a different model from the writer where possible, so it does not share its blind spots.
CHECK_MODELS = ("gemini-3.5-flash-lite", "gemini-3.5-flash", "gemini-flash-lite-latest")


class LLMError(Exception):
    pass


def validate(value, schema):
    """Enforce the subset of JSON schema used here before provider data reaches the engine."""
    kind = schema["type"]
    if kind == "OBJECT":
        if not isinstance(value, dict) or any(key not in value for key in schema.get("required", [])):
            raise LLMError("missing object fields")
        for key, child in schema["properties"].items():
            if key in value:
                validate(value[key], child)
    elif kind == "ARRAY":
        if not isinstance(value, list) or len(value) > 20:
            raise LLMError("invalid array")
        for item in value:
            validate(item, schema["items"])
    elif kind == "BOOLEAN":
        if type(value) is not bool:
            raise LLMError("invalid boolean")
    elif kind == "STRING":
        if not isinstance(value, str) or len(value) > 4000 or ("enum" in schema and value not in schema["enum"]):
            raise LLMError("invalid string")
    else:
        raise LLMError("unknown schema type")


class LLM(Protocol):
    async def json(self, step: str, system: str, prompt: str, schema: dict, *, smart: bool = False,
                   max_tokens: int = 800, timeout_s: float = 20.0, audio: tuple[str, bytes] | None = None) -> dict: ...


class Gemini:
    def __init__(self, api_key: str | None = None, *, pilot: bool = False):
        self.pilot = pilot
        self.client: httpx.AsyncClient | None = None
        self.key = (api_key or os.environ.get("GEMINI_API_KEY", "")).strip()
        self._exhausted: dict[str, float] = {}

    @property
    def available(self) -> bool:
        return bool(self.key)

    async def json(self, step: str, system: str, prompt: str, schema: dict, *, smart: bool = False,
                   max_tokens: int = 800, timeout_s: float = 20.0, audio: tuple[str, bytes] | None = None) -> dict:
        """audio=(mime_type, bytes) attaches a recording to the prompt (used to transcribe speech)."""
        if not self.key:
            raise LLMError("GEMINI_API_KEY is not set")
        models = CHECK_MODELS if step == "verify" else (SMART_MODELS if smart else FAST_MODELS)
        if self.pilot:
            # Prefer a different verifier. The secondary route remains available during outages.
            pair = ("gemini-3.1-flash-lite", "gemini-3.5-flash-lite")
            models = pair[::-1] if step == "verify" else pair
            if not audio:
                timeout_s = min(timeout_s, 10.0)
        last = "no Gemini model available"
        async with (nullcontext(self.client) if self.client else httpx.AsyncClient()) as client:
            for model in models:
                if time.monotonic() - self._exhausted.get(model, -1e9) < 3 * 3600:
                    continue
                cfg: dict[str, Any] = {"temperature": 0.3 if step == "compose" else 0.1, "maxOutputTokens": max_tokens,
                                       "responseMimeType": "application/json", "responseSchema": schema}
                if model.startswith("gemini-3"):
                    cfg["thinkingConfig"] = {"thinkingLevel": "minimal" if self.pilot and step in
                                             ("select", "compose", "listen") else "low"}
                elif model.startswith("gemini-2.5"):
                    cfg["thinkingConfig"] = {"thinkingBudget": 0}
                parts: list[dict] = [{"text": prompt}]
                if audio:
                    parts.append({"inlineData": {"mimeType": audio[0], "data": base64.b64encode(audio[1]).decode()}})
                payload = {"system_instruction": {"parts": [{"text": system}]},
                           "contents": [{"role": "user", "parts": parts}], "generationConfig": cfg}
                try:
                    r = await client.post(f"{_API}/models/{model}:generateContent",
                                          headers={"x-goog-api-key": self.key}, json=payload, timeout=timeout_s)
                except httpx.TimeoutException:
                    last = f"{model} timed out"
                    continue
                except httpx.HTTPError as exc:
                    last = f"network error: {type(exc).__name__}"
                    continue
                if r.status_code >= 400:
                    provider(step,r.status_code)
                if r.status_code == 404 or (r.status_code == 400 and "thinking" in r.text.lower()):
                    continue
                if r.status_code >= 500:
                    last = f"{model} busy ({r.status_code})"
                    continue
                if r.status_code == 429:
                    if "PerDay" in r.text:
                        self._exhausted[model] = time.monotonic()
                    last = "Gemini quota reached"
                    continue
                if r.status_code >= 400:
                    raise LLMError(f"HTTP {r.status_code}")
                try:
                    body = r.json()
                    provider(step, r.status_code, body.get("usageMetadata"))
                    cand = body["candidates"][0]
                    if cand.get("finishReason", "STOP") != "STOP":
                        raise LLMError("incomplete model response")
                    value = json.loads("".join(p.get("text", "") for p in cand["content"]["parts"] if not p.get("thought")))
                    validate(value, schema)
                    return value
                except (KeyError, IndexError, ValueError, TypeError, AttributeError, RecursionError) as exc:
                    last = f"unreadable response from {model}"
                    continue
                except LLMError as exc:
                    last = str(exc)
                    continue
        raise LLMError(last)
