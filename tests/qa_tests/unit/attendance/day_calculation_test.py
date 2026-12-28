"""ATT: a day's punches become a day's attendance (attendance/attendance_calculator.py)."""

from __future__ import annotations

import datetime as dt
from zoneinfo import ZoneInfo

import pytest
from attendance.attendance_calculator import DayContext, Punch, compute_day, dedupe, late_minutes_for, split_in_out
from attendance.models import AttendanceStatus as Status
from attendance.models import PunchState
from attendance.shift_resolver import ShiftWindow

TZ = ZoneInfo("Asia/Dhaka")
DAY = dt.date(2026, 6, 15)


def at(clock: str, days: int = 0) -> dt.datetime:
    hour, minute, second = (list(map(int, clock.split(":"))) + [0])[:3]
    return dt.datetime.combine(DAY + dt.timedelta(days=days), dt.time(hour, minute, second), TZ)


def shift(start="09:00", end="17:00", grace=15, breaks=60, flexible=False, night=False, full_day=False):
    begin = at(start)
    finish = begin + dt.timedelta(hours=24) if full_day else at(end, 1 if night else 0)
    return ShiftWindow(employee_id=1, date=DAY, start_dt=begin, end_dt=finish,
                       grace_dt=begin + dt.timedelta(minutes=grace), break_minutes=breaks, is_night=night,
                       is_24h=full_day, flexible=flexible)


def context(now=None, **flags):
    return DayContext(now=now or at("23:00", 1), today=DAY, tz=TZ, **flags)


def punch(clock: str, state=PunchState.UNKNOWN, days=0):
    return Punch(punch_time=at(clock, days), punch_state=state)


def day(*clocks, window=None, **flags):
    return compute_day([punch(c) for c in clocks], window or shift(), context(**flags))


@pytest.mark.parametrize("arrival, status", [
    ("08:30", Status.PRESENT), ("09:00", Status.PRESENT), ("09:15", Status.PRESENT),
    ("09:15:59", Status.PRESENT), ("09:16", Status.LATE), ("12:00", Status.LATE)])
def test_grace_period_boundary(arrival, status):
    assert day(arrival, "17:00").status == status


@pytest.mark.parametrize("arrival, minutes", [("09:00", 0), ("09:15", 0), ("09:16", 1), ("10:15", 60)])
def test_late_minutes_count_from_the_end_of_grace(arrival, minutes):
    assert late_minutes_for(at(arrival), shift()) == minutes


def test_no_arrival_means_no_late_minutes():
    assert late_minutes_for(None, shift()) == 0


def test_flexible_shift_is_never_late():
    assert day("11:00", "19:00", window=shift(flexible=True)).status == Status.PRESENT


def test_no_punch_is_absent_with_no_hours():
    result = day()
    assert (result.status, result.workhours, result.overtime_hours) == (Status.ABSENT, 0.0, 0.0)


@pytest.mark.parametrize("flags, status", [
    ({"on_leave": True}, Status.ON_LEAVE), ({"is_holiday": True}, Status.HOLIDAY),
    ({"on_leave": True, "is_holiday": True}, Status.ON_LEAVE)])
def test_leave_and_holiday_outrank_punches(flags, status):
    assert day("10:00", "17:00", **flags).status == status


def test_full_day_takes_the_scheduled_break_off():
    result = day("09:00", "17:00")
    assert (result.workhours, result.break_minutes) == (7.0, 60)


def test_visit_shorter_than_the_break_keeps_its_time():
    result = day("09:00", "09:45")
    assert (result.workhours, result.break_minutes) == (0.75, 0)


@pytest.mark.parametrize("enabled, overtime", [(True, 2.0), (False, 0.0)])
def test_overtime_is_time_after_shift_end_only_when_enabled(enabled, overtime):
    assert day("09:00", "19:00", overtime_enabled=enabled).overtime_hours == overtime


def test_overtime_never_exceeds_hours_worked():
    result = day("18:00", "20:00", overtime_enabled=True)
    assert result.overtime_hours <= result.workhours


def test_every_hour_of_a_holiday_is_overtime():
    result = day("09:00", "13:00", is_holiday=True, overtime_enabled=True)
    assert (result.workhours, result.overtime_hours) == (4.0, 4.0)


def test_missing_checkout_after_the_shift_pays_no_hours():
    result = day("09:00")
    assert result.check_out_time == at("17:00") and result.workhours == 0.0 and not result.still_working


def test_missing_checkout_during_the_shift_counts_live():
    result = day("09:00", now=at("12:00"))
    assert result.still_working and result.check_out_time is None and result.workhours == 2.0


def test_double_press_is_one_punch():
    result = day("09:00", "09:00:30")
    assert result.workhours == 0.0


def test_dedupe_keeps_the_typed_punch():
    kept = dedupe([punch("09:00"), punch("09:00:10", PunchState.CHECK_IN)])
    assert len(kept) == 1 and kept[0].punch_state == PunchState.CHECK_IN


def test_dedupe_sorts_and_keeps_punches_a_minute_apart():
    assert [p.punch_time for p in dedupe([punch("09:01"), punch("09:00")])] == [at("09:00"), at("09:01")]


def test_untyped_punches_alternate_in_and_out():
    ins, outs = split_in_out([punch(c) for c in ("09:00", "12:00", "13:00", "17:00")])
    assert (ins, outs) == ([at("09:00"), at("13:00")], [at("12:00"), at("17:00")])


def test_first_and_last_punch_bound_the_day_even_when_mislabelled():
    punches = [punch("09:00", PunchState.CHECK_OUT), punch("10:00", PunchState.CHECK_IN),
               punch("17:00", PunchState.CHECK_IN)]
    result = compute_day(punches, shift(), context())
    assert (result.check_in_time, result.check_out_time, result.leading_checkout) == (at("09:00"), at("17:00"), True)


def test_strict_mode_does_not_pay_the_gap_between_sessions():
    result = day("09:00", "12:00", "13:00", "17:00", strict=True)
    assert (result.workhours, result.break_minutes) == (7.0, 60)


def test_night_shift_runs_past_midnight():
    window = shift("22:00", "06:00", night=True)
    result = compute_day([punch("22:00"), punch("06:00", days=1)], window, context())
    assert (result.status, result.workhours) == (Status.PRESENT, 7.0)


def test_night_shift_still_running_at_23h_is_not_closed():
    window = shift("22:00", "06:00", night=True)
    result = compute_day([punch("22:00")], window, context(now=at("23:00")))
    assert result.still_working and result.check_out_time is None


def test_24_hour_shift_counts_the_whole_day():
    window = shift("08:00", "08:00", breaks=0, full_day=True)
    result = compute_day([punch("08:00"), punch("08:00", days=1)], window, context(now=at("10:00", 1)))
    assert result.workhours == 24.0
