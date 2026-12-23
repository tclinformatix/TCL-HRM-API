"""
The payroll sheet's layout, defined once for every surface that prints it.

The client's sheet, left to right:

    General Information | <benefits…> Total Benefits | Monthly Salary
    | Attendance (Work Days, Unrecorded, Absent, Holidays, Late) | Leave
    | Absent/Late Deduction (Absent, Late, Unrecorded, Other Att.) | Gross Salary
    | Other Deductions (TDS [Carried, Current], Mess Fooding [Carried, Current],
      <other regular deductions>, Loan [Carried, Current], Advance [Carried, Current], Total)
    | Net Payable | Remarks

"Monthly Salary" is the contract base salary; "Gross Salary" is what the month actually
earned after attendance (it used to be called Total Income); "Net Payable" used to be Net
Wages. The Other Deductions run in the order deduction policy v2 spends the salary in
(``calculation.waterfall.STAGE_PLANS[2]``), each family's arrears from earlier payrolls
("Carried") just before its current amount.

The PDF and the per-location Excel export both read :func:`sheet_values` and
:func:`deduction_columns`, so the two cannot disagree about what a column holds, and no
column is ever chosen by a guess at its type — that is how allowance keys used to turn up
under Other Deductions and get summed into Total.
"""

from collections import OrderedDict
from decimal import Decimal

from service_payroll.utils.utils_payroll import attendance_rules
from service_payroll.utils.utils_payroll.calculation import families
from service_payroll.utils.utils_payroll.deductions import mess_fooding

ZERO = Decimal('0.00')

# ---------------------------------------------------------------------------
# Labels
# ---------------------------------------------------------------------------

GROUP_GENERAL = 'General Information'
GROUP_BENEFITS = 'Benefits'
GROUP_ATTENDANCE = 'Attendance'
GROUP_LEAVE = 'Leave'
GROUP_ATTENDANCE_DEDUCTION = 'Absent/Late Deduction'
GROUP_OTHER_DEDUCTIONS = 'Other Deductions'

TOTAL_BENEFITS = 'Total Benefits'
MONTHLY_SALARY = 'Monthly Salary'
GROSS_SALARY = 'Gross Salary'
NET_PAYABLE = 'Net Payable'
REMARKS = 'Remarks'
DEDUCTION_TOTAL = 'Total'
DEDUCTION_TOTAL_COMPACT = 'Total Adjustment'

CARRIED = 'Carried'
CURRENT = 'Current'

ABSENT_DEDUCTION = attendance_rules.ATTENDANCE_DEDUCTION_DESCRIPTIONS[attendance_rules.AttendanceStatus.ABSENT]
LATE_DEDUCTION = attendance_rules.ATTENDANCE_DEDUCTION_DESCRIPTIONS[attendance_rules.AttendanceStatus.LATE]
UNRECORDED_DEDUCTION = attendance_rules.ATTENDANCE_DEDUCTION_DESCRIPTIONS[attendance_rules.STATUS_UNRECORDED]

#: ``(key, label)`` of the four attendance-deduction columns, in sheet order.
ATTENDANCE_DEDUCTION_COLUMNS = (
    ('att_absent', 'Absent'),
    ('att_late', 'Late'),
    ('att_unrecorded', 'Unrecorded'),
    ('att_other', 'Other Att.'),
)

#: ``(key, label)`` of the attendance day columns, in sheet order. Leave follows.
ATTENDANCE_DAY_COLUMNS = (
    ('days_work', 'Work Days'),
    ('days_unrecorded', 'Unrecorded'),
    ('days_absent', 'Absent'),
    ('days_holidays', 'Holidays'),
    ('days_late', 'Late'),
)

#: The families that always get a Carried + Current pair, in deduction order, with the
#: label the sheet prints for them.
SPLIT_FAMILIES = (
    (families.TAX, 'TDS'),
    (families.MESS, 'Mess Fooding'),
    (families.LOAN, 'Loan'),
    (families.ADVANCE, 'Advance'),
)


