"""
Bulk upload spec: Payroll Records — update one payroll run's records from a file.

Replaces `PayrollRecordViewSet.export_template` / `bulk_update_from_excel`, a hand-rolled
pandas pair that built a ~40-column sheet, read it back by column *name* and, for any
name it did not recognise, filed the value under allowances.

**One template per run.** A run's columns are data: one per allowance, bonus, overtime
type, attendance deduction, loan and advance its records actually hold. So this spec
overrides `for_context` to resolve its columns from `params['payroll_run_id']`, which the
records sheet sends with both the template download and the upload. Every column is
declared with its family, so nothing is ever guessed on the way back in.

**What can change is exactly what the records sheet lets an operator change**: the base
salary ("Monthly Salary"), the four editable day counts, the earnings, the attendance, loan
and advance deductions, and remarks. Regular and tax deductions are system owned —
recalculated on every save — so they are shown read-only, as are the totals.

**A blank cell keeps the record's current value.** The old upload read a blank as 0,
which zeroed whatever an operator cleared by accident.

Each row is applied through `PayrollUtils.update_payroll_record_calculation`, the same
path as saving a row on the sheet: the same rounding, the same echo detection, the same
deduction waterfall. The run's totals are recalculated once, after the import.
"""
import copy
import re
from decimal import Decimal

from bulk_operations.registry import register_spec
from bulk_operations.spec import (
    KIND_DECIMAL,
    KIND_INT,
    KIND_TEXT,
    BulkUploadSpec,
    ColumnSpec,
)
from bulk_operations.utils.audit import log_bulk_action
from rest_framework.response import Response
from service_payroll.models import PayrollRecord, PayrollRun
from service_payroll.utils.utils_payroll.calculation import families
from service_payroll.utils.utils_payroll.salary_edit_permission import (
    can_edit_monthly_salary, salary_changed)
from service_payroll.utils.utils_payroll.deductions import ordering
from service_payroll.utils.utils_payroll.payroll_location import (
    RECORD_SNAPSHOT_SELECT,
    record_designation_title,
)

FEATURE = 'payroll-run-management'

#: Run statuses whose records may still change — the same rule the records sheet and
#: `update_payroll_record_calculation` apply.
EDITABLE_RUN_STATUSES = ('DRAFT', 'CALCULATED', 'FINALIZED')

MONEY_FORMAT = '#,##0'

#: The record's money dicts, in sheet order: `(field, label, editable)`. The label
#: disambiguates a header when two families hold the same name.
EARNING_FAMILIES = (
    ('allowances', 'Allowance', True),
    ('overtime', 'Overtime', True),
    ('bonuses', 'Bonus', True),
    ('remaining_amount_after_company_tax_policy', 'Tax Benefit', True),
)
#: In the order the salary is spent (deduction policy v2): TDS, Mess Fooding and the other
#: regular deductions, loan, advance. Each is preceded by a read-only "Carried" column -
#: what this record collected for that family from earlier payrolls.
DEDUCTION_FAMILIES = (
    (ordering.TAX_FAMILY, 'Tax', False),
    (ordering.REGULAR_FAMILY, 'Deduction', False),
    (ordering.LOAN_FAMILY, 'Loan', True),
    (ordering.ADVANCE_FAMILY, 'Advance', True),
)
#: ``{deduction field: (carried family, header)}`` for the Carried reference columns.
CARRIED_COLUMNS = {
    ordering.TAX_FAMILY: ((families.TAX,), 'TDS Carried'),
    ordering.REGULAR_FAMILY: ((families.MESS, families.OTHER_REGULAR, families.ATTENDANCE,
                               families.UNCLASSIFIED), 'Deductions Carried'),
    ordering.LOAN_FAMILY: ((families.LOAN,), 'Loan Carried'),
    ordering.ADVANCE_FAMILY: ((families.ADVANCE,), 'Advance Carried'),
}
ATTENDANCE_FAMILY = (ordering.ATTENDANCE_FAMILY, 'Attendance', True)
#: Earned pay's unpaid days (Absent Deduction, ...): shown beside the attendance deductions
#: as the sheet shows them, read-only - they are derived from the day counts and never
#: deducted, so there is nothing to type.
UNPAID_FAMILY = ('unpaid_attendance', 'Unpaid', False)
#: The one unpaid amount an operator may type over; the rest are derived from the day counts.
ABSENT_UNPAID = ('unpaid_attendance', 'Absent Deduction')

