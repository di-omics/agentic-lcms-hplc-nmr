"""Clocks.

The gateway never calls time.sleep itself. With RealClock it waits on real instruments;
with SimClock a 4-hour LC-MS batch finishes as fast as the code can run.
"""

from __future__ import annotations

import time
from collections.abc import Callable
from dataclasses import dataclass


class RealClock:
    def now(self) -> float:
        return time.time()

    def sleep(self, seconds: float) -> None:
        time.sleep(max(0.0, seconds))


@dataclass
class _Timer:
    due: float
    interval: float
    fn: Callable[[], None]


class SimClock:
    """Simulated seconds since the run started. sleep() jumps ahead instantly, stopping on the way
    at each time a simulated system asked to be woken with every(). It has no lock of its own;
    the gateway calls sleep() only while it holds its own lock."""

    def __init__(self, start: float = 0.0) -> None:
        self._t = float(start)
        self._timers: list[_Timer] = []

    def now(self) -> float:
        return self._t

    def every(self, interval_s: float, fn: Callable[[], None]) -> None:
        """Call fn once per interval_s of simulated time as the clock passes, first 1 interval from
        now. fn must not sleep."""
        if not 0 < interval_s < float("inf"):
            raise ValueError("the interval must be positive and finite")
        self._timers.append(_Timer(self._t + interval_s, float(interval_s), fn))

    def sleep(self, seconds: float) -> None:
        if not 0 <= seconds < float("inf"):
            raise ValueError("the time to sleep must be a finite number, not negative")
        end = self._t + float(seconds)
        while self._timers:
            timer = min(self._timers, key=lambda t: t.due)
            if timer.due > end:
                break
            self._t = timer.due
            timer.due += timer.interval
            timer.fn()
        self._t = end