def _d(value):
    try:
        return Decimal(str(value if value not in (None, '') else 0))
    except Exception:
        return ZERO


def _sum(mapping):
    return sum((_d(v) for v in (mapping or {}).values()), ZERO)


# ---------------------------------------------------------------------------
# One record
# ---------------------------------------------------------------------------

def benefits_of(record):
    """``OrderedDict{label: Decimal}`` — every benefit paid on top of Monthly Salary.

    Allowances, then overtime, bonuses and the company-tax-policy top-up. A label that
    appears in two of those (an allowance and a bonus both called "Festival") keeps both
    amounts, the second under ``"<label> (<kind>)"``, so neither is silently merged.
    """
    out = OrderedDict()
    for kind, mapping in (
        (None, record.allowances),
        ('OT', record.overtime),
        ('Bonus', record.bonuses),
        ('Tax Top-up', record.remaining_amount_after_company_tax_policy),
    ):
        for label, amount in (mapping or {}).items():
            amount = _d(amount)
            if amount == ZERO:
                continue
            key = str(label)
            if key in out and kind:
                key = f'{key} ({kind})'
            out[key] = out.get(key, ZERO) + amount
    return out


def attendance_deductions_of(record):
    """``{key: Decimal}`` for the four Absent/Late Deduction columns.

    Whatever the basis, the sheet's identity holds exactly:

        Monthly Salary + Total Benefits - Absent - Late - Unrecorded - Other Att.
            = Gross Salary

    An earned-pay record never deducted its unpaid days - its gross was built from the
    days paid (``earned_base_salary``) - so Absent and Unrecorded come from the
    display-only ``unpaid_attendance`` and Other Att. is whatever else separates the
    contract salary from what was earned: the other unpaid days (half days, unpaid leave,
    days not employed), any penalty but lateness, and the rounding of the daily rate.
    """
    attendance = record.attendance_deductions or {}
    if getattr(record, 'is_earned_basis', False):
        unpaid = record.unpaid_attendance or {}
        late = _d(attendance.get(LATE_DEDUCTION))
        gap = max(ZERO, _d(record.base_salary) + _d(record.total_allowances)
                  - max(ZERO, _d(record.gross_salary) - _sum(attendance)))
        # Shown at what was really withheld: the unpaid day amounts are rate x days at a
        # rounded daily rate, which can exceed the salary actually not paid. Late is a
        # real deduction and is shown in full; absence then unrecorded take what is left.
        remaining = max(ZERO, gap - late)
        absent = min(_d(unpaid.get(ABSENT_DEDUCTION)), remaining)
        unrecorded = min(_d(unpaid.get(UNRECORDED_DEDUCTION)), remaining - absent)
        return {
            'att_absent': absent,
            'att_late': late,
            'att_unrecorded': unrecorded,
            'att_other': remaining - absent - unrecorded,
        }
    absent = _d(attendance.get(ABSENT_DEDUCTION))
    late = _d(attendance.get(LATE_DEDUCTION))
    unrecorded = _d(attendance.get(UNRECORDED_DEDUCTION))
    return {
        'att_absent': absent,
        'att_late': late,
        'att_unrecorded': unrecorded,
        'att_other': max(ZERO, _sum(attendance) - absent - late - unrecorded),
    }