#: Editable day counts: `(key, header, PayrollRecord field)`.
DAY_COLUMNS = (
    ('days_present', 'Present'),
    ('days_half_day', 'Half Day'),
    ('days_absent', 'Absent'),
    ('days_late', 'Late'),
)


def _slug(text):
    return re.sub(r'[^a-z0-9]+', '_', str(text).lower()).strip('_') or 'item'


def _amount(value):
    return None if value in (None, '') else Decimal(str(value))


def _number(value):
    """A stored amount as a plain number, so every template format writes it as one."""
    return float(Decimal(str(value or 0)))


class PayrollRecordBulkUploadSpec(BulkUploadSpec):
    key = 'payroll-record'
    feature = FEATURE
    label = 'Payroll Records'
    description = ("Update one payroll run's records - attendance, earnings and "
                   "deductions - from a file. One row per employee.")

    instructions = (
        'One row per employee of this payroll run. Do not add or remove employees here - '
        'use Add Employees on the run.',
        'Grey columns are for reference and are ignored on upload: identity, Work Days, '
        'Leave, Unrecorded, the other unpaid days (Half Day, Unrecorded and the like), regular '
        'and tax deductions (recalculated by the system) and the totals. The Absent Deduction '
        'can be typed over; leave it unchanged to have it priced from the Absent count.',
        'Monthly Salary is the contract base salary. Gross Salary is Monthly Salary plus Total '
        'Benefits less the unpaid days (Absent, Unrecorded, ...); Net Payable is Gross Salary less '
        'the Other Deductions. Change the day counts to change the pay.',
        'Other Deductions run in the order the salary is spent: TDS, Mess Fooding and other '
        'deductions, Loan, Advance. Each "Carried" column is what this month collected for '
        'that deduction from earlier payrolls; it is for reference.',
        'A blank cell keeps the current value. Type 0 to clear an amount.',
        'Present + Half Day + Late + Absent + Leave cannot exceed Work Days.',
        'Amounts are whole taka; a fraction of .5 or more rounds up.',
        'Every row is recalculated when imported, exactly as if it were saved on the '
        'records sheet, and the run totals are refreshed afterwards.',
    )

    unique_within_file = (('employee_id',),)
    prepopulates = True

    #: The columns every run shares. `for_context` adds the run's own between them.
    columns = (
        ColumnSpec('employee_id', 'Employee ID', KIND_TEXT, required=True, locked=True, width=16),
        ColumnSpec('employee_name', 'Name', KIND_TEXT, locked=True, width=28),
        ColumnSpec('designation', 'Designation', KIND_TEXT, locked=True, width=22),
        ColumnSpec('base_salary', 'Monthly Salary', KIND_DECIMAL, width=14,
                   number_format=MONEY_FORMAT,
                   help_text='The monthly base salary. Blank keeps the current value.'),
        ColumnSpec('total_working_days', 'Work Days', KIND_INT, locked=True, width=10),
        *(ColumnSpec(key, header, KIND_INT, width=10,
                     help_text='Days. Blank keeps the current value.')
          for key, header in DAY_COLUMNS),
        ColumnSpec('days_on_leave', 'Leave', KIND_INT, locked=True, width=10),
        ColumnSpec('days_unrecorded', 'Unrecorded', KIND_INT, locked=True, width=12),
        ColumnSpec('total_benefits', 'Total Benefits', KIND_DECIMAL, locked=True, width=14,
                   number_format=MONEY_FORMAT),
        ColumnSpec('total_income', 'Gross Salary', KIND_DECIMAL, locked=True, width=14,
                   number_format=MONEY_FORMAT),
        ColumnSpec('deduction_total', 'Total Deductions', KIND_DECIMAL, locked=True, width=14,
                   number_format=MONEY_FORMAT),
        ColumnSpec('net_salary', 'Net Payable', KIND_DECIMAL, locked=True, width=14,
                   number_format=MONEY_FORMAT),
        ColumnSpec('remarks', 'Remarks', KIND_TEXT, width=30),
    )

    #: The previous layout's headers. "Gross Salary" was the base salary then and is the
    #: earnings-after-attendance figure now, so an old file is refused rather than read.
    legacy_headers = ('Gross Pay', 'Total Income', 'Net Wages')
    legacy_headers_message = (
        'This file was made from the previous Payroll Records template (it has Gross Pay / '
        'Total Income / Net Wages columns). The sheet layout has changed: "Gross Salary" '
        'is now the earnings after attendance and the base salary is "Monthly Salary". '
        'Download a fresh template and enter the changes there.'
    )

    #: `{column key: (record field, description)}` for the run's own money columns. Set on
    #: the bound copy `for_context` returns; empty on the registered instance.
    money_columns = {}

    # ── Run resolution ───────────────────────────────────────────────────────

    def _run(self, ctx):
        if '_run' not in ctx.cache:
            run_id = str((ctx.params or {}).get('payroll_run_id') or '').strip()
            if not run_id:
                raise ValueError('Open the bulk update from a payroll run - payroll_run_id is required.')
            run = (PayrollRun.objects.select_related('pay_period')
                   .filter(pk=run_id, company=ctx.company).first()) if run_id.isdigit() else None
            if run is None:
                raise ValueError(f'Payroll run {run_id} was not found in this company.')
            ctx.cache['_run'] = run
        return ctx.cache['_run']

    def _records(self, ctx):
        """The run's records, by lowercased employee ID - the whole run, as the sheet shows it."""
        if '_records' not in ctx.cache:
            records = (PayrollRecord.objects
                       .filter(payroll_run=self._run(ctx))
                       .select_related('employee', *RECORD_SNAPSHOT_SELECT)
                       .order_by('employee__employee_id'))
            ctx.cache['_records'] = {
                str(record.employee.employee_id).strip().lower(): record for record in records
            }
        return ctx.cache['_records']

    # ── Columns for one run ──────────────────────────────────────────────────

    def for_context(self, ctx):
        run = self._run(ctx)
        records = list(self._records(ctx).values())
        order = ordering.deduction_column_order(run)

        def names_in(field):
            held = set()
            for record in records:
                held.update((getattr(record, field, None) or {}).keys())
            # Deductions in the order the engine applied them, as the sheet shows them;
            # earnings, and anything the line items do not rank, alphabetically after.
            ranked = [name for name in order.get(field, []) if name in held]
            return ranked + sorted(held - set(ranked))

        base_headers = {column.header.lower() for column in self.columns}
        all_families = EARNING_FAMILIES + (UNPAID_FAMILY, ATTENDANCE_FAMILY) + DEDUCTION_FAMILIES
        name_count = {}
        for field, _label, _editable in all_families:
            for name in names_in(field):
                name_count[name.lower()] = name_count.get(name.lower(), 0) + 1

        money_columns = {}
        used_keys = {column.key for column in self.columns}

        def family_columns(family_specs, carried=False):
            built = []
            for field, label, editable in family_specs:
                if carried and field in CARRIED_COLUMNS:
                    key = f'carried__{field}'
                    used_keys.add(key)
                    built.append(ColumnSpec(
                        key, CARRIED_COLUMNS[field][1], KIND_DECIMAL, locked=True, width=14,
                        number_format=MONEY_FORMAT,
                        help_text='Collected this month for this deduction from earlier '
                                  'payrolls; shown for reference.',
                    ))
                for name in names_in(field):
                    header = name
                    if name_count[name.lower()] > 1 or name.lower() in base_headers:
                        header = f'{name} ({label})'
                    key = f'{field}__{_slug(name)}'
                    suffix = 2
                    while key in used_keys:
                        key = f'{field}__{_slug(name)}_{suffix}'
                        suffix += 1
                    used_keys.add(key)
                    money_columns[key] = (field, name)
                    # The Absent Deduction is the one unpaid amount that can be typed over.
                    column_editable = editable or (field, name) == ABSENT_UNPAID
                    built.append(ColumnSpec(
                        key, header, KIND_DECIMAL, locked=not column_editable, width=14,
                        number_format=MONEY_FORMAT,
                        help_text=('' if column_editable else
                                   'Recalculated by the system on every save; shown for reference.'),
                    ))
            return built

        base = {column.key: column for column in self.columns}
        # The sheet's layout: benefits and their total, Monthly Salary, attendance,
        # the Absent/Late Deduction block, Gross Salary, Other Deductions, Net Payable.
        identity = [base[key] for key in ('employee_id', 'employee_name', 'designation')]
        days = ([base['total_working_days'], base['days_unrecorded']]
                + [base[key] for key, _header in DAY_COLUMNS] + [base['days_on_leave']])
        columns = (
            identity
            + family_columns(EARNING_FAMILIES)
            + [base['total_benefits'], base['base_salary']]
            + days
            + family_columns((UNPAID_FAMILY, ATTENDANCE_FAMILY))
            + [base['total_income']]
            + family_columns(DEDUCTION_FAMILIES, carried=True)
            + [base['deduction_total'], base['net_salary'], base['remarks']]
        )

        bound = copy.copy(self)
        bound.columns = tuple(columns)
        bound.money_columns = money_columns
        return bound

    # ── Template ─────────────────────────────────────────────────────────────

    def prepopulate(self, ctx):
        rows = []
        classifier = families.Classifier(company=self._run(ctx).company)
        for record in self._records(ctx).values():
            carried = families.carried_totals(record, list(record.line_items.all()), classifier)
            attendance_total = sum(
                (Decimal(str(value or 0)) for value in (record.attendance_deductions or {}).values()),
                Decimal('0'),
            )
            row = {
                'employee_id': record.employee.employee_id,
                'employee_name': record.employee.employee_full_name(),
                'designation': record_designation_title(record),
                'base_salary': _number(record.base_salary),
                'total_working_days': record.total_working_days or 0,
                'days_on_leave': record.days_on_leave or 0,
                'days_unrecorded': record.days_unrecorded or 0,
                'total_benefits': _number(record.total_allowances),
                'total_income': _number(max(Decimal('0'), Decimal(str(record.gross_salary or 0)) - attendance_total)),
                'deduction_total': _number(Decimal(str(record.total_deductions or 0)) - attendance_total),
                'net_salary': _number(record.net_salary),
                'remarks': record.remarks or '',
            }
            for key, _header in DAY_COLUMNS:
                row[key] = getattr(record, key) or 0
            for key, (field, name) in self.money_columns.items():
                row[key] = _number((getattr(record, field, None) or {}).get(name, 0))
            for field, (carried_families, _header) in CARRIED_COLUMNS.items():
                row[f'carried__{field}'] = _number(sum(
                    (carried.get(family, Decimal('0')) for family in carried_families),
                    Decimal('0')))
            rows.append(row)
        return rows

    # ── Validate ─────────────────────────────────────────────────────────────

    def _editable_record(self, ctx, employee_code, errors=None):
        """The row's record, or None with the reason added to `errors` (or raised)."""
        def fail(message, field_name=None):
            if errors is None:
                raise ValueError(message)
            errors.add(message, field_name)

        run = self._run(ctx)
        if run.status not in EDITABLE_RUN_STATUSES:
            fail(f'Payroll run "{run.run_name}" is {run.get_status_display().lower()}; '
                 f'its records can no longer be changed.')
            return None

        record = self._records(ctx).get(str(employee_code or '').strip().lower())
        if record is None:
            fail(f'Employee ID "{employee_code}" has no record in payroll run "{run.run_name}".',
                 'employee_id')
            return None
        if record.is_paid:
            fail(f'{record.employee.employee_id} has already been paid; the record cannot change.',
                 'employee_id')
            return None
        return record

    def validate_row(self, ctx, row, errors):
        record = self._editable_record(ctx, row.get('employee_id'), errors)
        if record is None:
            return row

        for key, header in DAY_COLUMNS:
            if row.get(key) is not None and row[key] < 0:
                errors.add(f'{header} cannot be negative.', key)

        if salary_changed(row.get('base_salary'), record.base_salary):
            if '_can_edit_salary' not in ctx.cache:
                ctx.cache['_can_edit_salary'] = can_edit_monthly_salary(
                    getattr(ctx.request_stub, 'user', None))
            if not ctx.cache['_can_edit_salary']:
                errors.add('You do not have permission to change Monthly Salary.', 'base_salary')

        money_keys = ['base_salary'] + [
            key for key, (field, _name) in self.money_columns.items()
            if not self.column(key).locked
        ]
        for key in money_keys:
            value = row.get(key)
            if value is not None and value < 0:
                errors.add(f'{self.column(key).header} cannot be negative.', key)

        # The day counts that will be saved: the row's, or the record's where it is blank.
        days = {key: (row[key] if row.get(key) is not None else getattr(record, key) or 0)
                for key, _header in DAY_COLUMNS}
        counted = sum(days.values()) + (record.days_on_leave or 0)
        if counted > (record.total_working_days or 0):
            errors.add(
                f'Present ({days["days_present"]}), Half Day ({days["days_half_day"]}), '
                f'Late ({days["days_late"]}), Absent ({days["days_absent"]}) and Leave '
                f'({record.days_on_leave or 0}) add up to {counted}, more than the '
                f'{record.total_working_days or 0} working days in this pay period.',
                'days_present',
            )

        row['employee_id'] = record.employee.employee_id
        return row

    # ── Commit ───────────────────────────────────────────────────────────────

    def _record_data(self, record, row):
        """The sheet-save payload: the record as stored, with the row's non-blank values on top."""
        data = {
            'id': record.pk,
            'base_salary': record.base_salary,
            'remarks': record.remarks or '',
            'total_working_days': record.total_working_days or 0,
            'days_on_leave': record.days_on_leave or 0,
        }
        for key, _header in DAY_COLUMNS:
            data[key] = getattr(record, key) or 0
        for field, _label, _editable in (EARNING_FAMILIES + (UNPAID_FAMILY, ATTENDANCE_FAMILY)
                                         + DEDUCTION_FAMILIES):
            data[field] = dict(getattr(record, field, None) or {})

        changes = {}

        def apply(target, key, header, new, old):
            if new is None or new == old:
                return
            target[key] = new
            changes[header] = {'old': str(old), 'new': str(new)}

        apply(data, 'base_salary', 'Monthly Salary', _amount(row.get('base_salary')),
              Decimal(str(record.base_salary or 0)))
        for key, header in DAY_COLUMNS:
            new = row.get(key)
            apply(data, key, header, None if new is None else int(new), getattr(record, key) or 0)
        if row.get('remarks') is not None:
            apply(data, 'remarks', 'Remarks', str(row['remarks']), record.remarks or '')

        for key, (field, name) in self.money_columns.items():
            if self.column(key).locked:
                continue  # system owned: recalculated, never taken from the file
            old = Decimal(str((getattr(record, field, None) or {}).get(name, 0) or 0))
            new = _amount(row.get(key))
            if new is not None and new != old:
                data[field][name] = float(new)
                changes[self.column(key).header] = {'old': str(old), 'new': str(new)}

        return data, changes

    def commit_row(self, ctx, normalized):
        # Re-checked here: the run or the record can change between review and import.
        record = self._editable_record(ctx, normalized.get('employee_id'))
        record = PayrollRecord.objects.select_related('employee').get(pk=record.pk)
        label = f'{record.employee.employee_id} - {record.employee.employee_full_name()}'

        data, changes = self._record_data(record, normalized)
        if not changes:
            return record, f'{label} (no changes)'

        # Imported here: utils_payroll imports half the payroll app.
        from service_payroll.utils.utils_payroll.utils_payroll import PayrollUtils
        result = PayrollUtils.update_payroll_record_calculation(data)
        if isinstance(result, Response):
            raise ValueError((result.data or {}).get('error') or 'The record could not be updated.')

        if ctx.job is not None:
            log_bulk_action(ctx.job, 'UPDATE', result, changes={
                'employee_id': record.employee.employee_id,
                'updated_fields': changes,
                'source': 'bulk_upload',
            })
        return result, label

    def after_commit(self, ctx, created):
        # Once for the whole file, as the old upload did after its loop.
        from service_payroll.utils.utils_payroll.utils_payroll import PayrollUtils
        PayrollUtils._recalculate_payroll_run_totals(self._run(ctx))


payroll_record_bulk_spec = register_spec(PayrollRecordBulkUploadSpec())
