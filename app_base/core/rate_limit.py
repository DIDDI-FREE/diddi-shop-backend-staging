from collections import deque
from collections.abc import Callable
from time import monotonic


class SlidingWindowLimiter:
    """At most ``limit`` hits per key in the last ``window`` seconds. One process: kept in memory."""

    MAX_KEYS = 20_000  # a flood of distinct keys must not grow the table without bound

    def __init__(self, limit: int, window: float = 60.0, clock: Callable[[], float] = monotonic) -> None:
        self.limit, self.window, self.clock = limit, window, clock
        self._hits: dict[str, deque[float]] = {}

    def allow(self, key: str) -> bool:
        now = self.clock()
        if len(self._hits) > self.MAX_KEYS:
            self._forget_idle(now)
        hits = self._hits.setdefault(key, deque())
        while hits and now - hits[0] > self.window:
            hits.popleft()
        if len(hits) >= self.limit:
            return False
        hits.append(now)
        return True

    def _forget_idle(self, now: float) -> None:
        for key in [k for k, hits in self._hits.items() if not hits or now - hits[-1] > self.window]:
            del self._hits[key]
