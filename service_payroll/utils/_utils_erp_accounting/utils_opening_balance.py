"""
Bring legacy employee debt onto the ledger, once, per company.

**The imbalance this exists to fix.** A loan disbursed before this integration existed has no
disbursement voucher, so ``employee_loan_receivable`` was never debited for it. Payroll then
recovers that loan month after month and credits the same account every time. The receivable
walks steadily negative and the employee's subsidiary ledger says the company owes them money
it is in fact collecting. Nothing downstream can correct it: every recovery posting is
individually right, and it is the opening position that is missing.

Advances carry the problem twice over. Some predate the integration in the same way, and some
sit at HRM's legacy ``PAID`` status, which ``SalaryAdvance.PAID_STATUSES`` counts as paid out
but which has no ``AdvanceDisbursement`` row behind it at all — so no receivable was raised
for those however recently they were entered.

**What gets posted.** One voucher per batch of loans, and one per batch of advances:

    Dr  <control account>  [employee]   outstanding as at the cut-off
        Cr  Opening balance / suspense

dated at the cut-off. Not at the original disbursement date, and not for the amount originally
handed over: the cash left the business in a period the ledger does not cover, and whatever
was recovered before the cut-off was recovered in that same uncovered period. What has to
exist on the ledger at go-live is the balance still owed at go-live, which is exactly what
``outstanding_at`` computes.

**Choosing the cut-off.** It should be the date the ledger opened — the same date the opening
trial balance was struck. It defaults to today, which is right for a company switching on the
integration now. Set it explicitly for anything else, because a recovery that lands on the
wrong side of it is either counted twice or not at all.

Everything here is idempotent on the loan or advance id, so a run interrupted halfway can
simply be run again. Vouchers rest at SUBMITTED like every other payroll voucher: a backfill
is a set of ordinary entries finance still has to approve, not a privileged write.
"""

import logging
from decimal import Decimal

from django.db.models import Sum
from django.utils import timezone

from service_payroll.models import (
    AdvanceDisbursement, AdvanceRecovery, ERPVoucherReference, EmployeeLoan,
    LoanDisbursement, LoanRepayment, SalaryAdvance,
)
from service_payroll.utils._utils_erp_accounting.utils_erp_accounting_client import (
    ERPAccountingClient, ERPAccountingError,
)
from service_payroll.utils._utils_erp_accounting.utils_voucher_reference import (
    get_reference, record_posted_batch,
)

logger = logging.getLogger(__name__)

ZERO = Decimal('0.00')


def money(value):
    return Decimal(str(value or '0')).quantize(Decimal('0.01'))


class OpeningBalanceResult:
    """What one candidate's turn produced, for the report the command prints."""

    POSTED = 'POSTED'
    SKIPPED = 'SKIPPED'
    FAILED = 'FAILED'

    def __init__(self, kind, obj, employee_id, amount, outcome, detail='',
                 voucher_no=''):
        self.kind = kind
        self.id = obj.pk
        self.employee_id = employee_id
        self.amount = amount
        self.outcome = outcome
        self.detail = detail
        self.voucher_no = voucher_no

    def as_dict(self):
        return {
            'kind': self.kind,
            'id': str(self.id),
            'employee_id': self.employee_id,
            'amount': str(self.amount),
            'outcome': self.outcome,
            'detail': self.detail,
            'voucher_no': self.voucher_no,
        }


# =============================================================================
# SELECTION
# =============================================================================

def legacy_loans(company, as_of):
    """
    Loans whose principal is being recovered but was never debited to the ledger.

    Two shapes qualify, and the query has to allow both. A loan **backfilled** by the
    migration carries ``LoanDisbursement`` rows flagged ``is_legacy_backfill``; a loan from
    before the disbursement model existed at all carries no disbursement row whatsoever, and
    is just as unposted. What disqualifies a loan is a *real* disbursement — one posted
    through the integration — because that one raised the receivable itself.
    """
    return (
        EmployeeLoan.objects
        .filter(employee__employee_company=company)
        .filter(status__in=tuple(EmployeeLoan.APPROVED_STATUSES) + ('ACTIVE',))
        .exclude(pk__in=LoanDisbursement.objects
                 .filter(is_legacy_backfill=False,
                         status=LoanDisbursement.STATUS_POSTED)
                 .values('loan_id'))
        .select_related('employee')
        .order_by('employee__employee_id', 'pk')
    )


def legacy_advances(company, as_of):
    """
    Advances being recovered against a receivable that was never raised.

    Same rule as loans, plus HRM's legacy ``PAID`` status: ``PAID_STATUSES`` treats it as
    paid out, but nothing ever created an ``AdvanceDisbursement`` for it, so it is unposted
    by construction rather than by age.
    """
    return (
        SalaryAdvance.objects
        .filter(employee__employee_company=company)
        .filter(status__in=SalaryAdvance.PAID_STATUSES)
        .exclude(pk__in=AdvanceDisbursement.objects
                 .filter(is_legacy_backfill=False,
                         status=AdvanceDisbursement.STATUS_POSTED)
                 .values('advance_id'))
        .select_related('employee')
        .order_by('employee__employee_id', 'pk')
    )


