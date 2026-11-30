"""The simulated clock wakes the simulated systems as time passes, not when someone looks."""

import pytest

from lab_gateway.clock import SimClock


def test_sleep_stops_at_each_time_a_timer_is_due():
    clock, woken = SimClock(), []
    clock.every(60, lambda: woken.append(clock.now()))
    clock.sleep(59)
    assert woken == []
    clock.sleep(1)
    assert woken == [60.0]
    clock.sleep(150)
    assert woken == [60.0, 120.0, 180.0] and clock.now() == 210.0


def test_times_that_would_never_end_are_refused():
    clock = SimClock()
    for bad in (0, -1, float("nan"), float("inf")):
        with pytest.raises(ValueError):
            clock.every(bad, lambda: None)
    for bad in (-1, float("nan"), float("inf")):
        with pytest.raises(ValueError):
            clock.sleep(bad)
