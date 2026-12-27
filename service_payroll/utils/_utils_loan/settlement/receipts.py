"""
Recording money an employee paid in against their loan, and voiding it.

Everything happens in one transaction with the loan row locked, and ERP is asked before it
commits: if ERP refuses or cannot be reached, nothing was received. A balance that moved
with no voucher is money the ledger does not know about.

Locks are always taken loan first, then settlement, the order payroll approval uses.
"""

import logging
from datetime import date
from decimal import Decimal, InvalidOperation

from django.db import transaction
from django.utils import timezone
from django.utils.dateparse import parse_date
from rest_framework.exceptions import ValidationError

from service_payroll import payroll_sync
from service_payroll.models import (
    ERPVoucherReference, EmployeeLoan, LoanRepayment, LoanSettlement, LoanSettlementReceipt,
)
from service_payroll.utils._utils_erp_accounting.utils_erp_accounting_client import (
    ERPAccountingClient,
)
from service_payroll.utils._utils_erp_accounting.utils_voucher_reference import (
    get_reference, record_posted, record_reversed,
)

from . import arrears, conflicts, notifications, schedule
from .closing import reopen
from .quote import ZERO, allocate, quote_for_settlement

logger = logging.getLogger(__name__)

SOURCE_TYPE = ERPVoucherReference.SOURCE_EMP_LOAN_SETTLE


def lock_loan_and_settlement(settlement_id):
    loan_id = LoanSettlement.objects.values_list('loan_id', flat=True).get(pk=settlement_id)
    loan = (EmployeeLoan.objects.select_for_update(of=('self',))
            .select_related('employee__employee_company', 'loan_type').get(pk=loan_id))
    settlement = LoanSettlement.objects.select_for_update().get(pk=settlement_id)
    settlement.loan = loan
    return loan, settlement


def clean_date(value, label, default=None):
    if value in (None, ''):
        if default is None:
            raise ValidationError(f'{label} is required.')
        return default
    parsed = value if isinstance(value, date) else parse_date(str(value))
    if parsed is None:
        raise ValidationError(f'{label} is not a valid date.')
    return parsed


def clean_amount(value, label='Amount'):
    try:
        amount = Decimal(str(value)).quantize(Decimal('0.01'))
    except (InvalidOperation, ValueError):
        raise ValidationError(f'{label} is not a valid number.')
    if not amount.is_finite() or amount <= ZERO:
        raise ValidationError(f'{label} must be more than zero.')
    return amount


def _payment_details(data):
    """How the money arrived and which account it went into."""
    method = str(data.get('payment_method') or '').upper()
    if method not in dict(LoanSettlement.PAYMENT_METHOD_CHOICES):
        raise ValidationError('Choose how the payment arrived: bank transfer, cash or cheque.')
    details = {
        'payment_method': method,
        'erp_bank_account_id': str(data.get('erp_bank_account_id') or '') if method != 'CASH' else '',
        'erp_cash_account_id': str(data.get('erp_cash_account_id') or '') if method == 'CASH' else '',
        'erp_cost_center_id': str(data.get('erp_cost_center_id') or ''),
        'cheque_number': str(data.get('cheque_number') or '').strip() if method == 'CHEQUE' else '',
        'reference_no': str(data.get('reference_no') or '').strip(),
        'remarks': str(data.get('remarks') or '').strip(),
    }
    if method == 'CASH' and not details['erp_cash_account_id']:
        raise ValidationError('Choose the cash account the money went into.')
    if method != 'CASH' and not details['erp_bank_account_id']:
        raise ValidationError('Choose the bank account the money went into.')
    if method == 'CHEQUE' and not details['cheque_number']:
        raise ValidationError('Enter the cheque number.')
    return details


