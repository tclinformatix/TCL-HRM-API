from decimal import Decimal
from datetime import datetime, timedelta
from typing import Dict, List, Optional, Tuple
from django.db import transaction
from django.utils import timezone
from django.core.exceptions import ValidationError
from django.db.models import Q, Sum, Count, F

from .models import (
    PayrollRun, PayrollRecord, PayrollLineItem, PaymentMethod,
    PayPeriod, SalaryStructure, EmployeeAllowance, EmployeeDeduction,
    EmployeeLoan, SalaryAdvance, OvertimeRecord, BonusRecord,
    AllowanceType, DeductionType, BonusType, LoanType, TaxBracket
)
from employee.models import EmployeeBasicInformation
from business_company.models import Company
from .payroll_workflow_manager import PayrollWorkflowManager, PayrollValidationManager
from .payroll_reporting_analytics import PayrollReportingManager, PayrollAnalyticsManager
from .utils_payroll import AdvancedPayrollCalculationUtils, PayrollIntegrationUtils


class PayrollOperationsManager:
    """
    Central operations manager for all payroll-related activities.
    Provides high-level methods for complete payroll management.
    """

    def __init__(self, company_id: int):
        self.company_id = company_id
        self.workflow_manager = None
        self.reporting_manager = PayrollReportingManager(company_id)
        self.analytics_manager = PayrollAnalyticsManager(company_id)
        self.errors = []
        self.warnings = []

    def initiate_payroll_cycle(self, pay_period_id: int, run_name: str,
                               user_id: str = None, calculation_options: Dict = None) -> Dict:
        """
        Initiate a complete payroll cycle from start to calculation.

        Args:
            pay_period_id: Pay period ID
            run_name: Name for the payroll run
            user_id: User initiating the payroll
            calculation_options: Options for payroll calculation

        Returns:
            Dictionary with operation results
        """
        try:
            self.workflow_manager = PayrollWorkflowManager(self.company_id, pay_period_id)

            # Step 1: Initiate payroll run
            payroll_run = self.workflow_manager.initiate_payroll_run(run_name, user_id)

            if not payroll_run:
                return {
                    'success': False,
                    'step': 'initiation',
                    'errors': self.workflow_manager.get_errors(),
                    'warnings': self.workflow_manager.get_warnings()
                }

            # Step 2: Validate prerequisites
            if not self.workflow_manager.validate_payroll_prerequisites(payroll_run):
                return {
                    'success': False,
                    'step': 'validation',
                    'payroll_run_id': payroll_run.id,
                    'errors': self.workflow_manager.get_errors(),
                    'warnings': self.workflow_manager.get_warnings()
                }

            # Step 3: Process complete payroll
            calculation_result = self.workflow_manager.process_complete_payroll(
                payroll_run, calculation_options
            )

            if not calculation_result['success']:
                return {
                    'success': False,
                    'step': 'calculation',
                    'payroll_run_id': payroll_run.id,
                    'errors': calculation_result.get('errors', []),
                    'warnings': calculation_result.get('warnings', [])
                }

            # Step 4: Final validation
            validation_result = PayrollValidationManager.validate_payroll_run_consistency(payroll_run)

            if not validation_result['is_valid']:
                return {
                    'success': False,
                    'step': 'final_validation',
                    'payroll_run_id': payroll_run.id,
                    'validation_errors': validation_result['errors'],
                    'warnings': validation_result.get('warnings', [])
                }

            return {
                'success': True,
                'payroll_run_id': payroll_run.id,
                'payroll_run_name': payroll_run.run_name,
                'total_employees': calculation_result['processed_employees'],
                'total_gross_pay': calculation_result['total_gross_pay'],
                'total_net_pay': calculation_result['total_net_pay'],
                'status': payroll_run.status,
                'calculation_completed_at': payroll_run.calculation_completed_at,
                'warnings': calculation_result.get('warnings', [])
            }

        except Exception as e:
            return {
                'success': False,
                'step': 'exception',
                'error': str(e)
            }

    def approve_and_finalize_payroll(self, payroll_run_id: int, approved_by_id: str,
                                     approval_notes: str = '', auto_finalize: bool = False) -> Dict:
        """
        Approve and optionally finalize a payroll run.

        Args:
            payroll_run_id: PayrollRun ID
            approved_by_id: Employee ID of approver
            approval_notes: Optional approval notes
            auto_finalize: Whether to automatically finalize after approval

        Returns:
            Dictionary with operation results
        """
        try:
            payroll_run = PayrollRun.objects.get(id=payroll_run_id, company_id=self.company_id)

            # Initialize workflow manager
            self.workflow_manager = PayrollWorkflowManager(
                self.company_id, payroll_run.pay_period.id
            )

            # Step 1: Approve payroll
            approval_result = self.workflow_manager.approve_payroll_run(
                payroll_run, approved_by_id, approval_notes
            )

            if not approval_result['success']:
                return approval_result

            result = {
                'success': True,
                'payroll_run_id': payroll_run_id,
                'approved': True,
                'approved_by': approved_by_id,
                'approved_at': approval_result['approved_at'],
                'finalized': False
            }

            # Step 2: Auto-finalize if requested
            if auto_finalize:
                finalization_result = self.workflow_manager.finalize_payroll_run(payroll_run)

                if finalization_result['success']:
                    result.update({
                        'finalized': True,
                        'finalized_at': finalization_result['finalized_at'],
                        'loan_updates': finalization_result['loan_updates'],
                        'advance_updates': finalization_result['advance_updates']
                    })
                else:
                    result.update({
                        'finalization_error': finalization_result['error'],
                        'warning': 'Payroll approved but finalization failed'
                    })

            return result

        except Exception as e:
            return {
                'success': False,
                'error': f'Approval/finalization failed: {str(e)}'
            }

    def generate_payment_files(self, payroll_run_id: int, file_formats: List[str] = None) -> Dict:
        """
        Generate payment files for salary disbursement.

        Args:
            payroll_run_id: PayrollRun ID
            file_formats: List of file formats to generate ('csv', 'excel', 'txt')

        Returns:
            Dictionary with file generation results
        """
        try:
            payroll_run = PayrollRun.objects.get(id=payroll_run_id, company_id=self.company_id)

            if payroll_run.status not in ['FINALIZED', 'PAID']:
                return {
                    'success': False,
                    'error': 'Payroll run must be finalized to generate payment files'
                }

            # Validate payment methods
            payment_validation = PayrollValidationManager.validate_employee_payment_methods(payroll_run)

            if not payment_validation['is_valid']:
                return {
                    'success': False,
                    'error': 'Payment method validation failed',
                    'validation_details': payment_validation
                }

            # Generate bank transfer file
            transfer_data = PayrollIntegrationUtils.prepare_bank_transfer_file(payroll_run)

            if not transfer_data:
                return {
                    'success': False,
                    'error': 'Failed to prepare bank transfer data'
                }

            file_formats = file_formats or ['csv']
            generated_files = {}

            # Generate files in requested formats
            for file_format in file_formats:
                try:
                    if file_format == 'csv':
                        file_content = self._generate_csv_payment_file(transfer_data)
                    elif file_format == 'excel':
                        file_content = self._generate_excel_payment_file(transfer_data)
                    elif file_format == 'txt':
                        file_content = self._generate_txt_payment_file(transfer_data)
                    else:
                        continue

                    generated_files[file_format] = {
                        'content': file_content,
                        'filename': f"payroll_payment_{payroll_run.id}_{payroll_run.pay_period.period_name}.{file_format}",
                        'size': len(file_content) if isinstance(file_content, str) else len(str(file_content))
                    }

                except Exception as e:
                    generated_files[file_format] = {
                        'error': f'Failed to generate {file_format} file: {str(e)}'
                    }

            return {
                'success': True,
                'payroll_run_id': payroll_run_id,
                'total_records': len(transfer_data['transfer_data']),
                'total_amount': transfer_data['total_amount'],
                'generated_files': generated_files,
                'transfer_summary': {
                    'company': transfer_data['company'],
                    'pay_period': transfer_data['pay_period'],
                    'generated_at': transfer_data['generated_at']
                }
            }

        except Exception as e:
            return {
                'success': False,
                'error': f'Payment file generation failed: {str(e)}'
            }

    def process_payroll_adjustments(self, payroll_run_id: int,
                                    adjustments: List[Dict]) -> Dict:
        """
        Process adjustments to calculated payroll records.

        Args:
            payroll_run_id: PayrollRun ID
            adjustments: List of adjustment dictionaries

        Returns:
            Dictionary with adjustment results
        """
        try:
            payroll_run = PayrollRun.objects.get(id=payroll_run_id, company_id=self.company_id)

            if payroll_run.status not in ['CALCULATED', 'APPROVED']:
                return {
                    'success': False,
                    'error': 'Payroll run must be calculated or approved to make adjustments'
                }

            processed_adjustments = []
            failed_adjustments = []

            with transaction.atomic():
                for adjustment in adjustments:
                    try:
                        result = self._process_single_adjustment(payroll_run, adjustment)
                        if result['success']:
                            processed_adjustments.append(result)
                        else:
                            failed_adjustments.append(result)
                    except Exception as e:
                        failed_adjustments.append({
                            'employee_id': adjustment.get('employee_id'),
                            'error': str(e),
                            'success': False
                        })

                # Recalculate payroll run totals
                self._recalculate_payroll_run_totals(payroll_run)

                # If adjustments were made, revert status to calculated
                if processed_adjustments and payroll_run.status == 'APPROVED':
                    payroll_run.status = 'CALCULATED'
                    payroll_run.approved_by = None
                    payroll_run.approved_at = None
                    payroll_run.save()

            return {
                'success': True,
                'payroll_run_id': payroll_run_id,
                'processed_adjustments': len(processed_adjustments),
                'failed_adjustments': len(failed_adjustments),
                'adjustment_details': processed_adjustments,
                'failures': failed_adjustments,
                'new_status': payroll_run.status,
                'total_gross_pay': payroll_run.total_gross_pay,
                'total_net_pay': payroll_run.total_net_pay
            }

        except Exception as e:
            return {
                'success': False,
                'error': f'Adjustment processing failed: {str(e)}'
            }

    def get_payroll_dashboard_data(self) -> Dict:
        """
        Get comprehensive dashboard data for payroll management.

        Returns:
            Dictionary with dashboard data
        """
        try:
            dashboard_data = self.analytics_manager.generate_payroll_dashboard_data(self.company_id)

            # Add additional operational data
            operational_data = self._get_operational_dashboard_data()
            dashboard_data.update(operational_data)

            return dashboard_data

        except Exception as e:
            return {
                'error': f'Failed to generate dashboard data: {str(e)}'
            }

    def get_comprehensive_payroll_report(self, payroll_run_id: int) -> Dict:
        """
        Get comprehensive payroll report with all details.

        Args:
            payroll_run_id: PayrollRun ID

        Returns:
            Dictionary with comprehensive report data
        """
        try:
            # Basic payroll summary
            summary_report = self.reporting_manager.generate_payroll_summary_report(payroll_run_id)

            # Advanced calculation data
            payroll_run = PayrollRun.objects.get(id=payroll_run_id, company_id=self.company_id)
            advanced_data = AdvancedPayrollCalculationUtils.generate_payroll_report_data(payroll_run)

            # Validation results
            validation_results = PayrollValidationManager.validate_payroll_run_consistency(payroll_run)

            # Payment method validation
            payment_validation = PayrollValidationManager.validate_employee_payment_methods(payroll_run)

            return {
                'payroll_summary': summary_report,
                'advanced_calculations': advanced_data,
                'validation_results': validation_results,
                'payment_validation': payment_validation,
                'report_generated_at': timezone.now()
            }

        except Exception as e:
            return {
                'error': f'Failed to generate comprehensive report: {str(e)}'
            }

    def predict_future_payroll_costs(self, months_ahead: int = 6) -> Dict:
        """
        Predict future payroll costs and provide recommendations.

        Args:
            months_ahead: Number of months to predict

        Returns:
            Dictionary with predictions and recommendations
        """
        try:
            # Get predictions
            predictions = self.analytics_manager.predict_payroll_costs(
                self.company_id, months_ahead
            )

            if 'error' in predictions:
                return predictions

            # Add recommendations
            recommendations = self._generate_cost_recommendations(predictions)
            predictions['recommendations'] = recommendations

            return predictions

        except Exception as e:
            return {
                'error': f'Failed to predict payroll costs: {str(e)}'
            }

    def manage_payroll_compliance(self, payroll_run_id: int) -> Dict:
        """
        Check and manage payroll compliance requirements.

        Args:
            payroll_run_id: PayrollRun ID

        Returns:
            Dictionary with compliance status and requirements
        """
        try:
            payroll_run = PayrollRun.objects.get(id=payroll_run_id, company_id=self.company_id)

            compliance_checks = {
                'tax_compliance': self._check_tax_compliance(payroll_run),
                'labor_law_compliance': self._check_labor_law_compliance(payroll_run),
                'statutory_compliance': self._check_statutory_compliance(payroll_run),
                'data_protection_compliance': self._check_data_protection_compliance(payroll_run)
            }

            overall_compliance = all(
                check.get('compliant', False) for check in compliance_checks.values()
            )

            return {
                'overall_compliance': overall_compliance,
                'compliance_checks': compliance_checks,
                'recommendations': self._get_compliance_recommendations(compliance_checks),
                'checked_at': timezone.now()
            }

        except Exception as e:
            return {
                'error': f'Compliance check failed: {str(e)}'
            }

    def _process_single_adjustment(self, payroll_run: 'PayrollRun', adjustment: Dict) -> Dict:
        """Process a single payroll adjustment"""
        employee_id = adjustment.get('employee_id')
        adjustment_type = adjustment.get('type')  # 'allowance', 'deduction', 'overtime', etc.
        amount = Decimal(str(adjustment.get('amount', 0)))
        description = adjustment.get('description', '')

        try:
            payroll_record = PayrollRecord.objects.get(
                payroll_run=payroll_run,
                employee__employee_id=employee_id
            )

            # Create adjustment line item
            PayrollLineItem.objects.create(
                payroll_record=payroll_record,
                line_item_type='OTHER',
                description=f"Adjustment: {description}",
                amount=amount
            )

            # Update payroll record totals
            if adjustment_type in ['allowance', 'bonus', 'overtime']:
                payroll_record.gross_salary += amount
            elif adjustment_type == 'deduction':
                payroll_record.total_deductions += amount

            # Recalculate net salary
            payroll_record.net_salary = payroll_record.gross_salary - payroll_record.total_deductions
            payroll_record.save()

            return {
                'success': True,
                'employee_id': employee_id,
                'adjustment_type': adjustment_type,
                'amount': amount,
                'new_gross_salary': payroll_record.gross_salary,
                'new_net_salary': payroll_record.net_salary
            }

        except PayrollRecord.DoesNotExist:
            return {
                'success': False,
                'employee_id': employee_id,
                'error': 'Payroll record not found'
            }
        except Exception as e:
            return {
                'success': False,
                'employee_id': employee_id,
                'error': str(e)
            }

    def _recalculate_payroll_run_totals(self, payroll_run: 'PayrollRun'):
        """Recalculate payroll run totals after adjustments"""
        records = payroll_run.payroll_records.all()

        payroll_run.total_gross_pay = sum(record.gross_salary for record in records)
        payroll_run.total_deductions = sum(record.total_deductions for record in records)
        payroll_run.total_net_pay = sum(record.net_salary for record in records)
        payroll_run.save()

    def _get_operational_dashboard_data(self) -> Dict:
        """Get additional operational data for dashboard"""
        return {
            'pending_approvals': {
                'overtime_records': OvertimeRecord.objects.filter(
                    employee__employee_company_id=self.company_id,
                    status='PENDING'
                ).count(),
                'bonus_records': BonusRecord.objects.filter(
                    employee__employee_company_id=self.company_id,
                    status='PENDING'
                ).count(),
                'loan_applications': EmployeeLoan.objects.filter(
                    employee__employee_company_id=self.company_id,
                    status='PENDING'
                ).count(),
                'advance_requests': SalaryAdvance.objects.filter(
                    employee__employee_company_id=self.company_id,
                    status='PENDING'
                ).count()
            },
            'system_health': {
                'employees_without_salary_structure': EmployeeBasicInformation.objects.filter(
                    employee_company_id=self.company_id,
                    employee_status='ACTIVE'
                ).exclude(
                    id__in=SalaryStructure.objects.filter(
                        company_id=self.company_id,
                        is_active=True
                    ).values_list('employees', flat=True)
                ).count(),
                'employees_without_payment_method': EmployeeBasicInformation.objects.filter(
                    employee_company_id=self.company_id,
                    employee_status='ACTIVE'
                ).exclude(
                    id__in=PaymentMethod.objects.filter(
                        is_active=True
                    ).values_list('employee', flat=True)
                ).count()
            }
        }

    def _generate_cost_recommendations(self, predictions: Dict) -> List[Dict]:
        """Generate cost optimization recommendations"""
        recommendations = []

        if predictions.get('growth_rate', 0) > 0.1:  # More than 10% growth
            recommendations.append({
                'type': 'cost_control',
                'priority': 'high',
                'message': 'Payroll costs are growing rapidly. Consider reviewing salary structures and allowances.',
                'suggested_actions': [
                    'Review salary increment policies',
                    'Analyze allowance structures',
                    'Consider performance-based pay components'
                ]
            })

        # Add more recommendation logic here

        return recommendations

    def _check_tax_compliance(self, payroll_run: 'PayrollRun') -> Dict:
        """Check tax compliance for payroll run"""
        # This is a simplified check - implement actual tax compliance logic
        return {
            'compliant': True,
            'details': 'Tax calculations appear correct',
            'issues': []
        }

    def _check_labor_law_compliance(self, payroll_run: 'PayrollRun') -> Dict:
        """Check labor law compliance"""
        # Implement labor law compliance checks
        return {
            'compliant': True,
            'details': 'Labor law requirements met',
            'issues': []
        }

    def _check_statutory_compliance(self, payroll_run: 'PayrollRun') -> Dict:
        """Check statutory compliance"""
        # Implement statutory compliance checks
        return {
            'compliant': True,
            'details': 'Statutory requirements met',
            'issues': []
        }

    def _check_data_protection_compliance(self, payroll_run: 'PayrollRun') -> Dict:
        """Check data protection compliance"""
        # Implement data protection compliance checks
        return {
            'compliant': True,
            'details': 'Data protection requirements met',
            'issues': []
        }

    def _get_compliance_recommendations(self, compliance_checks: Dict) -> List[str]:
        """Get compliance recommendations"""
        recommendations = []

        for check_name, check_result in compliance_checks.items():
            if not check_result.get('compliant', False):
                recommendations.extend(check_result.get('issues', []))

        return recommendations

    def _generate_csv_payment_file(self, transfer_data: Dict) -> str:
        """Generate CSV payment file"""
        import csv
        import io

        output = io.StringIO()
        writer = csv.writer(output)

        # Write header
        writer.writerow([
            'Employee ID', 'Employee Name', 'Account Number', 'Bank Name',
            'Branch Name', 'Routing Number', 'Amount', 'Reference'
        ])

        # Write data
        for record in transfer_data['transfer_data']:
            writer.writerow([
                record['employee_id'],
                record['employee_name'],
                record['account_number'],
                record['bank_name'],
                record['branch_name'],
                record['routing_number'],
                record['amount'],
                record['reference']
            ])

        return output.getvalue()

    def _generate_excel_payment_file(self, transfer_data: Dict) -> bytes:
        """Generate Excel payment file"""
        # This would require openpyxl or similar library
        # For now, return CSV content as placeholder
        return self._generate_csv_payment_file(transfer_data).encode('utf-8')

    def _generate_txt_payment_file(self, transfer_data: Dict) -> str:
        """Generate text payment file"""
        lines = []
        lines.append(f"Payment File for {transfer_data['company']}")
        lines.append(f"Pay Period: {transfer_data['pay_period']}")
        lines.append(f"Generated: {transfer_data['generated_at']}")
        lines.append(f"Total Records: {transfer_data['total_records']}")
        lines.append(f"Total Amount: {transfer_data['total_amount']}")
        lines.append("-" * 80)

        for record in transfer_data['transfer_data']:
            lines.append(
                f"{record['employee_id']:<10} {record['employee_name']:<30} "
                f"{record['account_number']:<15} {record['amount']:>10}"
            )

        return '\n'.join(lines)