def deduction_values_of(record, line_items=None, classifier=None):
    """``{column key: Decimal}`` for the Other Deductions block.

    Keys: ``'<FAMILY>:carried'`` and ``'<FAMILY>:current'`` for the split families,
    ``'other:<description>'`` for each non-mess regular deduction, and
    ``'<FAMILY>:carried'`` for any other family with arrears collected (attendance, other
    regular, unclassified). Together they sum to everything deducted after attendance.
    """
    carried = families.carried_totals(record, line_items, classifier)
    regular = record.regular_deductions or {}
    mess_current = sum((_d(v) for k, v in regular.items()
                        if mess_fooding.is_mess_fooding_deduction(k)), ZERO)

    values = {
        f'{families.TAX}:carried': carried.get(families.TAX, ZERO),
        f'{families.TAX}:current': _sum(record.tax_deductions),
        f'{families.MESS}:carried': carried.get(families.MESS, ZERO),
        f'{families.MESS}:current': mess_current,
        f'{families.LOAN}:carried': carried.get(families.LOAN, ZERO),
        f'{families.LOAN}:current': _sum(record.loan_deductions),
        f'{families.ADVANCE}:carried': carried.get(families.ADVANCE, ZERO),
        f'{families.ADVANCE}:current': _sum(record.advance_deductions),
    }
    for label, amount in regular.items():
        if mess_fooding.is_mess_fooding_deduction(label):
            continue
        values[f'other:{label}'] = values.get(f'other:{label}', ZERO) + _d(amount)
    for family in (families.ATTENDANCE, families.OTHER_REGULAR, families.UNCLASSIFIED):
        if carried.get(family):
            values[f'{family}:carried'] = carried[family]
    return values


def sheet_values(record, line_items=None, classifier=None):
    """Every figure the sheet prints for one record, keyed by column."""
    benefits = benefits_of(record)
    attendance = attendance_deductions_of(record)
    deductions = deduction_values_of(record, line_items, classifier)
    attendance_total = _sum(record.attendance_deductions)

    return {
        'benefits': benefits,
        'total_benefits': _d(record.total_allowances),
        'monthly_salary': _d(record.base_salary),
        'days_work': record.total_working_days or 0,
        'days_unrecorded': record.days_unrecorded or 0,
        'days_absent': record.days_absent or 0,
        'days_holidays': (record.weekly_holidays or 0) + (record.special_holidays or 0),
        'days_late': record.days_late or 0,
        'leave': dict(record.leave_breakdown or {}),
        **attendance,
        # The month's earnings after attendance — the figure formerly printed as Total
        # Income. Taken from the record, so an earned-pay record is right as well.
        'gross_salary': max(ZERO, _d(record.gross_salary) - attendance_total),
        'deductions': deductions,
        'deduction_total': sum(deductions.values(), ZERO),
        'net_payable': max(ZERO, _d(record.net_salary)),
        # What the summary page adds up: the same figures the row shows, which satisfy the
        # sheet identity for every basis (see attendance_deductions_of).
        'summary_monthly': _d(record.base_salary),
        'summary_attendance': dict(attendance),
        'remarks': record.remarks or '',
        'earned_basis': bool(getattr(record, 'is_earned_basis', False)),
    }


# ---------------------------------------------------------------------------
# Columns for a whole sheet
# ---------------------------------------------------------------------------

def deduction_columns(rows_deductions):
    """``[(key, family label, sub label)]`` for the Other Deductions block of a sheet.

    ``rows_deductions`` is every row's ``sheet_values(...)['deductions']``. The four split
    families always appear; any other column appears only when some row has an amount in
    it, so the common sheet has no empty columns. ``sub label`` is ``Carried``/``Current``
    for a split pair, ``None`` for a single column.
    """
    present = set()
    other_labels = []
    for values in rows_deductions:
        for key, amount in values.items():
            if key.startswith('other:'):
                label = key[len('other:'):]
                if label not in other_labels:
                    other_labels.append(label)
            if _d(amount) != ZERO:
                present.add(key)

    columns = []
    if f'{families.ATTENDANCE}:carried' in present:
        columns.append((f'{families.ATTENDANCE}:carried', 'Attendance', CARRIED))
    for family, label in SPLIT_FAMILIES:
        if family == families.LOAN:
            # The other regular deductions sit with Mess Fooding, ahead of the recoveries.
            if f'{families.OTHER_REGULAR}:carried' in present:
                columns.append((f'{families.OTHER_REGULAR}:carried', 'Other Deductions', CARRIED))
            for other in other_labels:
                columns.append((f'other:{other}', other, None))
        columns.append((f'{family}:carried', label, CARRIED))
        columns.append((f'{family}:current', label, CURRENT))
    if f'{families.UNCLASSIFIED}:carried' in present:
        columns.append((f'{families.UNCLASSIFIED}:carried', 'Unclassified', CARRIED))
    return columns


