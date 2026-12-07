from decimal import Decimal, ROUND_HALF_UP,ROUND_CEILING
from django.utils import timezone
from django.db.models import Q
from service_payroll.models import TaxBracket,PayrollSettings
from business_company.models import Company
from employee.models import CompanyTermination,EmployeePersonalInformation
from datetime import date
from dateutil.relativedelta import relativedelta
from reportlab.platypus import Image
import os,ast,re
import pandas as pd
from django.http import HttpResponse
from reportlab.lib import colors
from utils.storage_helpers import field_file_exists, read_field_file

class TaxCalculationService:
    """Service class for tax calculations using tax brackets"""
    
    @staticmethod
    def get_applicable_tax_brackets(company, calculation_date=None):
        """
        Get applicable tax brackets for a company on a specific date
        
        Args:
            company: Company instance or ID
            calculation_date: Date for which to get brackets (default: today)
        
        Returns:
            QuerySet of applicable tax brackets ordered by min_amount
        """
        if calculation_date is None:
            # `localdate()`, not `now().date()`. USE_TZ is on and TIME_ZONE is Asia/Dhaka,
            # so `timezone.now()` is UTC and taking `.date()` off it yields *yesterday*
            # between 18:00 and midnight local — six hours a day in which a bracket an
            # operator had just made effective "today" matched nothing, and payroll
            # calculated with no tax brackets at all.
            calculation_date = timezone.localdate()
        
        # Handle company ID
        if isinstance(company, int):
            company_id = company
        else:
            company_id = company.id
        
        # Get active tax brackets for the company that are effective on the calculation date
        tax_brackets = TaxBracket.objects.filter(
            company_id=company_id,
            is_active=True,
            effective_from__lte=calculation_date
        ).filter(
            Q(effective_to__gte=calculation_date) | Q(effective_to__isnull=True)
        ).order_by('min_amount')
        
        return tax_brackets
    
    @staticmethod
    def calculate_exemption_amount(company,net_salary):

        payroll_settings = PayrollSettings.objects.get(company=company)
        if payroll_settings.exemption_type == "FIXED":
            return payroll_settings.exemption_amount
        else:
            return Decimal((payroll_settings.exemption_amount * net_salary)/100) 

    @staticmethod
    def calculate_fiscal_year_amount(company, monthly_salary, employee, pay_period):
        payroll_settings = PayrollSettings.objects.get(company=company)

        # These are the fiscal year boundary definitions
        fiscal_start_template = payroll_settings.fiscal_start  # June 1
        fiscal_end_template = payroll_settings.fiscal_end      # July 31 (next year)

        joining_date = employee.employee_joining_date
        pay_period_date = pay_period.start_date

        def get_current_fiscal_year():
            """
            Get the current fiscal year from settings
            Returns the actual fiscal year dates from payroll settings
            """
            return fiscal_start_template, fiscal_end_template

        def is_date_in_current_fiscal_year(reference_date):
            """
            Check if a date falls within the current fiscal year from settings
            """
            current_fy_start, current_fy_end = get_current_fiscal_year()
            return current_fy_start <= reference_date <= current_fy_end

        def get_fiscal_year_for_joining_date(joining_date):
            """
            Determine fiscal year for joining date
            If joining date is in current fiscal year, return current fiscal year
            Otherwise, calculate the fiscal year it belongs to
            """
            if is_date_in_current_fiscal_year(joining_date):
                return get_current_fiscal_year()
            
            # For dates outside current fiscal year, calculate dynamically
            ref_year = joining_date.year
            ref_month = joining_date.month
            
            fiscal_start_month = fiscal_start_template.month  # 6 (June)
            fiscal_start_day = fiscal_start_template.day      # 1
            fiscal_end_month = fiscal_end_template.month      # 7 (July) 
            fiscal_end_day = fiscal_end_template.day          # 31
            
            if ref_month >= fiscal_start_month:
                fy_start = date(ref_year, fiscal_start_month, fiscal_start_day)
                fy_end = date(ref_year + 1, fiscal_end_month, fiscal_end_day)
            else:
                fy_start = date(ref_year - 1, fiscal_start_month, fiscal_start_day)
                fy_end = date(ref_year, fiscal_end_month, fiscal_end_day)
            
            return fy_start, fy_end

        def get_active_payroll_period(fiscal_year_start, fiscal_year_end):
            """
            Get the active payroll period (August 1 to July 31 = 12 months)
            For fiscal year June 1, 2024 to July 31, 2025:
            Active period is August 1, 2024 to July 31, 2025
            """

            active_start = fiscal_year_start  
            active_end = fiscal_year_end 
            
            return active_start, active_end

        # Check if employee has approved termination
        termination = (CompanyTermination.objects
                    .filter(employee=employee, status='approved')
                    .order_by('-effective_date')
                    .first())

        # Get current fiscal year from settings
        current_fiscal_start, current_fiscal_end = get_current_fiscal_year()
        
        # Get fiscal year for joining date
        joining_fiscal_start, joining_fiscal_end = get_fiscal_year_for_joining_date(joining_date)
        
        # For pay period, always use current fiscal year (since we're calculating for current payroll)
        payperiod_fiscal_start, payperiod_fiscal_end = current_fiscal_start, current_fiscal_end

        # Get active payroll periods (always based on current fiscal year)
        payperiod_active_start, payperiod_active_end = get_active_payroll_period(payperiod_fiscal_start, payperiod_fiscal_end)

        # Determine the calculation period and months
        if joining_fiscal_start == payperiod_fiscal_start:
            # Employee joined in the same fiscal year as current pay period
            # Calculate prorated amount from joining month to end of fiscal year
            
            period_start = date(joining_date.year, joining_date.month, 1)  # First day of joining month
            period_end = payperiod_fiscal_end  # July 31 (end of fiscal year)
            
            # Handle termination
            if termination:
                if is_date_in_current_fiscal_year(termination.last_working_day):
                    # Termination in current fiscal year - use earlier of termination date or fiscal year end
                    period_end = min(termination.last_working_day, payperiod_fiscal_end)
            
            calculation_type = "joined_in_current_fiscal_year_prorated"
            
        else:
            # Employee joined in a previous fiscal year
            # Use full current active payroll period (August 1 to July 31 = 12 months)
            
            period_start = payperiod_active_start  # August 1
            period_end = payperiod_active_end      # July 31
            
            # Handle termination
            if termination:
                if is_date_in_current_fiscal_year(termination.last_working_day):
                    # Termination in current fiscal year - prorate to termination date
                    period_end = min(termination.last_working_day, payperiod_active_end)
            
            calculation_type = "subsequent_fiscal_year_full"

        # Calculate months between period start and end
        months_diff = relativedelta(period_end, period_start)
        
        # Calculate total months (inclusive)
        total_months = months_diff.years * 12 + months_diff.months
        
        # Add 1 for inclusive counting if end day is >= start day
        if period_end.day >= period_start.day:
            total_months += 1
        
        months_in_fiscal = total_months

        fiscal_year_amount = monthly_salary * months_in_fiscal

        return {
            'months_in_fiscal_year': months_in_fiscal,
            'fiscal_year_amount': Decimal(fiscal_year_amount).quantize(Decimal('1'), rounding=ROUND_HALF_UP),
            'fiscal_year_start': period_start,
            'fiscal_year_end': period_end,
            'joining_date': joining_date,
            'calculation_type': calculation_type,
            'termination_applied': termination is not None,
            'termination_last_working_day': termination.last_working_day if termination else None,
            'payperiod_fiscal_year': f"{payperiod_fiscal_start} to {payperiod_fiscal_end}",
            'joining_fiscal_year': f"{joining_fiscal_start} to {joining_fiscal_end}",
            'payperiod_active_period': f"{payperiod_active_start} to {payperiod_active_end}",
            'debug_info': {
                'period_calculation': f"{period_start} to {period_end}",
                'same_fiscal_year': joining_fiscal_start == payperiod_fiscal_start,
                'fiscal_template': f"{fiscal_start_template} to {fiscal_end_template}",
                'active_vs_fiscal': f"Fiscal: {payperiod_fiscal_start} to {payperiod_fiscal_end}, Active: {payperiod_active_start} to {payperiod_active_end}"
            }
        }

    @staticmethod
    def calculate_progressive_tax(employee,net_amount, company):
        bracket_breakdown = []

        try:
            if isinstance(company, int):
                company = Company.objects.get(id=company)
        except Company.DoesNotExist:
            return {
                'total_tax': Decimal('0.00'),
                'bracket_breakdown': bracket_breakdown
            }
        
        try:
            gender = EmployeePersonalInformation.objects.get(employee_id=employee).employee_gender
            tax_brackets = TaxBracket.objects.filter(company=company,gender=gender).order_by('min_amount')
        except:
            tax_brackets = TaxBracket.objects.filter(company=company,gender="male").order_by('min_amount')

        tax_brackets = list(tax_brackets)
        if not tax_brackets:
            raise ValueError(f"No tax brackets configured for company {company}")

        total_tax = Decimal('0.00')
        remaining_amount = Decimal(str(net_amount))
        processed_amount = Decimal('0.00')  # Track how much we've processed

        i = 0
        while remaining_amount > 0:
            if i >= len(tax_brackets):
                raise ValueError(
                    f"Tax brackets for company {company} do not cover the full income range "
                    f"(processed {processed_amount}, remaining {remaining_amount})"
                )
            bracket = tax_brackets[i]
            min_amt = Decimal(str(bracket.min_amount))
            if i == 0:
                min_amt += Decimal('1.00')
            max_amt = Decimal(str(bracket.max_amount)) if bracket.max_amount is not None else None
            rate = Decimal(str(bracket.tax_rate))

            # Calculate the actual bracket size correctly
            if max_amt is None:
                # Unlimited bracket - tax all remaining amount
                taxable_amount = remaining_amount
            else:
                # Calculate bracket size from the previous processed amount
                bracket_size = (max_amt - min_amt) + Decimal('1.00')
                if remaining_amount > bracket_size:
                    taxable_amount = bracket_size
                else:
                    taxable_amount = remaining_amount

            tax_amount = (taxable_amount * rate / 100).quantize(Decimal('1.'), rounding=ROUND_CEILING)
            total_tax += tax_amount

            bracket_breakdown.append({
                'bracket_id': bracket.id,
                'bracket_name': bracket.bracket_name,
                'min_amount': processed_amount,  # Use actual processed amount
                'max_amount': max_amt,
                'tax_rate': rate,
                'taxable_amount': taxable_amount,
                'tax_amount': tax_amount
            })

            remaining_amount -= taxable_amount
            processed_amount += taxable_amount
            if max_amt:
                i += 1

        return {
            'total_tax': total_tax,
            'bracket_breakdown': bracket_breakdown
        }

    
    @staticmethod
    def validate_tax_bracket_structure(company, exclude_bracket_id=None):
        """
        Validate the tax bracket structure for a company
        
        Args:
            company: Company instance or ID
            exclude_bracket_id: Bracket ID to exclude from validation (for updates)
        
        Returns:
            dict: {
                'is_valid': bool,
                'errors': list of error messages,
                'warnings': list of warning messages
            }
        """
        if isinstance(company, int):
            company_id = company
        else:
            company_id = company.id
        
        queryset = TaxBracket.objects.filter(
            company_id=company_id,
            is_active=True
        ).order_by('min_amount')
        
        if exclude_bracket_id:
            queryset = queryset.exclude(id=exclude_bracket_id)
        
        errors = []
        warnings = []
        
        brackets = list(queryset)
        
        if not brackets:
            warnings.append("No active tax brackets found for this company")
            return {
                'is_valid': True,
                'errors': errors,
                'warnings': warnings
            }
        
        # Check for gaps and overlaps
        for i, bracket in enumerate(brackets):
            # Check if first bracket starts at 0
            if i == 0 and bracket.min_amount > 0:
                warnings.append(f"Tax bracket structure doesn't start at 0. Income below {bracket.min_amount} will not be taxed.")
            
            # Check for overlaps with next bracket
            if i < len(brackets) - 1:
                next_bracket = brackets[i + 1]
                
                if bracket.max_amount is None:
                    errors.append(f"Bracket '{bracket.bracket_name}' has no maximum amount but is not the highest bracket")
                elif bracket.max_amount >= next_bracket.min_amount:
                    errors.append(f"Bracket '{bracket.bracket_name}' overlaps with '{next_bracket.bracket_name}'")
                elif bracket.max_amount < next_bracket.min_amount - Decimal('0.01'):
                    gap_start = bracket.max_amount + Decimal('0.01')
                    gap_end = next_bracket.min_amount - Decimal('0.01')
                    warnings.append(f"Gap in tax brackets between {gap_start} and {gap_end}")
        
        # Check if highest bracket has no max amount
        if brackets and brackets[-1].max_amount is not None:
            warnings.append("Highest tax bracket should typically have no maximum amount")
        
        return {
            'is_valid': len(errors) == 0,
            'errors': errors,
            'warnings': warnings
        }


