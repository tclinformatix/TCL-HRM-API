from decimal import Decimal, ROUND_HALF_UP,ROUND_CEILING
from django.utils import timezone
from django.db.models import Q
from service_payroll.models import TaxBracket,PayrollSettings
from business_company.models import Company
from employee.models import CompanyTermination,EmployeePersonalInformation
from datetime import date
from dateutil.relativedelta import relativedelta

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
            calculation_date = timezone.now().date()
        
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
        print("employee joining date")
        print(joining_date)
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

        print(f"Current fiscal year (settings): {current_fiscal_start} to {current_fiscal_end}")
        print(f"Joining fiscal year: {joining_fiscal_start} to {joining_fiscal_end}")
        print(f"Pay period fiscal year: {payperiod_fiscal_start} to {payperiod_fiscal_end}")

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
        total_tax = Decimal('0.00')
        remaining_amount = Decimal(str(net_amount))
        processed_amount = Decimal('0.00')  # Track how much we've processed

        i = 0
        while remaining_amount > 0:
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

            print(f"Bracket: {bracket.bracket_name}")
            print(f"Processed so far: {processed_amount}")
            print(f"Bracket size: {bracket_size if max_amt else 'Unlimited'}")
            print(f"Taxable amount: {taxable_amount}")
            print(f"Tax amount: {tax_amount}")
            print(f"Total tax after this slab: {total_tax}")
            print("---")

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

            print("Tax")
            print(tax_amount)
            print()
            print("Remaining Amount")
            print(remaining_amount)
            print()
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