TAX_CARRIED = f'{families.TAX}:carried'


def compact_deduction_columns(deduction_cols, tax_carried_in_tds=False):
    """The compact Other Deductions block (PDF and Excel): one figure per family, no Carried/Current.

    ``[(column key, label, value(deductions))]``. TDS, Mess Fooding, Loan and each other
    regular deduction show only this month's amount; Advance shows this month's advance
    plus everything carried from earlier payrolls, of every family — so the block still
    adds up to ``deduction_total``.

    ``tax_carried_in_tds`` moves tax arrears from Advance to TDS, as the payroll run export
    and the records page's Summary tab print them.
    """
    def current(key):
        return lambda d: d.get(key, ZERO)

    def tds_and_carried(d):
        return d.get(f'{families.TAX}:current', ZERO) + d.get(TAX_CARRIED, ZERO)

    def advance_and_carried(d):
        return d.get(f'{families.ADVANCE}:current', ZERO) + sum(
            (amount for key, amount in d.items() if key.endswith(':carried')
             and not (tax_carried_in_tds and key == TAX_CARRIED)), ZERO)

    columns = []
    for key, label, sub in deduction_cols:
        if key.startswith('other:'):
            columns.append((key, label, current(key)))
        elif key == f'{families.ADVANCE}:current':
            columns.append((key, label, advance_and_carried))
        elif tax_carried_in_tds and key == f'{families.TAX}:current':
            columns.append((key, label, tds_and_carried))
        elif sub == CURRENT:
            columns.append((key, label, current(key)))
    return columns


def leave_abbreviation(name):
    """``"Casual Leave"`` -> ``"C.L"``; a one-word name is kept as it is."""
    words = str(name).split()
    if len(words) < 2:
        return str(name)
    return '.'.join(word[0].upper() for word in words)


def leave_abbreviations(leave_types):
    """``{leave type: abbreviation}``, two letters of the first word where initials collide
    (Sick Leave and Special Leave -> ``Si.L`` and ``Sp.L``)."""
    short = {name: leave_abbreviation(name) for name in leave_types}
    counts = {}
    for abbreviation in short.values():
        counts[abbreviation] = counts.get(abbreviation, 0) + 1
    for name, abbreviation in short.items():
        words = str(name).split()
        if counts[abbreviation] > 1 and len(words) > 1:
            short[name] = '.'.join([words[0][:2].capitalize()] + [w[0].upper() for w in words[1:]])
    return short


def benefit_columns(rows_benefits):
    """Benefit labels across a sheet, in first-seen order."""
    labels = []
    for benefits in rows_benefits:
        for label in benefits:
            if label not in labels:
                labels.append(label)
    return labels




# ---------------------------------------------------------------------------
# Summary of Salary
# ---------------------------------------------------------------------------

#: ``(label, key)`` of the attendance "Less:" rows of the summary, in sheet order.
SUMMARY_ATTENDANCE_ROWS = (
    ('Less: Absent Deduction', 'att_absent'),
    ('Less: Late Deduction', 'att_late'),
    ('Less: Unrecorded Deduction', 'att_unrecorded'),
    ('Less: Other Attendance Deduction', 'att_other'),
)
SUMMARY_MONTHLY = 'Monthly Salary'
SUMMARY_BENEFITS = 'Add: Total Benefits'
SUMMARY_GROSS = 'Total Gross Salary'
SUMMARY_PAYABLE = 'Total Salary Payable'


