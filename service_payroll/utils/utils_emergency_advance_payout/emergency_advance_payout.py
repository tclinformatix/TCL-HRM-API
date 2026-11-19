"""
Emergency Advance & Early Payouts — record first, resolve after.

1. **Record** (``create`` permission). HR picks an employee and a pay period, sees what can
   be paid (the outstanding net salary when that payroll is approved, the advance limit when
   it is not) and saves the request. Nothing is paid, nothing is posted: it is UNRESOLVED.
2. **Resolve** (``resolve`` permission, plus the permission of the flow used). From the
   record's page:

   * payroll approved → pay it through payroll disbursement (``resolve_via_payroll``);
   * not approved → raise a salary advance from it (``start_advance``), which then goes
     through its own approval and disbursement.

3. The record follows those flows by itself — see ``resolution.py`` — and is RESOLVED once
   the money is out, with an event trail of how.
"""

from decimal import Decimal

from django.db import transaction
from django.db.models import Count, Exists, OuterRef, Q, Subquery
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
    EmergencyAdvancePayout as Record, EmergencyAdvancePayoutEvent as Event, PayPeriod,
    PayrollRecord, PayrollRun, SalaryAdvance,
)
from service_payroll.reports.base.recovery import SETTLED_PERIOD_STATUSES
from service_payroll.serializers import (
    EmergencyAdvancePayoutDetailSerializer, EmergencyAdvancePayoutListSerializer,
)
from service_payroll.utils.utils_payroll.payroll_location import payroll_location_q

from . import state as S
from .resolution import (
    ADVANCE_DEAD, ADVANCE_IN_FLIGHT, employee_record_for_period, log_event, refresh, resolving,
)

__all__ = ['EmergencyAdvancePayoutUtils', 'employee_record_for_period', 'employee_context']

ZERO = Decimal('0.00')


def employee_context(employee):
    """The side panels of the create modal: last salary paid, last advance, open records."""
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
    open_records = (
        Record.objects.filter(employee=employee, status__in=Record.OPEN_STATUSES)
        .select_related('pay_period').order_by('pay_period__start_date')
    )
    return {
        'last_salary_disbursement': {
            'payroll_record_id': record.pk,
            'payroll_run_id': record.payroll_run_id,
            'payroll_run_name': record.payroll_run.run_name,
            'pay_period_name': record.payroll_run.pay_period.period_name,
            'gross_salary': S.money(record.gross_salary),
            'net_salary': S.money(record.net_salary),
            'amount_paid': S.money(record.amount_paid),
            'payment_status': record.payment_status,
            'payment_date': record.payment_date,
            'payment_method': record.payment_method or None,
        } if record else None,
        'last_salary_advance': {
            'id': advance.pk,
            'advance_amount': S.money(advance.advance_amount),
            'advance_date': advance.advance_date,
            'status': advance.status,
            'status_display': advance.get_status_display(),
            'recovery_installments': advance.recovery_installments,
            'installment_amount': S.money(advance.installment_amount),
            'total_recovered': S.money(advance.total_recovered),
            'remaining_balance': S.money(advance.remaining_balance),
            'recovery_period_name': advance.recovery_start_period.period_name
            if advance.recovery_start_period_id else None,
        } if advance else None,
        'open_records': [
            {'id': row.pk, 'pay_period_name': row.pay_period.period_name, 'amount': row.amount,
             'status': row.status, 'status_display': row.get_status_display()}
            for row in open_records
        ],
    }


# --- the list's "next step", from annotations rather than one query per row ----------------

def _employee_payroll(field):
    return Subquery(
        PayrollRecord.objects
        .filter(employee_id=OuterRef('employee_id'), payroll_run__pay_period_id=OuterRef('pay_period_id'))
        .exclude(payroll_run__status='CANCELLED')
        .order_by('-payroll_run__created_at')
        .values(field)[:1]
    )


def annotate_progress(queryset):
    return queryset.annotate(
        live_payroll_status=_employee_payroll('payroll_run__status'),
        live_payroll_is_paid=_employee_payroll('is_paid'),
        live_payroll_run_id=_employee_payroll('payroll_run_id'),
        live_payroll_run_name=_employee_payroll('payroll_run__run_name'),
    )


