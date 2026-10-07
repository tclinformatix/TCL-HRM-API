"""
Bulk upload spec: Bonus Record.

One row raises one bonus for one employee (by Employee ID) of one bonus type
(by code). Every created record starts PENDING and goes through the normal
approve / reject endpoints. Replaces the one-off
`BonusRecordViewSet.download_template_file` / `bulk_add_bonus_records` pair,
which created records already APPROVED.

Rows are scoped to the uploader's locations: the engine checks the company at
upload time, and the location scope is resolved from the username —
`ctx.job.requested_by_username` inside a job body, or
`ctx.cache[SCOPE_USERNAME_CACHE_KEY]`, which the viewset fills when it builds
a template.
"""
import logging

from bulk_operations.registry import register_spec
from bulk_operations.spec import (
    KIND_DATE,
    KIND_DECIMAL,
    KIND_LOOKUP,
    KIND_TEXT,
    BulkUploadSpec,
    CellRule,
    ColumnSpec,
    ReferenceSpec,
    RowErrors,
)
from bulk_operations.utils.audit import log_bulk_action
from employee.models import EmployeeBasicInformation
from service_payroll.models import BonusType, EmployeeSalaryStructure, PayPeriod
from service_payroll.serializers import BonusRecordCreateSerializer
from service_payroll.utils.utils_bonuses.utils_bonus_record import notify_bonus_deciders
from system_manager.utils.private_user_data import PrivateUserData

logger = logging.getLogger(__name__)

FEATURE = 'bonus-records'

#: `ctx.cache` key holding the requesting username during template builds.
SCOPE_USERNAME_CACHE_KEY = 'scope_username'

#: Template formulas look values up on these reference sheets by position:
#: column A is the label a dropdown offers, then each `ReferenceSpec.columns`
#: entry in order. Keep them in step with the references below.
EMPLOYEE_SHEET = "'Ref - Employees'!$A:$D"           # D: salary
BONUS_TYPE_SHEET = "'Ref - Bonus Types'!$A:$F"       # D: calc type, E: percentage, F: default amount

#: Template column letters the formulas refer to — see `columns`.
#: A: Employee ID · B: Salary · C: Bonus Type Code · D: Bonus Amount
#: An employee without a salary has an empty reference cell, which a bare
#: VLOOKUP turns into 0 — hence the explicit blank check.
SALARY_FORMULA = (
    '=IF(A{row}="","",IFERROR('
    f'IF(VLOOKUP(A{{row}},{EMPLOYEE_SHEET},4,FALSE)="","",'
    f'--VLOOKUP(A{{row}},{EMPLOYEE_SHEET},4,FALSE)),""))'
)

#: Mirrors `BonusRecord.calculate_bonus_amount`, as the UI's auto-fill does:
#: PERCENTAGE is that share of the salary, anything else the type's default
#: amount, both rounded to whole units. Blank when it can't be worked out
#: (no salary, no default amount), leaving the user to type the amount.
BONUS_AMOUNT_FORMULA = (
    '=IF(OR(A{row}="",C{row}=""),"",IFERROR('
    f'IF(VLOOKUP(C{{row}},{BONUS_TYPE_SHEET},4,FALSE)="PERCENTAGE",'
    f'ROUND(B{{row}}*VLOOKUP(C{{row}},{BONUS_TYPE_SHEET},5,FALSE)/100,0),'
    f'IF(--VLOOKUP(C{{row}},{BONUS_TYPE_SHEET},6,FALSE)>0,'
    f'ROUND(--VLOOKUP(C{{row}},{BONUS_TYPE_SHEET},6,FALSE),0),"")),""))'
)


def _scoped_employees(ctx):
    """The company's employees in the uploader's working locations."""
    if '_location_ids' not in ctx.cache:
        username = (
            getattr(ctx.job, 'requested_by_username', '')
            if ctx.job is not None
            else ctx.cache.get(SCOPE_USERNAME_CACHE_KEY, '')
        )
        location_ids = set()
        if username:
            _companies, locations = PrivateUserData._get_user_company_and_location_by_username(username)
            location_ids = {location.id for location in locations}
        ctx.cache['_location_ids'] = location_ids
    return EmployeeBasicInformation.objects.filter(
        employee_company=ctx.company,
        employee_working_location_id__in=ctx.cache['_location_ids'],
    )


