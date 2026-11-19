"""
Undo a payroll run's ledger entries when the run itself is undone.

Cancelling an approved run without this leaves its accrual voucher standing: the ledger goes
on saying the company owes its employees a month of salary that no longer exists, and the
salary payable control account never clears. That is the case this module exists for.

Reversal is never a delete. ``PostingEngine.reverse_entry`` posts a mirror voucher carrying
the subsidiary tags and cost centers across, and flips the original to REVERSED — both stay
in the ledger, which is what an audit trail means.

**Disbursements are reversed before the accrual.** Each is independent in ERP, so the order
does not change the arithmetic; it changes what a reader sees if the process dies halfway.
Unwinding the payment first leaves "salary accrued but not paid", which is a real state a
payroll can be in. The other order leaves "paid but never accrued", which is not.
"""

import logging

from service_payroll.models import ERPVoucherReference
from service_payroll.utils._utils_erp_accounting.utils_erp_accounting_client import (
    ERPAccountingClient, ERPAccountingError,
)
from service_payroll.utils._utils_erp_accounting.utils_voucher_reconcile import (
    unreconciled_findings,
)
from service_payroll.utils._utils_erp_accounting.utils_voucher_reference import (
    record_reversed, vouchers_for_payroll_run,
)

logger = logging.getLogger(__name__)