_PAYABLE = Q(live_payroll_status='APPROVED', live_payroll_is_paid=False)
_ADVANCE_LIVE = Q(salary_advance__status__in=ADVANCE_IN_FLIGHT)

NEXT_ACTION_Q = {
    S.PAY_FROM_PAYROLL: Q(status=Record.STATUS_UNRESOLVED) & _PAYABLE,
    S.START_ADVANCE: Q(status=Record.STATUS_UNRESOLVED) & ~_PAYABLE,
    S.SUBMIT_ADVANCE: Q(status=Record.STATUS_IN_PROGRESS, salary_advance__status='DRAFT'),
    S.AWAIT_APPROVAL: Q(status=Record.STATUS_IN_PROGRESS, salary_advance__status='PENDING'),
    S.DISBURSE_ADVANCE: Q(status=Record.STATUS_IN_PROGRESS,
                          salary_advance__status__in=('APPROVED', 'PARTIALLY_DISBURSED')),
    S.NONE: Q(status=Record.STATUS_RESOLVED),
}


def quick_next_action(record):
    """The list's next step for an annotated row. The detail page's is exact (holds, open
    early payout requests, periods an advance can no longer recover from)."""
    if record.status == Record.STATUS_RESOLVED:
        return S.NONE
    advance = record.salary_advance
    if advance is not None and advance.status in ADVANCE_IN_FLIGHT:
        return {'DRAFT': S.SUBMIT_ADVANCE, 'PENDING': S.AWAIT_APPROVAL}.get(advance.status, S.DISBURSE_ADVANCE)
    if getattr(record, 'live_payroll_status', None) == 'APPROVED' and not record.live_payroll_is_paid:
        return S.PAY_FROM_PAYROLL
    return S.START_ADVANCE