class TaxBracketReportService:
    """Service class for generating tax bracket reports"""
    
    @staticmethod
    def generate_tax_calculation_preview(gross_amounts, company, calculation_date=None):
        """
        Generate tax calculation preview for multiple gross amounts
        
        Args:
            gross_amounts: List of amounts to calculate tax for
            company: Company instance or ID
            calculation_date: Date for calculation
        
        Returns:
            list: Tax calculations for each amount
        """
        results = []
        
        for amount in gross_amounts:
            calculation = TaxCalculationService.calculate_progressive_tax(
                amount, company, calculation_date
            )
            results.append({
                'gross_amount': Decimal(str(amount)),
                'net_amount': Decimal(str(amount)) - calculation['total_tax'],
                **calculation
            })
        
        return results
    
    @staticmethod
    def get_company_tax_summary(company, calculation_date=None):
        """
        Get a summary of tax brackets for a company
        
        Args:
            company: Company instance or ID
            calculation_date: Date for calculation
        
        Returns:
            dict: Tax bracket summary
        """
        tax_brackets = TaxCalculationService.get_applicable_tax_brackets(company, calculation_date)
        
        if not tax_brackets.exists():
            return {
                'company': company.name if hasattr(company, 'name') else 'Unknown',
                'total_brackets': 0,
                'min_rate': None,
                'max_rate': None,
                'brackets': []
            }
        
        brackets_data = []
        rates = []
        
        for bracket in tax_brackets:
            rates.append(bracket.tax_rate)
            brackets_data.append({
                'id': bracket.id,
                'name': bracket.bracket_name,
                'min_amount': bracket.min_amount,
                'max_amount': bracket.max_amount,
                'rate': bracket.tax_rate,
                'effective_from': bracket.effective_from,
                'effective_to': bracket.effective_to
            })
        
        return {
            'company': company.name if hasattr(company, 'name') else 'Unknown',
            'total_brackets': len(brackets_data),
            'min_rate': min(rates) if rates else None,
            'max_rate': max(rates) if rates else None,
            'brackets': brackets_data
        }

