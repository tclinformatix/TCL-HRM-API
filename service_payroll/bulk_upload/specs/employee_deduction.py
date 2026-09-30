"""
Bulk upload spec: Employee Deduction.

One row assigns one deduction type (by code) to one employee (by Employee
ID) from an effective date. Replaces the one-off
`EmployeeDeductionsUtils.download_template` / `bulk_create_from_excel` pair.

Rows are scoped to the uploader's locations, as those endpoints were: the
engine checks the company at upload time, and the location scope is
resolved from the username — `ctx.job.requested_by_username` inside a job
body, or `ctx.cache[SCOPE_USERNAME_CACHE_KEY]`, which the viewset fills
when it builds a template.
"""
import logging

from bulk_operations.registry import register_spec
from bulk_operations.spec import (
    KIND_BOOL,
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
from service_payroll.models import DeductionType, EmployeeDeduction
from service_payroll.serializers import EmployeeDeductionCreateSerializer
from system_manager.utils.private_user_data import PrivateUserData

logger = logging.getLogger(__name__)

FEATURE = 'employee-deductions'

#: `ctx.cache` key holding the requesting username during template builds.
SCOPE_USERNAME_CACHE_KEY = 'scope_username'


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


class EmployeeDeductionBulkUploadSpec(BulkUploadSpec):
    key = 'employee-deduction'
    feature = FEATURE
    label = 'Employee Deduction'
    description = 'Assign deductions to employees — one row per employee deduction.'

    instructions = (
        'Employee ID, Deduction Type Code and Effective From are required.',
        'Pick the employee and deduction type from the dropdowns.',
        'Leave Amount / Max Deduction Amount blank to use the deduction type defaults.',
        'Amount cannot exceed the (effective) Max Deduction Amount.',
        'Dates use YYYY-MM-DD. Effective To is optional and cannot be before Effective From.',
        'Is Active accepts Yes/No and defaults to Yes.',
        'An employee cannot get the same deduction type twice from the same Effective From date.',
    )

    unique_within_file = (('employee_id', 'deduction_type', 'effective_from'),)

    columns = (
        ColumnSpec('employee_id', 'Employee ID', KIND_LOOKUP, required=True,
                   reference='employees', width=30),
        ColumnSpec('deduction_type', 'Deduction Type Code', KIND_LOOKUP, required=True,
                   reference='deduction_types', width=30),
        ColumnSpec('amount', 'Amount', KIND_DECIMAL, width=16, number_format='#,##0.00',
                   help_text='Leave blank to use the deduction type default amount.'),
        ColumnSpec('max_deduction_amount', 'Max Deduction Amount', KIND_DECIMAL, width=20,
                   number_format='#,##0.00',
                   help_text='Leave blank to use the deduction type maximum.'),
        ColumnSpec('effective_from', 'Effective From', KIND_DATE, required=True, width=16),
        ColumnSpec('effective_to', 'Effective To', KIND_DATE, width=16),
        ColumnSpec('is_active', 'Is Active', KIND_BOOL, width=12, default=True),
        ColumnSpec('remarks', 'Remarks', KIND_TEXT, width=36),
    )

    references = (
        ReferenceSpec(
            'employees', 'Ref - Employees', columns=('code', 'name'),
            loader=lambda ctx: (
                {'code': employee.employee_id, 'name': employee.employee_full_name()}
                for employee in _scoped_employees(ctx)
                .filter(employee_status='Active')
                .order_by('employee_id')
            ),
        ),
        ReferenceSpec(
            'deduction_types', 'Ref - Deduction Types', columns=('code', 'name'),
            loader=lambda ctx: (
                {'code': deduction_type.deduction_code, 'name': deduction_type.deduction_name}
                for deduction_type in DeductionType.objects
                .filter(company=ctx.company, is_active=True)
                .order_by('deduction_code')
            ),
        ),
    )

    def cell_rules(self, ctx):
        return (
            CellRule(
                'effective_to',
                'AND(LEN({effective_to})>0,LEN({effective_from})>0,{effective_to}<{effective_from})',
                'Effective To cannot be before Effective From.',
                title='Invalid date range',
            ),
            CellRule(
                'amount',
                'AND(LEN({amount})>0,{amount}<0)',
                'Amount cannot be negative.',
                title='Invalid amount',
            ),
            CellRule(
                'max_deduction_amount',
                'AND(LEN({max_deduction_amount})>0,{max_deduction_amount}<0)',
                'Max Deduction Amount cannot be negative.',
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

    def _deduction_type_map(self, ctx):
        if '_deduction_type_map' not in ctx.cache:
            ctx.cache['_deduction_type_map'] = {
                str(deduction_type.deduction_code).strip().lower(): deduction_type
                for deduction_type in DeductionType.objects.filter(company=ctx.company)
            }
        return ctx.cache['_deduction_type_map']

    def _resolve(self, ctx, row, errors):
        employee_code = str(row.get('employee_id') or '').strip()
        type_code = str(row.get('deduction_type') or '').strip()

        employee = self._employee_map(ctx).get(employee_code.lower())
        if employee_code and employee is None:
            errors.add(
                f'Employee ID "{employee_code}" was not found in this company, '
                f'or is outside the locations you can manage.',
                'employee_id',
            )
        deduction_type = self._deduction_type_map(ctx).get(type_code.lower())
        if type_code and deduction_type is None:
            errors.add(f'Unknown deduction type code "{type_code}".', 'deduction_type')
        return employee, deduction_type

    @staticmethod
    def _payload(row, employee, deduction_type):
        return {
            'employee': employee.pk,
            'deduction_type': deduction_type.pk,
            'amount': row.get('amount'),
            'max_deduction_amount': row.get('max_deduction_amount'),
            'effective_from': row.get('effective_from'),
            'effective_to': row.get('effective_to'),
            'is_active': True if row.get('is_active') is None else bool(row.get('is_active')),
            'remarks': row.get('remarks') or '',
        }

    @staticmethod
    def _duplicate_error(employee, deduction_type, effective_from):
        if EmployeeDeduction.objects.filter(
            employee=employee,
            deduction_type=deduction_type,
            effective_from=effective_from,
        ).exists():
            return (
                f'{employee.employee_id} already has deduction type '
                f'"{deduction_type.deduction_code}" from this Effective From date.'
            )
        return None

    # ── Validate / commit ────────────────────────────────────────────────────

    def validate_row(self, ctx, row, errors):
        employee, deduction_type = self._resolve(ctx, row, errors)
        if errors:
            return row

        serializer = EmployeeDeductionCreateSerializer(data=self._payload(row, employee, deduction_type))
        if not serializer.is_valid():
            errors.extend_from_serializer(serializer.errors)
            return row

        duplicate = self._duplicate_error(
            employee, deduction_type, serializer.validated_data['effective_from'],
        )
        if duplicate:
            errors.add(duplicate, 'effective_from')

        # Canonical codes, so the in-file duplicate check and commit see the
        # same values however the cell was typed.
        row['employee_id'] = employee.employee_id
        row['deduction_type'] = deduction_type.deduction_code
        return row

    def commit_row(self, ctx, normalized):
        errors = RowErrors()
        employee, deduction_type = self._resolve(ctx, normalized, errors)
        if errors:
            raise ValueError('; '.join(error['message'] for error in errors))

        serializer = EmployeeDeductionCreateSerializer(data=self._payload(normalized, employee, deduction_type))
        serializer.is_valid(raise_exception=True)
        duplicate = self._duplicate_error(
            employee, deduction_type, serializer.validated_data['effective_from'],
        )
        if duplicate:
            raise ValueError(duplicate)

        instance = serializer.save()
        if ctx.job is not None:
            log_bulk_action(ctx.job, 'CREATE', instance, changes=dict(serializer.data), record_id=instance.pk)
        return instance, f'{employee.employee_id} — {deduction_type.deduction_code}'


employee_deduction_bulk_spec = register_spec(EmployeeDeductionBulkUploadSpec())
