"""
Payroll runs already calculated for a loan someone is now paying off directly.

A CALCULATED run can still be recalculated: the receipt flags it (``payroll_sync``) and it
cannot be finalized until it has been. A FINALIZED run is waiting for approval and will take
what it calculated, so money that would leave it taking more than is owed is refused.
"""

from decimal import Decimal

from django.db.models import Sum
from rest_framework.exceptions import ValidationError

from service_payroll.models import (
    EmployeeLoan, LoanSettlementReceipt, PayrollLineItem, PayrollSyncIssue,
)

ZERO = Decimal('0.00')
#: Key of the receipts' entry in ``payroll_sync.sources``.
SYNC_SOURCE = 'loan_settlement_receipt'


def _loan_items(**filters):
    # Yearly rows are the tax projection, not something payroll takes.
    return (PayrollLineItem.objects.filter(**filters)
            .exclude(line_item_type__startswith='YEARLY-').order_by())


def _owed(loan):
    if loan.remaining_balance <= ZERO:
        return ZERO
    return Decimal(loan.remaining_balance) + Decimal(loan.interest_outstanding or 0)


def refuse_if_finalized_run_overtakes(loan):
    """``loan`` already carries the new balance; the transaction rolls back on refusal."""
    owed = _owed(loan)
    runs = (_loan_items(loan=loan, payroll_record__payroll_run__status='FINALIZED')
            .values('payroll_record__payroll_run__run_name').annotate(total=Sum('amount')))
    for run in runs:
        if run['total'] > owed:
            name = run['payroll_record__payroll_run__run_name']
            raise ValidationError(
                f"Payroll run '{name}' is awaiting approval and will deduct {run['total']} "
                f"for this loan, which is more than the {owed} that would be left after this "
                f"payment. Approve that run first, or send it back and recalculate it.")


def assert_run_is_current(payroll_run):
    """Refuse to finalize a run calculated before a settlement payment it does not know of.

    Asked again here, not left to the sync warning, because a user can dismiss that warning.
    """
    stale = (PayrollSyncIssue.objects
             .filter(payroll_run=payroll_run, source=SYNC_SOURCE, resolved_at__isnull=True)
             .select_related('employee'))
    names = {f'{issue.employee.employee_full_name()} ({issue.employee.employee_id})'
             for issue in stale}

    settled = LoanSettlementReceipt.objects.values('settlement__loan')
    totals = {row['loan']: row['total'] for row in _loan_items(
        payroll_record__payroll_run=payroll_run, loan__in=settled,
    ).values('loan').annotate(total=Sum('amount'))}
    for loan in EmployeeLoan.objects.filter(pk__in=totals).select_related('employee'):
        if totals[loan.pk] > _owed(loan):
            names.add(f'{loan.employee.employee_full_name()} ({loan.employee.employee_id})')

    if names:
        raise ValidationError(
            f"A loan payment was recorded after this payroll was calculated, so it would "
            f"deduct the wrong amount for: {', '.join(sorted(names))}. Recalculate payroll "
            f"for them, then finalize.")
