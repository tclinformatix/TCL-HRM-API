"""
How much salary advance an employee may still take against a pay period.

A salary advance is repaid in full from the salary of one pay period (its
``recovery_start_period``). Two limits follow, and the request must satisfy both:

* **Basic salary.** What open advances — pending, approved and disbursed alike — will take
  out of *this period's* salary, plus the new request, may not exceed the basic salary
  (``EmployeeSalaryStructure.salary_amount``, the figure the payroll engine calls
  ``base_salary``). Advances repaid from other periods are settled there and do not
  count; stacking several basic-sized advances on one salary is what the cap stops.

* **Projected net pay.** The advance comes out of that period's salary, so it may not
  exceed what the salary will be once everything else has come off it. That figure is
  :class:`NetPayProjection`'s — the payroll engine run on the employee as they stand,
  with tax, mess fooding, loans and the advances payroll already recovers. Advances the
  engine cannot see yet (PENDING / APPROVED, not disbursed) that recover in the same
  period are taken off on top, or two requests could each claim the same headroom.

HR may skip or reduce loan installments for the period (``loan_adjustments``); the
projection prices the salary with them, and payroll honours them once the advance is
approved. See :mod:`.loan_adjustments`. HR may also leave carried-forward deductions out of
the projection (``outstanding_skips``), which raises the limit and changes nothing in payroll;
see :mod:`.outstanding_skips`.

An advance that would push the salary below zero is not an advance against that salary;
the waterfall would carry the shortfall into the next period, which is exactly the
multi-period recovery single-period advances replace.
"""

from decimal import Decimal, ROUND_FLOOR

from django.conf import settings as django_settings
from django.utils import timezone

from service_payroll.models import SalaryAdvance
from service_payroll.utils.utils_payroll import net_pay_projection as projection_module
from service_payroll.utils.utils_payroll.employment_period import get_salary_structure_for_period
from service_payroll.utils.utils_payroll.net_pay_projection import (
    NetPayProjection, ProjectionOptions,
)

from .loan_adjustments import LOAN_OVERRIDES, advance_adjustments, merge, saved_adjustments
from .outstanding_skips import SKIP_OVERRIDES, saved_skips

ZERO = Decimal('0.00')

BINDING_BASIC = 'BASIC'
BINDING_NET = 'NET'

#: An advance the employee still owes on. RECOVERED and REJECTED are done; DRAFT has not
#: been asked for yet (and is excluded so editing one does not count against itself
#: twice — the draft being edited is excluded by pk as well).
OPEN_STATUSES = ('PENDING', 'APPROVED', 'PARTIALLY_DISBURSED', 'DISBURSED', 'PAID')

#: Open, with money payroll cannot see yet. For PARTIALLY_DISBURSED that is the part not
#: paid out: payroll already recovers the rest. See ``_balance``.
NOT_YET_RECOVERABLE = ('PENDING', 'APPROVED', 'PARTIALLY_DISBURSED')

INVALID_PERIOD = 'INVALID_PERIOD'


def _money(value):
    return Decimal(str(value or 0)).quantize(Decimal('0.01'))


def _whole(value):
    """Payroll rounds every deduction to a whole unit; so does the headroom."""
    return Decimal(value).quantize(Decimal('1'), rounding=ROUND_FLOOR)


def single_period_cutover():
    """Advances created from this moment on are capped at approval and disbursement too.

    Older single-installment advances were approved under the old rules and are left to
    run their course. A setting, not a migration: rolling it back is an env change.
    """
    return getattr(django_settings, 'SALARY_ADVANCE_CAPS_EFFECTIVE_FROM', None)


def is_capped_advance(advance):
    """Whether approval / disbursement re-check this advance against the caps."""
    if advance.recovery_installments != 1:
        return False
    cutover = single_period_cutover()
    return cutover is None or (advance.created_at is not None and advance.created_at >= cutover)


