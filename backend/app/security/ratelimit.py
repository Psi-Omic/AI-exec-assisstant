"""In-process sliding-window rate limiter.

Good for a single instance. For several API instances, back this with Redis
(same interface) - see docs/architecture/README.md.
"""
from __future__ import annotations

import threading
import time
from collections import defaultdict, deque

from fastapi import HTTPException


class RateLimiter:
    def __init__(self) -> None:
        self._hits: dict[str, deque[float]] = defaultdict(deque)
        self._lock = threading.Lock()

    def check(self, key: str, limit_per_minute: int) -> None:
        now = time.monotonic()
        with self._lock:
            q = self._hits[key]
            while q and now - q[0] > 60:
                q.popleft()
            if len(q) >= limit_per_minute:
                retry = int(60 - (now - q[0])) + 1
                raise HTTPException(429, detail={"code": "rate_limited", "message": "Too many requests, slow down.",
                                                 "retry_after_seconds": retry},
                                    headers={"Retry-After": str(retry)})
            q.append(now)

    def reset(self) -> None:
        with self._lock:
            self._hits.clear()


limiter = RateLimiter()
