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

from django.core.exceptions import ValidationError as DjangoValidationError
from django.db import transaction
from django.db.models import Count, Exists, OuterRef, Q, Subquery
from django.utils import timezone
from rest_framework.exceptions import ValidationError

from business_company.serializers import CompanyListSerializer
from employee.models import EmployeeBasicInformation
from system_manager.utils.audit_log import AuditLogMixin
from system_manager.utils.error_handler import flatten_error
from system_manager.utils.metadata_builder import MetadataBuilder
from system_manager.utils.name_search import NameSearch
from system_manager.utils.pagination import Pagination
from system_manager.utils.private_user_data import PrivateUserData

from service_payroll.models import (
    AdvanceDisbursement, EmergencyAdvancePayout as Record, EmergencyAdvancePayoutEvent as Event, PayPeriod,
    PayrollRecord, PayrollRun, SalaryAdvance,
)
from service_payroll.reports.base.recovery import SETTLED_PERIOD_STATUSES
from service_payroll.serializers import (
    EmergencyAdvancePayoutDetailSerializer, EmergencyAdvancePayoutListSerializer,
)
from service_payroll.utils.utils_payroll.payroll_location import (
    payroll_location_name, payroll_location_q,
)

from . import state as S
from .resolution import (
    ADVANCE_DEAD, ADVANCE_IN_FLIGHT, employee_record_for_period, log_event, refresh, resolving,
)

__all__ = ['EmergencyAdvancePayoutUtils', 'employee_record_for_period', 'employee_context']

ZERO = Decimal('0.00')

#: Most records one bulk action on the list takes (two pages of the largest page size).
BULK_LIMIT = 100


class BulkRowsError(ValidationError):
    """A bulk create refused, with the failing rows as they were (index, ids, message)."""

    def __init__(self, message, rows):
        super().__init__(message)
        self.rows = rows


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
        # Latest posted payout on the record's advance; the serializer prefers the payroll
        # payment's date when the record was paid from payroll.
        advance_disbursement_date=Subquery(
            AdvanceDisbursement.objects
            .filter(advance_id=OuterRef('salary_advance_id'), status=AdvanceDisbursement.STATUS_POSTED)
            .order_by('-disbursement_date', '-pk')
            .values('disbursement_date')[:1]
        ),
    )


_PAYABLE = Q(live_payroll_status='APPROVED', live_payroll_is_paid=False)
_ADVANCE_LIVE = Q(salary_advance__status__in=ADVANCE_IN_FLIGHT)

NEXT_ACTION_Q = {
    S.PAY_FROM_PAYROLL: Q(status=Record.STATUS_UNRESOLVED) & _PAYABLE,
    # ~_PAYABLE alone is NULL in SQL when the period has no payroll yet, which hid exactly the
    # records that need an advance most.
    S.START_ADVANCE: Q(status=Record.STATUS_UNRESOLVED) & (~_PAYABLE | Q(live_payroll_status__isnull=True)),
    S.SUBMIT_ADVANCE: Q(status=Record.STATUS_IN_PROGRESS, salary_advance__status='DRAFT'),
    S.AWAIT_APPROVAL: Q(status=Record.STATUS_IN_PROGRESS, salary_advance__status='PENDING'),
    S.DISBURSE_ADVANCE: Q(status=Record.STATUS_IN_PROGRESS) & (
        Q(salary_advance__status__in=('APPROVED', 'PARTIALLY_DISBURSED'))
        | Q(excess_advance__status__in=('APPROVED', 'PARTIALLY_DISBURSED'))),
    S.NONE: Q(status=Record.STATUS_RESOLVED),
}


