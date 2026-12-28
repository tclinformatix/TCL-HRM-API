"""APR: an appraisal changes the salary, on the day it takes effect (salary_appraisal)."""

from __future__ import annotations

import datetime as dt
from decimal import Decimal
from types import SimpleNamespace

import pytest
from rest_framework.exceptions import ValidationError
from salary_appraisal.models import SalaryAppraisal
from salary_appraisal.serializers import salary_appraisal_serializer as forms
from salary_appraisal.utils import utils_schedule as schedule

TODAY = dt.date(2026, 6, 15)


def appraisal(kind, change, salary=20000, **more):
    return SalaryAppraisal(appraisal_type=kind, change_by=Decimal(change), current_salary=Decimal(salary), **more)


@pytest.mark.parametrize("kind, change, final", [
    ("increment", 10, 22000), ("INCREMENT", 10, 22000), ("decrement", 10, 18000), ("decrement", 100, 0),
    ("decrement", 150, 0), ("no_change", 50, 20000), ("increment", "7.5", 21500)])
def test_final_salary(kind, change, final):
    assert appraisal(kind, change).get_final_salary() == final


@pytest.mark.parametrize("status, may, shown", [(None, True, "scheduled"), ("approved", True, "scheduled"),
                                                ("draft", False, None), ("rejected", False, None)])
def test_only_an_approved_appraisal_is_applied(status, may, shown):
    row = appraisal("increment", 1, approval_status=status, is_applied=False)
    assert (row.may_be_applied, row.workflow_status) == (may, shown)


def test_an_applied_appraisal_says_so():
    assert appraisal("increment", 1, is_applied=True).workflow_status == "applied"


@pytest.mark.parametrize("value", [None, Decimal(0), Decimal(-5)])
def test_the_change_must_be_more_than_zero(value):
    with pytest.raises(ValidationError):
        forms.SalaryAppraisalWriteSerializer().validate_change_by(value)


def check(attrs, instance=None):
    form = forms.SalaryAppraisalWriteSerializer(instance=instance)
    return form.validate({"employee": SimpleNamespace(employee_company_id=1), **attrs})


@pytest.mark.parametrize("attrs", [
    {}, {"appraisal_type": "no_change"}, {"appraisal_type": "decrement", "change_by": Decimal(101)},
    {"change_by": Decimal(5), "effective_from": TODAY, "effective_to": TODAY - dt.timedelta(days=1)}])
def test_impossible_appraisals_are_refused(attrs):
    with pytest.raises(ValidationError):
        check(attrs)


@pytest.mark.parametrize("attrs", [
    {"change_by": Decimal(5)}, {"appraisal_type": "decrement", "change_by": Decimal(100)},
    {"appraisal_type": "increment", "change_by": Decimal(150)},
    {"change_by": Decimal(5), "effective_from": TODAY, "effective_to": TODAY}])
def test_possible_appraisals_are_accepted(attrs):
    assert check(dict(attrs))


def test_a_final_salary_replaces_the_percentage():
    accepted = check({"final_salary": Decimal(25000), "change_by": Decimal(9), "appraisal_type": "decrement"})
    assert "change_by" not in accepted and "appraisal_type" not in accepted


@pytest.fixture
def clock(monkeypatch):
    """What apply_on does: run now, or book a one-off task."""
    seen = SimpleNamespace(cancelled=[], booked=[], ran=[])
    monkeypatch.setattr(schedule, "cancel", seen.cancelled.append)
    monkeypatch.setattr(schedule, "timezone", SimpleNamespace(localdate=lambda: TODAY, make_aware=lambda value: value))
    monkeypatch.setattr(schedule.transaction, "on_commit", lambda run: run())
    monkeypatch.setattr(schedule.ClockedSchedule, "objects",
                        SimpleNamespace(get_or_create=lambda **kwargs: (kwargs["clocked_time"], True)))
    monkeypatch.setattr(schedule.PeriodicTask, "objects",
                        SimpleNamespace(update_or_create=lambda **kwargs: seen.booked.append(kwargs)))
    seen.task = SimpleNamespace(name="apply", delay=seen.ran.append)
    return seen


@pytest.mark.parametrize("effective", [None, TODAY, TODAY - dt.timedelta(days=30)])
def test_today_or_earlier_is_applied_at_once(clock, effective):
    assert schedule.apply_on(clock.task, "name_1", 1, effective, "d") == "applied"
    assert (clock.ran, clock.booked, clock.cancelled) == ([1], [], ["name_1"])


def test_a_later_date_is_booked_for_midnight_and_replaces_the_old_booking(clock):
    later = TODAY + dt.timedelta(days=1)
    assert schedule.apply_on(clock.task, "name_1", 1, later, "d") == "scheduled"
    booked = clock.booked[0]
    assert (clock.ran, clock.cancelled, booked["name"]) == ([], ["name_1"], "name_1")
    assert booked["defaults"]["clocked"] == dt.datetime.combine(later, dt.time.min)
    assert (booked["defaults"]["args"], booked["defaults"]["one_off"], booked["defaults"]["enabled"]) == ("[1]", True, True)
