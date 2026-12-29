"""In-memory sliding-window counters for action limits.

Discord routes every guild to exactly one shard/process, so in-memory windows
are authoritative for the lifetime of the process. They are O(1) amortized per
event and never touch the database on the hot path.
"""

from __future__ import annotations

import time
from collections import deque
from dataclasses import dataclass

from vigil.constants import MAX_WINDOW_SECONDS

Key = tuple[int, str, int]


@dataclass(frozen=True, slots=True)
class Reservation:
    key: Key
    timestamp: float
    count: int
    limit: int
    window_seconds: int

    @property
    def remaining(self) -> int:
        return max(0, self.limit - self.count)


class ActionMeter:
    """Tracks timestamps of actions per (guild, action, executor)."""

    def __init__(self) -> None:
        self._events: dict[Key, deque[float]] = {}

    def _prune(self, key: Key, window_seconds: int, now: float) -> deque[float]:
        bucket = self._events.get(key)
        if bucket is None:
            bucket = deque()
            self._events[key] = bucket
        cutoff = now - window_seconds
        while bucket and bucket[0] <= cutoff:
            bucket.popleft()
        return bucket

    def count(self, guild_id: int, action: str, executor_id: int, window_seconds: int, now: float | None = None) -> int:
        ts = time.monotonic() if now is None else now
        key = (guild_id, action, executor_id)
        bucket = self._prune(key, window_seconds, ts)
        if not bucket:
            self._events.pop(key, None)
            return 0
        return len(bucket)

    def record(
        self, guild_id: int, action: str, executor_id: int, window_seconds: int, now: float | None = None
    ) -> int:
        ts = time.monotonic() if now is None else now
        key = (guild_id, action, executor_id)
        bucket = self._prune(key, window_seconds, ts)
        bucket.append(ts)
        return len(bucket)

    def reserve(
        self, guild_id: int, action: str, executor_id: int, limit: int,
        window_seconds: int, now: float | None = None,
    ) -> Reservation | None:
        """Atomically consume one slot if the executor is below ``limit``."""
        ts = time.monotonic() if now is None else now
        key = (guild_id, action, executor_id)
        bucket = self._prune(key, window_seconds, ts)
        if len(bucket) >= limit:
            if not bucket:
                self._events.pop(key, None)
            return None
        bucket.append(ts)
        return Reservation(key=key, timestamp=ts, count=len(bucket), limit=limit, window_seconds=window_seconds)

    def rollback(self, reservation: Reservation) -> None:
        bucket = self._events.get(reservation.key)
        if not bucket:
            return
        for index in range(len(bucket) - 1, -1, -1):
            if bucket[index] == reservation.timestamp:
                del bucket[index]
                break
        if not bucket:
            self._events.pop(reservation.key, None)

    def reset(self, guild_id: int, action: str, executor_id: int) -> None:
        self._events.pop((guild_id, action, executor_id), None)

    def purge(self, older_than_seconds: float = MAX_WINDOW_SECONDS, now: float | None = None) -> int:
        """Drop stale buckets; called by the maintenance loop."""
        ts = time.monotonic() if now is None else now
        removed = 0
        cutoff = ts - older_than_seconds
        for key in list(self._events):
            bucket = self._events[key]
            while bucket and bucket[0] <= cutoff:
                bucket.popleft()
            if not bucket:
                self._events.pop(key, None)
                removed += 1
        return removed

    def size(self) -> int:
        return len(self._events)