class AdvanceHeadroom:

    def __init__(self, employee, pay_period, exclude_pk=None, use_cache=True,
                 loan_adjustments=None, outstanding_skips=None):
        """``loan_adjustments`` (``{loan_pk: amount}``) and ``outstanding_skips`` (an iterable
        of ``(run_pk, key, source)``) are this advance's own. ``None`` means "as saved on
        ``exclude_pk``" — what the submit and approval re-checks want."""
        self.employee = employee
        self.pay_period = pay_period
        self.exclude_pk = exclude_pk
        self.use_cache = use_cache
        if loan_adjustments is None and exclude_pk:
            loan_adjustments = advance_adjustments(SalaryAdvance(pk=exclude_pk))
        self.loan_adjustments = loan_adjustments or {}
        if outstanding_skips is None and exclude_pk:
            outstanding_skips = saved_skips(exclude_pk)
        self.outstanding_skips = set(outstanding_skips or ())

    def _open_advances(self):
        queryset = SalaryAdvance.objects.filter(employee=self.employee, status__in=OPEN_STATUSES)
        if self.exclude_pk:
            queryset = queryset.exclude(pk=self.exclude_pk)
        return queryset.select_related('recovery_start_period')

    def basic_figures(self):
        """The basic-salary half alone: deterministic and cheap (no projection)."""
        structure = get_salary_structure_for_period(self.employee, self.pay_period)
        if structure is None:
            return None
        basic_cap = _money(structure.salary_amount)
        same_period = self._recovering_this_period(OPEN_STATUSES)
        return {
            'basic_cap': basic_cap,
            'same_period_advances': same_period,
            'basic_headroom': max(ZERO, basic_cap - same_period),
        }

    def _pending_same_period(self):
        """What not-yet-disbursed open advances will take out of this period's salary."""
        return self._recovering_this_period(NOT_YET_RECOVERABLE, pending_only=True)

    @staticmethod
    def _balance(advance, pending_only):
        """An advance's claim on salary. A part-paid one's ``remaining_balance`` holds only
        what was paid out, so the undisbursed rest is added for the whole claim, or is all
        there is when only what payroll cannot see yet is wanted."""
        if advance.status != 'PARTIALLY_DISBURSED':
            return _money(advance.remaining_balance)
        undisbursed = _money(advance.advance_amount) - _money(advance.disbursed_amount)
        if pending_only:
            return max(ZERO, undisbursed)
        return _money(advance.remaining_balance) + max(ZERO, undisbursed)

    def _recovering_this_period(self, statuses, pending_only=False):
        """What open advances in ``statuses`` will take out of this period's salary."""
        total = ZERO
        for advance in self._open_advances().filter(status__in=statuses):
            start = advance.recovery_start_period
            if start is None or start.start_date > self.pay_period.end_date:
                continue
            remaining = self._balance(advance, pending_only)
            if advance.recovery_installments == 1:
                if start.pk == self.pay_period.pk:
                    total += remaining
            else:
                # A legacy instalment advance: one instalment a period from its start.
                total += min(_money(advance.installment_amount), remaining)
        return total

    def evaluate(self):
        from .utils_advance_recovery_period import is_valid_recovery_start

        options = ProjectionOptions(use_cache=self.use_cache)
        token = LOAN_OVERRIDES.set({
            **(LOAN_OVERRIDES.get() or {}),
            (self.employee.pk, self.pay_period.pk): self.effective_loan_adjustments(),
        })
        skip_token = SKIP_OVERRIDES.set({
            **(SKIP_OVERRIDES.get() or {}),
            (self.employee.pk, self.pay_period.pk): self.outstanding_skips,
        })
        try:
            projection = NetPayProjection(self.employee, self.pay_period, options).run()
        finally:
            SKIP_OVERRIDES.reset(skip_token)
            LOAN_OVERRIDES.reset(token)
        scenario = projection['scenario']
        result = {
            'scenario': scenario,
            'reason': projection.get('reason'),
            'pay_period': projection.get('pay_period'),
            'headroom': None,
            'projection': projection,
        }
        if scenario not in projection_module.FORECAST_SCENARIOS:
            return result

        if not is_valid_recovery_start(self.pay_period, self.employee):
            result.update(
                scenario=INVALID_PERIOD,
                reason=(f'An advance cannot be recovered from {self.pay_period.period_name}: '
                        'payroll for it is already processed, or the period has ended. '
                        'Choose a later period.'),
            )
            return result

        basic = self.basic_figures()
        projected_net = _money(projection.get('net'))
        pending_same_period = self._pending_same_period()
        carried = _money(projection.get('carried_forward_total'))
        # A salary that already cannot cover its own deductions has nothing to advance.
        net_cap = ZERO if carried > ZERO else max(ZERO, projected_net - pending_same_period)

        binding = BINDING_BASIC if basic['basic_headroom'] <= net_cap else BINDING_NET
        max_requestable = _whole(min(basic['basic_headroom'], net_cap))

        result['headroom'] = {
            **basic,
            'projected_net': projected_net,
            'pending_same_period_advances': pending_same_period,
            'carried_forward': carried,
            'net_cap': net_cap,
            'max_requestable': max_requestable,
            'binding_constraint': binding,
            'loans': self.loans(),
            'outstandings': [
                {**item, 'skipped': (item['run'], item['key'], item['source']) in self.outstanding_skips}
                for item in projection.get('arrears_items') or []
            ],
            'evaluated_at': timezone.now(),
        }
        return result

    def effective_loan_adjustments(self):
        """What payroll will apply for the period if this advance is approved: approved
        advances' adjustments, with this one's own on top (the lower amount wins)."""
        merged = saved_adjustments(self.employee, self.pay_period, exclude_pk=self.exclude_pk)
        for loan_pk, amount in self.loan_adjustments.items():
            merge(merged, loan_pk, amount, self.exclude_pk)
        return merged

    def loans(self):
        """The loans the period recovers, with the installment due and any adjustment."""
        from service_payroll.models import EmployeeLoan
        from service_payroll.utils.utils_payroll.utils_payroll import PayrollUtils

        others = saved_adjustments(self.employee, self.pay_period, exclude_pk=self.exclude_pk)
        loans = (EmployeeLoan.objects
                 .filter(employee=self.employee, status__in=EmployeeLoan.RECOVERABLE_STATUSES,
                         remaining_balance__gt=0,
                         repayment_start_date__lte=self.pay_period.end_date)
                 .select_related('loan_type', 'employee__employee_company__payroll_settings')
                 .order_by('loan_date'))
        rows = []
        for loan in loans:
            other = others.get(loan.pk)
            rows.append({
                'id': loan.pk,
                'name': loan.loan_type.loan_name,
                'scheduled_amount': _money(
                    PayrollUtils._calculate_monthly_loan_deduction(loan, self.pay_period)),
                'remaining_balance': _money(loan.remaining_balance),
                'adjusted_amount': self.loan_adjustments.get(loan.pk),
                # Already adjusted by another approved advance recovering from this period.
                'other_adjustment': (
                    {'amount': other[0], 'advance': other[1]} if other else None),
            })
        return rows

    @staticmethod
    def refusal_message(evaluation, amount):
        """Why ``amount`` cannot be advanced, or ``None`` if it can."""
        headroom = evaluation.get('headroom')
        if headroom is None:
            return evaluation.get('reason') or 'An advance cannot be raised against this period.'
        amount = _money(amount)
        if amount <= headroom['max_requestable']:
            return None
        period = (evaluation.get('pay_period') or {}).get('name') or 'this period'
        if headroom['binding_constraint'] == BINDING_BASIC:
            return (
                f"The most that can be advanced is {headroom['max_requestable']:,.0f}. "
                f"Advances may not exceed the basic salary of {headroom['basic_cap']:,.2f}, "
                f"and {headroom['same_period_advances']:,.2f} is already committed to other "
                f"advances repaid from {period}."
            )
        detail = f"the projected net salary for {period} is {headroom['projected_net']:,.2f}"
        if headroom['pending_same_period_advances'] > ZERO:
            detail += (f", and {headroom['pending_same_period_advances']:,.2f} of it is already "
                       'committed to other advances recovering from it')
        return (f"The most that can be advanced is {headroom['max_requestable']:,.0f}: "
                f"an advance is repaid in full from one salary, and {detail}.")

    def refusal(self, amount, check_net=True):
        """Refusal text for ``amount``, or ``None``. ``check_net=False`` checks basic only."""
        if not check_net:
            basic = self.basic_figures()
            if basic is None:
                return 'No salary structure covers this pay period.'
            if _money(amount) > basic['basic_headroom']:
                return (
                    f"This advance would take what advances recover from "
                    f"{self.pay_period.period_name} to "
                    f"{basic['same_period_advances'] + _money(amount):,.2f}, above the basic "
                    f"salary of {basic['basic_cap']:,.2f}."
                )
            return None
        return self.refusal_message(self.evaluate(), amount)


