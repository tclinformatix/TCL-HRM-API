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

from .utils_erp_accounting_client import ERPAccountingClient

logger = logging.getLogger(__name__)


#: ERP's ``JournalEntry.STATUS`` vocabulary, mapped onto ours.
#:
#: The two are deliberately different sizes. ERP distinguishes stages of getting a voucher
#: *ready* — DRAFT, RESUBMITTED, SUBMITTED — which HRM has no use for: from here they are
#: one fact, "raised but not in anyone's balance". ARCHIVED is ERP's word for a voucher
#: withdrawn before it ever posted, which is exactly our CANCELLED.
#:
#: Every value ERP can send must appear here. It used to be checked against our own
#: ``STATUS_CHOICES`` instead, which meant DRAFT — the JournalEntry default — matched
#: nothing and fell through to POSTED, telling every HRM screen the money had moved when
#: the voucher had not even been submitted.
ERP_STATUS_MAP = {
    'DRAFT': ERPVoucherReference.STATUS_SUBMITTED,
    'RESUBMITTED': ERPVoucherReference.STATUS_SUBMITTED,
    'SUBMITTED': ERPVoucherReference.STATUS_SUBMITTED,
    'POSTED': ERPVoucherReference.STATUS_POSTED,
    'REVERSED': ERPVoucherReference.STATUS_REVERSED,
    'ARCHIVED': ERPVoucherReference.STATUS_CANCELLED,
}


def map_erp_status(raw, *, default=ERPVoucherReference.STATUS_SUBMITTED):
    """
    One of our statuses for whatever ERP called it.

    An unrecognised value resolves to SUBMITTED, not POSTED. Both are guesses, but only one
    of them is safe: "raised, awaiting posting" understates a voucher that is actually in
    the ledger, while "posted" claims a GL movement that may not exist and invites somebody
    to reconcile against it.
    """
    status = str(raw or '').strip().upper()
    return ERP_STATUS_MAP.get(status, default)


def disbursement_source_id(payroll_run_id, batch_seq):
    """``"<run_id>:<batch_seq>"`` — one row per payment batch, not per run."""
    return f"{payroll_run_id}:{batch_seq}"


def record_posted(*, source_type, source_id, response, company=None):
    """
    Store a voucher ERP raised for us.

    ``update_or_create`` rather than ``create``: a retry that follows a FAILED attempt has
    to overwrite that row, and ERP's idempotency means a retry can also succeed against a
    voucher it posted on the attempt that timed out.

    The status is taken from ERP's answer rather than assumed to be POSTED. Payroll
    vouchers are raised SUBMITTED and posted by hand later, so recording POSTED here would
    tell every HRM screen that money had moved when none had.

    ERP's vocabulary is wider than ours, so the answer goes through :func:`map_erp_status`
    rather than being tested for membership in our own choices. A voucher ERP calls DRAFT
    used to match nothing and fall through to POSTED — the one reading that is both wrong
    and reassuring. Only a *missing* status still means POSTED, which is what an ERP old
    enough not to send one used to do.
    """
    raw_status = response.get('status')
    status = (map_erp_status(raw_status) if raw_status
              else ERPVoucherReference.STATUS_POSTED)

    reference, _ = ERPVoucherReference.objects.update_or_create(
        source_type=source_type,
        source_id=str(source_id),
        defaults={
            'company': company,
            'voucher_no': response.get('voucher_no') or '',
            'journal_entry_id': response.get('journal_entry_id') or '',
            'amount': response.get('amount') or 0,
            'posted_at': response.get('posted_at') or timezone.now(),
            'status': status,
            'last_error': '',
        },
    )
    return reference


def record_posted_batch(*, source_type, response, company=None):
    """
    Store one reference row per member of a consolidated voucher, all naming that voucher.

    ERP now folds a whole backfill into a single voucher, but HRM still asks its questions
    one loan at a time — "has this loan been brought forward?", "which voucher was that?".
    Keeping a row per member answers both without a schema change, and keeps
    ``unique_together('source_type', 'source_id')`` doing its job: it remains the HRM-side
    guarantee that a loan is never sent up twice, which matters more now that the voucher's
    own key is a digest of the batch rather than the loan's id.

    Members ERP skipped (already covered by a standing voucher) are left exactly as they
    are: their existing row already names the voucher that covers them, and overwriting it
    with this batch's voucher number would point them at the wrong entry.

    Returns ``{'posted': [ids], 'skipped': [ids]}``.
    """
    items = response.get('items') or []
    posted, skipped = [], []

    for item in items:
        source_id = item.get('id')
        if not source_id:
            continue
        if item.get('outcome') != 'POSTED':
            skipped.append(str(source_id))
            continue
        record_posted(
            source_type=source_type,
            source_id=source_id,
            # The voucher's own facts, with this member's share as the amount — the batch
            # total would be wrong on every one of four hundred rows.
            response={
                **response,
                **_item_voucher_fields(item),
                'amount': item.get('amount') or 0,
            },
            company=company,
        )
        posted.append(str(source_id))

    return {'posted': posted, 'skipped': skipped}


