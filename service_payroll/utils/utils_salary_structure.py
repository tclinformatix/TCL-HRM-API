from django.db import transaction
from django.core.exceptions import ValidationError
from decimal import Decimal, ROUND_HALF_UP
from typing import Dict, List, Optional
from service_payroll.utils.utils_payroll.money import round_taka
from service_payroll.models import (
    SalaryStructure, 
    AllowanceType,
    DeductionType,
    EmployeeAllowance,
    EmployeeDeduction,
)


class SalaryStructureUtils:
    """Utility class for salary structure operations"""
    @staticmethod
    def calculate_total_allowances(structure: SalaryStructure) -> Decimal:
        """
        Calculate total allowances for a salary structure
        
        Args:
            structure: SalaryStructure instance
            
        Returns:
            Total allowance amount
        """
        total = Decimal('0.00')
        
        for allowance in structure.allowances.all():
            if allowance.calculation_type == "PERCENTAGE":
                # Calculate percentage of base salary
                amount = Decimal((structure.salary_amount * allowance.default_amount) / 100)
            else:
                amount = Decimal(allowance.default_amount)
            total += amount
        
        return total
    
    @staticmethod
    def calculate_total_deductions(structure: SalaryStructure) -> Decimal:
        """
        Calculate total deductions for a salary structure
        
        Args:
            structure: SalaryStructure instance
            
        Returns:
            Total deduction amount
        """
        total = Decimal('0.00')
        gross_salary = structure.base_salary + SalaryStructureUtils.calculate_total_allowances(structure)
        
        for deduction in structure.salarystructurededuction_set.all():
            if deduction.is_percentage:
                # Calculate percentage of gross salary
                amount = (gross_salary * deduction.amount) / 100
            else:
                amount = deduction.amount
            total += amount
        
        return total
    
    @staticmethod
    def calculate_net_salary(structure: SalaryStructure) -> Dict[str, Decimal]:
        """
        Calculate complete salary breakdown for a structure
        
        Args:
            structure: SalaryStructure instance
            
        Returns:
            Dictionary with salary breakdown
        """
        base_salary = structure.base_salary
        total_allowances = SalaryStructureUtils.calculate_total_allowances(structure)
        gross_salary = base_salary + total_allowances
        total_deductions = SalaryStructureUtils.calculate_total_deductions(structure)
        net_salary = gross_salary - total_deductions
        
        return {
            'base_salary': base_salary,
            'total_allowances': total_allowances,
            'gross_salary': gross_salary,
            'total_deductions': total_deductions,
            'net_salary': net_salary
        }
    
    @staticmethod
    def validate_salary_structure(structure_data: dict) -> List[str]:
        """
        Validate salary structure data
        
        Args:
            structure_data: Dictionary containing structure data
            
        Returns:
            List of validation errors
        """
        errors = []
        
        # Validate base salary
        base_salary = structure_data.get('base_salary', 0)
        if base_salary <= 0:
            errors.append("Base salary must be greater than zero")
        
        # Validate salary grade range if provided
        salary_grade = structure_data.get('salary_grade')
        if salary_grade and hasattr(salary_grade, 'min_salary') and hasattr(salary_grade, 'max_salary'):
            if base_salary < salary_grade.min_salary:
                errors.append(f"Base salary cannot be less than grade minimum ({salary_grade.min_salary})")
            if base_salary > salary_grade.max_salary:
                errors.append(f"Base salary cannot be greater than grade maximum ({salary_grade.max_salary})")
        
        return errors
    

