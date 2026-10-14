"""
Emergency Advance & Early Payouts.

One screen for "this employee needs money before payday". What happens depends on where
the employee's own payroll for the chosen pay period stands — runs are cut per location,
so it is always *their* run, never the latest one in the company:

==========================  ==============  ============================================
Employee's payroll           Mode            What the button does
==========================  ==============  ============================================
APPROVED, not fully paid     DISBURSE        Pays the outstanding net salary now through
                                             ``PayrollUtils.mark_as_paid`` and records it
                                             as DISBURSED. No approval chain.
no run / DRAFT               NOT_MIGRATED    Saves a placeholder at the salary-structure
                                             default (editable). Nothing is paid.
CALCULATED / FINALIZED       NOT_MIGRATED    The same, with a warning: the run is already
                                             calculated and will not include it.
PAID, fully paid, on hold    BLOCKED         Nothing.
==========================  ==============  ============================================

A NOT_MIGRATED row is later imported in Salary Advance Management, which creates the
advance and marks the row MIGRATED (see :func:`migrate_into_advance`).
"""

from decimal import Decimal, ROUND_HALF_UP

from django.db import transaction
from django.db.models import CharField, Exists, OuterRef, Q, Subquery
from django.db.models.functions import Cast
from django.utils import timezone
from rest_framework.exceptions import ValidationError

from business_company.serializers import CompanyListSerializer
from employee.models import EmployeeBasicInformation
from system_manager.utils.audit_log import AuditLogMixin
from system_manager.utils.metadata_builder import MetadataBuilder
from system_manager.utils.name_search import NameSearch
from system_manager.utils.pagination import Pagination
from system_manager.utils.private_user_data import PrivateUserData

from service_payroll.models import (
    EmergencyAdvancePayout, PayPeriod, PayrollPaymentCollection, PayrollRecord, PayrollRun,
    PayrollSyncIssue, SalaryAdvance,
)
from service_payroll.payroll_sync import TRACKED_RUN_STATUSES
from service_payroll.reports.base.recovery import SETTLED_PERIOD_STATUSES
from service_payroll.serializers import (
    EmergencyAdvancePayoutDetailSerializer, EmergencyAdvancePayoutListSerializer,
)
from service_payroll.utils.utils_payroll.employment_period import get_salary_structure_for_period
from service_payroll.utils.utils_payroll.payroll_location import payroll_location_q

MODE_DISBURSE = 'DISBURSE'
MODE_NOT_MIGRATED = 'NOT_MIGRATED'
MODE_BLOCKED = 'BLOCKED'

ZERO = Decimal('0.00')

#: Early payout requests still in flight: paying the salary here would leave them pointing
#: at a record that is already paid.
LIVE_COLLECTION_STATUSES = ('PENDING', 'APPROVED')


def _money(value):
    return Decimal(value or 0).quantize(Decimal('0.01'), rounding=ROUND_HALF_UP)


def default_salary_amount(employee, pay_period):
    """The salary-structure figure offered as the emergency advance amount.

    ``EmployeeSalaryStructure.salary_amount`` already applies the business rule: a custom
    base salary, else a custom hourly rate times the month's hours, else the structure's
    base, else its hourly rate times hours. ``None`` when nothing covers the period.
    """
    assignment = get_salary_structure_for_period(employee, pay_period)
    if assignment is None:
        return None
    amount = assignment.salary_amount
    return _money(amount) if amount is not None else None


def employee_record_for_period(employee, pay_period):
    """The employee's PayrollRecord for ``pay_period`` in a live run, or None."""
    return (
        PayrollRecord.objects
        .filter(employee=employee, payroll_run__pay_period=pay_period)
        .exclude(payroll_run__status='CANCELLED')
        .select_related('payroll_run')
        .order_by('-payroll_run__created_at')
        .first()
    )