def reverse_payroll_run_vouchers(payroll_run, reason=None, reversal_date=None,
                                 release_key=False):
    """
    Reverse every voucher this run posted. Returns a list of per-voucher outcomes.

    Raises ``ERPAccountingError`` if any reversal fails, so a caller inside a transaction
    rolls its own changes back rather than marking a run cancelled whose ledger entries are
    still live.

    ``release_key`` frees the idempotency keys so a corrected run can post again — the
    cancelled-to-fix-and-resubmit case. Off by default: after a plain cancellation the keys
    should stay occupied, so a stray retry finds the reversed voucher instead of posting a
    fresh one.

    Idempotent. A voucher already reversed answers ALREADY_REVERSED rather than failing, so
    a retry after a partial failure completes the job instead of refusing outright.
    """
    company_reference_id = payroll_run.company_id
    reason = reason or f"Payroll run {payroll_run.pk} cancelled"
    client = ERPAccountingClient()
    outcomes = []

    # Reversal is steered entirely by HRM's references, so they must first be true. A
    # reference to a voucher this ERP never had would be "reversed" into an error, and a
    # voucher ERP holds that HRM has no reference for would be left standing - the accrual
    # reversed with its disbursements still live, which is how run 300 was found.
    unreconciled = unreconciled_findings(payroll_run, client)
    if unreconciled:
        listed = '; '.join(f'{f.kind} {f.detail}' for f in unreconciled[:5])
        raise ERPAccountingError(
            f"Payroll run {payroll_run.pk}'s vouchers do not match ERP ({listed}). Run "
            f"'manage.py reconcile_payroll_vouchers --run {payroll_run.pk} --repair' first.")

    existing = vouchers_for_payroll_run(payroll_run.pk)

    # Cost-centre reclasses first: they move lines the disbursements and the accrual
    # posted, so they come off before what they adjust. Addressed by journal entry id -
    # one voucher per salary-location correction.
    for reference in ERPVoucherReference.objects.filter(
        source_type=ERPVoucherReference.SOURCE_PAYROLL_CC_RECLASS,
        source_id__startswith=f"{payroll_run.pk}:",
        status__in=ERPVoucherReference.LIVE_STATUSES,
    ).exclude(journal_entry_id=''):
        response = client.reverse_voucher(
            company_reference_id=company_reference_id,
            journal_entry_id=reference.journal_entry_id,
            reversal_date=reversal_date,
            reason=reason,
            release_key=release_key,
        )
        record_reversed(
            source_type=ERPVoucherReference.SOURCE_PAYROLL_CC_RECLASS,
            source_id=reference.source_id, response=response, reason=reason,
        )
        outcomes.append({
            'source_type': ERPVoucherReference.SOURCE_PAYROLL_CC_RECLASS,
            'outcome': response.get('outcome'),
            'reversed_by_voucher_no': response.get('voucher_no'),
        })

    # Payment batches next — see the module docstring for why the order matters.
    for reference in ERPVoucherReference.objects.filter(
        source_type=ERPVoucherReference.SOURCE_PAYROLL_DISB,
        source_id__startswith=f"{payroll_run.pk}:",
        status__in=ERPVoucherReference.LIVE_STATUSES,
    ):
        batch_seq = reference.source_id.split(':', 1)[1]
        response = client.reverse_voucher(
            company_reference_id=company_reference_id,
            source_type=ERPVoucherReference.SOURCE_PAYROLL_DISB,
            hrm_object_id=payroll_run.pk,
            batch_seq=batch_seq,
            reversal_date=reversal_date,
            reason=reason,
            release_key=release_key,
        )
        record_reversed(
            source_type=ERPVoucherReference.SOURCE_PAYROLL_DISB,
            source_id=reference.source_id, response=response, reason=reason,
        )
        outcomes.append({
            'source_type': ERPVoucherReference.SOURCE_PAYROLL_DISB,
            'batch_seq': batch_seq,
            'outcome': response.get('outcome'),
            'reversed_by_voucher_no': response.get('voucher_no'),
            # Cheques and bank transactions ERP unwound, and anything it could not: a
            # cheque already presented cannot be recalled from here, and the person
            # cancelling the run is the one who needs to know that.
            'cheques_unwound': response.get('cheques_unwound') or [],
            'bank_transactions_unwound': response.get('bank_transactions_unwound') or [],
            'needs_attention': response.get('needs_attention') or [],
        })

    if existing.get('accrual') and existing['accrual'].get('journal_entry_id'):
        response = client.reverse_voucher(
            company_reference_id=company_reference_id,
            source_type=ERPVoucherReference.SOURCE_PAYROLL_ACCRUAL,
            hrm_object_id=payroll_run.pk,
            reversal_date=reversal_date,
            reason=reason,
            release_key=release_key,
        )
        record_reversed(
            source_type=ERPVoucherReference.SOURCE_PAYROLL_ACCRUAL,
            source_id=payroll_run.pk, response=response, reason=reason,
        )
        outcomes.append({
            'source_type': ERPVoucherReference.SOURCE_PAYROLL_ACCRUAL,
            'outcome': response.get('outcome'),
            'reversed_by_voucher_no': response.get('voucher_no'),
            'cheques_unwound': response.get('cheques_unwound') or [],
            'bank_transactions_unwound': response.get('bank_transactions_unwound') or [],
            'needs_attention': response.get('needs_attention') or [],
        })

    if outcomes:
        logger.info(
            "Reversed %s voucher(s) for payroll run %s: %s",
            len(outcomes), payroll_run.pk, [o['outcome'] for o in outcomes],
        )
    return outcomes


def has_live_vouchers(payroll_run):
    """
    Whether anything this run raised is still standing in ERP.

    SUBMITTED counts. A voucher awaiting posting is not in any balance yet, but it is very
    much still there — cancelling the run without unwinding it would leave ERP holding a
    voucher for a payroll that no longer exists, waiting for someone to post it.
    """
    return ERPVoucherReference.objects.filter(
        source_type__in=[ERPVoucherReference.SOURCE_PAYROLL_ACCRUAL,
                         ERPVoucherReference.SOURCE_PAYROLL_DISB],
        status__in=ERPVoucherReference.LIVE_STATUSES,
    ).filter(
        source_id__in=[str(payroll_run.pk)]
    ).exists() or ERPVoucherReference.objects.filter(
        source_type__in=[ERPVoucherReference.SOURCE_PAYROLL_DISB,
                         ERPVoucherReference.SOURCE_PAYROLL_CC_RECLASS],
        source_id__startswith=f"{payroll_run.pk}:",
        status__in=ERPVoucherReference.LIVE_STATUSES,
    ).exists()
