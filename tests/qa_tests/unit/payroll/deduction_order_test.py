"""WF: who is paid first when the salary cannot cover everything (calculation/waterfall.py)."""

from __future__ import annotations

from decimal import Decimal
from types import SimpleNamespace

import pytest
from service_payroll.utils.utils_payroll.calculation import waterfall as wf


def item(description, amount, **extra):
    return {"description": description, "amount": Decimal(amount), **extra}


def tax(amount, kind="MONTHLY-TAX-DEDUCTION"):
    return {"description": "Monthly Tax", "amount": Decimal(amount), "line_item_type": kind}


def run(gross, *, attendance=0, regular=0, taxed=0, loan=0, advance=0, version=2):
    one = lambda name, value: [item(name, value)] if value else []  # noqa: E731
    return wf.run_deduction_waterfall(
        gross=gross, version=version, attendance_items=one("Absent Deduction", attendance),
        regular_items=one("Uniform", regular), tax_items=[tax(taxed)] if taxed else [],
        loan_items=one("Loan", loan), advance_items=one("Advance Recovery", advance))


@pytest.mark.parametrize("gross", [0, 1, 999, 1000, 2500, 4999, 5000, 100000])
@pytest.mark.parametrize("version", [1, 2])
def test_no_money_is_created_or_lost(gross, version):
    result = run(gross, attendance=1000, regular=1000, taxed=1000, loan=1000, advance=1000, version=version)
    state = result.state
    assert state.net_salary >= 0
    assert state.total_deductions + state.net_salary == gross
    assert state.total_deductions + state.total_outstanding == 5000


@pytest.mark.parametrize("gross, paid_tax, paid_loan", [(1500, 500, 0), (2500, 1000, 500)])
def test_salary_runs_out_in_the_agreed_order(gross, paid_tax, paid_loan):
    result = run(gross, attendance=1000, taxed=1000, loan=1000, advance=1000)
    assert result.tax_paid == paid_tax
    assert sum(i["amount"] for i in result.loan) == paid_loan and result.advance == []
    assert result.state.outstanding["Outstanding Advance Recovery"] == 1000


@pytest.mark.parametrize("version, survives", [(1, "regular"), (2, "tax")])
def test_policy_version_decides_tax_against_other_deductions(version, survives):
    result = run(1000, regular=1000, taxed=1000, version=version)
    assert (result.tax_paid == 1000) == (survives == "tax")
    assert bool(result.regular) == (survives == "regular")


def test_unknown_version_uses_the_current_order():
    assert wf.plan_for(99) == wf.plan_for(wf.CURRENT_POLICY_VERSION)


def test_part_paid_item_says_what_is_carried():
    result = run(400, loan=1000)
    assert result.loan[0]["amount"] == 400 and "carried forward" in result.loan[0]["explanation"]
    assert result.state.outstanding == {"Outstanding Loan": 600.0}


def test_two_shortfalls_with_the_same_name_both_stay_owed():
    state = wf.WaterfallState(net_salary=0)
    wf.apply_stage([item("Advance Recovery", 300), item("Advance Recovery", 200)], state)
    assert state.outstanding["Outstanding Advance Recovery"] == 500.0 and state.total_outstanding == 500


def test_carried_loan_remembers_which_loan_it_came_from():
    state = wf.WaterfallState(net_salary=100)
    wf.apply_stage([item("Loan", 300, loan=SimpleNamespace(pk=7))], state)
    assert state.outstanding_sources["Outstanding Loan"] == [{"source_type": "LOAN", "source_id": 7, "amount": 200.0}]


def test_only_monthly_tax_rows_are_withheld():
    state = wf.WaterfallState(net_salary=5000)
    outcome = wf.apply_tax_stage([tax(900, "TAX-EXEMPTION"), tax(100)], state)
    assert (outcome["tax_paid"], state.net_salary) == (100, 4900)
    assert len(outcome["line_items"]) == 2


def test_record_fields_hold_what_was_actually_paid():
    fields = wf.paid_dicts(run(1500, taxed=1000, advance=1000))
    assert fields["tax_deductions"] == {"Monthly Tax": 1000.0}
    assert fields["advance_deductions"] == {"Advance Recovery": 500.0}


def test_no_tax_field_when_the_company_has_tax_off():
    assert wf.paid_dicts(run(1000), tax_enabled=False)["tax_deductions"] == {}
