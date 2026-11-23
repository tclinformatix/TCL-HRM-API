"""
Bulk upload spec: Mess Fooding Collection (debited entries).

One row records one meal collection for one employee on one date, under the
mess fooding header the upload was opened from (`params.mess_fooding_header_id`).
Replaces the one-off `MessFoodingDebitedUtil.bulk_upload_debited` /
`MessFoodingDebitedExcelUtil.generate_template` pair.

An (employee, date) that already exists under the header is updated rather
than duplicated, as the old upload did. The template is pre-filled with the
header's existing entries, so it round-trips.

The header is scoped to the uploader's locations, as the old endpoint was: the
location scope is resolved from the username — `ctx.job.requested_by_username`
inside a job body, or `ctx.cache[SCOPE_USERNAME_CACHE_KEY]`, which the viewset
fills when it builds a template.
"""
import copy
import datetime as dt
import logging
from decimal import Decimal

from django.db.models import Q, Sum

from bulk_operations.registry import register_spec
from bulk_operations.spec import (
    KIND_DATE,
    KIND_DECIMAL,
    KIND_LOOKUP,
    BulkUploadSpec,
    CellRule,
    ColumnSpec,
    ReferenceSpec,
    RowErrors,
)
from bulk_operations.utils.audit import log_bulk_action
from employee.models import EmployeeBasicInformation
from mess_fooding.models import MessFoodingCredited, MessFoodingDebited, MessFoodingHeader
from mess_fooding.serializer.mess_fooding_debited_serializer import (
    MessFoodingDebitedCreateSerializer,
    MessFoodingDebitedUpdateSerializer,
)
from service_payroll.utils.utils_payroll.employment_period import (
    annotate_exit_date,
    employment_overlap_filter,
)
from system_manager.utils.private_user_data import PrivateUserData

logger = logging.getLogger(__name__)

FEATURE = 'mess-fooding-collection'

#: `ctx.cache` key holding the requesting username during template builds.
SCOPE_USERNAME_CACHE_KEY = 'scope_username'


def _location_ids(ctx):
    """The uploader's working locations."""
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
    return ctx.cache['_location_ids']


def _as_date(value):
    """Normalised rows come back from the job table as ISO strings."""
    if isinstance(value, dt.date):
        return value
    return dt.date.fromisoformat(str(value))


