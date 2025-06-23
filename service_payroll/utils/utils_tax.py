from decimal import Decimal, ROUND_HALF_UP
from django.utils import timezone
from django.db.models import Q
from service_payroll.models import TaxBracket
from business_company.models import Company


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
    def calculate_progressive_tax(gross_amount, company, calculation_date=None):
        """
        Calculate progressive tax based on tax brackets
        
        Args:
            gross_amount: Amount to calculate tax on
            company: Company instance or ID
            calculation_date: Date for calculation (default: today)
        
        Returns:
            dict: {
                'total_tax': Decimal,
                'effective_rate': Decimal,
                'bracket_breakdown': list of dicts with bracket details
            }
        """
        if gross_amount <= 0:
            return {
                'total_tax': Decimal('0.00'),
                'effective_rate': Decimal('0.00'),
                'bracket_breakdown': []
            }
        
        tax_brackets = TaxCalculationService.get_applicable_tax_brackets(company, calculation_date)
        
        if not tax_brackets.exists():
            return {
                'total_tax': Decimal('0.00'),
                'effective_rate': Decimal('0.00'),
                'bracket_breakdown': []
            }
        
        total_tax = Decimal('0.00')
        bracket_breakdown = []
        remaining_amount = Decimal(str(gross_amount))
        
        for bracket in tax_brackets:
            if remaining_amount <= 0:
                break
            
            # Determine the taxable amount for this bracket
            bracket_min = bracket.min_amount
            bracket_max = bracket.max_amount or Decimal('999999999999.99')
            
            # Calculate the amount that falls within this bracket
            if gross_amount <= bracket_min:
                # Amount is below this bracket
                continue
            
            # Amount within this bracket
            bracket_start = max(bracket_min, Decimal('0.00'))
            bracket_end = min(bracket_max, gross_amount)
            bracket_amount = bracket_end - bracket_start
            
            if bracket_amount > 0:
                # Calculate tax for this bracket
                bracket_tax = bracket_amount * (bracket.tax_rate / Decimal('100'))
                total_tax += bracket_tax
                
                bracket_breakdown.append({
                    'bracket_id': bracket.id,
                    'bracket_name': bracket.bracket_name,
                    'min_amount': bracket_min,
                    'max_amount': bracket.max_amount,
                    'tax_rate': bracket.tax_rate,
                    'taxable_amount': bracket_amount,
                    'tax_amount': bracket_tax.quantize(Decimal('0.01'), rounding=ROUND_HALF_UP)
                })
        
        # Calculate effective tax rate
        effective_rate = (total_tax / gross_amount * Decimal('100')).quantize(
            Decimal('0.01'), rounding=ROUND_HALF_UP
        ) if gross_amount > 0 else Decimal('0.00')
        
        return {
            'total_tax': total_tax.quantize(Decimal('0.01'), rounding=ROUND_HALF_UP),
            'effective_rate': effective_rate,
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