def resolve_period_state(employee, pay_period):
    """What the create modal may do for this employee and period. See the module table."""
    from service_payroll.utils.utils_payroll.utils_payroll_hold import PayrollHoldUtils
    from service_payroll.utils.utils_salary_advance.utils_advance_recovery_period import (
        is_valid_recovery_start,
    )

    record = employee_record_for_period(employee, pay_period)
    run = record.payroll_run if record else (
        PayrollRun.objects.filter(pay_period=pay_period, employees=employee)
        .exclude(status='CANCELLED').order_by('-created_at').first()
    )
    default_amount = default_salary_amount(employee, pay_period)

    state = {
        'mode': MODE_NOT_MIGRATED,
        'pay_period': {
            'id': pay_period.pk,
            'period_name': pay_period.period_name,
            'start_date': pay_period.start_date,
            'end_date': pay_period.end_date,
        },
        'payroll_status': run.status if run else 'NO_RUN',
        'payroll_run': {
            'id': run.pk, 'run_name': run.run_name, 'status': run.status,
            'status_display': run.get_status_display(),
        } if run else None,
        'net_salary': _money(record.net_salary) if record else None,
        'amount_paid': _money(record.amount_paid) if record else None,
        'outstanding': _money(record.outstanding) if record else None,
        'default_amount': default_amount,
        'amount': default_amount,
        'amount_editable': True,
        'warning': None,
        'blocked_reason': None,
        'early_payout_request': None,
        'existing_record_id': None,
    }

    def block(reason):
        state.update(mode=MODE_BLOCKED, blocked_reason=reason, amount=None, amount_editable=False)
        return state

    if run and run.status == 'PAID' or (record and record.is_paid):
        return block(f'The salary for {pay_period.period_name} has already been paid.')

    if record and run.status == 'APPROVED':
        state.update(mode=MODE_DISBURSE, amount=_money(record.outstanding), amount_editable=False)
        if record.outstanding <= ZERO:
            return block('Nothing is left to pay on this salary.')
        if record.employee_id in PayrollHoldUtils.active_hold_employee_ids(run):
            return block('This salary is on hold, so it cannot be paid until HR releases it.')
        collection = PayrollPaymentCollection.objects.filter(
            payroll_run=run, employee=employee, status__in=LIVE_COLLECTION_STATUSES,
        ).first()
        if collection:
            state['early_payout_request'] = {'id': collection.pk, 'status': collection.status}
            return block(
                f'An early payout request (#{collection.pk}, {collection.get_status_display()}) '
                'is already open for this salary. Act on it from Employee Early Payouts instead.'
            )
        return state

    # Not approved yet: the only route is an emergency advance placeholder.
    existing = EmergencyAdvancePayout.objects.filter(
        employee=employee, pay_period=pay_period,
        status=EmergencyAdvancePayout.STATUS_NOT_MIGRATED,
    ).first()
    if existing:
        state['existing_record_id'] = existing.pk
        return block(
            f'A not-migrated emergency advance (#{existing.pk}) already exists for '
            f'{pay_period.period_name}. Edit that one instead.'
        )
    if pay_period.status in SETTLED_PERIOD_STATUSES:
        return block(f'{pay_period.period_name} is {pay_period.status.lower()}.')
    # It will become an advance recovering from this period, so it has to be a period an
    # advance may recover from — checked now rather than failing at import.
    if not is_valid_recovery_start(pay_period, employee):
        return block(
            f'An advance cannot recover from {pay_period.period_name} for this employee: '
            'their payroll for it is already processed, or the period has ended. '
            'Choose a later period.'
        )
    if run and run.status in TRACKED_RUN_STATUSES:
        state['warning'] = (
            f'Payroll for {pay_period.period_name} is already {run.get_status_display().lower()} '
            f'({run.run_name}). This record will not be part of it until it is migrated to a '
            'salary advance and the employee is recalculated; the run will show it as out of sync.'
        )

    # The placeholder becomes a salary advance on import, and the import is held to the
    # advance caps. Offer an amount that will survive it rather than one that will not.
    from service_payroll.utils.utils_salary_advance.utils_advance_headroom import AdvanceHeadroom
    headroom = AdvanceHeadroom(employee, pay_period).evaluate().get('headroom')
    state['headroom'] = headroom
    if headroom is not None and default_amount is not None \
            and default_amount > headroom['max_requestable']:
        state['amount'] = _money(headroom['max_requestable'])
        cap_note = (
            f"The default was reduced to {headroom['max_requestable']:,.0f}: an advance may not "
            "exceed the employee's basic salary less what they owe on other advances, nor "
            f"their projected net pay for {pay_period.period_name}."
        )
        state['warning'] = f"{state['warning']} {cap_note}" if state['warning'] else cap_note
    return state


