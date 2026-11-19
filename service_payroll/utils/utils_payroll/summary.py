"""
Adding up a set of payroll records.

Every money component on ``PayrollRecord`` except ``base_salary`` and the four cached
totals is a ``JSONField`` holding ``{description: amount}`` — ``allowances``,
``overtime``, ``bonuses``, and each of the six deduction families. They are dicts because
the descriptions are per-company configuration, not columns.

That means **they cannot be aggregated in SQL**. ``records.aggregate(Sum('overtime'))``
is not a slow way to get the answer, it is a ``FieldError`` — which is what
``get_payroll_summary`` did for every field it reported, on every call, so the endpoint
had never once returned a summary. ``total_overtime`` and ``total_bonuses``, which it also
summed, are not fields on the model at all.

So the sums are done in Python over the JSON, and the scalar columns
(``base_salary``/``gross_salary``/``total_deductions``/``net_salary``) in SQL where they
belong. The deduction families are reported separately and in
:data:`..deductions.ordering.DEDUCTION_FAMILY_ORDER` order, so a summary reconciles
against the record sheet column by column.
"""

from decimal import Decimal, InvalidOperation

from django.db.models import Sum

from service_payroll.utils.utils_payroll.deductions.ordering import (
    ATTENDANCE_FAMILY, REGULAR_FAMILY, TAX_FAMILY,
    LOAN_FAMILY, ADVANCE_FAMILY, OUTSTANDING_FAMILY,
    DEDUCTION_FAMILY_ORDER,
)

ZERO = Decimal('0.00')

#: The record field each deduction family is stored in, keyed by family.
DEDUCTION_FIELD_BY_FAMILY = {
    ATTENDANCE_FAMILY: 'attendance_deductions',
    REGULAR_FAMILY: 'regular_deductions',
    TAX_FAMILY: 'tax_deductions',
    LOAN_FAMILY: 'loan_deductions',
    ADVANCE_FAMILY: 'advance_deductions',
    OUTSTANDING_FAMILY: 'outstanding_deductions',
}

#: Earnings JSON fields, in the order the sheet shows them.
EARNING_FIELDS = ('allowances', 'overtime', 'bonuses')


def _to_decimal(value):
    try:
        return Decimal(str(value))
    except (InvalidOperation, ValueError, TypeError):
        # Deliberately skipped rather than raised: these blobs are hand-editable from the
        # record sheet, and one unparseable cell must not take down a whole summary.
        return ZERO


def sum_json_field(records, field):
    """Total one ``{description: amount}`` field across ``records``."""
    return sum(
        (_to_decimal(amount)
         for record in records
         for amount in (getattr(record, field, None) or {}).values()),
        ZERO,
    )


def breakdown_json_field(records, field):
    """Per-description subtotals of one JSON field across ``records``."""
    totals = {}
    for record in records:
        for description, amount in (getattr(record, field, None) or {}).items():
            totals[description] = totals.get(description, ZERO) + _to_decimal(amount)
    return totals


def deduction_totals(records):
    """Per-family deduction totals, in the order the waterfall applies them."""
    return {
        family: sum_json_field(records, DEDUCTION_FIELD_BY_FAMILY[family])
        for family in DEDUCTION_FAMILY_ORDER
    }


def earning_totals(records):
    return {field: sum_json_field(records, field) for field in EARNING_FIELDS}


def summarise(queryset):
    """
    Summarise a ``PayrollRecord`` queryset.

    Returns the shape ``PayrollSummarySerializer`` expects. ``total_deductions`` is the
    record's own cached column, which — unlike the per-family figures below it — includes
    attendance. See ``PayrollRecordSerializer.get_total`` for why the sheet's headline
    figure deliberately excludes it.
    """
    records = list(queryset)
    scalars = queryset.aggregate(
        gross=Sum('gross_salary'),
        earned_gross=Sum('earned_gross'),
        deductions=Sum('total_deductions'),
        net=Sum('net_salary'),
        allowances=Sum('total_allowances'),
    )
    earnings = earning_totals(records)
    deductions = deduction_totals(records)

    return {
        'total_employees': len(records),
        'total_gross_pay': scalars['gross'] or ZERO,
        'total_earned_gross': scalars['earned_gross'] or ZERO,
        'total_deductions': scalars['deductions'] or ZERO,
        'total_net_pay': scalars['net'] or ZERO,
        'total_allowances': scalars['allowances'] or ZERO,
        'total_overtime': earnings['overtime'],
        'total_bonuses': earnings['bonuses'],
        'total_attendance_deductions': deductions[ATTENDANCE_FAMILY],
        'total_regular_deductions': deductions[REGULAR_FAMILY],
        'total_tax_deductions': deductions[TAX_FAMILY],
        'total_loan_deductions': deductions[LOAN_FAMILY],
        'total_advance_deductions': deductions[ADVANCE_FAMILY],
        'total_outstanding_deductions': deductions[OUTSTANDING_FAMILY],
    }
