"""
What an employee owes on a loan on a given day, and how a payment against it splits.

Reads only, so a form can quote live and :mod:`.receipts` can ask the same question under a
lock and get the same answer.
"""

from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal

from rest_framework.exceptions import ValidationError

from service_payroll.models import (
    EmployeeLoan, LoanInstallmentSchedule, LoanSettings, LoanSettlement,
)
from service_payroll.utils._utils_loan.utils_loan_amortization import money
from service_payroll.utils._utils_loan.utils_loan_schedule import interest_enabled

ZERO = Decimal('0.00')


@dataclass
class RowDue:
    """What is still owed on one installment."""
    row: LoanInstallmentSchedule
    principal: Decimal
    interest: Decimal

    @property
    def total(self):
        return self.principal + self.interest


def row_due(row):
    """What is left of ``row``. A part-payment splits in the row's own proportion, which is
    how ``settle_installment`` splits it when payroll makes one."""
    total = Decimal(row.total_amount or 0)
    left = max(total - Decimal(row.paid_amount or 0), ZERO)
    if total <= ZERO or left <= ZERO:
        return RowDue(row, ZERO, ZERO)
    interest = money(Decimal(row.interest_component) * left / total)
    return RowDue(row, left - interest, interest)


def unpaid_rows(loan):
    return list(LoanInstallmentSchedule.objects.filter(loan=loan, is_paid=False)
                .order_by('installment_no'))


@dataclass
class Quote:
    loan: EmployeeLoan
    on_date: date
    settlement_type: str
    interest_method: str
    waived: bool
    interest_on: bool
    principal_outstanding: Decimal
    #: Interest on installments already due.
    overdue_interest: Decimal
    #: Interest beyond that which the company's method adds. Zero for a part payment.
    extra_interest: Decimal
    #: Installments a payment settles in order before it counts as paying ahead.
    walk: list = field(default_factory=list)
    #: What was asked for and has not arrived. None for a full settlement.
    requested_left: Decimal = None

    @property
    def interest_due(self):
        return self.overdue_interest + self.extra_interest

    @property
    def payoff(self):
        return self.principal_outstanding + self.interest_due

    @property
    def receivable(self):
        """The most Finance may record right now."""
        if self.requested_left is None:
            return self.payoff
        return min(self.requested_left, self.payoff)

    def as_dict(self):
        return {
            'date': str(self.on_date),
            'settlement_type': self.settlement_type,
            'interest_enabled': self.interest_on,
            'interest_method': self.interest_method,
            'interest_method_label': dict(
                LoanSettings.SETTLEMENT_INTEREST_CHOICES).get(self.interest_method),
            'interest_waived': self.waived,
            'principal_outstanding': str(money(self.principal_outstanding)),
            'overdue_interest': str(money(self.overdue_interest)),
            'extra_interest': str(money(self.extra_interest)),
            'interest_due': str(money(self.interest_due)),
            'payoff': str(money(self.payoff)),
            'receivable': str(money(self.receivable)),
        }


def undisbursed_amount(loan):
    """How much of the loan was approved but never handed over.

    Zero for a loan with no disbursement rows: it predates them and was paid out whole.
    """
    from django.db.models import Sum

    from service_payroll.models import LoanDisbursement

    posted = LoanDisbursement.objects.filter(
        loan=loan, status=LoanDisbursement.STATUS_POSTED,
    ).aggregate(total=Sum('disbursed_amount'))['total']
    if posted is None:
        return ZERO
    return max(Decimal(loan.loan_amount) - posted, ZERO)


def company_method(loan):
    return LoanSettings.settlement_interest_method_for(loan.employee.employee_company)


def _accrued_interest(loan, on_date):
    from service_payroll.utils.utils_loan import LoanCalculator

    # The calculator's own figure, so the Loan Calculator page and a settlement agree.
    return LoanCalculator.calculate_early_settlement_amount(loan, on_date)['accrued_interest']


