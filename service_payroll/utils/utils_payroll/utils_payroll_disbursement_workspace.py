"""
The Payroll Disbursement page: what needs paying, who is held, and what has been paid.

Disbursing used to be a modal on the payroll run page and a menu on the records sheet, both
of which showed every run and every record whether or not anything was left to pay. This
is the read side of the page that replaced them. It shows only the work that is left:
runs that are approved and not yet paid in full, and within a run, who is still owed, who
is held, and every payment already made.

Writes go elsewhere on purpose. Paying is ``PayrollUtils.mark_as_paid`` — the one place
money leaves — and holding is ``PayrollHoldUtils``. This module only reads, so nothing a
screen asks for can change what anybody is owed.
"""

from decimal import Decimal

from django.db.models import Count, Q
from django.utils.dateparse import parse_date
from rest_framework.exceptions import ValidationError

from system_manager.utils.private_user_data import PrivateUserData

from service_payroll.models import (
    ERPVoucherReference, PaymentMethod, PayrollDisbursementSettings, PayrollRecord,
    PayrollRecordHold, PayrollRecordPayment, PayrollRun,
)
from service_payroll.utils._utils_erp_accounting.utils_voucher_reference import (
    as_link, vouchers_for_payroll_run,
)
from service_payroll.utils.utils_payroll.employee_bank_details import (
    EMPTY as BANK_EMPTY, bank_details,
)
from service_payroll.utils.utils_payroll.payroll_location import (
    RECORD_SNAPSHOT_SELECT, record_department_name, record_designation_title,
    record_location, record_location_q,
)
from service_payroll.utils.utils_payroll.utils_payroll_disbursement import (
    PayrollDisbursementUtils, money,
)
from service_payroll.utils.utils_payroll.utils_payroll_search import PayrollSearch
from system_manager.utils.query_params import csv_int_params

#: The states a record can be listed under on the page.
STATE_PAYABLE = 'payable'   # still owed something, not held — what "To Pay" shows
STATE_UNPAID = 'unpaid'     # payable, and nothing paid yet
STATE_PARTIAL = 'partial'   # payable, part paid
STATE_HELD = 'held'
STATE_PAID = 'paid'
STATE_ALL = 'all'
STATES = (STATE_PAYABLE, STATE_UNPAID, STATE_PARTIAL, STATE_HELD, STATE_PAID, STATE_ALL)


def _disbursement_references(run, payments):
    """The disbursement voucher of each payment batch, keyed by ``'<run>:<batch_seq>'``."""
    return {
        reference.source_id: reference
        for reference in ERPVoucherReference.objects.filter(
            source_type=ERPVoucherReference.SOURCE_PAYROLL_DISB,
            source_id__in={f'{run.pk}:{p.batch_seq}' for p in payments if p.batch_seq},
        )
    }


def _vouchers_by_employee(run, employee_ids):
    """
    Every voucher that paid each employee in this run, oldest first, one per batch.

    Reversed payments are left out: their voucher no longer settles the salary.
    """
    payments = list(
        PayrollRecordPayment.objects
        .filter(payroll_run=run, employee_id__in=employee_ids,
                status=PayrollRecordPayment.STATUS_POSTED)
        .exclude(batch_seq='')
        .order_by('payment_date', 'created_at', 'pk'))
    references = _disbursement_references(run, payments)
    vouchers = {}
    for payment in payments:
        key = f'{run.pk}:{payment.batch_seq}'
        seen = vouchers.setdefault(payment.employee_id, {})
        if key not in seen and key in references:
            seen[key] = as_link(references[key])
    return {employee_id: list(found.values()) for employee_id, found in vouchers.items()}


def _str(value):
    return str(money(value))


