"""Protecting the shared Gemini quota (Parth uses the same key as Samajh).

- DailyBudget: at most PARTH_DAILY_AI_LIMIT model-backed answers per UTC day. After that Parth keeps
  answering from the knowledge base alone, so Samajh never runs out because of Parth traffic.
- RateLimiter: per-visitor limit on questions per minute.
- AnswerCache: broadcast-only questions within 24 hours reuse the answer instead of calling the model again.
"""
from __future__ import annotations

import sqlite3
import threading
from contextlib import closing
import os
import re
import time
from collections import OrderedDict, deque
from datetime import datetime, timezone


class DailyBudget:
    """One UTC day per counter. Optional SQLite file stores only names, dates and counts."""
    def __init__(self, limit: int | None = None, *, name: str | None = None):
        self.limit = limit if limit is not None else int(os.environ.get("PARTH_DAILY_AI_LIMIT", "300"))
        if self.limit < 0:
            raise ValueError("Budget limits must be nonnegative")
        self.name = name
        self.path = os.environ.get("PARTH_BUDGET_DB", "").strip() if name else ""
        self.day = ""
        self._used = 0
        self._lock = threading.Lock()
        if self.path:
            if self.path == ":memory:":
                raise ValueError("PARTH_BUDGET_DB requires a filesystem path")
            with closing(self._db()) as db, db:
                db.execute("CREATE TABLE IF NOT EXISTS daily (bucket TEXT PRIMARY KEY, day TEXT, used INTEGER)")

    def _db(self):
        return sqlite3.connect(self.path, timeout=0.1)

    @staticmethod
    def _today():
        return datetime.now(timezone.utc).date().isoformat()

    @property
    def used(self):
        today = self._today()
        if self.path:
            with closing(self._db()) as db:
                row = db.execute("SELECT used FROM daily WHERE bucket=? AND day=?", (self.name, today)).fetchone()
                return row[0] if row else 0
        with self._lock:
            return self._used if self.day == today else 0

    def take(self) -> bool:
        if self.limit == 0:
            return False
        today = self._today()
        if self.path:
            # A single conditional upsert atomically reserves an attempt, including at rollover.
            try:
                with closing(self._db()) as db, db:
                    count = db.execute("""
                        INSERT INTO daily(bucket,day,used) VALUES(?,?,1)
                        ON CONFLICT(bucket) DO UPDATE SET
                        used=CASE WHEN day=excluded.day THEN used+1 ELSE 1 END, day=excluded.day
                        WHERE day!=excluded.day OR used<?
                    """, (self.name, today, self.limit)).rowcount
                return count == 1
            except sqlite3.Error:
                return False  # unavailable quota store must never authorize a paid operation
        with self._lock:
            if today != self.day:
                self.day, self._used = today, 0
            if self._used >= self.limit:
                return False
            self._used += 1
            return True


class RateLimiter:
    """Bounded, per-process sliding window. Reject new keys at capacity until an entry expires."""
    def __init__(self, per_minute: int = 8, max_keys: int = 10_000):
        self.per_minute, self.max_keys = per_minute, max_keys
        self.hits: OrderedDict[str, deque] = OrderedDict()
        self._lock = threading.Lock()

    def allow(self, key: str) -> bool:
        if self.per_minute <= 0:
            return False
        with self._lock:
            now = time.monotonic()
            while self.hits and next(iter(self.hits.values()))[-1] <= now - 60:
                self.hits.popitem(last=False)
            if key not in self.hits and len(self.hits) >= self.max_keys:
                return False
            q = self.hits.setdefault(key, deque())
            while q and q[0] <= now - 60:
                q.popleft()
            if len(q) >= self.per_minute:
                return False
            q.append(now)
            self.hits.move_to_end(key)
            return True


class AnswerCache:
    def __init__(self, size: int = 500, ttl_s: int = 24 * 3600):
        self.size, self.ttl = size, ttl_s
        self.items: OrderedDict[str, tuple[float, dict]] = OrderedDict()

    @staticmethod
    def key(question: str) -> str:
        return re.sub(r"[^\wऀ-ॿ]+", " ", question.lower()).strip()

    def get(self, question: str) -> dict | None:
        k = self.key(question)
        hit = self.items.get(k)
        if not hit or time.monotonic() - hit[0] > self.ttl:
            return None
        self.items.move_to_end(k)
        return hit[1]

    def put(self, question: str, answer: dict) -> None:
        self.items[self.key(question)] = (time.monotonic(), answer)
        self.items.move_to_end(self.key(question))
        while len(self.items) > self.size:
            self.items.popitem(last=False)
