"""
Selecting and shaping payroll records for the payroll reports.

Every payroll report answers a question about the same rows — ``PayrollRecord`` for one run
or one pay period — differing only in how they are grouped and which components are shown.
This module owns that selection so the seven report packages do not each restate it, and so
a scoping rule (excluding cancelled runs, resolving an employee's effective location) is
fixed in one place rather than in seven.

The deduction figures come from :mod:`...utils.utils_payroll.summary` and the column order
from :mod:`...utils.utils_payroll.deductions.ordering` — the same modules the record sheet
and the pay-period dashboard use. That is the point: a report and the screen it was printed
from must not be able to disagree.
"""

from decimal import Decimal

from report_engine.formatting import ZERO, to_decimal

from ...models import PayrollRecord
from ...utils.utils_payroll import summary
from ...utils.utils_payroll.deductions import ordering
from .filters import apply_workforce_filters

#: Runs whose records are not money that moved. Including them inflates every total on
#: every payroll report.
EXCLUDED_RUN_STATUSES = ('CANCELLED',)

SELECT_RELATED = (
    'employee',
    'employee__employee_department',
    'employee__employee_designation',
    'employee__employee_salary_location',
    'employee__employee_working_location',
    'payroll_run',
    'payroll_run__pay_period',
)


def records_for(run=None, period=None, params=None):
    """``(queryset, filter_labels)`` for the records one report is about.

    Exactly one of ``run``/``period`` is expected. Workforce filters (department,
    designation, employee search) are applied here so every report filters identically, and
    their resolved labels come back for the info section — a stale or cross-company id
    prints as "Unknown" rather than silently reading as "All".
    """
    queryset = PayrollRecord.objects.select_related(*SELECT_RELATED)

    if run is not None:
        queryset = queryset.filter(payroll_run=run)
    elif period is not None:
        queryset = queryset.filter(payroll_run__pay_period=period)

    queryset = queryset.exclude(payroll_run__status__in=EXCLUDED_RUN_STATUSES)
    queryset, labels = apply_workforce_filters(queryset, params or {})

    return queryset.order_by('employee__employee_id'), labels


def effective_location(record):
    """The location an employee is *paid* against.

    Salary location falling back to working location — the rule payroll's own eligibility
    filters use to decide which run an employee belongs to. Reporting the working location
    instead would place someone under a location that contradicts their run.
    """
    employee = record.employee
    location = employee.employee_salary_location or employee.employee_working_location
    if not location:
        return 'Unassigned'
    return location.short_name or location.name


def location_full_name(record):
    employee = record.employee
    location = employee.employee_salary_location or employee.employee_working_location
    return location.name if location else 'Unassigned'


def department_of(record):
    return getattr(record.employee.employee_department, 'name', None) or 'Unassigned'


def designation_of(record):
    return getattr(record.employee.employee_designation, 'title', None) or '—'


def total_income(record):
    """Gross less attendance deductions — what the sheet calls Total Income.

    Attendance nets into income rather than sitting with the other deductions, which is why
    ``PayrollRecordSerializer.get_total`` deliberately excludes it. Reports have to make the
    same choice or they will not reconcile against the sheet.
    """
    attendance = sum(
        (to_decimal(value) for value in (record.attendance_deductions or {}).values()),
        ZERO,
    )
    return to_decimal(record.gross_salary) - attendance


def employee_row(record):
    """The identity columns every payroll report starts with."""
    return {
        'employee': record.employee.employee_full_name(),
        'employee_code': record.employee.employee_id,
        'department': department_of(record),
        'designation': designation_of(record),
        'location': effective_location(record),
    }


def deduction_columns(run=None, period=None):
    """``[key, ...]`` for the deduction columns, in the order the engine applied them.

    jsonb does not preserve key order, so this is recovered from the line items. Reports
    that lay deductions out as columns must use it, or the printed sheet will disagree with
    the on-screen one column for column.
    """
    if run is not None:
        return ordering.flatten(ordering.deduction_column_order(run))

    if period is None:
        return []

    # A period can hold several runs; merge their orders, first appearance winning, which
    # reproduces the per-run "rank by lowest line-item id" rule across the period.
    from ...models import PayrollRun

    merged = []
    runs = (PayrollRun.objects
            .filter(pay_period=period)
            .exclude(status__in=EXCLUDED_RUN_STATUSES)
            .order_by('created_at'))
    for run in runs:
        for key in ordering.flatten(ordering.deduction_column_order(run)):
            if key not in merged:
                merged.append(key)
    return merged


def deduction_amount(record, key):
    """One deduction's amount on one record, wherever the engine filed it."""
    for field in summary.DEDUCTION_FIELD_BY_FAMILY.values():
        blob = getattr(record, field, None) or {}
        if key in blob:
            return to_decimal(blob[key])
    return ZERO


def totals_for(records):
    """The whole-set totals, from the module the summary endpoint and dashboard use."""
    return summary.summarise(
        PayrollRecord.objects.filter(pk__in=[record.pk for record in records])
    )


def money(value):
    return to_decimal(value).quantize(Decimal('0.01'))
