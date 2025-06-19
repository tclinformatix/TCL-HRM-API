from datetime import datetime
from decimal import Decimal, ROUND_HALF_UP
from typing import Dict, List, Tuple

from django.db.models import Sum, Q, Count
from django.utils import timezone

from employee.models import EmployeeBasicInformation
from service_payroll.models import (
    PayrollRun, PayrollRecord, PayrollLineItem, PaymentMethod,
    PayPeriod, EmployeeLoan, SalaryAdvance, TaxBracket
)


class AdvancedPayrollCalculationUtils:
    """Advanced utility class for complex payroll calculations"""

    @staticmethod
    def calculate_tax_deduction(gross_salary: Decimal, employee: 'EmployeeBasicInformation',
                                company_id: int) -> Tuple[Decimal, List[Dict]]:
        """
        Calculate tax deductions based on tax brackets and employee details.

        Args:
            gross_salary: Employee's gross salary for the period
            employee: Employee instance
            company_id: Company ID for tax bracket lookup

        Returns:
            Tuple of (total_tax_amount, tax_breakdown_list)
        """
        try:
            # Get applicable tax brackets for the company
            tax_brackets = TaxBracket.objects.filter(
                company_id=company_id,
                is_active=True,
                effective_from__lte=timezone.now().date()
            ).order_by('min_income')

            if not tax_brackets.exists():
                return Decimal('0.00'), []

            # Calculate annual salary for tax bracket application
            annual_salary = gross_salary * 12  # Assuming monthly payroll

            total_tax = Decimal('0.00')
            tax_breakdown = []
            remaining_income = annual_salary

            for bracket in tax_brackets:
                if remaining_income <= 0:
                    break

                # Calculate taxable amount for this bracket
                if bracket.max_income:
                    bracket_range = min(remaining_income, bracket.max_income - bracket.min_income)
                else:
                    bracket_range = remaining_income

                if bracket_range > 0:
                    bracket_tax = (bracket_range * bracket.tax_rate) / 100
                    total_tax += bracket_tax

                    tax_breakdown.append({
                        'bracket_name': bracket.bracket_name,
                        'min_income': bracket.min_income,
                        'max_income': bracket.max_income,
                        'tax_rate': bracket.tax_rate,
                        'taxable_amount': bracket_range,
                        'tax_amount': bracket_tax
                    })

                    remaining_income -= bracket_range

            # Convert annual tax to monthly
            monthly_tax = total_tax / 12

            return monthly_tax.quantize(Decimal('0.01'), rounding=ROUND_HALF_UP), tax_breakdown

        except Exception as e:
            print(f"Error calculating tax deduction: {str(e)}")
            return Decimal('0.00'), []

    @staticmethod
    def calculate_prorated_salary(base_salary: Decimal, start_date: datetime.date,
                                  end_date: datetime.date, joining_date: datetime.date = None,
                                  leaving_date: datetime.date = None) -> Decimal:
        """
        Calculate prorated salary for employees who joined or left during the pay period.

        Args:
            base_salary: Employee's base salary
            start_date: Pay period start date
            end_date: Pay period end date
            joining_date: Employee's joining date (if applicable)
            leaving_date: Employee's leaving date (if applicable)

        Returns:
            Prorated salary amount
        """
        try:
            # Calculate total days in pay period
            total_days = (end_date - start_date).days + 1

            # Calculate actual working days
            actual_start = max(start_date, joining_date) if joining_date else start_date
            actual_end = min(end_date, leaving_date) if leaving_date else end_date

            if actual_start > actual_end:
                return Decimal('0.00')

            working_days = (actual_end - actual_start).days + 1

            # Calculate prorated salary
            prorated_salary = (base_salary * working_days) / total_days

            return prorated_salary.quantize(Decimal('0.01'), rounding=ROUND_HALF_UP)

        except Exception as e:
            print(f"Error calculating prorated salary: {str(e)}")
            return base_salary

    @staticmethod
    def calculate_overtime_amount(employee: 'EmployeeBasicInformation', overtime_hours: Decimal,
                                  base_salary: Decimal, overtime_rate: Decimal = None) -> Decimal:
        """
        Calculate overtime amount based on various overtime calculation methods.

        Args:
            employee: Employee instance
            overtime_hours: Number of overtime hours
            base_salary: Employee's base salary
            overtime_rate: Override overtime rate (optional)

        Returns:
            Calculated overtime amount
        """
        try:
            if overtime_hours <= 0:
                return Decimal('0.00')

            # Get company's payroll settings for overtime calculation
            company = employee.employee_company

            # Default overtime rate is 1.5x (150%)
            if overtime_rate is None:
                overtime_rate = Decimal('1.5')

            # Calculate hourly rate from monthly salary
            # Assuming 8 hours per day, 22 working days per month
            standard_hours_per_month = Decimal('176')  # 8 * 22
            hourly_rate = base_salary / standard_hours_per_month

            # Calculate overtime amount
            overtime_amount = overtime_hours * hourly_rate * overtime_rate

            return overtime_amount.quantize(Decimal('0.01'), rounding=ROUND_HALF_UP)

        except Exception as e:
            print(f"Error calculating overtime amount: {str(e)}")
            return Decimal('0.00')

    @staticmethod
    def calculate_loan_installment_deduction(employee: 'EmployeeBasicInformation',
                                             pay_period: 'PayPeriod') -> Tuple[Decimal, List[Dict]]:
        """
        Calculate loan installment deductions for the pay period.

        Args:
            employee: Employee instance
            pay_period: Pay period instance

        Returns:
            Tuple of (total_loan_deductions, loan_details_list)
        """
        try:
            # Get active loans for the employee
            active_loans = EmployeeLoan.objects.filter(
                employee=employee,
                status='ACTIVE',
                remaining_balance__gt=0
            )

            total_deductions = Decimal('0.00')
            loan_details = []

            for loan in active_loans:
                # Check if installment is due in this pay period
                if loan.repayment_start_date <= pay_period.end_date:
                    installment_amount = min(loan.installment_amount, loan.remaining_balance)

                    if installment_amount > 0:
                        total_deductions += installment_amount

                        loan_details.append({
                            'loan_id': loan.id,
                            'loan_type': loan.loan_type.loan_name,
                            'installment_amount': installment_amount,
                            'remaining_balance': loan.remaining_balance,
                            'due_date': loan.repayment_start_date
                        })

            return total_deductions, loan_details

        except Exception as e:
            print(f"Error calculating loan deductions: {str(e)}")
            return Decimal('0.00'), []

    @staticmethod
    def calculate_advance_recovery(employee: 'EmployeeBasicInformation',
                                   pay_period: 'PayPeriod') -> Tuple[Decimal, List[Dict]]:
        """
        Calculate salary advance recovery for the pay period.

        Args:
            employee: Employee instance
            pay_period: Pay period instance

        Returns:
            Tuple of (total_advance_recovery, advance_details_list)
        """
        try:
            # Get approved advances with remaining balance
            active_advances = SalaryAdvance.objects.filter(
                employee=employee,
                status='APPROVED',
                remaining_balance__gt=0
            )

            total_recovery = Decimal('0.00')
            advance_details = []

            for advance in active_advances:
                recovery_amount = min(advance.installment_amount, advance.remaining_balance)

                if recovery_amount > 0:
                    total_recovery += recovery_amount

                    advance_details.append({
                        'advance_id': advance.id,
                        'advance_date': advance.advance_date,
                        'recovery_amount': recovery_amount,
                        'remaining_balance': advance.remaining_balance,
                        'installment_amount': advance.installment_amount
                    })

            return total_recovery, advance_details

        except Exception as e:
            print(f"Error calculating advance recovery: {str(e)}")
            return Decimal('0.00'), []

    @staticmethod
    def validate_payroll_calculation(payroll_record: 'PayrollRecord') -> Dict:
        """
        Validate payroll calculation for accuracy and completeness.

        Args:
            payroll_record: PayrollRecord instance to validate

        Returns:
            Dictionary with validation results
        """
        validation_results = {
            'is_valid': True,
            'warnings': [],
            'errors': []
        }

        try:
            # Validate gross salary calculation
            calculated_gross = (
                    payroll_record.base_salary +
                    payroll_record.total_allowances +
                    payroll_record.total_overtime +
                    payroll_record.total_bonuses
            )

            if abs(calculated_gross - payroll_record.gross_salary) > Decimal('0.01'):
                validation_results['errors'].append(
                    f"Gross salary mismatch: calculated {calculated_gross}, recorded {payroll_record.gross_salary}"
                )
                validation_results['is_valid'] = False

            # Validate net salary calculation
            calculated_net = payroll_record.gross_salary - payroll_record.total_deductions

            if abs(calculated_net - payroll_record.net_salary) > Decimal('0.01'):
                validation_results['errors'].append(
                    f"Net salary mismatch: calculated {calculated_net}, recorded {payroll_record.net_salary}"
                )
                validation_results['is_valid'] = False

            # Validate total deductions
            calculated_deductions = (
                    payroll_record.tax_deductions +
                    payroll_record.loan_deductions +
                    payroll_record.advance_deductions
            )

            # Add other deductions from line items
            other_deductions = payroll_record.line_items.filter(
                line_item_type__in=['DEDUCTION', 'OTHER']
            ).aggregate(total=Sum('amount'))['total'] or Decimal('0.00')

            calculated_deductions += other_deductions

            if abs(calculated_deductions - payroll_record.total_deductions) > Decimal('0.01'):
                validation_results['warnings'].append(
                    f"Deductions total mismatch: calculated {calculated_deductions}, recorded {payroll_record.total_deductions}"
                )

            # Check for negative net salary
            if payroll_record.net_salary < 0:
                validation_results['warnings'].append(
                    f"Negative net salary: {payroll_record.net_salary}"
                )

            # Check working days logic
            if payroll_record.days_worked + payroll_record.days_absent + payroll_record.days_on_leave > payroll_record.total_working_days:
                validation_results['errors'].append(
                    "Working days calculation error: sum of worked, absent, and leave days exceeds total working days"
                )
                validation_results['is_valid'] = False

        except Exception as e:
            validation_results['errors'].append(f"Validation error: {str(e)}")
            validation_results['is_valid'] = False

        return validation_results

    @staticmethod
    def generate_payroll_report_data(payroll_run: 'PayrollRun') -> Dict:
        """
        Generate comprehensive payroll report data.

        Args:
            payroll_run: PayrollRun instance

        Returns:
            Dictionary with comprehensive payroll report data
        """
        try:
            records = payroll_run.payroll_records.all()

            # Basic summary
            summary = {
                'payroll_run_id': payroll_run.id,
                'payroll_run_name': payroll_run.run_name,
                'company': payroll_run.company.name,
                'pay_period': payroll_run.pay_period.period_name,
                'status': payroll_run.status,
                'total_employees': records.count(),
                'calculation_date': payroll_run.calculation_completed_at,
                'approval_date': payroll_run.approved_at,
                'finalization_date': payroll_run.finalized_at,
            }

            # Financial summary
            financial_summary = {
                'total_base_salary': records.aggregate(Sum('base_salary'))['base_salary__sum'] or 0,
                'total_allowances': records.aggregate(Sum('total_allowances'))['total_allowances__sum'] or 0,
                'total_overtime': records.aggregate(Sum('total_overtime'))['total_overtime__sum'] or 0,
                'total_bonuses': records.aggregate(Sum('total_bonuses'))['total_bonuses__sum'] or 0,
                'total_gross_pay': records.aggregate(Sum('gross_salary'))['gross_salary__sum'] or 0,
                'total_tax_deductions': records.aggregate(Sum('tax_deductions'))['tax_deductions__sum'] or 0,
                'total_loan_deductions': records.aggregate(Sum('loan_deductions'))['loan_deductions__sum'] or 0,
                'total_advance_deductions': records.aggregate(Sum('advance_deductions'))[
                                                'advance_deductions__sum'] or 0,
                'total_deductions': records.aggregate(Sum('total_deductions'))['total_deductions__sum'] or 0,
                'total_net_pay': records.aggregate(Sum('net_salary'))['net_salary__sum'] or 0,
            }

            # Department-wise breakdown
            department_breakdown = []
            departments = records.values('employee__employee_department__name').distinct()

            for dept in departments:
                dept_name = dept['employee__employee_department__name'] or 'No Department'
                dept_records = records.filter(employee__employee_department__name=dept_name)

                department_breakdown.append({
                    'department': dept_name,
                    'employee_count': dept_records.count(),
                    'total_gross': dept_records.aggregate(Sum('gross_salary'))['gross_salary__sum'] or 0,
                    'total_net': dept_records.aggregate(Sum('net_salary'))['net_salary__sum'] or 0,
                })

            # Line item breakdown
            line_items = PayrollLineItem.objects.filter(
                payroll_record__payroll_run=payroll_run
            ).values('line_item_type').annotate(
                total_amount=Sum('amount'),
                count=Count('id')
            )

            line_item_breakdown = list(line_items)

            # Payment method summary
            payment_methods = PaymentMethod.objects.filter(
                employee__in=[record.employee for record in records],
                is_primary=True
            ).values('method_type').annotate(
                employee_count=Count('employee'),
                total_amount=Sum('employee__payroll_records__net_salary',
                                 filter=Q(employee__payroll_records__payroll_run=payroll_run))
            )

            payment_method_summary = list(payment_methods)

            return {
                'summary': summary,
                'financial_summary': financial_summary,
                'department_breakdown': department_breakdown,
                'line_item_breakdown': line_item_breakdown,
                'payment_method_summary': payment_method_summary,
                'generated_at': timezone.now()
            }

        except Exception as e:
            print(f"Error generating payroll report: {str(e)}")
            return {}