def employee_context(employee):
    """The two side panels of the create modal: last salary paid, last salary advance."""
    record = (
        PayrollRecord.objects
        .filter(employee=employee, amount_paid__gt=0)
        .select_related('payroll_run', 'payroll_run__pay_period')
        .order_by('-payment_date', '-pk')
        .first()
    )
    advance = (
        SalaryAdvance.objects.filter(employee=employee)
        .select_related('recovery_start_period')
        .order_by('-advance_date', '-pk')
        .first()
    )
    not_migrated = (
        EmergencyAdvancePayout.objects
        .filter(employee=employee, status=EmergencyAdvancePayout.STATUS_NOT_MIGRATED)
        .select_related('pay_period').order_by('pay_period__start_date')
    )
    return {
        'last_salary_disbursement': {
            'payroll_record_id': record.pk,
            'payroll_run_id': record.payroll_run_id,
            'payroll_run_name': record.payroll_run.run_name,
            'pay_period_name': record.payroll_run.pay_period.period_name,
            'gross_salary': _money(record.gross_salary),
            'net_salary': _money(record.net_salary),
            'amount_paid': _money(record.amount_paid),
            'payment_status': record.payment_status,
            'payment_date': record.payment_date,
            'payment_method': record.payment_method or None,
        } if record else None,
        'last_salary_advance': {
            'id': advance.pk,
            'advance_amount': _money(advance.advance_amount),
            'advance_date': advance.advance_date,
            'status': advance.status,
            'status_display': advance.get_status_display(),
            'recovery_installments': advance.recovery_installments,
            'installment_amount': _money(advance.installment_amount),
            'total_recovered': _money(advance.total_recovered),
            'remaining_balance': _money(advance.remaining_balance),
            'recovery_period_name': advance.recovery_start_period.period_name
            if advance.recovery_start_period_id else None,
        } if advance else None,
        'not_migrated': [
            {'id': row.pk, 'pay_period_name': row.pay_period.period_name, 'amount': row.amount}
            for row in not_migrated
        ],
    }


def migrate_into_advance(record_id, advance, actor):
    """Mark a NOT_MIGRATED row as imported into ``advance``. Call inside the advance's
    creating transaction so the two cannot disagree."""
    record = (
        EmergencyAdvancePayout.objects.select_for_update()
        .filter(pk=record_id).first()
    )
    if record is None:
        raise ValidationError({'source_emergency_record': 'Emergency advance record not found.'})
    if record.status != EmergencyAdvancePayout.STATUS_NOT_MIGRATED:
        raise ValidationError({
            'source_emergency_record':
                f'Emergency advance #{record.pk} is already {record.get_status_display().lower()}.'
        })
    if record.employee_id != advance.employee_id:
        raise ValidationError({
            'source_emergency_record': 'The advance must be for the same employee as the record.'
        })
    record.status = EmergencyAdvancePayout.STATUS_MIGRATED
    record.migrated_advance = advance
    record.migrated_at = timezone.now()
    record.migrated_by = actor
    record.save(update_fields=['status', 'migrated_advance', 'migrated_at', 'migrated_by', 'updated_at'])
    return record


def unmigrate_for_advance(advance):
    """The advance a record was imported into is gone (a draft deleted): put it back."""
    EmergencyAdvancePayout.objects.filter(
        migrated_advance=advance, status=EmergencyAdvancePayout.STATUS_MIGRATED,
    ).update(
        status=EmergencyAdvancePayout.STATUS_NOT_MIGRATED,
        migrated_advance=None, migrated_at=None, migrated_by=None,
        updated_at=timezone.now(),
    )


