# payroll_workflow_manager.py - Comprehensive Payroll Workflow Management

from decimal import Decimal
from typing import Dict, List, Optional, Tuple

from django.db import transaction
from django.utils import timezone

from employee.models import EmployeeBasicInformation
from service_payroll.models import (
    PayrollRun, PayrollRecord, PayrollLineItem, PaymentMethod,
    PayPeriod, SalaryStructure, EmployeeAllowance, EmployeeDeduction,
    EmployeeLoan, OvertimeRecord, BonusRecord
)
from service_payroll.utils.utils_payroll.utils_payroll import AdvancedPayrollCalculationUtils, PayrollIntegrationUtils
from service_payroll.utils.utils_salary_structure import PayrollCalculationUtils


class PayrollWorkflowManager:
    """
    Comprehensive workflow manager for payroll processing.
    Handles the complete payroll lifecycle from initiation to completion.
    """

    def __init__(self, company_id: int, pay_period_id: int):
        self.company_id = company_id
        self.pay_period_id = pay_period_id
        self.errors = []
        self.warnings = []

    def initiate_payroll_run(self, run_name: str, user_id: str = None) -> Optional['PayrollRun']:
        """
        Initiate a new payroll run with validation.

        Args:
            run_name: Name for the payroll run
            user_id: ID of the user initiating the payroll

        Returns:
            PayrollRun instance if successful, None otherwise
        """
        try:
            with transaction.atomic():
                # Validate pay period
                pay_period = PayPeriod.objects.get(
                    id=self.pay_period_id,
                    company_id=self.company_id
                )

                if pay_period.status not in ['OPEN', 'PROCESSING']:
                    self.errors.append("Pay period must be open or processing to create payroll run")
                    return None

                # Check for existing payroll run
                existing_run = PayrollRun.objects.filter(
                    company_id=self.company_id,
                    pay_period=pay_period
                ).first()

                if existing_run:
                    self.errors.append("Payroll run already exists for this pay period")
                    return None

                # Create payroll run
                payroll_run = PayrollRun.objects.create(
                    company_id=self.company_id,
                    pay_period=pay_period,
                    run_name=run_name,
                    status='DRAFT'
                )

                # Update pay period status
                if pay_period.status == 'OPEN':
                    pay_period.status = 'PROCESSING'
                    pay_period.save()

                return payroll_run

        except Exception as e:
            self.errors.append(f"Failed to initiate payroll run: {str(e)}")
            return None

    def validate_payroll_prerequisites(self, payroll_run: 'PayrollRun') -> bool:
        """
        Validate all prerequisites before payroll calculation.

        Args:
            payroll_run: PayrollRun instance

        Returns:
            Boolean indicating if all prerequisites are met
        """
        validation_passed = True

        try:
            # Check active employees
            active_employees = EmployeeBasicInformation.objects.filter(
                employee_company_id=self.company_id,
                employee_status='ACTIVE'
            )

            if not active_employees.exists():
                self.errors.append("No active employees found for payroll calculation")
                validation_passed = False

            # Check salary structures
            employees_without_structure = []
            for employee in active_employees:
                structure = SalaryStructure.objects.filter(
                    company_id=self.company_id,
                    employees=employee,
                    is_active=True
                ).first()

                if not structure:
                    employees_without_structure.append(employee.employee_id)

            if employees_without_structure:
                self.warnings.append(
                    f"Employees without salary structure: {', '.join(employees_without_structure)}"
                )

            # Check payroll settings
            from ..models import PayrollSettings
            payroll_settings = PayrollSettings.objects.filter(
                company_id=self.company_id
            ).first()

            if not payroll_settings:
                self.warnings.append("No payroll settings configured for company")

            # Check for pending approvals
            pending_overtime = OvertimeRecord.objects.filter(
                employee__employee_company_id=self.company_id,
                overtime_date__range=[payroll_run.pay_period.start_date, payroll_run.pay_period.end_date],
                status='PENDING'
            ).count()

            if pending_overtime > 0:
                self.warnings.append(f"{pending_overtime} overtime records pending approval")

            pending_bonuses = BonusRecord.objects.filter(
                employee__employee_company_id=self.company_id,
                bonus_date__range=[payroll_run.pay_period.start_date, payroll_run.pay_period.end_date],
                status='PENDING'
            ).count()

            if pending_bonuses > 0:
                self.warnings.append(f"{pending_bonuses} bonus records pending approval")

            # Check for loan disbursements
            pending_loans = EmployeeLoan.objects.filter(
                employee__employee_company_id=self.company_id,
                status='APPROVED',
                disbursement_date__isnull=True
            ).count()

            if pending_loans > 0:
                self.warnings.append(f"{pending_loans} loans approved but not disbursed")

            return validation_passed

        except Exception as e:
            self.errors.append(f"Validation error: {str(e)}")
            return False

    def calculate_payroll_for_employee(self, payroll_run: 'PayrollRun',
                                       employee: 'EmployeeBasicInformation',
                                       calculation_options: Dict = None) -> Optional['PayrollRecord']:
        """
        Calculate payroll for a single employee with comprehensive logic.

        Args:
            payroll_run: PayrollRun instance
            employee: Employee instance
            calculation_options: Dictionary with calculation preferences

        Returns:
            PayrollRecord instance if successful, None otherwise
        """
        try:
            options = calculation_options or {}
            include_overtime = options.get('include_overtime', True)
            include_bonuses = options.get('include_bonuses', True)
            include_loans = options.get('include_loans', True)
            include_advances = options.get('include_advances', True)
            prorate_salary = options.get('prorate_salary', True)

            # Get employee's salary structure
            salary_structure = SalaryStructure.objects.filter(
                company=payroll_run.company,
                employees=employee,
                is_active=True
            ).first()

            if not salary_structure:
                self.warnings.append(f"No salary structure found for employee {employee.employee_id}")
                return None

            # Calculate base salary (with proration if needed)
            base_salary = salary_structure.base_salary

            if prorate_salary:
                base_salary = AdvancedPayrollCalculationUtils.calculate_prorated_salary(
                    base_salary,
                    payroll_run.pay_period.start_date,
                    payroll_run.pay_period.end_date,
                    employee.employee_joining_date
                )

            # Calculate allowances
            total_allowances, allowance_items = self._calculate_allowances(
                employee, base_salary, salary_structure
            )

            # Calculate overtime
            total_overtime, overtime_hours, overtime_items = self._calculate_overtime(
                employee, payroll_run.pay_period, base_salary, include_overtime
            )

            # Calculate bonuses
            total_bonuses, bonus_items = self._calculate_bonuses(
                employee, payroll_run.pay_period, include_bonuses
            )

            # Calculate gross salary
            gross_salary = base_salary + total_allowances + total_overtime + total_bonuses

            # Calculate deductions
            total_deductions, deduction_items = self._calculate_deductions(
                employee, gross_salary, salary_structure
            )

            # Calculate tax deductions
            tax_deductions, tax_breakdown = AdvancedPayrollCalculationUtils.calculate_tax_deduction(
                gross_salary, employee, payroll_run.company.id
            )
            total_deductions += tax_deductions

            # Calculate loan deductions
            loan_deductions, loan_items = self._calculate_loan_deductions(
                employee, payroll_run.pay_period, include_loans
            )
            total_deductions += loan_deductions

            # Calculate advance recoveries
            advance_deductions, advance_items = self._calculate_advance_recoveries(
                employee, payroll_run.pay_period, include_advances
            )
            total_deductions += advance_deductions

            # Calculate net salary
            net_salary = gross_salary - total_deductions

            # Calculate working days
            working_days_data = self._calculate_working_days(
                employee, payroll_run.pay_period
            )

            # Create payroll record
            with transaction.atomic():
                payroll_record = PayrollRecord.objects.create(
                    payroll_run=payroll_run,
                    employee=employee,
                    base_salary=base_salary,
                    total_allowances=total_allowances,
                    total_overtime=total_overtime,
                    total_bonuses=total_bonuses,
                    gross_salary=gross_salary,
                    total_deductions=total_deductions,
                    tax_deductions=tax_deductions,
                    loan_deductions=loan_deductions,
                    advance_deductions=advance_deductions,
                    net_salary=net_salary,
                    overtime_hours=overtime_hours,
                    **working_days_data
                )

                # Create line items
                all_items = (allowance_items + overtime_items + bonus_items +
                             deduction_items + loan_items + advance_items)

                # Add tax deduction line item
                if tax_deductions > 0:
                    all_items.append({
                        'line_item_type': 'TAX',
                        'description': 'Income Tax',
                        'amount': tax_deductions
                    })

                for item_data in all_items:
                    PayrollLineItem.objects.create(
                        payroll_record=payroll_record,
                        **item_data
                    )

                return payroll_record

        except Exception as e:
            self.errors.append(f"Error calculating payroll for employee {employee.employee_id}: {str(e)}")
            return None

    def _calculate_allowances(self, employee: 'EmployeeBasicInformation',
                              base_salary: Decimal, salary_structure: 'SalaryStructure') -> Tuple[Decimal, List[Dict]]:
        """Calculate employee allowances"""
        total_allowances = Decimal('0.00')
        allowance_items = []

        try:
            # Get structure allowances
            structure_allowances = salary_structure.salarystructureallowance_set.select_related('allowance_type').all()

            for allowance in structure_allowances:
                amount = PayrollCalculationUtils.calculate_allowance_amount(allowance, base_salary)
                total_allowances += amount

                allowance_items.append({
                    'line_item_type': 'ALLOWANCE',
                    'description': allowance.allowance_type.allowance_name,
                    'amount': amount,
                    'allowance_type': allowance.allowance_type
                })

            # Get employee-specific allowances
            employee_allowances = EmployeeAllowance.objects.filter(
                employee=employee,
                is_active=True
            ).select_related('allowance_type')

            for allowance in employee_allowances:
                amount = PayrollCalculationUtils.calculate_allowance_amount(allowance, base_salary)
                total_allowances += amount

                allowance_items.append({
                    'line_item_type': 'ALLOWANCE',
                    'description': f"{allowance.allowance_type.allowance_name} (Special)",
                    'amount': amount,
                    'allowance_type': allowance.allowance_type
                })

        except Exception as e:
            self.warnings.append(f"Error calculating allowances for {employee.employee_id}: {str(e)}")

        return total_allowances, allowance_items

    def _calculate_overtime(self, employee: 'EmployeeBasicInformation',
                            pay_period: 'PayPeriod', base_salary: Decimal,
                            include_overtime: bool) -> Tuple[Decimal, Decimal, List[Dict]]:
        """Calculate overtime payments"""
        total_overtime = Decimal('0.00')
        total_hours = Decimal('0.00')
        overtime_items = []

        if not include_overtime:
            return total_overtime, total_hours, overtime_items

        try:
            overtime_records = OvertimeRecord.objects.filter(
                employee=employee,
                overtime_date__range=[pay_period.start_date, pay_period.end_date],
                status='APPROVED'
            )

            for overtime in overtime_records:
                total_overtime += overtime.total_amount
                total_hours += overtime.hours_worked

                overtime_items.append({
                    'line_item_type': 'OVERTIME',
                    'description': f"Overtime - {overtime.overtime_date}",
                    'amount': overtime.total_amount,
                    'overtime_record': overtime
                })

        except Exception as e:
            self.warnings.append(f"Error calculating overtime for {employee.employee_id}: {str(e)}")

        return total_overtime, total_hours, overtime_items

    def _calculate_bonuses(self, employee: 'EmployeeBasicInformation',
                           pay_period: 'PayPeriod', include_bonuses: bool) -> Tuple[Decimal, List[Dict]]:
        """Calculate bonus payments"""
        total_bonuses = Decimal('0.00')
        bonus_items = []

        if not include_bonuses:
            return total_bonuses, bonus_items

        try:
            bonus_records = BonusRecord.objects.filter(
                employee=employee,
                bonus_date__range=[pay_period.start_date, pay_period.end_date],
                status='APPROVED'
            ).select_related('bonus_type')

            for bonus in bonus_records:
                total_bonuses += bonus.bonus_amount

                bonus_items.append({
                    'line_item_type': 'BONUS',
                    'description': f"Bonus - {bonus.bonus_type.bonus_name}",
                    'amount': bonus.bonus_amount,
                    'bonus_record': bonus
                })

        except Exception as e:
            self.warnings.append(f"Error calculating bonuses for {employee.employee_id}: {str(e)}")

        return total_bonuses, bonus_items

    def _calculate_deductions(self, employee: 'EmployeeBasicInformation',
                              gross_salary: Decimal, salary_structure: 'SalaryStructure') -> Tuple[Decimal, List[Dict]]:
        """Calculate regular deductions"""
        total_deductions = Decimal('0.00')
        deduction_items = []

        try:
            # Get structure deductions
            structure_deductions = salary_structure.salarystructurededuction_set.select_related('deduction_type').all()

            for deduction in structure_deductions:
                amount = PayrollCalculationUtils.calculate_deduction_amount(deduction, gross_salary)
                total_deductions += amount

                deduction_items.append({
                    'line_item_type': 'DEDUCTION',
                    'description': deduction.deduction_type.deduction_name,
                    'amount': amount,
                    'deduction_type': deduction.deduction_type
                })

            # Get employee-specific deductions
            employee_deductions = EmployeeDeduction.objects.filter(
                employee=employee,
                is_active=True
            ).select_related('deduction_type')

            for deduction in employee_deductions:
                amount = PayrollCalculationUtils.calculate_deduction_amount(deduction, gross_salary)
                total_deductions += amount

                deduction_items.append({
                    'line_item_type': 'DEDUCTION',
                    'description': f"{deduction.deduction_type.deduction_name} (Special)",
                    'amount': amount,
                    'deduction_type': deduction.deduction_type
                })

        except Exception as e:
            self.warnings.append(f"Error calculating deductions for {employee.employee_id}: {str(e)}")

        return total_deductions, deduction_items

    def _calculate_loan_deductions(self, employee: 'EmployeeBasicInformation',
                                   pay_period: 'PayPeriod', include_loans: bool) -> Tuple[Decimal, List[Dict]]:
        """Calculate loan installment deductions"""
        total_deductions = Decimal('0.00')
        loan_items = []

        if not include_loans:
            return total_deductions, loan_items

        try:
            loan_deductions, loan_details = AdvancedPayrollCalculationUtils.calculate_loan_installment_deduction(
                employee, pay_period
            )

            total_deductions = loan_deductions

            for detail in loan_details:
                loan_items.append({
                    'line_item_type': 'LOAN',
                    'description': f"Loan Repayment - {detail['loan_type']}",
                    'amount': detail['installment_amount'],
                    'loan_id': detail['loan_id']
                })

        except Exception as e:
            self.warnings.append(f"Error calculating loan deductions for {employee.employee_id}: {str(e)}")

        return total_deductions, loan_items

    def _calculate_advance_recoveries(self, employee: 'EmployeeBasicInformation',
                                      pay_period: 'PayPeriod', include_advances: bool) -> Tuple[Decimal, List[Dict]]:
        """Calculate salary advance recoveries"""
        total_recoveries = Decimal('0.00')
        advance_items = []

        if not include_advances:
            return total_recoveries, advance_items

        try:
            advance_recoveries, advance_details = AdvancedPayrollCalculationUtils.calculate_advance_recovery(
                employee, pay_period
            )

            total_recoveries = advance_recoveries

            for detail in advance_details:
                advance_items.append({
                    'line_item_type': 'ADVANCE',
                    'description': f"Advance Recovery - {detail['advance_date']}",
                    'amount': detail['recovery_amount'],
                    'advance_id': detail['advance_id']
                })

        except Exception as e:
            self.warnings.append(f"Error calculating advance recoveries for {employee.employee_id}: {str(e)}")

        return total_recoveries, advance_items

    def _calculate_working_days(self, employee: 'EmployeeBasicInformation',
                                pay_period: 'PayPeriod') -> Dict:
        """Calculate working days information"""
        # This is a simplified calculation - can be enhanced with attendance integration
        total_working_days = (pay_period.end_date - pay_period.start_date).days + 1

        # In a real implementation, this would integrate with attendance system
        days_worked = total_working_days  # Assuming full attendance
        days_absent = 0
        days_on_leave = 0

        return {
            'total_working_days': total_working_days,
            'days_worked': days_worked,
            'days_absent': days_absent,
            'days_on_leave': days_on_leave
        }

    def process_complete_payroll(self, payroll_run: 'PayrollRun',
                                 calculation_options: Dict = None) -> Dict:
        """
        Process complete payroll for all eligible employees.

        Args:
            payroll_run: PayrollRun instance
            calculation_options: Dictionary with calculation preferences

        Returns:
            Dictionary with processing results
        """
        try:
            # Validate prerequisites
            if not self.validate_payroll_prerequisites(payroll_run):
                return {
                    'success': False,
                    'errors': self.errors,
                    'warnings': self.warnings
                }

            # Update payroll run status
            payroll_run.status = 'PROCESSING'
            payroll_run.calculation_started_at = timezone.now()
            payroll_run.save()

            # Get eligible employees
            options = calculation_options or {}
            employee_ids = options.get('employee_ids', [])

            if employee_ids:
                employees = EmployeeBasicInformation.objects.filter(
                    employee_id__in=employee_ids,
                    employee_company=payroll_run.company,
                    employee_status='ACTIVE'
                )
            else:
                employees = EmployeeBasicInformation.objects.filter(
                    employee_company=payroll_run.company,
                    employee_status='ACTIVE'
                )

            # Clear existing records if any
            payroll_run.payroll_records.all().delete()

            # Process each employee
            processed_count = 0
            failed_employees = []
            total_gross = Decimal('0.00')
            total_deductions = Decimal('0.00')
            total_net = Decimal('0.00')

            for employee in employees:
                payroll_record = self.calculate_payroll_for_employee(
                    payroll_run, employee, calculation_options
                )

                if payroll_record:
                    processed_count += 1
                    total_gross += payroll_record.gross_salary
                    total_deductions += payroll_record.total_deductions
                    total_net += payroll_record.net_salary
                else:
                    failed_employees.append(employee.employee_id)

            # Update payroll run totals
            payroll_run.total_employees = processed_count
            payroll_run.total_gross_pay = total_gross
            payroll_run.total_deductions = total_deductions
            payroll_run.total_net_pay = total_net
            payroll_run.status = 'CALCULATED'
            payroll_run.calculation_completed_at = timezone.now()
            payroll_run.save()

            return {
                'success': True,
                'processed_employees': processed_count,
                'failed_employees': failed_employees,
                'total_gross_pay': total_gross,
                'total_deductions': total_deductions,
                'total_net_pay': total_net,
                'warnings': self.warnings,
                'errors': self.errors
            }

        except Exception as e:
            # Revert payroll run status on error
            payroll_run.status = 'DRAFT'
            payroll_run.save()

            return {
                'success': False,
                'error': str(e),
                'warnings': self.warnings,
                'errors': self.errors
            }

    def approve_payroll_run(self, payroll_run: 'PayrollRun',
                            approved_by_id: str, approval_notes: str = '') -> Dict:
        """
        Approve a calculated payroll run.

        Args:
            payroll_run: PayrollRun instance
            approved_by_id: Employee ID of approver
            approval_notes: Optional approval notes

        Returns:
            Dictionary with approval results
        """
        try:
            if payroll_run.status != 'CALCULATED':
                return {
                    'success': False,
                    'error': 'Payroll run must be calculated before approval'
                }

            # Validate approver
            approver = EmployeeBasicInformation.objects.get(employee_id=approved_by_id)

            # Final validation before approval
            validation_results = []
            for record in payroll_run.payroll_records.all():
                validation = AdvancedPayrollCalculationUtils.validate_payroll_calculation(record)
                if not validation['is_valid']:
                    validation_results.append({
                        'employee_id': record.employee.employee_id,
                        'errors': validation['errors']
                    })

            if validation_results:
                return {
                    'success': False,
                    'error': 'Payroll validation failed',
                    'validation_errors': validation_results
                }

            # Approve payroll run
            with transaction.atomic():
                payroll_run.status = 'APPROVED'
                payroll_run.approved_by = approver
                payroll_run.approved_at = timezone.now()
                payroll_run.notes = approval_notes
                payroll_run.save()

            return {
                'success': True,
                'approved_by': approved_by_id,
                'approved_at': payroll_run.approved_at,
                'message': 'Payroll run approved successfully'
            }

        except Exception as e:
            return {
                'success': False,
                'error': f'Approval failed: {str(e)}'
            }

    def finalize_payroll_run(self, payroll_run: 'PayrollRun') -> Dict:
        """
        Finalize an approved payroll run and update related balances.

        Args:
            payroll_run: PayrollRun instance

        Returns:
            Dictionary with finalization results
        """
        try:
            if payroll_run.status != 'APPROVED':
                return {
                    'success': False,
                    'error': 'Payroll run must be approved before finalization'
                }

            with transaction.atomic():
                # Update payroll run status
                payroll_run.status = 'FINALIZED'
                payroll_run.finalized_at = timezone.now()
                payroll_run.save()

                # Update loan balances
                loan_update_result = PayrollIntegrationUtils.update_loan_balances_after_payroll(payroll_run)

                # Update advance balances
                advance_update_result = PayrollIntegrationUtils.update_advance_balances_after_payroll(payroll_run)

                # Update pay period status
                pay_period = payroll_run.pay_period
                pay_period.status = 'CLOSED'
                pay_period.payroll_processed_date = timezone.now()
                pay_period.save()

            return {
                'success': True,
                'finalized_at': payroll_run.finalized_at,
                'loan_updates': loan_update_result,
                'advance_updates': advance_update_result,
                'message': 'Payroll run finalized successfully'
            }

        except Exception as e:
            return {
                'success': False,
                'error': f'Finalization failed: {str(e)}'
            }

    def get_errors(self) -> List[str]:
        """Get list of errors encountered during processing"""
        return self.errors

    def get_warnings(self) -> List[str]:
        """Get list of warnings encountered during processing"""
        return self.warnings

    def clear_errors_and_warnings(self):
        """Clear errors and warnings lists"""
        self.errors = []
        self.warnings = []


