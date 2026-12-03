"""Protection for a public deployment: per-client rate limits and cleanup of old files."""
from __future__ import annotations

import threading
import time
from collections import deque
from pathlib import Path
from typing import Callable


class RateLimiter:
    """Sliding-window limit: at most `limit` calls per `window` seconds for each key. 0 disables it."""

    def __init__(self, limit: int, window: float, clock: Callable[[], float] = time.monotonic) -> None:
        self.limit, self.window, self.clock = limit, window, clock
        self._hits: dict[str, deque[float]] = {}
        self._lock = threading.Lock()

    def check(self, key: str) -> float:
        """Record a call and return 0, or the seconds to wait when the key is over its limit."""
        if self.limit <= 0:
            return 0.0
        now = self.clock()
        with self._lock:
            if len(self._hits) > 10_000:  # forget keys with nothing recent
                self._hits = {k: q for k, q in self._hits.items() if q and now - q[-1] < self.window}
            q = self._hits.setdefault(key, deque())
            while q and now - q[0] >= self.window:
                q.popleft()
            if len(q) >= self.limit:
                return max(self.window - (now - q[0]), 1.0)
            q.append(now)
            return 0.0


def client_ip(client_host: str | None, forwarded_for: str | None, trusted_hops: int) -> str:
    """The caller's address. Behind `trusted_hops` proxies the right-most X-Forwarded-For entries are
    the ones our own proxies appended, so the entry `trusted_hops` from the end is the real client;
    anything further left is client-supplied and could be forged. 0 hops: use the socket address."""
    if trusted_hops > 0 and forwarded_for:
        parts = [p.strip() for p in forwarded_for.split(",") if p.strip()]
        if len(parts) >= trusted_hops:
            return parts[-trusted_hops]
    return client_host or "unknown"


def remove_older_than(directories: list[Path], max_age_s: float, now: float | None = None) -> int:
    """Delete files whose modification time is more than `max_age_s` ago; returns how many."""
    now = time.time() if now is None else now
    removed = 0
    for directory in directories:
        if not directory.is_dir():
            continue
        for path in directory.iterdir():
            try:
                if path.is_file() and now - path.stat().st_mtime > max_age_s:
                    path.unlink(missing_ok=True)
                    removed += 1
            except OSError:
                continue  # in use or already gone; the next sweep will retry
    return removed
