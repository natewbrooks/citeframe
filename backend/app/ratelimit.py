"""In-memory sliding-window limits per client. One replica only, never persisted."""

import threading
import time
from collections import deque
from collections.abc import Callable

MAX_TRACKED_CLIENTS = 10_000


class RateLimiter:
    def __init__(
        self,
        limit: int | None,
        window_seconds: float,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.limit, self.window, self.clock = limit, window_seconds, clock
        self.hits: dict[str, deque[float]] = {}
        self.lock = threading.Lock()

    def hit(self, key: str) -> int | None:
        """Record an attempt. Returns seconds until allowed when over the limit."""
        if self.limit is None:
            return None
        now = self.clock()
        with self.lock:
            if len(self.hits) > MAX_TRACKED_CLIENTS:
                self.hits = {
                    k: v for k, v in self.hits.items() if v[-1] > now - self.window
                }
            times = self.hits.setdefault(key, deque())
            while times and times[0] <= now - self.window:
                times.popleft()
            if len(times) >= self.limit:
                return max(1, int(times[0] + self.window - now) + 1)
            times.append(now)
        return None