class PayrollCalculationUtils:
    """Utility class for payroll calculations"""
    
    @staticmethod
    def calculate_allowance_amount(
        allowance: EmployeeAllowance, 
        monthly_salary: Decimal
    ) -> Decimal:
        # Every branch to the whole taka (see utils_payroll.money): these are the amounts a
        # payroll record stores, and a 7.5% allowance on 30,001 is 2250.075.
        if allowance.amount and allowance.amount > 0:
            print("Allowance over-ridden in EmployeeAllowance for this Allowance Type. Using fixed amount specifed in EmployeeAllowance")
            return round_taka(allowance.get_amount()) #override amount
        elif allowance.allowance_type.calculation_type == 'FIXED':
            return round_taka(allowance.get_amount())
        elif allowance.allowance_type.calculation_type == 'PERCENTAGE':
            return round_taka((monthly_salary * (allowance.get_amount())) / 100)
        
    @staticmethod
    def calculate_annual_allowance_amount(
        allowance: EmployeeAllowance, 
        monthly_salary: Decimal,
        months_in_fiscal_year: int
    ) -> Decimal:
        
        if allowance.amount and allowance.amount > 0:
            return round_taka(allowance.get_amount()) * months_in_fiscal_year
        elif allowance.allowance_type.calculation_type == 'FIXED':
            return round_taka(allowance.get_amount()) * months_in_fiscal_year
        elif allowance.allowance_type.calculation_type == 'PERCENTAGE':
            one_month_allowance = Decimal((monthly_salary * (allowance.get_amount())) / 100).quantize(Decimal('1'), rounding=ROUND_HALF_UP)
            return one_month_allowance * months_in_fiscal_year
    
    @staticmethod
    def calculate_deduction_amount(
        deduction: EmployeeDeduction, 
        monthly_salary: Decimal
    ) -> Decimal:
        
        if deduction.amount and deduction.amount > 0:
            return round_taka(deduction.get_amount())
        elif deduction.deduction_type.calculation_type == "FIXED":
            return round_taka(deduction.get_amount())
        elif deduction.deduction_type.calculation_type == "PERCENTAGE":
            return round_taka((monthly_salary * deduction.get_amount()) / 100)

    
    @staticmethod
    def calculate_annual_deduction_amount(
        deduction: EmployeeDeduction, 
        monthly_salary: Decimal,
        months_in_fiscal_year: int
    ) -> Decimal:
        
        # One month rounded, then times the months - the month payroll will actually deduct,
        # as calculate_annual_allowance_amount does for allowances.
        if deduction.amount and deduction.amount > 0:
            return round_taka(deduction.get_amount()) * months_in_fiscal_year
        elif deduction.deduction_type.calculation_type == "FIXED":
            return round_taka(deduction.get_amount()) * months_in_fiscal_year
        elif deduction.deduction_type.calculation_type == "PERCENTAGE":
            one_month_deduction = round_taka(Decimal(monthly_salary * (deduction.get_amount())) / 100)
            return one_month_deduction * months_in_fiscal_year

    @staticmethod
    def calculate_structure_type_amount(type_obj, monthly_salary: Decimal) -> Decimal:
        """Monthly amount of an AllowanceType/DeductionType attached to a salary structure.

        Priced like an employee's own allowance/deduction with no custom amount: a fixed
        type is its default amount, a percentage type that share of the monthly salary.
        These were once taken as a flat ``default_amount`` whatever the calculation type,
        so a "40%" house rent on a structure paid 40.
        """
        if type_obj.calculation_type == 'PERCENTAGE':
            return round_taka((Decimal(monthly_salary) * type_obj.default_amount) / 100)
        return round_taka(type_obj.default_amount)

    @staticmethod
    def calculate_annual_structure_allowance_amount(allowance_type, monthly_salary: Decimal,
                                                    months_in_fiscal_year: int) -> Decimal:
        """Annual twin of ``calculate_structure_type_amount``, rounded like ``calculate_annual_allowance_amount``."""
        amount = PayrollCalculationUtils.calculate_structure_type_amount(allowance_type, monthly_salary)
        if allowance_type.calculation_type == 'PERCENTAGE':
            amount = amount.quantize(Decimal('1'), rounding=ROUND_HALF_UP)
        return amount * months_in_fiscal_year

    @staticmethod
    def calculate_annual_structure_deduction_amount(deduction_type, monthly_salary: Decimal,
                                                    months_in_fiscal_year: int) -> Decimal:
        """Annual twin of ``calculate_structure_type_amount``, as ``calculate_annual_deduction_amount``."""
        return PayrollCalculationUtils.calculate_structure_type_amount(deduction_type, monthly_salary) * months_in_fiscal_year

    @staticmethod
    def get_salary_breakdown_for_employee(
        structure: SalaryStructure, 
        custom_base_salary: Optional[Decimal] = None
    ) -> Dict:
        """
        Get detailed salary breakdown for an employee
        
        Args:
            structure: Employee's salary structure
            custom_base_salary: Custom base salary if different from structure
            
        Returns:
            Detailed salary breakdown
        """
        base_salary = custom_base_salary or structure.base_salary
        
        # Calculate allowances
        allowances_detail = []
        total_allowances = Decimal('0.00')
        
        for allowance in structure.salarystructureallowance_set.select_related('allowance_type').all():
            amount = PayrollCalculationUtils.calculate_allowance_amount(allowance, base_salary)
            allowances_detail.append({
                'type': allowance.allowance_type.allowance_name,
                'code': allowance.allowance_type.allowance_code,
                'amount': amount,
                'is_percentage': allowance.is_percentage,
                'rate': allowance.amount
            })
            total_allowances += amount
        
        gross_salary = base_salary + total_allowances
        
        # Calculate deductions
        deductions_detail = []
        total_deductions = Decimal('0.00')
        
        for deduction in structure.salarystructurededuction_set.select_related('deduction_type').all():
            amount = PayrollCalculationUtils.calculate_deduction_amount(deduction, gross_salary)
            deductions_detail.append({
                'type': deduction.deduction_type.deduction_name,
                'code': deduction.deduction_type.deduction_code,
                'amount': amount,
                'is_percentage': deduction.is_percentage,
                'rate': deduction.amount
            })
            total_deductions += amount
        
        net_salary = gross_salary - total_deductions
        
        return {
            'base_salary': base_salary,
            'allowances': allowances_detail,
            'total_allowances': total_allowances,
            'gross_salary': gross_salary,
            'deductions': deductions_detail,
            'total_deductions': total_deductions,
            'net_salary': net_salary
        }


