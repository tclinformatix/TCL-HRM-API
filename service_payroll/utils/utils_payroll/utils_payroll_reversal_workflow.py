"""
Undo everything an approved payroll run did — in HRM as well as in the ledger.

Cancelling an approved run used to reverse its vouchers and stop there. Everything
``PayrollApprovalUtil._process_financial_updates`` had written at approval stayed written:
loan balances stayed decremented, ``LoanRepayment`` rows stayed, loans that had reached zero
stayed COMPLETED, overtime and bonus stayed PAID, mess fooding stayed COLLECTED, and the
arrears the run had collected off an earlier period's row stayed collected.

The result was two services disagreeing about the same money. ERP said the loan had never
been repaid this month, because the accrual crediting the receivable had been reversed. HRM
said it had, because the loan's own balance still carried the deduction. Nobody was told;
the next month simply recovered from a smaller outstanding, and the difference lived on in
the sub-ledger forever.

This module is the exact inverse of ``_process_financial_updates``, and is written next to
it deliberately: the two must be read together, and a change to one that is not mirrored in
the other reintroduces the same class of drift.

**Order matters, and it is vouchers first.** Reversing the ledger is the step that can fail
— it crosses the network — and it is the one whose failure must abandon the whole operation.
Unwinding HRM state first and then failing to reverse ERP would leave the mirror image of
the bug this fixes.
"""

import logging
from service_payroll.utils.utils_payroll.utils_payroll_attendance_lock import unlock_attendance_for_run
from service_payroll.utils.utils_payroll import run_summary
from decimal import Decimal

from django.db import transaction

from service_payroll import payroll_sync

from mess_fooding.models import MessFoodingHeader, MessFoodingPayrollCollection
from mess_fooding.util.mess_fooding_payroll_collection_util import clear_collections
from service_payroll.utils.utils_payroll.deductions import mess_fooding
from service_payroll.models import (
    AdvanceRecovery,
    BankAdvice,
    BonusRecord,
    EmployeeLoan,
    LoanRepayment,
    OvertimeRecord,
    PayrollLineItem,
    PayrollRecord,
    PayrollRecordSystemGenerated,
    SalaryAdvance,
)
from service_payroll.utils._utils_loan.settlement.closing import reopen_for_reversed_loans
from service_payroll.utils._utils_loan.utils_loan_schedule import unsettle_installment
from service_payroll.utils._utils_erp_accounting.utils_payroll_reversal import (
    reverse_payroll_run_vouchers,
)

logger = logging.getLogger(__name__)

ZERO = Decimal('0.00')


def _month_tag(payroll_run, kind):
    """
    The composed ``line_item_type`` the payroll engine writes, e.g. ``MONTHLY-LOAN-July-2026``.

    Built from the same expression as ``_process_financial_updates`` and
    ``utils_payroll_accounting._month_tag``. Three copies of this string already exist; a
    fourth that disagreed would silently unwind nothing, so it is spelled the same way here
    on purpose.
    """
    return (
        f"MONTHLY-{kind}-"
        f"{payroll_run.pay_period.start_date.strftime('%B')}-"
        f"{payroll_run.pay_period.end_date.year}"
    )


