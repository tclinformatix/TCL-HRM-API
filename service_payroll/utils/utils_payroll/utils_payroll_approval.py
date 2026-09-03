import logging

from notification.utils.service import notification_service
from service_payroll.models import (PayrollSignatoryApprovalLayer,
                                    LoanRepayment,EmployeeLoan,SalaryAdvance,
                                    PayrollLineItem,OvertimeRecord,BonusRecord,
                                    AdvanceRecovery)
from mess_fooding.models import MessFoodingHeader
from service_payroll.utils._utils_loan.utils_loan_schedule import settle_installment
from decimal import Decimal
from django.utils import timezone

logger = logging.getLogger(__name__)


class PayrollApprovalUtil:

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

        loan_updates = []
        advance_updates = []
        repayment_records = []
        advance_recovery_records = []

        for record in payroll_run.payroll_records.all():
            # Process loan deductions
            loan_line_items = record.line_items.filter(line_item_type=f'MONTHLY-LOAN-{payroll_run.pay_period.start_date.strftime("%B")}-{payroll_run.pay_period.end_date.year}')
            for item in loan_line_items:
                if item.loan:
                    if (record.pk, item.loan_id) in already_repaid:
                        continue
                    # Split the deduction into principal and interest. With interest off,
                    # settle_installment returns (amount, 0) and everything below behaves
                    # exactly as it did when interest_amount was hardcoded to zero.
                    principal, interest = settle_installment(
                        item.loan, item.amount, payroll_run.pay_period,
                    )

                    # Principal only: remaining_balance and total_paid mean principal
                    # everywhere else in the codebase, and charging interest against them
                    # would understate what the employee still owes.
                    item.loan.remaining_balance -= principal
                    item.loan.total_paid += principal
                    item.loan.interest_outstanding = max(
                        Decimal('0.00'),
                        (item.loan.interest_outstanding or Decimal('0.00')) - interest,
                    )

                    if item.loan.remaining_balance <= 0:
                        item.loan.remaining_balance = 0
                        item.loan.status = 'COMPLETED'

                    loan_updates.append(item.loan)

                    repayment_records.append(LoanRepayment(
                        loan=item.loan,
                        pay_period=payroll_run.pay_period,
                        repayment_date=payroll_run.pay_period.payment_date,
                        amount_paid=item.amount,
                        principal_amount=principal,
                        interest_amount=interest,
                        payroll_record = record
                    ))

            # Process advance deductions
            advance_line_items = record.line_items.filter(line_item_type=f'MONTHLY-ADVANCE-{payroll_run.pay_period.start_date.strftime("%B")}-{payroll_run.pay_period.end_date.year}')
            for item in advance_line_items:
                if item.advance:
                    if (record.pk, item.advance_id) in already_recovered:
                        continue
                    item.advance.remaining_balance -= item.amount
                    item.advance.total_recovered += item.amount
                    
                    if item.advance.remaining_balance <= 0:
                        item.advance.remaining_balance = 0
                        item.advance.status = 'RECOVERED'
                    
                    advance_updates.append(item.advance)
                    advance_recovery_records.append(AdvanceRecovery(
                        advance=item.advance,
                        pay_period=payroll_run.pay_period,
                        payroll_record=record,
                        recovery_date=payroll_run.pay_period.payment_date,
                        amount_recovered=item.amount
                    ))

        # Bulk updates
        if loan_updates:
            EmployeeLoan.objects.bulk_update(loan_updates, ['remaining_balance', 'total_paid', 'status'])
        
        if advance_updates:
            SalaryAdvance.objects.bulk_update(advance_updates, ['remaining_balance', 'total_recovered', 'status'])

        if advance_recovery_records:
            AdvanceRecovery.objects.bulk_create(advance_recovery_records)
        
        if repayment_records:
            LoanRepayment.objects.bulk_create(repayment_records)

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
        # (The calculation side now also accepts COLLECTED, so a recalculation after approval
        # still finds the charge — see deductions.mess_fooding.CHARGEABLE_HEADER_STATUSES.)
        # Resolved to ids first: the employee join multiplies rows, and Django refuses an
        # update() on a distinct() queryset.
        collected_header_ids = set(
            MessFoodingHeader.objects.filter(
                status='FINALIZED',
                pay_period=payroll_run.pay_period,
                mess_fooding__company=payroll_run.company,
                mess_fooding__location__in=payroll_run.location.all(),
                mess_fooding_debited__employee__in=payroll_run.employees.all(),
            ).values_list('pk', flat=True)
        )
        if collected_header_ids:
            MessFoodingHeader.objects.filter(pk__in=collected_header_ids).update(
                status='COLLECTED'
            )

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
            