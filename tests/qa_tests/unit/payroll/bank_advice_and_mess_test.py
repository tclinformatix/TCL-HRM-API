"""BANK: what the bank is told to pay, and how one mess deduction is split between sheets."""

from __future__ import annotations

from decimal import Decimal
from types import SimpleNamespace

import pytest
from django.core.exceptions import ValidationError as DjangoValidationError
from mess_fooding.util import mess_fooding_payroll_collection_util as mess
from report_engine.formatting import amount_in_words, fmt_lakh
from rest_framework.exceptions import ValidationError
from service_payroll.utils.bank_advice_templates import generation, placeholders
from unit_fakes import table

REFUSED = (ValidationError, DjangoValidationError)


def owed(*amounts):
    return [SimpleNamespace(employee_id=n, outstanding=Decimal(value)) for n, value in enumerate(amounts, 1)]


def test_with_nothing_typed_everyone_is_paid_what_is_owed():
    assert generation._clean_line_amounts(owed("100", "250.50")) == {1: Decimal("100.00"), 2: Decimal("250.50")}


def test_a_typed_part_payment_is_used():
    assert generation._clean_line_amounts(owed("100", "50"), {"1": "40.25", 2: ""}) == {1: Decimal("40.25"), 2: 50}


@pytest.mark.parametrize("typed, reason", [
    ({"1": "100.01"}, "owed"), ({"1": "0"}, "more than zero"), ({"1": "-1"}, "more than zero"),
    ({"1": "1.001"}, "two decimals"), ({"1": "abc"}, "number"), ({"1": "NaN"}, "number"), ({"9": "1"}, "not on this")])
def test_a_wrong_amount_never_reaches_the_bank(typed, reason):
    with pytest.raises(REFUSED, match=reason):
        generation._clean_line_amounts(owed("100"), typed)


@pytest.mark.parametrize("value, words", [
    (0, "Taka Zero Only"), (19, "Taka Nineteen Only"), (40, "Taka Forty Only"), (100, "Taka One Hundred Only"),
    (2083301, "Taka Twenty Lakh Eighty Three Thousand Three Hundred One Only"), (10 ** 7, "Taka One Crore Only"),
    ("12.50", "Taka Twelve and Fifty Paisa Only"), (-5, "Minus Taka Five Only")])
def test_amount_in_words(value, words):
    assert amount_in_words(value) == words


def test_international_words():
    assert amount_in_words(2000000, currency="USD", number_format="INTERNATIONAL") == "USD Two Million Only"


@pytest.mark.parametrize("value, shown", [(999, "999.00"), (1000, "1,000.00"), (2083301, "20,83,301.00"),
                                          (-100000, "-1,00,000.00"), (None, ""), ("n/a", "n/a")])
def test_lakh_grouping(value, shown):
    assert fmt_lakh(value) == shown


def test_placeholders_are_filled_and_typos_reported():
    text, unknown = placeholders.resolve("{{ company_name }} {{bank_name}}{{oops}}{% x %}", {"company_name": "Acme"})
    assert (text, unknown) == ("Acme {% x %}", {"oops"})
    assert placeholders.resolve(None, {}) == ("", set())


def split(charged, collected):
    return mess._allocate_per_employee_header(
        {key: Decimal(value) for key, value in charged.items()}, {key: Decimal(value) for key, value in collected.items()})


def test_one_deduction_is_split_in_proportion():
    assert split({(1, "E1"): 300, (2, "E1"): 100}, {"E1": 200}) == {("E1", 1): 150, ("E1", 2): 50}


@pytest.mark.parametrize("collected", ["100.00", "0.01", "99.99"])
def test_no_paisa_is_lost_or_made(collected):
    shares = split({(1, "E1"): 1, (2, "E1"): 1, (3, "E1"): 1}, {"E1": collected})
    assert sum(shares.values()) == Decimal(collected)


@pytest.mark.parametrize("charged, collected", [({(1, "E1"): 100}, {}), ({(1, "E1"): 0}, {"E1": 50})])
def test_nothing_to_split(charged, collected):
    assert split(charged, collected) == {}


def test_totals_per_sheet():
    charged = {(1, "E1"): Decimal(100), (1, "E2"): Decimal(100), (2, "E2"): Decimal(100)}
    collected = {"E1": Decimal(100), "E2": Decimal(100)}
    assert mess._allocate_per_header(charged, collected) == {1: 150, 2: 50}


def test_only_the_mess_line_is_counted_as_mess_money(monkeypatch):
    from service_payroll.models import PayrollRecord

    rows = [("E1", {"Mess Fooding": "120.5", "Uniform": 10}), ("E2", None), ("E3", {"mess fooding": "x"})]
    monkeypatch.setattr(PayrollRecord, "objects",
                        SimpleNamespace(filter=lambda **_: SimpleNamespace(values_list=lambda *_a: table(*rows).all())))
    assert mess._collected_per_employee(None) == {"E1": Decimal("120.50")}