class SummaryAccumulator:
    """Per-column totals for the "Summary of Salary" matrix.

    A column is a location (run export) or a (run, location) pair (pay-period export); the
    caller decides. Fed one :func:`sheet_values` dict per record.
    """

    def __init__(self, tax_carried_in_tds=False):
        # See summary_lines: tax arrears under TDS rather than Advance.
        self.tax_carried_in_tds = tax_carried_in_tds
        self.columns = {}
        self.deduction_rows = []  # each row's deductions, to derive the column set

    def add(self, column, values):
        bucket = self.columns.setdefault(column, {
            'monthly': ZERO, 'benefits': ZERO, 'gross': ZERO, 'net': ZERO,
            'attendance': {key: ZERO for _label, key in SUMMARY_ATTENDANCE_ROWS},
            'deductions': {},
        })
        bucket['monthly'] += values['summary_monthly']
        bucket['benefits'] += values['total_benefits']
        bucket['gross'] += values['gross_salary']
        bucket['net'] += values['net_payable']
        for key, amount in values['summary_attendance'].items():
            bucket['attendance'][key] = bucket['attendance'].get(key, ZERO) + amount
        for key, amount in values['deductions'].items():
            bucket['deductions'][key] = bucket['deductions'].get(key, ZERO) + amount
        self.deduction_rows.append(values['deductions'])

    def value(self, column, getter):
        bucket = self.columns.get(column)
        return getter(bucket) if bucket else ZERO

    def rows(self, columns):
        """``([(label, {column: Decimal}, is_total)], formulas)`` in summary order.

        ``formulas`` is ``{label: (plus_labels, minus_labels)}`` for the two total rows, so
        a spreadsheet can write them as live formulas over the rows above.
        """
        def row(getter):
            return {column: self.value(column, getter) for column in columns}

        rows = [
            (SUMMARY_MONTHLY, row(lambda b: b['monthly']), False),
            (SUMMARY_BENEFITS, row(lambda b: b['benefits']), False),
        ]
        attendance_labels = []
        for label, key in SUMMARY_ATTENDANCE_ROWS:
            values = row(lambda b, key=key: b['attendance'].get(key, ZERO))
            # Absent, Late and Unrecorded always show; the catch-all only when used.
            if key == 'att_other' and not any(values.values()):
                continue
            rows.append((label, values, False))
            attendance_labels.append(label)
        rows.append((SUMMARY_GROSS, row(lambda b: b['gross']), True))

        less_labels = []
        for label, keys in summary_lines(deduction_columns(self.deduction_rows),
                                         self.tax_carried_in_tds):
            rows.append((label, row(lambda b, keys=keys: sum(
                (b['deductions'].get(k, ZERO) for k in keys), ZERO)), False))
            less_labels.append(label)
        rows.append((SUMMARY_PAYABLE, row(lambda b: b['net']), True))

        formulas = {
            SUMMARY_GROSS: ([SUMMARY_MONTHLY, SUMMARY_BENEFITS], attendance_labels),
            SUMMARY_PAYABLE: ([SUMMARY_GROSS], less_labels),
        }
        return rows, formulas


def summary_lines(deduction_cols, tax_carried_in_tds=False):
    """Ordered ``[(label, (column keys…))]`` of the "Less:" rows after Total Gross Salary.

    The same figures as the compact table's Other Deductions columns
    (:func:`compact_deduction_columns`): TDS, Mess Fooding, Loan and each other regular
    deduction at this month's amount, and Advance at this month's advance plus everything
    carried from earlier payrolls, of every family. ``tax_carried_in_tds`` puts tax arrears
    under TDS instead, as the compact columns do with the same flag.
    """
    carried = tuple(key for key, _label, _sub in deduction_cols if key.endswith(':carried')
                    and not (tax_carried_in_tds and key == TAX_CARRIED))
    lines = []
    for key, label, sub in deduction_cols:
        if key.startswith('other:'):
            lines.append((f'Less: {label}', (key,)))
        elif key == f'{families.ADVANCE}:current':
            lines.append((f'Less: {label}', (key,) + carried))
        elif tax_carried_in_tds and key == f'{families.TAX}:current':
            lines.append((f'Less: {label}', (key, TAX_CARRIED)))
        elif sub == CURRENT:
            lines.append((f'Less: {label}', (key,)))
    return lines


