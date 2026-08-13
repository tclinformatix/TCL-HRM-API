# utils/loan_utils.py
from decimal import Decimal, ROUND_HALF_UP
from datetime import date, timedelta
from typing import Dict, List, Optional
from django.db.models import Sum, Count, Avg
from service_payroll.models import EmployeeLoan, LoanRepayment, LoanType
from django.db.models.functions import TruncMonth
from dateutil.relativedelta import relativedelta
import io,os
from django.http import HttpResponse
from django.db.models import Prefetch
from reportlab.lib import colors
from reportlab.lib.pagesizes import landscape, A4
from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
from reportlab.lib.units import inch
from reportlab.platypus import SimpleDocTemplate, Table, TableStyle, Paragraph, Spacer, Image
from ..models import PayPeriod,EmployeeBasicInformation
from system_manager.utils.numbered_canvas import NumberedCanvas
from openpyxl import Workbook
from openpyxl.styles import Font, PatternFill, Alignment, Border, Side
from django.utils.timezone import localtime, now
from ..models import PayrollRun

class LoanCalculator:
    """Utility class for loan calculations"""

    @staticmethod
    def calculate_installment_amount(
            loan_amount: Decimal,
            interest_rate: Decimal,
            total_installments: int,
            calculation_method: str = 'simple'
    ) -> Decimal:
        """
        Calculate monthly installment amount

        Args:
            loan_amount: Principal loan amount
            interest_rate: Annual interest rate as percentage
            total_installments: Number of installments
            calculation_method: 'simple' or 'compound'

        Returns:
            Monthly installment amount
        """
        if calculation_method == 'simple':
            # Simple interest calculation
            total_interest = loan_amount * (interest_rate / 100)
            total_amount = loan_amount + total_interest
            return (total_amount / total_installments).quantize(
                Decimal('1'), rounding=ROUND_HALF_UP
            )

        elif calculation_method == 'compound':
            # Compound interest (EMI) calculation
            monthly_rate = interest_rate / 100 / 12
            if monthly_rate == 0:
                return (loan_amount / total_installments).quantize(
                    Decimal('1'), rounding=ROUND_HALF_UP
                )

            numerator = loan_amount * monthly_rate * ((1 + monthly_rate) ** total_installments)
            denominator = ((1 + monthly_rate) ** total_installments) - 1
            emi = numerator / denominator

            return emi.quantize(Decimal('1'), rounding=ROUND_HALF_UP)

        else:
            raise ValueError("calculation_method must be 'simple' or 'compound'")

    @staticmethod
    def generate_amortization_schedule(
            loan_amount: Decimal,
            interest_rate: Decimal,
            total_installments: int,
            start_date: date,
            calculation_method: str = 'simple'
    ) -> List[Dict]:
        """
        Generate complete amortization schedule for a loan

        Returns:
            List of dictionaries containing installment details
        """
        schedule = []
        remaining_balance = loan_amount
        monthly_installment = LoanCalculator.calculate_installment_amount(
            loan_amount, interest_rate, total_installments, calculation_method
        )

        for i in range(total_installments):
            installment_date = start_date + relativedelta(months=i)

            if calculation_method == 'simple':
                # Simple interest calculation
                interest_amount = (remaining_balance * interest_rate / 100) / 12
                principal_amount = monthly_installment - interest_amount
            else:
                # Compound interest calculation
                monthly_rate = interest_rate / 100 / 12
                interest_amount = remaining_balance * monthly_rate
                principal_amount = monthly_installment - interest_amount

            # Adjust final payment
            if i == total_installments - 1:
                principal_amount = remaining_balance
                monthly_installment = principal_amount + interest_amount

            schedule.append({
                'installment_number': i + 1,
                'due_date': installment_date,
                'installment_amount': monthly_installment.quantize(Decimal('0.01')),
                'principal_amount': principal_amount.quantize(Decimal('0.01')),
                'interest_amount': interest_amount.quantize(Decimal('0.01')),
                'balance_before': remaining_balance.quantize(Decimal('0.01')),
                'balance_after': (remaining_balance - principal_amount).quantize(Decimal('0.01'))
            })

            remaining_balance -= principal_amount

        return schedule

    @staticmethod
    def calculate_early_settlement_amount(
            loan: EmployeeLoan,
            settlement_date: date,
            penalty_rate: Decimal = Decimal('0')
    ) -> Dict:
        """
        Calculate early settlement amount for a loan

        Args:
            loan: EmployeeLoan instance
            settlement_date: Date of settlement
            penalty_rate: Early settlement penalty as percentage

        Returns:
            Dictionary with settlement details
        """
        remaining_balance = loan.remaining_balance

        # Calculate accrued interest up to settlement date
        last_payment_date = loan.repayments.order_by('-repayment_date').first()
        if last_payment_date:
            days_since_payment = (settlement_date - last_payment_date.repayment_date).days
        else:
            days_since_payment = (settlement_date - loan.loan_date).days

        daily_interest_rate = loan.interest_rate / 100 / 365
        accrued_interest = remaining_balance * daily_interest_rate * days_since_payment

        # Calculate penalty
        penalty_amount = remaining_balance * (penalty_rate / 100)

        # Total settlement amount
        total_settlement = remaining_balance + accrued_interest + penalty_amount

        return {
            'remaining_principal': remaining_balance.quantize(Decimal('0.01')),
            'accrued_interest': accrued_interest.quantize(Decimal('0.01')),
            'penalty_amount': penalty_amount.quantize(Decimal('0.01')),
            'total_settlement_amount': total_settlement.quantize(Decimal('0.01')),
            'settlement_date': settlement_date,
            'days_since_last_payment': days_since_payment
        }


