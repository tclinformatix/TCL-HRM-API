"""ATT: the edges of pairing, hours and lateness that a whole-day example does not pin down."""

from __future__ import annotations

from dataclasses import replace

import pytest
from attendance import attendance_calculator as calc
from attendance.models import AttendanceStatus as Status
from attendance.models import PunchState

from .day_calculation_test import at, context, day, punch, shift

IN, OUT = PunchState.CHECK_IN, PunchState.CHECK_OUT


def whole_day(window=None, **flags):
    return window or shift("08:00", "08:00", breaks=0, full_day=True)


@pytest.mark.parametrize("window, arrival, minutes", [
    (shift(), at("09:15:30"), 0), (shift(), at("09:16:59"), 1), (shift(), at("10:00", 1), 1485),
    (whole_day(), at("08:00", 1), 1425), (whole_day(), at("08:01", 1), 0)])
def test_late_minutes_at_the_edges(window, arrival, minutes):
    assert calc.late_minutes_for(arrival, window) == minutes


def test_a_shift_that_just_ended_is_closed():
    assert calc.resolve_missing_checkout(shift(), at("09:00"), context(now=at("17:00"))) == (at("17:00"), True)


def test_arriving_after_the_shift_never_checks_out_before_arriving():
    assert calc.resolve_missing_checkout(shift(), at("18:00"), context()) == (at("18:00"), True)


def test_the_first_of_two_typed_double_presses_wins():
    kept = calc.dedupe([punch("09:00", IN), punch("09:00:10", OUT)])
    assert [p.punch_state for p in kept] == [IN]


def test_same_instant_punches_are_ordered_by_reader_id():
    first = replace(punch("09:00"), biotime_id=1, area_alias="Gate A")
    second = replace(punch("09:00"), biotime_id=2, area_alias="Gate B")
    assert calc.dedupe([second, first])[0].area_alias == "Gate A"


@pytest.mark.parametrize("first_state, ins, outs", [(IN, 1, 1), (OUT, 1, 1)])
def test_an_untyped_punch_follows_the_last_typed_one(first_state, ins, outs):
    found = calc.split_in_out([punch("09:00", first_state), punch("17:00")])
    assert (len(found[0]), len(found[1])) == (ins, outs)
    assert (at("17:00") in found[1]) == (first_state == IN)


def pairs(ins, outs, fallback=None):
    sessions = calc.pair_sessions([at(c) for c in ins], [at(c) for c in outs], at(fallback) if fallback else None,
                                  context())
    return [(s["in"], s["out"], s["minutes"]) for s in sessions]


def test_each_check_in_takes_the_latest_check_out_before_the_next_one():
    assert pairs(["09:00", "13:00"], ["11:00", "12:00", "14:00", "17:00"]) == [
        (at("09:00"), at("12:00"), 180), (at("13:00"), at("17:00"), 240)]


@pytest.mark.parametrize("ins, outs, fallback, expected", [
    (["09:00", "13:00"], ["13:00", "17:00"], None, [("13:00", "17:00")]),
    (["09:00", "13:00"], ["09:00", "17:00"], None, [("13:00", "17:00")]),
    (["09:00"], [], "17:00", [("09:00", "17:00")]),
    (["09:00"], [], None, []),
    (["09:00"], [], "09:00", []),
    (["09:00"], ["09:00"], "17:00", [("09:00", "17:00")])])
def test_sessions_that_cannot_be_paired(ins, outs, fallback, expected):
    assert [(a, b) for a, b, _m in pairs(ins, outs, fallback)] == [(at(a), at(b)) for a, b in expected]


def hours(minutes, sessions=(), window=None, out="17:00", **flags):
    return calc.compute_hours(minutes, list(sessions), window or shift(), at(out), context(**flags))


def test_a_break_is_only_taken_off_a_day_longer_than_it():
    assert hours(60) == (1.0, 0.0, 0)
    assert hours(61) == (0.02, 0.0, 60)
    assert hours(100, window=shift(breaks=0)) == (1.67, 0.0, 0)


def test_one_session_still_has_the_scheduled_break():
    assert hours(480, [{"in": at("09:00"), "out": at("17:00")}]) == (7.0, 0.0, 60)


def test_breaks_between_sessions_are_added_up():
    three = [{"in": at(a), "out": at(b)} for a, b in (("09:00", "11:00"), ("11:30", "13:00"), ("14:00", "17:00"))]
    assert hours(390, three) == (6.5, 0.0, 90)


@pytest.mark.parametrize("out, overtime", [("17:00", 0.0), ("17:10", 0.17), ("18:00", 1.0)])
def test_overtime_is_rounded_to_two_places(out, overtime):
    assert hours(540, out=out, overtime_enabled=True)[1] == overtime


def test_a_normal_day_is_not_flagged_and_keeps_its_places():
    punches = [replace(punch("09:00"), area_alias="Gate A"), replace(punch("17:00"), area_alias="Gate B")]
    result = calc.compute_day(punches, shift(), context())
    assert (result.leading_checkout, result.check_in_location, result.check_out_location) == (False, "Gate A", "Gate B")


def test_a_place_without_a_name_is_unknown_and_an_open_day_has_no_exit():
    done, open_day = day("09:00", "17:00"), day("09:00", now=at("12:00"))
    assert (done.check_in_location, done.check_out_location) == ("Unknown", "Unknown")
    assert open_day.check_out_location == ""


def test_five_minutes_is_the_shortest_real_visit():
    assert day("09:00", "09:05").check_out_time == at("09:05")
    assert day("09:00", "09:04:59").check_out_time == at("17:00")


def test_strict_mode_with_only_check_ins_uses_the_last_punch_as_the_exit():
    result = calc.compute_day([punch("09:00", IN), punch("17:00", IN)], shift(), context(strict=True))
    assert (result.check_out_time, result.workhours, result.status) == (at("17:00"), 7.0, Status.PRESENT)


def test_strict_mode_counts_an_open_session_up_to_now():
    result = day("09:00", now=at("12:00"), strict=True)
    assert (result.still_working, result.workhours) == (True, 2.0)
