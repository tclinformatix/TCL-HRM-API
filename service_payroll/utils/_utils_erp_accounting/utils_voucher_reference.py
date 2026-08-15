"""
Record what ERP did with a posting request, so HRM can answer for it afterwards.

Every write to ``ERPVoucherReference`` goes through here. The functions are deliberately
small; what they buy is that the ``source_id`` format is decided in one place. Disbursements
key on ``"<run_id>:<batch_seq>"`` because a run paid in several batches has one voucher per
batch, and getting that composition wrong in one caller would silently overwrite another
batch's row.
"""

import logging
from decimal import Decimal

from django.db import models
from django.utils import timezone

from service_payroll.models import ERPVoucherReference

logger = logging.getLogger(__name__)


def disbursement_source_id(payroll_run_id, batch_seq):
    """``"<run_id>:<batch_seq>"`` — one row per payment batch, not per run."""
    return f"{payroll_run_id}:{batch_seq}"


def record_posted(*, source_type, source_id, response, company=None):
    """
    Store a successful post.

    ``update_or_create`` rather than ``create``: a retry that follows a FAILED attempt has
    to overwrite that row, and ERP's idempotency means a retry can also succeed against a
    voucher it posted on the attempt that timed out.
    """
    reference, _ = ERPVoucherReference.objects.update_or_create(
        source_type=source_type,
        source_id=str(source_id),
        defaults={
            'company': company,
            'voucher_no': response.get('voucher_no') or '',
            'journal_entry_id': response.get('journal_entry_id') or '',
            'amount': response.get('amount') or 0,
            'posted_at': response.get('posted_at') or timezone.now(),
            'status': ERPVoucherReference.STATUS_POSTED,
            'last_error': '',
        },
    )
    return reference


def record_failed(*, source_type, source_id, error, company=None, attempts=None):
    """
    Store a failed attempt, keeping ERP's message verbatim.

    Never raises. It is called from the failure path of something that has already gone
    wrong, and an exception here would replace an actionable ERP message with a database
    error about the record of it.
    """
    try:
        defaults = {
            'company': company,
            'status': ERPVoucherReference.STATUS_FAILED,
            'last_error': str(error)[:4000],
            # A failed attempt produced no voucher, so the row must not keep pointing at
            # one. Without this, a row that had posted and was later re-attempted would read
            # FAILED while still carrying the old document number — a reference that says
            # two contradictory things at once. `reversed_by_voucher_no` still records a
            # reversal if there was one, and ERP keeps the voucher itself either way.
            'voucher_no': '',
            'journal_entry_id': '',
            'posted_at': None,
            'amount': 0,
        }
        if attempts is not None:
            defaults['attempts'] = attempts
        reference, _ = ERPVoucherReference.objects.update_or_create(
            source_type=source_type, source_id=str(source_id), defaults=defaults,
        )
        return reference
    except Exception:
        logger.exception(
            "Could not record the failed ERP posting for %s:%s", source_type, source_id,
        )
        return None


def record_reversed(*, source_type, source_id, response, reason=''):
    """
    Mark a reference reversed.

    A DELETED outcome means the voucher never reached the GL and has been removed, so the
    row is deleted too rather than left pointing at a voucher that no longer exists.
    """
    reference = get_reference(source_type, source_id)
    if not reference:
        return None

    if response.get('outcome') == 'DELETED':
        reference.delete()
        return None

    reference.status = ERPVoucherReference.STATUS_REVERSED
    reference.reversed_by_voucher_no = response.get('voucher_no') or ''
    reference.reversal_reason = reason or ''
    reference.reversed_at = timezone.now()
    reference.save(update_fields=[
        'status', 'reversed_by_voucher_no', 'reversal_reason', 'reversed_at', 'updated_at',
    ])
    return reference


def get_reference(source_type, source_id):
    return ERPVoucherReference.objects.filter(
        source_type=source_type, source_id=str(source_id),
    ).first()


def as_link(reference):
    """
    One voucher, in the shape the frontend links from.

    ``journal_entry_id`` is what the link needs — ERP's voucher page is addressed by the
    journal entry, not by the human-readable document number — so a row with a number but no
    id renders as text rather than a dead link.
    """
    if not reference:
        return None
    return {
        'voucher_no': reference.voucher_no or None,
        'journal_entry_id': reference.journal_entry_id or None,
        'status': reference.status,
        'amount': str(reference.amount),
        'posted_at': reference.posted_at.isoformat() if reference.posted_at else None,
        'source_type': reference.source_type,
        'last_error': reference.last_error or None,
    }