class LoanAnalytics:
    """Analytics and reporting utilities for loans"""

    def __init__(self,request):
        self.request = request

    @staticmethod
    def get_loan_portfolio_summary(company_id: Optional[int] = None) -> Dict:
        """Get comprehensive loan portfolio summary"""
        queryset = EmployeeLoan.objects.all()
        if company_id:
            queryset = queryset.filter(loan_type__company_id=company_id)

        # Basic metrics
        total_loans = queryset.count()
        active_loans = queryset.filter(status='ACTIVE').count()

        # Financial metrics
        total_disbursed = queryset.aggregate(Sum('loan_amount'))['loan_amount__sum'] or Decimal('0')
        total_outstanding = queryset.aggregate(Sum('remaining_balance'))['remaining_balance__sum'] or Decimal('0')
        total_collected = queryset.aggregate(Sum('total_paid'))['total_paid__sum'] or Decimal('0')

        # Portfolio health
        default_loans = queryset.filter(
            status='ACTIVE',
            remaining_balance__gt=0
        ).count()  # You might want to add more sophisticated default logic

        # Average metrics
        avg_loan_size = queryset.aggregate(Avg('loan_amount'))['loan_amount__avg'] or Decimal('0')

        return {
            'total_loans': total_loans,
            'active_loans': active_loans,
            'completed_loans': queryset.filter(status='COMPLETED').count(),
            'pending_loans': queryset.filter(status='PENDING').count(),
            'approved_loans': queryset.filter(status='APPROVED').count(),
            'rejected_loans': queryset.filter(status='REJECTED').count(),
            'total_disbursed': total_disbursed,
            'total_outstanding': total_outstanding,
            'total_collected': total_collected,
            'collection_rate': (total_collected / total_disbursed * 100) if total_disbursed > 0 else Decimal('0'),
            'default_loans': default_loans,
            'default_rate': (default_loans / total_loans * 100) if total_loans > 0 else Decimal('0'),
            'avg_loan_size': avg_loan_size,
            'portfolio_yield': Decimal('0')  # This would need more complex calculation
        }

    @staticmethod
    def get_monthly_disbursement_trend(months: int = 12, company_id: Optional[int] = None) -> List[Dict]:
        """Get monthly loan disbursement trend"""

        queryset = EmployeeLoan.objects.all()
        if company_id:
            queryset = queryset.filter(loan_type__company_id=company_id)

        # Get data for last N months
        end_date = date.today()
        start_date = end_date - timedelta(days=months * 30)

        monthly_data = queryset.filter(
            loan_date__gte=start_date,
            loan_date__lte=end_date
        ).annotate(
            month=TruncMonth('loan_date')
        ).values('month').annotate(
            loan_count=Count('id'),
            total_amount=Sum('loan_amount')
        ).order_by('month')

        # Format the month field for consistency
        result = []
        for item in monthly_data:
            result.append({
                'month': item['month'].strftime('%Y-%m'),
                'loan_count': item['loan_count'],
                'total_amount': item['total_amount']
            })
        
        return result

    @staticmethod
    def get_repayment_performance(company_id: Optional[int] = None) -> Dict:
        """Analyze repayment performance - database agnostic version"""
        from django.db.models.functions import TruncMonth
        
        queryset = LoanRepayment.objects.all()
        if company_id:
            queryset = queryset.filter(loan__loan_type__company_id=company_id)

        # Total repayments
        total_repayments = queryset.count()
        total_amount_collected = queryset.aggregate(Sum('amount_paid'))['amount_paid__sum'] or Decimal('0')

        # Monthly collection trend using database-agnostic approach
        monthly_collections_qs = queryset.annotate(
            month=TruncMonth('repayment_date')
        ).values('month').annotate(
            repayment_count=Count('id'),
            total_collected=Sum('amount_paid')
        ).order_by('-month')[:12]

        # Format the month field for consistency
        monthly_collections = []
        for item in monthly_collections_qs:
            monthly_collections.append({
                'month': item['month'].strftime('%Y-%m'),
                'repayment_count': item['repayment_count'],
                'total_collected': item['total_collected']
            })

        return {
            'total_repayments': total_repayments,
            'total_amount_collected': total_amount_collected,
            'avg_repayment_amount': total_amount_collected / total_repayments if total_repayments > 0 else Decimal('0'),
            'monthly_trend': monthly_collections
        }

    @staticmethod
    def get_loan_type_analysis(company_id: Optional[int] = None) -> List[Dict]:
        """Analyze performance by loan type"""
        queryset = LoanType.objects.all()
        if company_id:
            queryset = queryset.filter(company_id=company_id)

        analysis = []
        for loan_type in queryset:
            loans = loan_type.employeeloan_set.all()

            total_loans = loans.count()
            if total_loans == 0:
                continue

            analysis.append({
                'loan_type_name': loan_type.loan_name,
                'loan_type_code': loan_type.loan_code,
                'total_loans': total_loans,
                'active_loans': loans.filter(status='ACTIVE').count(),
                'completed_loans': loans.filter(status='COMPLETED').count(),
                'total_disbursed': loans.aggregate(Sum('loan_amount'))['loan_amount__sum'] or Decimal('0'),
                'total_outstanding': loans.aggregate(Sum('remaining_balance'))['remaining_balance__sum'] or Decimal(
                    '0'),
                'avg_loan_size': loans.aggregate(Avg('loan_amount'))['loan_amount__avg'] or Decimal('0'),
                'completion_rate': loans.filter(status='COMPLETED').count() / total_loans * 100
            })

        return analysis

    @staticmethod
    def identify_overdue_payments(days_overdue: int = 30) -> List[Dict]:
        """Identify loans with overdue payments"""
        cutoff_date = date.today() - timedelta(days=days_overdue)
        overdue_loans = []

        active_loans = EmployeeLoan.objects.filter(status='ACTIVE', remaining_balance__gt=0)

        for loan in active_loans:
            # Calculate expected next payment date
            last_repayment = loan.repayments.order_by('-repayment_date').first()

            if last_repayment:
                expected_next_payment = last_repayment.repayment_date + timedelta(days=30)
            else:
                expected_next_payment = loan.repayment_start_date

            if expected_next_payment <= cutoff_date:
                days_overdue_actual = (date.today() - expected_next_payment).days

                overdue_loans.append({
                    'loan_id': loan.id,
                    'employee_id': loan.employee.employee_id,
                    'employee_name': f"{loan.employee.employee_first_name} {loan.employee.employee_last_name}",
                    'loan_type': loan.loan_type.loan_name,
                    'loan_amount': loan.loan_amount,
                    'remaining_balance': loan.remaining_balance,
                    'expected_payment_date': expected_next_payment,
                    'days_overdue': days_overdue_actual,
                    'installment_amount': loan.installment_amount
                })

        return sorted(overdue_loans, key=lambda x: x['days_overdue'], reverse=True)
    
    def get_single_loan_periodic_breakdown(self, loan_id, pay_period_id=None):
        try:
            loan = EmployeeLoan.objects.select_related(
                'employee__employee_department',
                'employee__employee_designation',
                'loan_type'
            ).prefetch_related(
                Prefetch(
                    'repayments',
                    queryset=LoanRepayment.objects.select_related('pay_period').order_by('repayment_date')
                )
            ).get(id=loan_id)
        except EmployeeLoan.DoesNotExist:
            return None, None

        selected_period = None
        if pay_period_id:
            try:
                selected_period = PayPeriod.objects.get(id=pay_period_id)
            except PayPeriod.DoesNotExist:
                return None, None

        employee = loan.employee
        loan_skipped_in_period = False
        repayments = loan.repayments.all()

        loan_info = {
            'loan_id': loan.id,
            'loan_type': loan.loan_type.loan_name,
            'loan_date': loan.loan_date.strftime('%Y-%m-%d'),
            'loan_amount': float(loan.loan_amount),
            'interest_rate': float(loan.interest_rate),
            'total_installments': loan.total_installments,
            'installment_amount': float(loan.installment_amount),
            'total_paid': float(loan.total_paid),
            'remaining_balance': float(loan.remaining_balance),
            'status': loan.get_status_display(),
            'employee': {
                'id': employee.employee_id,
                'name': employee.employee_full_name(),
                'department': employee.employee_department.name if employee.employee_department else None,
                'designation': employee.employee_designation.title if employee.employee_designation else None,
            }
        }

        # --- Past Repayments ---
        past_repayments_qs = repayments
        if selected_period:
            past_repayments_qs = repayments.filter(
                pay_period__end_date__lt=selected_period.start_date
            )

        running_balance = loan.loan_amount
        past_repayments = []
        for idx, repayment in enumerate(past_repayments_qs, start=1):
            running_balance -= repayment.principal_amount
            past_repayments.append({
                'sn': idx,
                'pay_period': repayment.pay_period.period_name if repayment.pay_period else 'Manual',
                'repayment_date': repayment.repayment_date.strftime('%Y-%m-%d'),
                'principal_amount': float(repayment.principal_amount),
                'interest_amount': float(repayment.interest_amount),
                'amount_paid': float(repayment.amount_paid),
                'balance_after': float(max(running_balance, 0)),
            })

        # --- Upcoming / Current Period Payments ---
        upcoming_payments = []
        if loan.status in ['ACTIVE', 'APPROVED'] and loan.remaining_balance > 0:
            remaining_installments = loan.total_installments - repayments.count()

            if remaining_installments > 0:
                last_repayment = repayments.last()
                next_start_date = last_repayment.repayment_date if last_repayment else loan.repayment_start_date

                if selected_period:
                    future_pay_periods = PayPeriod.objects.filter(
                        company=loan.employee.employee_company,
                        id=pay_period_id
                    )
                    projected_balance = loan.loan_amount
                    for repayment in repayments:
                        projected_balance -= repayment.principal_amount
                else:
                    future_pay_periods = PayPeriod.objects.filter(
                        company=loan.employee.employee_company,
                        end_date__gte=next_start_date
                    ).order_by('start_date')[:remaining_installments]
                    projected_balance = loan.remaining_balance

                payment_counter = 0
                for period in future_pay_periods:
                    loan_skipped_in_period = PayrollRun.objects.filter(   # <-- add this
                        pay_period=period,
                        skip_loan_for_employee=True,
                        skip_loan_for_employees=employee
                    ).exists()
                    installment_amt = min(loan.installment_amount, projected_balance)

                    if installment_amt > 0:
                        payment_counter += 1
                        monthly_interest_rate = loan.interest_rate / 100 / 12
                        interest_amount = projected_balance * monthly_interest_rate
                        principal_amount = installment_amt - interest_amount

                        if principal_amount > projected_balance:
                            principal_amount = projected_balance
                            interest_amount = installment_amt - principal_amount

                        projected_balance -= principal_amount

                        upcoming_payments.append({
                            'sn': payment_counter,
                            'pay_period': period.period_name,
                            'expected_date': period.end_date.strftime('%Y-%m-%d'),
                            'principal_amount': float(principal_amount),
                            'interest_amount': float(interest_amount),
                            'expected_amount': float(installment_amt),
                            'remaining_balance': float(max(projected_balance, 0)),
                            'loan_skipped': loan_skipped_in_period,
                        })

        return {
            'loan_info': loan_info,
            'past_repayments': past_repayments,
            'upcoming_payments': upcoming_payments,
            'selected_period': selected_period.period_name if selected_period else None,
            'loan_skipped_in_period': loan_skipped_in_period,
        }
    
    def get_loan_periodic_breakdown(self, company, employee_id=None, status_filter=None, location_id=None, pay_period_id=None):

        queryset = EmployeeLoan.objects.filter(
            employee__employee_company_id=company.id
        ).select_related(
            'employee__employee_department',
            'employee__employee_designation',
            'employee__employee_working_location',
            'loan_type'
        ).prefetch_related(
            Prefetch(
                'repayments',
                queryset=LoanRepayment.objects.select_related('pay_period').order_by('repayment_date')
            )
        ).order_by('employee__employee_id')

        if employee_id:
            queryset = queryset.filter(employee__employee_id=employee_id)
        if status_filter:
            queryset = queryset.filter(status=status_filter)
        if location_id:
            queryset = queryset.filter(employee__employee_working_location__id=location_id)

        selected_period = None
        if pay_period_id:
            selected_period = PayPeriod.objects.get(id=pay_period_id)

            loan_ids_with_payments = []
            for loan in queryset:
                if loan.status in ['ACTIVE', 'APPROVED'] and loan.remaining_balance > 0:
                    repayments = loan.repayments.all()
                    last_repayment = repayments.last()
                    next_start_date = last_repayment.repayment_date if last_repayment else loan.repayment_start_date

                    if selected_period.end_date >= next_start_date:
                        loan_ids_with_payments.append(loan.id)

            queryset = queryset.filter(id__in=loan_ids_with_payments)

        return queryset, selected_period
        