def quick_next_action(record):
    """The list's next step for an annotated row. The detail page's is exact (holds, open
    early payout requests, periods an advance can no longer recover from)."""
    if record.status == Record.STATUS_RESOLVED:
        return S.NONE
    excess = record.excess_advance
    if excess is not None and excess.status in ADVANCE_IN_FLIGHT:
        return S.DISBURSE_ADVANCE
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
        # ``record_id``: the record being edited, so it does not block its own period.
        record_id = self.request.query_params.get('record_id')
        if record_id and not str(record_id).isdigit():
            raise ValidationError({'record_id': 'Invalid record id.'})
        return S.creation_state(employee, period, exclude_record_id=int(record_id) if record_id else None)

    # --- list / summary / detail -----------------------------------------------------

    def _filtered(self, *, with_status=True):
        company_id = self._require_company_id()
        queryset = annotate_progress(
            Record.objects.select_related('employee', 'pay_period', 'payroll_run', 'salary_advance',
                                          'payroll_payment')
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

    @staticmethod
    def _acknowledged(value):
        return value in (True, 'true', 'True', '1', 1, 'on')

    def _checked_amount(self, state, amount_raw, acknowledged):
        """The amount to record against ``state`` (a ``creation_state``), checked as on create.

        Returns ``(amount, excess, adopt)``: ``excess`` above the predicted maximum (needs
        ``acknowledged``), and the open advance for the period to take over, locked, or None.
        """
        amount = self._clean_amount(
            amount_raw if amount_raw not in (None, '') else state['suggested_amount'])
        excess = S.over_cap(state, amount)
        if excess > ZERO and not acknowledged:
            raise ValidationError({
                'amount': f'{amount:,.2f} is {excess:,.2f} above the {state["cap"]:,.2f} the system '
                          'predicts can be paid. Confirm the amount to record it anyway; payroll '
                          'recovers the excess and carries forward what does not fit.',
                'code': 'over_cap',
            })
        if (excess > ZERO and state['route'] == S.ROUTE_PAYROLL
                and not state['excess_recovery_period']):
            raise ValidationError({'amount': (
                f'Only {state["cap"]:,.2f} of the salary is left to pay, and the rest would be an '
                'advance recovered from the next pay period, which does not exist yet. Create it '
                'first, or record at most the salary owed.')})
        adopt = None
        if state['route'] == S.ROUTE_ADVANCE and state['adopt_advance']:
            adopt = SalaryAdvance.objects.select_for_update().get(pk=state['adopt_advance']['id'])
            if amount < adopt.disbursed_amount:
                raise ValidationError({'amount': (
                    f'Salary advance #{adopt.pk} has already paid out {adopt.disbursed_amount:,.2f}; '
                    'the record cannot be for less.')})
        return amount, excess, adopt

    def _adopt_advance(self, instance, adopt, amount, actor):
        """Make ``adopt`` (an open advance for the record's period) part of ``instance``."""
        from . import rules

        if adopt.advance_amount != amount:
            adopt.advance_amount = amount
            adopt.save()
        instance.salary_advance = adopt
        instance.route_started_at = timezone.now()
        instance.route_started_by = actor
        instance.save(update_fields=['salary_advance', 'route_started_at', 'route_started_by',
                                     'updated_at'])
        log_event(instance, Event.ADVANCE_ADOPTED,
                  f'Salary advance #{adopt.pk} ({adopt.get_status_display().lower()}) for this '
                  f'period is now part of this record, for {amount:,.2f}.', actor,
                  advance_id=adopt.pk)
        if adopt.status in ('DRAFT', 'PENDING'):
            rules.approve_now(adopt, actor, instance)
        refresh(instance, actor)

    def _create_one(self, employee, period, *, amount_raw, reason, remarks, acknowledged, actor):
        """Record one emergency for ``employee`` in ``period``. Caller holds the transaction.

        Refused only when the period is already paid (see ``state.creation_state``). An amount
        above the predicted maximum needs ``acknowledged``. An advance already open for the
        period is taken over: linked, approved on the spot, and set to the recorded amount.
        """
        # One open record per employee and period: lock the employee row so two creates
        # for the same person queue rather than both passing the check.
        EmployeeBasicInformation.objects.select_for_update().filter(pk=employee.pk).first()
        state = S.creation_state(employee, period)
        if state['blocked_reason']:
            raise ValidationError(state['blocked_reason'])
        reason = (reason or '').strip()
        if not reason:
            raise ValidationError({'reason': 'Say why the employee needs the money now.'})
        amount, excess, adopt = self._checked_amount(state, amount_raw, acknowledged)

        instance = Record.objects.create(
            employee=employee,
            pay_period=period,
            payroll_run_id=(state['payroll']['run'] or {}).get('id'),
            status=Record.STATUS_UNRESOLVED,
            amount=amount,
            suggested_amount=state['cap'] if state['cap'] is not None else state['suggested_amount'],
            amount_basis=state['amount_basis'],
            over_cap_acknowledged=excess > ZERO,
            reason=reason,
            remarks=(remarks or '').strip(),
            created_by=actor,
            updated_by=actor,
        )
        route = 'payroll disbursement' if state['route'] == S.ROUTE_PAYROLL else 'a salary advance'
        log_event(instance, Event.CREATED,
                  f'Recorded {amount:,.2f} for {period.period_name}; to be resolved through {route}'
                  + (f' ({excess:,.2f} above the predicted {state["cap"]:,.2f}, confirmed)'
                     if excess > ZERO else '') + '.', actor, route=state['route'])

        if adopt is not None:
            self._adopt_advance(instance, adopt, amount, actor)
        return instance

    @transaction.atomic
    def create(self):
        from . import rules

        data = self.request.data
        company_id = self._require_company_id(data)
        employee = self._employee(data.get('employee'), company_id)
        period = self._pay_period(data.get('pay_period'), company_id)
        actor = self._actor()
        instance = self._create_one(
            employee, period, amount_raw=data.get('amount'), reason=data.get('reason'),
            remarks=data.get('remarks'), acknowledged=self._acknowledged(data.get('acknowledge_over_cap')),
            actor=actor)
        transaction.on_commit(lambda: rules.notify_disbursers([instance], actor))
        return self._detail(instance.pk)

    MAX_BULK_ROWS = 200

    def bulk_create(self):
        """Record emergencies for several employees and pay periods at once.

        Body: ``company_id`` and ``rows`` - ``[{employee, pay_period, amount, reason, remarks,
        acknowledge_over_cap}]``; a row without ``reason`` takes the body's ``reason``.
        ``preview=true`` (query or body) checks every row and returns what each would become -
        route, suggested amount, the predicted maximum, warnings, or why it cannot be recorded
        - without saving anything. Otherwise all rows are recorded in one transaction, or none
        is: any row that fails is reported by index and nothing is saved.
        """
        from . import rules

        data = self.request.data
        company_id = self._require_company_id(data)
        rows = data.get('rows') or []
        if not isinstance(rows, list) or not rows:
            raise ValidationError({'rows': 'Add at least one employee and pay period.'})
        if len(rows) > self.MAX_BULK_ROWS:
            raise ValidationError({'rows': f'At most {self.MAX_BULK_ROWS} rows at a time.'})
        seen = set()
        for index, row in enumerate(rows):
            key = (str(row.get('employee') or ''), str(row.get('pay_period') or ''))
            if key in seen:
                raise ValidationError({'rows': f'Row {index + 1} repeats an employee and pay period '
                                               'already in the list.'})
            seen.add(key)
        preview = self._acknowledged(self.request.query_params.get('preview') or data.get('preview'))
        default_reason = (data.get('reason') or '').strip()

        if preview:
            results = []
            for index, row in enumerate(rows):
                try:
                    employee = self._employee(row.get('employee'), company_id)
                    period = self._pay_period(row.get('pay_period'), company_id)
                    state = S.creation_state(employee, period)
                    amount = row.get('amount')
                    amount = S.money(amount) if amount not in (None, '') else state['suggested_amount']
                    results.append({
                        'index': index, 'employee': employee.employee_id,
                        'employee_name': employee.employee_full_name(),
                        'pay_period': period.pk, 'pay_period_name': period.period_name,
                        'route': state['route'], 'suggested_amount': state['suggested_amount'],
                        'cap': state['cap'], 'amount': amount,
                        'over_cap': S.over_cap(state, amount),
                        'adopt_advance': state['adopt_advance'],
                        'suggested_from': state.get('suggested_from'),
                        'recovery_period': state['recovery_period'],
                        'warnings': state['warnings'], 'blocked_reason': state['blocked_reason'],
                    })
                except ValidationError as exc:
                    from system_manager.utils.error_handler import flatten_error
                    results.append({'index': index, 'blocked_reason': flatten_error(exc)})
            return {'preview': True, 'rows': results,
                    'ok': all(not r.get('blocked_reason') for r in results)}

        actor = self._actor()
        created, errors = [], []
        with transaction.atomic():
            for index, row in enumerate(rows):
                sid = transaction.savepoint()
                try:
                    employee = self._employee(row.get('employee'), company_id)
                    period = self._pay_period(row.get('pay_period'), company_id)
                    created.append(self._create_one(
                        employee, period, amount_raw=row.get('amount'),
                        reason=row.get('reason') or default_reason, remarks=row.get('remarks'),
                        acknowledged=self._acknowledged(row.get('acknowledge_over_cap')),
                        actor=actor))
                    transaction.savepoint_commit(sid)
                except ValidationError as exc:
                    transaction.savepoint_rollback(sid)
                    from system_manager.utils.error_handler import flatten_error
                    errors.append({'index': index, 'employee': row.get('employee'),
                                   'pay_period': row.get('pay_period'), 'error': flatten_error(exc)})
            if errors:
                transaction.set_rollback(True)
            else:
                transaction.on_commit(lambda: rules.notify_disbursers(created, actor))
        if errors:
            raise BulkRowsError(f'{len(errors)} of {len(rows)} rows could not be recorded, so none '
                                'was. Fix them and try again.', errors)
        self.log_action(request=self.request, action='CREATE', model_name='EmergencyAdvancePayout',
                        record_id=','.join(str(r.pk) for r in created),
                        changes={'action': 'BULK_CREATE', 'count': len(created)})
        return {'created': [r.pk for r in created], 'count': len(created),
                'total': str(sum((r.amount for r in created), ZERO))}

    @transaction.atomic
    def update(self, pk):
        instance = self._get_instance(pk, lock=True)
        refresh(instance)
        if instance.status != Record.STATUS_UNRESOLVED or (
                instance.salary_advance and instance.salary_advance.status not in ADVANCE_DEAD):
            raise ValidationError('Only an unresolved record with no advance in progress can be edited.')
        data = self.request.data
        actor = self._actor()
        fields = ['updated_by', 'updated_at']
        changes = []
        adopt = None
        period_changed = (data.get('pay_period') not in (None, '')
                          and str(data.get('pay_period')) != str(instance.pay_period_id))
        if period_changed:
            # Moving the record to another period: checked as if it were recorded there now.
            EmployeeBasicInformation.objects.select_for_update().filter(pk=instance.employee_id).first()
            period = self._pay_period(data.get('pay_period'), instance.employee.employee_company_id)
            state = S.creation_state(instance.employee, period, exclude_record_id=instance.pk)
            if state['blocked_reason']:
                raise ValidationError(state['blocked_reason'])
            amount, excess, adopt = self._checked_amount(
                state, data.get('amount'), self._acknowledged(data.get('acknowledge_over_cap')))
            changes.append(f'pay period {instance.pay_period.period_name} → {period.period_name}')
            if amount != instance.amount:
                changes.append(f'amount {instance.amount:,.2f} → {amount:,.2f}')
            instance.pay_period = period
            instance.payroll_run_id = (state['payroll']['run'] or {}).get('id')
            instance.amount = amount
            instance.suggested_amount = state['cap'] if state['cap'] is not None else state['suggested_amount']
            instance.amount_basis = state['amount_basis']
            instance.over_cap_acknowledged = excess > ZERO
            fields += ['pay_period', 'payroll_run', 'amount', 'suggested_amount', 'amount_basis',
                       'over_cap_acknowledged']
        elif 'amount' in data:
            state = S.creation_state(instance.employee, instance.pay_period, exclude_record_id=instance.pk)
            if state['blocked_reason']:
                raise ValidationError(state['blocked_reason'])
            amount, excess, _ = self._checked_amount(
                state, data.get('amount'),
                self._acknowledged(data.get('acknowledge_over_cap')) or instance.over_cap_acknowledged)
            instance.over_cap_acknowledged = excess > ZERO
            fields.append('over_cap_acknowledged')
            if amount != instance.amount:
                changes.append(f'amount {instance.amount:,.2f} → {amount:,.2f}')
            instance.amount = amount
            instance.suggested_amount = state['cap'] if state['cap'] is not None else state['suggested_amount']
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
        instance.updated_by = actor
        instance.save(update_fields=fields)
        if changes:
            log_event(instance, Event.EDITED, 'Edited: ' + ', '.join(changes) + '.', actor)
        if adopt is not None:
            self._adopt_advance(instance, adopt, instance.amount, actor)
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

    def _payroll_plan(self, instance, requested_raw=None):
        """What paying locked ``instance`` from payroll comes to, checked before anything is paid.

        Returns ``{employee_id, amount, outstanding, excess, run_id}``: ``amount`` is the salary
        part (never above what is owed) and ``excess`` the confirmed rest of the record, which
        becomes an advance recovered from the next period.
        """
        refresh(instance)
        state = S.resolution_state(instance)
        if state['next_action']['key'] != S.PAY_FROM_PAYROLL:
            raise ValidationError(state['blocked_reason'] or
                                  'This record cannot be paid from payroll: ' + (
                                      state['next_action']['hint'] or state['next_action']['label']))
        outstanding = state['payroll']['outstanding']
        requested = self._clean_amount(requested_raw or state['pay_amount'])
        # More than the salary still owed was confirmed on the record: the salary is paid in
        # full and the rest becomes an advance recovered from the next period.
        excess = ZERO
        if requested > outstanding:
            if not instance.over_cap_acknowledged or requested > instance.amount:
                raise ValidationError({'amount': f'At most {outstanding:,.2f} can be paid for this '
                                                 'period.'})
            excess = requested - outstanding
        elif (requested == outstanding and instance.over_cap_acknowledged
                and S.money(instance.amount) > outstanding):
            # The disbursement screen sends only the salary part (it never offers more than
            # is owed); paying it in full carries the confirmed rest of the record with it.
            excess = S.money(instance.amount) - outstanding
        return {
            'employee_id': instance.employee.employee_id,
            'amount': min(requested, outstanding),
            'outstanding': outstanding,
            'excess': excess,
            'run_id': state['payroll']['run']['id'],
        }

    def _pay_from_payroll(self, plans, payment_date, send_emails, disbursement):
        """Pay ``plans`` (``[(instance, plan)]``, one run) in one ``mark_as_paid`` - one voucher -
        and check every record moved as it should. Call inside a transaction."""
        from service_payroll.utils.utils_payroll.utils_payroll import PayrollUtils

        run = PayrollRun.objects.select_related('company', 'pay_period').get(pk=plans[0][1]['run_id'])
        for instance, plan in plans:
            if plan['excess'] > ZERO:
                # Linked before the payment, so the payment hook already sees the record as not
                # finished; rolled back with everything else if the payment is refused.
                self._raise_excess_advance(instance, plan['excess'])
        employee_ids = [plan['employee_id'] for _, plan in plans]
        partials = {str(plan['employee_id']): str(plan['amount'])
                    for _, plan in plans if plan['amount'] < plan['outstanding']}
        with resolving([instance.pk for instance, _ in plans]):
            result = PayrollUtils(self.request).mark_as_paid(
                self.request, run, employee_ids, payment_date, send_emails,
                disbursement=disbursement or None, amounts=partials or None,
            )
        paid = set((result or {}).get('paid') or []) | set((result or {}).get('part_paid') or [])
        unpaid = [employee_id for employee_id in employee_ids if employee_id not in paid]
        if unpaid:
            raise ValidationError(
                'Nothing was paid: the salary is already paid or on hold for '
                + ', '.join(str(e) for e in unpaid) + '.')
        for instance, plan in plans:
            instance.refresh_from_db()
            expected = Record.STATUS_IN_PROGRESS if plan['excess'] > ZERO else Record.STATUS_RESOLVED
            if instance.status != expected:
                raise ValidationError(f'The payment went through but record #{instance.pk} did not '
                                      'resolve; nothing was saved.')
            self.log_action(
                request=self.request, action='UPDATE', model_name='EmergencyAdvancePayout',
                record_id=str(instance.pk),
                changes={'action': 'RESOLVE_VIA_PAYROLL', 'payroll_run': run.run_name,
                         'amount': str(plan['amount']), 'payment_date': str(payment_date),
                         **({'batch_size': len(plans)} if len(plans) > 1 else {})},
            )
        return run

    def resolve_via_payroll(self, pk):
        """Pay the record from the employee's approved payroll, through the same
        ``PayrollUtils.mark_as_paid`` the Payroll Disbursement page uses — so the voucher, the
        payment ledger, the bank advice and the payslip are exactly a disbursement's.

        Every check that can refuse is made before ``mark_as_paid`` posts the voucher, and the
        whole thing is one transaction, so a refusal from ERP leaves the record unresolved.
        """
        data = self.request.data
        payment_date = data.get('payment_date') or timezone.localdate()
        with transaction.atomic():
            instance = self._get_instance(pk, lock=True)
            plan = self._payroll_plan(
                instance,
                (data.get('amounts') or {}).get(str(instance.employee.employee_id)) or data.get('amount'))
            self._pay_from_payroll([(instance, plan)], payment_date,
                                   data.get('send_emails', True), data.get('disbursement'))
        return self._detail(pk)

    def bulk_resolve_via_payroll(self):
        """Pay several records of **one** payroll run from payroll, on one voucher.

        Body: ``{ids, payment_date, send_emails, disbursement, amounts: {employee_id: amount}}``
        - the Payroll Disbursement window's payload plus the record ids. All or nothing: every
        record is checked first and a refusal (``rows: [{id, error}]``) pays nobody; an ERP
        refusal rolls the whole batch back.
        """
        data = self.request.data
        ids = self._bulk_ids(data.get('ids'))
        payment_date = data.get('payment_date') or timezone.localdate()
        amounts = data.get('amounts') or {}
        with transaction.atomic():
            plans, errors = [], []
            for pk in sorted(ids):  # locked in id order, so two batches cannot deadlock
                try:
                    instance = self._get_instance(pk, lock=True)
                    plans.append((instance, self._payroll_plan(
                        instance, amounts.get(str(instance.employee.employee_id)))))
                except ValidationError as e:
                    errors.append({'id': pk, 'error': flatten_error(e)})
            if errors:
                raise BulkRowsError('Some of the selected requests cannot be paid from payroll. '
                                    'Nothing was paid.', errors)
            if len({plan['run_id'] for _, plan in plans}) > 1:
                raise ValidationError('The selected requests are in more than one payroll run. '
                                      'Pay one pay period at a time.')
            employee_ids = [plan['employee_id'] for _, plan in plans]
            if len(set(employee_ids)) != len(employee_ids):
                raise ValidationError('Two of the selected requests are for the same employee and '
                                      'payroll. Pay them one at a time.')
            run = self._pay_from_payroll(plans, payment_date, data.get('send_emails', True),
                                         data.get('disbursement'))
        return {
            'count': len(plans),
            'ids': [instance.pk for instance, _ in plans],
            'total': str(sum((plan['amount'] for _, plan in plans), ZERO)),
            'payroll_run': run.run_name,
        }

    def _raise_excess_advance(self, instance, excess):
        """The part of a payroll-route record above the salary owed, as an approved advance.

        Recovered from the next period that can take a deduction. Not disbursed here: that is a
        second voucher, and it goes out from the record's page like any advance, so a refusal
        from ERP for one cannot leave the other half-posted.
        """
        from . import rules

        recovery = rules.recovery_period_from(instance.pay_period, instance.employee, after=True)
        if recovery is None:
            raise ValidationError('The rest would be an advance recovered from the next pay period, '
                                  'which does not exist yet. Create it first.')
        actor = self._actor()
        approver, _ = rules.emergency_approver(instance.employee, actor)
        advance = SalaryAdvance.objects.create(
            employee=instance.employee, advance_amount=excess, advance_date=timezone.localdate(),
            recovery_start_period=recovery, recovery_installments=1,
            installment_amount=excess, remaining_balance=excess, status='APPROVED',
            approved_by=approver, approved_at=timezone.now(),
            reason=instance.reason or f'Emergency record #{instance.pk}',
            remarks=f'Above the {instance.pay_period.period_name} salary owed, from emergency record #{instance.pk}.',
            created_by=actor,
        )
        instance.excess_advance = advance
        instance.save(update_fields=['excess_advance', 'updated_at'])
        log_event(instance, Event.EXCESS_ADVANCE,
                  f'{excess:,.2f} above the salary owed raised as salary advance #{advance.pk}, approved '
                  f'for the emergency by {approver.employee_full_name() if approver else "nobody"} '
                  f'and recovered from {recovery.period_name}. Disburse it to finish.',
                  actor, advance_id=advance.pk)
        rules.schedule_emergency_chain(advance)
        refresh(instance, actor)
        return advance

    def _start_advance(self, instance, amount_raw=None, remarks=None):
        """Raise the advance for locked ``instance``, approved on the spot (see ``start_advance``).
        Call inside a transaction; returns the advance."""
        from service_payroll.serializers import SalaryAdvanceSerializer

        from . import rules

        refresh(instance)
        state = S.resolution_state(instance)
        if state['next_action']['key'] != S.START_ADVANCE:
            raise ValidationError(state['blocked_reason'] or
                                  'A salary advance cannot be raised from this record now: '
                                  + (state['next_action']['hint'] or state['next_action']['label']))
        recovery = rules.recovery_period_from(instance.pay_period, instance.employee)
        if recovery is None:
            raise ValidationError('No pay period can recover this advance yet. Create the next '
                                  'pay period first.')
        amount = self._clean_amount(amount_raw or instance.amount)
        serializer = SalaryAdvanceSerializer(data={
            'employee': instance.employee.employee_id,
            'advance_amount': str(amount),
            'advance_date': str(timezone.localdate()),
            'recovery_start_period': recovery.pk,
            'recovery_installments': 1,
            'reason': instance.reason or f'Emergency record #{instance.pk}',
            'remarks': (remarks or instance.remarks or '').strip(),
        }, context={'request': self.request, 'emergency_record': instance,
                    'emergency_over_cap': bool(instance.over_cap_acknowledged)})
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
                  f'{recovery.period_name}'
                  + (f' (replacing #{previous.pk}, {previous.get_status_display().lower()})' if previous else '')
                  + '.', actor, advance_id=advance.pk)
        rules.approve_now(advance, actor, instance)
        refresh(instance, actor)
        return advance

    def start_advance(self, pk):
        """Raise the salary advance that resolves this record - approved on the spot.

        Created through the same serializer Salary Advance Management uses, recovering in one go
        from the record's period (or the first later period that can still take a deduction).
        An emergency does not go through the approval workflow: the advance is APPROVED as it is
        created, by whoever raises it, and is ready to disburse. The caps are checked unless the
        record's amount was confirmed above them.
        """
        data = self.request.data
        with transaction.atomic():
            instance = self._get_instance(pk, lock=True)
            self._start_advance(instance, data.get('amount'), data.get('remarks'))
        result = self._detail(pk)
        # Kept for callers that read it; nothing is submitted any more.
        result['submit_error'] = None
        return result

    def bulk_start_advance(self):
        """Raise the advances of several records: ``{items: [{id, amount?}], remarks?}``.

        Moves no money, so each record stands alone: one that is refused (over its cap, no
        period to recover from) is reported and left untouched, and the rest are raised.
        """
        data = self.request.data
        items = data.get('items')
        if not isinstance(items, list) or not items:
            raise ValidationError('Select at least one request.')
        if len(items) > BULK_LIMIT:
            raise ValidationError(f'At most {BULK_LIMIT} requests can be handled at once.')
        remarks = data.get('remarks')
        results, seen = [], set()
        for item in items:
            item = item if isinstance(item, dict) else {'id': item}
            try:
                pk = int(item.get('id'))
            except (TypeError, ValueError):
                results.append({'id': item.get('id'), 'ok': False, 'error': 'Not a record id.'})
                continue
            if pk in seen:
                continue
            seen.add(pk)
            try:
                with transaction.atomic():
                    instance = self._get_instance(pk, lock=True)
                    advance = self._start_advance(instance, item.get('amount'),
                                                  item.get('remarks') or remarks)
                results.append({'id': pk, 'ok': True, 'advance_id': advance.pk,
                                'amount': str(advance.advance_amount)})
            except (ValidationError, DjangoValidationError) as e:
                results.append({'id': pk, 'ok': False, 'error': flatten_error(e)})
        raised = sum(1 for row in results if row['ok'])
        return {'results': results, 'raised': raised, 'failed': len(results) - raised}

    def bulk_resolution(self):
        """Where each of ``ids`` stands now, brought up to date - what a bulk action on the
        list acts on, so it never works from a stale row. Ids that no longer exist come back
        in ``missing``."""
        ids = self._bulk_ids(self.request.query_params.get('ids'))
        queryset = Record.objects.filter(pk__in=ids)
        company_id = self.request.query_params.get('company_id')
        if company_id:
            queryset = queryset.filter(employee__employee_company_id=company_id)
        found = set(queryset.values_list('pk', flat=True))
        with transaction.atomic():
            for pk in sorted(found):
                refresh(self._get_instance(pk, lock=True))
        results = []
        for pk in ids:
            if pk not in found:
                continue
            instance = self._get_instance(pk)
            results.append({
                'id': instance.pk,
                'employee_id': instance.employee.employee_id,
                'employee_name': instance.employee.employee_full_name(),
                'pay_period_name': instance.pay_period.period_name,
                # The disbursement window groups its review by where the salary is paid.
                'location_name': payroll_location_name(instance.employee, 'Unassigned'),
                'amount': str(instance.amount),
                'over_cap_acknowledged': bool(instance.over_cap_acknowledged),
                'resolution': S.resolution_state(instance),
            })
        return {'results': results, 'missing': [pk for pk in ids if pk not in found]}

    @staticmethod
    def _bulk_ids(raw):
        """Record ids from a list or ``"1,2,3"``: distinct, in order, at most ``BULK_LIMIT``."""
        if isinstance(raw, str):
            raw = [part for part in raw.split(',') if part.strip()]
        if not isinstance(raw, (list, tuple)) or not raw:
            raise ValidationError('Select at least one request.')
        try:
            ids = list(dict.fromkeys(int(value) for value in raw))
        except (TypeError, ValueError):
            raise ValidationError('Record ids must be numbers.')
        if len(ids) > BULK_LIMIT:
            raise ValidationError(f'At most {BULK_LIMIT} requests can be handled at once.')
        return ids

    # --- payroll warnings -------------------------------------------------------------

    def for_run(self):
        """Emergency records a payroll run should know about, grouped by what they need."""
        run_id = self.request.query_params.get('payroll_run_id')
        run = PayrollRun.objects.select_related('pay_period', 'company').filter(pk=run_id).first()
        if run is None:
            raise ValidationError('Payroll run not found.')
        PrivateUserData.can_action(self.request, run.company_id)
        from ..utils_payroll.record_browser import readable_run_employees
        from ..utils_payroll.utils_payroll_disbursement import DISBURSEMENT_FEATURES
        records = (
            Record.objects.select_related('employee', 'salary_advance')
            .filter(readable_run_employees(
                        self.request, run, ['emergency-advance-payout', *DISBURSEMENT_FEATURES]),
                    pay_period_id=run.pay_period_id, status__in=Record.OPEN_STATUSES,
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