class PayrollValidationManager:
    """
    Manager for validating payroll data and ensuring accuracy.
    """

    @staticmethod
    def validate_payroll_run_consistency(payroll_run: 'PayrollRun') -> Dict:
        """
        Validate the consistency of a payroll run.

        Args:
            payroll_run: PayrollRun instance

        Returns:
            Dictionary with validation results
        """
        validation_results = {
            'is_valid': True,
            'errors': [],
            'warnings': [],
            'summary': {}
        }

        try:
            records = payroll_run.payroll_records.all()

            # Calculate totals from records
            calculated_totals = {
                'employees': records.count(),
                'gross_pay': sum(record.gross_salary for record in records),
                'deductions': sum(record.total_deductions for record in records),
                'net_pay': sum(record.net_salary for record in records)
            }

            # Compare with payroll run totals
            if calculated_totals['employees'] != payroll_run.total_employees:
                validation_results['errors'].append(
                    f"Employee count mismatch: calculated {calculated_totals['employees']}, "
                    f"recorded {payroll_run.total_employees}"
                )
                validation_results['is_valid'] = False

            if abs(calculated_totals['gross_pay'] - payroll_run.total_gross_pay) > Decimal('0.01'):
                validation_results['errors'].append(
                    f"Gross pay mismatch: calculated {calculated_totals['gross_pay']}, "
                    f"recorded {payroll_run.total_gross_pay}"
                )
                validation_results['is_valid'] = False

            if abs(calculated_totals['deductions'] - payroll_run.total_deductions) > Decimal('0.01'):
                validation_results['errors'].append(
                    f"Deductions mismatch: calculated {calculated_totals['deductions']}, "
                    f"recorded {payroll_run.total_deductions}"
                )
                validation_results['is_valid'] = False

            if abs(calculated_totals['net_pay'] - payroll_run.total_net_pay) > Decimal('0.01'):
                validation_results['errors'].append(
                    f"Net pay mismatch: calculated {calculated_totals['net_pay']}, "
                    f"recorded {payroll_run.total_net_pay}"
                )
                validation_results['is_valid'] = False

            # Validate individual records
            invalid_records = []
            for record in records:
                record_validation = AdvancedPayrollCalculationUtils.validate_payroll_calculation(record)
                if not record_validation['is_valid']:
                    invalid_records.append({
                        'employee_id': record.employee.employee_id,
                        'errors': record_validation['errors']
                    })

            if invalid_records:
                validation_results['warnings'].append(f"{len(invalid_records)} records have validation issues")
                validation_results['invalid_records'] = invalid_records

            validation_results['summary'] = calculated_totals

        except Exception as e:
            validation_results['errors'].append(f"Validation error: {str(e)}")
            validation_results['is_valid'] = False

        return validation_results

    @staticmethod
    def validate_employee_payment_methods(payroll_run: 'PayrollRun') -> Dict:
        """
        Validate that all employees have valid payment methods.

        Args:
            payroll_run: PayrollRun instance

        Returns:
            Dictionary with validation results
        """
        validation_results = {
            'is_valid': True,
            'employees_without_payment_method': [],
            'employees_with_inactive_methods': [],
            'employees_with_invalid_bank_details': []
        }

        try:
            records = payroll_run.payroll_records.filter(net_salary__gt=0)

            for record in records:
                employee = record.employee

                # Check if employee has any payment method
                payment_methods = PaymentMethod.objects.filter(
                    employee=employee,
                    is_active=True
                )

                if not payment_methods.exists():
                    validation_results['employees_without_payment_method'].append(employee.employee_id)
                    validation_results['is_valid'] = False
                    continue

                # Check if employee has primary payment method
                primary_method = payment_methods.filter(is_primary=True).first()

                if not primary_method:
                    validation_results['employees_with_inactive_methods'].append(employee.employee_id)
                    validation_results['is_valid'] = False
                    continue

                # Validate bank details for bank transfers
                if primary_method.method_type == 'BANK':
                    credentials = primary_method.credentials
                    required_fields = ['bank_name', 'account_number', 'routing_number']

                    missing_fields = [field for field in required_fields if not credentials.get(field)]

                    if missing_fields:
                        validation_results['employees_with_invalid_bank_details'].append({
                            'employee_id': employee.employee_id,
                            'missing_fields': missing_fields
                        })
                        validation_results['is_valid'] = False

        except Exception as e:
            validation_results['error'] = str(e)
            validation_results['is_valid'] = False

        return validation_results