@transaction.atomic
def receive(settlement_id, data, actor, submitted_by_name=''):
    """Record money received. Returns ``(receipt, erp_response)``."""
    loan, settlement = lock_loan_and_settlement(settlement_id)

    if settlement.status not in LoanSettlement.RECEIVABLE_STATUSES:
        raise ValidationError(
            f'This settlement is {settlement.get_status_display().lower()}. A payment can only '
            f'be recorded once it is approved and until it is complete.')
    if loan.status not in EmployeeLoan.RECOVERABLE_STATUSES:
        raise ValidationError(f'This loan is {loan.get_status_display().lower()}; nothing is owed on it.')
    # What the screen showed as received. Two people recording the same transfer would
    # otherwise both succeed whenever the total still allowed it.
    seen = data.get('expected_received')
    if seen not in (None, '') and Decimal(str(seen)) != settlement.amount_received:
        raise ValidationError(
            'Another payment was recorded on this settlement since you opened it. Reload and '
            'check before recording this one.')

    receipt_date = clean_date(data.get('receipt_date'), 'Payment date', timezone.localdate())
    if receipt_date > timezone.localdate():
        raise ValidationError('The payment date cannot be in the future.')
    if receipt_date < loan.loan_date:
        raise ValidationError('The payment date is before the loan was given.')
    details = _payment_details(data)

    quote = quote_for_settlement(settlement, receipt_date, loan)
    amount = clean_amount(data.get('amount') or quote.receivable)
    if amount > quote.receivable:
        raise ValidationError(
            f'Only {quote.receivable} can be received on {receipt_date}; {amount} was entered.')

    allocation = allocate(quote, amount)
    old_balance = Decimal(loan.remaining_balance)
    previous_installment = loan.installment_amount

    repayment = LoanRepayment.objects.create(
        loan=loan, repayment_date=receipt_date, amount_paid=amount,
        principal_amount=allocation.principal, interest_amount=allocation.interest,
        source=LoanRepayment.SOURCE_SETTLEMENT,
        remarks=f'Loan settlement #{settlement.pk}',
    )
    with payroll_sync.suppressed():
        loan.total_paid = Decimal(loan.total_paid) + allocation.principal
        loan.remaining_balance = old_balance - allocation.principal
        change = schedule.apply_payment(
            loan, allocation, old_balance=old_balance, option=settlement.reschedule_option)
        if loan.remaining_balance <= ZERO:
            loan.status = 'COMPLETED'
        schedule.refresh_interest_totals(loan)
        loan.save()

    # Outside `suppressed`: this save is what tells a calculated run it is out of date.
    receipt = LoanSettlementReceipt.objects.create(
        settlement=settlement, repayment=repayment, amount=amount,
        principal_amount=allocation.principal, interest_amount=allocation.interest,
        receipt_date=receipt_date, received_by=actor, schedule_change=change,
        previous_installment=previous_installment, new_installment=loan.installment_amount,
        **details,
    )
    receipt.arrears_applied = arrears.settle(
        loan, None if loan.status == 'COMPLETED' else amount, receipt.pk)
    conflicts.refuse_if_finalized_run_overtakes(loan)

    response = ERPAccountingClient().post_loan_settlement({
        'company_reference_id': str(loan.employee.employee_company_id),
        'loan_settlement_receipt_id': str(receipt.pk),
        'hrm_parent_id': str(settlement.pk),
        'employee_id': loan.employee.employee_id,
        'principal_amount': str(allocation.principal),
        'interest_amount': str(allocation.interest),
        'receipt_date': str(receipt_date),
        'payment_method': receipt.payment_method,
        'erp_bank_account_id': receipt.erp_bank_account_id or None,
        'erp_cash_account_id': receipt.erp_cash_account_id or None,
        'erp_cost_center_id': receipt.erp_cost_center_id or None,
        'cheque_number': receipt.cheque_number,
        'reference': receipt.reference_no or f'Loan settlement {settlement.pk}',
        'submitted_by_employee_id': getattr(actor, 'employee_id', '') or '',
        'submitted_by_name': submitted_by_name,
    })
    record_posted(source_type=SOURCE_TYPE, source_id=receipt.pk, response=response,
                  company=loan.employee.employee_company)
    receipt.erp_bank_transaction_id = str(response.get('bank_transaction_id') or '')
    receipt.save(update_fields=['arrears_applied', 'erp_bank_transaction_id', 'updated_at'])

    _add_to_totals(settlement, receipt, 1)
    if loan.status == 'COMPLETED' or (
            not settlement.is_full and settlement.amount_received >= settlement.amount):
        settlement.status = LoanSettlement.STATUS_COMPLETED
        settlement.closed_at = timezone.now()
        settlement.closed_by = actor
    else:
        settlement.status = LoanSettlement.STATUS_PARTIALLY_RECEIVED
    settlement.updated_by = actor
    settlement.save()
    transaction.on_commit(lambda: notifications.payment_received(settlement, receipt))
    return receipt, response