class PayrollDisbursementWorkspaceUtils:

    def __init__(self, request):
        self.request = request
        self.companies, self.locations = PrivateUserData._get_user_company_and_location(
            request)

    # ------------------------------------------------------------------ runs

    def _scoped_runs(self):
        params = self.request.query_params
        company_id = params.get('company_id')
        location_id = params.get('location_id')
        if not company_id:
            raise ValidationError("Company ID is required")
        if location_id:
            PrivateUserData.can_action(self.request, company_id, location_id)
        else:
            PrivateUserData.can_action(self.request, company_id)

        queryset = PayrollRun.objects.filter(
            company_id=company_id, location__in=self.locations).distinct()
        if location_id:
            queryset = queryset.filter(location__id=location_id)
        if params.get('pay_period_id'):
            queryset = queryset.filter(pay_period_id=params.get('pay_period_id'))
        return PayrollDisbursementUtils.runs_needing_disbursement(queryset)

    def _search(self):
        return (self.request.query_params.get('search') or '').strip()

    def runs(self):
        """The disbursement queue: paginated runs that still have somebody to pay."""
        queryset = (self._scoped_runs()
                    .select_related('pay_period', 'company')
                    .prefetch_related('location')
                    .order_by('-pay_period__start_date', '-created_at'))
        page, paginator = PayrollSearch.paginate(
            self.request, queryset, PayrollSearch.run(), self._search(),
            tiebreak=('-pay_period__start_date', '-created_at', 'pk'))
        progress = PayrollDisbursementUtils.run_progress([run.pk for run in page])
        return paginator.get_paginated_response(
            [self._run_row(run, progress[run.pk]) for run in page])

    def summary(self):
        """KPI totals across every run in the queue for the current filters."""
        scoped = PayrollSearch.filter(self._scoped_runs(), PayrollSearch.run(), self._search())
        run_ids = list(scoped.values_list('pk', flat=True))
        progress = PayrollDisbursementUtils.run_progress(run_ids).values()

        def total(key):
            return sum((entry[key] for entry in progress), Decimal('0.00'))

        def count(key):
            return sum(entry[key] for entry in progress)

        outstanding = total('outstanding_total')
        held_amount = total('held_amount')
        # Payment vouchers raised for these runs that finance has not yet posted.
        batch_keys = Q(pk__in=[])
        for run_id in run_ids:
            batch_keys |= Q(source_id__startswith=f'{run_id}:')
        awaiting = ERPVoucherReference.objects.filter(
            batch_keys,
            source_type=ERPVoucherReference.SOURCE_PAYROLL_DISB,
            status=ERPVoucherReference.STATUS_SUBMITTED,
        )
        return {
            'run_count': len(run_ids),
            'record_count': count('record_count'),
            'net_total': _str(total('net_total')),
            'paid_total': _str(total('paid_total')),
            'outstanding_total': _str(outstanding),
            'ready_total': _str(outstanding - held_amount),
            'ready_count': count('unpaid_count') + count('partial_count') - count('held_count'),
            'partial_count': count('partial_count'),
            'held_count': count('held_count'),
            'held_amount': _str(held_amount),
            'awaiting_posting_count': awaiting.count(),
            'awaiting_posting_amount': _str(
                sum((r.amount for r in awaiting), Decimal('0.00'))),
        }

    @staticmethod
    def _run_row(run, progress):
        return {
            'id': run.pk,
            'run_name': run.run_name,
            'status': run.status,
            'status_display': run.get_status_display(),
            'company': run.company_id,
            'company_name': run.company.name,
            'pay_period': run.pay_period_id,
            'pay_period_name': run.pay_period.period_name,
            'pay_period_start': run.pay_period.start_date,
            'pay_period_end': run.pay_period.end_date,
            'locations': [{'id': loc.pk, 'name': loc.name} for loc in run.location.all()],
            'approved_at': run.approved_at,
            **{key: (_str(value) if isinstance(value, Decimal) else value)
               for key, value in progress.items()},
        }

    def run_detail(self, pk):
        run = self._run(pk)
        progress = PayrollDisbursementUtils.run_progress([run.pk])[run.pk]
        return {
            **self._run_row(run, progress),
            # Paying needs the run approved; everything else here is readable at any stage.
            'can_disburse': run.status == 'APPROVED',
            'vouchers': vouchers_for_payroll_run(run.pk),
        }

    def _run(self, pk):
        run = (PayrollRun.objects.select_related('pay_period', 'company')
               .prefetch_related('location').filter(pk=pk).first())
        if run is None:
            raise ValidationError(f"No payroll run found with id {pk}.")
        PrivateUserData.can_action(self.request, run.company_id)
        return run

    # ------------------------------------------------------------------ records

    def records(self, pk):
        """
        The run's records with what each is owed, what was paid, and any hold.

        ``state`` narrows to one tab (see ``STATES``), ``location_id`` to one site,
        ``payroll_group_id`` (comma-separated) to members of any of those payroll groups,
        ``start_date`` / ``end_date`` (YYYY-MM-DD, inclusive) to records settled in that range
        of ``payment_date``, and ``search`` to whoever matches — fuzzily, as the employee list
        does. Filtering is done
        in the database, so a page of a large run costs one page of rows. Without ``page`` or
        ``page_size`` the whole filtered list comes back, which is what the disbursement
        window needs to build its batch.

        ``counts`` is always the whole run per state, so the tabs can show their sizes
        whatever the current filter.
        """
        run = self._run(pk)
        params = self.request.query_params
        state = (params.get('state') or STATE_ALL).lower()
        if state not in STATES:
            raise ValidationError(
                f"'{state}' is not a record state. Use one of: {', '.join(STATES)}.")

        holds = {
            hold.employee_id: hold
            for hold in PayrollRecordHold.objects.filter(
                payroll_run=run, status=PayrollRecordHold.STATUS_ACTIVE,
            ).select_related('held_by')
        }
        held_q = Q(employee_id__in=list(holds))

        base = PayrollRecord.objects.filter(payroll_run=run)
        queryset = (base.filter(self._state_q(state, held_q))
                    .select_related('employee', *RECORD_SNAPSHOT_SELECT)
                    .order_by('employee__employee_id'))
        location_id = params.get('location_id')
        if location_id:
            queryset = queryset.filter(record_location_q([location_id]))
        for param, lookup in (('start_date', 'payment_date__gte'), ('end_date', 'payment_date__lte')):
            if params.get(param):
                queryset = queryset.filter(**{lookup: self._date_param(params, param)})
        # Payroll groups ("Operators", "Drivers"): any of the chosen groups. A screen filter
        # only - ``counts`` below stays the whole run, and no report reads groups.
        group_ids = csv_int_params(params.get('payroll_group_id'))
        if group_ids:
            queryset = queryset.filter(employee__payroll_group_membership__group_id__in=group_ids)

        fuzzy = PayrollSearch.record()
        tiebreak = ('employee__employee_id',)
        paged = PayrollSearch.wants_page(self.request)
        if paged:
            page, paginator = PayrollSearch.paginate(
                self.request, queryset, fuzzy, self._search(), tiebreak=tiebreak)
            records = list(page)
        else:
            records = list(PayrollSearch.filter(queryset, fuzzy, self._search(), tiebreak))

        preferred = {}
        for employee_id, method_type in (
                PaymentMethod.objects
                .filter(employee_id__in=[r.employee_id for r in records])
                .order_by('-is_primary').values_list('employee_id', 'method_type')):
            preferred.setdefault(employee_id, method_type)

        banks = bank_details([r.employee_id for r in records])
        vouchers = _vouchers_by_employee(run, [r.employee_id for r in records])
        rows = []
        for record in records:
            hold = holds.get(record.employee_id)
            rows.append({
                **self._record_row(record, hold, self._state_of(record, hold), preferred),
                **banks.get(record.employee_id, BANK_EMPTY),
                'vouchers': vouchers.get(record.employee_id, []),
            })
        extra = {'run_id': run.pk, 'state': state, 'counts': self._state_counts(base, held_q)}
        if paged:
            return {**paginator.get_paginated_response(rows), **extra}
        return {**extra, 'count': len(rows), 'results': rows}

    @staticmethod
    def _date_param(params, name):
        try:
            value = parse_date(params.get(name) or '')
        except ValueError:
            value = None
        if value is None:
            raise ValidationError(f"'{name}' must be a date in YYYY-MM-DD format.")
        return value

    @staticmethod
    def _state_q(state, held_q):
        """The ``Q`` for one state; mirrors :meth:`_state_of` row by row."""
        unpaid = Q(is_paid=False)
        return {
            STATE_ALL: Q(),
            STATE_PAID: Q(is_paid=True),
            STATE_HELD: unpaid & held_q,
            STATE_PAYABLE: unpaid & ~held_q,
            STATE_PARTIAL: unpaid & ~held_q & Q(amount_paid__gt=0),
            STATE_UNPAID: unpaid & ~held_q & Q(amount_paid__lte=0),
        }[state]

    @classmethod
    def _state_counts(cls, base, held_q):
        """How many of the run's records sit in each state, in one query."""
        counts = base.aggregate(**{
            key: Count('pk', filter=cls._state_q(key, held_q)) for key in STATES
        })
        return {key: counts[key] or 0 for key in STATES}

    @staticmethod
    def _state_of(record, hold):
        if record.is_paid:
            return STATE_PAID
        if hold is not None:
            return STATE_HELD
        if money(record.amount_paid) > 0:
            return STATE_PARTIAL
        return STATE_PAYABLE

    @staticmethod
    def _record_row(record, hold, state, preferred):
        employee = record.employee
        location = record_location(record)
        return {
            'id': record.pk,
            'employee_id': employee.employee_id,
            'employee_full_name': employee.employee_full_name(),
            'designation': record_designation_title(record),
            'department': record_department_name(record),
            'location_id': getattr(location, 'id', None),
            'location_name': getattr(location, 'name', '') or 'Unassigned',
            'net_salary': _str(record.net_salary),
            'amount_paid': _str(record.amount_paid),
            'outstanding': _str(record.outstanding),
            'is_paid': record.is_paid,
            'payment_status': record.payment_status,
            'state': state,
            'preferred_method': preferred.get(employee.pk, '') or '',
            'last_payment_method': record.payment_method or '',
            'last_payment_date': record.payment_date,
            'on_hold': hold is not None,
            'hold': PayrollDisbursementWorkspaceUtils.hold_row(hold) if hold else None,
        }

    # ------------------------------------------------------------------ payments

    def payments(self, pk):
        """The payment ledger of one run, newest first, each with its voucher."""
        run = self._run(pk)
        queryset = (PayrollRecordPayment.objects.filter(payroll_run=run)
                    .select_related('employee', 'bank_advice', 'paid_by')
                    .order_by('-created_at', 'employee_id'))
        fuzzy = PayrollSearch.employee(extra_fields=('batch_seq', 'bank_advice__reference_no'))
        tiebreak = ('-created_at', 'pk')
        paged = PayrollSearch.wants_page(self.request)
        if paged:
            page, paginator = PayrollSearch.paginate(
                self.request, queryset, fuzzy, self._search(), tiebreak=tiebreak)
            payments = list(page)
        else:
            payments = list(PayrollSearch.filter(queryset, fuzzy, self._search(), tiebreak))
        references = _disbursement_references(run, payments)
        rows = [
                {
                    'id': payment.pk,
                    'employee_id': payment.employee_id,
                    'employee_full_name': payment.employee.employee_full_name(),
                    'amount': _str(payment.amount),
                    'payment_date': payment.payment_date,
                    'payment_method': payment.payment_method,
                    'batch_seq': payment.batch_seq,
                    'status': payment.status,
                    'is_final': payment.is_final,
                    'is_backfilled': payment.is_backfilled,
                    'bank_advice': (
                        {'id': payment.bank_advice_id,
                         'reference_no': payment.bank_advice.reference_no}
                        if payment.bank_advice_id else None),
                    'paid_by': (
                        {'employee_id': payment.paid_by.employee_id,
                         'name': payment.paid_by.employee_full_name()}
                        if payment.paid_by_id else None),
                    'voucher': as_link(
                        references.get(f'{run.pk}:{payment.batch_seq}')),
                    'created_at': payment.created_at,
                    'reversed_at': payment.reversed_at,
                }
                for payment in payments
            ]
        if paged:
            return {**paginator.get_paginated_response(rows), 'run_id': run.pk}
        return {'run_id': run.pk, 'count': len(rows), 'results': rows}

    # ------------------------------------------------------------------ holds

    def holds(self):
        """
        The hold register — for one run (``run_id``) or a whole company (``company_id``).

        ``status`` narrows to ACTIVE or RELEASED and ``search`` fuzzily to the employee, the
        reason or the run. The whole list without ``page``; one page of it with.
        """
        params = self.request.query_params
        queryset = (PayrollRecordHold.objects
                    .select_related('employee', 'payroll_run', 'payroll_run__pay_period',
                                    'held_by', 'released_by'))
        run_id = params.get('run_id') or params.get('payroll_run_id')
        if run_id:
            run = self._run(run_id)
            queryset = queryset.filter(payroll_run=run)
        else:
            company_id = params.get('company_id')
            if not company_id:
                raise ValidationError("Company ID or run ID is required")
            PrivateUserData.can_action(self.request, company_id)
            queryset = queryset.filter(payroll_run__company_id=company_id)
        status_filter = (params.get('status') or '').upper()
        if status_filter:
            queryset = queryset.filter(status=status_filter)
        queryset = queryset.order_by('-held_at', 'pk')
        fuzzy = PayrollSearch.employee(extra_fields=('reason', 'payroll_run__run_name'))
        tiebreak = ('-held_at', 'pk')
        paged = PayrollSearch.wants_page(self.request)
        if paged:
            page, paginator = PayrollSearch.paginate(
                self.request, queryset, fuzzy, self._search(), tiebreak=tiebreak)
            holds = list(page)
        else:
            holds = list(PayrollSearch.filter(queryset, fuzzy, self._search(), tiebreak))
        outstanding = {
            (record.payroll_run_id, record.employee_id): record.outstanding
            for record in PayrollRecord.objects.filter(
                payroll_run_id__in={hold.payroll_run_id for hold in holds},
                employee_id__in={hold.employee_id for hold in holds},
            ).only('payroll_run_id', 'employee_id', 'net_salary', 'amount_paid')
        }
        rows = [
            {
                **self.hold_row(hold),
                'employee_full_name': hold.employee.employee_full_name(),
                'payroll_run': hold.payroll_run_id,
                'run_name': hold.payroll_run.run_name,
                'pay_period_name': hold.payroll_run.pay_period.period_name,
                'outstanding': _str(
                    outstanding.get((hold.payroll_run_id, hold.employee_id), 0)),
            }
            for hold in holds
        ]
        if paged:
            return paginator.get_paginated_response(rows)
        return rows

    @staticmethod
    def hold_row(hold):
        def person(employee):
            if employee is None:
                return None
            return {'employee_id': employee.employee_id,
                    'name': employee.employee_full_name()}

        return {
            'id': hold.pk,
            'employee_id': hold.employee_id,
            'status': hold.status,
            'category': hold.category,
            'category_display': hold.get_category_display(),
            'reason': hold.reason,
            'held_by': person(hold.held_by),
            'held_at': hold.held_at,
            'released_by': person(hold.released_by),
            'released_at': hold.released_at,
            'release_note': hold.release_note,
        }

    # ------------------------------------------------------------------ settings

    def settings(self):
        """The company's disbursement defaults, readable by whoever may disburse."""
        from service_payroll.serializers import PayrollDisbursementSettingsSerializer

        company_id = self.request.query_params.get('company_id')
        if not company_id:
            raise ValidationError("'company_id' is required.")
        PrivateUserData.can_action(self.request, company_id)
        settings = PayrollDisbursementSettings.for_company(company_id)
        data = dict(PayrollDisbursementSettingsSerializer(settings).data)
        data['company'] = int(company_id) if str(company_id).isdigit() else company_id
        return data

    @staticmethod
    def hold_categories():
        return [{'value': value, 'label': label}
                for value, label in PayrollRecordHold.CATEGORY_CHOICES]