def _item_voucher_fields(item):
    """
    The voucher one batch member actually landed on, where ERP says so.

    A loan or advance batch that mixes payment methods is posted as one voucher per method,
    each under that method's voucher type, and ERP names the covering voucher on every
    item. Without this each member would be stamped with the batch's first voucher, and a
    cash-paid loan would claim the bank voucher. An ERP too old to send per-item fields
    posted one voucher for the whole batch, so falling back to the top level is right there.
    """
    fields = {}
    if item.get('voucher_no'):
        fields['voucher_no'] = item['voucher_no']
    if item.get('journal_entry_id'):
        fields['journal_entry_id'] = item['journal_entry_id']
    if item.get('voucher_status'):
        fields['status'] = item['voucher_status']
    return fields


def references_for_journal_entry(journal_entry_id):
    """
    Every reference row naming one ERP voucher.

    A consolidated voucher has one row per member, so undoing it has to reach all of them —
    reversing the entry and marking a single row would leave the rest claiming to be live.
    """
    return ERPVoucherReference.objects.filter(
        journal_entry_id=str(journal_entry_id or ''),
    ).exclude(journal_entry_id='')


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
    Mark a reference undone, as either REVERSED or CANCELLED.

    The two are different facts and are kept apart. REVERSED means a mirror voucher was
    posted against a live one, and ``reversed_by_voucher_no`` names it. CANCELLED means the
    voucher had never been posted, so ERP archived it and there is no mirror to name — the
    row stays, without a reversing voucher number, because "this run raised a voucher and
    it was cancelled before posting" is a thing someone will ask about later.

    A DELETED outcome is the pre-archive behaviour of older ERP builds: the voucher really
    is gone, so the row goes with it rather than pointing at nothing.
    """
    reference = get_reference(source_type, source_id)
    if not reference:
        return None

    outcome = response.get('outcome')

    if outcome == 'DELETED':
        reference.delete()
        return None

    if outcome == 'CANCELLED':
        reference.status = ERPVoucherReference.STATUS_CANCELLED
        reference.reversal_reason = reason or ''
        reference.reversed_at = timezone.now()
        reference.save(update_fields=[
            'status', 'reversal_reason', 'reversed_at', 'updated_at',
        ])
        return reference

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

    ``batch_seq`` is the payment batch a disbursement voucher settled, lifted out of the
    composite ``source_id``. It is what lets the run page draw the chain from a bank advice
    through the batch that paid it to the voucher that recorded it — the advice and the
    ``PayrollRecord`` both carry the same value, and without it the frontend would have to
    re-derive it by string-splitting a key it is not supposed to know the shape of. Blank
    for an accrual, which settles no batch.
    """
    if not reference:
        return None
    _, _, batch_seq = (reference.source_id or '').partition(':')
    method_suffix = batch_seq.rpartition('-')[2].upper()
    payment_method = (
        method_suffix if reference.source_type == ERPVoucherReference.SOURCE_PAYROLL_DISB
        and method_suffix in ('BANK', 'CASH', 'CHEQUE') else None
    )
    return {
        'voucher_no': reference.voucher_no or None,
        'payment_method': payment_method,
        'journal_entry_id': reference.journal_entry_id or None,
        'status': reference.status,
        'amount': str(reference.amount),
        'posted_at': reference.posted_at.isoformat() if reference.posted_at else None,
        'source_type': reference.source_type,
        'batch_seq': batch_seq or None,
        'last_error': reference.last_error or None,
        # How many times ERP has been asked for this voucher, across the automatic retries
        # and any manual ones. Shown next to the error so a run that has been refused a
        # dozen times reads differently from one that has just failed for the first time.
        'attempts': reference.attempts,
        # Whether the run page should offer a retry. Only an accrual is re-postable on its
        # own — a disbursement voucher is raised as part of paying its batch, so the retry
        # for one is to run the payment again. The endpoint enforces this independently;
        # this is only what decides whether the button is drawn.
        'can_retry': (
            reference.status == RETRYABLE_STATUS
            and reference.source_type == ERPVoucherReference.SOURCE_PAYROLL_ACCRUAL
        ),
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


def refresh_statuses(references, *, company=None):
    """
    Re-read these vouchers' statuses from ERP and persist whatever changed.

    HRM stores a voucher's status at the moment it posts one, and that is the moment it is
    *least* likely to be final: a payroll voucher is raised SUBMITTED and posted by a
    finance user later, in ERP, with nothing sent back to us. The run page was therefore
    reporting "awaiting posting" for vouchers that had been in the ledger for weeks, and
    reloading could not help — the stale value was in our own table.

    Returns the number of rows whose status changed.

    **Never raises.** This runs on a read path, and a page that shows a slightly stale
    status is worth having; one that 500s because the accounting service is restarting is
    not. An unreachable ERP (including a tripped circuit breaker) leaves every row as it
    was, which is exactly the behaviour that existed before this function.
    """
    candidates = [
        reference for reference in references
        if reference.journal_entry_id
        # Only rows that can still move. A REVERSED, CANCELLED or FAILED voucher is
        # finished as far as HRM is concerned, and asking about it every page load would
        # be a network call to be told nothing.
        and reference.status in ERPVoucherReference.LIVE_STATUSES
    ]
    if not candidates:
        return 0

    company_id = getattr(company, 'pk', company)
    if company_id is None:
        company_id = next((reference.company_id for reference in candidates
                           if reference.company_id), None)
    if company_id is None:
        # Nothing to scope the lookup to. Pre-dates the company column being populated.
        return 0

    try:
        payload = ERPAccountingClient().voucher_status(
            company_id, [reference.journal_entry_id for reference in candidates]) or {}
    except Exception as e:
        logger.warning('Voucher status refresh for company %s failed: %s', company_id, e)
        return 0

    live = {str(row.get('journal_entry_id')): row
            for row in (payload.get('vouchers') or [])}

    # Absent means ERP does not have it. That is only believable from the ERP database this
    # HRM is paired with - before pairing, an absent voucher may simply live in the other
    # ERP this HRM used to talk to - so until then the row is left alone. Once paired, it is
    # marked MISSING: kept for the audit, and no longer counted as standing anywhere.
    from sync_provider.instance_pairing import is_paired
    mark_missing = is_paired()

    changed = []
    for reference in candidates:
        row = live.get(str(reference.journal_entry_id))
        if row is None:
            if mark_missing:
                reference.status = ERPVoucherReference.STATUS_MISSING
                changed.append(reference)
            continue
        status = map_erp_status(row.get('status'), default=reference.status)
        voucher_no = row.get('voucher_no') or reference.voucher_no
        if status == reference.status and voucher_no == reference.voucher_no:
            continue
        reference.status = status
        # A voucher gets its number when ERP posts it, so this is often blank until now.
        reference.voucher_no = voucher_no
        changed.append(reference)

    if changed:
        ERPVoucherReference.objects.bulk_update(
            changed, ['status', 'voucher_no', 'updated_at'])
    return len(changed)


def refresh_payroll_run_statuses(payroll_run_id, *, company=None):
    """Reconcile every voucher this run produced against ERP. See :func:`refresh_statuses`."""
    run_id = str(payroll_run_id)
    references = list(ERPVoucherReference.objects.filter(
        source_type__in=[ERPVoucherReference.SOURCE_PAYROLL_ACCRUAL,
                         ERPVoucherReference.SOURCE_PAYROLL_DISB],
    ).filter(
        models.Q(source_id=run_id) | models.Q(source_id__startswith=f"{run_id}:")
    ))
    return refresh_statuses(references, company=company)


def refresh_live_references(*, source_types=None, company_id=None, chunk_size=100):
    """
    Refresh every voucher that can still move, across every source type. Never raises.

    ``refresh_payroll_run_statuses`` is the only caller the run page has, and it covers the
    payroll's own two source types. Nothing ever re-read a loan or advance disbursement
    voucher, so one ERP had posted stayed SUBMITTED in HRM indefinitely. This is what the
    ``refresh_voucher_statuses`` command and the disbursement views call.

    ``refresh_statuses`` scopes its ERP lookup to one company, so references are grouped by
    company and sent in chunks. Returns the number of rows whose status changed.
    """
    references = ERPVoucherReference.objects.filter(
        status__in=ERPVoucherReference.LIVE_STATUSES,
        journal_entry_id__isnull=False,
    )
    if source_types:
        references = references.filter(source_type__in=list(source_types))
    if company_id is not None:
        references = references.filter(company_id=company_id)

    by_company = {}
    for reference in references.order_by('company_id', 'pk'):
        by_company.setdefault(reference.company_id, []).append(reference)

    changed = 0
    for company, rows in by_company.items():
        for start in range(0, len(rows), chunk_size):
            changed += refresh_statuses(rows[start:start + chunk_size], company=company)
    return changed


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

    live = [r for r in references if r.status in ERPVoucherReference.LIVE_STATUSES]
    awaiting = [r for r in live if r.status == ERPVoucherReference.STATUS_SUBMITTED]

    return {
        'accrual': as_link(accrual[0]) if accrual else None,
        'disbursements': [as_link(r) for r in batches],
        # Everything raised and not undone. Named `total_posted` still, because that is
        # what every caller and template already reads.
        'total_posted': str(sum((r.amount for r in live), Decimal('0.00'))),
        # Raised but not yet in anyone's balance. The run page shows this so an unposted
        # month is visibly unposted rather than looking like a month that never accrued.
        'total_awaiting_posting': str(sum((r.amount for r in awaiting), Decimal('0.00'))),
        'awaiting_posting_count': len(awaiting),
        'has_failure': any(
            r.status == ERPVoucherReference.STATUS_FAILED for r in references
        ),
        # Whether anything here can actually be re-posted, which is not the same question as
        # `has_failure`: a failed *disbursement* is retried by paying its batch again, not
        # from the voucher panel. Lets the run page offer a retry only when there is one.
        'can_retry_any': any(
            r.status == RETRYABLE_STATUS
            and r.source_type == ERPVoucherReference.SOURCE_PAYROLL_ACCRUAL
            for r in references
        ),
    }


def is_already_posted(source_type, source_id):
    """
    Whether this object already has a voucher standing in ERP.

    A cheap local check before making a network call. It is not the safety net — ERP's
    ``external_id`` is — but it keeps an ordinary retry from crossing the wire at all.

    SUBMITTED counts as standing. A payroll voucher waits at SUBMITTED until finance posts
    it, so treating only POSTED as "already there" would have every retry raise a second
    voucher for the same run — and ERP would then refuse it on the idempotency key, turning
    a no-op into an error.
    """
    return ERPVoucherReference.objects.filter(
        source_type=source_type, source_id=str(source_id),
        status__in=ERPVoucherReference.LIVE_STATUSES,
    ).exists()


# =============================================================================
# RETRYING A FAILED POSTING
# =============================================================================

# The only status a posting may be re-attempted from. Everything else either already
# occupies ERP's idempotency key or represents a deliberate decision not to have a voucher:
#
#   POSTED / SUBMITTED  a voucher stands in the ledger (SUBMITTED is raised and balanced,
#                       just awaiting a human to post it). Re-posting would be a duplicate.
#   REVERSED            posted, then deliberately undone. Getting it back is a re-approval,
#                       not a retry — the reversal released or occupied the key on purpose.
#   CANCELLED           the run was cancelled. There is nothing to post.
#
# FAILED is the only state where HRM asked ERP for a voucher and ERP produced none, so a
# second ask cannot duplicate anything.
RETRYABLE_STATUS = ERPVoucherReference.STATUS_FAILED

_REFUSAL_BY_STATUS = {
    ERPVoucherReference.STATUS_POSTED: (
        'This voucher is already posted in the ledger. There is nothing to retry.'
    ),
    ERPVoucherReference.STATUS_SUBMITTED: (
        'This voucher is already raised in ERP and is waiting for finance to post it. '
        'Retrying would ask for a second voucher for the same run.'
    ),
    ERPVoucherReference.STATUS_REVERSED: (
        'This voucher was posted and then reversed. Re-posting it is a re-approval of the '
        'run, not a retry.'
    ),
    ERPVoucherReference.STATUS_CANCELLED: (
        'This run was cancelled, so it has no voucher to post.'
    ),
    ERPVoucherReference.STATUS_MISSING: (
        'ERP does not have this voucher. Run the voucher reconciliation '
        '(manage.py reconcile_payroll_vouchers) to re-post it.'
    ),
}


def failed_references_for_payroll_run(payroll_run_id):
    """Every FAILED voucher reference belonging to one payroll run.

    Matches the same keys ``vouchers_for_payroll_run`` reads: the accrual keys on the run id
    alone, a disbursement on ``"<run>:<batch>"``.
    """
    run_id = str(payroll_run_id)
    return list(
        ERPVoucherReference.objects
        .filter(
            source_type__in=[ERPVoucherReference.SOURCE_PAYROLL_ACCRUAL,
                             ERPVoucherReference.SOURCE_PAYROLL_DISB],
            status=RETRYABLE_STATUS,
        )
        .filter(models.Q(source_id=run_id) | models.Q(source_id__startswith=f"{run_id}:"))
    )


def refusal_reason(reference):
    """Why this reference may not be retried, or None when it may.

    Returned rather than raised so the caller can report every voucher's verdict in one
    response instead of stopping at the first.
    """
    if reference is None:
        return 'There is no voucher record to retry.'
    if reference.status == RETRYABLE_STATUS:
        return None
    return _REFUSAL_BY_STATUS.get(
        reference.status,
        f'A voucher in {reference.status} status cannot be retried.',
    )
