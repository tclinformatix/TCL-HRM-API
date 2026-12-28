"""DED/WF: exact fits, caps, texts and earlier months' arrears."""

from __future__ import annotations

import datetime as dt
from decimal import Decimal
from types import SimpleNamespace

import pytest
from service_payroll import models as pay_models
from service_payroll.utils.utils_payroll import attendance_rules as rules
from service_payroll.utils.utils_payroll.calculation import waterfall as wf
from unit_fakes import rule, table

from .attendance_deductions_test import LATE_RULE, PERIOD, RATE, company_rules
from .deduction_order_test import item, tax


def test_the_explanation_shows_the_sum():
    _amount, explanation, formula = rules.deduction_for(rule(50), RATE, 2)
    assert formula == "1000.00 (daily salary) x 50% x 2 (day(s)) = 1000.00"
    assert "earns 50% of the daily wage" in explanation and "so 50% of it is deducted" in explanation
    _amount, explanation, formula = rules.deduction_for(LATE_RULE, RATE, 7)
    assert formula == "1000.00 x 1 x 100% x 2 = 2000.00" and "Penalty Days: 2 |" in explanation


@pytest.mark.parametrize("a_rule", [rule(0), LATE_RULE])
def test_no_wage_means_no_line(a_rule):
    assert rules.deduction_for(a_rule, 0, 9) is None


def lines(budget, **days):
    found = rules.build_attendance_line_items(RATE, days, company_rules(), PERIOD, budget=budget)
    return [(i["amount"], "Capped" in i["explanation"]) for i in found]


@pytest.mark.parametrize("budget, expected", [
    (1500, [(1000, False), (500, True)]), (2000, [(1000, False), (1000, False)]), (1000, [(1000, False)]),
    (0, []), (None, [(1000, False), (1000, False)])])
def test_the_cap_is_shared_between_the_lines(budget, expected):
    assert lines(budget, days_absent=1, days_late=3) == expected


def test_a_rule_without_a_percentage_pays_the_whole_day():
    assert rules.pay_percentage_for(rule(pay_percentage=None)) == 100
    assert rules.pay_percentage_for(None) == 100


def test_every_new_company_rule_is_complete():
    for spec in rules.default_rule_specs(None):
        if spec["status"] != "late":
            assert (spec["is_active"], spec["occurrence_threshold"], spec["penalty_days"],
                    spec["penalty_percentage"]) == (True, 1, 1, 100), spec["status"]
    own = SimpleNamespace(late_days_threshold=None, late_days_amount=1, late_penalty_percentage=100,
                          allow_late_penalty=False)
    assert next(s for s in rules.default_rule_specs(own) if s["status"] == "late")["occurrence_threshold"] == 1


def test_holidays_and_leave_are_fixed_paid_days():
    result = rules.earned_pay(30000, 1000, {"weekly_holidays": 4, "special_holidays": 2, "days_on_leave": 3,
                                            "days_on_leave_unpaid": 1}, company_rules(), PERIOD)
    assert result["pay_rates"][rules.SHEET_FIXED_PAID_DAYS] == 8


def test_a_half_day_is_still_paid_when_absences_use_up_the_salary():
    result = rules.earned_pay(30000, 1000, {"days_absent": 30, "days_half_day": 1}, company_rules(), PERIOD)
    assert result["earned_base"] == 500


def test_no_salary_earns_nothing():
    assert rules.earned_pay(None, None, {"days_present": 30}, company_rules(), PERIOD)["earned_base"] == 0


@pytest.mark.parametrize("start, end, per_day", [(1, 30, 1000), (1, 1, 30000), (2, 1, 0)])
def test_the_daily_wage_follows_the_period_length(monkeypatch, start, end, per_day):
    monkeypatch.setattr(pay_models.PayrollSettings, "objects", table())
    period = SimpleNamespace(start_date=dt.date(2026, 6, start), end_date=dt.date(2026, 6, end))
    assert rules.daily_rate(SimpleNamespace(employee_company=None), SimpleNamespace(salary_amount=30000), period) == per_day


def test_an_exact_fit_is_not_a_shortfall():
    state = wf.WaterfallState(net_salary=1000)
    kept = wf.apply_stage([item("Loan", 1000)], state)
    assert not state.carry_forward and "explanation" not in kept[0]