def headroom_for(employee, pay_period_id, exclude_advance_id=None, loan_adjustments=None,
                 outstanding_skips=None):
    """The headroom endpoints' shared body. Raises ``ValidationError`` on bad input.

    The period must belong to the employee's company and the excluded advance (the draft
    being edited) to the employee — both are ids from the client. ``loan_adjustments`` is the
    raw ``[{loan, amount}]`` from Salary Advance Management; only HR's endpoint passes it, and
    ``None`` means "as saved on the excluded advance".
    """
    from . import loan_adjustments as adjustments_module
    from . import outstanding_skips as skips_module
    from rest_framework.exceptions import ValidationError
    from service_payroll.models import PayPeriod

    if not pay_period_id:
        raise ValidationError({'recovery_start_period': 'Choose a pay period.'})
    pay_period = PayPeriod.objects.filter(
        pk=pay_period_id, company=employee.employee_company,
    ).first()
    if pay_period is None:
        raise ValidationError({'recovery_start_period': "That pay period is not one of this "
                                                        "employee's company."})
    exclude_pk = None
    if exclude_advance_id:
        exclude_pk = SalaryAdvance.objects.filter(
            pk=exclude_advance_id, employee=employee,
        ).values_list('pk', flat=True).first()
        if exclude_pk is None:
            raise ValidationError({'exclude_advance': 'That advance is not this employee\'s.'})
    if loan_adjustments is not None:
        loan_adjustments = adjustments_module.validate(
            employee, adjustments_module.parse(loan_adjustments))
    if outstanding_skips is not None:
        outstanding_skips = skips_module.validate(
            employee, pay_period, skips_module.parse(outstanding_skips))
    return AdvanceHeadroom(employee, pay_period, exclude_pk=exclude_pk,
                           loan_adjustments=loan_adjustments,
                           outstanding_skips=outstanding_skips).evaluate()
