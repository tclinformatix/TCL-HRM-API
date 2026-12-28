"""LEV: leave policy rules and year-end carry forward (service_leave_management/models.py)."""

from __future__ import annotations

from types import SimpleNamespace

import pytest
from business_company.models import Company
from django.core.exceptions import ValidationError
from service_leave_management.models import CompanyLeavePolicy


def policy(**values):
    return CompanyLeavePolicy(**{"company": Company(id=1, name="Unit Ltd"), "leave_type": "Annual", "max_carry_forward_percentage": 50, **values})


@pytest.mark.parametrize("percentage, unused, carried", [
    (50, 7, 4), (50, 6, 3), (25, 10, 3), (100, 12, 12), (10, 4, 0), (0, 10, 0), (50, 0, 0), (50, -3, 0)])
def test_carry_forward_days_round_half_up(percentage, unused, carried):
    assert policy(max_carry_forward_percentage=percentage).carry_forward_days(unused) == carried


def test_special_leave_never_carries():
    assert policy(is_special_leave=True, max_carry_forward_percentage=100).carry_forward_days(10) == 0


@pytest.mark.parametrize("cap, carried", [(5, 5), (20, 10), (0, 10), (None, 10)])
def test_earned_leave_respects_its_cap(cap, carried):
    earned = policy(include_earned_leave=True, max_carry_forward_percentage=100, max_earned_leave_balance=cap)
    assert earned.carry_forward_days(10) == carried


@pytest.fixture
def no_other_policies(monkeypatch):
    nothing = SimpleNamespace(exists=lambda: False)
    monkeypatch.setattr(CompanyLeavePolicy, "objects",
                        SimpleNamespace(filter=lambda **_: SimpleNamespace(exclude=lambda **__: nothing)))


def test_earned_and_special_cannot_both_be_set(no_other_policies):
    with pytest.raises(ValidationError, match="Cannot set both"):
        policy(is_special_leave=True, include_earned_leave=True).clean()


@pytest.mark.parametrize("percentage", [-1, 101])
def test_percentage_outside_0_to_100_is_refused(no_other_policies, percentage):
    with pytest.raises(ValidationError, match="between 0 and 100"):
        policy(max_carry_forward_percentage=percentage).clean()


def test_special_leave_is_saved_with_no_carry_forward(no_other_policies):
    special = policy(is_special_leave=True, max_carry_forward_percentage=80)
    special.clean()
    assert special.max_carry_forward_percentage == 0