def excel_formula(plus_labels, minus_labels):
    """A ``write_matrix_table`` formula builder: ``=+a+b-c-d`` over labelled rows."""
    def build(col_letter, row_lookup):
        terms = [f'+{col_letter}{row_lookup[label]}' for label in plus_labels if label in row_lookup]
        terms += [f'-{col_letter}{row_lookup[label]}' for label in minus_labels if label in row_lookup]
        return '=' + ''.join(terms).lstrip('+') if terms else 0
    return build


# ---------------------------------------------------------------------------
# The column model the PDF and Excel employee tables are drawn from
# ---------------------------------------------------------------------------

TEXT = 'text'
DAYS = 'days'
MONEY = 'money'


class Column:
    """One column of the employee table.

    ``group`` is the top header row ("Other Deductions"), ``label`` the second ("Advance"),
    ``sub`` the third ("Carried"). A column with no group stands alone and its label spans
    all three header rows; one with a group but no sub spans the lower two.
    ``value(row)`` reads the export row dict (whose ``'_sheet'`` is :func:`sheet_values`).
    ``formula`` names how a spreadsheet should compute it instead of storing the value.
    """

    def __init__(self, key, label, value, group=None, sub=None, kind=MONEY,
                 total=None, width=(25, 30), formula=None):
        self.key = key
        self.label = label
        self.value = value
        self.group = group
        self.sub = sub
        self.kind = kind
        self.total = (kind == MONEY) if total is None else total
        self.width = width
        self.formula = formula

    def __repr__(self):
        return f'Column({self.key!r})'


def _sheet(row):
    return row.get('_sheet') or {}