def test_a_part_paid_line_drops_its_old_formula():
    state = wf.WaterfallState(net_salary=400)
    assert wf.apply_stage([item("Loan", 1000, formula="old")], state)[0]["formula"] is None
    assert state.carry_forward


def test_nothing_carried_leaves_no_arrear():
    state = wf.WaterfallState(net_salary=0)
    state.carry("Loan", Decimal(0), family="LOAN")
    assert state.outstanding == {} and state.outstanding_families == {}


def test_shortfalls_are_remembered_per_loan_and_family():
    state = wf.WaterfallState(net_salary=0)
    seven, eight = SimpleNamespace(pk=7), SimpleNamespace(pk=8)
    wf.apply_stage([item("Loan", 100, loan=seven), item("Loan", 50, loan=eight), item("Loan", 25, loan=seven)],
                   state, family="LOAN")
    assert [(a["source_id"], a["amount"]) for a in state.outstanding_sources["Outstanding Loan"]] == [(7, 125), (8, 50)]
    assert state.outstanding_families == {"Outstanding Loan": "LOAN"}


def test_an_advance_and_a_loan_with_the_same_number_stay_apart():
    state = wf.WaterfallState(net_salary=0)
    same = SimpleNamespace(pk=1)
    wf.apply_stage([item("Recovery", 100, loan=same), item("Recovery", 40, advance=same)], state)
    assert [a["source_type"] for a in state.outstanding_sources["Outstanding Recovery"]] == ["LOAN", "ADVANCE"]


def test_tax_waits_once_something_earlier_went_short():
    state = wf.WaterfallState(net_salary=500, carry_forward=True)
    outcome = wf.apply_tax_stage([tax(100)], state)
    assert (outcome["tax_paid"], outcome["line_items"], state.net_salary) == (0, [], 500)


def test_a_short_tax_stops_later_deductions():
    state = wf.WaterfallState(net_salary=40)
    outcome = wf.apply_tax_stage([tax(100)], state)
    assert state.carry_forward and outcome["line_items"][0]["amount"] == 40
    assert outcome["line_items"][0]["formula"] is None


def test_a_zero_tax_row_is_kept():
    state = wf.WaterfallState(net_salary=1000)
    assert [i["amount"] for i in wf.apply_tax_stage([tax(0)], state)["line_items"]] == [0]


class Ledger:
    def __init__(self):
        self.asked = []

    def consume(self, _state, _type, families, latch):
        self.asked.append((None if families is None else next(iter(families)), latch))
        return [item(f"Arrear {len(self.asked)}", 0)]


def collect(gross, version, loan=0):
    ledger = Ledger()
    result = wf.run_deduction_waterfall(gross=gross, version=version, attendance_items=[], regular_items=[],
                                        tax_items=[], loan_items=[item("Loan", loan)] if loan else [],
                                        advance_items=[], ledger=ledger)
    return ledger.asked, result


def test_old_arrears_are_collected_family_by_family_in_order():
    asked, result = collect(1000, 2)
    assert [family for family, _latch in asked] == ["ATTENDANCE", "TAX", "MESS", "OTHER_REGULAR", "LOAN", "ADVANCE",
                                                    "UNCLASSIFIED"]
    assert all(latch for _family, latch in asked) and len(result.arrears) == 7


def test_the_old_order_collects_everything_once_at_the_end():
    assert collect(1000, 1)[0] == [(None, False)]


def test_no_arrear_is_collected_after_the_salary_is_gone():
    assert collect(0, 2)[0] == []
    assert [family for family, _latch in collect(100, 2, loan=500)[0]] == ["ATTENDANCE", "TAX", "MESS",
                                                                          "OTHER_REGULAR", "LOAN"]


def test_late_penalty_uses_its_own_days_and_percentage():
    half_of_two_days = rule(100, rules.MODE_THRESHOLD, penalty_days=2, penalty_percentage=50)
    assert rules.deduction_for(half_of_two_days, RATE, 6)[0] == 2000
    assert rules.deduction_for(rule(100, rules.MODE_THRESHOLD, penalty_days="0.5"), RATE, 3)[0] == 500