class SalaryStructureValidator:
    """Validator class for salary structure operations"""
    
    @staticmethod
    def validate_structure_completeness(structure: SalaryStructure) -> Dict[str, List[str]]:
        """
        Validate if a salary structure is complete and ready for use
        
        Args:
            structure: SalaryStructure instance
            
        Returns:
            Dictionary with validation results
        """
        warnings = []
        errors = []
        
        # Check if structure has any allowances or deductions
        allowance_count = structure.salarystructureallowance_set.count()
        deduction_count = structure.salarystructurededuction_set.count()
        
        if allowance_count == 0:
            warnings.append("No allowances defined for this structure")
        
        if deduction_count == 0:
            warnings.append("No deductions defined for this structure")
        
        # Check for mandatory allowances/deductions
        company = structure.company
        mandatory_allowances = AllowanceType.objects.filter(
            company=company, 
            is_mandatory=True, 
            is_active=True
        )
        
        structure_allowance_types = set(
            structure.salarystructureallowance_set.values_list('allowance_type_id', flat=True)
        )
        
        for mandatory_allowance in mandatory_allowances:
            if mandatory_allowance.id not in structure_allowance_types:
                errors.append(f"Mandatory allowance '{mandatory_allowance.allowance_name}' is missing")
        
        mandatory_deductions = DeductionType.objects.filter(
            company=company, 
            is_mandatory=True, 
            is_active=True
        )
        
        structure_deduction_types = set(
            structure.salarystructurededuction_set.values_list('deduction_type_id', flat=True)
        )
        
        for mandatory_deduction in mandatory_deductions:
            if mandatory_deduction.id not in structure_deduction_types:
                errors.append(f"Mandatory deduction '{mandatory_deduction.deduction_name}' is missing")
        
        # Check for reasonable salary amounts
        net_salary_breakdown = SalaryStructureUtils.calculate_net_salary(structure)
        if net_salary_breakdown['net_salary'] <= 0:
            errors.append("Net salary is zero or negative")
        
        if net_salary_breakdown['total_deductions'] > net_salary_breakdown['gross_salary']:
            errors.append("Total deductions exceed gross salary")
        
        return {
            'is_valid': len(errors) == 0,
            'errors': errors,
            'warnings': warnings,
            'salary_breakdown': net_salary_breakdown
        }