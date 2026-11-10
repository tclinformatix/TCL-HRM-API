"""
Loan installments HR has agreed to skip or reduce so a salary advance fits a salary.

A salary advance is repaid in full from one period's salary, and the employee's loan
installments come off that salary first. When HR raises an advance from Salary Advance
Management it may decide, loan by loan, that a period takes a smaller installment — or none —
so the advance can be repaid. That decision is stored on the advance
(:class:`SalaryAdvanceLoanAdjustment`) and honoured in two places that must agree:

* the payroll engine's loan deduction for that period (``_calculate_loan_deductions``), and
* the net pay projection the advance cap is measured against, which is that same engine.

An adjustment takes effect once its advance is approved: a request still awaiting approval,
or one that was rejected, must not change anybody's payroll. The projection of the advance
being raised or edited sees its own adjustments through :data:`LOAN_OVERRIDES`, set only
inside the projection's rolled-back transaction.

When two advances recovering from the same period adjust the same loan, the lower amount
wins — each was approved on the understanding that the installment would be no more than it
said.
"""

from contextvars import ContextVar
from decimal import Decimal

#: ``{(employee_pk, pay_period_pk): {loan_pk: (amount, advance_pk | None)}}``. Set only by the
#: advance headroom around its projection. Unset everywhere else, so a real run reads only
#: what approved advances saved.
LOAN_OVERRIDES = ContextVar('salary_advance_loan_overrides', default=None)

#: An advance from approval on. Before that its adjustments are a proposal.
EFFECTIVE_STATUSES = ('APPROVED', 'PARTIALLY_DISBURSED', 'DISBURSED', 'PAID', 'RECOVERED')

#: While the advance itself can still be edited, so can its adjustments.
EDITABLE_STATUSES = ('DRAFT', 'PENDING')


def _money(value):
    return Decimal(str(value or 0)).quantize(Decimal('0.01'))


def merge(into, loan_pk, amount, advance_pk):
    """Record ``amount`` for ``loan_pk`` in ``into``, keeping the lower of two."""
    amount = _money(amount)
    current = into.get(loan_pk)
    if current is None or amount < current[0]:
        into[loan_pk] = (amount, advance_pk)
    return into


def saved_adjustments(employee, pay_period, exclude_pk=None, statuses=EFFECTIVE_STATUSES):
    """What approved advances recovering from ``pay_period`` decided, per loan."""
    from service_payroll.models import SalaryAdvanceLoanAdjustment

    rows = SalaryAdvanceLoanAdjustment.objects.filter(
        advance__employee=employee,
        advance__recovery_start_period=pay_period,
        advance__status__in=statuses,
    )
    if exclude_pk:
        rows = rows.exclude(advance_id=exclude_pk)
    result = {}
    for loan_pk, amount, advance_pk in rows.values_list('loan_id', 'amount', 'advance_id'):
        merge(result, loan_pk, amount, advance_pk)
    return result


def effective_adjustments(employee, pay_period):
    """``{loan_pk: (amount, advance_pk | None)}`` the engine applies for this period."""
    if employee is None or pay_period is None:
        return {}
    overrides = LOAN_OVERRIDES.get()
    if overrides is not None:
        key = (employee.pk, pay_period.pk)
        if key in overrides:
            return overrides[key]
    return saved_adjustments(employee, pay_period)


def advance_adjustments(advance):
    """``{loan_pk: amount}`` saved on one advance."""
    if advance is None or advance.pk is None:
        return {}
    return {loan_pk: _money(amount)
            for loan_pk, amount in advance.loan_adjustments.values_list('loan_id', 'amount')}


def parse(raw):
    """``[{loan, amount}]`` (or a JSON string of it) → ``{loan_pk: Decimal}``.

    Shape only; whether the loans are the employee's is :func:`validate`'s job.
    """
    import json

    from rest_framework.exceptions import ValidationError

    if raw in (None, ''):
        return {}
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except ValueError:
            raise ValidationError({'loan_adjustments': 'Loan adjustments are not valid JSON.'})
    if not isinstance(raw, list):
        raise ValidationError({'loan_adjustments': 'Loan adjustments must be a list.'})
    result = {}
    for item in raw:
        try:
            loan_pk = int(item['loan'])
            amount = _money(item['amount'])
        except (KeyError, TypeError, ValueError, ArithmeticError):
            raise ValidationError({'loan_adjustments': 'Each loan adjustment needs a loan and an amount.'})
        if amount < 0:
            raise ValidationError({'loan_adjustments': 'A loan installment cannot be negative.'})
        result[loan_pk] = amount
    return result


def validate(employee, adjustments):
    """Every adjusted loan is the employee's and still being recovered; amounts fit it."""
    from rest_framework.exceptions import ValidationError

    from service_payroll.models import EmployeeLoan

    if not adjustments:
        return {}
    loans = {
        loan.pk: loan for loan in EmployeeLoan.objects.filter(
            pk__in=adjustments, employee=employee,
            status__in=EmployeeLoan.RECOVERABLE_STATUSES,
        )
    }
    missing = set(adjustments) - set(loans)
    if missing:
        raise ValidationError({'loan_adjustments': (
            "Only this employee's loans that are being repaid can be adjusted.")})
    for loan_pk, amount in adjustments.items():
        if amount > _money(loans[loan_pk].remaining_balance):
            raise ValidationError({'loan_adjustments': (
                f'{loans[loan_pk].loan_type.loan_name}: the installment cannot exceed what is '
                f'still owed ({_money(loans[loan_pk].remaining_balance):,.2f}).')})
    return adjustments


def save(advance, adjustments, user_employee=None):
    """Replace ``advance``'s adjustments with ``adjustments`` (``{loan_pk: amount}``)."""
    from service_payroll.models import EmployeeLoan, SalaryAdvanceLoanAdjustment
    from service_payroll.utils.utils_payroll.utils_payroll import PayrollUtils

    SalaryAdvanceLoanAdjustment.objects.filter(advance=advance).exclude(
        loan_id__in=list(adjustments)).delete()
    if not adjustments:
        return
    loans = EmployeeLoan.objects.filter(pk__in=adjustments).select_related(
        'loan_type', 'employee__employee_company__payroll_settings')
    for loan in loans:
        scheduled = _money(PayrollUtils._calculate_monthly_loan_deduction(
            loan, advance.recovery_start_period))
        SalaryAdvanceLoanAdjustment.objects.update_or_create(
            advance=advance, loan=loan,
            defaults={'amount': adjustments[loan.pk], 'scheduled_amount': scheduled,
                      'created_by': user_employee},
        )