class LoanEligibilityChecker:
    """Check loan eligibility for employees"""

    @staticmethod
    def check_eligibility(
            employee_id: str,
            loan_type_id: int,
            requested_amount: Decimal
    ) -> Dict:
        """
        Check if employee is eligible for a loan

        Returns:
            Dictionary with eligibility status and details
        """
        from employee.models import EmployeeBasicInformation

        try:
            employee = EmployeeBasicInformation.objects.get(employee_id=employee_id)
            loan_type = LoanType.objects.get(id=loan_type_id)
        except (EmployeeBasicInformation.DoesNotExist, LoanType.DoesNotExist):
            return {
                'eligible': False,
                'reason': 'Employee or loan type not found',
                'details': {}
            }

        # Check basic eligibility criteria
        eligibility_checks = []

        # 1. Employee status check
        if employee.employee_status != 'Active':
            eligibility_checks.append({
                'check': 'Employee Status',
                'passed': False,
                'message': 'Employee must be active'
            })
        else:
            eligibility_checks.append({
                'check': 'Employee Status',
                'passed': True,
                'message': 'Employee is active'
            })

        # 2. Loan amount check
        max_allowed_amount = loan_type.get_max_loan_amount_for_employee(employee)
        if requested_amount > max_allowed_amount:
            eligibility_checks.append({
                'check': 'Loan Amount',
                'passed': False,
                'message': f'Requested amount exceeds maximum of {max_allowed_amount} for this employee'
            })
        else:
            eligibility_checks.append({
                'check': 'Loan Amount',
                'passed': True,
                'message': f'Amount within limit'
            })

        # 3. Existing active loans check
        active_loans = EmployeeLoan.objects.filter(
            employee=employee,
            status__in=['PENDING', 'APPROVED', 'ACTIVE']
        ).count()

        max_concurrent_loans = 3  # This could be configurable
        if active_loans >= max_concurrent_loans:
            eligibility_checks.append({
                'check': 'Concurrent Loans',
                'passed': False,
                'message': f'Employee has {active_loans} active loans (max: {max_concurrent_loans})'
            })
        else:
            eligibility_checks.append({
                'check': 'Concurrent Loans',
                'passed': True,
                'message': f'Employee has {active_loans} active loans'
            })

        # 4. Employment duration check
        employment_days = (date.today() - employee.employee_joining_date).days
        min_employment_days = 180  # 6 months minimum

        if employment_days < min_employment_days:
            eligibility_checks.append({
                'check': 'Employment Duration',
                'passed': False,
                'message': f'Employee must have {min_employment_days} days of service (current: {employment_days})'
            })
        else:
            eligibility_checks.append({
                'check': 'Employment Duration',
                'passed': True,
                'message': f'Employment duration sufficient ({employment_days} days)'
            })

        # 5. Repayment capacity check (basic)
        total_existing_obligations = EmployeeLoan.objects.filter(
            employee=employee,
            status='ACTIVE'
        ).aggregate(Sum('installment_amount'))['installment_amount__sum'] or Decimal('0')

        # Assume installment for new loan
        new_installment = LoanCalculator.calculate_installment_amount(
            requested_amount, loan_type.interest_rate, loan_type.max_repayment_period_months
        )

        total_obligations = total_existing_obligations + new_installment

        # This would ideally use actual salary data
        estimated_salary = Decimal('50000')  # Placeholder - should come from payroll system
        debt_to_income_ratio = (total_obligations / estimated_salary) * 100
        max_debt_ratio = 40  # 40% maximum

        if debt_to_income_ratio > max_debt_ratio:
            eligibility_checks.append({
                'check': 'Debt-to-Income Ratio',
                'passed': False,
                'message': f'Debt ratio {debt_to_income_ratio:.1f}% exceeds maximum {max_debt_ratio}%'
            })
        else:
            eligibility_checks.append({
                'check': 'Debt-to-Income Ratio',
                'passed': True,
                'message': f'Debt ratio {debt_to_income_ratio:.1f}% is acceptable'
            })

        # Overall eligibility
        all_passed = all(check['passed'] for check in eligibility_checks)

        return {
            'eligible': all_passed,
            'checks': eligibility_checks,
            'recommended_amount': min(requested_amount, max_allowed_amount),
            'estimated_installment': new_installment,
            'total_monthly_obligations': total_obligations,
            'details': {
                'employee_id': employee_id,
                'loan_type': loan_type.loan_name,
                'requested_amount': requested_amount,
                'max_loan_amount': max_allowed_amount,
                'active_loans_count': active_loans,
                'employment_days': employment_days
            }
        }


