"""ADV: how much salary can be paid early (service_payroll/utils/utils_salary_advance)."""

from __future__ import annotations

import datetime as dt
from decimal import Decimal
from types import SimpleNamespace

import pytest
from rest_framework.exceptions import ValidationError
from service_payroll import models as pay_models
from service_payroll.utils.utils_salary_advance import (
    loan_adjustments,
    outstanding_skips,
    utils_advance_headroom,
    utils_advance_recovery_period,
)
from service_payroll.utils.utils_salary_advance.utils_advance_headroom import AdvanceHeadroom
from unit_fakes import table

JULY = SimpleNamespace(pk=7, period_name="July 2026", start_date=dt.date(2026, 7, 1), end_date=dt.date(2026, 7, 31))
JUNE = SimpleNamespace(pk=6, start_date=dt.date(2026, 6, 1), end_date=dt.date(2026, 6, 30))
AUGUST = SimpleNamespace(pk=8, start_date=dt.date(2026, 8, 1), end_date=dt.date(2026, 8, 31))


def advance(status="APPROVED", amount=5000, remaining=None, disbursed=0, installments=1, installment=0, start=JULY):
    return SimpleNamespace(pk=1, status=status, advance_amount=amount, disbursed_amount=disbursed,
                           remaining_balance=amount if remaining is None else remaining,
                           recovery_installments=installments, installment_amount=installment, recovery_start_period=start)


@pytest.fixture
def limit(monkeypatch):
    """limit(basic, net, *open_advances, carried=0) -> the evaluated headroom."""
    def evaluate(basic, net, *open_advances, carried=0, scenario=None, recoverable=True):
        found = table(*open_advances).all()
        monkeypatch.setattr(AdvanceHeadroom, "_open_advances", lambda _self: found)
        monkeypatch.setattr(AdvanceHeadroom, "effective_loan_adjustments", lambda _self: {})
        monkeypatch.setattr(AdvanceHeadroom, "loans", lambda _self: [])
        monkeypatch.setattr(utils_advance_headroom, "get_salary_structure_for_period",
                            lambda *_a: SimpleNamespace(salary_amount=basic))
        monkeypatch.setattr(utils_advance_recovery_period, "is_valid_recovery_start", lambda *_a: recoverable)
        scenario = scenario or sorted(utils_advance_headroom.projection_module.FORECAST_SCENARIOS)[0]
        answer = {"scenario": scenario, "net": net, "carried_forward_total": carried, "pay_period": {"name": "July 2026"},
                  "reason": "No salary structure"}
        monkeypatch.setattr(utils_advance_headroom, "NetPayProjection",
                            lambda *_a: SimpleNamespace(run=lambda: answer))
        return AdvanceHeadroom(SimpleNamespace(pk=1), JULY).evaluate()
    return evaluate


@pytest.mark.parametrize("basic, net, most, because", [
    (20000, 30000, 20000, "BASIC"), (30000, 18000, 18000, "NET"), (20000, 20000, 20000, "BASIC"),
    (30000, "18000.99", 18000, "NET"), (30000, -500, 0, "NET")])
def test_the_lower_of_basic_and_net_is_the_limit(limit, basic, net, most, because):
    room = limit(basic, net)["headroom"]
    assert (room["max_requestable"], room["binding_constraint"]) == (Decimal(most), because)


def test_other_open_advances_use_up_the_limit(limit):
    room = limit(20000, 18000, advance(amount=5000), advance(amount=3000))["headroom"]
    assert (room["basic_headroom"], room["net_cap"], room["max_requestable"]) == (12000, 10000, 10000)


def test_a_paid_out_advance_is_already_in_the_projected_net(limit):
    room = limit(30000, 18000, advance("DISBURSED", 5000))["headroom"]
    assert (room["basic_headroom"], room["net_cap"]) == (25000, 18000)


def test_a_part_paid_advance_counts_once(limit):
    """10,000 agreed, 4,000 paid out: payroll already sees 4,000, the other 6,000 is still to come."""
    room = limit(30000, 20000, advance("PARTIALLY_DISBURSED", 10000, remaining=4000, disbursed=4000))["headroom"]
    assert (room["basic_headroom"], room["net_cap"]) == (20000, 14000)


@pytest.mark.parametrize("other, taken", [
    (advance(start=AUGUST), 0), (advance(start=JUNE), 0), (advance(start=None), 0),
    (advance(amount=9000, installments=3, installment=3000, start=JUNE), 3000),
    (advance(amount=9000, remaining=1000, installments=3, installment=3000, start=JUNE), 1000)])
def test_only_what_this_month_recovers_counts(limit, other, taken):
    assert limit(20000, 90000, other)["headroom"]["same_period_advances"] == taken


def test_more_committed_than_the_basic_gives_zero_not_a_negative(limit):
    room = limit(4000, 3000, advance(amount=5000))["headroom"]
    assert (room["basic_headroom"], room["net_cap"], room["max_requestable"]) == (0, 0, 0)


