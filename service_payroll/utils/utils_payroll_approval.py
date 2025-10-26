from notification.utils.service import notification_service
from service_payroll.models import (PayrollSignatoryApprovalLayer,
                                    LoanRepayment,EmployeeLoan,SalaryAdvance,
                                    PayrollLineItem,OvertimeRecord,BonusRecord,
                                    AdvanceRecovery)
from decimal import Decimal
from django.utils import timezone


class PayrollApprovalUtil:

    def _process_financial_updates(self, payroll_run):
        """Handle loan, advance, overtime and bonus updates after final approval"""
        loan_updates = []
        advance_updates = []
        repayment_records = []

        loan_line_items = PayrollLineItem.objects.filter(
            payroll_record__payroll_run=payroll_run,
            line_item_type=f'MONTHLY-LOAN-{payroll_run.pay_period.start_date.strftime("%B")}-{payroll_run.pay_period.end_date.year}',
            loan__isnull=False
        ).select_related('loan', 'payroll_record')

        for item in loan_line_items:
            if item.loan:
                # Create LoanRepayment record
                LoanRepayment.objects.create(
                    loan=item.loan,
                    pay_period=payroll_run.pay_period,
                    payroll_record=item.payroll_record,
                    repayment_date=payroll_run.pay_period.payment_date,
                    amount_paid=item.amount,
                    principal_amount=item.amount,
                    interest_amount=Decimal('0.00'),
                    remarks=f"Payroll deduction for {payroll_run.pay_period.period_name}"
                )
                
                # Update loan balances
                item.loan.total_paid += item.amount
                item.loan.remaining_balance -= item.amount
                if item.loan.remaining_balance <= 0:
                    item.loan.status = 'COMPLETED'
                    item.loan.remaining_balance = Decimal('0.00')
                item.loan.save()

        advance_line_items = PayrollLineItem.objects.filter(
            payroll_record__payroll_run=payroll_run,
            line_item_type=f'MONTHLY-ADVANCE-{payroll_run.pay_period.start_date.strftime("%B")}-{payroll_run.pay_period.end_date.year}',
            advance__isnull=False
        ).select_related('advance', 'payroll_record')
        
        for item in advance_line_items:
            if item.advance:
                # Create AdvanceRecovery record
                AdvanceRecovery.objects.create(
                    advance=item.advance,
                    pay_period=payroll_run.pay_period,
                    payroll_record=item.payroll_record,
                    recovery_date=timezone.now().date(),
                    amount_recovered=item.amount
                )
                
                # Update advance balances
                item.advance.total_recovered += item.amount
                # remaining_balance will be recalculated by save()
                if item.advance.remaining_balance <= 0:
                    item.advance.status = 'RECOVERED'
                    item.advance.remaining_balance = Decimal('0.00')
                item.advance.save()

        for record in payroll_run.payroll_records.all():
            # Process loan deductions
            loan_line_items = record.line_items.filter(line_item_type=f'MONTHLY-LOAN-{payroll_run.pay_period.start_date.strftime("%B")}-{payroll_run.pay_period.end_date.year}')
            for item in loan_line_items:
                if item.loan:
                    item.loan.remaining_balance -= item.amount
                    item.loan.total_paid += item.amount
                    
                    if item.loan.remaining_balance <= 0:
                        item.loan.status = 'COMPLETED'
                    
                    loan_updates.append(item.loan)
                    
                    repayment_records.append(LoanRepayment(
                        loan=item.loan,
                        pay_period=payroll_run.pay_period,
                        repayment_date=payroll_run.pay_period.payment_date,
                        amount_paid=item.amount,
                        principal_amount=item.amount,
                        interest_amount=Decimal('0.00'),
                        payroll_record = record
                    ))

            # Process advance deductions
            advance_line_items = record.line_items.filter(line_item_type=f'MONTHLY-ADVANCE-{payroll_run.pay_period.start_date.strftime("%B")}-{payroll_run.pay_period.end_date.year}')
            for item in advance_line_items:
                if item.advance:
                    item.advance.remaining_balance -= item.amount
                    item.advance.total_recovered += item.amount
                    
                    if item.advance.remaining_balance <= 0:
                        item.advance.status = 'RECOVERED'
                    
                    advance_updates.append(item.advance)

        # Bulk updates
        if loan_updates:
            EmployeeLoan.objects.bulk_update(loan_updates, ['remaining_balance', 'total_paid', 'status'])
        
        if advance_updates:
            SalaryAdvance.objects.bulk_update(advance_updates, ['remaining_balance', 'total_recovered', 'status'])
        
        if repayment_records:
            LoanRepayment.objects.bulk_create(repayment_records)

        # Update overtime and bonus records
        self._update_overtime_bonus_status(payroll_run)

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

    def _notify_next_approval_layer(self, payroll_run):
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
            