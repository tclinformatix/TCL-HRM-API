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
from ...utils.utils_payroll import sheet_layout, summary
from ...utils.utils_payroll.calculation import families
from ...utils.utils_payroll.deductions import ordering
from ...utils.utils_payroll.payroll_location import (
    RECORD_SNAPSHOT_SELECT, record_department_name, record_designation_title,
    record_location_name, record_location_short_name,
)
from .filters import apply_workforce_filters

#: Runs whose records are not money that moved. Including them inflates every total on
#: every payroll report.
EXCLUDED_RUN_STATUSES = ('CANCELLED',)

SELECT_RELATED = (
    'employee',
    *RECORD_SNAPSHOT_SELECT,
    'payroll_run',
    'payroll_run__pay_period',
)


def records_for(run=None, period=None, params=None, ctx=None, periods=None):
    """``(queryset, filter_labels)`` for the records one report is about.

    Exactly one of ``run``/``period``/``periods`` is expected. Two periods being compared are
    fetched together, so a search finds the same people on both sides. Workforce filters (department,
    designation, employee search) are applied here so every report filters identically, and
    their resolved labels come back for the info section — a stale or cross-company id
    prints as "Unknown" rather than silently reading as "All".

    Pass ``ctx`` from a report the Payroll Records menu also serves. There the records are the
    ones on the reader's screen: their locations, and that page's filters and search in place
    of the workforce ones.
    """
    # Line items feed sheet_values (carried arrears by family) without a query per record.
    queryset = (PayrollRecord.objects.select_related(*SELECT_RELATED)
                .prefetch_related('line_items'))

    if run is not None:
        queryset = queryset.filter(payroll_run=run)
    elif period is not None:
        queryset = queryset.filter(payroll_run__pay_period=period)
    elif periods is not None:
        queryset = queryset.filter(payroll_run__pay_period__in=periods)

    queryset = queryset.exclude(payroll_run__status__in=EXCLUDED_RUN_STATUSES)
    params = params or {}
    if ctx is not None and ctx.restrict_records:
        queryset = ctx.narrow_records(queryset.filter(ctx.record_scope), params)
        _all, labels = apply_workforce_filters(queryset, {})
        labels.update(ctx.record_filter_labels(params))
    else:
        queryset, labels = apply_workforce_filters(queryset, params, snapshot=True)

    return queryset.order_by('employee__employee_id'), labels


def in_date_range(queryset, date_from=None, date_to=None):
    """Records whose pay period *starts* within the dates, so each falls in one range only."""
    if date_from:
        queryset = queryset.filter(payroll_run__pay_period__start_date__gte=date_from)
    if date_to:
        queryset = queryset.filter(payroll_run__pay_period__start_date__lte=date_to)
    return queryset


def effective_location(record):
    """The location an employee was *paid* against in this record.

    Salary location falling back to working location — the rule payroll's own eligibility
    filters use to decide which run an employee belongs to — as it stood when the record was
    calculated. Reading the employee instead would move past runs whenever someone is
    transferred.
    """
    return record_location_short_name(record, 'Unassigned')


def location_full_name(record):
    return record_location_name(record, 'Unassigned')


def department_of(record):
    return record_department_name(record, 'Unassigned')


def designation_of(record):
    return record_designation_title(record, '—')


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


# ---------------------------------------------------------------------------
# The payroll sheet's figures
# ---------------------------------------------------------------------------
#
# The headline figures come from ``sheet_layout.sheet_values`` - what the payroll sheet and
# its PDF/Excel export print - not from the record's cached columns. They differ for an
# earned-basis record: its ``gross_salary`` already has the unpaid days taken out, while the
# sheet shows the contract salary and takes those days off as attendance deductions.

def sheets_for(records):
    """``{record.pk: sheet_values}`` for ``records``, one classifier per company."""
    classifiers = {}
    sheets = {}
    for record in records:
        company = getattr(record.payroll_run, 'company', None)
        classifier = classifiers.get(company)
        if classifier is None:
            classifier = classifiers[company] = families.Classifier(company=company)
        sheets[record.pk] = sheet_layout.sheet_values(
            record, list(record.line_items.all()), classifier)
    return sheets


def monthly_total(sheet):
    """Total Monthly Salary: the sheet's Monthly Salary + Total Benefits."""
    return sheet['monthly_salary'] + sheet['total_benefits']


def attendance_total(sheet):
    return sum((sheet[key] for key, _label in sheet_layout.ATTENDANCE_DEDUCTION_COLUMNS), ZERO)


def deductions_total(sheet):
    """Total Deductions: the attendance columns plus the Other Deductions' Total Adjustment,
    so ``monthly_total - deductions_total`` is Net Payable for every salary basis."""
    return attendance_total(sheet) + sheet['deduction_total']


def net_payable(sheet):
    return sheet['net_payable']


ATTENDANCE_GROUP = 'Attendance'
OTHER_DEDUCTIONS_GROUP = 'Other Deductions'


def deduction_lines(sheets):
    """``[(key, group, label, value(sheet))]`` - the sheet's deduction lines, in its order.

    Absent, Late, Unrecorded (and Other Att. when used), then the compact Other Deductions
    columns: TDS, Mess Fooding, each other regular deduction, Loan, and Advance with every
    family's carried arrears - the same lines as the export's Summary of Salary.
    """
    sheets = list(sheets)
    lines = []
    for key, label in sheet_layout.ATTENDANCE_DEDUCTION_COLUMNS:
        if key == 'att_other' and not any(sheet[key] for sheet in sheets):
            continue
        lines.append((key, ATTENDANCE_GROUP, label, lambda sheet, key=key: sheet[key]))
    deduction_cols = sheet_layout.deduction_columns(sheet['deductions'] for sheet in sheets)
    for key, label, value in sheet_layout.compact_deduction_columns(deduction_cols):
        lines.append((key, OTHER_DEDUCTIONS_GROUP, label,
                      lambda sheet, value=value: value(sheet['deductions'])))
    return lines


def carried_total(sheet):
    """Arrears from earlier payrolls collected this period, of every family."""
    return sum((amount for key, amount in sheet['deductions'].items()
                if key.endswith(':carried')), ZERO)
