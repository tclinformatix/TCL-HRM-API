"""OFF: what a resignation or termination form accepts (employee/serializer)."""

from __future__ import annotations

import datetime as dt
from decimal import Decimal
from types import SimpleNamespace

import pytest
from employee.serializer.employee_resignation.employee_resignation_serializer import (
    EmployeeResignationWriteSerializer as Resignation,
)
from employee.serializer.employee_termination.employee_termination_serializer import (
    EmployeeTerminationWriteSerializer as Termination,
)
from rest_framework.exceptions import ValidationError

MOST = Decimal("99999999.99")
MB = 1024 * 1024


@pytest.mark.parametrize("form", [Resignation, Termination])
@pytest.mark.parametrize("days", [None, 0, 30, 365])
def test_a_sensible_notice_period_is_accepted(form, days):
    assert form().validate_actual_notice_period_days(days) == days


@pytest.mark.parametrize("form", [Resignation, Termination])
@pytest.mark.parametrize("days", [-1, 366])
def test_notice_below_zero_or_over_a_year_is_refused(form, days):
    with pytest.raises(ValidationError):
        form().validate_actual_notice_period_days(days)


AMOUNTS = [(Resignation, "validate_payment_in_lieu_amount"), (Termination, "validate_payment_in_lieu_amount"),
           (Termination, "validate_settlement_amount")]


@pytest.mark.parametrize("form, check", AMOUNTS)
@pytest.mark.parametrize("amount", [None, Decimal(0), MOST])
def test_an_amount_from_zero_to_the_maximum_is_accepted(form, check, amount):
    assert getattr(form(), check)(amount) == amount


@pytest.mark.parametrize("form, check", AMOUNTS)
@pytest.mark.parametrize("amount", [Decimal("-0.01"), MOST + Decimal("0.01")])
def test_a_negative_or_impossible_amount_is_refused(form, check, amount):
    with pytest.raises(ValidationError):
        getattr(form(), check)(amount)


FILES = [(Resignation, "validate_resignation_letter"), (Termination, "validate_termination_letter"),
         (Termination, "validate_supporting_documents")]


@pytest.mark.parametrize("form, check", FILES)
@pytest.mark.parametrize("name, size", [("letter.pdf", 1), ("scan.JPG", 10 * MB), ("a.b.docx", 5)])
def test_documents_that_are_accepted(form, check, name, size):
    document = SimpleNamespace(name=name, size=size)
    assert getattr(form(), check)(document) is document


@pytest.mark.parametrize("form, check", FILES)
@pytest.mark.parametrize("name, size", [("virus.exe", 1), ("letter", 1), ("letter.pdf.sh", 1), ("big.pdf", 10 * MB + 1)])
def test_documents_that_are_refused(form, check, name, size):
    with pytest.raises(ValidationError):
        getattr(form(), check)(SimpleNamespace(name=name, size=size))


@pytest.mark.parametrize("form", [Resignation, Termination])
def test_notice_cannot_start_in_the_past_unless_hr_allows_it(form):
    yesterday, today = dt.date.today() - dt.timedelta(days=1), dt.date.today()
    assert form().validate_notice_period_start_date(today) == today
    with pytest.raises(ValidationError):
        form().validate_notice_period_start_date(yesterday)
    assert form(context={"allow_previous_dates": True}).validate_notice_period_start_date(yesterday) == yesterday
    saved = SimpleNamespace(notice_period_start_date=yesterday)
    assert form(instance=saved).validate_notice_period_start_date(yesterday) == yesterday