def accrual_vouchers_by_pay_period(pay_period_ids):
    """
    ``{pay_period_id: voucher}`` for the payroll accrual covering each period.

    This is how a loan repayment or an advance recovery finds its voucher. Neither has one
    of its own: recovery is a credit *inside* the month's accrual, which is the whole reason
    there is no separate recovery voucher to point at. So the answer to "where did this
    repayment land in the ledger" is that month's payroll accrual.
    """
    from service_payroll.models import PayrollRun

    ids = [p for p in pay_period_ids if p]
    if not ids:
        return {}

    runs = list(
        PayrollRun.objects.filter(pay_period_id__in=ids).values('id', 'pay_period_id')
    )
    if not runs:
        return {}

    references = {
        reference.source_id: reference
        for reference in ERPVoucherReference.objects.filter(
            source_type=ERPVoucherReference.SOURCE_PAYROLL_ACCRUAL,
            source_id__in=[str(run['id']) for run in runs],
        )
    }

    by_period = {}
    for run in runs:
        reference = references.get(str(run['id']))
        if reference:
            by_period[run['pay_period_id']] = as_link(reference)
    return by_period


def attach_period_vouchers(rows, collected_key='collected', period_key='pay_period_id'):
    """
    Add ``voucher`` to each breakdown row that actually collected something.

    Mutates in place and returns the rows, so a caller can drop it in at the end of an
    existing builder. One query for the whole schedule rather than one per period.

    Only rows with money collected get a voucher: a future or skipped period has nothing in
    the ledger yet, and showing a link there would suggest otherwise.
    """
    rows = rows or []
    period_ids = {
        row.get(period_key) for row in rows
        if row.get(period_key) and Decimal(str(row.get(collected_key) or '0')) > 0
    }
    if not period_ids:
        return rows

    by_period = accrual_vouchers_by_pay_period(period_ids)
    for row in rows:
        if Decimal(str(row.get(collected_key) or '0')) > 0:
            row['voucher'] = by_period.get(row.get(period_key))
    return rows


def vouchers_for_payroll_run(payroll_run_id):
    """
    Every voucher posted for one payroll run: the accrual, plus a row per payment batch.

    Ordered accrual first, then batches by when they posted — the order the money actually
    moved, which is the order someone reading the run wants to follow.
    """
    run_id = str(payroll_run_id)
    references = list(ERPVoucherReference.objects.filter(
        source_type__in=[ERPVoucherReference.SOURCE_PAYROLL_ACCRUAL,
                         ERPVoucherReference.SOURCE_PAYROLL_DISB],
    ).filter(
        # Accrual keys on the run id alone; a disbursement keys on "<run>:<batch>".
        models.Q(source_id=run_id) | models.Q(source_id__startswith=f"{run_id}:")
    ))

    accrual = [r for r in references
               if r.source_type == ERPVoucherReference.SOURCE_PAYROLL_ACCRUAL]
    batches = sorted(
        (r for r in references
         if r.source_type == ERPVoucherReference.SOURCE_PAYROLL_DISB),
        key=lambda r: (r.posted_at or r.created_at),
    )

    return {
        'accrual': as_link(accrual[0]) if accrual else None,
        'disbursements': [as_link(r) for r in batches],
        'total_posted': str(sum(
            (r.amount for r in references if r.status == ERPVoucherReference.STATUS_POSTED),
            Decimal('0.00'),
        )),
        'has_failure': any(
            r.status == ERPVoucherReference.STATUS_FAILED for r in references
        ),
    }


def is_already_posted(source_type, source_id):
    """
    Whether this object already has a posted voucher.

    A cheap local check before making a network call. It is not the safety net — ERP's
    ``external_id`` is — but it keeps an ordinary retry from crossing the wire at all.
    """
    return ERPVoucherReference.objects.filter(
        source_type=source_type, source_id=str(source_id),
        status=ERPVoucherReference.STATUS_POSTED,
    ).exists()