def sheet_columns(rows, compact=False, short_leave=False, tax_carried_in_tds=False,
                  include_location=False):
    """Every column of the employee table for ``rows`` (export row dicts), in sheet order.

    ``compact`` gives the layout the PDF and Excel exports print: "Emp.ID", Benefits'
    total as "Total", Other Deductions' total as "Total Adjustment", and one figure per
    deduction family (:func:`compact_deduction_columns`).
    ``short_leave`` abbreviates the leave types ("C.L"), which only the PDF does.
    ``tax_carried_in_tds`` is :func:`compact_deduction_columns`'.
    ``include_location`` adds a Location column after Name, for a table that holds
    several locations' employees (the per-location tables leave it out).
    """
    sheets = [_sheet(row) for row in rows]
    benefit_labels = benefit_columns(s.get('benefits') or {} for s in sheets)
    leave_types = sorted({key for s in sheets for key in (s.get('leave') or {})})
    leave_labels = leave_abbreviations(leave_types) if short_leave else {t: t for t in leave_types}
    deduction_cols = deduction_columns([s.get('deductions') or {} for s in sheets])

    columns = [
        Column('sn', 'S/N', lambda r: r.get('S/N', ''), GROUP_GENERAL, kind=TEXT, width=(12, 14)),
        Column('emp_id', 'Emp.ID' if compact else 'EMP.ID', lambda r: r.get('EMP.ID', ''),
               GROUP_GENERAL, kind=TEXT, width=(30, 35)),
        Column('name', 'Name', lambda r: r.get('Name', ''), GROUP_GENERAL, kind=TEXT, width=(40, 55)),
        *([Column('location', 'Location', lambda r: r.get('Location', ''), GROUP_GENERAL,
                  kind=TEXT, width=(40, 55))] if include_location else []),
        Column('designation', 'Designation', lambda r: r.get('Designation', ''), GROUP_GENERAL,
               kind=TEXT, width=(35, 45)),
        Column('jdate', 'J.Date', lambda r: str(r.get('J.Date', '') or '')[:10], GROUP_GENERAL,
               kind=TEXT, width=(35, 42)),
    ]
    for label in benefit_labels:
        columns.append(Column(
            f'benefit:{label}', label,
            lambda r, label=label: (_sheet(r).get('benefits') or {}).get(label, ZERO),
            GROUP_BENEFITS, width=(30, 38)))
    columns.append(Column('total_benefits', 'Total' if compact else TOTAL_BENEFITS,
                          lambda r: _sheet(r).get('total_benefits', ZERO), GROUP_BENEFITS,
                          width=(35, 45), formula='sum_benefits'))
    columns.append(Column('monthly_salary', MONTHLY_SALARY,
                          lambda r: _sheet(r).get('monthly_salary', ZERO), width=(38, 45)))
    for key, label in ATTENDANCE_DAY_COLUMNS:
        columns.append(Column(key, label, lambda r, key=key: _sheet(r).get(key, 0),
                              GROUP_ATTENDANCE, kind=DAYS, width=(22, 28)))
    for leave_type in leave_types:
        columns.append(Column(
            f'leave:{leave_type}', leave_labels[leave_type],
            lambda r, leave_type=leave_type: (_sheet(r).get('leave') or {}).get(leave_type, 0),
            GROUP_LEAVE, kind=DAYS, width=(18, 22) if short_leave else (14, 18)))
    for key, label in ATTENDANCE_DEDUCTION_COLUMNS:
        columns.append(Column(key, label, lambda r, key=key: _sheet(r).get(key, ZERO),
                              GROUP_ATTENDANCE_DEDUCTION, width=(28, 34)))
    columns.append(Column('gross_salary', GROSS_SALARY,
                          lambda r: _sheet(r).get('gross_salary', ZERO), width=(42, 55),
                          formula='gross_salary'))
    if compact:
        for key, label, value in compact_deduction_columns(deduction_cols, tax_carried_in_tds):
            columns.append(Column(
                f'ded:{key}', label,
                lambda r, value=value: value(_sheet(r).get('deductions') or {}),
                GROUP_OTHER_DEDUCTIONS, width=(28, 34)))
    else:
        for key, label, sub in deduction_cols:
            columns.append(Column(
                f'ded:{key}', label,
                lambda r, key=key: (_sheet(r).get('deductions') or {}).get(key, ZERO),
                GROUP_OTHER_DEDUCTIONS, sub=sub, width=(28, 34)))
    columns.append(Column('deduction_total', DEDUCTION_TOTAL_COMPACT if compact else DEDUCTION_TOTAL,
                          lambda r: _sheet(r).get('deduction_total', ZERO),
                          GROUP_OTHER_DEDUCTIONS, width=(38, 48), formula='sum_deductions'))
    columns.append(Column('net_payable', NET_PAYABLE,
                          lambda r: _sheet(r).get('net_payable', ZERO), width=(40, 50),
                          formula='net_payable'))
    columns.append(Column('remarks', REMARKS, lambda r: _sheet(r).get('remarks', '') or '',
                          kind=TEXT, width=(35, 45)))
    return columns


def header_layout(columns):
    """The three header rows and the cell spans that draw them.

    Returns ``(rows, spans)``: ``rows`` is three lists of labels (``''`` where a span
    covers the cell) and ``spans`` is ``[(first_col, first_row, last_col, last_row)]``,
    zero-based, in the form both ReportLab's ``SPAN`` and openpyxl's ``merge_cells``
    take after adjusting for their own origin.
    """
    count = len(columns)
    rows = [[''] * count for _ in range(3)]
    spans = []

    index = 0
    while index < count:
        column = columns[index]
        if column.group is None:
            rows[0][index] = column.label
            spans.append((index, 0, index, 2))
            index += 1
            continue
        end = index
        while end + 1 < count and columns[end + 1].group == column.group:
            end += 1
        rows[0][index] = column.group
        if end > index:
            spans.append((index, 0, end, 0))

        inner = index
        while inner <= end:
            col = columns[inner]
            if col.sub is None:
                rows[1][inner] = col.label
                spans.append((inner, 1, inner, 2))
                inner += 1
                continue
            last = inner
            while (last + 1 <= end and columns[last + 1].sub is not None
                   and columns[last + 1].label == col.label):
                last += 1
            rows[1][inner] = col.label
            if last > inner:
                spans.append((inner, 1, last, 1))
            for k in range(inner, last + 1):
                rows[2][k] = columns[k].sub
            inner = last + 1
        index = end + 1
    return rows, spans