# Additional utility functions for integration
def get_loans_for_payroll_processing(pay_period_id: int) -> List[Dict]:
    """Get loans that need deductions for a specific pay period"""
    from service_payroll.models import PayPeriod

    try:
        pay_period = PayPeriod.objects.get(id=pay_period_id)
    except PayPeriod.DoesNotExist:
        return []

    # Get active loans that should have deductions
    active_loans = EmployeeLoan.objects.filter(
        status='ACTIVE',
        remaining_balance__gt=0,
        repayment_start_date__lte=pay_period.end_date
    ).select_related('employee', 'loan_type')

    loan_deductions = []

    for loan in active_loans:
        # Check if payment is due in this period
        last_repayment = loan.repayments.order_by('-repayment_date').first()

        if last_repayment:
            next_due_date = last_repayment.repayment_date + timedelta(days=30)
        else:
            next_due_date = loan.repayment_start_date

        # If payment is due within this pay period
        if pay_period.start_date <= next_due_date <= pay_period.end_date:
            remaining_installments = loan.total_installments - loan.repayments.count()

            if remaining_installments > 0:
                installment_amount = loan.remaining_balance / remaining_installments

                loan_deductions.append({
                    'employee_id': loan.employee.employee_id,
                    'loan_id': loan.id,
                    'loan_type': loan.loan_type.loan_name,
                    'deduction_amount': installment_amount.quantize(Decimal('1'), rounding=ROUND_HALF_UP),
                    'due_date': next_due_date,
                    'remaining_balance': loan.remaining_balance,
                    'installment_number': loan.repayments.count() + 1
                })

    return loan_deductions


def create_loan_repayment_from_payroll(
        loan_id: int,
        pay_period_id: int,
        amount_paid: Decimal,
        payroll_run_id: Optional[int] = None
) -> LoanRepayment:
    """Create loan repayment record from payroll processing"""
    from service_payroll.models import PayPeriod

    loan = EmployeeLoan.objects.get(id=loan_id)
    pay_period = PayPeriod.objects.get(id=pay_period_id)

    # Calculate interest and principal breakdown
    monthly_interest_rate = loan.interest_rate / 100 / 12
    interest_amount = loan.remaining_balance * monthly_interest_rate
    principal_amount = amount_paid - interest_amount

    # Create repayment record
    repayment = LoanRepayment.objects.create(
        loan=loan,
        pay_period=pay_period,
        repayment_date=pay_period.payment_date,
        amount_paid=amount_paid,
        principal_amount=principal_amount,
        interest_amount=interest_amount,
        remarks=f'Payroll deduction - Pay Period: {pay_period.period_name}'
    )

    return repayment