class EmergencyAdvancePayoutUtils(AuditLogMixin):
    """Requests for the Emergency Advance & Early Payouts screens."""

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
        queryset = Record.objects.select_related(
            'employee', 'employee__employee_company', 'pay_period', 'payroll_run',
            'salary_advance', 'salary_advance__recovery_start_period',
            'payroll_record', 'payroll_payment', 'payroll_payment__payroll_run',
            'created_by', 'updated_by', 'resolved_by', 'route_started_by',
        )
        if lock:
            queryset = queryset.select_for_update(of=('self',))
        instance = queryset.filter(pk=pk).first()
        if not instance:
            raise ValidationError(f'No emergency record found with id {pk}.')
        PrivateUserData.can_action(self.request, instance.employee.employee_company_id)
        return instance

    def _actor(self):
        return EmployeeBasicInformation.objects.filter(employee_id=self.request.user.username).first()

    def _detail(self, pk):
        instance = self._get_instance(pk)
        return EmergencyAdvancePayoutDetailSerializer(instance, context={'request': self.request}).data

    # --- metadata --------------------------------------------------------------------

    def utils(self):
        builder = MetadataBuilder(self.request)
        params = self.request.query_params
        if params.get('static') == 'true':
            builder.add_serializer('companies', self.companies, CompanyListSerializer)
            builder.add_choices('status', Record.STATUS_CHOICES)
            builder.add_choices('route', Record.ROUTE_CHOICES)
            builder.add_choices('next_action', S.NEXT_ACTION_CHOICES)
        if params.get('employee') == 'true':
            builder.add_employee(status=['Active'],all=True)
        if params.get('pay_period') == 'true':
            self._add_pay_periods(builder)
        return builder.build()

    def _add_pay_periods(self, builder):
        """Pay periods for the dropdowns. For the create modal (``scope=create``): periods a
        record can still be raised against, each carrying the employee's payroll status —
        unsettled ones, plus any whose payroll for this employee is approved but unpaid."""
        company_id = builder.require_company()
        employee_id = self.request.query_params.get('employee_id')
        queryset = PayPeriod.objects.filter(company_id=company_id)
        values = ['id', 'period_name', 'start_date', 'end_date', 'status']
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

    def creation_state(self):
        company_id = self._require_company_id()
        employee = self._employee(self.request.query_params.get('employee_id'), company_id)
        period = self._pay_period(self.request.query_params.get('pay_period_id'), company_id)
        return S.creation_state(employee, period)

    # --- list / summary / detail -----------------------------------------------------

    def _filtered(self, *, with_status=True):
        company_id = self._require_company_id()
        queryset = annotate_progress(
            Record.objects.select_related('employee', 'pay_period', 'payroll_run', 'salary_advance')
            .filter(payroll_location_q(self.locations), employee__employee_company_id=company_id)
        )
        params = self.request.query_params
        if with_status and params.get('status'):
            queryset = queryset.filter(status=params['status'])
        if params.get('route'):
            queryset = queryset.filter(resolution_route=params['route'])
        if with_status and params.get('next_action') in NEXT_ACTION_Q:
            queryset = queryset.filter(NEXT_ACTION_Q[params['next_action']])
        if params.get('employee_id'):
            queryset = queryset.filter(employee__employee_id=params['employee_id'])
        if params.get('pay_period_id'):
            queryset = queryset.filter(pay_period_id=params['pay_period_id'])
        search = (params.get('search') or '').strip()
        if search:
            queryset = NameSearch.annotate(queryset, name_fields=(
                'employee__employee_first_name', 'employee__employee_middle_name',
                'employee__employee_last_name',
            ))
            query = (NameSearch.build_q(search)
                     | Q(employee__employee_id__icontains=search)
                     | Q(pay_period__period_name__icontains=search)
                     | Q(reason__icontains=search))
            if search.lstrip('#').isdigit():
                query |= Q(pk=int(search.lstrip('#')))
            queryset = queryset.filter(query)
        return queryset

    def fetch_all(self):
        queryset = self._filtered().order_by('-created_at')
        paginator = Pagination()
        page = paginator.paginate_queryset(queryset, self.request)
        data = paginator.get_paginated_response(
            EmergencyAdvancePayoutListSerializer(page, many=True, context={'request': self.request}).data
        )
        self.log_action(request=self.request, action='READ', model_name='EmergencyAdvancePayout', record_id='all')
        return data

    def summary(self):
        """The KPI strip: counts across the list's filters, ignoring status and next step."""
        queryset = self._filtered(with_status=False)
        counts = queryset.aggregate(
            total=Count('pk'),
            unresolved=Count('pk', filter=Q(status=Record.STATUS_UNRESOLVED)),
            in_progress=Count('pk', filter=Q(status=Record.STATUS_IN_PROGRESS)),
            resolved=Count('pk', filter=Q(status=Record.STATUS_RESOLVED)),
            payable_now=Count('pk', filter=NEXT_ACTION_Q[S.PAY_FROM_PAYROLL]),
            needs_advance=Count('pk', filter=NEXT_ACTION_Q[S.START_ADVANCE]),
            awaiting_approval=Count('pk', filter=NEXT_ACTION_Q[S.AWAIT_APPROVAL]),
            to_disburse=Count('pk', filter=NEXT_ACTION_Q[S.DISBURSE_ADVANCE] | NEXT_ACTION_Q[S.SUBMIT_ADVANCE]),
        )
        return counts

    @transaction.atomic
    def fetch(self, pk):
        # Brought up to date on every open: a flow this module has no hook in (a reversal
        # written with a bulk update, say) is still reflected the next time anyone looks.
        instance = self._get_instance(pk, lock=True)
        refresh(instance)
        self.log_action(request=self.request, action='READ', model_name='EmergencyAdvancePayout', record_id=str(pk))
        return self._detail(pk)

    # --- record -----------------------------------------------------------------------

    def _clean_amount(self, raw, maximum=None):
        if raw in (None, ''):
            raise ValidationError({'amount': 'Amount is required.'})
        try:
            amount = S.money(raw)
        except Exception:
            raise ValidationError({'amount': f"'{raw}' is not a valid amount."})
        if amount <= ZERO:
            raise ValidationError({'amount': 'Amount must be greater than zero.'})
        if maximum is not None and amount > maximum:
            raise ValidationError({'amount': f'At most {maximum:,.2f} can be paid for this period.'})
        return amount

    @transaction.atomic
    def create(self):
        data = self.request.data
        company_id = self._require_company_id(data)
        employee = self._employee(data.get('employee'), company_id)
        period = self._pay_period(data.get('pay_period'), company_id)
        # One open record per employee and period: lock the employee row so two creates
        # for the same person queue rather than both passing the check.
        EmployeeBasicInformation.objects.select_for_update().filter(pk=employee.pk).first()
        state = S.creation_state(employee, period)
        if state['blocked_reason']:
            raise ValidationError(state['blocked_reason'])
        reason = (data.get('reason') or '').strip()
        if not reason:
            raise ValidationError({'reason': 'Say why the employee needs the money now.'})
        amount = self._clean_amount(data.get('amount', state['suggested_amount']), state['max_amount'])
        actor = self._actor()
        instance = Record.objects.create(
            employee=employee,
            pay_period=period,
            payroll_run_id=(state['payroll']['run'] or {}).get('id'),
            status=Record.STATUS_UNRESOLVED,
            amount=amount,
            suggested_amount=state['suggested_amount'],
            amount_basis=state['amount_basis'],
            reason=reason,
            remarks=(data.get('remarks') or '').strip(),
            created_by=actor,
            updated_by=actor,
        )
        route = 'payroll disbursement' if state['route'] == S.ROUTE_PAYROLL else 'a salary advance'
        log_event(instance, Event.CREATED,
                  f'Recorded {amount:,.2f} for {period.period_name}; to be resolved through {route}.', actor,
                  route=state['route'])
        return self._detail(instance.pk)

    @transaction.atomic
    def update(self, pk):
        instance = self._get_instance(pk, lock=True)
        refresh(instance)
        if instance.status != Record.STATUS_UNRESOLVED or (
                instance.salary_advance and instance.salary_advance.status not in ADVANCE_DEAD):
            raise ValidationError('Only an unresolved record with no advance in progress can be edited.')
        data = self.request.data
        fields = ['updated_by', 'updated_at']
        changes = []
        if 'amount' in data:
            state = S.creation_state(instance.employee, instance.pay_period, exclude_record_id=instance.pk)
            if state['blocked_reason']:
                raise ValidationError(state['blocked_reason'])
            amount = self._clean_amount(data.get('amount'), state['max_amount'])
            if amount != instance.amount:
                changes.append(f'amount {instance.amount:,.2f} → {amount:,.2f}')
            instance.amount = amount
            instance.suggested_amount = state['suggested_amount']
            instance.amount_basis = state['amount_basis']
            fields += ['amount', 'suggested_amount', 'amount_basis']
        for name in ('reason', 'remarks'):
            if name in data:
                value = (data.get(name) or '').strip()
                if name == 'reason' and not value:
                    raise ValidationError({'reason': 'Reason cannot be empty.'})
                if value != getattr(instance, name):
                    changes.append(name)
                setattr(instance, name, value)
                fields.append(name)
        instance.updated_by = self._actor()
        instance.save(update_fields=fields)
        if changes:
            log_event(instance, Event.EDITED, 'Edited: ' + ', '.join(changes) + '.', instance.updated_by)
        return self._detail(instance.pk)

    @transaction.atomic
    def delete(self, pk):
        instance = self._get_instance(pk, lock=True)
        refresh(instance)
        if instance.status != Record.STATUS_UNRESOLVED or (
                instance.salary_advance and instance.salary_advance.status not in ADVANCE_DEAD):
            raise ValidationError('Only an unresolved record with no advance in progress can be deleted.')
        instance.delete()
        return {'id': int(pk)}

    # --- resolve ----------------------------------------------------------------------

    def resolution(self, pk):
        with transaction.atomic():
            instance = self._get_instance(pk, lock=True)
            refresh(instance)
        return S.resolution_state(self._get_instance(pk))

    def resolve_via_payroll(self, pk):
        """Pay the record from the employee's approved payroll, through the same
        ``PayrollUtils.mark_as_paid`` the Payroll Disbursement page uses — so the voucher, the
        payment ledger, the bank advice and the payslip are exactly a disbursement's.

        Every check that can refuse is made before ``mark_as_paid`` posts the voucher, and the
        whole thing is one transaction, so a refusal from ERP leaves the record unresolved.
        """
        from service_payroll.utils.utils_payroll.utils_payroll import PayrollUtils

        data = self.request.data
        payment_date = data.get('payment_date') or timezone.localdate()
        send_emails = data.get('send_emails', True)
        with transaction.atomic():
            instance = self._get_instance(pk, lock=True)
            refresh(instance)
            state = S.resolution_state(instance)
            if state['next_action']['key'] != S.PAY_FROM_PAYROLL:
                raise ValidationError(state['blocked_reason'] or
                                      'This record cannot be paid from payroll: ' + (
                                          state['next_action']['hint'] or state['next_action']['label']))
            outstanding = state['payroll']['outstanding']
            amount = self._clean_amount(
                (data.get('amounts') or {}).get(str(instance.employee.employee_id))
                or data.get('amount') or state['pay_amount'],
                outstanding,
            )
            run = PayrollRun.objects.select_related('company', 'pay_period').get(pk=state['payroll']['run']['id'])
            employee_id = instance.employee.employee_id
            with resolving(instance.pk):
                result = PayrollUtils(self.request).mark_as_paid(
                    self.request, run, [employee_id], payment_date, send_emails,
                    disbursement=data.get('disbursement') or None,
                    amounts={str(employee_id): str(amount)} if amount < outstanding else None,
                )
            if not result or employee_id not in (result.get('paid') or []) + (result.get('part_paid') or []):
                raise ValidationError('Nothing was paid: the salary is already paid or on hold.')
            instance.refresh_from_db()
            if instance.status != Record.STATUS_RESOLVED:
                raise ValidationError('The payment went through but the record did not resolve; nothing was saved.')
            self.log_action(
                request=self.request, action='UPDATE', model_name='EmergencyAdvancePayout', record_id=str(pk),
                changes={'action': 'RESOLVE_VIA_PAYROLL', 'payroll_run': run.run_name,
                         'amount': str(amount), 'payment_date': str(payment_date)},
            )
        return self._detail(pk)

    def start_advance(self, pk):
        """Raise the salary advance that will resolve this record, and (by default) submit it.

        The advance is created exactly as Salary Advance Management creates one — same
        serializer, same caps — recovering from the record's own pay period in one go. It is
        committed before it is submitted: if the approval engine cannot be reached the draft
        stays, linked, and the record's next step is to submit it.
        """
        from service_payroll.serializers import SalaryAdvanceSerializer
        from service_payroll.utils.utils_salary_advance.utils_salary_advance_creation_workflow import (
            SalaryAdvanceUtils,
        )

        data = self.request.data
        with transaction.atomic():
            instance = self._get_instance(pk, lock=True)
            refresh(instance)
            state = S.resolution_state(instance)
            if state['next_action']['key'] != S.START_ADVANCE:
                raise ValidationError(state['blocked_reason'] or
                                      'A salary advance cannot be raised from this record now: '
                                      + (state['next_action']['hint'] or state['next_action']['label']))
            amount = self._clean_amount(data.get('amount') or instance.amount)
            serializer = SalaryAdvanceSerializer(data={
                'employee': instance.employee.employee_id,
                'advance_amount': str(amount),
                'advance_date': str(timezone.localdate()),
                'recovery_start_period': instance.pay_period_id,
                'recovery_installments': 1,
                'reason': instance.reason or f'Emergency record #{instance.pk}',
                'remarks': (data.get('remarks') or instance.remarks or '').strip(),
            }, context={'request': self.request})
            if not serializer.is_valid():
                raise ValidationError(serializer.errors)
            advance = serializer.save(created_by_id=self.request.user.username)
            actor = self._actor()
            previous = instance.salary_advance
            instance.salary_advance = advance
            instance.route_started_at = timezone.now()
            instance.route_started_by = actor
            instance.save(update_fields=['salary_advance', 'route_started_at', 'route_started_by', 'updated_at'])
            log_event(instance, Event.ADVANCE_CREATED,
                      f'Salary advance #{advance.pk} raised for {amount:,.2f}, recovering from '
                      f'{instance.pay_period.period_name}'
                      + (f' (replacing #{previous.pk}, {previous.get_status_display().lower()})' if previous else '')
                      + '.', actor, advance_id=advance.pk)
            refresh(instance, actor)

        submit_error = None
        if data.get('submit_now', True) not in (False, 'false', '0', 0):
            try:
                SalaryAdvanceUtils(self.request).submit(advance.pk)
            except Exception as exc:
                from system_manager.utils.error_handler import flatten_error
                submit_error = flatten_error(exc)
        result = self._detail(pk)
        result['submit_error'] = submit_error
        return result

    # --- payroll warnings -------------------------------------------------------------

    def for_run(self):
        """Emergency records a payroll run should know about, grouped by what they need."""
        run_id = self.request.query_params.get('payroll_run_id')
        run = PayrollRun.objects.select_related('pay_period', 'company').filter(pk=run_id).first()
        if run is None:
            raise ValidationError('Payroll run not found.')
        PrivateUserData.can_action(self.request, run.company_id)
        records = (
            Record.objects.select_related('employee', 'salary_advance')
            .filter(pay_period_id=run.pay_period_id, status__in=Record.OPEN_STATUSES,
                    employee__in=PayrollRecord.objects.filter(payroll_run=run).values('employee'))
            .annotate(payroll_is_paid=Exists(PayrollRecord.objects.filter(
                payroll_run=run, employee_id=OuterRef('employee_id'), is_paid=True)))
            .order_by('employee__employee_id')
        )
        approved = run.status == 'APPROVED'
        groups = {
            'payable_now': {
                'severity': 'warning', 'title': 'Emergency requests payable from this payroll',
                'hint': 'Payroll is approved but these salaries are not disbursed yet. Pay them from '
                        'the record, or disburse them here — either resolves the record.',
            },
            'needs_advance': {
                'severity': 'danger', 'title': 'Emergency requests with no advance yet',
                'hint': 'This payroll is not approved, so these can only be met by a salary advance, '
                        'and none has been raised.',
            },
            'advance_in_flight': {
                'severity': 'info', 'title': 'Emergency advances not disbursed yet',
                'hint': 'The advance is not recovered by this payroll until it is disbursed; '
                        'recalculate the employee afterwards.' if run.status in ('DRAFT', 'CALCULATED', 'FINALIZED')
                else 'Paying the salary first makes the advance impossible to approve or disburse.',
            },
        }
        for group in groups.values():
            group['employees'] = []
        by_employee = {}
        for record in records:
            advance = record.salary_advance
            if advance is not None and advance.status == 'REJECTED':
                # A signatory already turned this request down — the payroll has nothing to act on.
                continue
            if advance is not None and advance.status in ADVANCE_IN_FLIGHT:
                key = 'advance_in_flight'
            elif approved and not record.payroll_is_paid:
                key = 'payable_now'
            elif not approved:
                key = 'needs_advance'
            else:
                continue
            row = {
                'record_id': record.pk,
                'employee_id': record.employee.employee_id,
                'employee_name': record.employee.employee_full_name(),
                'amount': record.amount,
                'status': record.status,
                'advance_id': advance.pk if advance else None,
                'advance_status': advance.status if advance else None,
                'advance_status_display': advance.get_status_display() if advance else None,
                'group': key,
            }
            groups[key]['employees'].append(row)
            by_employee.setdefault(record.employee.employee_id, []).append(row)
        result = [dict(key=key, count=len(group['employees']), **group)
                  for key, group in groups.items() if group['employees']]
        return {
            'payroll_run_id': run.pk,
            'payroll_run_status': run.status,
            'pay_period_name': run.pay_period.period_name,
            'record_count': sum(group['count'] for group in result),
            'employee_count': len(by_employee),
            'groups': result,
            'by_employee': by_employee,
        }
