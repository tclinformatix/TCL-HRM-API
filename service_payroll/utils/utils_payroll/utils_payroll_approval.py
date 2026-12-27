import logging

from notification.utils.service import notification_service
from service_payroll.models import (PayrollSignatoryApprovalLayer,
                                    LoanRepayment,EmployeeLoan,SalaryAdvance,
                                    PayrollLineItem,OvertimeRecord,BonusRecord,
                                    AdvanceRecovery)
from mess_fooding.models import MessFoodingHeader
from mess_fooding.util.mess_fooding_payroll_collection_util import record_collections
from service_payroll.utils.utils_payroll.deductions import mess_fooding
from service_payroll.utils.utils_payroll.calculation import outstanding as outstanding_recovery
from service_payroll import payroll_sync
from service_payroll.utils._utils_loan.settlement.closing import close_for_completed_loans
from service_payroll.utils._utils_loan.utils_loan_schedule import settle_installment
from decimal import Decimal
from django.db import transaction
from django.utils import timezone

logger = logging.getLogger(__name__)


class PayrollApprovalUtil:

    @payroll_sync.suppress_tracking
    @transaction.atomic
    def _process_financial_updates(self, payroll_run):
        """Handle loan, advance, overtime and bonus updates after final approval.

        Idempotent per (payroll record, loan/advance). Everything here is a *relative*
        change — balances are decremented, recovery rows appended — so running it twice for
        the same run does not overwrite the first result, it doubles it. That is not
        hypothetical: a rejection used to flip an APPROVED run back to CALCULATED without
        reversing, and the re-approval landed a second full set of writes on top of the
        first. One run went through four such cycles, leaving every advance recorded as four
        times recovered, loans wrongly COMPLETED, and the accrual voucher refusing to post.

        The reject path now reverses properly (see
        ``PayrollSignatoryHandler.on_rejected``), which is the real fix. This guard is the
        second line: whatever route reaches approval, a deduction that already has its
        recovery row is skipped rather than counted again. Reversal deletes those rows, so
        a legitimately reversed-and-reapproved run still writes its recoveries in full.
        """
        already_repaid = set(
            LoanRepayment.objects
            .filter(payroll_record__payroll_run=payroll_run, payroll_record__isnull=False)
            .values_list('payroll_record_id', 'loan_id')
        )
        already_recovered = set(
            AdvanceRecovery.objects
            .filter(payroll_record__payroll_run=payroll_run, payroll_record__isnull=False)
            .values_list('payroll_record_id', 'advance_id')
        )
        if already_repaid or already_recovered:
            logger.warning(
                "Payroll run %s already carries %d loan repayment(s) and %d advance "
                "recovery/recoveries; those deductions will not be applied again.",
                payroll_run.pk, len(already_repaid), len(already_recovered),
            )

        # One instance per balance, shared across every line item that settles it.
        #
        # A record can now carry two collections against the same advance — this month's
        # installment and an arrear from an earlier month — and `bulk_update` writes whole
        # objects, so two separately-fetched instances of one advance would each hold only
        # their own decrement and the last one written would silently discard the other.
        # Keying by pk means both decrements land on the same object.
        #
        # Loans are read under a lock: an employee may be paying one off directly
        # (`_utils_loan.settlement`) at this moment, and a balance read before that payment
        # committed would overwrite it.
        locked_loans = {
            loan.pk: loan for loan in
            EmployeeLoan.objects.select_for_update(of=('self',))
            .select_related('employee__employee_company', 'loan_type')
            .filter(pk__in=PayrollLineItem.objects.filter(
                payroll_record__payroll_run=payroll_run, loan__isnull=False).values('loan'))
            .order_by('pk')
        }
        loan_updates = {}
        advance_updates = {}
        repayment_records = []
        advance_recovery_records = []

        # Arrears collected this run against an advance or a loan settle that balance too.
        #
        # A shortfall carried into arrears never left `remaining_balance` — the balance only
        # moves here, and only for a deduction that was actually collected. So money the
        # employee paid against an *earlier* month's shortfall used to settle nothing: the
        # advance stayed open for its full amount and the next run billed it again. These
        # items carry the same `advance`/`loan` FK the current-month ones do (see
        # `calculation.outstanding.consume`), so they settle through exactly the same code
        # below.
        #
        # The `already_recovered` guard is keyed on (payroll record, advance) and so treats
        # both kinds as one: a run whose recoveries are already written is skipped whole,
        # which is what it is for. It cannot distinguish the two within a single approval,
        # and does not need to — it is only consulted for work a *previous* approval did.
        outstanding_line_item_type = (
            f'MONTHLY-OUTSTANDING-DEDUCTIONS-FROM-PREVIOUS-PAYROLLS-FOR-'
            f'{payroll_run.pay_period.start_date.strftime("%B")}-'
            f'{payroll_run.pay_period.end_date.year}'
        )
        loan_line_item_type = (
            f'MONTHLY-LOAN-{payroll_run.pay_period.start_date.strftime("%B")}-'
            f'{payroll_run.pay_period.end_date.year}'
        )
        advance_line_item_type = (
            f'MONTHLY-ADVANCE-{payroll_run.pay_period.start_date.strftime("%B")}-'
            f'{payroll_run.pay_period.end_date.year}'
        )

        # A loan deduction with no `loan` cannot be settled: the money leaves net salary but no
        # repayment is written and no balance moves. Nothing below can recover from that, so
        # at least make it loud instead of skipping it silently.
        unlinked_loan_items = list(
            PayrollLineItem.objects
            .filter(
                payroll_record__payroll_run=payroll_run,
                line_item_type=loan_line_item_type,
                loan__isnull=True,
                amount__gt=0,
            )
            .values_list('pk', 'payroll_record__employee_id', 'amount')
        )
        if unlinked_loan_items:
            logger.error(
                "Payroll run %s has %d loan deduction(s) with no loan attached; no repayment "
                "will be recorded for them: %s",
                payroll_run.pk, len(unlinked_loan_items), unlinked_loan_items,
            )

        for record in payroll_run.payroll_records.all():
            # Process loan deductions
            loan_line_items = record.line_items.filter(
                line_item_type__in=[loan_line_item_type, outstanding_line_item_type],
                loan__isnull=False,
            )
            for item in loan_line_items:
                if item.loan_id:
                    if (record.pk, item.loan_id) in already_repaid:
                        continue
                    loan = loan_updates.setdefault(item.loan_id, locked_loans[item.loan_id])

                    # Split the deduction into principal and interest. With interest off,
                    # settle_installment returns (amount, 0) and everything below behaves
                    # exactly as it did when interest_amount was hardcoded to zero.
                    principal, interest = settle_installment(
                        loan, item.amount, payroll_run.pay_period,
                    )

                    # Principal only: remaining_balance and total_paid mean principal
                    # everywhere else in the codebase, and charging interest against them
                    # would understate what the employee still owes.
                    loan.remaining_balance -= principal
                    loan.total_paid += principal
                    loan.interest_outstanding = max(
                        Decimal('0.00'),
                        (loan.interest_outstanding or Decimal('0.00')) - interest,
                    )

                    if loan.remaining_balance <= 0:
                        loan.remaining_balance = 0
                        loan.status = 'COMPLETED'

                    repayment_records.append(LoanRepayment(
                        loan=loan,
                        pay_period=payroll_run.pay_period,
                        repayment_date=payroll_run.pay_period.payment_date,
                        amount_paid=item.amount,
                        principal_amount=principal,
                        interest_amount=interest,
                        payroll_record = record,
                        source=LoanRepayment.SOURCE_PAYROLL,
                    ))

            # Process advance deductions — this month's installments and any arrears from an
            # earlier month, both of which draw down the same balance.
            advance_line_items = record.line_items.filter(
                line_item_type__in=[advance_line_item_type, outstanding_line_item_type],
                advance__isnull=False,
            )
            for item in advance_line_items:
                if item.advance_id:
                    if (record.pk, item.advance_id) in already_recovered:
                        continue
                    advance = advance_updates.setdefault(item.advance_id, item.advance)

                    advance.remaining_balance -= item.amount
                    advance.total_recovered += item.amount

                    if advance.remaining_balance <= 0:
                        advance.remaining_balance = 0
                        # Part-paid: what was paid is back, but more is still to come.
                        if advance.status != 'PARTIALLY_DISBURSED':
                            advance.status = 'RECOVERED'

                    advance_recovery_records.append(AdvanceRecovery(
                        advance=advance,
                        pay_period=payroll_run.pay_period,
                        payroll_record=record,
                        recovery_date=payroll_run.pay_period.payment_date,
                        amount_recovered=item.amount
                    ))

        # Bulk updates
        if loan_updates:
            EmployeeLoan.objects.bulk_update(loan_updates.values(), [
                'remaining_balance', 'total_paid', 'interest_outstanding', 'status'])
            close_for_completed_loans(
                [loan.pk for loan in loan_updates.values() if loan.status == 'COMPLETED'])

        if advance_updates:
            SalaryAdvance.objects.bulk_update(advance_updates.values(), ['remaining_balance', 'total_recovered', 'status'])

        if advance_recovery_records:
            AdvanceRecovery.objects.bulk_create(advance_recovery_records)
        
        if repayment_records:
            LoanRepayment.objects.bulk_create(repayment_records)

        # Arrears this run collected off earlier months' rows. Calculation only recorded them
        # as pending; this is what takes them off the stored balance.
        outstanding_recovery.settle_consumption(payroll_run)

        # Update overtime and bonus records
        self._update_overtime_bonus_status(payroll_run)

        # Mark mess fooding headers as COLLECTED — but only those this run actually charged.
        #
        # This used to sweep every FINALIZED header at the run's locations. A pay period can
        # hold several runs, so approving the first one marked headers collected for
        # employees who were in the *second* run and had not been charged yet; that run then
        # calculated no mess fooding at all. Restricting it to headers carrying a debited row
        # for an employee in this run keeps the other runs' headers alone.
        #
        # Not limited to the run's locations, because the calculation is not: an employee is
        # charged for a sheet at whichever site fed them. That also means one sheet can be
        # charged by several runs — the Ashulia sheet by the Ashulia run and by the Head
        # Office run for a Head Office employee who ate there. So a header another run has
        # already marked COLLECTED still gets this run's collection row; only the status flip
        # is limited to the ones still FINALIZED.
        #
        # (The calculation side also accepts COLLECTED, so a recalculation after approval
        # still finds the charge — see deductions.mess_fooding.CHARGEABLE_HEADER_STATUSES.)
        collected_header_ids = mess_fooding.headers_charged_by_run(payroll_run)
        if collected_header_ids:
            MessFoodingHeader.objects.filter(
                pk__in=collected_header_ids, status='FINALIZED',
            ).update(status='COLLECTED')
            # Record what was actually collected, per header — which is per location, and so
            # per ERP cost centre. Flipping the status was the only trace payroll used to
            # leave, and it says nothing about how much, from how many people, or on which
            # voucher; the mess fooding pages could not answer any of that. Written from the
            # same header set that was just marked, so the two cannot disagree.
            record_collections(payroll_run, collected_header_ids)

    def _update_overtime_bonus_status(self, payroll_run):
        """Update overtime and bonus records to PAID status"""
        # Update overtime records
        overtime_line_items = PayrollLineItem.objects.filter(
            payroll_record__payroll_run=payroll_run,
            line_item_type=f'MONTHLY-OVERTIME-{payroll_run.pay_period.start_date.strftime("%B")}-{payroll_run.pay_period.end_date.year}',
            overtime_record__isnull=False
        ).select_related('overtime_record')
        
        overtime_records = [item.overtime_record for item in overtime_line_items if item.overtime_record]
        for record in overtime_records:
            record.status = 'PAID'
        
        if overtime_records:
            OvertimeRecord.objects.bulk_update(overtime_records, ['status'])
        
        # Update bonus records
        bonus_line_items = PayrollLineItem.objects.filter(
            payroll_record__payroll_run=payroll_run,
            line_item_type=f'MONTHLY-BONUS-{payroll_run.pay_period.start_date.strftime("%B")}-{payroll_run.pay_period.end_date.year}',
            bonus_record__isnull=False
        ).select_related('bonus_record')
        
        bonus_records = [item.bonus_record for item in bonus_line_items if item.bonus_record]
        for record in bonus_records:
            record.status = 'PAID'
        
        if bonus_records:
            BonusRecord.objects.bulk_update(bonus_records, ['status'])

    @staticmethod
    def _notify_next_approval_layer(payroll_run):
        """Send notifications to the next approval layer"""
        current_approval_layer = PayrollSignatoryApprovalLayer.get_current_approval_layer_people(payroll_run)
        current_layer = PayrollSignatoryApprovalLayer.get_current_approval_layer(payroll_run)
        
        link = notification_service.generate_link(f'payroll/payroll-approval?id={current_layer.pk}')
        
        for person in current_approval_layer:
            title = f"Payroll Approval Required - Month: {payroll_run.pay_period.start_date.strftime('%B')}"
            notification = notification_service.create_notification(
                title=title,
                link=link,
                description=f"Payroll run for {payroll_run.pay_period.period_name} requires your approval.",
                company=payroll_run.company
            )
            notification_service.send_to_user(notification, person.employee_id)
            