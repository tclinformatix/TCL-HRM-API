from decimal import Decimal, ROUND_HALF_UP,ROUND_CEILING
from django.utils import timezone
from django.db.models import Q
from service_payroll.models import TaxBracket,PayrollSettings
from business_company.models import Company
from employee.models import CompanyTermination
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

        fiscal_start = payroll_settings.fiscal_start
        fiscal_end = payroll_settings.fiscal_end

        joining_date = employee.employee_joining_date
        pay_period_date = pay_period.start_date

        # Helper to get fiscal year range (start, end) that contains a given date
        def get_fiscal_year_dates(reference_date):
            if fiscal_start <= reference_date <= fiscal_end:
                return fiscal_start, fiscal_end
            elif reference_date < fiscal_start:
                prev_year_start = fiscal_start.replace(year=fiscal_start.year - 1)
                prev_year_end = fiscal_end.replace(year=fiscal_end.year - 1)
                if prev_year_start <= reference_date <= prev_year_end:
                    return prev_year_start, prev_year_end
            else:
                next_year_start = fiscal_start.replace(year=fiscal_start.year + 1)
                next_year_end = fiscal_end.replace(year=fiscal_end.year + 1)
                if next_year_start <= reference_date <= next_year_end:
                    return next_year_start, next_year_end
            return fiscal_start, fiscal_end

        # Check if employee has approved termination
        termination = (CompanyTermination.objects
                    .filter(employee=employee, status='approved')
                    .order_by('-effective_date')
                    .first())

        joining_fiscal_start, joining_fiscal_end = get_fiscal_year_dates(joining_date)
        payperiod_fiscal_start, payperiod_fiscal_end = get_fiscal_year_dates(pay_period_date)

        # Determine fiscal end date to consider (may be adjusted if termination exists)
        if termination:
            # Check if pay period fiscal year matches termination fiscal year
            termination_last_working_day = termination.last_working_day

            termination_fiscal_start, termination_fiscal_end = get_fiscal_year_dates(termination_last_working_day)

            if payperiod_fiscal_start == termination_fiscal_start:
                # Use last working day as fiscal end for prorating in termination year
                effective_fiscal_end = termination_last_working_day
            else:
                # Normal fiscal year end for other years
                effective_fiscal_end = payperiod_fiscal_end
        else:
            # No termination, use normal fiscal year end
            effective_fiscal_end = payperiod_fiscal_end

        # Fiscal months calculation logic
        if joining_fiscal_start == payperiod_fiscal_start:
            dynamic_start = date(joining_date.year, joining_date.month, 1)
            dynamic_end = effective_fiscal_end

            months_diff = relativedelta(dynamic_end, dynamic_start)
            months_in_fiscal = months_diff.years * 12 + months_diff.months + 1  # inclusive

            calculation_type = "joined_in_current_fiscal_year_prorated"

        else:
            dynamic_start = payperiod_fiscal_start
            dynamic_end = effective_fiscal_end
            months_in_fiscal = 12
            calculation_type = "subsequent_fiscal_year_full"

        fiscal_year_amount = monthly_salary * months_in_fiscal

        return {
            'months_in_fiscal_year': months_in_fiscal,
            'fiscal_year_amount': Decimal(fiscal_year_amount),
            'fiscal_year_start': dynamic_start,
            'fiscal_year_end': dynamic_end,
            'joining_date': joining_date,
            'calculation_type': calculation_type,
            'termination_applied': termination is not None,
            'termination_last_working_day': termination.last_working_day if termination else None
        }

    
    @staticmethod
    def calculate_progressive_tax(net_amount,company):
        
        bracket_breakdown = []
        try:
            if isinstance(company,int):
                company = Company.objects.get(id=company)
            else:
                company = company
        except:
            return {
            'total_tax': 0,
            'bracket_breakdown': bracket_breakdown
            }
        
        tax_brackets = TaxBracket.objects.filter(company=company).order_by('pk')
        prev = 0
        tax = 0
        remaining_amount = net_amount
        i=0
        while (remaining_amount>0):
            tax_b = tax_brackets[i]
            if tax_b.min_amount == 0:
                range = (tax_b.max_amount - tax_b.min_amount)
            else:
                range = (tax_b.max_amount - tax_b.min_amount) + 1
            print()
            print(f"net amount: {net_amount}")
            print(f"remaining amount: {remaining_amount}")
            print(f"tax bracket: {tax_b.bracket_name}")
            print(f"min amount: {tax_b.min_amount}")
            print(f"max amount: {tax_b.max_amount}")
            print(f"taxable amount: {range}")
            print(f"tax rate: {tax_b.tax_rate}")
            print()
            if tax_b.max_amount:
                if tax_b.min_amount == 0:
                    range = (tax_b.max_amount - tax_b.min_amount)
                else:
                    range = (tax_b.max_amount - tax_b.min_amount) + 1
                if net_amount > range and (remaining_amount - prev) > 0 :
                    print(f"Net amount greater than taxable amount: True")
                    print()
                    partial_tax = (range * (tax_b.tax_rate / 100)).quantize(Decimal('1.'), rounding=ROUND_CEILING)
                    tax += partial_tax
                    remaining_amount -= prev
                    prev = range
                    i += 1
                    bracket_breakdown.append({
                        'bracket_id': tax_b.id,
                        'bracket_name': tax_b.bracket_name,
                        'min_amount': tax_b.min_amount,
                        'max_amount': tax_b.max_amount,
                        'tax_rate': tax_b.tax_rate,
                        'taxable_amount': range,
                        'tax_amount': partial_tax
                    })
                    continue
                else:
                    print(f"Net amount greater than taxable amount: False")
                    print()
                    print(f"tax to be applied: {tax}")
                    break
            else:
                range = remaining_amount
                if (remaining_amount - prev)>0:
                    partial_tax = (range * (tax_b.tax_rate / 100)).quantize(Decimal('1.'), rounding=ROUND_CEILING)
                    tax += partial_tax
                    remaining_amount -= prev
                    bracket_breakdown.append({
                        'bracket_id': tax_b.id,
                        'bracket_name': tax_b.bracket_name,
                        'min_amount': tax_b.min_amount,
                        'max_amount': tax_b.max_amount,
                        'tax_rate': tax_b.tax_rate,
                        'taxable_amount': range,
                        'tax_amount': partial_tax
                    })
                else:
                    break

        return {
            'total_tax': tax,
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