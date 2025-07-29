import traceback
from decimal import Decimal,ROUND_HALF_UP
from django.db import transaction
from django.db.models import Sum, Q
from django.shortcuts import get_object_or_404
from django.utils import timezone
from rest_framework import viewsets, status
from rest_framework.decorators import action
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from service_payroll.audit_utils import AuditLogMixin
from service_payroll.serializers import *
from django.db.models import Q
from ...utils.utils_payroll import PayrollUtils
from system_manager.utils import PrivateUserData
from django.http import HttpResponse
import pandas as pd
import io
from reportlab.lib import colors
from reportlab.lib.pagesizes import letter, landscape
from reportlab.platypus import SimpleDocTemplate, Table, TableStyle, Paragraph, Spacer
from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
from reportlab.lib.units import inch
from openpyxl.utils import get_column_letter
from business_company.models import CompanyDepartment

class PayrollRunViewSet(AuditLogMixin, viewsets.ViewSet):
    """
    ViewSet for managing payroll runs with full CRUD operations and audit logging.
    """
    permission_classes = [IsAuthenticated]

    def get_queryset(self, request):
        companies, locations = PrivateUserData._get_user_company_and_location(request)
        return PayrollRun.objects.filter(
            company__in=companies
        ).select_related(
            'company', 'pay_period', 'approved_by'
        ).prefetch_related(
            'payroll_records', 'location' 
        )

    @action(detail=False, methods=['get'])
    def fetch_all(self, request):
        """Fetch all payroll runs"""
        try:
            queryset = self.get_queryset(request)

            # Filter by company if provided
            company_id = request.query_params.get('company_id')
            if company_id:
                queryset = queryset.filter(company_id=company_id)

            # Filter by location if provided
            location_id = request.query_params.get('location_id')
            if location_id:
                queryset = queryset.filter(location__id=location_id)

            # Filter by status if provided
            status_filter = request.query_params.get('status')
            if status_filter:
                queryset = queryset.filter(status=status_filter)

            serializer = PayrollRunListSerializer(queryset, many=True)

            # Log the read action
            self.log_action(
                request=request,
                action='READ',
                model_name='PayrollRun',
                record_id='all'
            )

            return Response(serializer.data, status=status.HTTP_200_OK)
        except Exception as e:
            return Response(
                {"error": f"Failed to fetch payroll runs: {str(e)}"},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )

    @action(detail=True, methods=['get'])
    def fetch_payroll_run(self, request, pk=None):
        """Fetch a single payroll run with details"""
        try:
            payroll_run = get_object_or_404(PayrollRun, pk=pk)
            serializer = PayrollRunSerializer(payroll_run)

            # Log the read action
            self.log_action(
                request=request,
                action='READ',
                model_name='PayrollRun',
                record_id=str(pk)
            )

            return Response(serializer.data, status=status.HTTP_200_OK)
        except Exception as e:
            return Response(
                {"error": f"Payroll run not found: {str(e)}"},
                status=status.HTTP_404_NOT_FOUND
            )

    @action(detail=False, methods=['post'])
    def create_payroll_run(self, request):
        """Create a new payroll run"""
        try:
            serializer = PayrollRunSerializer(data=request.data)
            if serializer.is_valid():
                with transaction.atomic():
                    # Extract locations before saving
                    locations = serializer.validated_data.pop('location', [])
                    
                    # Create the payroll run
                    payroll_run = serializer.save()
                    
                    # Set the locations (ManyToMany relationship)
                    if locations:
                        payroll_run.location.set(locations)

                    # Log the create action
                    self.log_action(
                        request=request,
                        action='CREATE',
                        model_name='PayrollRun',
                        record_id=str(payroll_run.id),
                        changes=PayrollRunSerializer(payroll_run).data
                    )

                    return Response(PayrollRunSerializer(payroll_run).data, status=status.HTTP_201_CREATED)
            return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)
        except Exception as e:
            return Response(
                {"error": f"Failed to create payroll run: {str(e)}"},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )

    @action(detail=True, methods=['put'])
    def update_payroll_run(self, request, pk=None):
        """Update a payroll run"""
        try:
            payroll_run = get_object_or_404(PayrollRun, pk=pk)

            # Check if payroll run can be updated
            if payroll_run.status in ['FINALIZED', 'PAID']:
                return Response(
                    {"error": "Cannot update finalized or paid payroll run"},
                    status=status.HTTP_400_BAD_REQUEST
                )

            old_data = PayrollRunSerializer(payroll_run).data
            serializer = PayrollRunSerializer(payroll_run, data=request.data, partial=True)

            if serializer.is_valid():
                with transaction.atomic():
                    # Don't pop locations here - let the serializer handle it
                    # locations = serializer.validated_data.pop('location', None)
                    
                    # Get locations from validated data before saving
                    locations = serializer.validated_data.get('location', None)
                    
                    # Update the payroll run (this will handle all fields except ManyToMany)
                    updated_payroll_run = serializer.save()
                    
                    # Handle ManyToMany location field manually
                    if locations is not None:
                        updated_payroll_run.location.set(locations)

                    # Get new data and compare for changes
                    new_data = PayrollRunSerializer(updated_payroll_run).data
                    changes = self._get_changes(old_data, new_data)

                    # Log the update action
                    self.log_action(
                        request=request,
                        action='UPDATE',
                        model_name='PayrollRun',
                        record_id=str(pk),
                        changes=changes
                    )

                    return Response(PayrollRunSerializer(updated_payroll_run).data, status=status.HTTP_200_OK)
            return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)
        except Exception as e:
            return Response(
                {"error": f"Failed to update payroll run: {str(e)}"},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )

    @action(detail=True, methods=['delete'])
    def delete_payroll_run(self, request, pk=None):
        """Delete a payroll run"""
        try:
            payroll_run = get_object_or_404(PayrollRun, pk=pk)

            # Check if payroll run can be deleted
            if payroll_run.status in ['FINALIZED', 'PAID']:
                return Response(
                    {"error": "Cannot delete finalized or paid payroll run"},
                    status=status.HTTP_400_BAD_REQUEST
                )

            payroll_run_data = PayrollRunSerializer(payroll_run).data

            with transaction.atomic():
                payroll_run.delete()

                # Log the delete action
                self.log_action(
                    request=request,
                    action='DELETE',
                    model_name='PayrollRun',
                    record_id=str(pk),
                    changes=payroll_run_data
                )

                return Response(status=status.HTTP_204_NO_CONTENT)
        except Exception as e:
            return Response(
                {"error": f"Failed to delete payroll run: {str(e)}"},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )

    @action(detail=True, methods=['post'])
    def calculate_payroll(self, request, pk=None):
        """Calculate payroll for all employees in the payroll run"""

        '''
        allowance_taxable, overtime_taxable,bonus_taxable-> if true will include both taxable and non taxable allowances in monthly payroll,
                            else only non taxable allowance to the payroll
        '''
        try:
            payroll_run = get_object_or_404(PayrollRun, pk=pk)

            # Check if payroll run can be calculated
            if payroll_run.status not in ['DRAFT', 'PROCESSING']:
                return Response(
                    {"error": "Payroll run must be in DRAFT or PROCESSING status to calculate"},
                    status=status.HTTP_400_BAD_REQUEST
                )
            
            errors = []
            with transaction.atomic():
                # Update status to processing
                payroll_run.status = 'PROCESSING'
                payroll_run.calculation_started_at = timezone.now() 
                payroll_run.save()

                payroll_locations = payroll_run.location.all()

                # Get calculation parameters
                calc_data = request.data
                include_overtime = calc_data.get('include_overtime', True)
                include_bonuses = calc_data.get('include_bonuses', True)
                include_loans = calc_data.get('include_loans', True)
                include_advances = calc_data.get('include_advances', True)
                allowance_taxable = calc_data.get('allowance_taxable', True)
                overtime_taxable = calc_data.get('overtime_taxable', True)
                bonus_taxable = calc_data.get('bonus_taxable', True)
                employee_ids = calc_data.get('employee_ids', [])

                #Dont show this in frontend
                generate_excel_file = calc_data.get('generate_excel_file',False)

                # Get employees to calculate
                employee_filter = Q(
                    employee_company=payroll_run.company,
                    employee_working_location__in=payroll_locations,
                    employee_status='Active'
                )
                
                if employee_ids:
                    employee_filter &= Q(employee_id__in=employee_ids)

                employees = EmployeeBasicInformation.objects.filter(employee_filter).select_related(
                    'employee_company'
                ).prefetch_related(
                    'salary_assignments',
                    'allowances__allowance_type',
                    'deductions__deduction_type',
                    'loans',
                    'salary_advances'
                )

                # Clear existing payroll records
                payroll_run.payroll_records.all().delete()

                # Initialize totals
                calculation_summary = {
                    'total_employees': 0,
                    'total_gross_pay': Decimal('0.00'),
                    'total_deductions': Decimal('0.00'),
                    'total_net_pay': Decimal('0.00'),
                    'calculation_errors': []
                }

                calculation_data_list = []

                # Calculate payroll for each employee
                for employee in employees:
                    payroll_settings = PayrollSettings.objects.get(company=employee.employee_company)
                    try:

                        employee_calc_data = {
                        'employee_id': employee.employee_id,
                        'employee_name': f"{employee.employee_first_name} {employee.employee_last_name}"
                        }

                        payroll_record= PayrollUtils._calculate_employee_payroll(
                            payroll_settings,payroll_run, employee, include_overtime, include_bonuses,
                            include_loans, include_advances,allowance_taxable,overtime_taxable,
                            bonus_taxable,employee_calc_data
                        )

                        if payroll_record:
                            calculation_summary['total_employees'] += 1
                            calculation_summary['total_gross_pay'] += payroll_record.gross_salary
                            calculation_summary['total_deductions'] += payroll_record.total_deductions
                            calculation_summary['total_net_pay'] += payroll_record.net_salary

                            calculation_data_list.append(employee_calc_data)
                        else:
                            calculation_summary['calculation_errors'].append(
                                f"Failed to calculate payroll for employee {employee.employee_id}: No active salary structure"
                            )
                            errors.append(f"No salary Structure for employee : {employee.employee_id}")
                    except Exception as e:
                        calculation_summary['calculation_errors'].append(
                            f"Error calculating payroll for employee {employee.employee_id}: {str(e)}"
                        )

                # Update payroll run totals
                payroll_run.total_employees = calculation_summary['total_employees']
                payroll_run.total_gross_pay = calculation_summary['total_gross_pay']
                payroll_run.total_deductions = calculation_summary['total_deductions']
                payroll_run.total_net_pay = calculation_summary['total_net_pay']
                payroll_run.status = 'CALCULATED'
                payroll_run.calculation_completed_at = timezone.now()
                payroll_run.save()

                if generate_excel_file:
                    try:
                        excel_file_path = PayrollUtils.export_payroll_calculations_to_excel(
                            calculation_data_list, payroll_run
                        )
                        if excel_file_path:
                            print(f"Excel file exported to: {excel_file_path}")
                    except Exception as e:
                        print(f"Failed to export Excel file: {str(e)}")
                        calculation_summary['excel_export_error'] = str(e)

                # Log the action
                self.log_action(
                    request=request,
                    action='UPDATE',
                    model_name='PayrollRun',
                    record_id=str(pk),
                    changes={
                        'action': 'CALCULATE_PAYROLL',
                        **calculation_summary,
                        'calculation_parameters': calc_data
                    }
                )

                return Response({
                    'message': 'Payroll calculated successfully',
                    'errors':errors,
                    **calculation_summary,
                    
                }, status=status.HTTP_200_OK)

        except Exception as e:
            # Rollback status if calculation fails
            if 'payroll_run' in locals():
                payroll_run.status = 'DRAFT'
                payroll_run.save()
            
            return Response(
                {"error": f"Failed to calculate payroll: {str(e)}"},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )
        
    @action(detail=True, methods=['post'])
    def approve_payroll(self, request, pk=None):
        """Approve a calculated payroll run"""
        try:
            payroll_run = get_object_or_404(PayrollRun, pk=pk)

            if payroll_run.status != 'CALCULATED':
                return Response(
                    {"error": "Payroll run must be calculated before approval"},
                    status=status.HTTP_400_BAD_REQUEST
                )

            serializer = PayrollApprovalSerializer(data=request.data)
            if serializer.is_valid():
                approved_by_id = serializer.validated_data['approved_by']
                approval_notes = serializer.validated_data.get('approval_notes', '')

                approved_by = get_object_or_404(EmployeeBasicInformation, employee_id=approved_by_id)

                with transaction.atomic():
                    payroll_run.status = 'APPROVED'
                    payroll_run.approved_by = approved_by
                    payroll_run.approved_at = timezone.now()
                    payroll_run.notes = approval_notes
                    payroll_run.save()

                    # Log the action
                    self.log_action(
                        request=request,
                        action='UPDATE',
                        model_name='PayrollRun',
                        record_id=str(pk),
                        changes={
                            'action': 'APPROVE_PAYROLL',
                            'approved_by': approved_by_id,
                            'approval_notes': approval_notes,
                            'approved_at': str(payroll_run.approved_at)
                        }
                    )

                    return Response({
                        'message': 'Payroll run approved successfully',
                        'status': payroll_run.status,
                        'approved_by': approved_by_id,
                        'approved_at': payroll_run.approved_at
                    }, status=status.HTTP_200_OK)

            return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)

        except Exception as e:
            return Response(
                {"error": f"Failed to approve payroll: {str(e)}"},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )

    @action(detail=True, methods=['post'])
    def finalize_payroll(self, request, pk=None):
        """Finalize an approved payroll run"""
        try:
            payroll_run = get_object_or_404(PayrollRun, pk=pk)

            if payroll_run.status != 'APPROVED':
                return Response(
                    {"error": "Payroll run must be approved before finalization"},
                    status=status.HTTP_400_BAD_REQUEST
                )

            with transaction.atomic():
                # Update payroll run status
                payroll_run.status = 'FINALIZED'
                payroll_run.finalized_at = timezone.now()
                payroll_run.save()

                # Process loan and advance updates
                loan_updates = []
                advance_updates = []
                repayment_records = []

                for record in payroll_run.payroll_records.all():
                    # Process loan deductions
                    loan_line_items = record.line_items.filter(line_item_type='LOAN')
                    for item in loan_line_items:
                        if item.loan:
                            # Update loan balance
                            item.loan.remaining_balance -= item.amount
                            item.loan.total_paid += item.amount
                            
                            # Check if loan is fully paid
                            if item.loan.remaining_balance <= 0:
                                item.loan.status = 'COMPLETED'
                            
                            loan_updates.append(item.loan)
                            
                            # Create repayment record
                            repayment_records.append(LoanRepayment(
                                loan=item.loan,
                                pay_period=payroll_run.pay_period,
                                repayment_date=payroll_run.pay_period.payment_date,
                                amount_paid=item.amount,
                                principal_amount=item.amount,  # Simplified - could calculate interest separately
                                interest_amount=Decimal('0.00')
                            ))

                    # Process advance deductions
                    advance_line_items = record.line_items.filter(line_item_type='ADVANCE')
                    for item in advance_line_items:
                        if item.advance:
                            # Update advance balance
                            item.advance.remaining_balance -= item.amount
                            item.advance.total_recovered += item.amount
                            
                            # Check if advance is fully recovered
                            if item.advance.remaining_balance <= 0:
                                item.advance.status = 'RECOVERED'
                            
                            advance_updates.append(item.advance)

                # Bulk update loans and advances
                if loan_updates:
                    EmployeeLoan.objects.bulk_update(loan_updates, ['remaining_balance', 'total_paid', 'status'])
                
                if advance_updates:
                    SalaryAdvance.objects.bulk_update(advance_updates, ['remaining_balance', 'total_recovered', 'status'])
                
                if repayment_records:
                    LoanRepayment.objects.bulk_create(repayment_records)

                # Update overtime and bonus records status
                overtime_line_items = PayrollLineItem.objects.filter(
                    payroll_record__payroll_run=payroll_run,
                    line_item_type='OVERTIME',
                    overtime_record__isnull=False
                ).select_related('overtime_record')
                
                overtime_records = []
                for item in overtime_line_items:
                    if item.overtime_record:
                        item.overtime_record.status = 'PAID'
                        overtime_records.append(item.overtime_record)
                
                if overtime_records:
                    OvertimeRecord.objects.bulk_update(overtime_records, ['status'])
                
                bonus_line_items = PayrollLineItem.objects.filter(
                    payroll_record__payroll_run=payroll_run,
                    line_item_type='BONUS',
                    bonus_record__isnull=False
                ).select_related('bonus_record')
                
                bonus_records = []
                for item in bonus_line_items:
                    if item.bonus_record:
                        item.bonus_record.status = 'PAID'
                        bonus_records.append(item.bonus_record)
                
                if bonus_records:
                    BonusRecord.objects.bulk_update(bonus_records, ['status'])

                # Log the action
                self.log_action(
                    request=request,
                    action='UPDATE',
                    model_name='PayrollRun',
                    record_id=str(pk),
                    changes={
                        'action': 'FINALIZE_PAYROLL',
                        'finalized_at': str(payroll_run.finalized_at),
                        'loans_updated': len(loan_updates),
                        'advances_updated': len(advance_updates)
                    }
                )

                return Response({
                    'message': 'Payroll run finalized successfully',
                    'status': payroll_run.status,
                    'finalized_at': payroll_run.finalized_at
                }, status=status.HTTP_200_OK)

        except Exception as e:
            return Response(
                {"error": f"Failed to finalize payroll: {str(e)}"},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )

    @action(detail=True, methods=['post'])
    def mark_as_paid(self, request, pk=None):
        """Mark a finalized payroll run as paid"""
        try:
            payroll_run = get_object_or_404(PayrollRun, pk=pk)

            if payroll_run.status != 'FINALIZED':
                return Response(
                    {"error": "Payroll run must be finalized before marking as paid"},
                    status=status.HTTP_400_BAD_REQUEST
                )

            payment_date = request.data.get('payment_date', timezone.now().date())

            with transaction.atomic():
                payroll_run.status = 'PAID'
                payroll_run.save()

                # Mark all payroll records as paid
                payroll_run.payroll_records.update(
                    is_paid=True,
                    payment_date=payment_date
                )

                # Update overtime records status to PAID
                overtime_line_items = PayrollLineItem.objects.filter(
                    payroll_record__payroll_run=payroll_run,
                    line_item_type='OVERTIME',
                    overtime_record__isnull=False
                ).select_related('overtime_record')
                
                overtime_records = []
                for item in overtime_line_items:
                    if item.overtime_record and item.overtime_record.status != 'PAID':
                        item.overtime_record.status = 'PAID'
                        overtime_records.append(item.overtime_record)
                
                if overtime_records:
                    OvertimeRecord.objects.bulk_update(overtime_records, ['status'])

                # Update bonus records status to PAID
                bonus_line_items = PayrollLineItem.objects.filter(
                    payroll_record__payroll_run=payroll_run,
                    line_item_type='BONUS',
                    bonus_record__isnull=False
                ).select_related('bonus_record')
                
                bonus_records = []
                for item in bonus_line_items:
                    if item.bonus_record and item.bonus_record.status != 'PAID':
                        item.bonus_record.status = 'PAID'
                        bonus_records.append(item.bonus_record)
                
                if bonus_records:
                    BonusRecord.objects.bulk_update(bonus_records, ['status'])

                # Log the action
                self.log_action(
                    request=request,
                    action='UPDATE',
                    model_name='PayrollRun',
                    record_id=str(pk),
                    changes={
                        'action': 'MARK_AS_PAID',
                        'payment_date': str(payment_date),
                        'overtime_records_updated': len(overtime_records),
                        'bonus_records_updated': len(bonus_records)
                    }
                )

                return Response({
                    'message': 'Payroll run marked as paid successfully',
                    'status': payroll_run.status,
                    'payment_date': payment_date,
                    'overtime_records_updated': len(overtime_records),
                    'bonus_records_updated': len(bonus_records)
                }, status=status.HTTP_200_OK)

        except Exception as e:
            return Response(
                {"error": f"Failed to mark payroll as paid: {str(e)}"},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )

    @action(detail=True, methods=['get'])
    def get_payroll_summary(self, request, pk=None):
        """Get summary of a payroll run"""
        try:
            payroll_run = get_object_or_404(PayrollRun, pk=pk)

            # Calculate summary data
            records = payroll_run.payroll_records.all()

            summary_data = {
                'total_employees': records.count(),
                'total_gross_pay': records.aggregate(Sum('gross_salary'))['gross_salary__sum'] or 0,
                'total_deductions': records.aggregate(Sum('total_deductions'))['total_deductions__sum'] or 0,
                'total_net_pay': records.aggregate(Sum('net_salary'))['net_salary__sum'] or 0,
                'total_allowances': records.aggregate(Sum('total_allowances'))['total_allowances__sum'] or 0,
                'total_overtime': records.aggregate(Sum('total_overtime'))['total_overtime__sum'] or 0,
                'total_bonuses': records.aggregate(Sum('total_bonuses'))['total_bonuses__sum'] or 0,
                'total_loan_deductions': records.aggregate(Sum('loan_deductions'))['loan_deductions__sum'] or 0,
                'total_advance_deductions': records.aggregate(Sum('advance_deductions'))['advance_deductions__sum'] or 0,
                'total_tax_deductions': records.aggregate(Sum('tax_deductions'))['tax_deductions__sum'] or 0,
            }

            serializer = PayrollSummarySerializer(summary_data)

            # Log the read action
            self.log_action(
                request=request,
                action='READ',
                model_name='PayrollRun',
                record_id=f'{pk}_summary'
            )

            return Response(serializer.data, status=status.HTTP_200_OK)

        except Exception as e:
            return Response(
                {"error": f"Failed to get payroll summary: {str(e)}"},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )

    @action(detail=False, methods=['post'])
    def bulk_action(self, request):
        """Perform bulk actions on multiple payroll runs"""
        try:
            serializer = BulkPayrollActionSerializer(data=request.data)
            if serializer.is_valid():
                payroll_run_ids = serializer.validated_data['payroll_run_ids']
                action = serializer.validated_data['action']
                notes = serializer.validated_data.get('notes', '')
                approved_by_id = serializer.validated_data.get('approved_by')

                payroll_runs = PayrollRun.objects.filter(id__in=payroll_run_ids)
                updated_count = 0
                errors = []

                with transaction.atomic():
                    for payroll_run in payroll_runs:
                        try:
                            if action == 'APPROVE':
                                if payroll_run.status == 'CALCULATED':
                                    approved_by = get_object_or_404(EmployeeBasicInformation, employee_id=approved_by_id)
                                    payroll_run.status = 'APPROVED'
                                    payroll_run.approved_by = approved_by
                                    payroll_run.approved_at = timezone.now()
                                    payroll_run.notes = notes
                                    payroll_run.save()
                                    updated_count += 1
                                else:
                                    errors.append(f"Payroll run {payroll_run.id} is not in CALCULATED status")

                            elif action == 'FINALIZE':
                                if payroll_run.status == 'APPROVED':
                                    payroll_run.status = 'FINALIZED'
                                    payroll_run.finalized_at = timezone.now()
                                    payroll_run.save()
                                    updated_count += 1
                                else:
                                    errors.append(f"Payroll run {payroll_run.id} is not in APPROVED status")

                            elif action == 'CANCEL':
                                if payroll_run.status not in ['FINALIZED', 'PAID']:
                                    payroll_run.status = 'CANCELLED'
                                    payroll_run.save()
                                    updated_count += 1
                                else:
                                    errors.append(f"Cannot cancel finalized or paid payroll run {payroll_run.id}")

                        except Exception as e:
                            errors.append(f"Error processing payroll run {payroll_run.id}: {str(e)}")

                # Log the bulk action
                self.log_action(
                    request=request,
                    action='UPDATE',
                    model_name='PayrollRun',
                    record_id='bulk_action',
                    changes={
                        'action': f'BULK_{action}',
                        'payroll_run_ids': payroll_run_ids,
                        'updated_count': updated_count,
                        'errors': errors
                    }
                )

                return Response({
                    'message': f'Bulk {action.lower()} completed',
                    'updated_count': updated_count,
                    'errors': errors
                }, status=status.HTTP_200_OK)

            return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)

        except Exception as e:
            return Response(
                {"error": f"Failed to perform bulk action: {str(e)}"},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )

    @action(detail=False,methods=['get'])
    def export_payroll_run(self, request):
        """
        Export payroll data in CSV, Excel, or PDF format
        
        Query Parameters:
        - type: csv, excel, or pdf (default: excel)
        - company: Company ID (optional)
        - locations: Comma-separated location IDs (optional)
        - payroll_run: Payroll run ID (optional)
        - start_date: Start date for filtering (YYYY-MM-DD)
        - end_date: End date for filtering (YYYY-MM-DD)
        """
        
        try:
            # Get query parameters
            export_format = request.query_params.get('type', 'excel').lower()
            company_id = request.query_params.get('company')
            location_ids = request.query_params.get('locations', '').split(',') if request.query_params.get('locations') else []
            payroll_run_id = request.query_params.get('payroll_run')
            start_date = request.query_params.get('start_date')
            end_date = request.query_params.get('end_date')
            
            # Log the export attempt
            self.log_action(
                request=request,
                action='EXPORT',
                model_name='PayrollRecord',
                record_id='bulk_export',
                changes={
                    'export_format': export_format,
                    'company_id': company_id,
                    'location_ids': location_ids,
                    'payroll_run_id': payroll_run_id,
                    'start_date': start_date,
                    'end_date': end_date,
                }
            )
            
            # Validate format
            if export_format not in ['csv', 'excel', 'pdf']:
                return Response(
                    {"error": "Invalid format. Use 'csv', 'excel', or 'pdf'"},
                    status=status.HTTP_400_BAD_REQUEST
                )
            
            # Get user's accessible companies and locations
            companies, user_locations = PrivateUserData._get_user_company_and_location(request)
            
            # Build query
            query = Q()
            
            # Filter by user's accessible companies
            query &= Q(employee__employee_company__in=companies)
            
            # Filter by specific company if provided
            if company_id:
                try:
                    company = Company.objects.get(id=company_id)
                    if company not in companies:
                        return Response(
                            {"error": "You don't have access to this company"},
                            status=status.HTTP_403_FORBIDDEN
                        )
                    query &= Q(employee__employee_company=company)
                except Company.DoesNotExist:
                    return Response(
                        {"error": "Company not found"},
                        status=status.HTTP_404_NOT_FOUND
                    )
            
            # Filter by specific locations if provided
            if location_ids and location_ids[0]:  # Check if not empty
                try:
                    # Convert to integers and filter
                    location_ids = [int(lid) for lid in location_ids if lid.strip()]
                    locations = CompanyLocation.objects.filter(id__in=location_ids)
                    
                    # Check if user has access to these locations
                    accessible_location_ids = [loc.id for loc in user_locations]
                    for location in locations:
                        if location.id not in accessible_location_ids:
                            return Response(
                                {"error": f"You don't have access to location: {location.name}"},
                                status=status.HTTP_403_FORBIDDEN
                            )
                    
                    query &= Q(employee__employee_working_location__in=locations)
                except (ValueError, CompanyLocation.DoesNotExist):
                    return Response(
                        {"error": "Invalid location IDs"},
                        status=status.HTTP_400_BAD_REQUEST
                    )
            
            # Filter by specific payroll run if provided
            if payroll_run_id:
                try:
                    payroll_run = PayrollRun.objects.get(id=payroll_run_id)
                    query &= Q(payroll_run=payroll_run)
                except PayrollRun.DoesNotExist:
                    return Response(
                        {"error": "Payroll run not found"},
                        status=status.HTTP_404_NOT_FOUND
                    )
            
            # Filter by date range if provided
            if start_date:
                try:
                    start_date = datetime.strptime(start_date, '%Y-%m-%d').date()
                    query &= Q(payroll_run__pay_period__start_date__gte=start_date)
                except ValueError:
                    return Response(
                        {"error": "Invalid start_date format. Use YYYY-MM-DD"},
                        status=status.HTTP_400_BAD_REQUEST
                    )
            
            if end_date:
                try:
                    end_date = datetime.strptime(end_date, '%Y-%m-%d').date()
                    query &= Q(payroll_run__pay_period__end_date__lte=end_date)
                except ValueError:
                    return Response(
                        {"error": "Invalid end_date format. Use YYYY-MM-DD"},
                        status=status.HTTP_400_BAD_REQUEST
                    )
            
            # Get payroll records
            payroll_records = PayrollRecord.objects.filter(query).select_related(
                'employee',
                'employee__employee_company',
                'employee__employee_working_location',
                'employee__employee_department',
                'employee__employee_designation',
                'payroll_run',
                'payroll_run__pay_period'
            ).order_by(
                'payroll_run__pay_period__start_date',
                'employee__employee_id'
            )
            
            if not payroll_records.exists():
                return Response(
                    {"error": "No payroll records found with the given filters"},
                    status=status.HTTP_404_NOT_FOUND
                )
            
            # Prepare data for export
            export_data = []
            for record in payroll_records:
                # Calculate additional fields
                total_days_in_month = record.total_days_in_the_month or 0
                total_working_days = record.total_working_days or 0
                days_worked = record.days_worked or 0
                days_absent = record.days_absent or 0
                days_on_leave = record.days_on_leave or 0
                
                # Employee info
                employee_name = f"{record.employee.employee_first_name or ''} {record.employee.employee_last_name or ''}".strip()
                
                row_data = {
                    'Employee ID': record.employee.employee_id,
                    'Employee Name': employee_name,
                    'Company': record.employee.employee_company.name if record.employee.employee_company else '',
                    'Location': record.employee.employee_working_location.name if record.employee.employee_working_location else '',
                    'Department': record.employee.employee_department.name if record.employee.employee_department else '',
                    'Designation': record.employee.employee_designation.title if record.employee.employee_designation else '',
                    'Pay Period': record.payroll_run.pay_period.period_name if record.payroll_run.pay_period else '',
                    'Payroll Run': record.payroll_run.run_name,
                    'Base Salary': float(record.base_salary or 0),
                    'Total Allowances': float(record.total_allowances or 0),
                    'Total Overtime': float(record.total_overtime or 0),
                    'Total Bonuses': float(record.total_bonuses or 0),
                    'Gross Salary': float(record.gross_salary or 0),
                    'Total Deductions': float(record.total_deductions or 0),
                    'Tax Deductions': float(record.tax_deductions or 0),
                    'Loan Deductions': float(record.loan_deductions or 0),
                    'Advance Deductions': float(record.advance_deductions or 0),
                    'Net Salary': float(record.net_salary or 0),
                    'Total Days in Month': total_days_in_month,
                    'Total Working Days': total_working_days,
                    'Days Worked': days_worked,
                    'Days Absent': days_absent,
                    'Days on Leave': days_on_leave,
                    'Overtime Hours': float(record.overtime_hours or 0),
                    'Is Paid': 'Yes' if record.is_paid else 'No',
                    'Payment Date': record.payment_date.strftime('%Y-%m-%d') if record.payment_date else '',
                    'Created At': record.created_at.strftime('%Y-%m-%d %H:%M:%S') if record.created_at else '',
                }
                export_data.append(row_data)
            
            # Generate filename
            timestamp = timezone.now().strftime('%Y%m%d_%H%M%S')
            filename_base = f"payroll_export_{timestamp}"
            
            # Log successful export
            self.log_action(
                request=request,
                action='EXPORT',
                model_name='PayrollRecord',
                record_id='bulk_export_success',
                changes={
                    'export_format': export_format,
                    'records_exported': len(export_data),
                    'filename': filename_base,
                    'filters_applied': {
                        'company_id': company_id,
                        'location_ids': location_ids,
                        'payroll_run_id': payroll_run_id,
                        'start_date': start_date,
                        'end_date': end_date,
                    }
                }
            )
            
            # Export based on format
            if export_format == 'csv':
                return self._export_csv(export_data, filename_base)
            elif export_format == 'excel':
                return self._export_excel(export_data, filename_base)
            elif export_format == 'pdf':
                return self._export_pdf(export_data, filename_base)
            
        except Exception as e:
            # Log export failure
            self.log_action(
                request=request,
                action='EXPORT',
                model_name='PayrollRecord',
                record_id='bulk_export_failed',
                changes={
                    'error': str(e),
                    'export_format': export_format,
                    'filters_applied': {
                        'company_id': company_id,
                        'location_ids': location_ids,
                        'payroll_run_id': payroll_run_id,
                        'start_date': start_date,
                        'end_date': end_date,
                    }
                }
            )
            
            return Response(
                {"error": f"Export failed: {str(e)}"},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )
        
    @action(detail=False, methods=['get'])
    def export_main_report(self, request):
        """
        Get payroll run information with detailed employee data and summary totals
        
        Query Parameters:
        - company: Company ID (optional)
        - locations: Comma-separated location IDs (optional)
        - payroll_run: Payroll run ID (optional)
        - start_date: Start date for filtering (YYYY-MM-DD)
        - end_date: End date for filtering (YYYY-MM-DD)
        - status: Payroll run status filter (optional)
        - employee_id: Specific employee ID (optional)
        - department: Department ID filter (optional)
        """
        
        try:
            # Get query parameters
            company_id = request.query_params.get('company')
            location_ids = request.query_params.get('locations', '').split(',') if request.query_params.get('locations') else []
            payroll_run_id = request.query_params.get('payroll_run')
            start_date = request.query_params.get('start_date')
            end_date = request.query_params.get('end_date')
            status_filter = request.query_params.get('status')
            employee_id = request.query_params.get('employee_id')
            department_id = request.query_params.get('department')
            
            # Log the request
            self.log_action(
                request=request,
                action='READ',
                model_name='PayrollRecord',
                record_id='payroll_run_info',
                changes={
                    'company_id': company_id,
                    'location_ids': location_ids,
                    'payroll_run_id': payroll_run_id,
                    'start_date': start_date,
                    'end_date': end_date,
                    'status_filter': status_filter,
                    'employee_id': employee_id,
                    'department_id': department_id,
                }
            )
            
            # Get user's accessible companies and locations
            companies, user_locations = PrivateUserData._get_user_company_and_location(request)
            
            # Build query
            query = Q()
            
            # Filter by user's accessible companies
            query &= Q(employee__employee_company__in=companies)
            
            # Filter by specific company if provided
            if company_id:
                try:
                    company = Company.objects.get(id=company_id)
                    if company not in companies:
                        return Response(
                            {"error": "You don't have access to this company"},
                            status=status.HTTP_403_FORBIDDEN
                        )
                    query &= Q(employee__employee_company=company)
                except Company.DoesNotExist:
                    return Response(
                        {"error": "Company not found"},
                        status=status.HTTP_404_NOT_FOUND
                    )
            
            # Filter by specific locations if provided
            if location_ids and location_ids[0]:  # Check if not empty
                try:
                    # Convert to integers and filter
                    location_ids = [int(lid) for lid in location_ids if lid.strip()]
                    locations = CompanyLocation.objects.filter(id__in=location_ids)
                    
                    # Check if user has access to these locations
                    accessible_location_ids = [loc.id for loc in user_locations]
                    for location in locations:
                        if location.id not in accessible_location_ids:
                            return Response(
                                {"error": f"You don't have access to location: {location.name}"},
                                status=status.HTTP_403_FORBIDDEN
                            )
                    
                    query &= Q(employee__employee_working_location__in=locations)
                except (ValueError, CompanyLocation.DoesNotExist):
                    return Response(
                        {"error": "Invalid location IDs"},
                        status=status.HTTP_400_BAD_REQUEST
                    )
            
            # Filter by specific payroll run if provided
            if payroll_run_id:
                try:
                    payroll_run = PayrollRun.objects.get(id=payroll_run_id)
                    query &= Q(payroll_run=payroll_run)
                except PayrollRun.DoesNotExist:
                    return Response(
                        {"error": "Payroll run not found"},
                        status=status.HTTP_404_NOT_FOUND
                    )
            
            # Filter by payroll run status if provided
            if status_filter:
                query &= Q(payroll_run__status=status_filter)
            
            # Filter by specific employee if provided
            if employee_id:
                query &= Q(employee__employee_id=employee_id)
            
            # Filter by department if provided
            if department_id:
                try:
                    department = CompanyDepartment.objects.get(id=department_id)
                    query &= Q(employee__employee_department=department)
                except CompanyDepartment.DoesNotExist:
                    return Response(
                        {"error": "Department not found"},
                        status=status.HTTP_404_NOT_FOUND
                    )
            
            # Filter by date range if provided
            if start_date:
                try:
                    start_date_obj = datetime.strptime(start_date, '%Y-%m-%d').date()
                    query &= Q(payroll_run__pay_period__start_date__gte=start_date_obj)
                except ValueError:
                    return Response(
                        {"error": "Invalid start_date format. Use YYYY-MM-DD"},
                        status=status.HTTP_400_BAD_REQUEST
                    )
            
            if end_date:
                try:
                    end_date_obj = datetime.strptime(end_date, '%Y-%m-%d').date()
                    query &= Q(payroll_run__pay_period__end_date__lte=end_date_obj)
                except ValueError:
                    return Response(
                        {"error": "Invalid end_date format. Use YYYY-MM-DD"},
                        status=status.HTTP_400_BAD_REQUEST
                    )
            
            # Get payroll records with related data
            payroll_records = PayrollRecord.objects.filter(query).select_related(
                'employee',
                'employee__employee_company',
                'employee__employee_working_location',
                'employee__employee_department',
                'employee__employee_designation',
                'payroll_run',
                'payroll_run__pay_period'
            ).prefetch_related(
                'line_items'
            ).order_by(
                'payroll_run__pay_period__start_date',
                'employee__employee_id'
            )
            
            if not payroll_records.exists():
                return Response(
                    {"error": "No payroll records found with the given filters"},
                    status=status.HTTP_404_NOT_FOUND
                )
            
            # Prepare employee data
            employee_data = []
            
            # Initialize summary totals
            summary_totals = {
                'total_employees': 0,
                'total_gross_salary': Decimal('0.00'),
                'total_base_salary': Decimal('0.00'),
                'total_allowances': Decimal('0.00'),
                'total_bonuses': Decimal('0.00'),
                'total_overtime': Decimal('0.00'),
                'total_deductions': Decimal('0.00'),
                'total_tax_deducted': Decimal('0.00'),
                'total_loan_deductions': Decimal('0.00'),
                'total_advance_deductions': Decimal('0.00'),
                'total_net_payable': Decimal('0.00'),
                'total_days_worked': 0,
                'total_days_absent': 0,
                'total_days_on_leave': 0,
                'total_overtime_hours': Decimal('0.00'),
            }
            
            # Process each payroll record
            for record in payroll_records:
                # Employee information
                employee_name = f"{record.employee.employee_first_name or ''} {record.employee.employee_last_name or ''}".strip()
                
                # Get line items breakdown for detailed view
                line_items = []
                allowance_items = record.line_items.filter(line_item_type='ALLOWANCE')
                deduction_items = record.line_items.filter(line_item_type='DEDUCTION')
                bonus_items = record.line_items.filter(line_item_type='BONUS')
                overtime_items = record.line_items.filter(line_item_type='OVERTIME')
                loan_items = record.line_items.filter(line_item_type='LOAN')
                advance_items = record.line_items.filter(line_item_type='ADVANCE')
                tax_items = record.line_items.filter(line_item_type='TAX')
                
                # Build line items summary
                for item in allowance_items:
                    line_items.append({
                        'type': 'Allowance',
                        'description': item.description,
                        'amount': float(item.amount)
                    })
                
                for item in deduction_items:
                    line_items.append({
                        'type': 'Deduction',
                        'description': item.description,
                        'amount': float(item.amount)
                    })
                
                for item in bonus_items:
                    line_items.append({
                        'type': 'Bonus',
                        'description': item.description,
                        'amount': float(item.amount)
                    })
                
                for item in overtime_items:
                    line_items.append({
                        'type': 'Overtime',
                        'description': item.description,
                        'amount': float(item.amount)
                    })
                
                for item in loan_items:
                    line_items.append({
                        'type': 'Loan Deduction',
                        'description': item.description,
                        'amount': float(item.amount)
                    })
                
                for item in advance_items:
                    line_items.append({
                        'type': 'Advance Deduction',
                        'description': item.description,
                        'amount': float(item.amount)
                    })
                
                for item in tax_items:
                    line_items.append({
                        'type': 'Tax Deduction',
                        'description': item.description,
                        'amount': float(item.amount)
                    })
                
                # Employee record data
                employee_record = {
                    'employee_id': record.employee.employee_id,
                    'employee_name': employee_name,
                    'company': {
                        'id': record.employee.employee_company.id if record.employee.employee_company else None,
                        'name': record.employee.employee_company.name if record.employee.employee_company else ''
                    },
                    'location': {
                        'id': record.employee.employee_working_location.id if record.employee.employee_working_location else None,
                        'name': record.employee.employee_working_location.name if record.employee.employee_working_location else ''
                    },
                    'department': {
                        'id': record.employee.employee_department.id if record.employee.employee_department else None,
                        'name': record.employee.employee_department.name if record.employee.employee_department else ''
                    },
                    'designation': {
                        'id': record.employee.employee_designation.id if record.employee.employee_designation else None,
                        'title': record.employee.employee_designation.title if record.employee.employee_designation else ''
                    },
                    'payroll_run': {
                        'id': record.payroll_run.id,
                        'name': record.payroll_run.run_name,
                        'status': record.payroll_run.status,
                        'pay_period': {
                            'id': record.payroll_run.pay_period.id if record.payroll_run.pay_period else None,
                            'name': record.payroll_run.pay_period.period_name if record.payroll_run.pay_period else '',
                            'start_date': record.payroll_run.pay_period.start_date.strftime('%Y-%m-%d') if record.payroll_run.pay_period else '',
                            'end_date': record.payroll_run.pay_period.end_date.strftime('%Y-%m-%d') if record.payroll_run.pay_period else '',
                            'payment_date': record.payroll_run.pay_period.payment_date.strftime('%Y-%m-%d') if record.payroll_run.pay_period else ''
                        }
                    },
                    'salary_breakdown': {
                        'base_salary': float(record.base_salary or 0),
                        'total_allowances': float(record.total_allowances or 0),
                        'total_overtime': float(record.total_overtime or 0),
                        'total_bonuses': float(record.total_bonuses or 0),
                        'gross_salary': float(record.gross_salary or 0),
                        'total_deductions': float(record.total_deductions or 0),
                        'tax_deductions': float(record.tax_deductions or 0),
                        'loan_deductions': float(record.loan_deductions or 0),
                        'advance_deductions': float(record.advance_deductions or 0),
                        'net_salary': float(record.net_salary or 0)
                    },
                    'attendance_info': {
                        'total_days_in_month': record.total_days_in_the_month or 0,
                        'total_working_days': record.total_working_days or 0,
                        'days_worked': record.days_worked or 0,
                        'days_absent': record.days_absent or 0,
                        'days_on_leave': record.days_on_leave or 0,
                        'overtime_hours': float(record.overtime_hours or 0)
                    },
                    'payment_info': {
                        'is_paid': record.is_paid,
                        'payment_date': record.payment_date.strftime('%Y-%m-%d') if record.payment_date else None
                    },
                    'line_items': line_items,
                    'created_at': record.created_at.strftime('%Y-%m-%d %H:%M:%S') if record.created_at else '',
                    'updated_at': record.updated_at.strftime('%Y-%m-%d %H:%M:%S') if record.updated_at else ''
                }
                
                employee_data.append(employee_record)
                
                # Add to summary totals
                summary_totals['total_employees'] += 1
                summary_totals['total_gross_salary'] += Decimal(str(record.gross_salary or 0))
                summary_totals['total_base_salary'] += Decimal(str(record.base_salary or 0))
                summary_totals['total_allowances'] += Decimal(str(record.total_allowances or 0))
                summary_totals['total_bonuses'] += Decimal(str(record.total_bonuses or 0))
                summary_totals['total_overtime'] += Decimal(str(record.total_overtime or 0))
                summary_totals['total_deductions'] += Decimal(str(record.total_deductions or 0))
                summary_totals['total_tax_deducted'] += Decimal(str(record.tax_deductions or 0))
                summary_totals['total_loan_deductions'] += Decimal(str(record.loan_deductions or 0))
                summary_totals['total_advance_deductions'] += Decimal(str(record.advance_deductions or 0))
                summary_totals['total_net_payable'] += Decimal(str(record.net_salary or 0))
                summary_totals['total_days_worked'] += record.days_worked or 0
                summary_totals['total_days_absent'] += record.days_absent or 0
                summary_totals['total_days_on_leave'] += record.days_on_leave or 0
                summary_totals['total_overtime_hours'] += Decimal(str(record.overtime_hours or 0))
            
            # Convert Decimal to float for JSON serialization
            summary_totals_formatted = {
                'total_employees': summary_totals['total_employees'],
                'total_gross_salary': float(summary_totals['total_gross_salary']),
                'total_base_salary': float(summary_totals['total_base_salary']),
                'total_allowances': float(summary_totals['total_allowances']),
                'total_bonuses': float(summary_totals['total_bonuses']),
                'total_overtime': float(summary_totals['total_overtime']),
                'total_deductions': float(summary_totals['total_deductions']),
                'total_tax_deducted': float(summary_totals['total_tax_deducted']),
                'total_loan_deductions': float(summary_totals['total_loan_deductions']),
                'total_advance_deductions': float(summary_totals['total_advance_deductions']),
                'total_net_payable': float(summary_totals['total_net_payable']),
                'total_days_worked': summary_totals['total_days_worked'],
                'total_days_absent': summary_totals['total_days_absent'],
                'total_days_on_leave': summary_totals['total_days_on_leave'],
                'total_overtime_hours': float(summary_totals['total_overtime_hours']),
            }
            
            # Get additional metadata
            metadata = {
                'filters_applied': {
                    'company_id': company_id,
                    'location_ids': location_ids if location_ids and location_ids[0] else [],
                    'payroll_run_id': payroll_run_id,
                    'start_date': start_date,
                    'end_date': end_date,
                    'status_filter': status_filter,
                    'employee_id': employee_id,
                    'department_id': department_id,
                },
                'generated_at': timezone.now().strftime('%Y-%m-%d %H:%M:%S'),
                'total_records': len(employee_data)
            }
            
            # Prepare response data
            response_data = {
                'success': True,
                'metadata': metadata,
                'employee_records': employee_data,
                'summary_totals': summary_totals_formatted
            }
            
            # Log successful retrieval
            self.log_action(
                request=request,
                action='READ',
                model_name='PayrollRecord',
                record_id='payroll_run_info_success',
                changes={
                    'records_retrieved': len(employee_data),
                    'summary_totals': summary_totals_formatted,
                    'filters_applied': metadata['filters_applied']
                }
            )
            
            return Response(response_data, status=status.HTTP_200_OK)
            
        except Exception as e:
            # Log failure
            self.log_action(
                request=request,
                action='READ',
                model_name='PayrollRecord',
                record_id='payroll_run_info_failed',
                changes={
                    'error': str(e),
                    'filters_applied': {
                        'company_id': request.query_params.get('company'),
                        'location_ids': request.query_params.get('locations', '').split(',') if request.query_params.get('locations') else [],
                        'payroll_run_id': request.query_params.get('payroll_run'),
                        'start_date': request.query_params.get('start_date'),
                        'end_date': request.query_params.get('end_date'),
                        'status_filter': request.query_params.get('status'),
                        'employee_id': request.query_params.get('employee_id'),
                        'department_id': request.query_params.get('department'),
                    }
                }
            )
            
            return Response(
                {"error": f"Failed to retrieve payroll run information: {str(e)}"},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )
        
    @action(detail=False, methods=['get'])
    def export_location_reports(self, request):
        """
        Get location-wise payroll summary for a specified company
        
        Query Parameters:
        - company: Company ID (required)
        - payroll_run: Payroll run ID (optional)
        - start_date: Start date for filtering (YYYY-MM-DD)
        - end_date: End date for filtering (YYYY-MM-DD)
        - status: Payroll run status filter (optional)
        - include_inactive_locations: Include locations with no payroll data (default: false)
        """
        
        try:
            # Get query parameters
            company_id = request.query_params.get('company')
            payroll_run_id = request.query_params.get('payroll_run')
            start_date = request.query_params.get('start_date')
            end_date = request.query_params.get('end_date')
            status_filter = request.query_params.get('status')
            include_inactive_locations = request.query_params.get('include_inactive_locations', 'false').lower() == 'true'
            
            # Validate required parameters
            if not company_id:
                return Response(
                    {"error": "company parameter is required"},
                    status=status.HTTP_400_BAD_REQUEST
                )
            
            # Log the request
            self.log_action(
                request=request,
                action='READ',
                model_name='PayrollRecord',
                record_id='location_wise_payroll_summary',
                changes={
                    'company_id': company_id,
                    'payroll_run_id': payroll_run_id,
                    'start_date': start_date,
                    'end_date': end_date,
                    'status_filter': status_filter,
                    'include_inactive_locations': include_inactive_locations,
                }
            )
            
            # Get user's accessible companies and locations
            companies, user_locations = PrivateUserData._get_user_company_and_location(request)
            
            # Validate company access
            try:
                company = Company.objects.get(id=company_id)
                if company not in companies:
                    return Response(
                        {"error": "You don't have access to this company"},
                        status=status.HTTP_403_FORBIDDEN
                    )
            except Company.DoesNotExist:
                return Response(
                    {"error": "Company not found"},
                    status=status.HTTP_404_NOT_FOUND
                )
            
            # Get all locations for the company that user has access to
            accessible_location_ids = [loc.id for loc in user_locations if loc.company_id == int(company_id)]
            company_locations = CompanyLocation.objects.filter(
                company=company,
                id__in=accessible_location_ids
            ).order_by('name')
            
            if not company_locations.exists():
                return Response(
                    {"error": "No accessible locations found for this company"},
                    status=status.HTTP_403_FORBIDDEN
                )
            
            # Build payroll records query
            query = Q(employee__employee_company=company)
            query &= Q(employee__employee_working_location__in=company_locations)
            
            # Filter by specific payroll run if provided
            if payroll_run_id:
                try:
                    payroll_run = PayrollRun.objects.get(id=payroll_run_id, company=company)
                    query &= Q(payroll_run=payroll_run)
                except PayrollRun.DoesNotExist:
                    return Response(
                        {"error": "Payroll run not found for this company"},
                        status=status.HTTP_404_NOT_FOUND
                    )
            
            # Filter by payroll run status if provided
            if status_filter:
                query &= Q(payroll_run__status=status_filter)
            
            # Filter by date range if provided
            if start_date:
                try:
                    start_date_obj = datetime.strptime(start_date, '%Y-%m-%d').date()
                    query &= Q(payroll_run__pay_period__start_date__gte=start_date_obj)
                except ValueError:
                    return Response(
                        {"error": "Invalid start_date format. Use YYYY-MM-DD"},
                        status=status.HTTP_400_BAD_REQUEST
                    )
            
            if end_date:
                try:
                    end_date_obj = datetime.strptime(end_date, '%Y-%m-%d').date()
                    query &= Q(payroll_run__pay_period__end_date__lte=end_date_obj)
                except ValueError:
                    return Response(
                        {"error": "Invalid end_date format. Use YYYY-MM-DD"},
                        status=status.HTTP_400_BAD_REQUEST
                    )
            
            # Get payroll records grouped by location
            from django.db.models import Sum, Count
            
            payroll_records = PayrollRecord.objects.filter(query).select_related(
                'employee__employee_working_location',
                'payroll_run__pay_period'
            )
            
            # Group by location and calculate aggregates
            location_summaries = payroll_records.values(
                'employee__employee_working_location__id',
                'employee__employee_working_location__name',
                'employee__employee_working_location__location_type'
            ).annotate(
                total_employees=Count('employee__employee_id', distinct=True),
                total_gross_salary=Sum('gross_salary'),
                total_base_salary=Sum('base_salary'),
                total_allowances=Sum('total_allowances'),
                total_bonuses=Sum('total_bonuses'),
                total_overtime=Sum('total_overtime'),
                total_deductions=Sum('total_deductions'),
                total_tax_deductions=Sum('tax_deductions'),
                total_loan_deductions=Sum('loan_deductions'),
                total_advance_deductions=Sum('advance_deductions'),
                net_payable_salary=Sum('net_salary'),
                total_days_worked=Sum('days_worked'),
                total_days_absent=Sum('days_absent'),
                total_days_on_leave=Sum('days_on_leave'),
                total_overtime_hours=Sum('overtime_hours'),
                total_records=Count('id')
            ).order_by('employee__employee_working_location__name')
            
            # Prepare location data
            location_data = []
            
            # Initialize company totals
            company_totals = {
                'total_employees': 0,
                'total_gross_salary': Decimal('0.00'),
                'total_base_salary': Decimal('0.00'),
                'total_allowances': Decimal('0.00'),
                'total_bonuses': Decimal('0.00'),
                'total_overtime': Decimal('0.00'),
                'total_deductions': Decimal('0.00'),
                'total_tax_deductions': Decimal('0.00'),
                'total_loan_deductions': Decimal('0.00'),
                'total_advance_deductions': Decimal('0.00'),
                'net_payable_salary': Decimal('0.00'),
                'total_days_worked': 0,
                'total_days_absent': 0,
                'total_days_on_leave': 0,
                'total_overtime_hours': Decimal('0.00'),
                'total_records': 0,
                'locations_with_data': 0,
                'total_locations': 0
            }
            
            # Convert QuerySet to dictionary for easier lookup
            location_summary_dict = {
                summary['employee__employee_working_location__id']: summary 
                for summary in location_summaries
            }
            
            # Process each location
            for location in company_locations:
                location_summary = location_summary_dict.get(location.id)
                
                if location_summary:
                    # Location has payroll data
                    location_record = {
                        'location_id': location.id,
                        'location_name': location.name,
                        'location_type': location.get_location_type_display(),
                        'location_address': f"{location.address_line1}, {location.city}, {location.country}",
                        'has_payroll_data': True,
                        'payroll_summary': {
                            'total_employees': location_summary['total_employees'] or 0,
                            'total_gross_salary': float(location_summary['total_gross_salary'] or 0),
                            'total_base_salary': float(location_summary['total_base_salary'] or 0),
                            'total_allowances': float(location_summary['total_allowances'] or 0),
                            'total_bonuses': float(location_summary['total_bonuses'] or 0),
                            'total_overtime': float(location_summary['total_overtime'] or 0),
                            'total_deductions': float(location_summary['total_deductions'] or 0),
                            'total_tax_deductions': float(location_summary['total_tax_deductions'] or 0),
                            'total_loan_deductions': float(location_summary['total_loan_deductions'] or 0),
                            'total_advance_deductions': float(location_summary['total_advance_deductions'] or 0),
                            'net_payable_salary': float(location_summary['net_payable_salary'] or 0),
                            'total_days_worked': location_summary['total_days_worked'] or 0,
                            'total_days_absent': location_summary['total_days_absent'] or 0,
                            'total_days_on_leave': location_summary['total_days_on_leave'] or 0,
                            'total_overtime_hours': float(location_summary['total_overtime_hours'] or 0),
                            'total_payroll_records': location_summary['total_records'] or 0
                        }
                    }
                    
                    # Add to company totals
                    company_totals['total_employees'] += location_summary['total_employees'] or 0
                    company_totals['total_gross_salary'] += Decimal(str(location_summary['total_gross_salary'] or 0))
                    company_totals['total_base_salary'] += Decimal(str(location_summary['total_base_salary'] or 0))
                    company_totals['total_allowances'] += Decimal(str(location_summary['total_allowances'] or 0))
                    company_totals['total_bonuses'] += Decimal(str(location_summary['total_bonuses'] or 0))
                    company_totals['total_overtime'] += Decimal(str(location_summary['total_overtime'] or 0))
                    company_totals['total_deductions'] += Decimal(str(location_summary['total_deductions'] or 0))
                    company_totals['total_tax_deductions'] += Decimal(str(location_summary['total_tax_deductions'] or 0))
                    company_totals['total_loan_deductions'] += Decimal(str(location_summary['total_loan_deductions'] or 0))
                    company_totals['total_advance_deductions'] += Decimal(str(location_summary['total_advance_deductions'] or 0))
                    company_totals['net_payable_salary'] += Decimal(str(location_summary['net_payable_salary'] or 0))
                    company_totals['total_days_worked'] += location_summary['total_days_worked'] or 0
                    company_totals['total_days_absent'] += location_summary['total_days_absent'] or 0
                    company_totals['total_days_on_leave'] += location_summary['total_days_on_leave'] or 0
                    company_totals['total_overtime_hours'] += Decimal(str(location_summary['total_overtime_hours'] or 0))
                    company_totals['total_records'] += location_summary['total_records'] or 0
                    company_totals['locations_with_data'] += 1
                    
                    location_data.append(location_record)
                    
                elif include_inactive_locations:
                    # Location has no payroll data but include it anyway
                    location_record = {
                        'location_id': location.id,
                        'location_name': location.name,
                        'location_type': location.get_location_type_display(),
                        'location_address': f"{location.address_line1}, {location.city}, {location.country}",
                        'has_payroll_data': False,
                        'payroll_summary': {
                            'total_employees': 0,
                            'total_gross_salary': 0.00,
                            'total_base_salary': 0.00,
                            'total_allowances': 0.00,
                            'total_bonuses': 0.00,
                            'total_overtime': 0.00,
                            'total_deductions': 0.00,
                            'total_tax_deductions': 0.00,
                            'total_loan_deductions': 0.00,
                            'total_advance_deductions': 0.00,
                            'net_payable_salary': 0.00,
                            'total_days_worked': 0,
                            'total_days_absent': 0,
                            'total_days_on_leave': 0,
                            'total_overtime_hours': 0.00,
                            'total_payroll_records': 0
                        }
                    }
                    location_data.append(location_record)
            
            company_totals['total_locations'] = len(company_locations)
            
            # Check if any data was found
            if not location_data and not include_inactive_locations:
                return Response(
                    {"error": "No payroll data found for any location with the given filters"},
                    status=status.HTTP_404_NOT_FOUND
                )
            
            # Convert Decimal to float for JSON serialization
            company_totals_formatted = {
                'total_employees': company_totals['total_employees'],
                'total_gross_salary': float(company_totals['total_gross_salary']),
                'total_base_salary': float(company_totals['total_base_salary']),
                'total_allowances': float(company_totals['total_allowances']),
                'total_bonuses': float(company_totals['total_bonuses']),
                'total_overtime': float(company_totals['total_overtime']),
                'total_deductions': float(company_totals['total_deductions']),
                'total_tax_deductions': float(company_totals['total_tax_deductions']),
                'total_loan_deductions': float(company_totals['total_loan_deductions']),
                'total_advance_deductions': float(company_totals['total_advance_deductions']),
                'net_payable_salary': float(company_totals['net_payable_salary']),
                'total_days_worked': company_totals['total_days_worked'],
                'total_days_absent': company_totals['total_days_absent'],
                'total_days_on_leave': company_totals['total_days_on_leave'],
                'total_overtime_hours': float(company_totals['total_overtime_hours']),
                'total_payroll_records': company_totals['total_records'],
                'locations_with_data': company_totals['locations_with_data'],
                'total_locations': company_totals['total_locations']
            }
            
            # Get additional metadata
            metadata = {
                'company': {
                    'id': company.id,
                    'name': company.name,
                    'short_name': company.short_name or ''
                },
                'filters_applied': {
                    'company_id': company_id,
                    'payroll_run_id': payroll_run_id,
                    'start_date': start_date,
                    'end_date': end_date,
                    'status_filter': status_filter,
                    'include_inactive_locations': include_inactive_locations,
                },
                'generated_at': timezone.now().strftime('%Y-%m-%d %H:%M:%S'),
                'total_locations_processed': len(location_data)
            }
            
            # Calculate percentage distribution for insights
            location_insights = []
            if company_totals_formatted['total_gross_salary'] > 0:
                for location in location_data:
                    if location['has_payroll_data']:
                        gross_percentage = (location['payroll_summary']['total_gross_salary'] / 
                                        company_totals_formatted['total_gross_salary']) * 100
                        employee_percentage = (location['payroll_summary']['total_employees'] / 
                                            company_totals_formatted['total_employees']) * 100 if company_totals_formatted['total_employees'] > 0 else 0
                        
                        location_insights.append({
                            'location_id': location['location_id'],
                            'location_name': location['location_name'],
                            'gross_salary_percentage': round(gross_percentage, 2),
                            'employee_percentage': round(employee_percentage, 2),
                            'average_salary_per_employee': round(
                                location['payroll_summary']['total_gross_salary'] / location['payroll_summary']['total_employees']
                                if location['payroll_summary']['total_employees'] > 0 else 0, 2
                            )
                        })
            
            # Prepare response data
            response_data = {
                'success': True,
                'metadata': metadata,
                'company_totals': company_totals_formatted,
                'location_summaries': location_data,
                'location_insights': location_insights
            }
            
            # Log successful retrieval
            self.log_action(
                request=request,
                action='READ',
                model_name='PayrollRecord',
                record_id='location_wise_payroll_summary_success',
                changes={
                    'company_id': company_id,
                    'locations_processed': len(location_data),
                    'company_totals': company_totals_formatted,
                    'filters_applied': metadata['filters_applied']
                }
            )
            
            return Response(response_data, status=status.HTTP_200_OK)
            
        except Exception as e:
            # Log failure
            self.log_action(
                request=request,
                action='READ',
                model_name='PayrollRecord',
                record_id='location_wise_payroll_summary_failed',
                changes={
                    'error': str(e),
                    'filters_applied': {
                        'company_id': request.query_params.get('company'),
                        'payroll_run_id': request.query_params.get('payroll_run'),
                        'start_date': request.query_params.get('start_date'),
                        'end_date': request.query_params.get('end_date'),
                        'status_filter': request.query_params.get('status'),
                        'include_inactive_locations': request.query_params.get('include_inactive_locations', 'false'),
                    }
                }
            )
            
            return Response(
                {"error": f"Failed to retrieve location-wise payroll summary: {str(e)}"},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )
    
    def _export_csv(self, data, filename_base):
        """Export data as CSV"""
        df = pd.DataFrame(data)
        
        # Create CSV response
        response = HttpResponse(content_type='text/csv')
        response['Content-Disposition'] = f'attachment; filename="{filename_base}.csv"'
        
        # Write CSV data
        df.to_csv(response, index=False)
        return response
    
    def _export_excel(self, data, filename_base):
        """Export data as Excel"""
        df = pd.DataFrame(data)
        
        # Create Excel response
        response = HttpResponse(
            content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'
        )
        response['Content-Disposition'] = f'attachment; filename="{filename_base}.xlsx"'
        
        # Create Excel file in memory
        with pd.ExcelWriter(response, engine='openpyxl') as writer:
            df.to_excel(writer, sheet_name='Payroll Data', index=False)
            
            # Get the workbook and worksheet
            workbook = writer.book
            worksheet = writer.sheets['Payroll Data']
            
            # Auto-adjust column widths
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
            
            # Format currency columns
            from openpyxl.styles import NamedStyle
            currency_style = NamedStyle(name='currency')
            currency_style.number_format = '#,##0.00'
            
            currency_columns = ['Base Salary', 'Total Allowances', 'Total Overtime', 'Total Bonuses', 
                              'Gross Salary', 'Total Deductions', 'Tax Deductions', 'Loan Deductions', 
                              'Advance Deductions', 'Net Salary']
            
            for col_name in currency_columns:
                if col_name in df.columns:
                    col_idx = df.columns.get_loc(col_name) + 1
                    col_letter = worksheet.cell(row=1, column=col_idx).column_letter
                    for row in range(2, len(df) + 2):
                        worksheet[f'{col_letter}{row}'].style = currency_style
        
        return response


    
    def _export_pdf(self, data, filename_base):
        """Export data as PDF"""
        buffer = io.BytesIO()
        doc = SimpleDocTemplate(buffer, pagesize=landscape(letter), 
                              rightMargin=30, leftMargin=30, topMargin=30, bottomMargin=30)
        
        elements = []
        styles = getSampleStyleSheet()
        
        # Title
        title_style = ParagraphStyle(
            'CustomTitle',
            parent=styles['Heading1'],
            fontSize=16,
            spaceAfter=30,
            alignment=1  # Center alignment
        )
        title = Paragraph("Payroll Export Report", title_style)
        elements.append(title)
        elements.append(Spacer(1, 12))
        
        # Summary information
        summary_style = ParagraphStyle(
            'Summary',
            parent=styles['Normal'],
            fontSize=10,
            spaceAfter=20
        )
        
        total_records = len(data)
        export_date = timezone.now().strftime('%Y-%m-%d %H:%M:%S')
        
        summary_text = f"""
        <b>Export Summary:</b><br/>
        Total Records: {total_records}<br/>
        Export Date: {export_date}<br/>
        """
        
        summary = Paragraph(summary_text, summary_style)
        elements.append(summary)
        elements.append(Spacer(1, 12))
        
        if data:
            # Create table data
            df = pd.DataFrame(data)
            
            # Select key columns for PDF (to fit on page)
            pdf_columns = [
                'Employee ID', 'Employee Name', 'Company', 'Location', 
                'Pay Period', 'Gross Salary', 'Total Deductions', 'Net Salary',
                'Days Worked', 'Days Absent', 'Days on Leave', 'Total Working Days'
            ]
            
            # Filter existing columns
            available_columns = [col for col in pdf_columns if col in df.columns]
            pdf_data = df[available_columns]
            
            # Prepare table data
            table_data = [available_columns]  # Header
            
            for _, row in pdf_data.iterrows():
                row_data = []
                for col in available_columns:
                    value = row[col]
                    if isinstance(value, float):
                        if col in ['Gross Salary', 'Total Deductions', 'Net Salary']:
                            row_data.append(f"${value:,.2f}")
                        else:
                            row_data.append(f"{value:,.2f}")
                    else:
                        row_data.append(str(value))
                table_data.append(row_data)
            
            # Create table
            table = Table(table_data, repeatRows=1)
            
            # Table style
            table_style = TableStyle([
                ('BACKGROUND', (0, 0), (-1, 0), colors.grey),
                ('TEXTCOLOR', (0, 0), (-1, 0), colors.whitesmoke),
                ('ALIGN', (0, 0), (-1, -1), 'CENTER'),
                ('FONTNAME', (0, 0), (-1, 0), 'Helvetica-Bold'),
                ('FONTSIZE', (0, 0), (-1, 0), 8),
                ('BOTTOMPADDING', (0, 0), (-1, 0), 12),
                ('BACKGROUND', (0, 1), (-1, -1), colors.beige),
                ('FONTNAME', (0, 1), (-1, -1), 'Helvetica'),
                ('FONTSIZE', (0, 1), (-1, -1), 6),
                ('GRID', (0, 0), (-1, -1), 1, colors.black),
                ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
            ])
            
            # Alternate row colors
            for i in range(1, len(table_data)):
                if i % 2 == 0:
                    table_style.add('BACKGROUND', (0, i), (-1, i), colors.lightgrey)
            
            table.setStyle(table_style)
            elements.append(table)
        
        # Build PDF
        doc.build(elements)
        
        # Create response
        buffer.seek(0)
        response = HttpResponse(buffer.getvalue(), content_type='application/pdf')
        response['Content-Disposition'] = f'attachment; filename="{filename_base}.pdf"'
        
        return response 




 