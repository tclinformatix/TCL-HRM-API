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

**What gets posted.** One voucher per loan or advance:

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
    get_reference, record_posted,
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
    Post the opening-balance voucher for every legacy loan and advance in one company.

    Not transactional across the whole run, and that is deliberate: each voucher is
    independent, so one employee missing a cost center should not throw away the fifty that
    posted before it. The idempotency key makes re-running after a fix cost nothing.
    """

    #: What ``kind`` may ask for. 'both' is the ordinary rollout; the single-kind values
    #: exist because loans and advances are usually configured — and go wrong — separately.
    KINDS = ('loan', 'advance', 'both')

    def __init__(self, company, as_of=None, client=None, dry_run=False, kind='both'):
        if kind not in self.KINDS:
            raise ValueError(f"kind must be one of {self.KINDS}, got {kind!r}.")
        self.company = company
        self.as_of = as_of or timezone.localdate()
        self.client = client or ERPAccountingClient()
        self.dry_run = dry_run
        self.kind = kind

    # ------------------------------------------------------------------ public

    def run(self):
        """Returns a list of :class:`OpeningBalanceResult`, in the order attempted."""
        results = []
        for loan in (legacy_loans(self.company, self.as_of)
                     if self.kind in ('loan', 'both') else ()):
            results.append(self._settle(
                kind='loan',
                obj=loan,
                source_type=ERPVoucherReference.SOURCE_EMP_LOAN_OPENING,
                amount=loan_outstanding_at(loan, self.as_of),
                id_key='loan_id',
                poster=self.client.post_loan_opening_balance,
                # Neither model carries a human document number, so the voucher's reference
                # is built from the kind, the id and the date the debt was taken on. That is
                # what someone matching a ledger line back to a loan actually has to hand.
                reference=f'LOAN-{loan.pk} ({loan.loan_date})',
            ))
        for advance in (legacy_advances(self.company, self.as_of)
                        if self.kind in ('advance', 'both') else ()):
            results.append(self._settle(
                kind='advance',
                obj=advance,
                source_type=ERPVoucherReference.SOURCE_EMP_ADV_OPENING,
                amount=advance_outstanding_at(advance, self.as_of),
                id_key='advance_id',
                poster=self.client.post_advance_opening_balance,
                reference=f'ADV-{advance.pk} ({advance.advance_date})',
            ))
        return results

    # ---------------------------------------------------------------- internal

    def _settle(self, *, kind, obj, source_type, amount, id_key, poster, reference):
        employee_id = obj.employee.employee_id

        if amount <= ZERO:
            return OpeningBalanceResult(
                kind, obj, employee_id, amount, OpeningBalanceResult.SKIPPED,
                'Nothing outstanding at the cut-off date.',
            )

        existing = get_reference(source_type, obj.pk)
        if existing and existing.status in ERPVoucherReference.LIVE_STATUSES:
            return OpeningBalanceResult(
                kind, obj, employee_id, amount, OpeningBalanceResult.SKIPPED,
                f'Already brought forward on voucher {existing.voucher_no}.',
                voucher_no=existing.voucher_no,
            )

        if self.dry_run:
            return OpeningBalanceResult(
                kind, obj, employee_id, amount, OpeningBalanceResult.POSTED,
                'Would post (dry run).',
            )

        payload = {
            'company_reference_id': str(self.company.pk),
            id_key: str(obj.pk),
            'employee_id': employee_id,
            'amount': str(amount),
            'as_of_date': self.as_of.isoformat(),
            'reference': reference or str(obj.pk),
        }
        try:
            response = poster(payload)
        except ERPAccountingError as e:
            # Reported, not raised. One unconfigured employee should not stop the backfill
            # for everybody else — and the message ERP wrote names the thing to go and fix.
            logger.warning("Opening balance for %s %s refused: %s", kind, obj.pk, e)
            return OpeningBalanceResult(
                kind, obj, employee_id, amount, OpeningBalanceResult.FAILED, str(e),
            )

        record_posted(
            source_type=source_type, source_id=obj.pk,
            response=response, company=self.company,
        )
        return OpeningBalanceResult(
            kind, obj, employee_id, amount, OpeningBalanceResult.POSTED,
            f"Voucher {response.get('voucher_no') or ''} ({response.get('status') or ''}).",
            voucher_no=response.get('voucher_no') or '',
        )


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