class MessFoodingDebitedBulkUploadSpec(BulkUploadSpec):
    key = 'mess-fooding-debited'
    feature = FEATURE
    label = 'Mess Fooding Collection'
    description = 'Record meal collections — one row per employee per date.'
    prepopulates = True

    instructions = (
        'Employee ID, Date and Amount are required.',
        'Pick the employee from the dropdown.',
        'Dates use YYYY-MM-DD and must fall inside the pay period.',
        'An entry that already exists for the same employee and date is updated, not duplicated.',
        'The total collected cannot exceed the total disbursed for this period.',
    )

    unique_within_file = (('employee_id', 'date'),)

    columns = (
        ColumnSpec('employee_id', 'Employee ID', KIND_LOOKUP, required=True,
                   reference='employees', width=30),
        ColumnSpec('date', 'Date', KIND_DATE, required=True, width=16),
        ColumnSpec('amount', 'Amount', KIND_DECIMAL, required=True, width=16,
                   number_format='#,##0.00'),
    )

    references = (
        ReferenceSpec(
            'employees', 'Ref - Employees', columns=('code', 'name'),
            # Late-bound: the function is defined below the class.
            loader=lambda ctx: _employee_reference(ctx),
        ),
    )

    # ── Header ───────────────────────────────────────────────────────────────

    def _header(self, ctx):
        if '_header' not in ctx.cache:
            header_id = str((ctx.params or {}).get('mess_fooding_header_id') or '').strip()
            if not header_id:
                raise ValueError(
                    'Open the bulk upload from a mess fooding header - mess_fooding_header_id is required.'
                )
            header = (
                MessFoodingHeader.objects
                .select_related('pay_period', 'mess_fooding')
                .filter(
                    pk=header_id,
                    mess_fooding__company=ctx.company,
                    mess_fooding__location_id__in=_location_ids(ctx),
                )
                .first()
            ) if header_id.isdigit() else None
            if header is None:
                raise ValueError('Mess Fooding Header not found or access denied.')
            ctx.cache['_header'] = header
        return ctx.cache['_header']

    @staticmethod
    def _total_credited(header):
        return MessFoodingCredited.objects.filter(
            mess_fooding_header=header,
        ).aggregate(total=Sum('amount'))['total'] or Decimal('0')

    def for_context(self, ctx):
        header = self._header(ctx)
        period = header.pay_period
        credited = self._total_credited(header)
        debited = MessFoodingDebited.objects.filter(
            mess_fooding_header=header,
        ).aggregate(total=Sum('amount'))['total'] or Decimal('0')

        bound = copy.copy(self)
        bound.instructions = self.instructions + (
            f'Pay period: {period.period_name} ({period.start_date} to {period.end_date}).',
            f'Total disbursed: {credited:,.2f}. Already collected: {debited:,.2f}. '
            f'Remaining: {credited - debited:,.2f}.',
        )
        return bound

    # ── Template ─────────────────────────────────────────────────────────────

    def prepopulate(self, ctx):
        return [
            {
                'employee_id': entry['employee__employee_id'],
                'date': entry['date'],
                'amount': entry['amount'],
            }
            for entry in MessFoodingDebited.objects
            .filter(mess_fooding_header=self._header(ctx))
            .order_by('date', 'employee__employee_id')
            .values('employee__employee_id', 'date', 'amount')
        ]

    def cell_rules(self, ctx):
        credited = self._total_credited(self._header(ctx))
        return (
            CellRule(
                'amount',
                'AND(LEN({amount})>0,{amount}<0)',
                'Amount cannot be negative.',
                title='Invalid amount',
            ),
            CellRule(
                'amount',
                f'AND(LEN({{amount}})>0,SUM({{amount_range}})>{credited})',
                f'The total collected exceeds the total disbursed ({credited:,.2f}).',
                title='Budget exceeded',
            ),
        )

    # ── Lookups ──────────────────────────────────────────────────────────────

    def _employee_map(self, ctx):
        if '_employee_map' not in ctx.cache:
            ctx.cache['_employee_map'] = {
                str(employee.employee_id).strip().lower(): employee
                for employee in EmployeeBasicInformation.objects.filter(employee_company=ctx.company)
            }
        return ctx.cache['_employee_map']

    def _existing_map(self, ctx):
        """`{(employee pk, date): entry}` for the header, as it stood when the file was checked."""
        if '_existing_map' not in ctx.cache:
            ctx.cache['_existing_map'] = {
                (entry.employee_id, entry.date): entry
                for entry in MessFoodingDebited.objects.filter(mess_fooding_header=self._header(ctx))
            }
        return ctx.cache['_existing_map']

    def _resolve_employee(self, ctx, row, errors):
        employee_code = str(row.get('employee_id') or '').strip()
        employee = self._employee_map(ctx).get(employee_code.lower())
        if employee_code and employee is None:
            errors.add(f'Employee ID "{employee_code}" was not found in this company.', 'employee_id')
        return employee

    @staticmethod
    def _serializer(header, employee, existing, row):
        if existing is not None:
            return MessFoodingDebitedUpdateSerializer(
                existing, data={'amount': row.get('amount')}, partial=True,
            )
        return MessFoodingDebitedCreateSerializer(data={
            'mess_fooding_header': header.pk,
            'employee': employee.pk,
            'date': row.get('date'),
            'amount': row.get('amount'),
        })

    # ── Validate / commit ────────────────────────────────────────────────────

    def validate_row(self, ctx, row, errors):
        header = self._header(ctx)
        employee = self._resolve_employee(ctx, row, errors)
        if errors:
            return row

        existing = self._existing_map(ctx).get((employee.pk, row['date']))
        serializer = self._serializer(header, employee, existing, row)
        if not serializer.is_valid():
            errors.extend_from_serializer(serializer.errors)
            return row

        # Canonical code, so the in-file duplicate check and commit see the
        # same value however the cell was typed.
        row['employee_id'] = employee.employee_id
        return row

    def cross_validate(self, ctx, rows):
        super().cross_validate(ctx, rows)

        # The serializer checks each row against the budget on its own; the
        # file as a whole must fit too. Walk the rows in commit order and
        # flag the ones that would push the total past the disbursed amount.
        header = self._header(ctx)
        credited = self._total_credited(header)
        existing = self._existing_map(ctx)
        employees = self._employee_map(ctx)
        total = sum((entry.amount for entry in existing.values()), Decimal('0'))

        for _row_number, normalized, errors in sorted(rows, key=lambda item: item[0]):
            if errors:
                continue
            employee = employees.get(str(normalized.get('employee_id') or '').strip().lower())
            if employee is None:
                continue
            entry = existing.get((employee.pk, normalized.get('date')))
            delta = Decimal(str(normalized.get('amount') or 0)) - (entry.amount if entry else Decimal('0'))
            if delta > 0 and total + delta > credited:
                errors.add(
                    f'Exceeds the total disbursed ({credited:,.2f}) for this period. '
                    f'Remaining: {credited - total:,.2f}.',
                    'amount',
                )
                continue
            total += delta

    def commit_row(self, ctx, normalized):
        header = self._header(ctx)
        errors = RowErrors()
        employee = self._resolve_employee(ctx, normalized, errors)
        if errors:
            raise ValueError('; '.join(error['message'] for error in errors))

        date = _as_date(normalized.get('date'))
        existing = MessFoodingDebited.objects.filter(
            mess_fooding_header=header, employee=employee, date=date,
        ).first()
        serializer = self._serializer(header, employee, existing, normalized)
        serializer.is_valid(raise_exception=True)
        instance = serializer.save()

        if ctx.job is not None:
            log_bulk_action(
                ctx.job, 'UPDATE' if existing is not None else 'CREATE', instance,
                changes=dict(serializer.data), record_id=instance.pk,
            )
        return instance, f'{employee.employee_id} — {date}'


def _employee_reference(ctx):
    """Active employees, plus anyone who left during the header's pay period.

    Someone who resigned on 30 October still ate in October, so they belong in
    the October sheet's dropdown. Same rule as `MetadataBuilder.add_employee(
    include_exited_in_period=True)` and payroll's employment-period check.
    """
    period = mess_fooding_debited_bulk_spec._header(ctx).pay_period
    queryset = annotate_exit_date(
        EmployeeBasicInformation.objects.filter(employee_company=ctx.company)
    ).filter(
        Q(employee_status='Active')
        | (Q(exit_date__isnull=False) & employment_overlap_filter(period))
    ).order_by('employee_id')
    return (
        {'code': employee.employee_id, 'name': employee.employee_full_name()}
        for employee in queryset
    )


mess_fooding_debited_bulk_spec = register_spec(MessFoodingDebitedBulkUploadSpec())
