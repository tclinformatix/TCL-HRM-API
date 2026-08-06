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
        
    def export_employee_loan_period_details_pdf(self, company, employee_id=None, status_filter=None, location_id=None, pay_period_id=None):
    
        queryset, selected_period = self.get_loan_periodic_breakdown(
            company, employee_id, status_filter, location_id, pay_period_id
        )
        
        buffer = io.BytesIO()
        doc = SimpleDocTemplate(
            buffer,
            pagesize=landscape(A4),
            rightMargin=0.5*inch,
            leftMargin=0.5*inch,
            topMargin=0.3*inch,
            bottomMargin=0.7*inch
        )
        
        styles = getSampleStyleSheet()
        story = []
        
        title_style = ParagraphStyle(
            'CustomTitle',
            parent=styles['Heading1'],
            fontSize=15,
            spaceAfter=10,
            alignment=1
        )
        
        subtitle_style = ParagraphStyle(
            'CustomSubtitle',
            parent=styles['Heading2'],
            fontSize=12,
            spaceAfter=10,
            alignment=1
        )
        
        cell_style = ParagraphStyle(
            'CellStyle',
            parent=styles['Normal'],
            fontSize=7,
            leading=9,
            alignment=0,
            spaceAfter=5
        )
        
        cell_style_center = ParagraphStyle(
            'CellStyleCenter',
            parent=styles['Normal'],
            fontSize=7,
            leading=9,
            alignment=1
        )
        
        header_style_center = ParagraphStyle(
            'HeaderStyleCenter',
            parent=styles['Normal'],
            fontSize=8,
            leading=9,
            alignment=1,
            textColor=colors.white
        )
        
        cell_style_right = ParagraphStyle(
            'CellStyleRight',
            parent=styles['Normal'],
            fontSize=7,
            leading=9,
            alignment=2
        )
        
        if company.logo and os.path.exists(company.logo.path):
            logo = Image(company.logo.path, width=90, height=90)
            logo.hAlign = 'LEFT'
        else:
            logo = Spacer(1, 90)
        
        title = Paragraph(f"{company.name.upper()}<br/>", title_style)
        
        filter_text = "Employee Loan Period Details Report"
        if employee_id:
            emp = EmployeeBasicInformation.objects.filter(employee_id=employee_id).first()
            if emp:
                filter_text += f"<br/>Employee: {emp.employee_full_name()} ({employee_id})"
        if status_filter:
            filter_text += f"<br/>Status: {status_filter}"
        if pay_period_id:
            filter_text += f"<br/>For the Pay Period: {selected_period.period_name}"
        
        sub_heading = Paragraph(filter_text, subtitle_style)
        
        nexora_logo = NumberedCanvas.get_nexora_logo()
        
        header_table = Table(
            [[logo, title, nexora_logo]],
            colWidths=[90, doc.width - 180, 90],
            rowHeights=90
        )
        
        header_table.setStyle(TableStyle([
            ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
            ('ALIGN', (0, 0), (0, 0), 'LEFT'),
            ('ALIGN', (1, 0), (1, 0), 'CENTER'),
            ('ALIGN', (2, 0), (2, 0), 'RIGHT'),
            ('LEFTPADDING', (0, 0), (-1, -1), 0),
            ('RIGHTPADDING', (0, 0), (-1, -1), 0),
        ]))
        
        story.append(header_table)
        story.append(Spacer(1, 5))
        story.append(sub_heading)
        story.append(Spacer(1, 15))

        # Summary table for selected pay period
        if pay_period_id and queryset.exists():
            story.append(Paragraph("<b>Summary - Loan Deductions for Pay Period</b>", 
                ParagraphStyle('SummaryTitle', parent=styles['Normal'], fontSize=10, spaceAfter=5, alignment=1)))
            
            summary_data = [[
                Paragraph('<b>S/N</b>', header_style_center),
                Paragraph('<b>Name (ID)</b>', header_style_center),
                Paragraph('<b>Designation</b>', header_style_center),
                Paragraph('<b>Department</b>', header_style_center),
                Paragraph('<b>Loan Date</b>', header_style_center),
                Paragraph('<b>Loan Amount</b>', header_style_center),
                Paragraph('<b>Total Paid</b>', header_style_center),
                Paragraph('<b>Amount to Adjust</b>', header_style_center),
            ]]
            
            total_adjustment = 0
            for idx, loan in enumerate(queryset, start=1):
                employee = loan.employee
                
                # Calculate amount to be adjusted in this period
                repayments = loan.repayments.all()
                projected_balance = loan.loan_amount
                for repayment in repayments:
                    projected_balance -= repayment.principal_amount
                
                installment_amt = min(loan.installment_amount, projected_balance)
                total_adjustment += installment_amt
                
                summary_data.append([
                    Paragraph(str(idx), cell_style_center),
                    Paragraph(f"{employee.employee_full_name()} ({employee.employee_id})", cell_style),
                    Paragraph(employee.employee_designation.title if employee.employee_designation else 'N/A', cell_style),
                    Paragraph(employee.employee_department.name if employee.employee_department else 'N/A', cell_style),
                    Paragraph(loan.loan_date.strftime('%Y-%m-%d'), cell_style_center),
                    Paragraph(f"{loan.loan_amount:,.2f}", cell_style_right),
                    Paragraph(f"{loan.total_paid:,.2f}", cell_style_right),
                    Paragraph(f"{installment_amt:,.2f}", cell_style_right),
                ])
            
            # Total row
            summary_data.append([
                Paragraph('', cell_style),
                Paragraph('', cell_style),
                Paragraph('', cell_style),
                Paragraph('', cell_style),
                Paragraph('', cell_style),
                Paragraph('', cell_style),
                Paragraph('<b>Total:</b>', cell_style_right),
                Paragraph(f"<b>{total_adjustment:,.2f}</b>", cell_style_right),
            ])
            
            summary_table = Table(summary_data, colWidths=[0.5*inch, 2.0*inch, 1.5*inch, 1.5*inch, 1.0*inch, 1.2*inch, 1.2*inch, 1.2*inch])
            summary_table.setStyle(TableStyle([
                ('BACKGROUND', (0, 0), (-1, 0), colors.seagreen),
                ('TEXTCOLOR', (0, 0), (-1, 0), colors.white),
                ('GRID', (0, 0), (-1, -1), 0.5, colors.black),
                ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
                ('FONTNAME', (0, 0), (-1, 0), 'Helvetica-Bold'),
                ('BACKGROUND', (0, -1), (-1, -1), colors.lightgrey),
            ]))
            
            story.append(summary_table)
            story.append(Spacer(1, 20))
            story.append(Paragraph('_' * 70, ParagraphStyle('Sep', parent=styles['Normal'], fontSize=8, textColor=colors.grey, alignment=1)))
            story.append(Spacer(1, 20))
        
        # Detailed loan information
        for loan in queryset:
            employee = loan.employee
            
            loan_header = Paragraph(
                f"<b>{employee.employee_full_name()} ({employee.employee_id})</b> - "
                f"{employee.employee_department.name if employee.employee_department else 'N/A'}, "
                f"{employee.employee_designation.title if employee.employee_designation else 'N/A'}",
                ParagraphStyle('LoanHeader', parent=styles['Normal'], fontSize=10, textColor=colors.darkblue, spaceAfter=5)
            )
            header_wrapper = Table([[loan_header]], colWidths=[10.1*inch])
            header_wrapper.setStyle(TableStyle([
                ('LEFTPADDING', (0, 0), (-1, -1), 0),
                ('RIGHTPADDING', (0, 0), (-1, -1), 0),
                ('TOPPADDING', (0, 0), (-1, -1), 0),
                ('BOTTOMPADDING', (0, 0), (-1, -1), 0),
            ]))
            story.append(header_wrapper)
            
            loan_info_data = [[
                Paragraph('<b>Loan Type</b>', header_style_center),
                Paragraph('<b>Loan Date</b>', header_style_center),
                Paragraph('<b>Loan Amount</b>', header_style_center),
                Paragraph('<b>Interest Rate</b>', header_style_center),
                Paragraph('<b>Total Paid</b>', header_style_center),
                Paragraph('<b>Remaining</b>', header_style_center),
                Paragraph('<b>Status</b>', header_style_center),
            ]]
            
            loan_info_data.append([
                Paragraph(loan.loan_type.loan_name, cell_style),
                Paragraph(loan.loan_date.strftime('%Y-%m-%d'), cell_style_center),
                Paragraph(f"{loan.loan_amount:,.2f}", cell_style_right),
                Paragraph(f"{loan.interest_rate}%", cell_style_center),
                Paragraph(f"{loan.total_paid:,.2f}", cell_style_right),
                Paragraph(f"{loan.remaining_balance:,.2f}", cell_style_right),
                Paragraph(loan.get_status_display(), cell_style_center),
            ])
            
            loan_info_table = Table(loan_info_data, colWidths=[2.2*inch, 1.2*inch, 1.5*inch, 1.0*inch, 1.5*inch, 1.5*inch, 1.2*inch])
            loan_info_table.setStyle(TableStyle([
                ('BACKGROUND', (0, 0), (-1, 0), colors.seagreen),
                ('TEXTCOLOR', (0, 0), (-1, 0), colors.white),
                ('ALIGN', (0, 0), (-1, 0), 'CENTER'),
                ('FONTNAME', (0, 0), (-1, 0), 'Helvetica-Bold'),
                ('GRID', (0, 0), (-1, -1), 0.5, colors.black),
                ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
            ]))
            
            story.append(loan_info_table)
            story.append(Spacer(1, 10))
            
            repayments = loan.repayments.all()

            repayments = loan.repayments.all()
            skipped_pay_period_ids = set(
                PayrollRun.objects.filter(
                    skip_loan_for_employee=True,
                    skip_loan_for_employees=employee
                ).values_list('pay_period_id', flat=True)
            )
            repaid_pay_period_ids = set(repayments.values_list('pay_period_id', flat=True))
            skipped_only_ids = skipped_pay_period_ids - repaid_pay_period_ids
            
            # Past Repayments
            if repayments.exists():
                past_repayments = repayments
                if pay_period_id:
                    past_repayments = repayments.filter(pay_period__end_date__lt=selected_period.start_date)
                
                skipped_pay_period_ids = set(
                    PayrollRun.objects.filter(
                        skip_loan_for_employee=True,
                        skip_loan_for_employees=employee
                    ).values_list('pay_period_id', flat=True)
                )
                repaid_pay_period_ids = set(past_repayments.values_list('pay_period_id', flat=True))

                last_repayment = repayments.order_by('repayment_date').last()
                loan_end_date = last_repayment.repayment_date if last_repayment else None

                skipped_past_periods_qs = PayPeriod.objects.filter(
                    id__in=skipped_only_ids,
                    company=company,
                    end_date__gte=loan.repayment_start_date,
                )
                # Only cap the upper bound for completed loans — active/approved loans
                # can still have skipped periods beyond the last repayment date
                if loan.status == 'COMPLETED' and loan_end_date:
                    skipped_past_periods_qs = skipped_past_periods_qs.filter(end_date__lte=loan_end_date)
                if pay_period_id:
                    skipped_past_periods_qs = skipped_past_periods_qs.filter(end_date__lt=selected_period.start_date)

                skipped_past_periods = {p.id: p for p in skipped_past_periods_qs}

                # Merge repayments and skipped periods into a single sorted event list
                events = []
                for repayment in past_repayments:
                    events.append(('repayment', repayment.repayment_date, repayment))
                for period in skipped_past_periods.values():
                    events.append(('skipped', period.end_date, period))
                events.sort(key=lambda x: x[1])

                if events:
                    past_label = Table([[Paragraph("<b>Past Repayments:</b>", cell_style)]], colWidths=[10.1*inch])
                    past_label.setStyle(TableStyle([
                        ('LEFTPADDING', (0, 0), (-1, -1), 0),
                        ('BOTTOMPADDING', (0, 0), (-1, -1), 2),
                    ]))
                    story.append(past_label)

                    repayment_data = [[
                        Paragraph('<b>S/N</b>', header_style_center),
                        Paragraph('<b>Pay Period</b>', header_style_center),
                        Paragraph('<b>Date</b>', header_style_center),
                        Paragraph('<b>Principal</b>', header_style_center),
                        Paragraph('<b>Interest</b>', header_style_center),
                        Paragraph('<b>Amount Paid</b>', header_style_center),
                        Paragraph('<b>Balance After</b>', header_style_center),
                        Paragraph('<b>Note</b>', header_style_center),
                    ]]

                    skipped_row_indices = []  # track which rows are skipped for styling
                    running_balance = loan.loan_amount
                    idx = 0
                    for event_type, event_date, obj in events:
                        idx += 1
                        row_index = idx  # 1-based data rows, header is row 0
                        if event_type == 'repayment':
                            running_balance -= obj.principal_amount
                            repayment_data.append([
                                Paragraph(str(idx), cell_style_center),
                                Paragraph(obj.pay_period.period_name if obj.pay_period else 'Manual', cell_style),
                                Paragraph(obj.repayment_date.strftime('%Y-%m-%d'), cell_style_center),
                                Paragraph(f"{obj.principal_amount:,.2f}", cell_style_right),
                                Paragraph(f"{obj.interest_amount:,.2f}", cell_style_right),
                                Paragraph(f"{obj.amount_paid:,.2f}", cell_style_right),
                                Paragraph(f"{max(running_balance, 0):,.2f}", cell_style_right),
                                Paragraph('', cell_style_center),
                            ])
                        else:  # skipped
                            skipped_row_indices.append(row_index)
                            repayment_data.append([
                                Paragraph(str(idx), cell_style_center),
                                Paragraph(obj.period_name, cell_style),
                                Paragraph(obj.end_date.strftime('%Y-%m-%d'), cell_style_center),
                                Paragraph('-', cell_style_center),
                                Paragraph('-', cell_style_center),
                                Paragraph('-', cell_style_center),
                                Paragraph(f"{max(running_balance, 0):,.2f}", cell_style_right),
                                Paragraph('<font color="red"><b>SKIPPED</b></font>', cell_style_center),
                            ])

                    repayment_table = Table(
                        repayment_data,
                        colWidths=[0.5*inch, 1.9*inch, 1.2*inch, 1.2*inch, 1.2*inch, 1.4*inch, 1.4*inch, 0.9*inch]
                    )

                    table_style_cmds = [
                        ('BACKGROUND', (0, 0), (-1, 0), colors.gray),
                        ('TEXTCOLOR', (0, 0), (-1, 0), colors.white),
                        ('GRID', (0, 0), (-1, -1), 0.5, colors.black),
                        ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
                        ('FONTNAME', (0, 0), (-1, 0), 'Helvetica-Bold'),
                        ('FONTSIZE', (0, 0), (-1, 0), 8),
                    ]
                    # Highlight skipped rows in light yellow
                    for row_idx in skipped_row_indices:
                        table_style_cmds.append(('BACKGROUND', (0, row_idx), (-1, row_idx), colors.lightyellow))

                    repayment_table.setStyle(TableStyle(table_style_cmds))

                    story.append(repayment_table)
                    story.append(Spacer(1, 10))
            
            # Upcoming/Current Period Payments
            if loan.status in ['ACTIVE', 'APPROVED'] and loan.remaining_balance > 0:
                remaining_installments = loan.total_installments - repayments.count()
                if remaining_installments > 0:
                    last_repayment = repayments.last()
                    next_start_date = last_repayment.repayment_date if last_repayment else loan.repayment_start_date
                    
                    if pay_period_id:
                        # Wrap label in table to align with upcoming_table
                        upcoming_label_text = f"<b>To be paid in {selected_period.period_name}:</b>"
                    else:
                        upcoming_label_text = "<b>Upcoming Repayments:</b>"
                    
                    upcoming_label = Table([[Paragraph(upcoming_label_text, cell_style)]], colWidths=[10.1*inch])
                    upcoming_label.setStyle(TableStyle([
                        ('LEFTPADDING', (0, 0), (-1, -1), 0),
                        ('BOTTOMPADDING', (0, 0), (-1, -1), 2),
                    ]))
                    story.append(upcoming_label)
                    
                    if pay_period_id:
                        future_pay_periods = PayPeriod.objects.filter(
                            company=company,
                            id=pay_period_id
                        ).exclude(id__in=skipped_only_ids)
                        projected_balance = loan.loan_amount
                        for repayment in repayments:
                            projected_balance -= repayment.principal_amount
                    else:
                        future_pay_periods = PayPeriod.objects.filter(
                            company=company,
                            end_date__gte=next_start_date
                        ).exclude(id__in=skipped_only_ids).order_by('start_date')[:remaining_installments]
                        projected_balance = loan.remaining_balance
                    
                    upcoming_data = [[
                        Paragraph('<b>S/N</b>', header_style_center),
                        Paragraph('<b>Pay Period</b>', header_style_center),
                        Paragraph('<b>Expected Date</b>', header_style_center),
                        Paragraph('<b>Principal</b>', header_style_center),
                        Paragraph('<b>Interest</b>', header_style_center),
                        Paragraph('<b>Expected Amount</b>', header_style_center),
                        Paragraph('<b>Remaining Balance</b>', header_style_center),
                    ]]
                    
                    payment_counter = 0
                    for period in future_pay_periods:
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
                            
                            upcoming_data.append([
                                Paragraph(str(payment_counter), cell_style_center),
                                Paragraph(period.period_name, cell_style),
                                Paragraph(period.end_date.strftime('%Y-%m-%d'), cell_style_center),
                                Paragraph(f"{principal_amount:,.2f}", cell_style_right),
                                Paragraph(f"{interest_amount:,.2f}", cell_style_right),
                                Paragraph(f"{installment_amt:,.2f}", cell_style_right),
                                Paragraph(f"{max(projected_balance, 0):,.2f}", cell_style_right),
                            ])
                    
                    if len(upcoming_data) > 1:
                        upcoming_table = Table(upcoming_data, colWidths=[0.6*inch, 2.2*inch, 1.3*inch, 1.3*inch, 1.3*inch, 1.7*inch, 1.7*inch])
                        upcoming_table.setStyle(TableStyle([
                            ('BACKGROUND', (0, 0), (-1, 0), colors.lightblue),
                            ('TEXTCOLOR', (0, 0), (-1, 0), colors.white),
                            ('GRID', (0, 0), (-1, -1), 0.5, colors.black),
                            ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
                            ('FONTNAME', (0, 0), (-1, 0), 'Helvetica-Bold'),
                            ('FONTSIZE', (0, 0), (-1, 0), 8),
                        ]))
                        
                        story.append(upcoming_table)

            story.append(Spacer(1, 20))
            story.append(Paragraph('_' * 70, ParagraphStyle('Sep', parent=styles['Normal'], fontSize=8, textColor=colors.grey, alignment=1)))
            story.append(Spacer(1, 20))
        
        doc.build(story, canvasmaker=lambda *args, **kwargs: NumberedCanvas(*args, request=self.request, **kwargs))
        
        buffer.seek(0)
        response = HttpResponse(buffer.getvalue(), content_type='application/pdf')
        filename = f'{company.name}_Loan_Period_Details_{localtime(now()).strftime("%Y%m%d_%H%M%S")}.pdf'
        response['Content-Disposition'] = f'attachment; filename="{filename}"'
        
        return response

    def export_employee_loan_period_details_excel(self, company, employee_id=None, status_filter=None, location_id=None, pay_period_id=None):
    
        queryset, selected_period = self.get_loan_periodic_breakdown(
            company, employee_id, status_filter, location_id, pay_period_id
        )
        
        wb = Workbook()
        wb.remove(wb.active)
        
        header_font = Font(bold=True, color="FFFFFF", size=11)
        header_fill = PatternFill(start_color="00B050", end_color="00B050", fill_type="solid")
        header_alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)

        title_font = Font(bold=True, size=14)
        title_alignment = Alignment(horizontal="center", vertical="center")

        border = Border(
            left=Side(style='thin'),
            right=Side(style='thin'),
            top=Side(style='thin'),
            bottom=Side(style='thin')
        )
        
        # Summary sheet for selected pay period
        if pay_period_id and queryset.exists():
            ws_summary = wb.create_sheet(title="Summary")
            
            ws_summary.merge_cells('A1:H1')
            ws_summary['A1'] = f"{company.name.upper()} - Loan Deductions Summary"
            ws_summary['A1'].font = title_font
            ws_summary['A1'].alignment = title_alignment
            
            ws_summary.merge_cells('A2:H2')
            ws_summary['A2'] = f"For Pay Period: {selected_period.period_name}"
            ws_summary['A2'].alignment = Alignment(horizontal="center")
            
            current_row = 4
            
            summary_headers = ['S/N', 'Name (ID)', 'Designation', 'Department', 'Loan Date', 'Loan Amount', 'Total Paid', 'Amount to Adjust']
            for col, header in enumerate(summary_headers, start=1):
                cell = ws_summary.cell(row=current_row, column=col, value=header)
                cell.font = header_font
                cell.fill = header_fill
                cell.alignment = header_alignment
                cell.border = border
            current_row += 1
            
            total_adjustment = 0
            for idx, loan in enumerate(queryset, start=1):
                employee = loan.employee
                
                # Calculate amount to be adjusted in this period
                repayments = loan.repayments.all()
                projected_balance = loan.loan_amount
                for repayment in repayments:
                    projected_balance -= repayment.principal_amount
                
                installment_amt = min(loan.installment_amount, projected_balance)
                total_adjustment += installment_amt
                
                summary_data = [
                    idx,
                    f"{employee.employee_full_name()} ({employee.employee_id})",
                    employee.employee_designation.title if employee.employee_designation else 'N/A',
                    employee.employee_department.name if employee.employee_department else 'N/A',
                    loan.loan_date.strftime('%Y-%m-%d'),
                    float(loan.loan_amount),
                    float(loan.total_paid),
                    float(installment_amt)
                ]
                
                for col, value in enumerate(summary_data, start=1):
                    cell = ws_summary.cell(row=current_row, column=col, value=value)
                    cell.border = border
                    if col in [6, 7, 8]:
                        cell.number_format = '#,##0.00'
                        cell.alignment = Alignment(horizontal="right")
                    elif col == 1:
                        cell.alignment = Alignment(horizontal="center")
                    else:
                        cell.alignment = Alignment(horizontal="left")
                current_row += 1
            
            # Total row
            for col in range(1, 7):
                cell = ws_summary.cell(row=current_row, column=col, value='')
                cell.border = border
                cell.fill = PatternFill(start_color="D9D9D9", end_color="D9D9D9", fill_type="solid")
            
            cell = ws_summary.cell(row=current_row, column=7, value='Total:')
            cell.font = Font(bold=True)
            cell.border = border
            cell.fill = PatternFill(start_color="D9D9D9", end_color="D9D9D9", fill_type="solid")
            cell.alignment = Alignment(horizontal="right")
            
            cell = ws_summary.cell(row=current_row, column=8, value=float(total_adjustment))
            cell.font = Font(bold=True)
            cell.border = border
            cell.fill = PatternFill(start_color="D9D9D9", end_color="D9D9D9", fill_type="solid")
            cell.number_format = '#,##0.00'
            cell.alignment = Alignment(horizontal="right")
            
            summary_column_widths = {
                'A': 8,
                'B': 30,
                'C': 20,
                'D': 20,
                'E': 15,
                'F': 15,
                'G': 15,
                'H': 18
            }
            
            for col_letter, width in summary_column_widths.items():
                ws_summary.column_dimensions[col_letter].width = width
        
        # Individual employee sheets
        for loan in queryset:
            employee = loan.employee

            sheet_name = f"{employee.employee_full_name()}({employee.employee_id})"[:31]
            ws = wb.create_sheet(title=sheet_name)

            current_row = 1

            ws.merge_cells('A1:G1')
            ws['A1'] = f"{company.name.upper()} - Employee Loan Period Details"
            ws['A1'].font = title_font
            ws['A1'].alignment = title_alignment

            filter_info_sheet = f"Generated: {localtime(now()).strftime('%Y-%m-%d %H:%M:%S')}"
            filter_info_sheet += f" | Employee: {employee.employee_full_name()} ({employee.employee_id})"
            if status_filter:
                filter_info_sheet += f" | Status: {status_filter}"
            if pay_period_id:
                filter_info_sheet += f" | For Pay Period: {selected_period.period_name}"

            ws.merge_cells('A2:G2')
            ws['A2'] = filter_info_sheet
            ws['A2'].alignment = Alignment(horizontal="center")            

            current_row = 4

            ws.merge_cells(f'A{current_row}:G{current_row}')
            ws[f'A{current_row}'] = f"{employee.employee_full_name()} ({employee.employee_id}) - {employee.employee_department.name if employee.employee_department else 'N/A'}"
            ws[f'A{current_row}'].font = Font(bold=True, size=12, color="FFFFFF")
            ws[f'A{current_row}'].fill = PatternFill(start_color="4472C4", end_color="4472C4", fill_type="solid")
            ws[f'A{current_row}'].alignment = Alignment(horizontal="center")
            current_row += 1
            
            loan_headers = ['Loan Type', 'Loan Date', 'Loan Amount', 'Interest Rate', 'Total Paid', 'Remaining Balance', 'Status']
            for col, header in enumerate(loan_headers, start=1):
                cell = ws.cell(row=current_row, column=col, value=header)
                cell.font = header_font
                cell.fill = header_fill
                cell.alignment = header_alignment
                cell.border = border
            current_row += 1

            loan_data = [
                loan.loan_type.loan_name,
                loan.loan_date.strftime('%Y-%m-%d'),
                float(loan.loan_amount),
                f"{loan.interest_rate}%",
                float(loan.total_paid),
                float(loan.remaining_balance),
                loan.get_status_display()
            ]

            for col, value in enumerate(loan_data, start=1):
                cell = ws.cell(row=current_row, column=col, value=value)
                cell.border = border
                if col in [3, 5, 6]:
                    cell.number_format = '#,##0.00'
                    cell.alignment = Alignment(horizontal="right")
                else:
                    cell.alignment = Alignment(horizontal="center")
            current_row += 2
            
            repayments = loan.repayments.all()

            skipped_pay_period_ids = set(
                PayrollRun.objects.filter(
                    skip_loan_for_employee=True,
                    skip_loan_for_employees=employee
                ).values_list('pay_period_id', flat=True)
            )
            repaid_pay_period_ids = set(repayments.values_list('pay_period_id', flat=True))
            skipped_only_ids = skipped_pay_period_ids - repaid_pay_period_ids
            
            # Past Repayments
            past_repayments = repayments
            if pay_period_id:
                past_repayments = repayments.filter(pay_period__end_date__lt=selected_period.start_date)
            
            skipped_pay_period_ids = set(
                PayrollRun.objects.filter(
                    skip_loan_for_employee=True,
                    skip_loan_for_employees=employee
                ).values_list('pay_period_id', flat=True)
            )
            repaid_pay_period_ids = set(past_repayments.values_list('pay_period_id', flat=True))

            last_repayment = repayments.order_by('repayment_date').last()
            loan_end_date = last_repayment.repayment_date if last_repayment else None

            if not skipped_only_ids or not loan.repayment_start_date:
                skipped_past_periods_qs = PayPeriod.objects.none()
            else:
                skipped_past_periods_qs = PayPeriod.objects.filter(
                    id__in=skipped_only_ids,
                    company=company,
                    end_date__gte=loan.repayment_start_date,
                )
            # Only cap the upper bound for completed loans — active/approved loans
            # can still have skipped periods beyond the last repayment date
            if loan.status == 'COMPLETED' and loan_end_date:
                skipped_past_periods_qs = skipped_past_periods_qs.filter(end_date__lte=loan_end_date)
            if pay_period_id:
                skipped_past_periods_qs = skipped_past_periods_qs.filter(end_date__lt=selected_period.start_date)

            # Merge repayments and skipped periods into sorted event list
            events = []
            for repayment in past_repayments:
                events.append(('repayment', repayment.repayment_date, repayment))
            for period in skipped_past_periods_qs:
                events.append(('skipped', period.end_date, period))
            events.sort(key=lambda x: x[1])

            if events:
                ws[f'A{current_row}'] = "Past Repayments"
                ws[f'A{current_row}'].font = Font(bold=True, size=11)
                current_row += 1

                repayment_headers = ['S/N', 'Pay Period', 'Repayment Date', 'Principal', 'Interest', 'Amount Paid', 'Balance After', 'Note']
                for col, header in enumerate(repayment_headers, start=1):
                    cell = ws.cell(row=current_row, column=col, value=header)
                    cell.font = Font(bold=True, color="FFFFFF")
                    cell.fill = PatternFill(start_color="808080", end_color="808080", fill_type="solid")
                    cell.alignment = header_alignment
                    cell.border = border
                current_row += 1

                running_balance = loan.loan_amount
                skipped_fill = PatternFill(start_color="FFFF99", end_color="FFFF99", fill_type="solid")

                for idx, (event_type, event_date, obj) in enumerate(events, start=1):
                    if event_type == 'repayment':
                        running_balance -= obj.principal_amount
                        row_values = [
                            idx,
                            obj.pay_period.period_name if obj.pay_period else 'Manual',
                            obj.repayment_date.strftime('%Y-%m-%d'),
                            float(obj.principal_amount),
                            float(obj.interest_amount),
                            float(obj.amount_paid),
                            float(max(running_balance, 0)),
                            ''
                        ]
                        is_skipped = False
                    else:  # skipped
                        row_values = [
                            idx,
                            obj.period_name,
                            obj.end_date.strftime('%Y-%m-%d'),
                            '-', '-', '-',
                            float(max(running_balance, 0)),
                            'SKIPPED'
                        ]
                        is_skipped = True

                    for col, value in enumerate(row_values, start=1):
                        cell = ws.cell(row=current_row, column=col, value=value)
                        cell.border = border
                        if is_skipped:
                            cell.fill = skipped_fill
                            if col == 8:
                                cell.font = Font(bold=True, color="FF0000")
                                cell.alignment = Alignment(horizontal="center")
                            else:
                                cell.alignment = Alignment(horizontal="center")
                        elif col in [4, 5, 6, 7]:
                            cell.number_format = '#,##0.00'
                            cell.alignment = Alignment(horizontal="right")
                        else:
                            cell.alignment = Alignment(horizontal="center")
                    current_row += 1

                current_row += 1
            
            # Upcoming/Current Period Payments
            if loan.status in ['ACTIVE', 'APPROVED'] and loan.remaining_balance > 0:
                remaining_installments = loan.total_installments - repayments.count()
                if remaining_installments > 0:
                    last_repayment = repayments.last()
                    next_start_date = last_repayment.repayment_date if last_repayment else loan.repayment_start_date
                    
                    if pay_period_id:
                        ws[f'A{current_row}'] = f"To be paid in {selected_period.period_name}"
                        future_pay_periods = PayPeriod.objects.filter(
                            company=company,
                            id=pay_period_id
                        ).exclude(id__in=skipped_only_ids)
                        projected_balance = loan.loan_amount
                        for repayment in repayments:
                            projected_balance -= repayment.principal_amount
                    else:
                        ws[f'A{current_row}'] = "Upcoming Repayments"
                        future_pay_periods = PayPeriod.objects.filter(
                            company=company,
                            end_date__gte=next_start_date
                        ).exclude(id__in=skipped_only_ids).order_by('start_date')[:remaining_installments]
                        projected_balance = loan.remaining_balance
                    
                    ws[f'A{current_row}'].font = Font(bold=True, size=11)
                    current_row += 1
                    
                    upcoming_headers = ['S/N', 'Pay Period', 'Expected Date', 'Principal', 'Interest', 'Expected Amount', 'Remaining Balance']
                    for col, header in enumerate(upcoming_headers, start=1):
                        cell = ws.cell(row=current_row, column=col, value=header)
                        cell.font = Font(bold=True, color="FFFFFF")
                        cell.fill = PatternFill(start_color="00B0F0", end_color="00B0F0", fill_type="solid")
                        cell.alignment = header_alignment
                        cell.border = border
                    current_row += 1
                    
                    payment_counter = 0
                    for period in future_pay_periods:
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
                            
                            upcoming_data = [
                                payment_counter,
                                period.period_name,
                                period.end_date.strftime('%Y-%m-%d'),
                                float(principal_amount),
                                float(interest_amount),
                                float(installment_amt),
                                float(max(projected_balance, 0))
                            ]
                            
                            for col, value in enumerate(upcoming_data, start=1):
                                cell = ws.cell(row=current_row, column=col, value=value)
                                cell.border = border
                                if col in [4, 5, 6, 7]:
                                    cell.number_format = '#,##0.00'
                                    cell.alignment = Alignment(horizontal="right")
                                else:
                                    cell.alignment = Alignment(horizontal="center")
                            current_row += 1
            
            column_widths = {
                    'A': 20, 'B': 18, 'C': 15,
                    'D': 12, 'E': 12, 'F': 15, 'G': 15, 'H': 12
                }
                            
            for col_letter, width in column_widths.items():
                ws.column_dimensions[col_letter].width = width
        
        buffer = io.BytesIO()
        wb.save(buffer)
        
        buffer.seek(0)
        response = HttpResponse(
            buffer.getvalue(),
            content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'
        )
        filename = f'{company.name}_Loan_Period_Details_{localtime(now()).strftime("%Y%m%d_%H%M%S")}.xlsx'
        response['Content-Disposition'] = f'attachment; filename="{filename}"'
        
        return response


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