def _add_to_totals(settlement, receipt, sign):
    settlement.amount_received += sign * receipt.amount
    settlement.principal_received += sign * receipt.principal_amount
    settlement.interest_received += sign * receipt.interest_amount


@transaction.atomic
def void(receipt_id, reason, actor):
    """Undo a receipt: reverse the voucher and put the loan back. Returns the ERP response."""
    reason = str(reason or '').strip()
    if not reason:
        raise ValidationError('Give a reason for voiding this payment.')
    settlement_id = LoanSettlementReceipt.objects.values_list(
        'settlement_id', flat=True).filter(pk=receipt_id).first()
    if settlement_id is None:
        raise ValidationError(f'No payment found with id {receipt_id}.')
    loan, settlement = lock_loan_and_settlement(settlement_id)
    receipt = LoanSettlementReceipt.objects.select_for_update().get(pk=receipt_id)

    if receipt.status == LoanSettlementReceipt.STATUS_VOIDED:
        raise ValidationError('This payment has already been voided.')
    if receipt.is_legacy_backfill:
        raise ValidationError(
            'This payment was recorded before settlements existed and only its voucher was '
            'raised here, so it cannot be voided from this page.')
    # Each receipt remembers the schedule it found, so they come off in reverse.
    if LoanSettlementReceipt.objects.filter(
            settlement__loan=loan, status=LoanSettlementReceipt.STATUS_RECEIVED,
            pk__gt=receipt.pk).exists():
        raise ValidationError('A later payment was recorded on this loan. Void that one first.')

    reference = get_reference(SOURCE_TYPE, receipt.pk)
    response = ERPAccountingClient().reverse_voucher(
        company_reference_id=loan.employee.employee_company_id,
        source_type=SOURCE_TYPE, hrm_object_id=receipt.pk,
        journal_entry_id=getattr(reference, 'journal_entry_id', '') or None,
        reason=reason, release_key=True,
    )
    record_reversed(source_type=SOURCE_TYPE, source_id=receipt.pk, response=response,
                    reason=reason)

    repayment, receipt.repayment = receipt.repayment, None
    receipt.status = LoanSettlementReceipt.STATUS_VOIDED
    receipt.void_reason = reason
    receipt.voided_by = actor
    receipt.voided_at = timezone.now()
    receipt.save()
    if repayment is not None:
        repayment.delete()

    with payroll_sync.suppressed():
        loan.total_paid = max(Decimal(loan.total_paid) - receipt.principal_amount, ZERO)
        loan.remaining_balance = Decimal(loan.loan_amount) - loan.total_paid
        if loan.status == 'COMPLETED' and loan.remaining_balance > ZERO:
            loan.status = 'ACTIVE' if loan.repayments.exists() else 'DISBURSED'
        schedule.undo_payment(loan, receipt.schedule_change,
                              option=settlement.reschedule_option)
        if loan.installment_amount == receipt.new_installment:
            loan.installment_amount = receipt.previous_installment
        schedule.refresh_interest_totals(loan)
        loan.save()
    arrears.restore(loan, receipt.arrears_applied, receipt.pk)

    _add_to_totals(settlement, receipt, -1)
    another_open = LoanSettlement.objects.filter(
        loan=loan, status__in=LoanSettlement.OPEN_STATUSES).exclude(pk=settlement.pk).exists()
    settlement.updated_by = actor
    if another_open:
        # The employee has since raised another; this one stays closed with what it kept.
        settlement.closed_short = settlement.amount_received > ZERO
        settlement.status = (LoanSettlement.STATUS_COMPLETED if settlement.closed_short
                             else LoanSettlement.STATUS_CANCELLED)
        settlement.close_reason = f'Payment voided: {reason}'
        settlement.save()
    else:
        reopen(settlement, LoanSettlement.STATUS_PARTIALLY_RECEIVED
               if settlement.amount_received > ZERO else LoanSettlement.STATUS_APPROVED)
    transaction.on_commit(lambda: notifications.payment_voided(settlement, receipt))
    return receipt, response