class EmergencyAdvancePayoutUtils(AuditLogMixin):
    """HR / admin flow for the Emergency Advance & Early Payouts screen."""

    def __init__(self, request):
        self.request = request
        self.companies, self.locations = PrivateUserData._get_user_company_and_location(self.request)

    # --- lookups ---------------------------------------------------------------------

    def _require_company_id(self, source=None):
        company_id = (source or self.request.query_params).get('company_id')
        if not company_id:
            raise ValidationError('Company ID is required.')
        PrivateUserData.can_action(self.request, company_id)
        return company_id

    def _employee(self, employee_id, company_id):
        if not employee_id:
            raise ValidationError({'employee': 'Employee is required.'})
        employee = EmployeeBasicInformation.objects.select_related('employee_company').filter(
            employee_id=employee_id, employee_company_id=company_id,
        ).first()
        if not employee:
            raise ValidationError({'employee': f'No employee {employee_id} in the selected company.'})
        return employee

    def _pay_period(self, pay_period_id, company_id):
        if not pay_period_id:
            raise ValidationError({'pay_period': 'Pay period is required.'})
        period = PayPeriod.objects.filter(pk=pay_period_id, company_id=company_id).first()
        if not period:
            raise ValidationError({'pay_period': 'Pay period not found in the selected company.'})
        return period

    def _get_instance(self, pk, lock=False):
        queryset = EmergencyAdvancePayout.objects.select_related(
            'employee', 'employee__employee_company', 'pay_period', 'payroll_run',
            'migrated_advance', 'migrated_advance__recovery_start_period',
        )
        if lock:
            queryset = queryset.select_for_update(of=('self',))
        instance = queryset.filter(pk=pk).first()
        if not instance:
            raise ValidationError(f'No emergency advance / early payout found with id {pk}.')
        PrivateUserData.can_action(self.request, instance.employee.employee_company_id)
        return instance

    def _actor(self):
        return EmployeeBasicInformation.objects.filter(employee_id=self.request.user.username).first()

    def _detail(self, instance):
        instance.refresh_from_db()
        return EmergencyAdvancePayoutDetailSerializer(instance, context={'request': self.request}).data

    # --- metadata --------------------------------------------------------------------

    def utils(self):
        builder = MetadataBuilder(self.request)
        params = self.request.query_params
        if params.get('static') == 'true':
            builder.add_serializer('companies', self.companies, CompanyListSerializer)
            builder.add_choices('status', EmergencyAdvancePayout.STATUS_CHOICES)
            builder.add_choices('kind', EmergencyAdvancePayout.KIND_CHOICES)
        if params.get('employee') == 'true':
            builder.add_employee(status=['Active'])
        if params.get('pay_period') == 'true':
            self._add_pay_periods(builder)
        return builder.build()

    def _add_pay_periods(self, builder):
        """Pay periods for the dropdowns. For the create modal (``scope=create``): periods
        worth offering, each carrying the employee's payroll status for it.

        Unsettled periods, plus any period whose payroll for this employee is approved but
        not yet paid (the early payout case, even if the period has since been closed).
        """
        company_id = builder.require_company()
        employee_id = self.request.query_params.get('employee_id')
        queryset = PayPeriod.objects.filter(company_id=company_id)
        values = ['id', 'period_name', 'start_date', 'end_date', 'status']
        # The list page filters over history, so it gets every period; only the create
        # modal (scope=create) narrows to the ones a record can still be raised against.
        if self.request.query_params.get('scope') != 'create':
            builder.add_queryset(
                key='payperiods', queryset=queryset.order_by('-start_date'), values=values,
                search=self.request.query_params.get('pay_period_search'),
                search_fields=['period_name'], limit=20,
            )
            return
        condition = ~Q(status__in=SETTLED_PERIOD_STATUSES)
        if employee_id:
            employee_record = (
                PayrollRecord.objects
                .filter(payroll_run__pay_period=OuterRef('pk'), employee__employee_id=employee_id)
                .exclude(payroll_run__status='CANCELLED')
                .order_by('-payroll_run__created_at')
            )
            queryset = queryset.annotate(
                payroll_run_id=Subquery(employee_record.values('payroll_run_id')[:1]),
                payroll_run_status=Subquery(employee_record.values('payroll_run__status')[:1]),
                payroll_is_paid=Subquery(employee_record.values('is_paid')[:1]),
            )
            condition |= Q(payroll_run_status='APPROVED', payroll_is_paid=False)
            values += ['payroll_run_id', 'payroll_run_status', 'payroll_is_paid']
        builder.add_queryset(
            key='payperiods',
            queryset=queryset.filter(condition).order_by('-start_date'),
            values=values,
            search=self.request.query_params.get('pay_period_search'),
            search_fields=['period_name'],
            limit=20,
        )

    def employee_context(self):
        company_id = self._require_company_id()
        employee = self._employee(self.request.query_params.get('employee_id'), company_id)
        return employee_context(employee)

    def period_state(self):
        company_id = self._require_company_id()
        employee = self._employee(self.request.query_params.get('employee_id'), company_id)
        period = self._pay_period(self.request.query_params.get('pay_period_id'), company_id)
        return resolve_period_state(employee, period)

    # --- list / detail ---------------------------------------------------------------

    def _annotated(self, queryset):
        open_issue = PayrollSyncIssue.objects.filter(
            resolved_at__isnull=True,
            payroll_run__status__in=TRACKED_RUN_STATUSES,
            source='emergency_advance',
            object_id=Cast(OuterRef('pk'), CharField()),
        )
        return queryset.annotate(has_sync_issue=Exists(open_issue))

    def fetch_all(self, importable=False):
        company_id = self._require_company_id()
        queryset = EmergencyAdvancePayout.objects.select_related(
            'employee', 'pay_period', 'payroll_run',
        ).filter(payroll_location_q(self.locations), employee__employee_company_id=company_id)

        params = self.request.query_params
        if importable:
            queryset = queryset.filter(status=EmergencyAdvancePayout.STATUS_NOT_MIGRATED)
        elif params.get('status'):
            queryset = queryset.filter(status=params['status'])
        if params.get('kind'):
            queryset = queryset.filter(kind=params['kind'])
        if params.get('employee_id'):
            queryset = queryset.filter(employee__employee_id=params['employee_id'])
        if params.get('pay_period_id'):
            queryset = queryset.filter(pay_period_id=params['pay_period_id'])
        search = params.get('search')
        if search:
            queryset = NameSearch.annotate(queryset, name_fields=(
                'employee__employee_first_name', 'employee__employee_middle_name',
                'employee__employee_last_name',
            ))
            queryset = queryset.filter(
                NameSearch.build_q(search)
                | Q(employee__employee_id__icontains=search)
                | Q(pay_period__period_name__icontains=search)
                | Q(status__icontains=search)
            )

        queryset = self._annotated(queryset).order_by('-created_at')
        paginator = Pagination()
        page = paginator.paginate_queryset(queryset, self.request)
        data = paginator.get_paginated_response(
            EmergencyAdvancePayoutListSerializer(page, many=True, context={'request': self.request}).data
        )
        self.log_action(request=self.request, action='READ',
                        model_name='EmergencyAdvancePayout', record_id='all')
        return data

    def fetch(self, pk):
        instance = self._get_instance(pk)
        self.log_action(request=self.request, action='READ',
                        model_name='EmergencyAdvancePayout', record_id=str(pk))
        return EmergencyAdvancePayoutDetailSerializer(instance, context={'request': self.request}).data

    # --- writes ----------------------------------------------------------------------

    def _clean_amount(self, raw):
        if raw in (None, ''):
            raise ValidationError({'amount': 'Amount is required.'})
        try:
            amount = _money(raw)
        except Exception:
            raise ValidationError({'amount': f"'{raw}' is not a valid amount."})
        if amount <= ZERO:
            raise ValidationError({'amount': 'Amount must be greater than zero.'})
        return amount

    @transaction.atomic
    def create_not_migrated(self):
        data = self.request.data
        company_id = self._require_company_id(data)
        employee = self._employee(data.get('employee'), company_id)
        period = self._pay_period(data.get('pay_period'), company_id)
        state = resolve_period_state(employee, period)
        if state['mode'] == MODE_BLOCKED:
            raise ValidationError(state['blocked_reason'])
        if state['mode'] == MODE_DISBURSE:
            raise ValidationError(
                f'Payroll for {period.period_name} is already approved: disburse the salary '
                'as an early payout instead of saving an emergency advance.'
            )
        amount = self._clean_amount(data.get('amount', state['default_amount']))
        default_amount = state['default_amount']
        actor = self._actor()
        instance = EmergencyAdvancePayout.objects.create(
            employee=employee,
            pay_period=period,
            payroll_run_id=(state['payroll_run'] or {}).get('id'),
            kind=EmergencyAdvancePayout.KIND_EMERGENCY_ADVANCE,
            status=EmergencyAdvancePayout.STATUS_NOT_MIGRATED,
            amount=amount,
            default_amount=default_amount,
            amount_source=(EmergencyAdvancePayout.AMOUNT_SOURCE_SALARY_DEFAULT
                           if default_amount is not None and amount == default_amount
                           else EmergencyAdvancePayout.AMOUNT_SOURCE_MANUAL),
            reason=data.get('reason') or '',
            remarks=data.get('remarks') or '',
            created_by=actor,
            updated_by=actor,
        )
        return self._detail(instance)

    def disburse(self):
        """Pay the employee's approved salary now and record it as an early payout.

        One transaction around ``mark_as_paid`` and the row it leaves behind: that call
        posts the ERP voucher before marking anything paid and rolls everything back if ERP
        refuses, and wrapping it means a failure writing the row rolls the payment back too.
        Every check that could refuse is made before it, never after — once the voucher is
        posted in ERP it is committed there.
        """
        from service_payroll.utils.utils_payroll.utils_payroll import PayrollUtils

        data = self.request.data
        company_id = self._require_company_id(data)
        employee = self._employee(data.get('employee'), company_id)
        period = self._pay_period(data.get('pay_period'), company_id)
        payment_date = data.get('payment_date') or timezone.localdate()
        send_emails = data.get('send_emails', True)
        disbursement = data.get('disbursement') or None

        with transaction.atomic():
            state = resolve_period_state(employee, period)
            if state['mode'] != MODE_DISBURSE:
                raise ValidationError(
                    state['blocked_reason']
                    or f'Payroll for {period.period_name} is not approved yet, so there is no '
                       'computed salary to pay out. Save it as an emergency advance instead.'
                )
            run = PayrollRun.objects.get(pk=state['payroll_run']['id'])
            amount = state['amount']
            result = PayrollUtils(self.request).mark_as_paid(
                self.request, run, [employee.employee_id], payment_date, send_emails,
                disbursement=disbursement,
            )
            if not result or employee.employee_id not in (result.get('paid') or []) + (result.get('part_paid') or []):
                raise ValidationError('Nothing was paid: the salary is already paid or on hold.')

            actor = self._actor()
            instance = EmergencyAdvancePayout.objects.create(
                employee=employee,
                pay_period=period,
                payroll_run=run,
                kind=EmergencyAdvancePayout.KIND_EARLY_PAYOUT,
                status=EmergencyAdvancePayout.STATUS_DISBURSED,
                amount=amount,
                amount_source=EmergencyAdvancePayout.AMOUNT_SOURCE_PAYROLL_NET,
                default_amount=state['default_amount'],
                reason=data.get('reason') or '',
                remarks=data.get('remarks') or '',
                payment_date=payment_date,
                disbursed_at=timezone.now(),
                disbursed_by=actor,
                created_by=actor,
                updated_by=actor,
            )
            self.log_action(
                request=self.request, action='CREATE', model_name='EmergencyAdvancePayout',
                record_id=str(instance.pk),
                changes={
                    'action': 'DISBURSE', 'payment_date': str(payment_date),
                    'employee_id': employee.employee_id, 'amount': str(amount),
                    'payroll_run': run.run_name,
                },
            )
        return self._detail(instance)

    @transaction.atomic
    def update(self, pk):
        instance = self._get_instance(pk, lock=True)
        if instance.status != EmergencyAdvancePayout.STATUS_NOT_MIGRATED:
            raise ValidationError('Only not-migrated records can be edited.')
        data = self.request.data
        fields = ['updated_by', 'updated_at']
        if 'amount' in data:
            instance.amount = self._clean_amount(data.get('amount'))
            instance.amount_source = (
                EmergencyAdvancePayout.AMOUNT_SOURCE_SALARY_DEFAULT
                if instance.default_amount is not None and instance.amount == instance.default_amount
                else EmergencyAdvancePayout.AMOUNT_SOURCE_MANUAL
            )
            fields += ['amount', 'amount_source']
        for name in ('reason', 'remarks'):
            if name in data:
                setattr(instance, name, data.get(name) or '')
                fields.append(name)
        instance.updated_by = self._actor()
        instance.save(update_fields=fields)
        return self._detail(instance)

    @transaction.atomic
    def delete(self, pk):
        instance = self._get_instance(pk, lock=True)
        if instance.status != EmergencyAdvancePayout.STATUS_NOT_MIGRATED:
            raise ValidationError('Only not-migrated records can be deleted.')
        instance.delete()
        return {'id': int(pk)}