# =============================================================================
# AMOUNTS
# =============================================================================

def loan_outstanding_at(loan, as_of):
    """
    Principal still owed on ``loan`` at the cut-off.

    ``loan_amount`` less the principal recovered on or before that date — interest is
    excluded deliberately, because interest is income the company earns as it goes, not part
    of the receivable being brought forward.

    Falls back to ``remaining_balance`` when there are no repayment rows at all. That is the
    ordinary case for a genuinely old loan whose recovery history lived in the previous
    system, and ``remaining_balance`` is what HRM itself believes is outstanding.
    """
    repayments = LoanRepayment.objects.filter(loan=loan)
    if not repayments.exists():
        return money(loan.remaining_balance)

    recovered = repayments.filter(repayment_date__lte=as_of).aggregate(
        total=Sum('principal_amount'))['total'] or ZERO
    return max(money(loan.loan_amount) - money(recovered), ZERO)


def advance_outstanding_at(advance, as_of):
    """Advance still to recover at the cut-off, on the same reasoning as loans."""
    recoveries = AdvanceRecovery.objects.filter(advance=advance)
    if not recoveries.exists():
        return money(advance.remaining_balance)

    recovered = recoveries.filter(recovery_date__lte=as_of).aggregate(
        total=Sum('amount_recovered'))['total'] or ZERO
    return max(money(advance.advance_amount) - money(recovered), ZERO)


# =============================================================================
# POSTING
# =============================================================================