class PayrollReversalUtils:
    """Reverse an approved or paid payroll run, in both services, in one transaction."""

    def __init__(self, request=None):
        self.request = request

    @payroll_sync.suppress_tracking
    @transaction.atomic
    def reverse_run(self, payroll_run, *, reason=None, reversal_date=None,
                    release_key=False, set_status='CANCELLED'):
        """
        Reverse ``payroll_run`` completely.

        Returns a summary of what was undone, which the caller surfaces to the user —
        including anything ERP could not unwind on its own, such as a cheque already
        presented to a bank.

        ``release_key`` frees ERP's idempotency keys so a corrected run can post again. Off
        by default: after a plain cancellation the keys should stay occupied so a stray
        retry finds the reversed voucher rather than posting a fresh one.

        ``set_status=None`` leaves the run's status alone, for the caller that only wants
        the ledger and the balances unwound.
        """
        reason = reason or f"Payroll run {payroll_run.pk} reversed"

        # 1. The ledger first — the step that can fail, and whose failure must abandon
        #    everything below. See the module docstring.
        voucher_outcomes = reverse_payroll_run_vouchers(
            payroll_run, reason=reason, reversal_date=reversal_date,
            release_key=release_key,
        )

        # 2. Then HRM's own state, in the reverse order approval wrote it.
        loans = self._reverse_loan_repayments(payroll_run)
        advances = self._reverse_advance_recoveries(payroll_run)
        arrears = self._reverse_arrears_recovery(
            payroll_run,
            back_to_pending=set_status in ('DRAFT', 'CALCULATED', 'FINALIZED'),
        )
        overtime, bonuses = self._reverse_overtime_bonus(payroll_run)
        mess_headers = self._reverse_mess_fooding(payroll_run)
        payments = self._reverse_payments(payroll_run)

        if set_status and set_status not in ('APPROVED', 'PAID'):
            unlock_attendance_for_run(payroll_run)

        if set_status:
            payroll_run.status = set_status
            update_fields = ['status']
            if set_status not in ('APPROVED', 'PAID'):
                # No longer approved, so no approval date — a re-approval stamps a new one.
                payroll_run.approved_at = None
                payroll_run.approved_by = None
                update_fields += ['approved_at', 'approved_by']
                # The frozen bank/cash split belonged to that approval; the next one takes
                # its own.
                run_summary.clear_payment_snapshot(payroll_run)
            payroll_run.save(update_fields=update_fields)

        summary = {
            'payroll_run_id': payroll_run.pk,
            'status': payroll_run.status,
            'vouchers': voucher_outcomes,
            'loans_restored': loans,
            'advances_restored': advances,
            'arrears_restored': arrears,
            'overtime_records_reverted': overtime,
            'bonus_records_reverted': bonuses,
            'mess_fooding_headers_reverted': mess_headers,
            'payments_reverted': payments,
            # Anything ERP handled but a person still has to act on — a cheque already in
            # someone's hands cannot be un-issued from here.
            'needs_attention': [
                note
                for outcome in voucher_outcomes
                for note in (outcome.get('needs_attention') or [])
            ],
        }
        logger.info("Reversed payroll run %s: %s", payroll_run.pk, summary)
        return summary

    # ------------------------------------------------------------------ loans

    def _reverse_loan_repayments(self, payroll_run):
        """
        Give back every principal and interest amount this run took off a loan.

        Driven by the ``LoanRepayment`` rows rather than by re-reading the line items:
        those rows are what ``settle_installment`` actually decided at approval, including
        the principal/interest split, and recomputing the split now could land differently
        if the schedule has since been touched. Undo what was done, not what would be done.
        """
        # Locked before the balances are read, for the same reason approval locks them: the
        # employee may be paying the loan off directly at this moment.
        list(EmployeeLoan.objects.select_for_update(of=('self',)).filter(
            repayments__payroll_record__payroll_run=payroll_run).order_by('pk'))
        repayments = list(
            LoanRepayment.objects
            .filter(payroll_record__payroll_run=payroll_run)
            .select_related('loan__employee__employee_company', 'pay_period')
        )
        if not repayments:
            return 0

        loans = {}
        for repayment in repayments:
            loan = loans.setdefault(repayment.loan_id, repayment.loan)
            principal = Decimal(repayment.principal_amount or ZERO)
            interest = Decimal(repayment.interest_amount or ZERO)

            loan.remaining_balance = Decimal(loan.remaining_balance or ZERO) + principal
            loan.total_paid = max(ZERO, Decimal(loan.total_paid or ZERO) - principal)
            loan.interest_outstanding = (
                Decimal(loan.interest_outstanding or ZERO) + interest
            )
            unsettle_installment(loan, repayment.amount_paid, repayment.pay_period)

        reopened = []
        for loan in loans.values():
            # A loan that had been closed by this run is open again. ACTIVE rather than
            # APPROVED: the money was paid out and has not been given back, so it is a live
            # loan being repaid, not one still waiting to be disbursed.
            if loan.status == 'COMPLETED' and loan.remaining_balance > ZERO:
                loan.status = 'ACTIVE'
                reopened.append(loan.pk)

        EmployeeLoan.objects.bulk_update(
            loans.values(),
            ['remaining_balance', 'total_paid', 'interest_outstanding', 'status'],
        )
        reopen_for_reversed_loans(reopened)
        LoanRepayment.objects.filter(
            pk__in=[r.pk for r in repayments]
        ).delete()
        return len(loans)

    # -------------------------------------------------------------- advances

    def _reverse_advance_recoveries(self, payroll_run):
        """Give back every amount this run recovered against a salary advance."""
        recoveries = list(
            AdvanceRecovery.objects
            .filter(payroll_record__payroll_run=payroll_run)
            .select_related('advance')
        )
        if not recoveries:
            return 0

        advances = {}
        for recovery in recoveries:
            advance = advances.setdefault(recovery.advance_id, recovery.advance)
            amount = Decimal(recovery.amount_recovered or ZERO)
            advance.remaining_balance = Decimal(advance.remaining_balance or ZERO) + amount
            advance.total_recovered = max(
                ZERO, Decimal(advance.total_recovered or ZERO) - amount
            )

        for advance in advances.values():
            # Fully recovered before, outstanding again now. DISBURSED for the same reason
            # a loan goes back to ACTIVE: the money is still out there.
            if advance.status == 'RECOVERED' and advance.remaining_balance > ZERO:
                advance.status = 'DISBURSED'

        SalaryAdvance.objects.bulk_update(
            advances.values(), ['remaining_balance', 'total_recovered', 'status'],
        )
        AdvanceRecovery.objects.filter(
            pk__in=[r.pk for r in recoveries]
        ).delete()
        return len(advances)

    # --------------------------------------------------------------- arrears

    def _reverse_arrears_recovery(self, payroll_run, back_to_pending=False):
        """
        Give back every arrear this run collected off an *earlier* run's row.

        The two reversals above restore a loan or advance balance, because approval had
        decremented it. This restores the other ledger the same money sits in: the
        ``OutstandingDeductions`` row a previous period raised, which calculation reaches
        into and draws down in place.

        Without this, cancelling a run left the arrears drawn down while the deduction that
        paid them had been reversed in ERP and the balance behind them handed back here. For
        an arrear attributed to an advance the damage was partly self-correcting — the
        restored ``remaining_balance`` gets re-billed as a fresh installment next month. For
        an arrear with **no** source it was not correctable at all: mess fooding and tax
        arrears are their own ledger, so 30,000 of carried-forward mess fooding simply
        stopped being owed by anyone, with no voucher and no payment behind it.

        Restoring both halves is what puts the employee back where they were before the
        approval: the shortfall sitting on the advance *and* in arrears, which is precisely
        the state ``live_arrears_by_source`` exists to read so the next run bills it once.

        Safe to run twice — it is driven by ``payment_history`` entries stamped with this
        run's id and removes them as it goes, so a second pass finds nothing to give back.

        **The run's own rows are left alone**, deliberately. They were written by
        *calculation*, not by approval, and this method is the inverse of approval. A
        rejected run goes back to CALCULATED and is expected to be recalculated, which
        deletes its records and cascades those rows away; a cancelled run keeps them as
        history, and ``arrears_rows`` already refuses to collect from a CANCELLED run.

        ``back_to_pending`` is for a run going back to CALCULATED with its records intact:
        the money returns to the stored balance, but the run's collection stays recorded as
        pending, so re-approving it settles the arrears again instead of leaving them owed
        against a record that already collected them.
        """
        from service_payroll.utils.utils_payroll.calculation import (
            outstanding as outstanding_recovery,
        )

        employees = list(payroll_run.employees.all())
        if not employees:
            return 0

        return outstanding_recovery.reverse_consumption(
            payroll_run, employees=employees, back_to_pending=back_to_pending,
        )

    # ------------------------------------------------------- overtime / bonus

    def _reverse_overtime_bonus(self, payroll_run):
        """
        Put overtime and bonus records back to APPROVED from PAID.

        The mirror of ``_update_overtime_bonus_status``. Without it, reversing a run leaves
        the overtime it paid marked PAID, so the corrected run excludes it and the employee
        is never paid for it at all — a silent loss of someone's money, which is why this is
        not merely tidiness.

        Only records this run actually touched, found the same way approval found them.
        """
        reverted = {}
        for kind, model, field in (
            ('OVERTIME', OvertimeRecord, 'overtime_record'),
            ('BONUS', BonusRecord, 'bonus_record'),
        ):
            items = (
                PayrollLineItem.objects
                .filter(
                    payroll_record__payroll_run=payroll_run,
                    line_item_type=_month_tag(payroll_run, kind),
                    **{f'{field}__isnull': False},
                )
                .select_related(field)
            )
            records = [
                getattr(item, field) for item in items if getattr(item, field, None)
            ]
            records = [r for r in records if r.status == 'PAID']
            for record in records:
                record.status = 'APPROVED'
            if records:
                model.objects.bulk_update(records, ['status'])
            reverted[kind] = len(records)

        return reverted.get('OVERTIME', 0), reverted.get('BONUS', 0)

    # ---------------------------------------------------------- mess fooding

    def _reverse_mess_fooding(self, payroll_run):
        """
        Drop this run's collection rows, and put back to FINALIZED the headers no other run
        still collects.

        Matched exactly as approval matched them — the same ``headers_charged_by_run`` — so
        a header belonging only to a different run in the same period is left alone. A header
        can be collected by several runs (one sheet feeds employees from several sites), so
        one that another approved run also collected stays COLLECTED: reversing this run
        does not un-collect that run's share.
        """
        header_ids = mess_fooding.headers_charged_by_run(payroll_run, statuses=('COLLECTED',))
        if not header_ids:
            return 0
        # Drop the collection rows with them. The accrual voucher has been reversed, so a row
        # still saying payroll collected this money would be the last place in the system
        # claiming it did — and it is the one the mess fooding pages read.
        clear_collections(payroll_run, header_ids)
        still_collected = set(
            MessFoodingPayrollCollection.objects
            .filter(mess_fooding_header_id__in=header_ids)
            .exclude(payroll_run=payroll_run)
            .values_list('mess_fooding_header_id', flat=True)
        )
        reverted = header_ids - still_collected
        MessFoodingHeader.objects.filter(pk__in=reverted).update(status='FINALIZED')
        return len(reverted)

    # -------------------------------------------------------------- payments

    def _reverse_payments(self, payroll_run):
        """
        Un-pay the records this run had already disbursed.

        The inverse of ``PayrollUtils.mark_as_paid``, and the reason it belongs here rather
        than only in the ledger step: the disbursement voucher has just been reversed, so a
        record still saying "paid by cheque, batch a1b2c3" points at a voucher that no longer
        moves any money. Left alone it is worse than untidy — ``mark_as_paid`` skips records
        where ``is_paid`` is true, so a corrected run could never pay these people again.

        Also clears the recorded method and funding account. They describe a payment that has
        been reversed; keeping them would have the disbursement report show salary leaving a
        bank account it went back into.

        A record paid only in part is not ``is_paid`` but has been paid all the same, so it
        is reached through ``amount_paid``; its ledger rows are marked REVERSED rather than
        deleted — they record money that moved and then came back.
        """
        from django.db.models import Q

        from service_payroll.utils.utils_payroll.utils_payroll_disbursement import (
            PayrollDisbursementUtils,
        )

        records = PayrollRecord.objects.filter(
            Q(is_paid=True) | Q(amount_paid__gt=0), payroll_run=payroll_run)
        count = records.count()
        if count:
            cleared = dict(is_paid=False, amount_paid=ZERO, payment_date=None, payment_method='',
                           paid_from_account_id='', disbursement_batch_seq='')
            records.update(**cleared)
            # The parallel system-generated copy carries is_paid/payment_date too, and a
            # divergence between the two is exactly the kind of thing that surfaces months
            # later as a report nobody can reconcile.
            PayrollRecordSystemGenerated.objects.filter(
                payroll_run=payroll_run, is_paid=True,
            ).update(is_paid=False, payment_date=None)
            self._reopen_bank_advices(payroll_run)
        # The ledger rows, and the hooks that follow them, *after* the records are unpaid:
        # an emergency record decides whether it is still resolved by reading whether the
        # salary is paid. Run first, a fully paid record stayed RESOLVED until its page was
        # next opened.
        PayrollDisbursementUtils.reverse_payments(payroll_run)
        return count

    @staticmethod
    def _reopen_bank_advices(payroll_run):
        """Roll an advice back to Issued, not to Draft.

        The bank still holds the letter — reversing a payroll run in HRM does not
        un-send it. Draft would say the opposite, and would let somebody edit figures
        the branch is working from. Issued is the honest state: sent, not settled.
        """
        (BankAdvice.objects
         .filter(payroll_run=payroll_run, status=BankAdvice.STATUS_DISBURSED)
         .update(status=BankAdvice.STATUS_ISSUED, disbursement_batch_seq=''))
