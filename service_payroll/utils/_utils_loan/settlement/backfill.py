"""
Vouchers for loan repayments typed in by hand before settlements existed.

The old Loan Repayments page lowered the balance in HRM and told nobody: the ledger still
shows the employee owing that money. This raises the missing receipt voucher and links it,
and moves no balance, because the balance has already moved.
"""

from dataclasses import dataclass
from decimal import Decimal

from django.db import transaction
from django.db.models import Sum
from django.utils import timezone

from service_payroll.models import (
    ERPVoucherReference, LoanDisbursement, LoanRepayment, LoanSettlement, LoanSettlementReceipt,
)
from service_payroll.utils._utils_erp_accounting.utils_erp_accounting_client import (
    ERPAccountingClient,
)
from service_payroll.utils._utils_erp_accounting.utils_voucher_reference import record_posted
from system_manager.utils.error_handler import flatten_error

ZERO = Decimal('0.00')
READY, SKIPPED, POSTED, FAILED = 'READY', 'SKIPPED', 'POSTED', 'FAILED'


@dataclass
class Result:
    repayment: LoanRepayment
    outcome: str
    detail: str


def candidates(company):
    return (LoanRepayment.objects
            .filter(loan__employee__employee_company=company, amount_paid__gt=0,
                    source=LoanRepayment.SOURCE_MANUAL, payroll_record__isnull=True,
                    settlement_receipt__isnull=True)
            .select_related('loan__employee__employee_company', 'loan__loan_type')
            .order_by('repayment_date', 'pk'))


def _live_voucher(source_type, source_ids):
    return ERPVoucherReference.objects.filter(
        source_type=source_type, source_id__in=[str(pk) for pk in source_ids],
        status__in=ERPVoucherReference.LIVE_STATUSES).first()


def reason_to_skip(repayment):
    """Why this repayment needs no voucher of its own, or None."""
    loan = repayment.loan
    if repayment.principal_amount + repayment.interest_amount != repayment.amount_paid:
        return 'principal and interest do not add up to the amount paid; correct it first'

    opening = _live_voucher(ERPVoucherReference.SOURCE_EMP_LOAN_OPENING, [loan.pk])
    if opening is not None:
        paid = loan.repayments.filter(
            repayment_date__lte=repayment.repayment_date,
        ).aggregate(total=Sum('principal_amount'))['total'] or ZERO
        # The opening balance was what was owed on its date. If the loan still owed at least
        # that after this repayment, the opening balance was struck later and includes it.
        if Decimal(loan.loan_amount) - paid >= opening.amount:
            return 'already reflected in the opening balance'
        return None

    disbursed = _live_voucher(
        ERPVoucherReference.SOURCE_EMP_LOAN_DISB,
        LoanDisbursement.objects.filter(
            loan=loan, status=LoanDisbursement.STATUS_POSTED).values_list('pk', flat=True))
    if disbursed is None:
        return 'the loan itself was never put on the ledger'
    return None


def run(company, *, account=None, receipt_date=None, apply=False):
    """``account`` is ``{'payment_method', 'erp_bank_account_id' or 'erp_cash_account_id'}``."""
    results = []
    for repayment in candidates(company):
        reason = reason_to_skip(repayment)
        if reason:
            results.append(Result(repayment, SKIPPED, reason))
        elif not apply:
            results.append(Result(repayment, READY, 'would post a receipt voucher'))
        else:
            try:
                voucher_no = _post(repayment, account, receipt_date)
                results.append(Result(repayment, POSTED, voucher_no))
            except Exception as e:
                results.append(Result(repayment, FAILED, str(flatten_error(e))))
    return results


@transaction.atomic
def _post(repayment, account, receipt_date):
    repayment = (LoanRepayment.objects.select_for_update(of=('self',))
                 .select_related('loan__employee__employee_company').get(pk=repayment.pk))
    loan = repayment.loan
    posting_date = receipt_date or repayment.repayment_date
    settlement = LoanSettlement.objects.create(
        loan=loan, settlement_type=LoanSettlement.TYPE_PARTIAL, amount=repayment.amount_paid,
        settlement_date=repayment.repayment_date, status=LoanSettlement.STATUS_COMPLETED,
        amount_received=repayment.amount_paid, principal_received=repayment.principal_amount,
        interest_received=repayment.interest_amount, closed_at=timezone.now(),
        reason='Recorded by hand before loan settlements existed.',
    )
    receipt = LoanSettlementReceipt.objects.create(
        settlement=settlement, repayment=repayment, amount=repayment.amount_paid,
        principal_amount=repayment.principal_amount, interest_amount=repayment.interest_amount,
        receipt_date=posting_date, is_legacy_backfill=True, remarks=repayment.remarks, **account,
    )
    response = ERPAccountingClient().post_loan_settlement({
        'company_reference_id': str(loan.employee.employee_company_id),
        'loan_settlement_receipt_id': str(receipt.pk), 'hrm_parent_id': str(settlement.pk),
        'employee_id': loan.employee.employee_id,
        'principal_amount': str(repayment.principal_amount),
        'interest_amount': str(repayment.interest_amount),
        'receipt_date': str(posting_date), 'payment_method': receipt.payment_method,
        'erp_bank_account_id': receipt.erp_bank_account_id or None,
        'erp_cash_account_id': receipt.erp_cash_account_id or None,
        'erp_cost_center_id': None, 'cheque_number': '',
        'reference': f'Loan repayment {repayment.pk}',
        'submitted_by_employee_id': '', 'submitted_by_name': 'Loan settlement backfill',
    })
    record_posted(source_type=ERPVoucherReference.SOURCE_EMP_LOAN_SETTLE, source_id=receipt.pk,
                  response=response, company=loan.employee.employee_company)
    return response.get('voucher_no') or ''
