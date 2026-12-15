"""Injectable clock: every timestamp and duration in the study comes from one of these."""

import time
from datetime import UTC, datetime, timedelta
from typing import Protocol


class Clock(Protocol):
    def now(self) -> float:
        """Monotonic seconds, for measuring durations."""
        ...

    def timestamp(self) -> str:
        """ISO 8601 wall-clock time, for recording when something happened."""
        ...


class SystemClock:
    def now(self) -> float:
        return time.perf_counter()

    def timestamp(self) -> str:
        return datetime.now(UTC).isoformat()


class ManualClock:
    """A clock that only moves when told to; tests and the scripted fake model advance it."""

    _EPOCH = datetime(2026, 1, 1, tzinfo=UTC)

    def __init__(self, start: float = 0.0, auto_tick: float = 0.0) -> None:
        self._seconds = start
        self._auto_tick = auto_tick

    def now(self) -> float:
        """Each reading advances time by `auto_tick`, so even instant steps take a little."""
        self._seconds += self._auto_tick
        return self._seconds

    def advance(self, seconds: float) -> None:
        self._seconds += seconds

    def timestamp(self) -> str:
        return (self._EPOCH + timedelta(seconds=self._seconds)).isoformat()
