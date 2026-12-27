"""
Closing a settlement when payroll clears its loan first, and reopening it if that payroll
is reversed. The same arrangement early payout requests have.
"""

from django.utils import timezone

from service_payroll.models import LoanSettlement

PAID_THROUGH_PAYROLL = 'The loan was fully repaid through payroll.'


def close_for_completed_loans(loan_ids):
    """Payroll has just completed these loans; nothing is left for a settlement to collect."""
    settlements = LoanSettlement.objects.select_for_update().filter(
        loan_id__in=loan_ids, status__in=LoanSettlement.OPEN_STATUSES)
    for settlement in settlements:
        settlement.auto_closed_from = settlement.status
        if settlement.status == LoanSettlement.STATUS_PARTIALLY_RECEIVED:
            settlement.status = LoanSettlement.STATUS_COMPLETED
            settlement.closed_short = True
        else:
            settlement.status = LoanSettlement.STATUS_CANCELLED
        settlement.close_reason = PAID_THROUGH_PAYROLL
        settlement.closed_at = timezone.now()
        settlement.save()


def reopen_for_reversed_loans(loan_ids):
    """The payroll that completed these loans was undone, so what it closed is open again."""
    for loan_id in loan_ids:
        settlement = (LoanSettlement.objects.select_for_update()
                      .filter(loan_id=loan_id).exclude(auto_closed_from='')
                      .order_by('-closed_at').first())
        if settlement is None or LoanSettlement.objects.filter(
                loan_id=loan_id, status__in=LoanSettlement.OPEN_STATUSES).exists():
            continue
        reopen(settlement, settlement.auto_closed_from)


def reopen(settlement, status):
    settlement.status = status
    settlement.auto_closed_from = ''
    settlement.closed_short = False
    settlement.close_reason = ''
    settlement.closed_at = None
    settlement.closed_by = None
    settlement.save()
