"""A small per-key sliding-window rate limit, kept in this process's memory."""

from __future__ import annotations

import threading
import time
from collections import deque

from fastapi import HTTPException


class RateLimiter:
    """At most `limit` hits per `window_seconds` for each key.

    Per process: with several API processes each one allows `limit`.
    """

    def __init__(self, limit: int, window_seconds: float, what: str) -> None:
        self.limit = limit
        self.window_seconds = window_seconds
        self.what = what
        self._hits: dict[int, deque[float]] = {}
        self._lock = threading.Lock()

    def clear(self) -> None:
        with self._lock:
            self._hits.clear()

    def check(self, key: int) -> None:
        """Count one hit for `key`, or raise 429 when it is over the limit."""
        now = time.monotonic()
        with self._lock:
            hits = self._hits.setdefault(key, deque())
            while hits and now - hits[0] >= self.window_seconds:
                hits.popleft()
            if len(hits) >= self.limit:
                wait = max(1, int(self.window_seconds - (now - hits[0])) + 1)
                raise HTTPException(
                    429,
                    f"At most {self.limit} {self.what} per minute. Try again in {wait} seconds.",
                    headers={"Retry-After": str(wait)},
                )
            hits.append(now)