def build_quote(loan, on_date, *, settlement_type=LoanSettlement.TYPE_FULL,
                interest_method=None, waive_interest=False, requested_left=None):
    """What ``loan`` owes on ``on_date``.

    Installments already due owe their interest whichever method the company uses. Beyond
    that a full settlement owes what the method says; a part payment owes nothing more,
    because the rest of its interest is charged through the installments that remain.
    """
    method = interest_method or company_method(loan)
    interest_on = interest_enabled(loan)
    full = settlement_type == LoanSettlement.TYPE_FULL
    waived = bool(waive_interest and full)
    overdue = extra = ZERO
    walk = []

    if interest_on:
        dues = [row_due(row) for row in unpaid_rows(loan)]
        overdue_dues = [due for due in dues if due.row.due_date <= on_date]
        # Paying "all scheduled interest" is paying the installments themselves, early.
        take_all = full and not waived and method == LoanSettings.INTEREST_SCHEDULED
        walk = dues if take_all else overdue_dues
        if waived:
            walk = [RowDue(due.row, due.principal, ZERO) for due in walk]
        else:
            overdue = sum((due.interest for due in overdue_dues), ZERO)
            if take_all:
                extra = sum((due.interest for due in dues), ZERO) - overdue
            elif full and method == LoanSettings.INTEREST_ACCRUED:
                extra = max(money(_accrued_interest(loan, on_date)) - overdue, ZERO)

    return Quote(
        loan=loan, on_date=on_date, settlement_type=settlement_type,
        interest_method=method, waived=waived, interest_on=interest_on,
        principal_outstanding=money(loan.remaining_balance),
        overdue_interest=money(overdue), extra_interest=money(extra),
        walk=walk, requested_left=requested_left,
    )


def quote_for_settlement(settlement, on_date, loan=None):
    loan = loan or settlement.loan
    return build_quote(
        loan, on_date,
        settlement_type=settlement.settlement_type,
        interest_method=settlement.interest_method,
        waive_interest=settlement.waive_interest,
        requested_left=(None if settlement.is_full
                        else max(settlement.amount - settlement.amount_received, ZERO)),
    )


@dataclass
class Allocation:
    principal: Decimal
    interest: Decimal
    #: ``[(row, principal, interest)]`` paid off the walked installments.
    covered: list
    #: Principal beyond them: paying ahead, which is what re-plans the schedule.
    ahead: Decimal
    #: Interest paid that no installment was carrying yet.
    extra_interest: Decimal
    #: The interest on the installments covered is forgiven, not still owed.
    waived: bool = False


def allocate(quote, amount):
    """Split ``amount``: installments already due first, oldest first and interest before
    principal in each; then any further interest the method charges; then principal."""
    amount = money(amount)
    if amount == quote.payoff:
        # Whole and exact. Never left to the rounding of the rows below.
        return Allocation(
            principal=quote.principal_outstanding, interest=quote.interest_due,
            covered=[(due.row, due.principal, due.interest) for due in quote.walk],
            ahead=ZERO, extra_interest=ZERO, waived=quote.waived,
        )

    left = amount
    principal_left = quote.principal_outstanding
    covered, principal, interest = [], ZERO, ZERO
    for due in quote.walk:
        if left <= ZERO:
            break
        interest_part = min(due.interest, left)
        left -= interest_part
        principal_part = min(due.principal, left, principal_left)
        left -= principal_part
        principal_left -= principal_part
        interest += interest_part
        principal += principal_part
        covered.append((due.row, principal_part, interest_part))

    extra = ZERO
    pays_by_row = (quote.interest_method == LoanSettings.INTEREST_SCHEDULED)
    if quote.extra_interest > ZERO and not pays_by_row and left > ZERO:
        if left < quote.extra_interest:
            raise ValidationError(
                f"This payment has to cover the interest due first: at least "
                f"{amount - left + quote.extra_interest}.")
        extra = quote.extra_interest
        left -= extra
        interest += extra

    ahead = min(left, principal_left)
    if left > ahead:
        # Rows and balance disagree by rounding; the whole payment must land somewhere.
        interest += left - ahead
    return Allocation(principal=principal + ahead, interest=interest, covered=covered,
                      ahead=ahead, extra_interest=extra, waived=quote.waived)