def _employee_rows(ctx):
    """Active scoped employees with their monthly salary, as the UI's breakdown shows it."""
    employees = list(_scoped_employees(ctx).filter(employee_status='Active').order_by('employee_id'))
    salaries = {}
    assignments = (
        EmployeeSalaryStructure.objects
        .filter(employee__in=employees, is_active=True)
        .select_related('salary_structure', 'employee__employee_company')
    )
    for assignment in assignments:
        salaries.setdefault(assignment.employee_id, assignment.salary_amount)
    for employee in employees:
        salary = salaries.get(employee.pk)
        yield {
            'code': employee.employee_id,
            'name': employee.employee_full_name(),
            'salary': f'{salary:.2f}' if salary else '',
        }


class BonusRecordBulkUploadSpec(BulkUploadSpec):
    key = 'bonus-record'
    feature = FEATURE
    label = 'Bonus Record'
    description = 'Raise bonuses for employees — one row per bonus. Records are created pending approval.'

    instructions = (
        'Employee ID, Bonus Type Code, Bonus Amount, Bonus Date and Pay Period are required.',
        'Pick the employee, bonus type and pay period from the dropdowns.',
        'Salary fills in from the employee you pick and cannot be edited.',
        'Bonus Amount fills in from the bonus type — a percentage of salary, or the type\'s fixed amount. Type over it to pay a different amount.',
        'Dates use YYYY-MM-DD.',
        'An employee can have only one bonus of a type per pay period.',
        'Every uploaded bonus is created pending approval.',
    )

    unique_within_file = (('employee_id', 'bonus_type', 'pay_period'),)

    columns = (
        ColumnSpec('employee_id', 'Employee ID', KIND_LOOKUP, required=True,
                   reference='employees', width=30),
        ColumnSpec('salary', 'Salary', KIND_DECIMAL, computed=True, width=16,
                   number_format='#,##0.00', formula=SALARY_FORMULA),
        ColumnSpec('bonus_type', 'Bonus Type Code', KIND_LOOKUP, required=True,
                   reference='bonus_types', width=30),
        ColumnSpec('bonus_amount', 'Bonus Amount', KIND_DECIMAL, required=True, width=16,
                   number_format='#,##0.00', formula=BONUS_AMOUNT_FORMULA,
                   help_text='Filled in from the bonus type and salary. Type over it to '
                             'pay a different amount. Must be greater than zero.'),
        ColumnSpec('bonus_date', 'Bonus Date', KIND_DATE, required=True, width=16),
        ColumnSpec('pay_period', 'Pay Period', KIND_LOOKUP, required=True,
                   reference='pay_periods', width=24),
        ColumnSpec('remarks', 'Remarks', KIND_TEXT, width=36),
    )

    references = (
        ReferenceSpec(
            'employees', 'Ref - Employees', columns=('code', 'name', 'salary'),
            loader=_employee_rows,
        ),
        ReferenceSpec(
            'bonus_types', 'Ref - Bonus Types',
            columns=('code', 'name', 'calculation_type', 'percentage', 'default_amount'),
            loader=lambda ctx: (
                {'code': bonus_type.bonus_code, 'name': bonus_type.bonus_name,
                 'calculation_type': bonus_type.calculation_type,
                 'percentage': bonus_type.percentage,
                 'default_amount': bonus_type.default_amount}
                for bonus_type in BonusType.objects
                .filter(company=ctx.company, is_active=True)
                .order_by('bonus_code')
            ),
        ),
        ReferenceSpec(
            'pay_periods', 'Ref - Pay Periods', columns=('code', 'name'),
            loader=lambda ctx: (
                {'code': pay_period.period_name,
                 'name': f'{pay_period.start_date:%Y-%m-%d} to {pay_period.end_date:%Y-%m-%d}'}
                for pay_period in PayPeriod.objects
                .filter(company=ctx.company)
                .order_by('-start_date')
            ),
        ),
    )

    def cell_rules(self, ctx):
        return (
            CellRule(
                'bonus_amount',
                'AND(LEN({bonus_amount})>0,{bonus_amount}<=0)',
                'Bonus amount must be greater than zero.',
                title='Invalid amount',
            ),
        )

    # ── Lookups ──────────────────────────────────────────────────────────────

    def _employee_map(self, ctx):
        if '_employee_map' not in ctx.cache:
            ctx.cache['_employee_map'] = {
                str(employee.employee_id).strip().lower(): employee
                for employee in _scoped_employees(ctx)
            }
        return ctx.cache['_employee_map']

    def _bonus_type_map(self, ctx):
        if '_bonus_type_map' not in ctx.cache:
            ctx.cache['_bonus_type_map'] = {
                str(bonus_type.bonus_code).strip().lower(): bonus_type
                for bonus_type in BonusType.objects.filter(company=ctx.company)
            }
        return ctx.cache['_bonus_type_map']

    def _pay_period_map(self, ctx):
        # Period names are not unique; the most recent period of a name wins.
        if '_pay_period_map' not in ctx.cache:
            pay_periods = {}
            for pay_period in PayPeriod.objects.filter(company=ctx.company).order_by('-start_date'):
                pay_periods.setdefault(str(pay_period.period_name).strip().lower(), pay_period)
            ctx.cache['_pay_period_map'] = pay_periods
        return ctx.cache['_pay_period_map']

    def _resolve(self, ctx, row, errors):
        employee_code = str(row.get('employee_id') or '').strip()
        type_code = str(row.get('bonus_type') or '').strip()
        period_name = str(row.get('pay_period') or '').strip()

        employee = self._employee_map(ctx).get(employee_code.lower())
        if employee_code and employee is None:
            errors.add(
                f'Employee ID "{employee_code}" was not found in this company, '
                f'or is outside the locations you can manage.',
                'employee_id',
            )
        bonus_type = self._bonus_type_map(ctx).get(type_code.lower())
        if type_code and bonus_type is None:
            errors.add(f'Unknown bonus type code "{type_code}".', 'bonus_type')
        pay_period = None
        if period_name:
            pay_period = self._pay_period_map(ctx).get(period_name.lower())
            if pay_period is None:
                errors.add(f'Unknown pay period "{period_name}".', 'pay_period')
        return employee, bonus_type, pay_period

    @staticmethod
    def _payload(row, employee, bonus_type, pay_period):
        return {
            'employee': employee.pk,
            'bonus_type': bonus_type.pk,
            'pay_period': pay_period.pk if pay_period else None,
            'bonus_amount': row.get('bonus_amount'),
            'bonus_date': row.get('bonus_date'),
            'remarks': row.get('remarks') or '',
        }

    # ── Validate / commit ────────────────────────────────────────────────────

    def validate_row(self, ctx, row, errors):
        employee, bonus_type, pay_period = self._resolve(ctx, row, errors)
        if errors:
            return row

        serializer = BonusRecordCreateSerializer(data=self._payload(row, employee, bonus_type, pay_period))
        if not serializer.is_valid():
            errors.extend_from_serializer(serializer.errors)
            return row

        # Canonical codes, so the in-file duplicate check and commit see the
        # same values however the cell was typed.
        row['employee_id'] = employee.employee_id
        row['bonus_type'] = bonus_type.bonus_code
        if pay_period:
            row['pay_period'] = pay_period.period_name
        return row

    def commit_row(self, ctx, normalized):
        errors = RowErrors()
        employee, bonus_type, pay_period = self._resolve(ctx, normalized, errors)
        if errors:
            raise ValueError('; '.join(error['message'] for error in errors))

        serializer = BonusRecordCreateSerializer(data=self._payload(normalized, employee, bonus_type, pay_period))
        serializer.is_valid(raise_exception=True)
        instance = serializer.save()
        if ctx.job is not None:
            log_bulk_action(ctx.job, 'CREATE', instance, changes=dict(serializer.data), record_id=instance.pk)
        return instance, f'{employee.employee_id} — {bonus_type.bonus_code}'

    def after_commit(self, ctx, created):
        # One notification for the whole file, not one per row.
        count = len(created)
        notify_bonus_deciders(
            company=ctx.company,
            title=f"Bonus approval required - {count} bonus record{'s' if count != 1 else ''}",
            description=f"{count} bonus record{'s' if count != 1 else ''} uploaded in bulk "
                        f"{'are' if count != 1 else 'is'} pending your approval.",
            exclude_username=getattr(ctx.job, 'requested_by_username', None),
        )


bonus_record_bulk_spec = register_spec(BonusRecordBulkUploadSpec())
