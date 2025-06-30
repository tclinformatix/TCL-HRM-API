from django.db import transaction
from django.core.exceptions import ValidationError
from decimal import Decimal
from typing import Dict, List, Optional
from service_payroll.models import (
    SalaryStructure, 
    AllowanceType,
    DeductionType,
    EmployeeAllowance,
    EmployeeDeduction
)


class SalaryStructureUtils:
    """Utility class for salary structure operations"""
    
    @staticmethod
    @transaction.atomic
    def copy_salary_structure(
        source_structure: SalaryStructure, 
        new_name: str, 
        company=None,
        copy_allowances: bool = True, 
        copy_deductions: bool = True
    ) -> SalaryStructure:
        """
        Copy an existing salary structure with all its allowances and deductions
        
        Args:
            source_structure: The structure to copy from
            new_name: Name for the new structure
            company: Company for the new structure (defaults to source company)
            copy_allowances: Whether to copy allowances
            copy_deductions: Whether to copy deductions
            
        Returns:
            New SalaryStructure instance
        """

        # Create new salary structure
        new_structure = SalaryStructure.objects.create(
            company=company or source_structure.company,
            structure_name=new_name,
            salary_grade=source_structure.salary_grade,
            base_salary=source_structure.base_salary,
            is_active=source_structure.is_active,
            description=f"Copied from {source_structure.structure_name}"
        )
        
        # Copy allowances if requested
        if copy_allowances:
            # for allowance in source_structure.salarystructureallowance_set.all():
            #     SalaryStructureAllowance.objects.create(
            #         salary_structure=new_structure,
            #         allowance_type=allowance.allowance_type,
            #         amount=allowance.amount,
            #         is_percentage=allowance.is_percentage
            #     )
            pass
        
        # Copy deductions if requested
        if copy_deductions:
            # for deduction in source_structure.salarystructurededuction_set.all():
            #     SalaryStructureDeduction.objects.create(
            #         salary_structure=new_structure,
            #         deduction_type=deduction.deduction_type,
            #         amount=deduction.amount,
            #         is_percentage=deduction.is_percentage
            #     )
            pass
        
        return new_structure
    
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
        
        for allowance in structure.salarystructureallowance_set.all():
            if allowance.is_percentage:
                # Calculate percentage of base salary
                amount = (structure.base_salary * allowance.amount) / 100
            else:
                amount = allowance.amount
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
    
    # @staticmethod
    # @transaction.atomic
    # def bulk_update_allowances(
    #     structure: SalaryStructure, 
    #     allowances_data: List[Dict]
    # ) -> List[SalaryStructureAllowance]:
    #     """
    #     Bulk update allowances for a salary structure
        
    #     Args:
    #         structure: SalaryStructure instance
    #         allowances_data: List of allowance dictionaries
            
    #     Returns:
    #         List of created/updated allowances
    #     """
    #     # Remove existing allowances
    #     structure.salarystructureallowance_set.all().delete()
        
    #     # Create new allowances
    #     allowances = []
    #     for data in allowances_data:
    #         allowance = SalaryStructureAllowance.objects.create(
    #             salary_structure=structure,
    #             allowance_type_id=data['allowance_type_id'],
    #             amount=data['amount'],
    #             is_percentage=data.get('is_percentage', False)
    #         )
    #         allowances.append(allowance)
        
    #     return allowances
    
    # @staticmethod
    # @transaction.atomic
    # def bulk_update_deductions(
    #     structure: SalaryStructure, 
    #     deductions_data: List[Dict]
    # ) -> List[SalaryStructureDeduction]:
    #     """
    #     Bulk update deductions for a salary structure
        
    #     Args:
    #         structure: SalaryStructure instance
    #         deductions_data: List of deduction dictionaries
            
    #     Returns:
    #         List of created/updated deductions
    #     """
    #     # Remove existing deductions
    #     structure.salarystructurededuction_set.all().delete()
        
    #     # Create new deductions
    #     deductions = []
    #     for data in deductions_data:
    #         deduction = SalaryStructureDeduction.objects.create(
    #             salary_structure=structure,
    #             deduction_type_id=data['deduction_type_id'],
    #             amount=data['amount'],
    #             is_percentage=data.get('is_percentage', False)
    #         )
    #         deductions.append(deduction)
        
    #     return deductions


class PayrollCalculationUtils:
    """Utility class for payroll calculations"""
    
    @staticmethod
    def calculate_allowance_amount(
        allowance: EmployeeAllowance, 
        base_salary: Decimal
    ) -> Decimal:
        """
        Calculate actual allowance amount based on type
        
        Args:
            allowance: SalaryStructureAllowance instance
            base_salary: Employee's base salary
            
        Returns:
            Calculated allowance amount
        """
        if allowance.allowance_type.calculation_type == 'FIXED':
            return allowance.get_amount()
        elif allowance.allowance_type.calculation_type == 'PERCENTAGE':
            print(allowance.get_amount())
            return (base_salary * allowance.get_amount()) / 100
        
    
    @staticmethod
    def calculate_deduction_amount(
        deduction: EmployeeDeduction, 
        gross_salary: Decimal
    ) -> Decimal:
        """
        Calculate actual deduction amount based on type
        
        Args:
            deduction: SalaryStructureDeduction instance
            gross_salary: Employee's gross salary
            
        Returns:
            Calculated deduction amount
        """
        if deduction.deduction_type.calculation_type == "FIXED":
            return deduction.get_effective_amount()
        elif deduction.deduction_type.calculation_type == "PERCENTAGE":
            return (gross_salary * deduction.get_effective_amount()) / 100
        elif deduction.deduction_type.calculation_type == "VARIABLE":
            return deduction.get_effective_amount()
    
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