def test_a_salary_already_short_has_nothing_to_advance(limit):
    assert limit(20000, 15000, carried="0.01")["headroom"]["max_requestable"] == 0


def test_no_limit_is_given_when_the_salary_cannot_be_forecast(limit):
    result = limit(20000, 15000, scenario="SOMETHING_ELSE")
    assert result["headroom"] is None
    assert AdvanceHeadroom.refusal_message(result, 1) == "No salary structure"


def test_a_closed_month_cannot_recover_an_advance(limit):
    result = limit(20000, 15000, recoverable=False)
    assert (result["scenario"], result["headroom"]) == ("INVALID_PERIOD", None)


@pytest.mark.parametrize("basic, net, asked, reason", [
    (20000, 30000, 20000, None), (20000, 30000, "20000.01", "basic salary of 20,000.00"),
    (30000, 18000, 18000, None), (30000, 18000, 18001, "projected net salary for July 2026 is 18,000.00")])
def test_asking_for_more_than_the_limit_is_refused(limit, basic, net, asked, reason):
    message = AdvanceHeadroom.refusal_message(limit(basic, net), asked)
    assert message is None if reason is None else reason in message


@pytest.mark.parametrize("asked, refused", [(15000, False), (15001, True)])
def test_the_basic_only_check(limit, asked, refused):
    limit(20000, 0, advance(amount=5000))
    assert bool(AdvanceHeadroom(SimpleNamespace(pk=1), JULY).refusal(asked, check_net=False)) == refused


@pytest.mark.parametrize("installments, created, cutover, capped", [
    (1, 5, None, True), (2, 5, None, False), (1, 5, 5, True), (1, 4, 5, False), (1, None, 5, False)])
def test_which_advances_follow_the_new_limit(settings_value, installments, created, cutover, capped):
    settings_value(cutover)
    row = SimpleNamespace(recovery_installments=installments, created_at=created)
    assert utils_advance_headroom.is_capped_advance(row) == capped


@pytest.fixture
def settings_value(monkeypatch):
    return lambda value: monkeypatch.setattr(utils_advance_headroom, "single_period_cutover", lambda: value)


def test_two_advances_on_one_loan_keep_the_lower_instalment():
    merged = loan_adjustments.merge({}, 5, "900", 1)
    loan_adjustments.merge(merged, 5, 400, 2)
    loan_adjustments.merge(merged, 5, 600, 3)
    assert merged == {5: (Decimal("400.00"), 2)}


@pytest.mark.parametrize("raw, parsed", [
    (None, {}), ("", {}), ([], {}), ([{"loan": "3", "amount": "10.5"}], {3: Decimal("10.50")}),
    ('[{"loan": 3, "amount": 0}]', {3: Decimal(0)})])
def test_loan_adjustments_are_read(raw, parsed):
    assert loan_adjustments.parse(raw) == parsed


@pytest.mark.parametrize("raw", ["{", {"loan": 1}, [{"loan": 1}], [{"loan": "x", "amount": 1}], [{"loan": 1, "amount": "x"}],
                                 [{"loan": 1, "amount": -1}], [None]])
def test_bad_loan_adjustments_are_refused_not_crashed(raw):
    with pytest.raises(ValidationError):
        loan_adjustments.parse(raw)


@pytest.mark.parametrize("wanted, message", [
    ({5: Decimal(1000)}, None), ({5: Decimal("1000.01")}, "cannot exceed"), ({6: Decimal(1)}, "Only this employee's loans")])
def test_an_adjustment_fits_the_employees_own_loan(monkeypatch, wanted, message):
    loan = SimpleNamespace(pk=5, remaining_balance=1000, loan_type=SimpleNamespace(loan_name="House"))
    monkeypatch.setattr(pay_models.EmployeeLoan, "objects", table(loan))
    if message is None:
        assert loan_adjustments.validate(None, wanted) == wanted
    else:
        with pytest.raises(ValidationError, match=message):
            loan_adjustments.validate(None, wanted)


def test_skipped_arrears_survive_a_save_and_reload():
    skips = {(2, "Outstanding Tax", ""), (1, "Outstanding Loan", "LOAN:4")}
    assert outstanding_skips.from_saved(outstanding_skips.to_saved(skips)) == skips


@pytest.mark.parametrize("raw, parsed", [
    (None, set()), ('[{"run": "2", "key": "Tax"}]', {(2, "Tax", "")}),
    ([{"run": 2, "key": "Tax", "source": None}], {(2, "Tax", "")})])
def test_skips_are_read(raw, parsed):
    assert outstanding_skips.parse(raw) == parsed


@pytest.mark.parametrize("raw", ["{", {}, [{"run": 1}], [{"run": "x", "key": "a"}], [{"run": 1, "key": 5}],
                                 [{"run": 1, "key": "a", "source": 9}], ["text"]])
def test_bad_skips_are_refused_not_crashed(raw):
    with pytest.raises(ValidationError):
        outstanding_skips.parse(raw)