class OpeningBalanceBackfill:
    """
    Post the opening balances for every legacy loan and advance in one company.

    **One voucher per kind, not per loan.** This used to send one HTTP request and raise one
    voucher for every legacy loan and every legacy advance. For a company of four hundred
    staff that was eight hundred vouchers, all SUBMITTED, all landing in the same approval
    queue, for what is a single accounting event: here is the debt we are carrying in from
    the old system. Nobody reviews eight hundred vouchers, and the ledger was no more
    accurate for having them. Now the candidates are collected, chunked, and sent as batches;
    ERP builds one voucher per batch with an employee-tagged debit line per loan, so the
    subsidiary ledger is exactly as detailed as it was before.

    Not transactional across the run, and that is still deliberate: each batch is
    independent, so one chunk refused for a missing cost center should not throw away the
    chunks that already posted. Re-running after the fix costs nothing — ERP skips every
    member already covered by a standing voucher.

    ``chunk_size`` bounds one request and one voucher. Five hundred keeps a voucher readable
    and a request well inside ERP's 45-second write timeout; a company large enough to need
    more gets several vouchers, which is a far cry from one per employee.
    """

    #: What ``kind`` may ask for. 'both' is the ordinary rollout; the single-kind values
    #: exist because loans and advances are usually configured — and go wrong — separately.
    KINDS = ('loan', 'advance', 'both')

    DEFAULT_CHUNK_SIZE = 500

    def __init__(self, company, as_of=None, client=None, dry_run=False, kind='both',
                 chunk_size=None):
        if kind not in self.KINDS:
            raise ValueError(f"kind must be one of {self.KINDS}, got {kind!r}.")
        self.company = company
        self.as_of = as_of or timezone.localdate()
        self.client = client or ERPAccountingClient()
        self.dry_run = dry_run
        self.kind = kind
        self.chunk_size = int(chunk_size or self.DEFAULT_CHUNK_SIZE)
        if self.chunk_size < 1:
            raise ValueError(f"chunk_size must be at least 1, got {self.chunk_size!r}.")

    # ------------------------------------------------------------------ public

    def run(self):
        """Returns a list of :class:`OpeningBalanceResult`, in the order attempted."""
        results = []
        if self.kind in ('loan', 'both'):
            results.extend(self._settle_kind(
                kind='loan',
                candidates=legacy_loans(self.company, self.as_of),
                source_type=ERPVoucherReference.SOURCE_EMP_LOAN_OPENING,
                outstanding=lambda loan: loan_outstanding_at(loan, self.as_of),
                id_key='loan_id',
                poster=self.client.post_loan_opening_balance_batch,
                # Neither model carries a human document number, so each item's reference is
                # built from the kind, the id and the date the debt was taken on. That is
                # what someone matching a ledger line back to a loan actually has to hand.
                reference=lambda loan: f'LOAN-{loan.pk} ({loan.loan_date})',
            ))
        if self.kind in ('advance', 'both'):
            results.extend(self._settle_kind(
                kind='advance',
                candidates=legacy_advances(self.company, self.as_of),
                source_type=ERPVoucherReference.SOURCE_EMP_ADV_OPENING,
                outstanding=lambda adv: advance_outstanding_at(adv, self.as_of),
                id_key='advance_id',
                poster=self.client.post_advance_opening_balance_batch,
                reference=lambda adv: f'ADV-{adv.pk} ({adv.advance_date})',
            ))
        return results

    # ---------------------------------------------------------------- internal

    def _settle_kind(self, *, kind, candidates, source_type, outstanding, id_key, poster,
                     reference):
        """
        Screen one kind's candidates, then post what is left in chunks.

        Screening happens here rather than in ERP because the two reasons to skip are HRM's
        own knowledge: nothing outstanding at the cut-off, and a reference row that already
        names a live voucher. ERP re-checks the second independently — it has to, since HRM
        is not the only thing that could have posted — but doing it here first keeps the
        request to what actually needs posting.
        """
        results = []
        pending = []

        for obj in candidates:
            employee_id = obj.employee.employee_id
            amount = outstanding(obj)

            if amount <= ZERO:
                results.append(OpeningBalanceResult(
                    kind, obj, employee_id, amount, OpeningBalanceResult.SKIPPED,
                    'Nothing outstanding at the cut-off date.',
                ))
                continue

            existing = get_reference(source_type, obj.pk)
            if existing and existing.status in ERPVoucherReference.LIVE_STATUSES:
                results.append(OpeningBalanceResult(
                    kind, obj, employee_id, amount, OpeningBalanceResult.SKIPPED,
                    f'Already brought forward on voucher {existing.voucher_no}.',
                    voucher_no=existing.voucher_no,
                ))
                continue

            if self.dry_run:
                results.append(OpeningBalanceResult(
                    kind, obj, employee_id, amount, OpeningBalanceResult.POSTED,
                    'Would post (dry run).',
                ))
                continue

            pending.append((obj, employee_id, amount))

        for start in range(0, len(pending), self.chunk_size):
            results.extend(self._post_chunk(
                kind=kind, chunk=pending[start:start + self.chunk_size],
                source_type=source_type, id_key=id_key, poster=poster,
                reference=reference,
            ))

        return results

    def _post_chunk(self, *, kind, chunk, source_type, id_key, poster, reference):
        """Send one chunk as a single voucher and turn ERP's answer into result rows."""
        payload = {
            'company_reference_id': str(self.company.pk),
            'as_of_date': self.as_of.isoformat(),
            'reference': f"{kind.upper()}-OPENING {self.as_of.isoformat()}",
            'items': [
                {
                    id_key: str(obj.pk),
                    'employee_id': employee_id,
                    'amount': str(amount),
                    'reference': reference(obj),
                }
                for obj, employee_id, amount in chunk
            ],
        }

        try:
            response = poster(payload)
        except ERPAccountingError as e:
            # Reported, not raised. One misconfigured chunk should not stop the backfill for
            # the rest — and the message ERP wrote names the thing to go and fix. The whole
            # chunk fails together because the voucher does: it is one entry, and an entry is
            # either written or it is not.
            logger.warning(
                "Opening balance batch of %s %s(s) refused: %s", len(chunk), kind, e,
            )
            return [
                OpeningBalanceResult(
                    kind, obj, employee_id, amount, OpeningBalanceResult.FAILED, str(e),
                )
                for obj, employee_id, amount in chunk
            ]

        record_posted_batch(
            source_type=source_type, response=response, company=self.company,
        )

        voucher_no = response.get('voucher_no') or ''
        voucher_status = response.get('status') or ''
        # ERP reports each member's fate, because it drops any that a voucher elsewhere
        # already covers. Absent (an older ERP), everything in the chunk landed.
        outcomes = {
            str(item.get('id')): item for item in (response.get('items') or [])
        }
        rows = []
        for obj, employee_id, amount in chunk:
            item = outcomes.get(str(obj.pk))
            if item is not None and item.get('outcome') != 'POSTED':
                rows.append(OpeningBalanceResult(
                    kind, obj, employee_id, amount, OpeningBalanceResult.SKIPPED,
                    item.get('detail') or 'Skipped by ERP.',
                ))
                continue
            rows.append(OpeningBalanceResult(
                kind, obj, employee_id, amount, OpeningBalanceResult.POSTED,
                f"Voucher {voucher_no} ({voucher_status}).",
                voucher_no=voucher_no,
            ))
        return rows


def summarise(results):
    """``{'posted': n, 'skipped': n, 'failed': n, 'amount': Decimal}`` over a run."""
    posted = [r for r in results if r.outcome == OpeningBalanceResult.POSTED]
    return {
        'candidates': len(results),
        'posted': len(posted),
        'skipped': sum(1 for r in results if r.outcome == OpeningBalanceResult.SKIPPED),
        'failed': sum(1 for r in results if r.outcome == OpeningBalanceResult.FAILED),
        'amount': sum((r.amount for r in posted), ZERO),
    }