class PayrollIntegrationUtils:
    """Utility class for integrating payroll with other systems"""

    @staticmethod
    def prepare_bank_transfer_file(payroll_run: 'PayrollRun', file_format: str = 'csv') -> Dict:
        """
        Prepare bank transfer file data for salary payments.

        Args:
            payroll_run: PayrollRun instance
            file_format: Format for the file ('csv', 'excel', 'txt')

        Returns:
            Dictionary with file data and metadata
        """
        try:
            records = payroll_run.payroll_records.filter(
                is_paid=False,
                net_salary__gt=0
            ).select_related('employee').prefetch_related(
                'employee__payment_methods'
            )

            transfer_data = []

            for record in records:
                # Get primary payment method
                payment_method = record.employee.payment_methods.filter(
                    is_primary=True,
                    is_active=True,
                    method_type='BANK'
                ).first()

                if payment_method:
                    credentials = payment_method.credentials

                    transfer_data.append({
                        'employee_id': record.employee.employee_id,
                        'employee_name': f"{record.employee.employee_first_name} {record.employee.employee_last_name}",
                        'account_number': credentials.get('account_number'),
                        'bank_name': credentials.get('bank_name'),
                        'branch_name': credentials.get('branch_name'),
                        'routing_number': credentials.get('routing_number'),
                        'swift_code': credentials.get('swift_code'),
                        'amount': str(record.net_salary),
                        'currency': 'USD',  # Can be made configurable
                        'reference': f"Salary-{payroll_run.pay_period.period_name}-{record.employee.employee_id}"
                    })

            return {
                'transfer_data': transfer_data,
                'total_amount': sum(Decimal(item['amount']) for item in transfer_data),
                'total_records': len(transfer_data),
                'payroll_run_id': payroll_run.id,
                'company': payroll_run.company.name,
                'pay_period': payroll_run.pay_period.period_name,
                'generated_at': timezone.now()
            }

        except Exception as e:
            print(f"Error preparing bank transfer file: {str(e)}")
            return {}

    @staticmethod
    def update_loan_balances_after_payroll(payroll_run: 'PayrollRun') -> Dict:
        """
        Update loan balances after payroll finalization.

        Args:
            payroll_run: PayrollRun instance

        Returns:
            Dictionary with update results
        """
        try:
            updated_loans = []

            # Get all loan line items from this payroll run
            loan_line_items = PayrollLineItem.objects.filter(
                payroll_record__payroll_run=payroll_run,
                line_item_type='LOAN',
                loan__isnull=False
            ).select_related('loan')

            for line_item in loan_line_items:
                loan = line_item.loan
                old_balance = loan.remaining_balance

                # Update loan balance
                loan.remaining_balance -= line_item.amount
                loan.total_paid += line_item.amount

                # Check if loan is fully paid
                if loan.remaining_balance <= 0:
                    loan.status = 'COMPLETED'
                    loan.remaining_balance = Decimal('0.00')

                loan.save()

                updated_loans.append({
                    'loan_id': loan.id,
                    'employee_id': loan.employee.employee_id,
                    'payment_amount': line_item.amount,
                    'old_balance': old_balance,
                    'new_balance': loan.remaining_balance,
                    'status': loan.status
                })

            return {
                'updated_loans': updated_loans,
                'total_updated': len(updated_loans),
                'total_amount_paid': sum(item['payment_amount'] for item in updated_loans)
            }

        except Exception as e:
            print(f"Error updating loan balances: {str(e)}")
            return {}

    @staticmethod
    def update_advance_balances_after_payroll(payroll_run: 'PayrollRun') -> Dict:
        """
        Update salary advance balances after payroll finalization.

        Args:
            payroll_run: PayrollRun instance

        Returns:
            Dictionary with update results
        """
        try:
            updated_advances = []

            # Get all advance line items from this payroll run
            advance_line_items = PayrollLineItem.objects.filter(
                payroll_record__payroll_run=payroll_run,
                line_item_type='ADVANCE',
                advance__isnull=False
            ).select_related('advance')

            for line_item in advance_line_items:
                advance = line_item.advance
                old_balance = advance.remaining_balance

                # Update advance balance
                advance.remaining_balance -= line_item.amount
                advance.total_recovered += line_item.amount

                # Check if advance is fully recovered
                if advance.remaining_balance <= 0:
                    advance.status = 'COMPLETED'
                    advance.remaining_balance = Decimal('0.00')

                advance.save()

                updated_advances.append({
                    'advance_id': advance.id,
                    'employee_id': advance.employee.employee_id,
                    'recovery_amount': line_item.amount,
                    'old_balance': old_balance,
                    'new_balance': advance.remaining_balance,
                    'status': advance.status
                })

            return {
                'updated_advances': updated_advances,
                'total_updated': len(updated_advances),
                'total_amount_recovered': sum(item['recovery_amount'] for item in updated_advances)
            }

        except Exception as e:
            print(f"Error updating advance balances: {str(e)}")
            return {}