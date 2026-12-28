"""RULE: which attendance rule applies, and which debt an old arrear belongs to."""

from __future__ import annotations

import datetime as dt
from types import SimpleNamespace

import pytest
from django.core.exceptions import ValidationError
from service_payroll.models import AttendancePayrollRule
from service_payroll.utils.utils_payroll import attendance_rules as rules
from service_payroll.utils.utils_payroll.calculation import families, waterfall
from unit_fakes import rule

JAN, MAY = dt.date(2026, 1, 1), dt.date(2026, 5, 1)


def scoped(pk, location=None, department=None, start=JAN, status="absent"):
    return rule(pk=pk, location_id=location, department_id=department, effective_from=start, status=status)


COMPANY, SITE, TEAM, BOTH = scoped(9), scoped(8, location=1), scoped(7, department=1), scoped(6, location=1, department=1)


@pytest.mark.parametrize("candidates, winner", [
    ([COMPANY], 9), ([COMPANY, SITE], 8), ([SITE, TEAM], 7), ([TEAM, BOTH, SITE, COMPANY], 6),
    ([scoped(2, start=MAY), scoped(3, start=JAN)], 2), ([scoped(2), scoped(3)], 3)])
def test_the_narrowest_then_newest_rule_wins(monkeypatch, candidates, winner):
    for order in (candidates, candidates[::-1]):
        chain = SimpleNamespace(filter=lambda *_a, _rows=order, **_k: chain_of(_rows))
        monkeypatch.setattr(AttendancePayrollRule, "objects", chain)
        assert rules.resolve_rules(1, 1, 1, MAY)["absent"].pk == winner


def chain_of(rows):
    """Every filter is SQL (tested by the developers); this test is about choosing between the matches."""
    return type("Chain", (list,), {"filter": lambda self, *_a, **_k: self})(rows)


def test_each_status_is_chosen_on_its_own(monkeypatch):
    found = [COMPANY, scoped(5, status="half_day"), SITE]
    monkeypatch.setattr(AttendancePayrollRule, "objects", SimpleNamespace(filter=lambda *_a, **_k: chain_of(found)))
    cache: dict = {}
    assert {s: r.pk for s, r in rules.resolve_rules(1, 1, 1, MAY, cache).items()} == {"absent": 8, "half_day": 5}
    monkeypatch.setattr(AttendancePayrollRule, "objects", None)  # a second employee must not ask again
    assert rules.resolve_rules(1, 1, 1, MAY, cache)["absent"].pk == 8


def test_rules_a_new_company_starts_with():
    specs = {spec["status"]: spec for spec in rules.default_rule_specs(None, MAY)}
    late = specs["late"]
    assert specs["absent"]["pay_percentage"] == 0 and late["is_active"] is False
    assert (late["occurrence_threshold"], late["penalty_days"], late["penalty_percentage"]) == (3, 1, 80)
    unpaid = specs[rules.STATUS_ON_LEAVE_UNPAID]
    assert (unpaid["pay_percentage"], unpaid["effective_from"]) == (0, MAY)
    free = set(specs) - {"absent", "late", rules.STATUS_ON_LEAVE_UNPAID}
    assert len(free) == 6 and all(specs[status]["pay_percentage"] == 100 for status in free)


def test_a_company_keeps_its_own_late_settings():
    own = SimpleNamespace(late_days_threshold=4, late_days_amount="0.5", late_penalty_percentage=60, allow_late_penalty=True)
    late = next(spec for spec in rules.default_rule_specs(own) if spec["status"] == "late")
    assert (late["occurrence_threshold"], float(late["penalty_days"]), late["penalty_percentage"], late["is_active"]) == (
        4, 0.5, 60, True)


@pytest.mark.parametrize("values, costs", [
    ({"pay": 99}, True), ({"pay": 100}, False),
    ({"pay": 100, "mode": rules.MODE_THRESHOLD}, True), ({"mode": rules.MODE_THRESHOLD, "penalty_days": 0}, False),
    ({"mode": rules.MODE_THRESHOLD, "penalty_percentage": 0}, False)])
def test_a_rule_that_costs_nothing_is_known(values, costs):
    assert rule(**values).deducts_anything is costs


@pytest.mark.parametrize("values", [
    {"pay": -1}, {"pay": 101}, {"mode": rules.MODE_THRESHOLD, "threshold": 0},
    {"mode": rules.MODE_THRESHOLD, "penalty_days": -1}, {"mode": rules.MODE_THRESHOLD, "penalty_percentage": 101},
    {"effective_from": MAY, "effective_to": JAN}])
def test_impossible_rules_are_refused(values):
    with pytest.raises(ValidationError):
        rule(**values).clean()


@pytest.fixture
def classifier():
    return families.Classifier(loan_names={"House Loan"}, deduction_names={"Uniform"})


@pytest.mark.parametrize("key, family", [
    ("Outstanding Monthly Tax", "TAX"), ("Paid Outstanding Advance Recovery", "ADVANCE"),
    ("Outstanding mess fooding ", "MESS"), ("Outstanding Attendance Deduction", "ATTENDANCE"),
    ("Outstanding House Loan", "LOAN"), ("Outstanding House Loan (adjusted for salary advance #4)", "LOAN"),
    ("Outstanding Uniform", "OTHER_REGULAR"), ("Something old", "UNCLASSIFIED"), (None, "UNCLASSIFIED")])
def test_an_arrear_is_filed_by_its_name(classifier, key, family):
    assert classifier.for_arrears_key(key) == family


def test_a_recorded_family_beats_the_source_and_the_name(classifier):
    key = "Outstanding Uniform"
    loan = {key: [{"source_type": waterfall.SOURCE_LOAN}]}
    assert classifier.for_arrears_key(key, {key: "MESS"}, loan) == "MESS"
    assert classifier.for_arrears_key(key, {key: "NONSENSE"}, loan) == "LOAN"
    assert classifier.for_arrears_key(key, None, {key: [{"source_type": waterfall.SOURCE_ADVANCE}]}) == "ADVANCE"


def test_collected_arrears_are_split_without_losing_money(classifier):
    record = SimpleNamespace(outstanding_deductions={"Paid Outstanding Uniform": 500, "Paid Outstanding Monthly Tax": "250.50",
                                                     "Paid Outstanding House Loan": 0})
    totals = families.carried_totals(record, line_items=[], classifier=classifier)
    assert {family: float(total) for family, total in totals.items()} == {"OTHER_REGULAR": 500, "TAX": 250.5}