class TaxDataExportService:
    """Service class for exporting tax data"""
    
    def _export_tax_excel(self,data, filename_base, totals_data=None, export_type='fiscal_year'):
        """Export tax data to Excel format"""
        response = HttpResponse(
            content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'
        )
        response['Content-Disposition'] = f'attachment; filename="{filename_base}.xlsx"'
        
        with pd.ExcelWriter(response, engine='openpyxl') as writer:
            from openpyxl.styles import PatternFill, Font, Alignment, Border, Side
            from openpyxl.utils import get_column_letter
            
            # Header styling
            header_fill = PatternFill(start_color='00B050', end_color='00B050', fill_type='solid')
            header_font = Font(color='FFFFFF', bold=True)
            
            if export_type == 'employee_details':
                # Employee Details - Multiple sheets
                
                # Tax Breakdown Sheet
                if data.get('tax_breakdown'):
                    tax_df = pd.DataFrame(data['tax_breakdown'])
                    tax_df.to_excel(writer, sheet_name='Tax Breakdown', index=False)
                    tax_worksheet = writer.sheets['Tax Breakdown']
                    
                    # Apply header styling
                    for cell in tax_worksheet[1]:
                        cell.fill = header_fill
                        cell.font = header_font
                    
                    # Add summary at top
                    tax_worksheet.insert_rows(1, 5)
                    tax_worksheet['A1'] = 'EMPLOYEE TAX DETAILS'
                    tax_worksheet['A1'].font = Font(bold=True, size=14)
                    tax_worksheet['A2'] = f'Employee: {totals_data["employee_name"]} ({totals_data["employee_id"]})'
                    tax_worksheet['A3'] = f'Payroll Run: {totals_data["payroll_run_name"]}'
                    tax_worksheet['A4'] = f'Pay Period: {totals_data["pay_period"]}'
                    
                    # Move data down and reapply header styling
                    for cell in tax_worksheet[6]:
                        cell.fill = header_fill
                        cell.font = header_font
                
                # Detailed Tax Sheet
                if data.get('detailed_tax'):
                    detailed_df = pd.DataFrame(data['detailed_tax'])
                    detailed_df.to_excel(writer, sheet_name='Detailed Calculation', index=False)
                    detailed_worksheet = writer.sheets['Detailed Calculation']
                    
                    for cell in detailed_worksheet[1]:
                        cell.fill = header_fill
                        cell.font = header_font
                
                # Summary Sheet
                summary_data = [
                    ['Employee ID', totals_data['employee_id']],
                    ['Employee Name', totals_data['employee_name']],
                    ['Payroll Run', totals_data['payroll_run_name']],
                    ['Pay Period', totals_data['pay_period']],
                    ['Net Salary', totals_data['net_salary']],
                    ['Total Tax Deducted', totals_data['total_tax_deducted']],
                    ['Export Date', totals_data['export_date']]
                ]
                summary_df = pd.DataFrame(summary_data, columns=['Particulars', 'Value'])
                summary_df.to_excel(writer, sheet_name='Summary', index=False)
                summary_worksheet = writer.sheets['Summary']
                
                for cell in summary_worksheet[1]:
                    cell.fill = header_fill
                    cell.font = header_font
            
            else:
                # Fiscal Year or Payroll Run - Single sheet with summary
                if isinstance(data, list):
                    df = pd.DataFrame(data)
                else:
                    df = pd.DataFrame([data])
                
                sheet_name = 'Tax Summary' if export_type == 'fiscal_year' else 'Payroll Tax Summary'
                df.to_excel(writer, sheet_name=sheet_name, index=False)
                worksheet = writer.sheets[sheet_name]
                
                # Apply header styling
                for cell in worksheet[1]:
                    cell.fill = header_fill
                    cell.font = header_font
                
                # Add summary section
                start_row = len(df) + 3
                
                if export_type == 'fiscal_year':
                    worksheet[f'A{start_row}'] = 'FISCAL YEAR TAX SUMMARY'
                    worksheet[f'A{start_row}'].font = Font(bold=True, size=12)
                    start_row += 1
                    
                    summary_rows = [
                        ('Fiscal Period:', totals_data['fiscal_period']),
                        ('Total Payroll Runs:', totals_data['total_payroll_runs']),
                        ('Total Net Salary:', totals_data['total_net_salary']),
                        ('Total Tax Deducted:', totals_data['total_tax_deducted']),
                        ('Export Date:', totals_data['export_date'])
                    ]
                else:
                    worksheet[f'A{start_row}'] = 'PAYROLL RUN TAX SUMMARY'
                    worksheet[f'A{start_row}'].font = Font(bold=True, size=12)
                    start_row += 1
                    
                    summary_rows = [
                        ('Payroll Run:', totals_data['payroll_run_name']),
                        ('Company:', totals_data['company']),
                        ('Pay Period:', totals_data['pay_period']),
                        ('Fiscal Period:', f"{totals_data['fiscal_start']} to {totals_data['fiscal_end']}"),
                        ('Employee Count:', totals_data['employees_count']),
                        ('Total Net Salary:', totals_data['total_net_salary']),
                        ('Total Tax Deducted:', totals_data['total_tax_deducted']),
                        ('Export Date:', totals_data['export_date'])
                    ]
                
                for label, value in summary_rows:
                    worksheet[f'A{start_row}'] = label
                    worksheet[f'B{start_row}'] = value
                    worksheet[f'A{start_row}'].font = Font(bold=True)
                    if isinstance(value, (int, float)):
                        worksheet[f'B{start_row}'].number_format = '#,##0'
                    start_row += 1
            
            # Auto-adjust column widths for all sheets
            for sheet_name in writer.sheets:
                worksheet = writer.sheets[sheet_name]
                for column in worksheet.columns:
                    max_length = 0
                    column_letter = column[0].column_letter
                    for cell in column:
                        try:
                            if len(str(cell.value)) > max_length:
                                max_length = len(str(cell.value))
                        except:
                            pass
                    adjusted_width = min(max_length + 2, 50)
                    worksheet.column_dimensions[column_letter].width = adjusted_width
        
        return response
    
    def _export_tax_pdf(self,data, filename_base, totals_data=None, export_type='fiscal_year'):
        """Export tax data to PDF format"""
        import io
        from reportlab.lib.pagesizes import letter, landscape, A4
        from reportlab.platypus import SimpleDocTemplate, Table, TableStyle, Paragraph, Spacer, PageBreak
        from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
        from reportlab.lib.units import inch
        from reportlab.lib.enums import TA_CENTER, TA_LEFT, TA_RIGHT
        
        buffer = io.BytesIO()
        
        # Use A4 landscape for better space utilization
        page_size = landscape(A4) if export_type != 'employee_details' else A4
        
        doc = SimpleDocTemplate(
            buffer, 
            pagesize=page_size, 
            rightMargin=20,
            leftMargin=20, 
            topMargin=30, 
            bottomMargin=30
        )
        
        elements = []
        styles = getSampleStyleSheet()

        company = totals_data['company_obj']

        if company.logo and field_file_exists(company.logo):
            logo = Image(read_field_file(company.logo), width=120, height=120)
            logo.hAlign = 'LEFT'
        else:
            logo = Spacer(1, 80)
        
        # Custom styles
        title_style = ParagraphStyle(
            'CustomTitle',
            parent=styles['Heading1'],
            fontSize=18,
            spaceAfter=12,
            alignment=TA_CENTER,
            textColor=colors.black,
            fontName='Helvetica-Bold'
        )
        
        section_header_style = ParagraphStyle(
            'SectionHeader',
            parent=styles['Heading2'],
            fontSize=14,
            spaceAfter=10,
            alignment=TA_CENTER,
            textColor=colors.black,
            fontName='Helvetica-Bold'
        )

        subtitle_style = ParagraphStyle(
            'CustomSubtitle',
            parent=styles['Normal'],
            fontSize=12,
            leading=14,
            alignment=TA_CENTER,
            textColor=colors.grey,
            fontName='Helvetica'
        )

        company_name = title = Paragraph(f"{company.name.upper()}<br/>",title_style)
        header_table = Table(
                [[logo, company_name, '']],
                colWidths=[90, doc.width - 180, 90] 
            )
        
        title_style = ParagraphStyle(
            'CustomTitle',
            parent=styles['Heading1'],
            fontSize=14,
            spaceAfter=12,
            alignment=TA_CENTER,
            textColor=colors.black,
            fontName='Helvetica-Bold'
        )

        header_table.setStyle(TableStyle([
                ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
                ('ALIGN', (1, 0), (1, 0), 'CENTER'),  # center title
                ('LEFTPADDING', (0, 0), (-1, -1), 0),
                ('RIGHTPADDING', (0, 0), (-1, -1), 0),
                ('TOPPADDING', (0, 0), (-1, -1), 0),
                ('BOTTOMPADDING', (0, 0), (-1, -1), 0),
            ]))
        elements.append(header_table)
        elements.append(Spacer(1,5))

        # Title and metadata
        if export_type == 'fiscal_year':
            title = Paragraph("FISCAL YEAR TAX SUMMARY REPORT", title_style)
            subtitle = Paragraph(f"Period: {totals_data['fiscal_period']}", subtitle_style)
        elif export_type == 'payroll_run':
            title = Paragraph("PAYROLL RUN TAX SUMMARY REPORT", title_style)
            subtitle = Paragraph(f"Payroll Run: {totals_data['payroll_run_name']}", subtitle_style)
        else:
            title = Paragraph("EMPLOYEE TAX DETAILS REPORT", title_style)
            subtitle = Paragraph(f"Employee: {totals_data['employee_name']} ({totals_data['employee_id']})", subtitle_style)
        
        info = Paragraph(f"Generated on: {totals_data['export_date']}", subtitle_style)
        
        elements.append(title)
        elements.append(subtitle)
        elements.append(info)
        elements.append(Spacer(1, 20))
        
        # Calculate available width
        available_width = page_size[0] - 40  # Account for margins
        
        if export_type == 'employee_details':
            # Employee details with multiple sections
            
            # Employee Information
            emp_info_data = [
                ['Employee Information', ''],
                ['Employee ID:', totals_data['employee_id']],
                ['Name:', totals_data['employee_name']],
                ['Payroll Run:', totals_data['payroll_run_name']],
                ['Pay Period:', totals_data['pay_period']],
                ['Net Salary:', f"{totals_data['net_salary']:,.2f}"],
                ['Total Tax Deducted:', f"{totals_data['total_tax_deducted']:,.2f}"]
            ]
            
            emp_table = Table(emp_info_data, colWidths=[available_width * 0.4, available_width * 0.6])
            emp_table.setStyle(TableStyle([
                ('BACKGROUND', (0, 0), (-1, 0), colors.green),
                ('TEXTCOLOR', (0, 0), (-1, 0), colors.white),
                ('FONTNAME', (0, 0), (-1, 0), 'Helvetica-Bold'),
                ('FONTSIZE', (0, 0), (-1, -1), 10),
                ('ALIGN', (0, 0), (-1, 0), 'CENTER'),
                ('ALIGN', (0, 1), (0, -1), 'LEFT'),
                ('ALIGN', (1, 1), (1, -1), 'LEFT'),
                ('GRID', (0, 0), (-1, -1), 1, colors.black),
                ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
                ('TOPPADDING', (0, 0), (-1, -1), 6),
                ('BOTTOMPADDING', (0, 0), (-1, -1), 6),
            ]))
            elements.append(emp_table)
            elements.append(Spacer(1, 20))
            
            # Tax Breakdown
            if data.get('tax_breakdown'):
                section_title = Paragraph("Tax Breakdown", section_header_style)
                elements.append(section_title)
                
                tax_data = [['Tax Type', 'Amount']]
                for item in data['tax_breakdown']:
                    tax_data.append([item['Tax Type'], f"{item['Amount']:,.2f}"])
                
                tax_table = Table(tax_data, colWidths=[available_width * 0.6, available_width * 0.4])
                tax_table.setStyle(TableStyle([
                    ('BACKGROUND', (0, 0), (-1, 0), colors.green),
                    ('TEXTCOLOR', (0, 0), (-1, 0), colors.white),
                    ('FONTNAME', (0, 0), (-1, 0), 'Helvetica-Bold'),
                    ('FONTSIZE', (0, 0), (-1, -1), 10),
                    ('ALIGN', (0, 0), (-1, 0), 'CENTER'),
                    ('ALIGN', (0, 1), (0, -1), 'LEFT'),
                    ('ALIGN', (1, 1), (1, -1), 'RIGHT'),
                    ('GRID', (0, 0), (-1, -1), 1, colors.black),
                    ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
                    ('TOPPADDING', (0, 0), (-1, -1), 6),
                    ('BOTTOMPADDING', (0, 0), (-1, -1), 6),
                ]))
                elements.append(tax_table)
                elements.append(Spacer(1, 20))
            
            # Detailed Tax Calculation (if available)
            if data.get('detailed_tax') and totals_data['has_detailed_info']:
                section_title = Paragraph("Detailed Tax Calculation", section_header_style)
                elements.append(section_title)

                cell_style = ParagraphStyle(
                    'CellText',
                    parent=styles['Normal'],
                    fontSize=9,
                    leading=11,
                    alignment=TA_LEFT,
                    fontName='Helvetica'
                )
                
                detailed_data = [['Step', 'Description', 'Calculation', 'Amount']]
                for item in data['detailed_tax']:
                    # Get both description and calculation text
                    description_text = str(item.get('Description', ''))
                    calculation_text = str(item.get('Calculation', ''))
                    
                    # Check which field contains the detailed breakdown data
                    # Sometimes the calculation details are in the description field
                    text_to_process = calculation_text if calculation_text and calculation_text != 'nan' else description_text
                    
                    formatted_description = description_text
                    formatted_calculation = ""
                    
                    # Check if this contains tax breakdown data
                    if 'Total breakdown' in text_to_process and '[{' in text_to_process:
                        # Split the text to separate description from calculation
                        if 'Total breakdown :' in text_to_process:
                            parts = text_to_process.split('Total breakdown :', 1)
                            formatted_description = parts[0].strip()
                            bracket_data_text = 'Total breakdown : ' + parts[1] if len(parts) > 1 else text_to_process
                        else:
                            bracket_data_text = text_to_process
                            
                        # Parse the tax bracket data
                        try:
                            # Extract the list part from the string
                            list_match = re.search(r'\[(.*)\]', bracket_data_text, re.DOTALL)
                            if list_match:
                                # Clean and parse the data
                                list_str = '[' + list_match.group(1) + ']'
                                # Replace Decimal() with float for parsing
                                list_str = re.sub(r"Decimal\('([^']+)'\)", r'\1', list_str)
                                
                                try:
                                    brackets = ast.literal_eval(list_str)
                                    
                                    # Format as human-readable tax calculation
                                    formatted_calc = []
                                    total_tax = 0
                                    
                                    for bracket in brackets:
                                        bracket_name = bracket.get('bracket_name', 'Unknown Bracket')
                                        tax_rate = float(bracket.get('tax_rate', 0))
                                        taxable_amount = float(bracket.get('taxable_amount', 0))
                                        tax_amount = float(bracket.get('tax_amount', 0))
                                        
                                        if taxable_amount > 0:
                                            formatted_calc.append(
                                                f"{bracket_name}: {taxable_amount:,.2f} × {tax_rate}% = {tax_amount:,.2f}"
                                            )
                                            total_tax += tax_amount
                                    
                                    formatted_calc.append(f"<b>Total Tax: {total_tax:,.2f}</b>")
                                    formatted_calculation = "<br/>".join(formatted_calc)
                                    
                                except (ValueError, SyntaxError):
                                    # If parsing fails, show a simplified version
                                    formatted_calculation = "Tax calculated based on applicable brackets"
                                    
                        except Exception:
                            formatted_calculation = "Tax calculation details"
                    
                    # Handle other dictionary/list structures
                    elif ('{' in text_to_process and '}' in text_to_process) or ('[' in text_to_process and ']' in text_to_process):
                        # Keep original description, process the structured data for calculation
                        if text_to_process == description_text:
                            # If the structured data is in description, try to separate it
                            if ':' in description_text and ('{' in description_text or '[' in description_text):
                                parts = description_text.split(':', 1)
                                if len(parts) == 2:
                                    formatted_description = parts[0].strip()
                                    structured_data = parts[1].strip()
                                else:
                                    structured_data = description_text
                            else:
                                structured_data = description_text
                        else:
                            structured_data = text_to_process
                            
                        try:
                            # Handle dictionary-like structures
                            if '{' in structured_data and '}' in structured_data:
                                # Replace Decimal() with float for parsing
                                clean_text = re.sub(r"Decimal\('([^']+)'\)", r'\1', structured_data)
                                
                                try:
                                    data_dict = ast.literal_eval(clean_text)
                                    formatted_parts = []
                                    
                                    for key, value in data_dict.items():
                                        # Format key-value pairs nicely
                                        formatted_key = str(key).replace('_', ' ').title()
                                        if isinstance(value, (int, float)):
                                            formatted_value = f"{float(value):,.2f}"
                                        else:
                                            formatted_value = str(value)
                                        formatted_parts.append(f"{formatted_key}: {formatted_value}")
                                    
                                    formatted_calculation = "<br/>".join(formatted_parts)
                                    
                                except (ValueError, SyntaxError):
                                    # If parsing fails, clean up the text but keep all content
                                    formatted_calculation = re.sub(r"[{}'\"]", "", structured_data)
                                    formatted_calculation = formatted_calculation.replace(',', ',<br/>')
                            
                            # Handle list structures
                            elif '[' in structured_data and ']' in structured_data and structured_data != '[]':
                                # Replace Decimal() with float for parsing
                                clean_text = re.sub(r"Decimal\('([^']+)'\)", r'\1', structured_data)
                                
                                try:
                                    data_list = ast.literal_eval(clean_text)
                                    
                                    if isinstance(data_list, list) and len(data_list) > 0:
                                        formatted_parts = []
                                        
                                        for i, list_item in enumerate(data_list, 1):
                                            if isinstance(list_item, dict):
                                                # Format dictionary items
                                                item_parts = []
                                                for key, value in list_item.items():
                                                    formatted_key = str(key).replace('_', ' ').title()
                                                    if isinstance(value, (int, float)):
                                                        formatted_value = f"{float(value):,.2f}"
                                                    else:
                                                        formatted_value = str(value)
                                                    item_parts.append(f"{formatted_key}: {formatted_value}")
                                                formatted_parts.append(f"<b>Item {i}:</b><br/>{('<br/>').join(item_parts)}")
                                            else:
                                                # Format simple items
                                                if isinstance(list_item, (int, float)):
                                                    formatted_parts.append(f"<b>Item {i}:</b> {float(list_item):,.2f}")
                                                else:
                                                    formatted_parts.append(f"<b>Item {i}:</b> {str(list_item)}")
                                        
                                        formatted_calculation = "<br/><br/>".join(formatted_parts)
                                        
                                except (ValueError, SyntaxError):
                                    # Clean up the raw text but keep all content
                                    formatted_calculation = structured_data.replace('[', '').replace(']', '')
                                    formatted_calculation = formatted_calculation.replace("'", "")
                                    formatted_calculation = formatted_calculation.replace(',', ',<br/>')
                                    
                        except Exception:
                            # Fallback: use the original text
                            formatted_calculation = text_to_process if text_to_process != description_text else ""
                    
                    # Handle Decimal() values
                    elif 'Decimal(' in text_to_process:
                        # Replace Decimal('value') with just the value, formatted
                        def replace_decimal(match):
                            value = match.group(1)
                            try:
                                return f"{float(value):,.2f}"
                            except ValueError:
                                return value
                        
                        formatted_calculation = re.sub(r"Decimal\('([^']+)'\)", replace_decimal, text_to_process)
                        if formatted_calculation == description_text:
                            formatted_calculation = ""
                    
                    # For very long plain text in calculation
                    elif calculation_text and len(calculation_text) > 100:
                        # Add line breaks at commas and logical separators to improve readability
                        formatted_calculation = calculation_text.replace(', ', ',<br/>')
                        formatted_calculation = formatted_calculation.replace('; ', ';<br/>')
                        formatted_calculation = formatted_calculation.replace(' and ', '<br/>and ')
                        formatted_calculation = formatted_calculation.replace(' or ', '<br/>or ')
                    else:
                        # Use the calculation text as-is if it exists and is different from description
                        formatted_calculation = calculation_text if calculation_text != description_text and calculation_text != 'nan' else ""
                    
                    # Final cleanup - remove excessive whitespace but preserve line breaks
                    if formatted_calculation:
                        formatted_calculation = re.sub(r'[ \t]+', ' ', formatted_calculation).strip()
                        formatted_calculation = re.sub(r'<br/>\s+', '<br/>', formatted_calculation)
                        formatted_calculation = re.sub(r'\s+<br/>', '<br/>', formatted_calculation)
                    
                    # Create paragraphs for wrapping
                    description = Paragraph(formatted_description, cell_style)
                    calculation = Paragraph(formatted_calculation if formatted_calculation else " ", cell_style)
                    
                    detailed_data.append([
                        str(item['Step']),
                        description,
                        calculation,
                        f"{item['Amount']}"
                    ])

                col_widths = [
                    available_width * 0.08,  # Step - narrow
                    available_width * 0.35,  # Description - wider 
                    available_width * 0.42,  # Calculation - widest for formatted content
                    available_width * 0.15   # Amount
                ]

                detailed_table = Table(detailed_data, colWidths=col_widths)
                detailed_table.setStyle(TableStyle([
                    ('BACKGROUND', (0, 0), (-1, 0), colors.green),
                    ('TEXTCOLOR', (0, 0), (-1, 0), colors.white),
                    ('FONTNAME', (0, 0), (-1, 0), 'Helvetica-Bold'),
                    ('FONTSIZE', (0, 0), (-1, -1), 9),
                    ('ALIGN', (0, 0), (-1, 0), 'CENTER'),
                    ('ALIGN', (0, 1), (0, -1), 'CENTER'),
                    ('ALIGN', (1, 1), (2, -1), 'LEFT'),
                    ('ALIGN', (3, 1), (3, -1), 'RIGHT'),
                    ('GRID', (0, 0), (-1, -1), 1, colors.black),
                    ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
                    ('TOPPADDING', (0, 0), (-1, -1), 4),
                    ('BOTTOMPADDING', (0, 0), (-1, -1), 4),
                ]))
                elements.append(detailed_table)
        
        else:
            # Fiscal Year or Payroll Run summary
            
            # Summary Information
            summary_title = Paragraph("Summary Information", section_header_style)
            elements.append(summary_title)
            
            if export_type == 'fiscal_year':
                summary_data = [
                    ['Summary Information', ''],
                    ['Fiscal Period:', totals_data['fiscal_period']],
                    ['Total Payroll Runs:', str(totals_data['total_payroll_runs'])],
                    ['Total Net Salary:', f"{totals_data['total_net_salary']:,.2f}"],
                    ['Total Tax Deducted:', f"{totals_data['total_tax_deducted']:,.2f}"]
                ]
            else:
                summary_data = [
                    ['Summary Information', ''],
                    ['Company:', totals_data['company']],
                    ['Payroll Run:', totals_data['payroll_run_name']],
                    ['Pay Period:', totals_data['pay_period']],
                    ['Employee Count:', str(totals_data['employees_count'])],
                    ['Total Net Salary:', f"{totals_data['total_net_salary']:,.2f}"],
                    ['Total Tax Deducted:', f"{totals_data['total_tax_deducted']:,.2f}"]
                ]
            
            summary_table = Table(summary_data, colWidths=[available_width * 0.4, available_width * 0.6])
            summary_table.setStyle(TableStyle([
                ('BACKGROUND', (0, 0), (-1, 0), colors.green),
                ('TEXTCOLOR', (0, 0), (-1, 0), colors.white),
                ('FONTNAME', (0, 0), (-1, 0), 'Helvetica-Bold'),
                ('FONTSIZE', (0, 0), (-1, -1), 10),
                ('ALIGN', (0, 0), (-1, 0), 'CENTER'),
                ('ALIGN', (0, 1), (0, -1), 'LEFT'),
                ('ALIGN', (1, 1), (1, -1), 'LEFT'),
                ('GRID', (0, 0), (-1, -1), 1, colors.black),
                ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
                ('TOPPADDING', (0, 0), (-1, -1), 6),
                ('BOTTOMPADDING', (0, 0), (-1, -1), 6),
            ]))
            elements.append(summary_table)
            elements.append(Spacer(1, 20))
            
            # Detailed Data Table
            if isinstance(data, list) and len(data) > 1:
                detail_title = Paragraph("Detailed Information", section_header_style)
                elements.append(detail_title)
                
                # Convert data to table format
                if data:
                    headers = list(data[0].keys())
                    table_data = [headers]
                    
                    for row in data:
                        table_row = []
                        for header in headers:
                            value = row[header]
                            if isinstance(value, float):
                                table_row.append(f"{value:,.2f}")
                            else:
                                table_row.append(str(value))
                        table_data.append(table_row)
                    
                    # Calculate column widths
                    num_cols = len(headers)
                    col_width = available_width / num_cols
                    col_widths = [col_width] * num_cols
                    
                    detail_table = Table(table_data, colWidths=col_widths)
                    detail_table.setStyle(TableStyle([
                        ('BACKGROUND', (0, 0), (-1, 0), colors.green),
                        ('TEXTCOLOR', (0, 0), (-1, 0), colors.white),
                        ('FONTNAME', (0, 0), (-1, 0), 'Helvetica-Bold'),
                        ('FONTSIZE', (0, 0), (-1, -1), 8),
                        ('ALIGN', (0, 0), (-1, 0), 'CENTER'),
                        ('ALIGN', (0, 1), (-1, -1), 'CENTER'),
                        ('GRID', (0, 0), (-1, -1), 1, colors.black),
                        ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
                        ('TOPPADDING', (0, 0), (-1, -1), 4),
                        ('BOTTOMPADDING', (0, 0), (-1, -1), 4),
                    ]))
                    elements.append(detail_table)
        
        # Footer
        elements.append(Spacer(1, 20))
        footer_text = f"<i>Report generated on {totals_data['export_date']}</i>"
        footer = Paragraph(footer_text, ParagraphStyle(
            'Footer',
            parent=styles['Normal'],
            fontSize=8,
            alignment=TA_CENTER,
            textColor=colors.Color(0.5, 0.5, 0.5)
        ))
        elements.append(footer)
        
        # Build PDF
        try:
            doc.build(elements)
        except Exception as e:
            print(f"PDF build failed: {e}")
            return None
        
        # Create response
        buffer.seek(0)
        response = HttpResponse(buffer.getvalue(), content_type='application/pdf')
        response['Content-Disposition'] = f'attachment; filename="{filename_base}.pdf"'
        response['Access-Control-Expose-Headers'] = 'Content-Disposition'
        
        return response
        

# Utility functions for common operations
def get_tax_for_amount(amount, company_id, calculation_date=None):
    """
    Simple function to get tax amount for a given gross amount
    
    Args:
        amount: Gross amount
        company_id: Company ID
        calculation_date: Date for calculation
    
    Returns:
        Decimal: Tax amount
    """
    result = TaxCalculationService.calculate_progressive_tax(
        amount, company_id, calculation_date
    )
    return result['total_tax']


def validate_company_tax_brackets(company_id):
    """
    Simple function to validate tax bracket structure for a company
    
    Args:
        company_id: Company ID
    
    Returns:
        bool: True if valid, False otherwise
    """
    result = TaxCalculationService.validate_tax_bracket_structure(company_id)
    return result['is_valid']