"""SHIFT: a work shift becomes a window of real instants (attendance/shift_resolver.py)."""

from __future__ import annotations

import datetime as dt
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import pytest
from attendance.shift_resolver import build_window

TZ = ZoneInfo("Asia/Dhaka")
DAY = dt.date(2026, 6, 15)


def workshift(start, end, grace=15, breaks=60, night=False, flexible=False):
    return SimpleNamespace(start_time=dt.time(*start), end_time=dt.time(*end), grace_period_minutes=grace,
                           break_duration_minutes=breaks, is_night_shift=night, flexible_hours=flexible)


@pytest.mark.parametrize("start, end, hours, night, full_day", [
    ((9, 0), (17, 0), 8, False, False),
    ((22, 0), (6, 0), 8, True, False),   # crosses midnight even though the flag is off
    ((8, 0), (8, 0), 24, False, True),   # same start and end: a 24-hour duty
])
def test_shift_shape(start, end, hours, night, full_day):
    window = build_window(1, DAY, workshift(start, end), TZ)
    assert (window.duration_hours, window.is_night, window.is_24h) == (hours, night, full_day)


def test_grace_is_measured_from_the_shift_start():
    window = build_window(1, DAY, workshift((9, 0), (17, 0), grace=20), TZ)
    assert window.grace_dt - window.start_dt == dt.timedelta(minutes=20)


def test_missing_grace_and_break_are_zero():
    window = build_window(1, DAY, workshift((9, 0), (17, 0), grace=None, breaks=None), TZ)
    assert (window.grace_dt, window.break_minutes) == (window.start_dt, 0)


def test_no_shift_assigned_is_marked_as_the_default():
    assert build_window(1, DAY, None, TZ).source == "default"
