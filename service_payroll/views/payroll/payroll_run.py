import traceback
from decimal import Decimal,ROUND_HALF_UP,InvalidOperation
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
from service_payroll.models import PayrollSignatoryLayer, PayrollSignatoryApprovalLayer
from django.db.models import Q
from ...utils.utils_payroll import PayrollUtils
from system_manager.utils import PrivateUserData
from django.http import HttpResponse
from reportlab.platypus import Image
import pandas as pd
import io,os
from reportlab.lib import colors
from reportlab.lib.pagesizes import letter, landscape
from reportlab.platypus import SimpleDocTemplate, Table, TableStyle, Paragraph, Spacer
from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
from reportlab.lib.units import inch
from openpyxl.utils import get_column_letter
from business_company.models import CompanyDepartment
import calendar
from openpyxl.utils import get_column_letter
from django.http import HttpResponse
from notification.service import notification_service
from business_company.models import Designation
from employee.models import EmployeeBankInformation
from openpyxl.styles import PatternFill, Font, Alignment, Border, Side
from openpyxl.utils import get_column_letter
from collections import OrderedDict
import json
from service_leave_management.models import EmployeeLeaveBalance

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
    def verify_payroll_run(self, request):
        """Verify a payroll run"""
        try:
            company_id = request.data.get('company_id')
            pay_period_id = request.data.get('pay_period_id')
            run_name = request.data.get('run_name')
            notes = request.data.get('notes', '')
            location_ids = request.data.get('location_ids', [])

            company = Company.objects.get(id=company_id)
            pay_period = PayPeriod.objects.get(id=pay_period_id)
            locations = CompanyLocation.objects.filter(id__in=location_ids)

            if not company or not pay_period or not locations:
                return Response(
                    {"error": "Invalid data provided for verification"},
                    status=status.HTTP_400_BAD_REQUEST
                )

            all_company_employees = EmployeeBasicInformation.objects.filter(
                employee_company=company, 
                employee_working_location__in=locations,
                employee_status='Active'
            ).select_related('employee_department', 'employee_designation','employee_working_location')  
            
            # Include employees with active
            today = timezone.now().date()
            company_employees_with_salary_structure = EmployeeBasicInformation.objects.filter(
                employee_company=company,
                employee_working_location__in=locations,
                employee_status='Active',
                salary_assignments__isnull=False,
                salary_assignments__is_active=True,
                salary_assignments__effective_from__lte=today,
            ).filter(
                Q(salary_assignments__effective_to__gte=today) | Q(salary_assignments__effective_to__isnull=True)
            ).distinct()
            
            company_employees_without_salary_structure = all_company_employees.exclude(
                employee_id__in=company_employees_with_salary_structure.values_list('employee_id', flat=True)
            )

            # Updated to include department and designation
            employees_with_salary_structure = [
                {
                    "employee_id": emp.employee_id,
                    "employee_full_name": emp.employee_full_name(),
                    "department": emp.employee_department.name if emp.employee_department else "No Department",
                    "designation": emp.employee_designation.title if emp.employee_designation else "No Designation",
                    "working_location":emp.employee_working_location.name if emp.employee_working_location else "No working location"
                }
                for emp in company_employees_with_salary_structure
            ]

            employees_without_salary_structure = [
                {
                    "employee_id": emp.employee_id,
                    "employee_full_name": emp.employee_full_name(),
                    "department": emp.employee_department.name if emp.employee_department else "No Department",
                    "designation": emp.employee_designation.title if emp.employee_designation else "No Designation",
                    "working_location":emp.employee_working_location.name if emp.employee_working_location else "No working location"
                }
                for emp in company_employees_without_salary_structure
            ]

            # Log the verify action
            self.log_action(
                request=request,
                action='VERIFY',
                model_name='PayrollRun',
                record_id=str(pay_period.pk),
                changes={
                    "company": company.name,
                    "pay_period": pay_period.period_name,
                    "run_name": run_name,
                    "notes": notes,
                    "locations": [location.name for location in locations]
                }
            )

            return Response({
                "successful_employees": employees_with_salary_structure,
                "unsuccessful_employees": employees_without_salary_structure
            }, status=status.HTTP_200_OK)
            
        except Exception as e:
            return Response(
                {"error": f"Failed to verify payroll run: {str(e)}"},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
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
            if payroll_run.status not in ['DRAFT', 'CALCULATED', 'FINALIZED']:
                return Response(
                    {"error": "Cannot update approved or paid payroll run"},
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
            if payroll_run.status not in ['DRAFT', 'CALCULATED', 'FINALIZED']:
                return Response(
                    {"error": "Cannot delete approved or paid payroll run"},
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
            if payroll_run.status not in ['DRAFT']:
                return Response(
                    {"error": "Payroll run must be in DRAFT status to calculate"},
                    status=status.HTTP_400_BAD_REQUEST
                )
            
            errors = []
            with transaction.atomic():
                # Update status to processing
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

                fiscal_start_year = ""
                fiscal_end_year = ""
                # Calculate payroll for each employee
                for employee in employees:
                    payroll_settings = PayrollSettings.objects.get(company=employee.employee_company)
                    fiscal_start_year = payroll_settings.fiscal_start
                    fiscal_end_year = payroll_settings.fiscal_end
                    try:
                        payroll_record= PayrollUtils._calculate_employee_payroll(
                            payroll_settings,payroll_run, employee, include_overtime, include_bonuses,
                            include_loans, include_advances,allowance_taxable,overtime_taxable,
                            bonus_taxable
                        )

                        if payroll_record:
                            calculation_summary['total_employees'] += 1
                            calculation_summary['total_gross_pay'] += payroll_record.gross_salary
                            calculation_summary['total_deductions'] += payroll_record.total_deductions
                            calculation_summary['total_net_pay'] += payroll_record.net_salary

                        else:
                            calculation_summary['calculation_errors'].append(
                                f"Failed to calculate payroll for employee {employee.employee_id}: No active salary structure"
                            )
                            errors.append(f"No salary Structure for employee : {employee.employee_id}")
                    except Exception as e:
                        calculation_summary['calculation_errors'].append(
                            f"Error calculating payroll for employee {employee.employee_id}: {str(e)}"
                        )
                #fiscal year
                payroll_run.fiscal_start_year = fiscal_start_year
                payroll_run.fiscal_end_year = fiscal_end_year
                # Update payroll run totals
                payroll_run.total_employees = calculation_summary['total_employees']
                payroll_run.total_gross_pay = calculation_summary['total_gross_pay']
                payroll_run.total_deductions = calculation_summary['total_deductions']
                payroll_run.total_net_pay = calculation_summary['total_net_pay']
                #storing system generated copy
                payroll_run.total_employees_system_generated = calculation_summary['total_employees']
                payroll_run.total_gross_pay_system_generated = calculation_summary['total_gross_pay']
                payroll_run.total_deductions_system_generated = calculation_summary['total_deductions']
                payroll_run.total_net_pay_system_generated = calculation_summary['total_net_pay']

                payroll_run.status = 'CALCULATED'
                payroll_run.calculation_completed_at = timezone.now()
                payroll_run.include_overtime = include_overtime
                payroll_run.include_bonuses = include_bonuses
                payroll_run.include_loans = include_loans
                payroll_run.include_advances = include_advances
                payroll_run.save()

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
    def finalize_payroll(self, request, pk=None):
        """Finalize an approved payroll run"""
        try:
            payroll_run = get_object_or_404(PayrollRun, pk=pk)

            if payroll_run.status != 'CALCULATED':
                return Response(
                    {"error": "Payroll run must be calculated before finalization"},
                    status=status.HTTP_400_BAD_REQUEST
                )

            with transaction.atomic():
                #creating payroll approval signatory layers
                signatory_layers = PayrollSignatoryLayer.objects.filter(company=payroll_run.company).order_by('signatory_layer')
                if not signatory_layers.exists():
                    return Response({'error':"No payroll signatory records found."},status=status.HTTP_400_BAD_REQUEST)
                # Update payroll run status
                payroll_run.status = 'FINALIZED'
                payroll_run.finalized_at = timezone.now()
                payroll_run.save()
                for layer in signatory_layers:
                    payroll, created = PayrollSignatoryApprovalLayer.objects.get_or_create(
                        payroll_run=payroll_run,
                        signatory=layer
                    )
                    payroll.status = 'Pending'
                    payroll.comments = {}
                    payroll.save()
                        
                    #notify all people in lowest layer
                    if layer._get_lowest_layer() == layer:
                        if os.environ.get('PROJECT_ENVIRONMENT') == 'development':
                            link = 'http://localhost:3000/payroll/payroll-approval/'
                        else:
                            link = 'https://hrm.tclinformatix.com/payroll/payroll-approval/'
                        
                        people_in_current_signatory_layer = layer.signatory.all()
                        for people in people_in_current_signatory_layer:
                            title = f"Payroll Approval Required - Month: {payroll_run.pay_period.start_date.strftime('%B')} {payroll_run.pay_period.start_date.year}"
                            notification = notification_service.create_notification(
                                title=title,
                                link=link,
                                description=f"Payroll run for {payroll_run.pay_period.period_name} requires your approval.",
                                company=payroll_run.company
                            )
                            notification_service.send_to_user(notification, people.employee_id)

                # Log the action
                self.log_action(
                    request=request,
                    action='UPDATE',
                    model_name='PayrollRun',
                    record_id=str(pk),
                    changes={
                        'action': 'FINALIZE_PAYROLL',
                        'finalized_at': str(payroll_run.finalized_at)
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
        try:
            payroll_run = get_object_or_404(PayrollRun, pk=pk)

            if payroll_run.status != 'APPROVED':
                return Response(
                    {"error": "Payroll run must be approved before marking as paid"},
                    status=status.HTTP_400_BAD_REQUEST
                )

            payment_date = request.data.get('payment_date', timezone.now().date())
            send_emails = request.data.get('send_emails', True)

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
                    line_item_type=f'MONTHLY-OVERTIME-{payroll_run.pay_period.start_date.strftime("%B")}-{payroll_run.pay_period.end_date.year}',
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
                    line_item_type=f'MONTHLY-BONUS-{payroll_run.pay_period.start_date.strftime("%B")}-{payroll_run.pay_period.end_date.year}',
                    bonus_record__isnull=False
                ).select_related('bonus_record')
                
                bonus_records = []
                for item in bonus_line_items:
                    if item.bonus_record and item.bonus_record.status != 'PAID':
                        item.bonus_record.status = 'PAID'
                        bonus_records.append(item.bonus_record)
                
                if bonus_records:
                    BonusRecord.objects.bulk_update(bonus_records, ['status'])

                # Send email notifications
                email_results = {'sent': 0, 'failed': 0, 'errors': []}
                
                if send_emails:
                    payroll_records = payroll_run.payroll_records.select_related('employee').all()
                    
                    for record in payroll_records:
                        try:
                            # Get employee calculation data (you'll need to reconstruct this or store it)
                            employee_calc_data = {
                                'working_data': {
                                    'total_working_days': record.total_working_days,
                                    'days_worked': record.days_worked,
                                    'days_absent': record.days_absent,
                                    'days_on_leave': record.days_on_leave,
                                    'total_workhours': record.overtime_hours  # Approximate
                                }
                            }

                            
                            success, message = PayrollUtils.send_payroll_email(
                                request, record.employee, record, employee_calc_data
                            )
                            
                            if success:
                                email_results['sent'] += 1
                            else:
                                email_results['failed'] += 1
                                email_results['errors'].append(f"{record.employee.employee_id}: {message}")
                                
                        except Exception as e:
                            email_results['failed'] += 1
                            email_results['errors'].append(f"{record.employee.employee_id}: {str(e)}")

                payroll_records = payroll_run.payroll_records.select_related('employee').all()

                payment_method_results = {'created': 0, 'failed':0,'errors': []}
                for record in payroll_records:
                    try:
                        employee = record.employee
                        if not PaymentMethod.objects.filter(employee=employee).exists():

                            if EmployeeBankInformation.objects.filter(employee_id=employee).exists():
                                bank_info = EmployeeBankInformation.objects.get(employee_id=employee)
                                payment_method,created = PaymentMethod.objects.update_or_create(
                                    employee=employee,
                                    method_type = PaymentMethod.MethodType.BANK,
                                    is_primary = True
                                )
                                payment_method.credentials = {
                                    'bank_name':bank_info.bank_name,
                                    'branch_name':bank_info.branch_name,
                                    'bank_address':bank_info.bank_address,
                                    'account_holder_name':bank_info.account_holder_name,
                                    'account_number':bank_info.account_number,
                                    'account_type':bank_info.account_type
                                }
                                payment_method.save()
                            else:
                                payment_method,created = PaymentMethod.objects.update_or_create(
                                    employee=employee,
                                    method_type = PaymentMethod.MethodType.CASH,
                                    is_primary = False
                                )

                            if created:
                                payment_method_results['created'] += 1

                    except Exception as e:
                        payment_method_results['failed'] += 1
                        payment_method_results['errors'].append(f"{record.employee.employee_id}: {str(e)}")                    
                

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
                        'bonus_records_updated': len(bonus_records),
                        'emails_sent': email_results['sent'],
                        'emails_failed': email_results['failed'],
                        'payment_method_created': payment_method_results['created'],
                        'payment_method_failed':payment_method_results['failed']
                    }
                )

                return Response({
                    'message': 'Payroll run marked as paid successfully',
                    'status': payroll_run.status,
                    'payment_date': payment_date,
                    'overtime_records_updated': len(overtime_records),
                    'bonus_records_updated': len(bonus_records),
                    'email_results': email_results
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
        - employee_id: Employee ID (optional)
        - start_date: Start date for filtering (YYYY-MM-DD)
        - end_date: End date for filtering (YYYY-MM-DD)
        """
        
        try:
            # Get query parameters
            export_format = request.query_params.get('type', 'excel').lower()
            company_id = request.query_params.get('company')
            location_ids = request.query_params.get('locations', '').split(',') if request.query_params.get('locations') else []
            payroll_run_id = request.query_params.get('payroll_run')
            employee_id = request.query_params.get('employee_id')
            start_date = request.query_params.get('start_date')
            end_date = request.query_params.get('end_date')
            system_generated = request.query_params.get('system_generated',False)

            if not company_id:
                return Response({'error':'Company Id is required'})
            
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

            # Filter by employee ID if provided
            if employee_id:
                try:
                    employee = EmployeeBasicInformation.objects.get(employee_id=employee_id)
                    query &= Q(employee=employee)
                except EmployeeBasicInformation.DoesNotExist:
                    return Response(
                        {"error": "Employee not found"},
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
            if system_generated:
                payroll_records = PayrollRecordSystemGenerated.objects.filter(query).select_related(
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
            else:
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
            
            payroll_settings = PayrollSettings.objects.filter(company=company).first()
            export_settings = {
                'include_overtime': payroll_run.include_overtime,
                'include_bonuses': payroll_run.include_bonuses,
                'include_loans': payroll_run.include_loans,
                'include_advances': payroll_run.include_advances,
                'tax_calculation_enabled': payroll_settings.tax_calculation_enabled
            }

            # Prepare data for export
            export_data = []
            for record in payroll_records:
                # Calculate additional fields
                total_days_in_month = record.total_days_in_the_month or 0
                total_working_days = record.total_working_days or 0
                days_worked = record.days_worked or 0
                days_present = record.days_present
                days_late = record.days_late
                days_half_day = record.days_half_day
                days_absent = record.days_absent or 0
                days_on_leave = record.days_on_leave or 0
                
                employee_obj = record.employee
                payment_method = PaymentMethod.objects.filter(employee=employee_obj).first()

                try:
                    if payment_method:
                        if payment_method.method_type == 'BANK':
                            bank_info = record.employee.employeebankinformation
                            bank_name = payment_method.credentials.get('bank_name') or bank_info.bank_name or "Not Available"
                            account_number = payment_method.credentials.get('account_number') or bank_info.account_number or "Not Available"
                            payment_method_type = 'BANK'
                        else:
                            bank_name = 'Cash'
                            account_number = '-'
                            payment_method_type = 'CASH'
                    else:
                        bank_info = record.employee.employeebankinformation
                        bank_name = bank_info.bank_name or "Not Available"
                        account_number = bank_info.account_number or "Not Available"
                        payment_method_type = 'BANK'
                except:
                    bank_name = "Cash"
                    account_number = "-"
                    payment_method_type = 'CASH'

                row_data = OrderedDict()
                row_data.update({
                    'Employee ID': record.employee.employee_id,
                    'Employee Name': record.employee.employee_full_name(),
                    'Company': record.employee.employee_company.name if record.employee.employee_company else '',
                    'Location': record.employee.employee_working_location.name if record.employee.employee_working_location else '',
                    'Department': record.employee.employee_department.name if record.employee.employee_department else '',
                    'Designation': record.employee.employee_designation.title if record.employee.employee_designation else '',
                    'Pay Period': record.payroll_run.pay_period.period_name if record.payroll_run.pay_period else '',
                    'Payroll Run': record.payroll_run.run_name,
                    'Base Salary': float(record.base_salary or 0)
                })
                row_data.update(record.allowances)
                if export_settings['include_overtime']:
                    row_data.update(record.overtime)
                if export_settings['include_bonuses']:
                    row_data.update(record.bonuses)
                row_data.update(record.remaining_amount_after_company_tax_policy)
                row_data.update({'Total Allowances': float(record.total_allowances or 0)})
                row_data.update({'Gross Salary': float(record.gross_salary or 0)})
                row_data.update(record.regular_deductions)
                if export_settings['tax_calculation_enabled']:
                    row_data.update(record.tax_deductions)
                if export_settings['include_loans']:
                    row_data.update(record.loan_deductions)
                if export_settings['include_advances']:
                    row_data.update(record.advance_deductions)
                row_data.update(record.outstanding_deductions)
                row_data.update(record.attendance_deductions)
                row_data.update({'Total Deductions': float(record.total_deductions or 0) })
                row_data.update({
                    'Net Salary': max(0,float(record.net_salary or 0)),
                    'Total Days in Month': total_days_in_month,
                    'Total Working Days': total_working_days,
                    'Weekly Holidays': record.weekly_holidays,
                    'Special Holidays': record.special_holidays,
                    'Days Worked': days_worked,
                    'Days Present':days_present,
                    'Days Late':days_late,
                    'Days Half Day':days_half_day,
                    'Days Absent': days_absent,
                    'Days on Leave': days_on_leave,
                    'Is Paid': 'Yes' if record.is_paid else 'No',
                    'Payment Date': record.payment_date.strftime('%Y-%m-%d') if record.payment_date else '',
                    'Created At': record.created_at.strftime('%Y-%m-%d %H:%M:%S') if record.created_at else '',
                    'Payment Method': payment_method_type,
                    'Bank Name': bank_name,
                    'Account Number': account_number
                })
                if export_settings['include_overtime']:
                    row_data.update({'Overtime Hours': float(record.overtime_hours or 0)})
                if export_settings['include_overtime']:
                    row_data.update({'Overtime Amount Dictionary': record.overtime or {}})
                if export_settings['tax_calculation_enabled']:
                    row_data.update({'Tax Deduction Dictionary': record.tax_deductions or {}})
                export_data.append(row_data)
            
            total_employees = len(export_data)
            total_gross_salary = sum(row['Gross Salary'] for row in export_data)
            total_deductions = sum (row['Total Deductions'] for row in export_data)
            total_allowances = sum(row['Total Allowances'] for row in export_data)

            total_overtime_amount = 0
            total_tax_deductions = 0

            for record in payroll_records:
                if export_settings['tax_calculation_enabled']:
                    temp_tax_dict = record.tax_deductions
                    for key, value in temp_tax_dict.items():
                        total_tax_deductions += Decimal(value)
                
                if export_settings['include_overtime']:
                    temp_overtime_dict = record.overtime
                    for key, value in temp_overtime_dict.items():
                        total_overtime_amount += Decimal(value)

            total_overtime_hours = sum(row.get('Overtime Hours', 0) for row in export_data) if export_settings['include_overtime'] else 0
            total_net_salary = sum(row['Net Salary'] for row in export_data)

            deduction_totals = {}
            location_wise_deductions = {}
            
            for record in payroll_records:
                location_name = record.employee.employee_working_location.name if record.employee.employee_working_location else 'Unknown'
                
                if location_name not in location_wise_deductions:
                    location_wise_deductions[location_name] = {}

                month = record.payroll_run.pay_period.start_date.strftime("%B")
                year = record.payroll_run.pay_period.end_date.year
                line_item_types = [
                    f"MONTHLY-DEDUCTION-{month}-{year}",
                    f"MONTHLY-LOAN-{month}-{year}",
                    f"MONTHLY-ADVANCE-{month}-{year}",
                    f"MONTHLY-ATTENDANCE-DEDUCTION-{month}-{year}",
                    f"MONTHLY-TAX-{month}-{year}",
                    f"MONTHLY-OUTSTANDING-DEDUCTIONS-FROM-PREVIOUS-PAYROLLS-FOR-{month}-{year}",
                ]

                if system_generated:
                    deduction_line_items = record.line_items_system_generated.filter(
                        line_item_type__in=line_item_types,
                        payroll_record__employee__employee_working_location__name=location_name,
                    )
                else:
                    deduction_line_items = record.line_items.filter(
                        line_item_type__in=line_item_types,
                        payroll_record__employee__employee_working_location__name=location_name,
                    )
                
                for item in deduction_line_items:
                    deduction_type = item.description
                    
                    # Overall totals
                    if deduction_type not in deduction_totals:
                        deduction_totals[deduction_type] = Decimal('0')
                    deduction_totals[deduction_type] += Decimal(item.amount)
                    
                    # Location-wise totals
                    if deduction_type not in location_wise_deductions[location_name]:
                        location_wise_deductions[location_name][deduction_type] = Decimal('0')
                    location_wise_deductions[location_name][deduction_type] += Decimal(item.amount)

            totals_data = {
                'total_employees': total_employees,
                'total_allowances': total_allowances,
                'total_gross_salary': total_gross_salary,
                'total_tax_deductions': total_tax_deductions if export_settings['tax_calculation_enabled'] else 0,
                'total_deductions': total_deductions,
                'total_overtime_hours': total_overtime_hours,
                'total_overtime_amount': total_overtime_amount if export_settings['include_overtime'] else 0,
                'total_net_salary': total_net_salary,
                'deduction_totals': deduction_totals,
                'location_wise_deductions': location_wise_deductions,
                'export_settings': export_settings,
                'company': company.name,
                'payroll_name': f'{payroll_run.pay_period.start_date.strftime("%B")} - {payroll_run.pay_period.end_date.year}'
            }

            # Generate filename
            timestamp = timezone.now().strftime('%Y%m%d_%H%M%S')
            if system_generated:
                filename_base = f"{totals_data['company'].replace(' ', '_')}_Payroll_Run_System_Generated_{totals_data['payroll_name']}_export_{timestamp}"
            else:
                filename_base = f"{totals_data['company'].replace(' ', '_')}_Payroll_Run_{totals_data['payroll_name']}_export_{timestamp}"
            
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
                return PayrollRunViewSet._export_csv(export_data, filename_base,totals_data)
            elif export_format == 'excel':
                return PayrollRunViewSet._export_excel(export_data, filename_base,totals_data,location_wise_summary=True)
            elif export_format == 'pdf':
                return PayrollRunViewSet._export_pdf(export_data, filename_base,totals_data)
            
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
            
    @staticmethod
    def generate_dictionary(record):

        temp = {}
        for k,v in record.items():
            temp += Decimal(v)
        return float(temp)
        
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
        
        def sum_json_field(json_field):
            """Helper function to sum values from JSON field"""
            if not json_field:
                return Decimal('0.00')
            total = Decimal('0.00')
            for key, value in json_field.items():
                try:
                    total += Decimal(str(value))
                except (ValueError, TypeError):
                    continue
            return total
        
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
            export_format = request.query_params.get('type', 'excel').lower()
            system_generated = request.query_params.get('system_generated',False)

            if not company_id:
                return Response({'error':'Company Id is required'})

            if export_format not in ['csv', 'excel', 'pdf']:
                return Response(
                    {"error": "Invalid format. Use 'csv', 'excel', or 'pdf'"},
                    status=status.HTTP_400_BAD_REQUEST
                )
            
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
            if system_generated:
                payroll_records = PayrollRecordSystemGenerated.objects.filter(query).select_related(
                    'employee',
                    'employee__employee_company',
                    'employee__employee_working_location',
                    'employee__employee_department',
                    'employee__employee_designation',
                    'payroll_run',
                    'payroll_run__pay_period'
                ).prefetch_related(
                    'line_items_system_generated'
                ).order_by(
                    'payroll_run__pay_period__start_date',
                    'employee__employee_id'
                )
            else:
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
            
            payroll_settings = PayrollSettings.objects.filter(company=company).first()
            export_settings = {
                'include_overtime': payroll_run.include_overtime if payroll_run_id else True,
                'include_bonuses': payroll_run.include_bonuses if payroll_run_id else True,
                'include_loans': payroll_run.include_loans if payroll_run_id else True,
                'include_advances': payroll_run.include_advances if payroll_run_id else True,
                'tax_calculation_enabled': payroll_settings.tax_calculation_enabled if payroll_settings else True
            }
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
                'total_remaining_amount': Decimal('0.00'),
                'total_deductions': Decimal('0.00'),
                'total_tax_deducted': Decimal('0.00'),
                'total_loan_deductions': Decimal('0.00'),
                'total_advance_deductions': Decimal('0.00'),
                'total_regular_deductions': Decimal('0.00'),
                'total_outstanding_deductions': Decimal('0.00'),
                'total_attendance_deductions': Decimal('0.00'),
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
                
                # Calculate amounts from JSON fields
                allowances_total = sum_json_field(record.allowances)
                overtime_total = sum_json_field(record.overtime)
                bonuses_total = sum_json_field(record.bonuses)
                remaining_amount_total = sum_json_field(record.remaining_amount_after_company_tax_policy)
                
                regular_deductions_total = sum_json_field(record.regular_deductions)
                tax_deductions_total = sum_json_field(record.tax_deductions)
                loan_deductions_total = sum_json_field(record.loan_deductions)
                advance_deductions_total = sum_json_field(record.advance_deductions)
                outstanding_deductions_total = sum_json_field(record.outstanding_deductions)
                attendance_deductions_total = sum_json_field(record.attendance_deductions)
                
                # Get line items breakdown using the correct line item type patterns
                month = record.payroll_run.pay_period.start_date.strftime("%B")
                year = record.payroll_run.pay_period.end_date.year
                
                line_items = []
                
                # Get allowance line items
                if system_generated:
                    allowance_line_items = record.line_items_system_generated.filter(line_item_type=f'MONTHLY-ALLOWANCE-{month}-{year}')
                    for item in allowance_line_items:
                        line_items.append({
                            'type': 'Allowance',
                            'description': item.description,
                            'amount': float(item.amount)
                        })
                    
                    # Get overtime line items
                    overtime_line_items = record.line_items_system_generated.filter(line_item_type=f'MONTHLY-OVERTIME-{month}-{year}')
                    for item in overtime_line_items:
                        line_items.append({
                            'type': 'Overtime',
                            'description': item.description,
                            'amount': float(item.amount)
                        })
                    
                    # Get bonus line items
                    bonus_line_items = record.line_items_system_generated.filter(line_item_type=f'MONTHLY-BONUS-{month}-{year}')
                    for item in bonus_line_items:
                        line_items.append({
                            'type': 'Bonus',
                            'description': item.description,
                            'amount': float(item.amount)
                        })
                    
                    # Get deduction line items
                    deduction_line_item_types = [
                        f"MONTHLY-DEDUCTION-{month}-{year}",
                        f"MONTHLY-LOAN-{month}-{year}",
                        f"MONTHLY-ADVANCE-{month}-{year}",
                        f"MONTHLY-ATTENDANCE-DEDUCTION-{month}-{year}",
                        f"MONTHLY-TAX-{month}-{year}",
                        f"MONTHLY-OUTSTANDING-DEDUCTIONS-FROM-PREVIOUS-PAYROLLS-FOR-{month}-{year}",
                    ]
                    
                    deduction_line_items = record.line_items_system_generated.filter(line_item_type__in=deduction_line_item_types)
                    for item in deduction_line_items:
                        line_items.append({
                            'type': 'Deduction',
                            'description': item.description,
                            'amount': float(item.amount)
                        })
                else:
                    allowance_line_items = record.line_items.filter(line_item_type=f'MONTHLY-ALLOWANCE-{month}-{year}')
                    for item in allowance_line_items:
                        line_items.append({
                            'type': 'Allowance',
                            'description': item.description,
                            'amount': float(item.amount)
                        })
                    
                    # Get overtime line items
                    overtime_line_items = record.line_items.filter(line_item_type=f'MONTHLY-OVERTIME-{month}-{year}')
                    for item in overtime_line_items:
                        line_items.append({
                            'type': 'Overtime',
                            'description': item.description,
                            'amount': float(item.amount)
                        })
                    
                    # Get bonus line items
                    bonus_line_items = record.line_items.filter(line_item_type=f'MONTHLY-BONUS-{month}-{year}')
                    for item in bonus_line_items:
                        line_items.append({
                            'type': 'Bonus',
                            'description': item.description,
                            'amount': float(item.amount)
                        })
                    
                    # Get deduction line items
                    deduction_line_item_types = [
                        f"MONTHLY-DEDUCTION-{month}-{year}",
                        f"MONTHLY-LOAN-{month}-{year}",
                        f"MONTHLY-ADVANCE-{month}-{year}",
                        f"MONTHLY-ATTENDANCE-DEDUCTION-{month}-{year}",
                        f"MONTHLY-TAX-{month}-{year}",
                        f"MONTHLY-OUTSTANDING-DEDUCTIONS-FROM-PREVIOUS-PAYROLLS-FOR-{month}-{year}",
                    ]
                    
                    deduction_line_items = record.line_items.filter(line_item_type__in=deduction_line_item_types)
                    for item in deduction_line_items:
                        line_items.append({
                            'type': 'Deduction',
                            'description': item.description,
                            'amount': float(item.amount)
                        })
                
                try:
                    bank_info = record.employee.employeebankinformation
                    bank_name = bank_info.bank_name or "Not Available"
                    account_number = bank_info.account_number or "Not Available"
                except:
                    bank_name = "Not Available"
                    account_number = "Not Available"

                # Employee record data
                employee_record = {
                    'employee_id': record.employee.employee_id,
                    'employee_name': employee_name,
                    'bank_name': bank_name,
                    'account_number': account_number,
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
                        'total_allowances': float(allowances_total),
                        'total_overtime': float(overtime_total),
                        'total_bonuses': float(bonuses_total),
                        'total_remaining_amount': float(remaining_amount_total),
                        'gross_salary': float(record.gross_salary or 0),
                        'total_deductions': float(record.total_deductions or 0),
                        'tax_deductions': float(tax_deductions_total),
                        'loan_deductions': float(loan_deductions_total),
                        'advance_deductions': float(advance_deductions_total),
                        'regular_deductions': float(regular_deductions_total),
                        'outstanding_deductions': float(outstanding_deductions_total),
                        'attendance_deductions': float(attendance_deductions_total),
                        'net_salary': float(record.net_salary or 0)
                    },
                    'attendance_info': {
                        'total_days_in_month': record.total_days_in_the_month or 0,
                        'total_working_days': record.total_working_days or 0,
                        'weekly_holidays': record.weekly_holidays,
                        'special_holidays': record.special_holidays,
                        'days_worked': record.days_worked or 0,
                        'days_present': record.days_present or 0,
                        'days_late': record.days_late or 0,
                        'days_half_day': record.days_half_day or 0,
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
                summary_totals['total_allowances'] += allowances_total
                summary_totals['total_bonuses'] += bonuses_total
                summary_totals['total_overtime'] += overtime_total
                summary_totals['total_remaining_amount'] += remaining_amount_total
                summary_totals['total_deductions'] += Decimal(str(record.total_deductions or 0))
                summary_totals['total_tax_deducted'] += tax_deductions_total
                summary_totals['total_loan_deductions'] += loan_deductions_total
                summary_totals['total_advance_deductions'] += advance_deductions_total
                summary_totals['total_regular_deductions'] += regular_deductions_total
                summary_totals['total_outstanding_deductions'] += outstanding_deductions_total
                summary_totals['total_attendance_deductions'] += attendance_deductions_total
                summary_totals['total_net_payable'] += Decimal(str(record.net_salary or 0))
                summary_totals['total_days_worked'] += record.days_worked or 0
                summary_totals['total_days_absent'] += record.days_absent or 0
                summary_totals['total_days_on_leave'] += record.days_on_leave or 0
                summary_totals['total_overtime_hours'] += Decimal(str(record.overtime_hours or 0))

            # Calculate deduction totals from line items
            deduction_totals = {}
            for record in payroll_records:
                month = record.payroll_run.pay_period.start_date.strftime("%B")
                year = record.payroll_run.pay_period.end_date.year
                
                deduction_line_item_types = [
                    f"MONTHLY-DEDUCTION-{month}-{year}",
                    f"MONTHLY-LOAN-{month}-{year}",
                    f"MONTHLY-ADVANCE-{month}-{year}",
                    f"MONTHLY-ATTENDANCE-DEDUCTION-{month}-{year}",
                    f"MONTHLY-TAX-{month}-{year}",
                    f"MONTHLY-OUTSTANDING-DEDUCTIONS-FROM-PREVIOUS-PAYROLLS-FOR-{month}-{year}",
                ]
                
                if system_generated:
                    deduction_line_items = record.line_items_system_generated.filter(line_item_type__in=deduction_line_item_types)
                else:
                    deduction_line_items = record.line_items.filter(line_item_type__in=deduction_line_item_types)
                for item in deduction_line_items:
                    deduction_type = item.deduction_type.deduction_name if item.deduction_type else item.description
                    if deduction_type not in deduction_totals:
                        deduction_totals[deduction_type] = Decimal('0')
                    deduction_totals[deduction_type] += Decimal(item.amount)
            
            # Convert Decimal to float for JSON serialization
            summary_totals_formatted = {
                'total_employees': summary_totals['total_employees'],
                'total_gross_salary': float(summary_totals['total_gross_salary']),
                'total_base_salary': float(summary_totals['total_base_salary']),
                'total_allowances': float(summary_totals['total_allowances']),
                'total_remaining_amount': float(summary_totals['total_remaining_amount']),
                'total_deductions': float(summary_totals['total_deductions']),
                'total_regular_deductions': float(summary_totals['total_regular_deductions']),
                'total_outstanding_deductions': float(summary_totals['total_outstanding_deductions']),
                'total_attendance_deductions': float(summary_totals['total_attendance_deductions']),
                'total_net_salary': float(summary_totals['total_net_payable']),
                'total_days_worked': summary_totals['total_days_worked'],
                'total_days_absent': summary_totals['total_days_absent'],
                'total_days_on_leave': summary_totals['total_days_on_leave'],
                'total_deductions_without_tax': float(summary_totals['total_deductions'] - summary_totals['total_tax_deducted']),
                'deduction_totals': {k: float(v) for k, v in deduction_totals.items()}
            }

            if export_settings['include_bonuses']:
                summary_totals_formatted['total_bonuses'] = float(summary_totals['total_bonuses'])
            if export_settings['include_overtime']:
                summary_totals_formatted['total_overtime'] = float(summary_totals['total_overtime'])
                summary_totals_formatted['total_overtime_hours'] = float(summary_totals['total_overtime_hours'])
                summary_totals_formatted['total_overtime_amount'] = float(summary_totals['total_overtime'])
            if export_settings['tax_calculation_enabled']:
                summary_totals_formatted['total_tax_deductions'] = float(summary_totals['total_tax_deducted'])
            if export_settings['include_loans']:
                summary_totals_formatted['total_loan_deductions'] = float(summary_totals['total_loan_deductions'])
            if export_settings['include_advances']:
                summary_totals_formatted['total_advance_deductions'] = float(summary_totals['total_advance_deductions'])
            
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
            
            # Prepare export data
            export_data = []
            for record in employee_data:
                row_data = {
                    'Employee ID': record['employee_id'],
                    'Employee Name': record['employee_name'],
                    'Company': record['company']['name'],
                    'Location': record['location']['name'],
                    'Department': record['department']['name'],
                    'Designation': record['designation']['title'],
                    'Pay Period': record['payroll_run']['pay_period']['name'],
                    'Payroll Run': record['payroll_run']['name'],
                    'Base Salary': record['salary_breakdown']['base_salary'],
                    'Total Allowances': record['salary_breakdown']['total_allowances'],
                    'Total Remaining Amount': record['salary_breakdown']['total_remaining_amount'],
                    'Gross Salary': record['salary_breakdown']['gross_salary'],
                    'Total Regular Deductions': record['salary_breakdown']['regular_deductions'],
                    'Outstanding Deductions': record['salary_breakdown']['outstanding_deductions'],
                    'Attendance Deductions': record['salary_breakdown']['attendance_deductions'],
                    'Total Deductions': record['salary_breakdown']['total_deductions'],
                    'Net Salary': record['salary_breakdown']['net_salary'],
                    'Total Days in Month': record['attendance_info']['total_days_in_month'],
                    'Total Working Days': record['attendance_info']['total_working_days'],
                    'Days Worked': record['attendance_info']['days_worked'],
                    'Days Present': record['attendance_info']['days_present'],
                    'Days Late': record['attendance_info']['days_late'],
                    'Days Half Day': record['attendance_info']['days_half_day'],
                    'Days Absent': record['attendance_info']['days_absent'],
                    'Days on Leave': record['attendance_info']['days_on_leave'],
                    'Overtime Hours': record['attendance_info']['overtime_hours'],
                    'Is Paid': 'Yes' if record['payment_info']['is_paid'] else 'No',
                    'Payment Date': record['payment_info']['payment_date'] or '',
                    'Created At': record['created_at'],
                    'Bank Name': record['bank_name'],
                    'Account Number': record['account_number'],
                }
                if export_settings['include_overtime']:
                    row_data['Total Overtime Amount'] = record['salary_breakdown']['total_overtime']
                if export_settings['include_bonuses']:
                    row_data['Total Bonuses'] = record['salary_breakdown']['total_bonuses']
                if export_settings['tax_calculation_enabled']:
                    row_data['Tax Deductions'] = record['salary_breakdown']['tax_deductions']
                if export_settings['include_loans']:
                    row_data['Loan Deductions'] = record['salary_breakdown']['loan_deductions']
                if export_settings['include_advances']:
                    row_data['Advance Deductions'] = record['salary_breakdown']['advance_deductions']
                export_data.append(row_data)

            timestamp = timezone.now().strftime('%Y%m%d_%H%M%S')

            # Prepare comprehensive report data
            comprehensive_data = {
                'employee_records': response_data['employee_records'],
                'summary_totals': response_data['summary_totals'],
                'metadata': response_data['metadata'],
                'export_settings': export_settings,
                'company': company.name,
                'payroll_name': f'{payroll_run.pay_period.start_date.strftime("%B")} - {payroll_run.pay_period.end_date.year}'
            }
            
            if system_generated:
                filename_base = f"{comprehensive_data['company'].replace(' ', '_')}_Overall_Payroll_Run_System_Generated_{comprehensive_data['payroll_name']}_export_{timestamp}"
            else:
                filename_base = f"{comprehensive_data['company'].replace(' ', '_')}_Overall_Payroll_Run_{comprehensive_data['payroll_name']}_export_{timestamp}"

            # Add location-wise analysis
            location_analysis = {}
            location_groups = {}
            for record in employee_data:
                location = record['location']['name'] or 'Unknown'
                if location not in location_groups:
                    location_groups[location] = []
                location_groups[location].append(record)

            for location_name, location_records in location_groups.items():
                location_analysis[location_name] = {
                    'total_employees': len(location_records),
                    'total_gross_salary': sum(r['salary_breakdown']['gross_salary'] for r in location_records),
                    'total_deductions': sum(r['salary_breakdown']['total_deductions'] for r in location_records),
                    'total_net_salary': sum(r['salary_breakdown']['net_salary'] for r in location_records),
                    'total_tax_deductions': sum(r['salary_breakdown']['tax_deductions'] for r in location_records),
                    'total_allowances': sum(r['salary_breakdown']['total_allowances'] for r in location_records),
                    'total_overtime': sum(r['salary_breakdown']['total_overtime'] for r in location_records),
                    'total_bonuses': sum(r['salary_breakdown']['total_bonuses'] for r in location_records),
                    'employees': location_records
                }

            comprehensive_data['location_analysis'] = location_analysis

            # Export based on format
            if export_format == 'csv':
                return PayrollRunViewSet._export_csv(export_data, filename_base, summary_totals_formatted)
            elif export_format == 'excel':
                return PayrollRunViewSet._export_main_report_excel(comprehensive_data, filename_base)
            elif export_format == 'pdf':
                return PayrollRunViewSet._export_main_report_pdf(comprehensive_data, filename_base)
            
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
        - locations: Comma-separated location IDs (optional - if empty, all accessible locations will be used)
        - payroll_run: Payroll run ID (optional)
        - start_date: Start date for filtering (YYYY-MM-DD)
        - end_date: End date for filtering (YYYY-MM-DD)
        - status: Payroll run status filter (optional)
        - include_inactive_locations: Include locations with no payroll data (default: false)
        - type: Export format (csv, excel, pdf) (optional)
        """
        
        try:
            # Get query parameters
            company_id = request.query_params.get('company')
            location_ids = request.query_params.get('locations', '').split(',') if request.query_params.get('locations') else []
            payroll_run_id = request.query_params.get('payroll_run')
            start_date = request.query_params.get('start_date')
            end_date = request.query_params.get('end_date')
            status_filter = request.query_params.get('status')
            include_inactive_locations = request.query_params.get('include_inactive_locations', 'false').lower() == 'true'
            export_format = request.query_params.get('type', '').lower()
            system_generated = request.query_params.get('system_generated', False)

            # Validate export format if provided
            if export_format and export_format not in ['csv', 'excel', 'pdf']:
                return Response(
                    {"error": "Invalid format. Use 'csv', 'excel', or 'pdf'"},
                    status=status.HTTP_400_BAD_REQUEST
                )
            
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
                    'export_format': export_format,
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
            
            accessible_location_ids = [loc.id for loc in user_locations if loc.company_id == int(company_id)]
            if location_ids and location_ids[0]:
                try:
                    location_ids = [int(lid) for lid in location_ids if lid.strip()]
                    for loc_id in location_ids:
                        if loc_id not in accessible_location_ids:
                            location = CompanyLocation.objects.get(id=loc_id)
                            return Response(
                                {"error": f"You don't have access to location: {location.name}"},
                                status=status.HTTP_403_FORBIDDEN
                            )
                    target_location_ids = location_ids
                except (ValueError, CompanyLocation.DoesNotExist):
                    return Response(
                        {"error": "Invalid location IDs provided"},
                        status=status.HTTP_400_BAD_REQUEST
                    )
            else:
                target_location_ids = accessible_location_ids

            company_locations = CompanyLocation.objects.filter(
                company=company,
                id__in=target_location_ids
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
            
            # Get payroll records - fetch all records first for manual processing
            if system_generated:
                payroll_records = PayrollRecordSystemGenerated.objects.filter(query).select_related(
                    'employee__employee_working_location',
                    'payroll_run__pay_period'
                )
            else:
                payroll_records = PayrollRecord.objects.filter(query).select_related(
                    'employee__employee_working_location',
                    'payroll_run__pay_period'
                )

            payroll_settings = PayrollSettings.objects.filter(company=company).first()

            export_settings = {
                'include_overtime': payroll_run.include_overtime if payroll_run_id else True,
                'include_bonuses': payroll_run.include_bonuses if payroll_run_id else True,
                'include_loans': payroll_run.include_loans if payroll_run_id else True,
                'include_advances': payroll_run.include_advances if payroll_run_id else True,
                'tax_calculation_enabled': payroll_settings.tax_calculation_enabled if payroll_settings else True
            }

            # Manually calculate location summaries since we have JSON fields
            location_summaries = {}

            for record in payroll_records:
                location_id = record.employee.employee_working_location.id
                location_name = record.employee.employee_working_location.name
                location_type = record.employee.employee_working_location.get_location_type_display()
                
                if location_id not in location_summaries:
                    location_summaries[location_id] = {
                        'employee__employee_working_location__id': location_id,
                        'employee__employee_working_location__name': location_name,
                        'employee__employee_working_location__location_type': location_type,
                        'total_employees': set(),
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
                        'total_records': 0
                    }
                
                # Add employee to set (for distinct count)
                location_summaries[location_id]['total_employees'].add(record.employee.employee_id)
                
                # Sum regular fields
                location_summaries[location_id]['total_gross_salary'] += Decimal(str(record.gross_salary or 0))
                location_summaries[location_id]['total_base_salary'] += Decimal(str(record.base_salary or 0))
                location_summaries[location_id]['total_allowances'] += Decimal(str(record.total_allowances or 0))
                location_summaries[location_id]['total_deductions'] += Decimal(str(record.total_deductions or 0))
                location_summaries[location_id]['net_payable_salary'] += Decimal(str(record.net_salary or 0))
                location_summaries[location_id]['total_days_worked'] += record.days_worked or 0
                location_summaries[location_id]['total_days_absent'] += record.days_absent or 0
                location_summaries[location_id]['total_days_on_leave'] += record.days_on_leave or 0
                location_summaries[location_id]['total_overtime_hours'] += Decimal(str(record.overtime_hours or 0))
                location_summaries[location_id]['total_records'] += 1
                
                # Sum JSON field values
                # Bonuses
                if record.bonuses:
                    for key, value in record.bonuses.items():
                        try:
                            location_summaries[location_id]['total_bonuses'] += Decimal(str(value))
                        except (ValueError, TypeError):
                            continue
                
                # Overtime
                if record.overtime:
                    for key, value in record.overtime.items():
                        try:
                            location_summaries[location_id]['total_overtime'] += Decimal(str(value))
                        except (ValueError, TypeError):
                            continue
                
                # Tax deductions
                if record.tax_deductions:
                    for key, value in record.tax_deductions.items():
                        try:
                            location_summaries[location_id]['total_tax_deductions'] += Decimal(str(value))
                        except (ValueError, TypeError):
                            continue
                
                # Loan deductions
                if record.loan_deductions:
                    for key, value in record.loan_deductions.items():
                        try:
                            location_summaries[location_id]['total_loan_deductions'] += Decimal(str(value))
                        except (ValueError, TypeError):
                            continue
                
                # Advance deductions
                if record.advance_deductions:
                    for key, value in record.advance_deductions.items():
                        try:
                            location_summaries[location_id]['total_advance_deductions'] += Decimal(str(value))
                        except (ValueError, TypeError):
                            continue

            # Convert sets to counts and create ordered list
            location_summaries_list = []
            for location_id, summary in location_summaries.items():
                summary['total_employees'] = len(summary['total_employees'])
                location_summaries_list.append(summary)

            # Sort by location name
            location_summaries_list.sort(key=lambda x: x['employee__employee_working_location__name'])

            # Convert to dictionary for easy lookup
            location_summary_dict = {
                summary['employee__employee_working_location__id']: summary 
                for summary in location_summaries_list
            }
            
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
                    company_totals['total_gross_salary'] += location_summary['total_gross_salary'] or Decimal('0.00')
                    company_totals['total_base_salary'] += location_summary['total_base_salary'] or Decimal('0.00')
                    company_totals['total_allowances'] += location_summary['total_allowances'] or Decimal('0.00')
                    company_totals['total_bonuses'] += location_summary['total_bonuses'] or Decimal('0.00')
                    company_totals['total_overtime'] += location_summary['total_overtime'] or Decimal('0.00')
                    company_totals['total_deductions'] += location_summary['total_deductions'] or Decimal('0.00')
                    company_totals['total_tax_deductions'] += location_summary['total_tax_deductions'] or Decimal('0.00')
                    company_totals['total_loan_deductions'] += location_summary['total_loan_deductions'] or Decimal('0.00')
                    company_totals['total_advance_deductions'] += location_summary['total_advance_deductions'] or Decimal('0.00')
                    company_totals['net_payable_salary'] += location_summary['net_payable_salary'] or Decimal('0.00')
                    company_totals['total_days_worked'] += location_summary['total_days_worked'] or 0
                    company_totals['total_days_absent'] += location_summary['total_days_absent'] or 0
                    company_totals['total_days_on_leave'] += location_summary['total_days_on_leave'] or 0
                    company_totals['total_overtime_hours'] += location_summary['total_overtime_hours'] or Decimal('0.00')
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
                'total_deductions': float(company_totals['total_deductions']),
                'net_payable_salary': float(company_totals['net_payable_salary']),
                'total_days_worked': company_totals['total_days_worked'],
                'total_days_absent': company_totals['total_days_absent'],
                'total_days_on_leave': company_totals['total_days_on_leave'],
                'total_payroll_records': company_totals['total_records'],
                'locations_with_data': company_totals['locations_with_data'],
                'total_locations': company_totals['total_locations'],
                'total_deductions_without_tax': float(company_totals['total_deductions']),
                'total_net_salary': float(company_totals['net_payable_salary']),
                'deduction_totals': {},
                'company': company.name,
                'payroll_name': f'{payroll_run.pay_period.start_date.strftime("%B")} - {payroll_run.pay_period.end_date.year}'
            }

            # Conditionally add fields
            if export_settings['include_bonuses']:
                company_totals_formatted['total_bonuses'] = float(company_totals['total_bonuses'])
            if export_settings['include_overtime']:
                company_totals_formatted['total_overtime'] = float(company_totals['total_overtime'])
                company_totals_formatted['total_overtime_hours'] = float(company_totals['total_overtime_hours'])
                company_totals_formatted['total_overtime_amount'] = float(company_totals['total_overtime'])
            if export_settings['tax_calculation_enabled']:
                company_totals_formatted['total_tax_deductions'] = float(company_totals['total_tax_deductions'])
            if export_settings['include_loans']:
                company_totals_formatted['total_loan_deductions'] = float(company_totals['total_loan_deductions'])
            if export_settings['include_advances']:
                company_totals_formatted['total_advance_deductions'] = float(company_totals['total_advance_deductions'])
            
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
            
            # Handle export if format specified
            if export_format:
                export_data = []
                for location in location_data:
                    if location['has_payroll_data']:
                        row_data = {
                            'Location ID': location['location_id'],
                            'Location Name': location['location_name'],
                            'Location Type': location['location_type'],
                            'Location Address': location['location_address'],
                            'Total Employees': location['payroll_summary']['total_employees'],
                            'Total Gross Salary': location['payroll_summary']['total_gross_salary'],
                            'Total Base Salary': location['payroll_summary']['total_base_salary'],
                            'Total Allowances': location['payroll_summary']['total_allowances'],
                            'Total Deductions': location['payroll_summary']['total_deductions'],
                            'Net Payable Salary': location['payroll_summary']['net_payable_salary'],
                            'Total Days Worked': location['payroll_summary']['total_days_worked'],
                            'Total Days Absent': location['payroll_summary']['total_days_absent'],
                            'Total Days on Leave': location['payroll_summary']['total_days_on_leave'],
                            'Total Payroll Records': location['payroll_summary']['total_payroll_records']
                        }
                        
                        # Conditionally add fields
                        if export_settings['include_bonuses']:
                            row_data['Total Bonuses'] = location['payroll_summary']['total_bonuses']
                        if export_settings['include_overtime']:
                            row_data['Total Overtime'] = location['payroll_summary']['total_overtime']
                            row_data['Total Overtime Hours'] = location['payroll_summary']['total_overtime_hours']
                        if export_settings['tax_calculation_enabled']:
                            row_data['Total Tax Deductions'] = location['payroll_summary']['total_tax_deductions']
                        if export_settings['include_loans']:
                            row_data['Total Loan Deductions'] = location['payroll_summary']['total_loan_deductions']
                        if export_settings['include_advances']:
                            row_data['Total Advance Deductions'] = location['payroll_summary']['total_advance_deductions']
                        
                        export_data.append(row_data)

                if not export_data:
                    return Response(
                        {"error": "No location data available for export"},
                        status=status.HTTP_404_NOT_FOUND
                    )

                # Generate filename
                timestamp = timezone.now().strftime('%Y%m%d_%H%M%S')

                if system_generated:
                    filename_base = f"{company.name.replace(' ', '_')}_Payroll_Run_System_Generated_{timestamp}"
                else:
                    filename_base = f"{company.name.replace(' ', '_')}_Payroll_Run_{timestamp}"

                # Export based on format
                if export_format == 'csv':
                    return PayrollRunViewSet._export_csv(export_data, filename_base, company_totals_formatted)
                elif export_format == 'excel':
                    return PayrollRunViewSet._export_location_excel(export_data, filename_base, company_totals_formatted,export_settings)
                elif export_format == 'pdf':
                    return PayrollRunViewSet._export_location_pdf(export_data, filename_base, company_totals_formatted,export_settings)

            # Return JSON response if no export format specified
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
        
    @action(detail=False, methods=['get'])
    def get_tax_report_by_location(self, request):
        """
        Generate tax report showing tax deductions by location and payroll run for a company
        
        Query Parameters:
        - company: Company ID (required)
        - locations: Comma-separated location IDs (optional)
        - payroll_run: Payroll run ID (optional)
        - start_date: Start date for filtering (YYYY-MM-DD)
        - end_date: End date for filtering (YYYY-MM-DD)
        - status: Payroll run status filter (optional)
        - employee_id: Specific employee ID (optional)
        - department: Department ID filter (optional)
        - min_tax_amount: Minimum tax amount filter (optional)
        - export_format: excel, pdf (optional)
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
            min_tax_amount = request.query_params.get('min_tax_amount')
            export_format = request.query_params.get('export_format', 'excel').lower()
            system_generated = request.query_params.get('system_generated',False)

            if export_format not in ['excel', 'pdf']:
                return Response(
                    {"error": "Invalid format. Use 'excel' or 'pdf'"},
                    status=status.HTTP_400_BAD_REQUEST
                )
            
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
                record_id='tax_report_by_location',
                changes={
                    'company_id': company_id,
                    'location_ids': location_ids,
                    'payroll_run_id': payroll_run_id,
                    'start_date': start_date,
                    'end_date': end_date,
                    'status_filter': status_filter,
                    'employee_id': employee_id,
                    'department_id': department_id,
                    'min_tax_amount': min_tax_amount,
                    'export_format': export_format,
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
            
            # Get accessible locations for the company
            accessible_location_ids = [loc.id for loc in user_locations if loc.company_id == int(company_id)]
            
            if location_ids and location_ids[0]:  # Specific locations requested
                try:
                    # Convert to integers and filter
                    location_ids = [int(lid) for lid in location_ids if lid.strip()]
                    # Check if user has access to these locations
                    for loc_id in location_ids:
                        if loc_id not in accessible_location_ids:
                            location = CompanyLocation.objects.get(id=loc_id)
                            return Response(
                                {"error": f"You don't have access to location: {location.name}"},
                                status=status.HTTP_403_FORBIDDEN
                            )
                    target_locations = CompanyLocation.objects.filter(
                        company=company,
                        id__in=location_ids
                    )
                except (ValueError, CompanyLocation.DoesNotExist):
                    return Response(
                        {"error": "Invalid location IDs"},
                        status=status.HTTP_400_BAD_REQUEST
                    )
            else:
                # All accessible locations for the company
                target_locations = CompanyLocation.objects.filter(
                    company=company,
                    id__in=accessible_location_ids
                )
            
            if not target_locations.exists():
                return Response(
                    {"error": "No accessible locations found for this company"},
                    status=status.HTTP_403_FORBIDDEN
                )
            
            # Build payroll records query
            query = Q(employee__employee_company=company)
            query &= Q(employee__employee_working_location__in=target_locations)
            query &= Q(tax_deductions__gt=0)  # Only records with tax deductions
            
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
            
            # Filter by minimum tax amount if provided
            if min_tax_amount:
                try:
                    min_amount = Decimal(min_tax_amount)
                    query &= Q(tax_deductions__gte=min_amount)
                except (ValueError, InvalidOperation):
                    return Response(
                        {"error": "Invalid min_tax_amount format"},
                        status=status.HTTP_400_BAD_REQUEST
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
            
            # Get payroll records with tax deductions
            if system_generated:
                payroll_records = PayrollRecordSystemGenerated.objects.filter(query).select_related(
                    'employee',
                    'employee__employee_company',
                    'employee__employee_working_location',
                    'employee__employee_department',
                    'employee__employee_designation',
                    'payroll_run',
                    'payroll_run__pay_period'
                ).prefetch_related(
                    'line_items_system_generated'
                ).order_by(
                    'employee__employee_working_location__name',
                    'payroll_run__pay_period__start_date',
                    'payroll_run__run_name',
                    'employee__employee_id'
                )
            else:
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
                    'employee__employee_working_location__name',
                    'payroll_run__pay_period__start_date',
                    'payroll_run__run_name',
                    'employee__employee_id'
                )
            
            if not payroll_records.exists():
                return Response(
                    {"error": "No tax deduction records found with the given filters"},
                    status=status.HTTP_404_NOT_FOUND
                )
            
            # Group data by location and payroll run
            location_tax_data = {}
            
            # Initialize company totals
            company_totals = {
                'total_employees_with_tax': 0,
                'total_tax_deducted': Decimal('0.00'),
                'total_payroll_runs': set(),
                'total_locations': set(),
                'total_records': 0
            }
            
            # Process each payroll record
            name_of_locations = set()
            for record in payroll_records:
                location_id = record.employee.employee_working_location.id
                location_name = record.employee.employee_working_location.name
                name_of_locations.add(location_name)
                payroll_run_id = record.payroll_run.id
                payroll_run_name = record.payroll_run.run_name
                
                # Initialize location if not exists
                if location_id not in location_tax_data:
                    location_tax_data[location_id] = {
                        'location_info': {
                            'id': location_id,
                            'name': location_name,
                            'type': record.employee.employee_working_location.get_location_type_display(),
                            'address': f"{record.employee.employee_working_location.address_line1}, {record.employee.employee_working_location.city}, {record.employee.employee_working_location.country}"
                        },
                        'payroll_runs': {},
                        'location_totals': {
                            'total_employees_with_tax': set(),
                            'total_tax_deducted': Decimal('0.00'),
                            'total_payroll_runs': set(),
                            'total_records': 0
                        }
                    }
                
                # Initialize payroll run if not exists
                if payroll_run_id not in location_tax_data[location_id]['payroll_runs']:
                    location_tax_data[location_id]['payroll_runs'][payroll_run_id] = {
                        'payroll_run_info': {
                            'id': payroll_run_id,
                            'name': payroll_run_name,
                            'status': record.payroll_run.status,
                            'pay_period': {
                                'id': record.payroll_run.pay_period.id if record.payroll_run.pay_period else None,
                                'name': record.payroll_run.pay_period.period_name if record.payroll_run.pay_period else '',
                                'start_date': record.payroll_run.pay_period.start_date.strftime('%Y-%m-%d') if record.payroll_run.pay_period else '',
                                'end_date': record.payroll_run.pay_period.end_date.strftime('%Y-%m-%d') if record.payroll_run.pay_period else '',
                                'payment_date': record.payroll_run.pay_period.payment_date.strftime('%Y-%m-%d') if record.payroll_run.pay_period else ''
                            }
                        },
                        'employees': [],
                        'payroll_run_totals': {
                            'total_employees_with_tax': 0,
                            'total_tax_deducted': Decimal('0.00'),
                            'total_records': 0
                        }
                    }
                
                # Get detailed tax breakdown from line items
                month = record.payroll_run.pay_period.start_date.strftime("%B")
                year = record.payroll_run.pay_period.end_date.year
                if system_generated:
                    tax_line_items = record.line_items_system_generated.filter(line_item_type=f'MONTHLY-TAX-{month}-{year}')
                else:
                    tax_line_items = record.line_items.filter(line_item_type=f'MONTHLY-TAX-{month}-{year}')
                tax_breakdown = []
                
                for tax_item in tax_line_items:
                    tax_detail = {
                        'description': tax_item.description,
                        'amount': float(tax_item.amount),
                        'deduction_type': tax_item.deduction_type.deduction_name if tax_item.deduction_type else 'Tax Deduction'
                    }
                    tax_breakdown.append(tax_detail)
                
                # If no line items found, treat all tax_deductions as income tax
                if not tax_breakdown and record.tax_deductions['Monthly Tax'] > 0:
                    tax_breakdown.append({
                        'description': 'Income Tax',
                        'amount': float(record.tax_deductions),
                        'deduction_type': 'Income Tax'
                    })
                
                # Employee information
                employee_name = f"{record.employee.employee_full_name()}"

                try:
                    bank_info = record.employee.employeebankinformation
                    bank_name = bank_info.bank_name or "Not Available"
                    account_number = bank_info.account_number or "Not Available"
                except:
                    bank_name = "Not Available"
                    account_number = "Not Available"
                
                employee_tax_record = {
                    'employee_id': record.employee.employee_id,
                    'employee_name': employee_name,
                    'bank_name': bank_name, 
                    'account_number': account_number,
                    'department': {
                        'id': record.employee.employee_department.id if record.employee.employee_department else None,
                        'name': record.employee.employee_department.name if record.employee.employee_department else ''
                    },
                    'designation': {
                        'id': record.employee.employee_designation.id if record.employee.employee_designation else None,
                        'title': record.employee.employee_designation.title if record.employee.employee_designation else ''
                    },
                    'tax_details': {
                        'total_tax_deducted': float(record.tax_deductions['Monthly Tax'] or 0),
                        'tax_breakdown': tax_breakdown
                    },
                    'payment_info': {
                        'is_paid': record.is_paid,
                        'payment_date': record.payment_date.strftime('%Y-%m-%d') if record.payment_date else None
                    },
                    'record_info': {
                        'created_at': record.created_at.strftime('%Y-%m-%d %H:%M:%S') if record.created_at else '',
                        'payroll_record_id': record.id
                    }
                }
                
                # Add employee to payroll run
                location_tax_data[location_id]['payroll_runs'][payroll_run_id]['employees'].append(employee_tax_record)
                
                # Update payroll run totals
                run_totals = location_tax_data[location_id]['payroll_runs'][payroll_run_id]['payroll_run_totals']
                run_totals['total_employees_with_tax'] += 1
                run_totals['total_tax_deducted'] += Decimal(str(record.tax_deductions['Monthly Tax'] or 0))
                run_totals['total_records'] += 1
                
                # Update location totals
                loc_totals = location_tax_data[location_id]['location_totals']
                loc_totals['total_employees_with_tax'].add(record.employee.employee_id)
                loc_totals['total_tax_deducted'] += Decimal(str(record.tax_deductions['Monthly Tax'] or 0))
                loc_totals['total_payroll_runs'].add(payroll_run_id)
                loc_totals['total_records'] += 1
                
                # Update company totals
                company_totals['total_tax_deducted'] += Decimal(str(record.tax_deductions['Monthly Tax'] or 0))
                company_totals['total_payroll_runs'].add(payroll_run_id)
                company_totals['total_locations'].add(location_id)
                company_totals['total_records'] += 1
            
            # Convert sets to counts and format data for response
            formatted_location_data = []
            unique_employees_company_wide = set()
            
            for location_id, location_data in location_tax_data.items():
                # Convert payroll runs dict to list and format
                formatted_payroll_runs = []
                for run_id, run_data in location_data['payroll_runs'].items():
                    # Format payroll run totals
                    run_totals = run_data['payroll_run_totals']
                    formatted_run_totals = {
                        'total_employees_with_tax': run_totals['total_employees_with_tax'],
                        'total_tax_deducted': float(run_totals['total_tax_deducted']),
                        'total_records': run_totals['total_records']
                    }
                    
                    formatted_payroll_runs.append({
                        'payroll_run_info': run_data['payroll_run_info'],
                        'employees': run_data['employees'],
                        'payroll_run_totals': formatted_run_totals
                    })
                
                # Format location totals
                loc_totals = location_data['location_totals']
                unique_employees_company_wide.update(loc_totals['total_employees_with_tax'])
                
                formatted_location_totals = {
                    'total_employees_with_tax': len(loc_totals['total_employees_with_tax']),
                    'total_tax_deducted': float(loc_totals['total_tax_deducted']),
                    'total_payroll_runs': len(loc_totals['total_payroll_runs']),
                    'total_records': loc_totals['total_records']
                }
                
                formatted_location_data.append({
                    'location_info': location_data['location_info'],
                    'payroll_runs': formatted_payroll_runs,
                    'location_totals': formatted_location_totals
                })
            
            # Format company totals
            company_totals['total_employees_with_tax'] = len(unique_employees_company_wide)
            
            formatted_company_totals = {
                'total_employees_with_tax': company_totals['total_employees_with_tax'],
                'total_tax_deducted': float(company_totals['total_tax_deducted']),
                'total_payroll_runs': len(company_totals['total_payroll_runs']),
                'total_locations': len(company_totals['total_locations']),
                'total_records': company_totals['total_records']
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
                    'location_ids': location_ids if location_ids and location_ids[0] else [],
                    'payroll_run_id': payroll_run_id,
                    'start_date': start_date,
                    'end_date': end_date,
                    'status_filter': status_filter,
                    'employee_id': employee_id,
                    'department_id': department_id,
                    'min_tax_amount': min_tax_amount,
                },
                'generated_at': timezone.now().strftime('%Y-%m-%d %H:%M:%S'),
                'report_type': 'Tax Deduction Report by Location and Payroll Run'
            }
            
            # Prepare response data
            response_data = {
                'success': True,
                'metadata': metadata,
                'company_totals': formatted_company_totals,
                'locations': formatted_location_data,
                'company': company.name,
                'payroll_name': f'{payroll_run.pay_period.start_date.strftime("%B")} - {payroll_run.pay_period.end_date.year}'
            }
            
            # Handle export formats if requested
            if export_format in ['excel', 'pdf']:
                return self._export_tax_report(response_data, export_format, company.name,list(name_of_locations),system_generated)
            
            # Log successful retrieval
            self.log_action(
                request=request,
                action='read',
                model_name='PayrollRecord',
                record_id='tax_report_by_location_success',
                changes={
                    'company_id': company_id,
                    'locations_processed': len(formatted_location_data),
                    'company_totals': formatted_company_totals,
                    'filters_applied': metadata['filters_applied']
                }
            )
            
            return Response(response_data, status=status.HTTP_200_OK)
            
        except Exception as e:
            import traceback
            traceback.print_exc()
            
            # Log failure
            self.log_action(
                request=request,
                action='READ',
                model_name='PayrollRecord',
                record_id='tax_report_by_location_failed',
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
                        'min_tax_amount': request.query_params.get('min_tax_amount'),
                    }
                }
            )
            
            return Response(
                {"error": f"Failed to generate tax report: {str(e)}"},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )

    def _export_tax_report(self, data, export_format, company_name,name_of_locations,system_generated=False):
        try:
            timestamp = timezone.now().strftime('%Y%m%d_%H%M%S')
            locations_str = "_".join(loc.replace(" ", "_") for loc in name_of_locations)
            if system_generated:
                filename_base = f"{company_name.replace(' ', '_')}_Tax_Report_System_Generated_{locations_str}_{timestamp}"
            else:
                filename_base = f"{company_name.replace(' ', '_')}_Tax_Report_{locations_str}_{timestamp}"

            print("Printing file name")
            print(filename_base)
            
            if export_format == 'excel':
                return self._export_tax_report_excel(data, filename_base[:50])
            # elif export_format == 'csv':
            #     return self._export_comparison_csv(data, filename_base)  # Keep existing CSV logic
            elif export_format == 'pdf':
                return self._export_tax_report_pdf(data, filename_base[:50])
                
        except Exception as e:
            return Response(
                {"error": f"Export failed: {str(e)}"},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )
        
    def _flatten_tax_data(self, data):
        export_data = []
        for location in data['locations']:
            for payroll_run in location['payroll_runs']:
                for employee in payroll_run['employees']:
                    for tax_detail in employee['tax_details']['tax_breakdown']:
                        export_data.append({
                            'Location': location['location_info']['name'],
                            'Employee ID': employee['employee_id'],
                            'Employee Name': employee['employee_name'],
                            'Tax Type': tax_detail['deduction_type'],
                            'Tax Amount': tax_detail['amount'],
                            'Total Tax': employee['tax_details']['total_tax_deducted']
                        })
        return export_data
    
    def _export_tax_report_excel(self, data, filename_base):
        """Export tax report as Excel with matrix view for employee tax breakdown by location"""
        response = HttpResponse(
            content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'
        )
        response['Content-Disposition'] = f'attachment; filename="{filename_base}.xlsx"'
        
        with pd.ExcelWriter(response, engine='openpyxl') as writer:
            # -------------------- TAX SUMMARY SHEET --------------------
            summary_data = []
            for location in data['locations']:
                location_total_tax = location['location_totals']['total_tax_deducted']
                location_employee_count = location['location_totals']['total_employees_with_tax']
                
                summary_data.append({
                    'Location': location['location_info']['name'],
                    'Total Employees with Tax': location_employee_count,
                    'Total Tax Deducted': location_total_tax
                })
            
            # Add company total row
            company_totals = data['company_totals']
            summary_data.append({
                'Location': 'COMPANY TOTAL',
                'Total Employees with Tax': company_totals['total_employees_with_tax'],
                'Total Tax Deducted': company_totals['total_tax_deducted']
            })
            
            df_summary = pd.DataFrame(summary_data)
            df_summary.to_excel(writer, sheet_name='Tax Summary', index=False)
            
            # Formatting the Tax Summary sheet
            workbook = writer.book
            worksheet = writer.sheets['Tax Summary']

            # Styles
            header_font = Font(bold=True)
            header_fill = PatternFill(start_color='00B050', end_color='00B050', fill_type='solid')
            total_fill = PatternFill(start_color='FFE6CC', end_color='FFE6CC', fill_type='solid')
            center_align = Alignment(horizontal='center', vertical='center', wrap_text=True)
            thin_border = Border(
                left=Side(style="thin"), right=Side(style="thin"),
                top=Side(style="thin"), bottom=Side(style="thin")
            )
            
            # Format header row
            for cell in worksheet[1]:
                cell.font = Font(color='FFFFFF', bold=True)
                cell.fill = header_fill
                cell.alignment = center_align
                cell.border = thin_border

            # Format data cells
            for row in worksheet.iter_rows(min_row=2, max_row=worksheet.max_row-1, max_col=worksheet.max_column):
                for cell in row:
                    cell.alignment = center_align
                    cell.border = thin_border

            # Format total row (last row)
            for cell in worksheet[worksheet.max_row]:
                cell.font = Font(bold=True)
                cell.fill = total_fill
                cell.alignment = center_align
                cell.border = thin_border

            # Auto adjust column widths
            for col in worksheet.columns:
                max_length = max(len(str(cell.value)) if cell.value is not None else 0 for cell in col)
                worksheet.column_dimensions[get_column_letter(col[0].column)].width = max_length + 2
            
            # -------------------- LOCATION SHEETS --------------------
            for location in data['locations']:
                location_name = location['location_info']['name'][:25]  # Excel sheet name limit
                all_employees = []
                for run in location['payroll_runs']:
                    all_employees.extend(run['employees'])
                
                if not all_employees:
                    continue
                
                # Collect all tax types for matrix
                tax_types = set()
                for emp in all_employees:
                    for tax_detail in emp['tax_details']['tax_breakdown']:
                        tax_types.add(tax_detail['description'])
                
                # Build matrix data
                matrix_data = {}
                
                # First column - Tax Details
                tax_list = list(tax_types) + ['Total Tax']
                matrix_data['Tax Details'] = tax_list
                
                # Employee columns
                for emp in all_employees:
                    emp_column = f"{emp['employee_id']}\n{emp['employee_name']}\nDept: {emp['department']['name']}\nDesig: {emp['designation']['title']}"
                    emp_data = []
                    emp_tax_dict = {tax['description']: tax['amount'] for tax in emp['tax_details']['tax_breakdown']}
                    
                    # Fill tax amounts
                    for tax_type in tax_types:
                        emp_data.append(emp_tax_dict.get(tax_type, 0))
                    
                    # Add total
                    emp_data.append(emp['tax_details']['total_tax_deducted'])
                    matrix_data[emp_column] = emp_data
                
                df_location = pd.DataFrame(matrix_data)
                df_location.to_excel(writer, sheet_name=location_name, index=False)
                
                # Formatting the location sheet
                worksheet = writer.sheets[location_name]
                
                # Header row styling
                for cell in worksheet[1]:
                    cell.font = Font(color='FFFFFF', bold=True)
                    cell.fill = header_fill
                    cell.alignment = center_align
                    cell.border = thin_border
                
                # Data cells
                for row in worksheet.iter_rows(min_row=2, max_row=worksheet.max_row, max_col=worksheet.max_column):
                    for cell in row:
                        cell.border = thin_border
                        cell.alignment = center_align
                
                # Adjust column widths
                worksheet.column_dimensions['A'].width = 25  # Tax details column
                for col in range(2, len(all_employees) + 2):
                    worksheet.column_dimensions[get_column_letter(col)].width = 18
                
                # Add location totals section
                last_row = len(tax_types) + 5
                total_tax = sum(emp['tax_details']['total_tax_deducted'] for emp in all_employees)
                worksheet.cell(row=last_row, column=1, value='LOCATION TAX TOTAL').font = Font(bold=True)
                worksheet.cell(row=last_row, column=2, value=total_tax)
                
                # Apply borders to totals section
                for row in worksheet.iter_rows(min_row=last_row, max_row=last_row, max_col=2):
                    for cell in row:
                        cell.border = thin_border
                        cell.alignment = center_align
                        cell.fill = total_fill
        
        return response
    
    @staticmethod
    def _export_csv(data, filename_base,totals_data=None):
        """Export data as CSV"""
        df = pd.DataFrame(data)

        if totals_data:
            totals_rows = []
            totals_rows.append({col: '' for col in df.columns})
            
            # Add totals
            totals_rows.append({
                'Total Employees': f"{totals_data['total_employees']}",
                'Total Gross Salary': totals_data['total_gross_salary'],
                'Total Bonuses': totals_data['total_bonuses'],
                'Total Tax Deductions': totals_data['total_tax_deductions'],
                'Total Deduction without Tax': totals_data['total_deductions_without_tax'],
                'Total Overtime': totals_data['total_overtime_amount'],
                'Total Overtime Hours': totals_data['total_overtime_hours'],
                'Total Net Payable Salary': totals_data['total_net_salary']
            })
            
            # Add deduction type totals
            for deduction_type, amount in totals_data['deduction_totals'].items():
                totals_rows.append({
                    'Deduction Type': deduction_type,
                    'Net Salary': amount
                })
            
            # Append totals to dataframe
            totals_df = pd.DataFrame(totals_rows)
            df = pd.concat([df, totals_df], ignore_index=True)
        
        # Create CSV response
        response = HttpResponse(content_type='text/csv')
        response['Content-Disposition'] = f'attachment; filename="{filename_base}.csv"'
        
        # Write CSV data
        df.to_csv(response, index=False)
        return response

    @staticmethod
    def _export_excel(data, filename_base, totals_data=None, location_wise_summary=False):

        export_settings = totals_data.get('export_settings', {}) if totals_data else {}
            
        exclude_fields = []
        if not export_settings.get('include_overtime', True):
            exclude_fields.extend(['Overtime Hours', 'Overtime Amount Dictionary'])
        else:
            exclude_fields.append('Overtime Amount Dictionary')
        
        if not export_settings.get('tax_calculation_enabled', True):
            exclude_fields.append('Tax Deduction Dictionary')
        else:
            exclude_fields.append('Tax Deduction Dictionary')

        df = pd.DataFrame(data)
        df = df.drop(columns=[c for c in exclude_fields if c in df.columns])
        
        response = HttpResponse(
            content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'
        )
        response['Content-Disposition'] = f'attachment; filename="{filename_base}.xlsx"'
        with pd.ExcelWriter(response, engine='openpyxl') as writer:
            from openpyxl.styles import PatternFill, Font, Alignment, Border, Side
            from openpyxl.utils import get_column_letter
            
            if location_wise_summary:
                # ===== SUMMARY SHEET =====
                df.to_excel(writer, sheet_name='Summary', index=False)
                worksheet = writer.sheets['Summary']
                
                header_fill = PatternFill(start_color='00B050', end_color='00B050', fill_type='solid')
                header_font = Font(color='FFFFFF', bold=True)
                
                for cell in worksheet[1]:
                    cell.fill = header_fill
                    cell.font = header_font
                
                if totals_data:
                    start_row = len(df) + 3
                    
                    worksheet[f'A{start_row}'] = 'SUMMARY TOTALS'
                    worksheet[f'A{start_row}'].font = Font(bold=True, size=12)
                    start_row += 1
                    
                    totals_data_rows = [
                        ('Total Employees:', totals_data['total_employees']),
                        ('Total Allowances', totals_data['total_allowances']),
                        ('Total Gross Salary:', totals_data['total_gross_salary']),
                        ('Total Deductions:', totals_data['total_deductions']),
                        ('Total Net Payable Salary:', totals_data['total_net_salary']),
                    ]

                    if export_settings.get('tax_calculation_enabled', True):
                        totals_data_rows.append(('Total Tax Deductions:', totals_data['total_tax_deductions']))
                    
                    if export_settings.get('include_overtime', True):
                        totals_data_rows.extend([
                            ('Total Overtime Hours:', PayrollRunViewSet.format_hours_minutes(totals_data['total_overtime_hours'])),
                            ('Total Overtime Amount:', totals_data['total_overtime_amount']),
                        ])
                    
                    for label, value in totals_data_rows:
                        worksheet[f'A{start_row}'] = label
                        worksheet[f'B{start_row}'] = value
                        worksheet[f'A{start_row}'].font = Font(bold=True)
                        worksheet[f'B{start_row}'].number_format = '#,##0'
                        start_row += 1
                    
                    if totals_data.get('deduction_totals'):
                        start_row += 1
                        worksheet[f'A{start_row}'] = 'DEDUCTION TYPE TOTALS'
                        worksheet[f'A{start_row}'].font = Font(bold=True, size=12)
                        start_row += 1
                        
                        for deduction_type, amount in totals_data['deduction_totals'].items():
                            worksheet[f'A{start_row}'] = f'{deduction_type}:'
                            worksheet[f'B{start_row}'] = float(amount)
                            worksheet[f'A{start_row}'].font = Font(bold=True)
                            worksheet[f'B{start_row}'].number_format = '#,##0'
                            start_row += 1
                    
                    # OVERALL LOCATION-WISE BREAKDOWN TABLE
                    start_row += 3
                    
                    # Build location breakdown from actual data
                    location_breakdown = {}
                    location_deduction_breakdown = {}
                    location_payment_breakdown = {}
                    
                    for row in data:
                        location = row.get('Location', 'Unknown')
                        if location not in location_breakdown:
                            location_breakdown[location] = {
                                'gross_salary': Decimal('0'),
                                'tax_deduction': Decimal('0'),
                                'total_deductions': Decimal('0'),
                            }
                            location_deduction_breakdown[location] = {}
                            location_payment_breakdown[location] = {}
                        
                        # Accumulate actual values from data
                        location_breakdown[location]['gross_salary'] += Decimal(str(row.get('Gross Salary', 0)))
                        tax_dict = row.get('Tax Deductions Dictionary',{})
                        tax_sum = Decimal('0.00')
                        for key,value in tax_dict.items():
                            tax_sum+=Decimal(value)
                        location_breakdown[location]['tax_deduction'] += tax_sum
                        location_breakdown[location]['total_deductions'] += Decimal(str(row.get('Total Deductions', 0)))
                    # Add detailed deductions from totals_data
                    if totals_data.get('location_wise_deductions'):
                        for location, deductions in totals_data['location_wise_deductions'].items():
                            if location in location_deduction_breakdown:
                                location_deduction_breakdown[location] = {k: Decimal(str(v)) for k, v in deductions.items()}
                    
                    # Build payment method breakdown by calculating net salary for each payment method
                    for location in location_breakdown.keys():
                        location_data = [row for row in data if row.get('Location', 'Unknown') == location]
                        payment_breakdown = {}
                        
                        for row in location_data:
                            payment_method = row.get('Payment Method', '')
                            bank_name = row.get('Bank Name', 'Unknown Bank')
                            
                            # Determine payment method key
                            if payment_method == 'CASH' or bank_name in ['Not Available', '-', '', 'Cash']:
                                key = 'Cash'
                            else:
                                key = bank_name
                            
                            # Calculate net salary for this employee: Gross - Total Deductions
                            gross = Decimal(str(row.get('Gross Salary', 0)))
                            deductions = Decimal(str(row.get('Total Deductions', 0)))
                            # tax_dict = row.get('Tax Deductions',{})
                            # tax_sum = Decimal('0.00')
                            # for key,value in tax_dict.items():
                            #     tax_sum+=Decimal(value)
                            # tax = tax_sum
                            net_calculated = max(0,gross - deductions)
                            
                            payment_breakdown[key] = payment_breakdown.get(key, Decimal('0')) + net_calculated
                        location_payment_breakdown[location] = payment_breakdown

                    # Get all unique deduction types
                    all_deduction_types = set()
                    for location_data in location_deduction_breakdown.values():
                        all_deduction_types.update(location_data.keys())
                    all_deduction_types = sorted(all_deduction_types)
                    
                    worksheet[f'A{start_row}'] = 'OVERALL LOCATION-WISE BREAKDOWN'
                    worksheet[f'A{start_row}'].font = Font(bold=True, size=14)
                    start_row += 2
                    
                    locations = list(location_breakdown.keys())
                    locations.append('Total')
                    
                    col_start = 2
                    worksheet[f'A{start_row}'] = 'Particulars'
                    worksheet[f'A{start_row}'].font = Font(bold=True)
                    worksheet[f'A{start_row}'].fill = PatternFill(start_color='E6E6E6', end_color='E6E6E6', fill_type='solid')
                    
                    for i, location in enumerate(locations):
                        col_letter = get_column_letter(col_start + i)
                        worksheet[f'{col_letter}{start_row}'] = location
                        worksheet[f'{col_letter}{start_row}'].font = Font(bold=True)
                        worksheet[f'{col_letter}{start_row}'].fill = PatternFill(start_color='E6E6E6', end_color='E6E6E6', fill_type='solid')
                        worksheet[f'{col_letter}{start_row}'].alignment = Alignment(horizontal='center')
                    
                    start_row += 1
                    
                    # Gross Salary row
                    worksheet[f'A{start_row}'] = 'Gross Salary'
                    worksheet[f'A{start_row}'].font = Font(bold=True)
                    
                    for i, location in enumerate(locations[:-1]):
                        col_letter = get_column_letter(col_start + i)
                        worksheet[f'{col_letter}{start_row}'] = float(location_breakdown[location]['gross_salary'])
                        worksheet[f'{col_letter}{start_row}'].number_format = '#,##0'
                    
                    # Total column formula for gross salary
                    total_col_letter = get_column_letter(col_start + len(locations) - 1)
                    total_formula = f'=SUM({get_column_letter(col_start)}{start_row}:{get_column_letter(col_start + len(locations) - 2)}{start_row})'
                    worksheet[f'{total_col_letter}{start_row}'] = total_formula
                    worksheet[f'{total_col_letter}{start_row}'].number_format = '#,##0'
                    worksheet[f'{total_col_letter}{start_row}'].font = Font(bold=True)
                    start_row += 2
                    
                    # Dynamic deduction rows
                    for deduction_type in all_deduction_types:
                        worksheet[f'A{start_row}'] = f'Less: {deduction_type}'
                        
                        for i, location in enumerate(locations[:-1]):
                            col_letter = get_column_letter(col_start + i)
                            value = location_deduction_breakdown[location].get(deduction_type, Decimal('0'))
                            worksheet[f'{col_letter}{start_row}'] = float(value)
                            worksheet[f'{col_letter}{start_row}'].number_format = '#,##0'
                        
                        # Total formula for this deduction
                        total_formula = f'=SUM({get_column_letter(col_start)}{start_row}:{get_column_letter(col_start + len(locations) - 2)}{start_row})'
                        worksheet[f'{total_col_letter}{start_row}'] = total_formula
                        worksheet[f'{total_col_letter}{start_row}'].number_format = '#,##0'
                        start_row += 1
                        
                    # Total Salary Payable - Calculate using Excel formulas
                    worksheet[f'A{start_row}'] = 'Total Salary Payable'
                    worksheet[f'A{start_row}'].font = Font(bold=True)                
                    
                    # Find the gross salary row
                    gross_row_num = start_row - len(all_deduction_types) - 2
                    for i, location in enumerate(locations[:-1]):
                        col_letter = get_column_letter(col_start + i)
                        # Formula: Gross - Sum of all deductions 
                        deduction_start_row = gross_row_num + 2
                        deduction_end_row = start_row - 1
                        formula = f'=MAX(0,{col_letter}{gross_row_num}-SUM({col_letter}{deduction_start_row}:{col_letter}{deduction_end_row}))'
                        worksheet[f'{col_letter}{start_row}'] = formula
                        worksheet[f'{col_letter}{start_row}'].number_format = '#,##0'
                        worksheet[f'{col_letter}{start_row}'].font = Font(bold=True)
                    
                    # Total formula for payable
                    total_formula = f'=SUM({get_column_letter(col_start)}{start_row}:{get_column_letter(col_start + len(locations) - 2)}{start_row})'
                    worksheet[f'{total_col_letter}{start_row}'] = total_formula
                    worksheet[f'{total_col_letter}{start_row}'].number_format = '#,##0'
                    worksheet[f'{total_col_letter}{start_row}'].font = Font(bold=True)
                    payable_row_num = start_row
                    start_row += 3
                    
                    # Salary Payment Section
                    worksheet[f'A{start_row}'] = 'Salary Payment'
                    worksheet[f'A{start_row}'].font = Font(bold=True, size=12)
                    start_row += 1
                    
                    # Get all unique payment methods
                    all_payment_methods = set()
                    for loc_data in location_payment_breakdown.values():
                        all_payment_methods.update(loc_data.keys())
                    
                    # Create rows for each payment method
                    payment_start_row = start_row
                    for payment_method in sorted(all_payment_methods):
                        worksheet[f'A{start_row}'] = payment_method
                        
                        for i, location in enumerate(locations[:-1]):
                            col_letter = get_column_letter(col_start + i)
                            amount = location_payment_breakdown[location].get(payment_method, Decimal('0'))
                            worksheet[f'{col_letter}{start_row}'] = float(amount)
                            worksheet[f'{col_letter}{start_row}'].number_format = '#,##0'
                        
                        # Total formula for this payment method
                        total_formula = f'=MAX(0,SUM({get_column_letter(col_start)}{start_row}:{get_column_letter(col_start + len(locations) - 2)}{start_row}))'
                        worksheet[f'{total_col_letter}{start_row}'] = total_formula
                        worksheet[f'{total_col_letter}{start_row}'].number_format = '#,##0'
                        start_row += 1
                    
                    # Grand Total - Sum of all payment methods
                    worksheet[f'A{start_row}'] = 'Grand Total'
                    worksheet[f'A{start_row}'].font = Font(bold=True)
                    
                    for i, location in enumerate(locations):
                        col_letter = get_column_letter(col_start + i)
                        # Formula: Sum of all payment methods for this location
                        if i < len(locations) - 1:  # Not the total column
                            formula = f'=MAX(0,SUM({col_letter}{payment_start_row}:{col_letter}{start_row-1}))'
                        else:  # Total column
                            formula = f'=MAX(0,SUM({col_letter}{payment_start_row}:{col_letter}{start_row-1}))'
                        worksheet[f'{col_letter}{start_row}'] = formula
                        worksheet[f'{col_letter}{start_row}'].number_format = '#,##0'
                        worksheet[f'{col_letter}{start_row}'].font = Font(bold=True)
                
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
                
                # ===== INDIVIDUAL LOCATION SHEETS =====
                location_groups = {}
                for row in data:
                    location = row.get('Location', 'Unknown')
                    if location not in location_groups:
                        location_groups[location] = []
                    location_groups[location].append(row)

                for location_name, location_data in location_groups.items():
                    if not location_data:
                        continue
                        
                    safe_sheet_name = location_name.replace('/', '_').replace('\\', '_')[:31]
                    location_df = pd.DataFrame(location_data)
                    location_df = location_df.drop(columns=[c for c in exclude_fields if c in df.columns])
                    location_df.to_excel(writer, sheet_name=safe_sheet_name, index=False)
                    
                    location_worksheet = writer.sheets[safe_sheet_name]
                    
                    for cell in location_worksheet[1]:
                        cell.fill = header_fill
                        cell.font = header_font
                    
                    tax_dict = row.get('Tax Deductions Dictionary', {})
                    tax_sum = Decimal('0.00')
                    for key,value in tax_dict.items():
                        tax_sum+=Decimal(value)
                    tax = tax_sum
                    overtime_dict = row.get('Overtime Amount Dictionary', {})
                    overtime_sum = Decimal('0.00')
                    for key,value in overtime_dict.items():
                        overtime_sum += Decimal(value)
                    # Calculate location totals using actual values
                    location_totals = {
                        'total_employees': len(location_data),
                        'total_allowances': sum(row.get('Total Allowances', 0) for row in location_data),
                        'total_gross_salary': sum(row.get('Gross Salary', 0) for row in location_data),
                        'total_deductions': sum(row.get('Total Deductions', 0) for row in location_data),
                        'total_tax_deductions': tax,
                        'total_overtime_hours': PayrollRunViewSet.format_hours_minutes(sum(row.get('Overtime Hours', 0) for row in location_data)),
                        'total_overtime_amount': overtime_sum,
                    }
                    
                    # Calculate net salary using formula approach
                    calculated_net_total = max(0,location_totals['total_gross_salary'] - location_totals['total_deductions'])
                    
                    # Payment method totals calculated from net salary
                    payment_method_totals = {}
                    for row in location_data:
                        payment_method = row.get('Payment Method', '')
                        bank_name = row.get('Bank Name', 'Unknown Bank')
                        
                        # Determine payment method key
                        if payment_method == 'CASH' or bank_name in ['Not Available', '-', '', 'Cash']:
                            key = 'Cash'
                        else:
                            key = bank_name
                        
                        # Calculate net for this employee
                        gross = row.get('Gross Salary', 0)
                        deductions = row.get('Total Deductions', 0)
                        net = max(0,gross - deductions)
                        
                        payment_method_totals[key] = payment_method_totals.get(key, 0) + net
                    
                    # Add location summary at bottom
                    start_row = len(location_data) + 3
                    
                    location_worksheet[f'A{start_row}'] = f'{location_name.upper()} SUMMARY'
                    location_worksheet[f'A{start_row}'].font = Font(bold=True, size=14)
                    start_row += 2
                    
                    summary_data = [
                        ('Gross Salary', location_totals['total_gross_salary']),
                    ]
                    
                    # Add deductions
                    location_deductions = totals_data.get('location_wise_deductions', {}).get(location_name, {})
                    if location_deductions:
                        for deduction_type, amount in location_deductions.items():
                            amount_float = float(amount) if hasattr(amount, '__float__') else amount
                            summary_data.append((f'Less: {deduction_type}', amount_float))
                    
                    summary_data.extend([
                        ('Total Salary Payable', calculated_net_total),  # Use calculated net
                        ('', ''),
                        ('Salary Payment Breakdown:', ''),
                    ])
                    
                    # Add payment methods
                    for payment_method, amount in payment_method_totals.items():
                        summary_data.append((payment_method, amount))
                    
                    # Grand total should match the payable amount
                    summary_data.append(('Grand Total', sum(payment_method_totals.values())))
                    
                    for label, value in summary_data:
                        if label == '':
                            start_row += 1
                            continue
                        location_worksheet[f'A{start_row}'] = label
                        if isinstance(value, (int, float, Decimal)) and value != 0:
                            value_float = float(value) if isinstance(value, Decimal) else value
                            location_worksheet[f'B{start_row}'] = value_float
                            location_worksheet[f'B{start_row}'].number_format = '#,##0.00'
                        
                        if 'Total' in label or 'Grand Total' in label or 'Breakdown' in label:
                            location_worksheet[f'A{start_row}'].font = Font(bold=True)
                            if isinstance(value, (int, float, Decimal)) and value != 0:
                                location_worksheet[f'B{start_row}'].font = Font(bold=True)
                        
                        start_row += 1
                    
                    # Auto-adjust column widths
                    for column in location_worksheet.columns:
                        max_length = 0
                        column_letter = column[0].column_letter
                        for cell in column:
                            try:
                                if len(str(cell.value)) > max_length:
                                    max_length = len(str(cell.value))
                            except:
                                pass
                        adjusted_width = min(max_length + 2, 50)
                        location_worksheet.column_dimensions[column_letter].width = adjusted_width
            
            else:
                # Original single sheet logic remains the same
                df.to_excel(writer, sheet_name='Payroll Data', index=False)
                workbook = writer.book
                worksheet = writer.sheets['Payroll Data']
                
                header_fill = PatternFill(start_color='00B050', end_color='00B050', fill_type='solid')
                header_font = Font(color='FFFFFF', bold=True)
                
                for cell in worksheet[1]:
                    cell.fill = header_fill
                    cell.font = header_font
                
                if totals_data:
                    start_row = len(df) + 3
                    
                    worksheet[f'A{start_row}'] = 'SUMMARY TOTALS'
                    worksheet[f'A{start_row}'].font = Font(bold=True, size=12)
                    start_row += 1
                    
                    totals_data_rows = [
                        ('Total Employees:', totals_data['total_employees']),
                        ('Total Allowances', totals_data['total_allowances']),
                        ('Total Gross Salary:', totals_data['total_gross_salary']),
                        ('Total Deductions:', totals_data['total_deductions']),
                        ('Total Net Payable Salary:', totals_data['total_net_salary']),
                    ]

                    if export_settings.get('tax_calculation_enabled', True):
                        totals_data_rows.append(('Total Tax Deductions:', totals_data['total_tax_deductions']))
                    
                    if export_settings.get('include_overtime', True):
                        totals_data_rows.extend([
                            ('Total Overtime Hours:', PayrollRunViewSet.format_hours_minutes(totals_data['total_overtime_hours'])),
                            ('Total Overtime Amount:', totals_data['total_overtime_amount']),
                        ])
                    
                    for label, value in totals_data_rows:
                        worksheet[f'A{start_row}'] = label
                        worksheet[f'B{start_row}'] = value
                        worksheet[f'A{start_row}'].font = Font(bold=True)
                        start_row += 1
                    
                    if totals_data.get('deduction_totals'):
                        start_row += 1
                        worksheet[f'A{start_row}'] = 'DEDUCTION TYPE TOTALS'
                        worksheet[f'A{start_row}'].font = Font(bold=True, size=12)
                        start_row += 1
                        
                        for deduction_type, amount in totals_data['deduction_totals'].items():
                            worksheet[f'A{start_row}'] = f'{deduction_type}:'
                            worksheet[f'B{start_row}'] = amount
                            worksheet[f'A{start_row}'].font = Font(bold=True)
                            start_row += 1
                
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
        
        return response


    @staticmethod
    def _export_pdf(data, filename_base, totals_data=None):
        import io
        from reportlab.lib import colors
        from reportlab.lib.pagesizes import letter, landscape, A4, A3,legal
        from reportlab.platypus import SimpleDocTemplate, Table, TableStyle, Paragraph, Spacer, PageBreak
        from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
        from reportlab.lib.units import inch
        from reportlab.lib.enums import TA_CENTER, TA_LEFT, TA_RIGHT
        import pandas as pd
        from django.utils import timezone
        from decimal import Decimal
        
        buffer = io.BytesIO()
        
        # Use A3 landscape for more space
        page_size = landscape(legal)
        
        doc = SimpleDocTemplate(
            buffer, 
            pagesize=page_size, 
            rightMargin=2,
            leftMargin=2, 
            topMargin=10, 
            bottomMargin=10
        )
        
        elements = []
        styles = getSampleStyleSheet()
        
        title_style = ParagraphStyle(
            'CustomTitle',
            parent=styles['Heading1'],
            fontSize=16,
            spaceAfter=0,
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

        # Company logo and header
        company = Company.objects.get(name=totals_data['company'])
        if company.logo and os.path.exists(company.logo.path):
            logo = Image(company.logo.path, width=150, height=150)
            logo.hAlign = 'LEFT'
        else:
            logo = Spacer(1, 60)

        # Title and metadata
        title = Paragraph(f"{totals_data['company'].upper()}", title_style)
        sub_heading = Paragraph(f"Payroll Export Report - {str(totals_data['payroll_name'])}", subtitle_style)
        info = Paragraph(f"Generated on: {timezone.now().strftime('%Y-%m-%d %H:%M:%S')}", subtitle_style)

        header_table = Table(
            [[logo, title, '']],
            colWidths=[90, doc.width - 180, 90] 
        )

        header_table.setStyle(TableStyle([
            ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
            ('ALIGN', (1, 0), (1, 0), 'CENTER'),
            ('LEFTPADDING', (0, 0), (-1, -1), 0),
            ('RIGHTPADDING', (0, 0), (-1, -1), 0),
            ('TOPPADDING', (0, 0), (-1, -1), 0),
            ('BOTTOMPADDING', (0, 0), (-1, -1), 0),
        ]))
        elements.append(header_table)
        elements.append(Spacer(1, 5))
        elements.append(sub_heading)
        elements.append(info)
        elements.append(Spacer(1, 15))
        
<<<<<<< HEAD
        # Employee Details Section with improved layout
=======
        total_records = len(data)
        export_date = timezone.now().strftime('%Y-%m-%d %H:%M:%S')
        
        metadata_text = f"""
        <b>Export Summary</b><br/>
        <b>Total Records:</b> {total_records}<br/>
        <b>Export Date:</b> {export_date}<br/>
        """
        
        metadata = Paragraph(metadata_text, styles['Normal'])
        elements.append(metadata)
        elements.append(Spacer(1, 15))
        
        # Calculate available width
        available_width = page_size[0] - 20  # Account for margins
        
        # Section 1: Summary Totals
        if totals_data:
            section_title = Paragraph("Summary Totals", section_header_style)
            elements.append(section_title)
            elements.append(Spacer(1, 8))

            export_settings = totals_data.get('export_settings', {}) if totals_data else {}
            
            summary_totals_data = [
                ['Particulars', 'Amount'],
                ['Total Employees', str(totals_data['total_employees'])],
                ['Total Gross Salary', f"{totals_data['total_gross_salary']:,.0f}"],
                ['Total Deductions', f"{totals_data['total_deductions']:,.0f}"],
                ['Total Net Salary', f"{totals_data['total_net_salary']:,.0f}"],
            ]

            if export_settings.get('tax_calculation_enabled', True):
                summary_totals_data.append(['Total Tax Deductions', f"{totals_data['total_tax_deductions']:,.0f}"])
            
            if export_settings.get('include_overtime', True):
                summary_totals_data.extend([
                    ['Total Overtime Hours', f"{PayrollRunViewSet.format_hours_minutes(totals_data['total_overtime_hours'])}"],
                    ['Total Overtime Amount', f"{totals_data['total_overtime_amount']:,.0f}"],
                ])
            
            # Fixed column widths for summary
            summary_col_widths = [available_width * 0.6, available_width * 0.4]
            
            summary_table = Table(summary_totals_data, colWidths=summary_col_widths)
            summary_table.setStyle(TableStyle([
                ('BACKGROUND', (0, 0), (-1, 0), colors.green),
                ('TEXTCOLOR', (0, 0), (-1, 0), colors.white),
                ('FONTNAME', (0, 0), (-1, 0), 'Helvetica-Bold'),
                ('FONTSIZE', (0, 0), (-1, 0), 10),
                ('ALIGN', (0, 0), (-1, 0), 'CENTER'),
                ('FONTNAME', (0, 1), (-1, -1), 'Helvetica'),
                ('FONTSIZE', (0, 1), (-1, -1), 8),  # Smaller font for data
                ('ALIGN', (0, 1), (0, -1), 'LEFT'),
                ('ALIGN', (1, 1), (1, -1), 'RIGHT'),
                ('GRID', (0, 0), (-1, -1), 0.5, colors.black),
                ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
                ('TOPPADDING', (0, 0), (-1, -1), 4),  # Reduced padding
                ('BOTTOMPADDING', (0, 0), (-1, -1), 4),
                ('LEFTPADDING', (0, 0), (-1, -1), 4),
                ('RIGHTPADDING', (0, 0), (-1, -1), 4),
            ]))
            elements.append(summary_table)
            elements.append(Spacer(1, 15))
            
            # Deduction totals in a more compact format
            if totals_data.get('deduction_totals'):
                deduction_title = Paragraph("Deduction Breakdown", section_header_style)
                elements.append(deduction_title)
                
                # Split deductions into multiple columns if too many
                deduction_items = list(totals_data['deduction_totals'].items())
                
                # Create a 2-column layout for deductions
                deduction_data = [['Deduction Type', 'Amount', 'Deduction Type', 'Amount']]
                
                for i in range(0, len(deduction_items), 2):
                    row = []
                    # First deduction
                    if i < len(deduction_items):
                        deduction_type, amount = deduction_items[i]
                        row.extend([deduction_type, 
                                f"{float(amount):,.0f}"])
                    else:
                        row.extend(['', ''])
                    
                    # Second deduction
                    if i + 1 < len(deduction_items):
                        deduction_type, amount = deduction_items[i + 1]
                        row.extend([deduction_type, 
                                f"{float(amount):,.0f}"])
                    else:
                        row.extend(['', ''])
                    
                    deduction_data.append(row)
                
                deduction_col_widths = [
                    available_width * 0.3,   # First deduction type
                    available_width * 0.2,   # First amount
                    available_width * 0.3,   # Second deduction type
                    available_width * 0.2    # Second amount
                ]
                
                deduction_table = Table(deduction_data, colWidths=deduction_col_widths)
                deduction_table.setStyle(TableStyle([
                    ('BACKGROUND', (0, 0), (-1, 0), colors.green),
                    ('TEXTCOLOR', (0, 0), (-1, 0), colors.white),
                    ('FONTNAME', (0, 0), (-1, 0), 'Helvetica-Bold'),
                    ('FONTSIZE', (0, 0), (-1, 0), 9),
                    ('ALIGN', (0, 0), (-1, 0), 'CENTER'),
                    ('FONTNAME', (0, 1), (-1, -1), 'Helvetica'),
                    ('FONTSIZE', (0, 1), (-1, -1), 7),  # Very small font for deductions
                    ('ALIGN', (0, 1), (0, -1), 'LEFT'),
                    ('ALIGN', (1, 1), (1, -1), 'RIGHT'),
                    ('ALIGN', (2, 1), (2, -1), 'LEFT'),
                    ('ALIGN', (3, 1), (3, -1), 'RIGHT'),
                    ('GRID', (0, 0), (-1, -1), 0.5, colors.black),
                    ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
                    ('TOPPADDING', (0, 0), (-1, -1), 3),
                    ('BOTTOMPADDING', (0, 0), (-1, -1), 3),
                    ('LEFTPADDING', (0, 0), (-1, -1), 3),
                    ('RIGHTPADDING', (0, 0), (-1, -1), 3),
                ]))
                elements.append(deduction_table)
                elements.append(PageBreak())
        
        # Employee Details Section with better column management
>>>>>>> 1cf970dd1b9a4df9f3cf4e97736e95402e35f6ab
        if data:
            df = pd.DataFrame(data)
            # Calculate available width more accurately - use almost full page width
            available_width = page_size[0] - 4  # Account for minimal left/right margins
            
            # Define column structure with better organization
            general_info_cols = ['S/N', 'EMP.ID', 'Name', 'Designation', 'J.Date']
            gross_salary = ['Gross Salary']  # Independent column
            attendance_cols = ['Work Days', 'Absent', 'Holidays', 'Late']
            leave_cols = ['CL', 'AL', 'SL']
            benefit_cols = ['Benefits']
            gross_pay_cols = ['Gross Pay']
            absent_deduction_cols = ['Absent', 'Late']
            total_income_cols = ['Total Income']
            other_deduction_cols = ['Adv', 'Loan', 'Food', 'AIT', 'Adjust', 'Total']
            final_cols = ['Net Wages', 'Remarks']
            
            # Create header rows
            header_row_1 = (
                ['General Information'] * len(general_info_cols) +
                [''] * len(gross_salary) +  # Independent column - no group header
                ['Attendance'] * len(attendance_cols) +
                ['Leave'] * len(leave_cols) +
                [''] * len(benefit_cols) +
                [''] * len(gross_pay_cols) +
                ['Deductions'] * len(absent_deduction_cols) +
                [''] * len(total_income_cols) +
                ['Other Deductions'] * len(other_deduction_cols) +
                [''] * len(final_cols)
            )
            
            header_row_2 = (
                general_info_cols +
                gross_salary +
                attendance_cols +
                leave_cols +
                benefit_cols +
                gross_pay_cols +
                absent_deduction_cols +
                total_income_cols +
                other_deduction_cols +
                final_cols
            )
            
            # Calculate optimal column widths
            total_cols = len(header_row_2)
            
            # Define minimum and preferred widths for different column types
            width_config = {
                'S/N': {'min': 20, 'pref': 25},
                'EMP.ID': {'min': 35, 'pref': 45},
                'Name': {'min': 60, 'pref': 80},
                'Designation': {'min': 50, 'pref': 70},
                'J.Date': {'min': 30, 'pref': 40},
                'Gross Salary': {'min': 35, 'pref': 45},  # Added width config for Gross Salary
                'Work Days': {'min': 30, 'pref': 35},
                'Absent': {'min': 22, 'pref': 27},
                'Holidays': {'min': 25, 'pref': 30},
                'Late': {'min': 22, 'pref': 27},
                'CL': {'min': 18, 'pref': 22},
                'AL': {'min': 18, 'pref': 22},
                'SL': {'min': 18, 'pref': 22},
                'Benefits': {'min': 30, 'pref': 40},
                'Gross Pay': {'min': 35, 'pref': 45},
                'Absent': {'min': 25, 'pref': 32},
                'Late': {'min': 25, 'pref': 32},
                'Total Income': {'min': 35, 'pref': 45},
                'Adv': {'min': 22, 'pref': 28},
                'Loan': {'min': 22, 'pref': 28},
                'Food': {'min': 22, 'pref': 28},
                'AIT': {'min': 22, 'pref': 28},
                'Adjust': {'min': 22, 'pref': 28},
                'Total': {'min': 30, 'pref': 35},
                'Net Wages': {'min': 35, 'pref': 45},
                'Remarks': {'min': 30, 'pref': 50}
            }
            
            # Calculate column widths
            col_widths = []
            total_min_width = 0
            total_pref_width = 0
            
            for col in header_row_2:
                config = width_config.get(col, {'min': 20, 'pref': 25})
                col_widths.append(config)
                total_min_width += config['min']
                total_pref_width += config['pref']
            
            # Determine if we can use preferred widths or need to scale down
            if total_pref_width <= available_width:
                # Use preferred widths
                final_widths = [config['pref'] for config in col_widths]
            elif total_min_width <= available_width:
                # Scale between min and preferred based on available space
                scale_factor = (available_width - total_min_width) / (total_pref_width - total_min_width)
                final_widths = [
                    config['min'] + (config['pref'] - config['min']) * scale_factor 
                    for config in col_widths
                ]
            else:
                # Use minimum widths and scale proportionally
                scale_factor = available_width / total_min_width
                final_widths = [config['min'] * scale_factor for config in col_widths]
            
            # Ensure final widths use the full available width
            current_total = sum(final_widths)
            if current_total < available_width:
                # Distribute extra space proportionally
                extra_space = available_width - current_total
                final_widths = [w + (w / current_total) * extra_space for w in final_widths]
            
            # Prepare table data
            table_data = [header_row_1, header_row_2]
            
            for idx, record_data in enumerate(data, 1):
                employee_id = str(record_data.get('Employee ID', ''))

                employee_name_style = ParagraphStyle(
                    'EmployeeNameStyle',
                    fontSize=6,         # Match your table font size
                    leading=7,          # Slightly larger than font size for line spacing
                    fontName='Helvetica',
                    alignment=TA_LEFT,  # Keep left-aligned
                    wordWrap='CJK'      # Enables wrapping for long words
                )

                # Inside loop:
                employee_text = str(record_data.get('Employee Name', ''))
                employee = Paragraph(employee_text, employee_name_style) 

                designation_style = ParagraphStyle(
                    'DesignationWrap',
                    fontSize=6,         # Match your table font size
                    leading=7,          # Slightly larger than font size for line spacing
                    fontName='Helvetica',
                    alignment=TA_LEFT,  # Keep left-aligned
                    wordWrap='CJK'      # Enables wrapping for long words
                )

                # Inside loop:
                designation_text = str(record_data.get('Designation', ''))
                designation = Paragraph(designation_text, designation_style) 

                joining_date = str(record_data.get('Joining Date', ''))[:10]  # Date format
                
                # Add Gross Salary data
                gross_salary_value = f"{record_data.get('Gross Salary', 0):,.0f}"

                working_days = str(record_data.get('Working Days', 0))
                absent_days = str(record_data.get('Absent', 0))
                holidays = str(record_data.get('Holidays', 0))
                late_days = str(record_data.get('Late Days', 0))

                cl_days = str(record_data.get('CL', 0))
                al_days = str(record_data.get('AL', 0))
                sl_days = str(record_data.get('SL', 0))

                benefits = f"{record_data.get('Other Benefits', 0):,.0f}"
                gross_pay = f"{record_data.get('Gross Pay', 0):,.0f}"

                absent_deduction = f"{record_data.get('Absent Deduction', 0):,.0f}"
                late_deduction = f"{record_data.get('Late Deduction', 0):,.0f}"

                total_income = f"{record_data.get('Total Income', 0):,.0f}"

                adv = f"{record_data.get('Adv', 0):,.0f}"
                loan = f"{record_data.get('Loan', 0):,.0f}"
                food = f"{record_data.get('Food', 0):,.0f}"
                ait = f"{record_data.get('AIT', 0)}"
                adjust = f"{record_data.get('Adjust', 0)}"
                total_deduction = f"{record_data.get('Total', 0)}"

                net_wages = f"{record_data.get('Net Wages', 0):,.0f}"
                remarks = str(record_data.get('Remarks', ''))  # Show full remarks

                row_data = [
                    str(idx), employee_id, employee, designation, joining_date,
                    gross_salary_value,  # Added gross salary data
                    working_days, absent_days, holidays, late_days,
                    cl_days, al_days, sl_days,
                    benefits, gross_pay,
                    absent_deduction, late_deduction,
                    total_income,
                    adv, loan, food, ait, adjust, total_deduction,
                    net_wages, remarks
                ]
                table_data.append(row_data)
            
            # Calculate totals for specified columns
            totals = {
                'gross_salary': 0,
                'benefits': 0,
                'gross_pay': 0,
                'absent_deduction': 0,
                'late_deduction': 0,
                'total_income': 0,
                'adv': 0,
                'loan': 0,
                'food': 0,
                'ait': 0,
                'adjust': 0,
                'total_deduction': 0,
                'net_wages': 0
            }
            
            # Sum up all the values
            for record_data in data:
                totals['gross_salary'] += record_data.get('Gross Salary', 0)
                totals['benefits'] += record_data.get('Other Benefits', 0)
                totals['gross_pay'] += record_data.get('Gross Pay', 0)
                totals['absent_deduction'] += record_data.get('Absent Deduction', 0)
                totals['late_deduction'] += record_data.get('Late Deduction', 0)
                totals['total_income'] += record_data.get('Total Income', 0)
                totals['adv'] += record_data.get('Adv', 0)
                totals['loan'] += record_data.get('Loan', 0)
                totals['food'] += record_data.get('Food', 0)
                totals['ait'] += record_data.get('AIT', 0)
                totals['adjust'] += record_data.get('Adjust', 0)
                totals['total_deduction'] += record_data.get('Total', 0)
                totals['net_wages'] += record_data.get('Net Wages', 0)
            
            # Create total row
            total_row = [
                'TOTAL',  # S/N column
                '',       # EMP.ID
                '',       # Name
                '',       # Designation
                '',       # J.Date
                f"{totals['gross_salary']:,.0f}",     # Gross Salary
                '',       # Work Days
                '',       # Absent
                '',       # Holidays
                '',       # Late
                '',       # CL
                '',       # AL
                '',       # SL
                f"{totals['benefits']:,.0f}",         # Benefits
                f"{totals['gross_pay']:,.0f}",        # Gross Pay
                f"{totals['absent_deduction']:,.0f}", # Absent Deduction
                f"{totals['late_deduction']:,.0f}",   # Late Deduction
                f"{totals['total_income']:,.0f}",     # Total Income
                f"{totals['adv']:,.0f}",              # Adv
                f"{totals['loan']:,.0f}",             # Loan
                f"{totals['food']:,.0f}",             # Food
                f"{totals['ait']:,.0f}",              # AIT
                f"{totals['adjust']:,.0f}",           # Adjust
                f"{totals['total_deduction']:,.0f}",  # Total
                f"{totals['net_wages']:,.0f}",        # Net Wages
                ''        # Remarks
            ]
            
            # Add the total row to table data
            table_data.append(total_row)
            
            # Create the main table
            main_table = Table(table_data, colWidths=final_widths, repeatRows=2)
            
            # Style the table
            table_style = [
                # Header row 1 (group headers)
                ('BACKGROUND', (0, 0), (-1, 0), colors.darkgreen),
                ('TEXTCOLOR', (0, 0), (-1, 0), colors.white),
                ('FONTNAME', (0, 0), (-1, 0), 'Helvetica-Bold'),
                ('FONTSIZE', (0, 0), (-1, 0), 8),
                ('ALIGN', (0, 0), (-1, 0), 'CENTER'),
                
                # Header row 2 (column headers)
                ('BACKGROUND', (0, 1), (-1, 1), colors.lightgreen),
                ('TEXTCOLOR', (0, 1), (-1, 1), colors.black),
                ('FONTNAME', (0, 1), (-1, 1), 'Helvetica-Bold'),
                ('FONTSIZE', (0, 1), (-1, 1), 7),
                ('ALIGN', (0, 1), (-1, 1), 'CENTER'),
                
                # Data rows
                ('FONTNAME', (0, 2), (-1, -2), 'Helvetica'),  # Exclude total row
                ('FONTSIZE', (0, 2), (-1, -2), 6),            # Exclude total row
                ('ALIGN', (0, 2), (4, -2), 'LEFT'),           # General info columns left-aligned (exclude total)
                ('ALIGN', (5, 2), (-1, -2), 'CENTER'),        # All other columns center-aligned (exclude total)
                
                # Total row styling
                ('BACKGROUND', (0, -1), (-1, -1), colors.lightblue),
                ('TEXTCOLOR', (0, -1), (-1, -1), colors.black),
                ('FONTNAME', (0, -1), (-1, -1), 'Helvetica-Bold'),
                ('FONTSIZE', (0, -1), (-1, -1), 7),
                ('ALIGN', (0, -1), (-1, -1), 'CENTER'),
                
                # Grid lines
                ('GRID', (0, 0), (-1, -1), 0.25, colors.black),
                
                # Padding - optimized for full width usage
                ('TOPPADDING', (0, 0), (-1, -1), 2),
                ('BOTTOMPADDING', (0, 0), (-1, -1), 2),
                ('LEFTPADDING', (0, 0), (-1, -1), 2),
                ('RIGHTPADDING', (0, 0), (-1, -1), 2),
                
                ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
            ]
            
            # Add group header spans - FIXED LOGIC
            col_idx = 0
            
            # General Information span
            if len(general_info_cols) > 1:
                table_style.append(('SPAN', (col_idx, 0), (col_idx + len(general_info_cols) - 1, 0)))
            col_idx += len(general_info_cols)
            
            # Skip Gross Salary (independent column - no spanning)
            col_idx += len(gross_salary)
            
            # Attendance span
            if len(attendance_cols) > 1:
                table_style.append(('SPAN', (col_idx, 0), (col_idx + len(attendance_cols) - 1, 0)))
            col_idx += len(attendance_cols)
            
            # Leave span
            if len(leave_cols) > 1:
                table_style.append(('SPAN', (col_idx, 0), (col_idx + len(leave_cols) - 1, 0)))
            col_idx += len(leave_cols)
            
            # Skip Benefits and Gross Pay (independent columns)
            col_idx += len(benefit_cols) + len(gross_pay_cols)
            
            # Deductions span
            if len(absent_deduction_cols) > 1:
                table_style.append(('SPAN', (col_idx, 0), (col_idx + len(absent_deduction_cols) - 1, 0)))
            col_idx += len(absent_deduction_cols)
            
            # Skip Total Income (independent column)
            col_idx += len(total_income_cols)
            
            # Other Deductions span
            if len(other_deduction_cols) > 1:
                table_style.append(('SPAN', (col_idx, 0), (col_idx + len(other_deduction_cols) - 1, 0)))
            
            # Add alternating row colors for data rows only (exclude headers and total)
            for i in range(2, len(table_data) - 1):  # Exclude total row from alternating colors
                if i % 2 == 0:
                    table_style.append(('BACKGROUND', (0, i), (-1, i), colors.Color(0.98, 0.98, 0.98)))
            
            main_table.setStyle(TableStyle(table_style))
            elements.append(main_table)
            
            # Add signatory information
            elements.append(Spacer(1, 20))
            
            # Get signatory layers
        try:
            company_obj = Company.objects.get(name=totals_data['company'])
            signatory_layers = PayrollSignatoryLayer.objects.filter(
                company=company_obj
            ).order_by('signatory_layer')
            
            if signatory_layers.exists():
                signatory_title = Paragraph(
                    "Authorized Signatories",
                    ParagraphStyle(
                        'SignatoryTitle',
                        parent=styles['Heading2'],
                        fontSize=12,
                        spaceAfter=10,
                        alignment=TA_CENTER,
                        textColor=colors.black,
                        fontName='Helvetica-Bold'
                    )
                )
                elements.append(signatory_title)
                
                # Collect all signatories
                signatory_names = []
                for layer in signatory_layers:
                    for sig in layer.signatory.all():
                        signatory_names.append(sig.employee_full_name())
                
                # Arrange in rows (2 per row)
                row_size = 2
                table_data = []
                
                # Create table with underlines and names in separate rows
                for i in range(0, len(signatory_names), row_size):
                    row_names = signatory_names[i:i+row_size]
                    
                    # Create underline row
                    underline_row = []
                    name_row = []
                    
                    for name in row_names:
                        # Create underline that matches name length
                        underline = "_" * max(len(name), 15)  # Minimum 15 characters
                        
                        underline_cell = Paragraph(
                            underline,
                            ParagraphStyle(
                                'SignLine',
                                fontSize=10,
                                alignment=TA_CENTER,
                                fontName='Helvetica',
                                spaceAfter=2,  # Minimal space after underline
                                spaceBefore=0
                            )
                        )
                        
                        name_cell = Paragraph(
                            name,
                            ParagraphStyle(
                                'SignName',
                                fontSize=10,
                                alignment=TA_CENTER,
                                fontName='Helvetica',
                                spaceAfter=0,
                                spaceBefore=0
                            )
                        )
                        
                        underline_row.append(underline_cell)
                        name_row.append(name_cell)
                    
                    # Fill remaining cells if row is incomplete
                    while len(underline_row) < row_size:
                        underline_row.append("")
                        name_row.append("")
                    
                    # Add both rows to table data
                    table_data.append(underline_row)
                    table_data.append(name_row)
                
                # Calculate dynamic column widths based on content
                # Set a reasonable width per signature (adjust as needed)
                signature_width = 120  # Points (about 1.7 inches per signature)
                total_signatures_width = signature_width * row_size
                
                # If total width exceeds document width, adjust proportionally
                if total_signatures_width > doc.width:
                    signature_width = doc.width / row_size
                
                col_widths = [signature_width] * row_size
                
                # Create table with tighter spacing
                signatory_table = Table(table_data, colWidths=col_widths)
                signatory_table.setStyle(TableStyle([
                    ('ALIGN', (0, 0), (-1, -1), 'CENTER'),
                    ('VALIGN', (0, 0), (-1, -1), 'BOTTOM'),  # Align to bottom for underlines
                    ('BOTTOMPADDING', (0, 0), (-1, -1), 0),  # No bottom padding
                    ('TOPPADDING', (0, 0), (-1, -1), 0),     # No top padding
                    ('LEFTPADDING', (0, 0), (-1, -1), 5),    # Minimal left padding
                    ('RIGHTPADDING', (0, 0), (-1, -1), 5),   # Minimal right padding
                    ('SPACINGAFTER', (0, 0), (-1, -1), 0),   # No spacing after
                ]))
                
                elements.append(signatory_table)
                
        except Exception as e:
            print(f"Error adding signatory information: {e}")

        
        # Footer
        elements.append(Spacer(1, 20))
        footer_text = f"""
        <i>Report generated on {timezone.now().strftime('%Y-%m-%d %H:%M:%S')}. 
        This document contains confidential payroll information.</i>
        """
        footer = Paragraph(footer_text, ParagraphStyle(
            'Footer',
            parent=styles['Normal'],
            fontSize=6,
            alignment=TA_CENTER,
            textColor=colors.Color(0.5, 0.5, 0.5)
        ))
        elements.append(footer)
        
        # Build PDF
        try:
            doc.build(elements)
        except Exception as e:
            print(f"PDF build failed: {e}")
            import traceback
            traceback.print_exc()
            return None
        
        # Create response
        buffer.seek(0)
        response = HttpResponse(buffer.getvalue(), content_type='application/pdf')
        response['Content-Disposition'] = f'attachment; filename="{filename_base}.pdf"'
        response['Access-Control-Expose-Headers'] = 'Content-Disposition'
        
        return response

    @action(detail=False, methods=['get'])
    def compare_payroll_runs(self, request):
        """
        Compare payroll runs and provide comprehensive insights on changes, joinings, terminations, and trends
        """
        
        def sum_json_field(json_field):
            """Helper function to sum values from JSON field"""
            if not json_field:
                return Decimal('0.00')
            total = Decimal('0.00')
            for key, value in json_field.items():
                try:
                    total += Decimal(str(value))
                except (ValueError, TypeError):
                    continue
            return total
        
        try:
            # Get query parameters
            base_payroll_run_id = request.query_params.get('base_payroll_run')
            comparison_run_ids = request.query_params.get('comparison_runs', '').split(',') if request.query_params.get('comparison_runs') else []
            company_id = request.query_params.get('company')
            include_terminated = request.query_params.get('include_terminated', 'true').lower() == 'true'
            include_location_analysis = request.query_params.get('include_location_analysis', 'true').lower() == 'true'
            include_department_analysis = request.query_params.get('include_department_analysis', 'true').lower() == 'true'
            export_format = request.query_params.get('export_format', '').lower()
            analysis_type = request.query_params.get('analysis_type', 'comprehensive').lower()
            system_generated = request.query_params.get('system_generated', False)
            
            # Validate required parameters
            if not base_payroll_run_id:
                return Response(
                    {"error": "base_payroll_run parameter is required"},
                    status=status.HTTP_400_BAD_REQUEST
                )
            
            if not comparison_run_ids or not comparison_run_ids[0]:
                return Response(
                    {"error": "comparison_runs parameter is required"},
                    status=status.HTTP_400_BAD_REQUEST
                )
            
            # Get user's accessible companies and locations
            companies, user_locations = PrivateUserData._get_user_company_and_location(request)
            
            # Get and validate base payroll run
            try:
                base_run = PayrollRun.objects.select_related('company', 'pay_period').get(id=base_payroll_run_id)
                if base_run.company not in companies:
                    return Response(
                        {"error": "You don't have access to the base payroll run's company"},
                        status=status.HTTP_403_FORBIDDEN
                    )
            except PayrollRun.DoesNotExist:
                return Response(
                    {"error": "Base payroll run not found"},
                    status=status.HTTP_404_NOT_FOUND
                )
            
            # Get and validate comparison payroll runs
            try:
                comparison_run_ids = [int(rid) for rid in comparison_run_ids if rid.strip()]
                comparison_runs = PayrollRun.objects.select_related('company', 'pay_period').filter(
                    id__in=comparison_run_ids
                )
                
                for run in comparison_runs:
                    if run.company not in companies:
                        return Response(
                            {"error": f"You don't have access to payroll run: {run.run_name}"},
                            status=status.HTTP_403_FORBIDDEN
                        )
                
                if len(comparison_runs) != len(comparison_run_ids):
                    return Response(
                        {"error": "Some comparison payroll runs were not found"},
                        status=status.HTTP_404_NOT_FOUND
                    )
                    
            except (ValueError, PayrollRun.DoesNotExist):
                return Response(
                    {"error": "Invalid comparison payroll run IDs"},
                    status=status.HTTP_400_BAD_REQUEST
                )
            
            company = base_run.company
            
            # Get export settings
            payroll_settings = PayrollSettings.objects.filter(company=company).first()
            export_settings = {
                'include_overtime': base_run.include_overtime,
                'include_bonuses': base_run.include_bonuses,
                'include_loans': base_run.include_loans,
                'include_advances': base_run.include_advances,
                'tax_calculation_enabled': payroll_settings.tax_calculation_enabled if payroll_settings else True
            }
            
            # Get payroll records for all runs
            all_run_ids = [base_run.id] + comparison_run_ids
            
            if system_generated:
                    payroll_records = PayrollRecordSystemGenerated.objects.filter(
                    payroll_run_id__in=all_run_ids
                ).select_related(
                    'employee',
                    'employee__employee_company',
                    'employee__employee_working_location',
                    'employee__employee_department',
                    'employee__employee_designation',
                    'payroll_run',
                    'payroll_run__pay_period'
                ).prefetch_related(
                    'line_items_system_generated'
                )
            else:
                payroll_records = PayrollRecord.objects.filter(
                    payroll_run_id__in=all_run_ids
                ).select_related(
                    'employee',
                    'employee__employee_company',
                    'employee__employee_working_location',
                    'employee__employee_department',
                    'employee__employee_designation',
                    'payroll_run',
                    'payroll_run__pay_period'
                ).prefetch_related(
                    'line_items'
                )
            
            if not payroll_records.exists():
                return Response(
                    {"error": "No payroll records found for the specified runs"},
                    status=status.HTTP_404_NOT_FOUND
                )
            
            # Organize data by payroll run
            run_data = {}
            for record in payroll_records:
                run_id = record.payroll_run.id
                if run_id not in run_data:
                    run_data[run_id] = {
                        'run_info': record.payroll_run,
                        'employees': {},
                        'totals': {
                            'total_employees': 0,
                            'total_gross_salary': Decimal('0.00'),
                            'total_net_salary': Decimal('0.00'),
                            'total_deductions': Decimal('0.00'),
                            'total_tax_deductions': Decimal('0.00'),
                            'total_allowances': Decimal('0.00'),
                            'total_bonuses': Decimal('0.00'),
                            'total_overtime': Decimal('0.00')
                        }
                    }
                
                # Store employee data with proper JSON field handling
                emp_id = record.employee.employee_id
                run_data[run_id]['employees'][emp_id] = {
                    'record': record,
                    'employee_info': {
                        'id': record.employee.employee_id,
                        'name': f"{record.employee.employee_first_name or ''} {record.employee.employee_last_name or ''}".strip(),
                        'department': record.employee.employee_department.name if record.employee.employee_department else '',
                        'designation': record.employee.employee_designation.title if record.employee.employee_designation else '',
                        'location': record.employee.employee_working_location.name if record.employee.employee_working_location else ''
                    },
                    'salary_data': {
                        'gross_salary': record.gross_salary or Decimal('0.00'),
                        'net_salary': record.net_salary or Decimal('0.00'),
                        'base_salary': record.base_salary or Decimal('0.00'),
                        'total_deductions': record.total_deductions or Decimal('0.00'),
                        'tax_deductions': sum_json_field(record.tax_deductions),
                        'total_allowances': sum_json_field(record.allowances),
                        'total_bonuses': sum_json_field(record.bonuses),
                        'total_overtime': sum_json_field(record.overtime)
                    }
                }
                
                # Update run totals with proper JSON field summing
                totals = run_data[run_id]['totals']
                totals['total_employees'] += 1
                totals['total_gross_salary'] += record.gross_salary or Decimal('0.00')
                totals['total_net_salary'] += record.net_salary or Decimal('0.00')
                totals['total_deductions'] += record.total_deductions or Decimal('0.00')
                totals['total_allowances'] += sum_json_field(record.allowances)
                totals['total_tax_deductions'] += sum_json_field(record.tax_deductions)
                totals['total_bonuses'] += sum_json_field(record.bonuses)
                totals['total_overtime'] += sum_json_field(record.overtime)
            
            # Base run data
            base_run_data = run_data[base_run.id]
            base_employees = set(base_run_data['employees'].keys())
            
            # ===== OVERVIEW COMPARISON =====
            overview_comparison = {
                'base_run_info': {
                    'id': base_run.id,
                    'name': base_run.run_name,
                    'pay_period': base_run.pay_period.period_name if base_run.pay_period else '',
                    'status': base_run.status,
                    'totals': {k: float(v) if isinstance(v, Decimal) else v for k, v in base_run_data['totals'].items()}
                },
                'comparison_runs_info': [],
                'summary_changes': {
                    'average_employee_count_change': 0,
                    'average_gross_salary_change': 0.00,
                    'average_net_salary_change': 0.00,
                    'total_cost_change': 0.00,
                    'employee_turnover_rate': 0.00
                }
            }
            
            # Process each comparison run
            comparison_summaries = []
            total_employee_changes = 0
            total_gross_changes = Decimal('0.00')
            total_net_changes = Decimal('0.00')
            total_cost_changes = Decimal('0.00')
            
            for comp_run in comparison_runs:
                comp_run_data = run_data[comp_run.id]
                comp_employees = set(comp_run_data['employees'].keys())
                
                # Calculate changes
                employee_count_change = comp_run_data['totals']['total_employees'] - base_run_data['totals']['total_employees']
                gross_salary_change = comp_run_data['totals']['total_gross_salary'] - base_run_data['totals']['total_gross_salary']
                net_salary_change = comp_run_data['totals']['total_net_salary'] - base_run_data['totals']['total_net_salary']
                
                # Calculate percentage changes
                gross_pct_change = (float(gross_salary_change) / float(base_run_data['totals']['total_gross_salary']) * 100) if base_run_data['totals']['total_gross_salary'] > 0 else 0
                net_pct_change = (float(net_salary_change) / float(base_run_data['totals']['total_net_salary']) * 100) if base_run_data['totals']['total_net_salary'] > 0 else 0
                
                comp_summary = {
                    'id': comp_run.id,
                    'name': comp_run.run_name,
                    'pay_period': comp_run.pay_period.period_name if comp_run.pay_period else '',
                    'status': comp_run.status,
                    'totals': {k: float(v) if isinstance(v, Decimal) else v for k, v in comp_run_data['totals'].items()},
                    'changes_from_base': {
                        'employee_count_change': employee_count_change,
                        'gross_salary_change': float(gross_salary_change),
                        'net_salary_change': float(net_salary_change),
                        'gross_salary_pct_change': round(gross_pct_change, 2),
                        'net_salary_pct_change': round(net_pct_change, 2),
                        'new_employees': len(comp_employees - base_employees),
                        'departed_employees': len(base_employees - comp_employees),
                        'retained_employees': len(base_employees & comp_employees)
                    }
                }
                
                comparison_summaries.append(comp_summary)
                overview_comparison['comparison_runs_info'].append(comp_summary)
                
                # Aggregate for averages
                total_employee_changes += employee_count_change
                total_gross_changes += gross_salary_change
                total_net_changes += net_salary_change
                total_cost_changes += gross_salary_change
            
            # Calculate averages
            num_comparisons = len(comparison_runs)
            overview_comparison['summary_changes'] = {
                'average_employee_count_change': round(total_employee_changes / num_comparisons, 1),
                'average_gross_salary_change': round(float(total_gross_changes) / num_comparisons, 2),
                'average_net_salary_change': round(float(total_net_changes) / num_comparisons, 2),
                'total_cost_change': float(total_cost_changes),
                'employee_turnover_rate': 0.00  # Will calculate below
            }
            
            # ===== ENHANCED EMPLOYEE MOVEMENTS =====
            all_comparison_employees = set()
            for comp_run in comparison_runs:
                all_comparison_employees.update(run_data[comp_run.id]['employees'].keys())
            
            new_employees = all_comparison_employees - base_employees
            departed_employees = base_employees - all_comparison_employees
            retained_employees = base_employees & all_comparison_employees
            
            employee_movements = {
                'summary': {
                    'total_new_joinings': len(new_employees),
                    'total_departures': len(departed_employees),
                    'total_retained': len(retained_employees),
                    'turnover_rate': round((len(new_employees) + len(departed_employees)) / len(base_employees) * 100, 2) if base_employees else 0
                },
                'new_joinings': [],
                'departures': [],
                'salary_impact': {
                    'new_joinings_cost': Decimal('0.00'),
                    'departures_cost_saved': Decimal('0.00'),
                    'net_cost_impact': Decimal('0.00')
                }
            }
            
            # Enhanced new joinings with full salary breakdown
            for emp_id in new_employees:
                appears_in_runs = []
                emp_details = None
                
                for comp_run in comparison_runs:
                    if emp_id in run_data[comp_run.id]['employees']:
                        appears_in_runs.append({
                            'run_id': comp_run.id,
                            'run_name': comp_run.run_name,
                            'pay_period': comp_run.pay_period.period_name if comp_run.pay_period else ''
                        })
                        if not emp_details:
                            emp_details = run_data[comp_run.id]['employees'][emp_id]

                if emp_details:
                    try:
                        bank_info = emp_details['record'].employee.employeebankinformation
                        bank_name = bank_info.bank_name or "Not Available"
                        account_number = bank_info.account_number or "Not Available"
                    except:
                        bank_name = "Not Available"
                        account_number = "Not Available"
                    
                    record = emp_details['record']
                    salary_breakdown = {
                        'base_salary': float(record.base_salary or 0),
                        'allowances_breakdown': record.allowances or {},
                        'overtime_breakdown': record.overtime or {} if export_settings['include_overtime'] else {},
                        'bonuses_breakdown': record.bonuses or {} if export_settings['include_bonuses'] else {},
                        'deductions_breakdown': record.regular_deductions or {},
                        'tax_breakdown': record.tax_deductions or {} if export_settings['tax_calculation_enabled'] else {},
                        'loan_deductions': record.loan_deductions or {} if export_settings['include_loans'] else {},
                        'advance_deductions': record.advance_deductions or {} if export_settings['include_advances'] else {}
                    }
                    
                    employee_movements['new_joinings'].append({
                        'employee_id': emp_id,
                        'employee_name': emp_details['employee_info']['name'],
                        'bank_name': bank_name,
                        'account_number': account_number,
                        'department': emp_details['employee_info']['department'],
                        'designation': emp_details['employee_info']['designation'],
                        'location': emp_details['employee_info']['location'],
                        'appears_in_runs': appears_in_runs,
                        'salary_summary': {k: float(v) if isinstance(v, Decimal) else v for k, v in emp_details['salary_data'].items()},
                        'salary_breakdown': salary_breakdown
                    })
                    
                    employee_movements['salary_impact']['new_joinings_cost'] += emp_details['salary_data']['net_salary']

            # Enhanced departures with full salary breakdown
            for emp_id in departed_employees:
                emp_details = base_run_data['employees'][emp_id]
                record = emp_details['record']
                
                try:
                    bank_info = record.employee.employeebankinformation
                    bank_name = bank_info.bank_name or "Not Available"
                    account_number = bank_info.account_number or "Not Available"
                except:
                    bank_name = "Not Available"
                    account_number = "Not Available"
                
                salary_breakdown = {
                    'base_salary': float(record.base_salary or 0),
                    'allowances_breakdown': record.allowances or {},
                    'overtime_breakdown': record.overtime or {} if export_settings['include_overtime'] else {},
                    'bonuses_breakdown': record.bonuses or {} if export_settings['include_bonuses'] else {},
                    'deductions_breakdown': record.regular_deductions or {},
                    'tax_breakdown': record.tax_deductions or {} if export_settings['tax_calculation_enabled'] else {},
                    'loan_deductions': record.loan_deductions or {} if export_settings['include_loans'] else {},
                    'advance_deductions': record.advance_deductions or {} if export_settings['include_advances'] else {}
                }

                employee_movements['departures'].append({
                    'employee_id': emp_id,
                    'employee_name': emp_details['employee_info']['name'],
                    'bank_name': bank_name,
                    'account_number': account_number,
                    'department': emp_details['employee_info']['department'],
                    'designation': emp_details['employee_info']['designation'],
                    'location': emp_details['employee_info']['location'],
                    'salary_summary': {k: float(v) if isinstance(v, Decimal) else v for k, v in emp_details['salary_data'].items()},
                    'salary_breakdown': salary_breakdown
                })
                
                employee_movements['salary_impact']['departures_cost_saved'] += emp_details['salary_data']['net_salary']

            # Calculate net impact
            employee_movements['salary_impact']['net_cost_impact'] = (
                employee_movements['salary_impact']['new_joinings_cost'] - 
                employee_movements['salary_impact']['departures_cost_saved']
            )

            # Convert to float for JSON serialization
            employee_movements['salary_impact'] = {
                k: float(v) if isinstance(v, Decimal) else v 
                for k, v in employee_movements['salary_impact'].items()
            }
            
            # Update turnover rate in overview
            overview_comparison['summary_changes']['employee_turnover_rate'] = employee_movements['summary']['turnover_rate']
            
            # ===== SALARY CHANGES =====
            salary_changes = {
                'summary': {
                    'employees_with_increases': 0,
                    'employees_with_decreases': 0,
                    'employees_no_change': 0,
                    'average_increase_amount': 0.00,
                    'average_decrease_amount': 0.00,
                    'highest_increase': {'employee_id': '', 'amount': 0.00, 'percentage': 0.00},
                    'highest_decrease': {'employee_id': '', 'amount': 0.00, 'percentage': 0.00}
                },
                'detailed_changes': []
            }
            
            increases = []
            decreases = []
            highest_increase = {'employee_id': '', 'amount': 0.00, 'percentage': 0.00}
            highest_decrease = {'employee_id': '', 'amount': 0.00, 'percentage': 0.00}
            
            # Compare salaries for retained employees across all comparison runs
            for emp_id in retained_employees:
                base_emp = base_run_data['employees'][emp_id]
                base_net_salary = base_emp['salary_data']['net_salary']
                
                emp_changes = {
                    'employee_id': emp_id,
                    'employee_name': base_emp['employee_info']['name'],
                    'department': base_emp['employee_info']['department'],
                    'designation': base_emp['employee_info']['designation'],
                    'base_salary_info': {k: float(v) if isinstance(v, Decimal) else v for k, v in base_emp['salary_data'].items()},
                    'comparison_changes': []
                }
                
                # Compare with each comparison run
                for comp_run in comparison_runs:
                    if emp_id in run_data[comp_run.id]['employees']:
                        comp_emp = run_data[comp_run.id]['employees'][emp_id]
                        comp_net_salary = comp_emp['salary_data']['net_salary']
                        
                        salary_change = comp_net_salary - base_net_salary
                        pct_change = (float(salary_change) / float(base_net_salary) * 100) if base_net_salary > 0 else 0
                        
                        change_info = {
                            'run_id': comp_run.id,
                            'run_name': comp_run.run_name,
                            'salary_change': float(salary_change),
                            'percentage_change': round(pct_change, 2),
                            'new_salary_info': {k: float(v) if isinstance(v, Decimal) else v for k, v in comp_emp['salary_data'].items()}
                        }
                        
                        emp_changes['comparison_changes'].append(change_info)
                        
                        # Track for summary statistics
                        if salary_change > 0:
                            increases.append(float(salary_change))
                            if float(salary_change) > highest_increase['amount']:
                                highest_increase = {
                                    'employee_id': emp_id,
                                    'amount': float(salary_change),
                                    'percentage': round(pct_change, 2)
                                }
                        elif salary_change < 0:
                            decreases.append(abs(float(salary_change)))
                            if abs(float(salary_change)) > highest_decrease['amount']:
                                highest_decrease = {
                                    'employee_id': emp_id,
                                    'amount': abs(float(salary_change)),
                                    'percentage': round(abs(pct_change), 2)
                                }
                
                salary_changes['detailed_changes'].append(emp_changes)
            
            # Update summary
            salary_changes['summary'].update({
                'employees_with_increases': len(increases),
                'employees_with_decreases': len(decreases),
                'employees_no_change': len(retained_employees) - len(increases) - len(decreases),
                'average_increase_amount': round(sum(increases) / len(increases), 2) if increases else 0.00,
                'average_decrease_amount': round(sum(decreases) / len(decreases), 2) if decreases else 0.00,
                'highest_increase': highest_increase,
                'highest_decrease': highest_decrease
            })
            
            # ===== COST ANALYSIS =====
            cost_analysis = {
                'base_costs': {k: float(v) if isinstance(v, Decimal) else v for k, v in base_run_data['totals'].items()},
                'comparison_costs': [],
                'cost_trends': {
                    'gross_salary_trend': [],
                    'net_salary_trend': [],
                    'deduction_trend': [],
                    'tax_trend': []
                }
            }
            
            for comp_run in comparison_runs:
                comp_totals = run_data[comp_run.id]['totals']
                cost_comparison = {
                    'run_id': comp_run.id,
                    'run_name': comp_run.run_name,
                    'costs': {k: float(v) if isinstance(v, Decimal) else v for k, v in comp_totals.items()},
                    'cost_changes': {
                        'gross_salary_change': float(comp_totals['total_gross_salary'] - base_run_data['totals']['total_gross_salary']),
                        'net_salary_change': float(comp_totals['total_net_salary'] - base_run_data['totals']['total_net_salary']),
                        'deduction_change': float(comp_totals['total_deductions'] - base_run_data['totals']['total_deductions']),
                        'tax_change': float(comp_totals['total_tax_deductions'] - base_run_data['totals']['total_tax_deductions'])
                    }
                }
                cost_analysis['comparison_costs'].append(cost_comparison)
            
            # Prepare metadata
            metadata = {
                'company': {
                    'id': company.id,
                    'name': company.name
                },
                'analysis_parameters': {
                    'base_payroll_run_id': base_payroll_run_id,
                    'comparison_run_ids': comparison_run_ids,
                    'include_terminated': include_terminated,
                    'include_location_analysis': include_location_analysis,
                    'include_department_analysis': include_department_analysis,
                    'analysis_type': analysis_type
                },
                'generated_at': timezone.now().strftime('%Y-%m-%d %H:%M:%S'),
                'total_runs_analyzed': len([base_run] + list(comparison_runs))
            }
            
            # Prepare response data
            response_data = {
                'success': True,
                'metadata': metadata,
                'export_settings': export_settings,
                'analysis_sheets': {
                    'overview_comparison': overview_comparison,
                    'employee_movements': employee_movements,
                    'salary_changes': salary_changes,
                    'cost_analysis': cost_analysis
                }
            }
            
            # Handle export formats if requested
            if export_format in ['excel', 'csv', 'pdf']:
                return self._export_comparison_report(response_data, export_format, company.name,system_generated)
            
            # Log successful analysis
            self.log_action(
                request=request,
                action='READ',
                model_name='PayrollRecord',
                record_id='payroll_comparison_success',
                changes={
                    'base_run_id': base_payroll_run_id,
                    'comparison_runs': comparison_run_ids,
                    'analysis_summary': {
                        'total_employees_analyzed': len(base_employees),
                        'new_joinings': len(new_employees),
                        'departures': len(departed_employees),
                        'salary_increases': len(increases),
                        'salary_decreases': len(decreases)
                    }
                }
            )
            
            return Response(response_data, status=status.HTTP_200_OK)
            
        except Exception as e:
            import traceback
            traceback.print_exc()
            
            return Response(
                {"error": f"Failed to generate payroll comparison analysis: {str(e)}"},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )
    

    def _export_comparison_report(self, data, export_format, company_name,system_generated=False):
        """Export payroll comparison report in specified format with multiple sheets"""
        try:
            timestamp = timezone.now().strftime('%Y%m%d_%H%M%S')
            if system_generated:
                filename_base = f"{company_name.replace(' ', '_')}_Payroll_Comparison_System_Generated_{timestamp}"
            else:
                filename_base = f"{company_name.replace(' ', '_')}_Payroll_Comparison_{timestamp}"

            if export_format == 'excel':
                return self._export_comparison_excel(data, filename_base)
            elif export_format == 'pdf':
                return self._export_comparison_pdf(data, filename_base)
            elif export_format == 'csv':
                return self._export_comparison_csv(data, filename_base)
                
        except Exception as e:
            return Response(
                {"error": f"Export failed: {str(e)}"},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )
        
    def _export_comparison_pdf(self, data, filename_base):
        """Export comparison report as PDF with conditional sections"""
        import io
        from reportlab.lib import colors
        from reportlab.lib.pagesizes import letter, landscape, A4
        from reportlab.platypus import SimpleDocTemplate, Table, TableStyle, Paragraph, Spacer, PageBreak
        from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
        from reportlab.lib.units import inch
        from reportlab.lib.enums import TA_CENTER, TA_LEFT, TA_RIGHT
        from django.utils import timezone
        
        export_settings = data.get('export_settings', {})
        
        buffer = io.BytesIO()
        doc = SimpleDocTemplate(
            buffer, 
            pagesize=landscape(A4), 
            rightMargin=15, 
            leftMargin=15, 
            topMargin=20, 
            bottomMargin=20
        )
        
        elements = []
        styles = getSampleStyleSheet()
        
        title_style = ParagraphStyle(
            'CustomTitle',
            parent=styles['Heading1'],
            fontSize=18,
            spaceAfter=15,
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
        
        # Title
        company_name = data['metadata']['company']['name']

        company = Company.objects.get(name=company_name)
        if company.logo and os.path.exists(company.logo.path):
            logo = Image(company.logo.path, width=150, height=150)
            logo.hAlign = 'LEFT'
        else:
            logo = Spacer(1, 60)

        title = Paragraph(f"{company_name.upper()}", title_style)
        sub_heading = Paragraph(f"Payroll Comparison Analysis - {company_name}", subtitle_style)
        
        header_table = Table(
            [[logo, title, '']],
            colWidths=[90, doc.width - 180, 90] 
        )

        header_table.setStyle(TableStyle([
            ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
            ('ALIGN', (1, 0), (1, 0), 'CENTER'),
            ('LEFTPADDING', (0, 0), (-1, -1), 0),
            ('RIGHTPADDING', (0, 0), (-1, -1), 0),
            ('TOPPADDING', (0, 0), (-1, -1), 0),
            ('BOTTOMPADDING', (0, 0), (-1, -1), 0),
        ]))

        elements.append(header_table)
        elements.append(Spacer(1, 5))
        elements.append(sub_heading)
        elements.append(Spacer(1, 10))

        # Metadata
        metadata_text = f"""
        <b>Generated:</b> {data['metadata']['generated_at']}<br/>
        <b>Base Payroll Run:</b> {data['analysis_sheets']['overview_comparison']['base_run_info']['name']}<br/>
        <b>Comparison Runs:</b> {len(data['analysis_sheets']['overview_comparison']['comparison_runs_info'])}<br/>
        """
        metadata = Paragraph(metadata_text, styles['Normal'])
        elements.append(metadata)
        elements.append(Spacer(1, 15))
        
        available_width = landscape(A4)[0] - 30
        
        # ===== SECTION 1: OVERVIEW COMPARISON =====
        section_title = Paragraph("Overview Comparison", section_header_style)
        elements.append(section_title)
        
        # Build conditional overview columns
        overview_headers = ['Run Name', 'Total Employees', 'Gross Salary', 'Allowances']
        
        if export_settings.get('include_overtime', True):
            overview_headers.append('Overtime')
        if export_settings.get('include_bonuses', True):
            overview_headers.append('Bonuses')
        if export_settings.get('tax_calculation_enabled', True):
            overview_headers.append('Tax Deductions')
            
        overview_headers.extend(['Net Salary', 'Employee Change', 'New', 'Departures'])
        
        overview_data = [overview_headers]
        
        # Base run
        base_info = data['analysis_sheets']['overview_comparison']['base_run_info']
        base_row = [
            f"Base: {base_info['name'][:15]}",
            str(base_info['totals']['total_employees']),
            f"{base_info['totals']['total_gross_salary']:,.0f}",
            f"{base_info['totals']['total_allowances']:,.0f}",
        ]
        
        if export_settings.get('include_overtime', True):
            base_row.append(f"{base_info['totals']['total_overtime']:,.0f}")
        if export_settings.get('include_bonuses', True):
            base_row.append(f"{base_info['totals']['total_bonuses']:,.0f}")
        if export_settings.get('tax_calculation_enabled', True):
            base_row.append(f"{base_info['totals']['total_tax_deductions']:,.0f}")
            
        base_row.extend([
            f"{base_info['totals']['total_net_salary']:,.0f}",
            "0",
            "0",
            "0"
        ])
        
        overview_data.append(base_row)
        
        # Comparison runs
        for comp_run in data['analysis_sheets']['overview_comparison']['comparison_runs_info']:
            comp_row = [
                comp_run['name'][:15] + "..." if len(comp_run['name']) > 15 else comp_run['name'],
                str(comp_run['totals']['total_employees']),
                f"{comp_run['totals']['total_gross_salary']:,.0f}",
                f"{comp_run['totals']['total_allowances']:,.0f}",
            ]
            
            if export_settings.get('include_overtime', True):
                comp_row.append(f"{comp_run['totals']['total_overtime']:,.0f}")
            if export_settings.get('include_bonuses', True):
                comp_row.append(f"{comp_run['totals']['total_bonuses']:,.0f}")
            if export_settings.get('tax_calculation_enabled', True):
                comp_row.append(f"{comp_run['totals']['total_tax_deductions']:,.0f}")
                
            comp_row.extend([
                f"{comp_run['totals']['total_net_salary']:,.0f}",
                f"{comp_run['changes_from_base']['employee_count_change']:+d}",
                str(comp_run['changes_from_base']['new_employees']),
                str(comp_run['changes_from_base']['departed_employees'])
            ])
            
            overview_data.append(comp_row)
        
        # Calculate column widths dynamically
        num_cols = len(overview_headers)
        col_width = available_width / num_cols
        overview_col_widths = [col_width] * num_cols
        
        overview_table = Table(overview_data, colWidths=overview_col_widths, repeatRows=1)
        overview_table.setStyle(TableStyle([
            # Header
            ('BACKGROUND', (0, 0), (-1, 0), colors.green),
            ('TEXTCOLOR', (0, 0), (-1, 0), colors.white),
            ('FONTNAME', (0, 0), (-1, 0), 'Helvetica-Bold'),
            ('FONTSIZE', (0, 0), (-1, 0), 8),
            ('ALIGN', (0, 0), (-1, 0), 'CENTER'),
            
            # Base row
            ('BACKGROUND', (0, 1), (-1, 1), colors.Color(0.95, 0.95, 0.95)),
            ('FONTNAME', (0, 1), (-1, 1), 'Helvetica-Bold'),
            ('FONTSIZE', (0, 1), (-1, -1), 7),
            ('ALIGN', (0, 1), (0, -1), 'LEFT'),
            ('ALIGN', (1, 1), (-1, -1), 'RIGHT'),
            
            # Data rows
            ('FONTNAME', (0, 2), (-1, -1), 'Helvetica'),
            ('GRID', (0, 0), (-1, -1), 0.5, colors.black),
            ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
            ('TOPPADDING', (0, 0), (-1, -1), 4),
            ('BOTTOMPADDING', (0, 0), (-1, -1), 4),
            ('LEFTPADDING', (0, 0), (-1, -1), 3),
            ('RIGHTPADDING', (0, 0), (-1, -1), 3),
        ]))
        
        elements.append(overview_table)
        elements.append(PageBreak())
        
        # ===== SECTION 2: EMPLOYEE MOVEMENTS =====
        section_title = Paragraph("Employee Movement Analysis", section_header_style)
        elements.append(section_title)
        
        # Movement Summary
        movements = data['analysis_sheets']['employee_movements']
        salary_impact = movements['salary_impact']
        
        summary_data = [
            ['Movement Type', 'Count', 'Total Salary Impact'],
            ['New Joinings', 
            str(movements['summary']['total_new_joinings']), 
            f"{salary_impact['new_joinings_cost']:,.0f}"],
            ['Departures', 
            str(movements['summary']['total_departures']), 
            f"{salary_impact['departures_cost_saved']:,.0f}"],
            ['Net Impact', 
            f"{movements['summary']['total_new_joinings'] - movements['summary']['total_departures']:+d}", 
            f"{salary_impact['net_cost_impact']:+,.0f}"]
        ]
        
        summary_table = Table(summary_data, colWidths=[available_width * 0.4, available_width * 0.2, available_width * 0.4])
        summary_table.setStyle(TableStyle([
            ('BACKGROUND', (0, 0), (-1, 0), colors.green),
            ('TEXTCOLOR', (0, 0), (-1, 0), colors.white),
            ('FONTNAME', (0, 0), (-1, 0), 'Helvetica-Bold'),
            ('FONTSIZE', (0, 0), (-1, 0), 10),
            ('ALIGN', (0, 0), (-1, 0), 'CENTER'),
            ('FONTNAME', (0, 1), (-1, -1), 'Helvetica-Bold'),
            ('FONTSIZE', (0, 1), (-1, -1), 9),
            ('ALIGN', (0, 1), (0, -1), 'LEFT'),
            ('ALIGN', (1, 1), (-1, -1), 'RIGHT'),
            ('GRID', (0, 0), (-1, -1), 1, colors.black),
            ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
            ('TOPPADDING', (0, 0), (-1, -1), 6),
            ('BOTTOMPADDING', (0, 0), (-1, -1), 6),
        ]))
        
        elements.append(summary_table)
        elements.append(Spacer(1, 15))
        
        # Employee Movement Details with conditional columns
        if movements['new_joinings'] or movements['departures']:
            detail_headers = ['Employee ID', 'Name', 'Movement', 'Department', 'Base Salary']
            
            if export_settings.get('include_overtime', True):
                detail_headers.append('Overtime')
            if export_settings.get('include_bonuses', True):
                detail_headers.append('Bonuses')
            if export_settings.get('tax_calculation_enabled', True):
                detail_headers.append('Tax Ded.')
                
            detail_headers.append('Net Salary')
            
            detail_data = [detail_headers]
            
            # Add top 10 new joinings
            for emp in movements['new_joinings'][:10]:
                emp_row = [
                    emp['employee_id'],
                    emp['employee_name'][:12] + "..." if len(emp['employee_name']) > 12 else emp['employee_name'],
                    'New',
                    emp['department'][:8] + "..." if len(emp['department']) > 8 else emp['department'],
                    f"{emp['salary_breakdown']['base_salary']:,.0f}",
                ]
                
                if export_settings.get('include_overtime', True):
                    overtime_total = sum(emp['salary_breakdown']['overtime_breakdown'].values()) if emp['salary_breakdown']['overtime_breakdown'] else 0
                    emp_row.append(f"{overtime_total:,.0f}")
                if export_settings.get('include_bonuses', True):
                    bonus_total = sum(emp['salary_breakdown']['bonuses_breakdown'].values()) if emp['salary_breakdown']['bonuses_breakdown'] else 0
                    emp_row.append(f"{bonus_total:,.0f}")
                if export_settings.get('tax_calculation_enabled', True):
                    tax_total = sum(emp['salary_breakdown']['tax_breakdown'].values()) if emp['salary_breakdown']['tax_breakdown'] else 0
                    emp_row.append(f"{tax_total:,.0f}")
                    
                emp_row.append(f"{emp['salary_summary']['net_salary']:,.0f}")
                detail_data.append(emp_row)
            
            # Add top 10 departures
            for emp in movements['departures'][:10]:
                emp_row = [
                    emp['employee_id'],
                    emp['employee_name'][:12] + "..." if len(emp['employee_name']) > 12 else emp['employee_name'],
                    'Left',
                    emp['department'][:8] + "..." if len(emp['department']) > 8 else emp['department'],
                    f"{emp['salary_breakdown']['base_salary']:,.0f}",
                ]
                
                if export_settings.get('include_overtime', True):
                    overtime_total = sum(emp['salary_breakdown']['overtime_breakdown'].values()) if emp['salary_breakdown']['overtime_breakdown'] else 0
                    emp_row.append(f"{overtime_total:,.0f}")
                if export_settings.get('include_bonuses', True):
                    bonus_total = sum(emp['salary_breakdown']['bonuses_breakdown'].values()) if emp['salary_breakdown']['bonuses_breakdown'] else 0
                    emp_row.append(f"{bonus_total:,.0f}")
                if export_settings.get('tax_calculation_enabled', True):
                    tax_total = sum(emp['salary_breakdown']['tax_breakdown'].values()) if emp['salary_breakdown']['tax_breakdown'] else 0
                    emp_row.append(f"{tax_total:,.0f}")
                    
                emp_row.append(f"{emp['salary_summary']['net_salary']:,.0f}")
                detail_data.append(emp_row)
            
            # Calculate column widths for detail table
            detail_num_cols = len(detail_headers)
            detail_col_width = available_width / detail_num_cols
            detail_col_widths = [detail_col_width] * detail_num_cols
            
            detail_table = Table(detail_data, colWidths=detail_col_widths, repeatRows=1)
            detail_table.setStyle(TableStyle([
                ('BACKGROUND', (0, 0), (-1, 0), colors.green),
                ('TEXTCOLOR', (0, 0), (-1, 0), colors.white),
                ('FONTNAME', (0, 0), (-1, 0), 'Helvetica-Bold'),
                ('FONTSIZE', (0, 0), (-1, 0), 7),
                ('ALIGN', (0, 0), (-1, 0), 'CENTER'),
                ('FONTNAME', (0, 1), (-1, -1), 'Helvetica'),
                ('FONTSIZE', (0, 1), (-1, -1), 6),
                ('ALIGN', (0, 1), (3, -1), 'LEFT'),
                ('ALIGN', (4, 1), (-1, -1), 'RIGHT'),
                ('GRID', (0, 0), (-1, -1), 0.5, colors.black),
                ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
                ('TOPPADDING', (0, 0), (-1, -1), 3),
                ('BOTTOMPADDING', (0, 0), (-1, -1), 3),
                ('LEFTPADDING', (0, 0), (-1, -1), 2),
                ('RIGHTPADDING', (0, 0), (-1, -1), 2),
            ]))
            
            # Color code by movement type
            joining_rows = len([emp for emp in movements['new_joinings'][:10]])
            for i in range(1, joining_rows + 1):
                detail_table.setStyle(TableStyle([
                    ('BACKGROUND', (0, i), (-1, i), colors.Color(0.9, 1.0, 0.9))
                ]))
            
            for i in range(joining_rows + 1, len(detail_data)):
                detail_table.setStyle(TableStyle([
                    ('BACKGROUND', (0, i), (-1, i), colors.Color(1.0, 0.9, 0.9))
                ]))
            
            elements.append(detail_table)
        
        # Footer
        elements.append(Spacer(1, 20))
        footer_text = f"""
        <i>This payroll comparison report was generated on {data['metadata']['generated_at']}.<br/>
        Report includes analysis of payroll changes, employee movements, and cost implications.</i>
        """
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
            print(f"Comparison PDF build failed: {e}")
            return None
        
        buffer.seek(0)
        response = HttpResponse(buffer.getvalue(), content_type='application/pdf')
        response['Content-Disposition'] = f'attachment; filename="{filename_base}.pdf"'
        response['Access-Control-Expose-Headers'] = 'Content-Disposition'
        
        return response
    def _export_comparison_excel(self, data, filename_base):
        """Export comprehensive comparison report to Excel with conditional columns"""
        response = HttpResponse(
            content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'
        )
        response['Content-Disposition'] = f'attachment; filename="{filename_base}.xlsx"'
        
        export_settings = data.get('export_settings', {})
        
        with pd.ExcelWriter(response, engine='openpyxl') as writer:
            from openpyxl.styles import PatternFill, Font, Alignment, Border, Side
            from openpyxl.utils import get_column_letter
            
            # Define consistent styling
            header_fill = PatternFill(start_color='00B050', end_color='00B050', fill_type='solid')
            section_fill = PatternFill(start_color='D9E2F3', end_color='D9E2F3', fill_type='solid')
            new_employee_fill = PatternFill(start_color='E8F5E8', end_color='E8F5E8', fill_type='solid')
            departed_employee_fill = PatternFill(start_color='FFE8E8', end_color='FFE8E8', fill_type='solid')
            header_font = Font(color='FFFFFF', bold=True, size=12)
            section_font = Font(bold=True, size=14, color='00B050')
            bold_font = Font(bold=True, size=11)
            normal_font = Font(size=10)
            center_align = Alignment(horizontal='center', vertical='center')
            right_align = Alignment(horizontal='right', vertical='center')
            thin_border = Border(
                left=Side(style="thin"), right=Side(style="thin"),
                top=Side(style="thin"), bottom=Side(style="thin")
            )
            
            # ===== SHEET 1: OVERVIEW COMPARISON =====
            overview_data = []
            base_info = data['analysis_sheets']['overview_comparison']['base_run_info']
            
            # Build conditional columns for overview
            overview_columns = [
                'Run Type', 'Run ID', 'Run Name', 'Pay Period', 'Status', 
                'Total Employees', 'Total Gross Salary', 'Total Allowances'
            ]
            
            if export_settings.get('include_overtime', True):
                overview_columns.append('Total Overtime')
            if export_settings.get('include_bonuses', True):
                overview_columns.append('Total Bonuses')
            if export_settings.get('tax_calculation_enabled', True):
                overview_columns.append('Total Tax Deductions')
                
            overview_columns.extend([
                'Total Net Salary', 'Employee Count Change', 'Gross Salary Change', 
                'Net Salary Change', 'Gross Change %', 'Net Change %', 'New Employees', 'Departed Employees'
            ])
            
            # Add base run info
            base_row = {
                'Run Type': 'Base Run',
                'Run ID': base_info['id'],
                'Run Name': base_info['name'],
                'Pay Period': base_info['pay_period'],
                'Status': base_info['status'],
                'Total Employees': base_info['totals']['total_employees'],
                'Total Gross Salary': base_info['totals']['total_gross_salary'],
                'Total Allowances': base_info['totals']['total_allowances'],
                'Total Net Salary': base_info['totals']['total_net_salary'],
                'Employee Count Change': 0,
                'Gross Salary Change': 0,
                'Net Salary Change': 0,
                'Gross Change %': 0,
                'Net Change %': 0,
                'New Employees': 0,
                'Departed Employees': 0
            }
            
            if export_settings.get('include_overtime', True):
                base_row['Total Overtime'] = base_info['totals']['total_overtime']
            if export_settings.get('include_bonuses', True):
                base_row['Total Bonuses'] = base_info['totals']['total_bonuses']
            if export_settings.get('tax_calculation_enabled', True):
                base_row['Total Tax Deductions'] = base_info['totals']['total_tax_deductions']
                
            overview_data.append(base_row)
            
            # Add comparison runs
            for comp_run in data['analysis_sheets']['overview_comparison']['comparison_runs_info']:
                comp_row = {
                    'Run Type': 'Comparison Run',
                    'Run ID': comp_run['id'],
                    'Run Name': comp_run['name'],
                    'Pay Period': comp_run['pay_period'],
                    'Status': comp_run['status'],
                    'Total Employees': comp_run['totals']['total_employees'],
                    'Total Gross Salary': comp_run['totals']['total_gross_salary'],
                    'Total Allowances': comp_run['totals']['total_allowances'],
                    'Total Net Salary': comp_run['totals']['total_net_salary'],
                    'Employee Count Change': comp_run['changes_from_base']['employee_count_change'],
                    'Gross Salary Change': comp_run['changes_from_base']['gross_salary_change'],
                    'Net Salary Change': comp_run['changes_from_base']['net_salary_change'],
                    'Gross Change %': comp_run['changes_from_base']['gross_salary_pct_change'],
                    'Net Change %': comp_run['changes_from_base']['net_salary_pct_change'],
                    'New Employees': comp_run['changes_from_base']['new_employees'],
                    'Departed Employees': comp_run['changes_from_base']['departed_employees']
                }
                
                if export_settings.get('include_overtime', True):
                    comp_row['Total Overtime'] = comp_run['totals']['total_overtime']
                if export_settings.get('include_bonuses', True):
                    comp_row['Total Bonuses'] = comp_run['totals']['total_bonuses']
                if export_settings.get('tax_calculation_enabled', True):
                    comp_row['Total Tax Deductions'] = comp_run['totals']['total_tax_deductions']
                    
                overview_data.append(comp_row)
            
            df_overview = pd.DataFrame(overview_data)
            df_overview.to_excel(writer, sheet_name='Overview Comparison', index=False)
            
            # Apply formatting to overview sheet
            workbook = writer.book
            worksheet = writer.sheets['Overview Comparison']
            
            for cell in worksheet[1]:
                cell.fill = header_fill
                cell.font = header_font
                cell.alignment = center_align
                cell.border = thin_border
            
            for row in worksheet.iter_rows(min_row=2, max_row=worksheet.max_row, max_col=worksheet.max_column):
                for cell in row:
                    cell.border = thin_border
                    cell.alignment = center_align
                    if row[0].row % 2 == 0:
                        cell.fill = PatternFill(start_color='F8F9FA', end_color='F8F9FA', fill_type='solid')
            
            # Auto-adjust column widths
            for column in worksheet.columns:
                max_length = max(len(str(cell.value)) if cell.value is not None else 0 for cell in column)
                worksheet.column_dimensions[get_column_letter(column[0].column)].width = min(max_length + 2, 25)
            
            # ===== SHEET 2: EMPLOYEE MOVEMENTS BREAKDOWN =====
            movements_data = []
            
            # Build conditional columns for movements
            movement_columns = [
                'Movement Type', 'Employee ID', 'Employee Name', 'Department', 
                'Designation', 'Location', 'Base Salary', 'Allowances'
            ]
            
            if export_settings.get('include_overtime', True):
                movement_columns.append('Overtime')
            if export_settings.get('include_bonuses', True):
                movement_columns.append('Bonuses')
            if export_settings.get('tax_calculation_enabled', True):
                movement_columns.append('Tax Deductions')
                
            movement_columns.extend(['Net Salary', 'Bank Name', 'Account Number'])
            
            # New joinings with detailed info
            for emp in data['analysis_sheets']['employee_movements']['new_joinings']:
                row_data = {
                    'Movement Type': 'New Joining',
                    'Employee ID': emp['employee_id'],
                    'Employee Name': emp['employee_name'],
                    'Department': emp['department'],
                    'Designation': emp['designation'],
                    'Location': emp['location'],
                    'Base Salary': emp['salary_breakdown']['base_salary'],
                    'Allowances': sum(emp['salary_breakdown']['allowances_breakdown'].values()) if emp['salary_breakdown']['allowances_breakdown'] else 0,
                    'Net Salary': emp['salary_summary']['net_salary'],
                    'Bank Name': emp['bank_name'],
                    'Account Number': emp['account_number']
                }
                
                if export_settings.get('include_overtime', True):
                    row_data['Overtime'] = sum(emp['salary_breakdown']['overtime_breakdown'].values()) if emp['salary_breakdown']['overtime_breakdown'] else 0
                
                if export_settings.get('include_bonuses', True):
                    row_data['Bonuses'] = sum(emp['salary_breakdown']['bonuses_breakdown'].values()) if emp['salary_breakdown']['bonuses_breakdown'] else 0
                
                if export_settings.get('tax_calculation_enabled', True):
                    row_data['Tax Deductions'] = sum(emp['salary_breakdown']['tax_breakdown'].values()) if emp['salary_breakdown']['tax_breakdown'] else 0
                
                movements_data.append(row_data)
            
            # Departures with detailed info
            for emp in data['analysis_sheets']['employee_movements']['departures']:
                row_data = {
                    'Movement Type': 'Departure',
                    'Employee ID': emp['employee_id'],
                    'Employee Name': emp['employee_name'],
                    'Department': emp['department'],
                    'Designation': emp['designation'],
                    'Location': emp['location'],
                    'Base Salary': emp['salary_breakdown']['base_salary'],
                    'Allowances': sum(emp['salary_breakdown']['allowances_breakdown'].values()) if emp['salary_breakdown']['allowances_breakdown'] else 0,
                    'Net Salary': emp['salary_summary']['net_salary'],
                    'Bank Name': emp['bank_name'],
                    'Account Number': emp['account_number']
                }
                
                if export_settings.get('include_overtime', True):
                    row_data['Overtime'] = sum(emp['salary_breakdown']['overtime_breakdown'].values()) if emp['salary_breakdown']['overtime_breakdown'] else 0
                
                if export_settings.get('include_bonuses', True):
                    row_data['Bonuses'] = sum(emp['salary_breakdown']['bonuses_breakdown'].values()) if emp['salary_breakdown']['bonuses_breakdown'] else 0
                
                if export_settings.get('tax_calculation_enabled', True):
                    row_data['Tax Deductions'] = sum(emp['salary_breakdown']['tax_breakdown'].values()) if emp['salary_breakdown']['tax_breakdown'] else 0
                
                movements_data.append(row_data)
            
            if movements_data:
                df_movements = pd.DataFrame(movements_data)
                df_movements.to_excel(writer, sheet_name='Employee Movements Detail', index=False)
                
                movements_ws = writer.sheets['Employee Movements Detail']
                
                # Header formatting
                for cell in movements_ws[1]:
                    cell.fill = header_fill
                    cell.font = header_font
                    cell.alignment = center_align
                    cell.border = thin_border
                
                # Data formatting with color coding
                for row in movements_ws.iter_rows(min_row=2, max_row=movements_ws.max_row, max_col=movements_ws.max_column):
                    for cell in row:
                        cell.border = thin_border
                        movement_type = movements_ws[f'A{cell.row}'].value
                        if movement_type == 'New Joining':
                            cell.fill = new_employee_fill
                        elif movement_type == 'Departure':
                            cell.fill = departed_employee_fill
                
                # Format salary columns
                salary_col_start = 7  # Base Salary column
                for col in range(salary_col_start, len(movement_columns)):
                    if movement_columns[col-1] in ['Base Salary', 'Allowances', 'Overtime', 'Bonuses', 'Tax Deductions', 'Net Salary']:
                        col_letter = get_column_letter(col)
                        for row in range(2, movements_ws.max_row + 1):
                            cell = movements_ws[f'{col_letter}{row}']
                            cell.number_format = '#,##0'
                            cell.alignment = right_align
                
                # Auto-adjust column widths
                for column in movements_ws.columns:
                    max_length = max(len(str(cell.value)) if cell.value is not None else 0 for cell in column)
                    movements_ws.column_dimensions[get_column_letter(column[0].column)].width = min(max_length + 2, 30)
                
                # Add summary section
                summary_start_row = movements_ws.max_row + 3
                movements_ws[f'A{summary_start_row}'] = 'MOVEMENT SUMMARY'
                movements_ws[f'A{summary_start_row}'].font = section_font
                movements_ws[f'A{summary_start_row}'].fill = section_fill
                
                salary_impact = data['analysis_sheets']['employee_movements']['salary_impact']
                summary_data = [
                    ('Total New Joinings:', len(data['analysis_sheets']['employee_movements']['new_joinings'])),
                    ('Total Departures:', len(data['analysis_sheets']['employee_movements']['departures'])),
                    ('New Joinings Cost:', salary_impact['new_joinings_cost']),
                    ('Departures Cost Saved:', salary_impact['departures_cost_saved']),
                    ('Net Cost Impact:', salary_impact['net_cost_impact'])
                ]
                
                for i, (label, value) in enumerate(summary_data):
                    row_num = summary_start_row + i + 1
                    movements_ws[f'A{row_num}'] = label
                    movements_ws[f'B{row_num}'] = value
                    movements_ws[f'A{row_num}'].font = bold_font
                    if isinstance(value, (int, float)) and 'Cost' in label:
                        movements_ws[f'B{row_num}'].number_format = '#,##0'
            
            # ===== SHEET 3: SALARY CHANGES =====
            salary_changes_data = []
            salary_change_columns = [
                'Employee ID', 'Employee Name', 'Department', 'Designation', 
                'Comparison Run', 'Base Gross Salary', 'Base Allowances'
            ]
            
            if export_settings.get('include_overtime', True):
                salary_change_columns.append('Base Overtime')
            if export_settings.get('include_bonuses', True):
                salary_change_columns.append('Base Bonuses')
            if export_settings.get('tax_calculation_enabled', True):
                salary_change_columns.append('Base Tax Deductions')
                
            salary_change_columns.extend([
                'Base Net Salary', 'New Gross Salary', 'New Allowances'
            ])
            
            if export_settings.get('include_overtime', True):
                salary_change_columns.append('New Overtime')
            if export_settings.get('include_bonuses', True):
                salary_change_columns.append('New Bonuses')
            if export_settings.get('tax_calculation_enabled', True):
                salary_change_columns.append('New Tax Deductions')
                
            salary_change_columns.extend([
                'New Net Salary', 'Net Salary Change', 'Net Change %'
            ])
            
            for emp in data['analysis_sheets']['salary_changes']['detailed_changes']:
                for change in emp['comparison_changes']:
                    row_data = {
                        'Employee ID': emp['employee_id'],
                        'Employee Name': emp['employee_name'],
                        'Department': emp['department'],
                        'Designation': emp['designation'],
                        'Comparison Run': change['run_name'],
                        'Base Gross Salary': emp['base_salary_info']['gross_salary'],
                        'Base Allowances': emp['base_salary_info']['total_allowances'],
                        'Base Net Salary': emp['base_salary_info']['net_salary'],
                        'New Gross Salary': change['new_salary_info']['gross_salary'],
                        'New Allowances': change['new_salary_info']['total_allowances'],
                        'New Net Salary': change['new_salary_info']['net_salary'],
                        'Net Salary Change': change['salary_change'],
                        'Net Change %': change['percentage_change']
                    }
                    
                    if export_settings.get('include_overtime', True):
                        row_data['Base Overtime'] = emp['base_salary_info']['total_overtime']
                        row_data['New Overtime'] = change['new_salary_info']['total_overtime']
                    
                    if export_settings.get('include_bonuses', True):
                        row_data['Base Bonuses'] = emp['base_salary_info']['total_bonuses']
                        row_data['New Bonuses'] = change['new_salary_info']['total_bonuses']
                    
                    if export_settings.get('tax_calculation_enabled', True):
                        row_data['Base Tax Deductions'] = emp['base_salary_info']['tax_deductions']
                        row_data['New Tax Deductions'] = change['new_salary_info']['tax_deductions']
                    
                    salary_changes_data.append(row_data)
            
            if salary_changes_data:
                df_salary_changes = pd.DataFrame(salary_changes_data)
                df_salary_changes.to_excel(writer, sheet_name='Salary Changes', index=False)
                
                salary_ws = writer.sheets['Salary Changes']
                
                # Header formatting
                for cell in salary_ws[1]:
                    cell.fill = header_fill
                    cell.font = header_font
                    cell.alignment = center_align
                    cell.border = thin_border
                
                # Data formatting with conditional colors for increases/decreases
                for row in salary_ws.iter_rows(min_row=2, max_row=salary_ws.max_row, max_col=salary_ws.max_column):
                    for cell in row:
                        cell.border = thin_border
                        # Color code salary changes - find Net Change % column
                        if cell.column == len(salary_change_columns):  # Net Change % column
                            if isinstance(cell.value, (int, float)):
                                if cell.value > 0:
                                    cell.fill = new_employee_fill
                                elif cell.value < 0:
                                    cell.fill = departed_employee_fill
                
                # Format numeric columns
                salary_col_indices = [i for i, col in enumerate(salary_change_columns, 1) 
                                    if 'Salary' in col or 'Allowances' in col or 'Overtime' in col or 'Bonuses' in col or 'Tax' in col or 'Change' in col]
                
                for col_idx in salary_col_indices:
                    col_letter = get_column_letter(col_idx)
                    for row in range(2, salary_ws.max_row + 1):
                        cell = salary_ws[f'{col_letter}{row}']
                        if 'Change %' in salary_change_columns[col_idx-1]:
                            cell.number_format = '0.00%'
                        else:
                            cell.number_format = '#,##0'
                        cell.alignment = right_align
        
        return response

    def _export_comparison_csv(self, data, filename_base):
        """Export comparison as comprehensive CSV (all data flattened)"""
        import zipfile
        from io import BytesIO
        
        # Create ZIP file with multiple CSV files to match Excel sheets
        zip_buffer = BytesIO()
        
        with zipfile.ZipFile(zip_buffer, 'w', zipfile.ZIP_DEFLATED) as zip_file:
            
            # CSV 1: Overview Comparison
            overview_data = []
            base_info = data['analysis_sheets']['overview_comparison']['base_run_info']
            overview_data.append({
                'Run Type': 'Base Run',
                'Run ID': base_info['id'],
                'Run Name': base_info['name'],
                'Pay Period': base_info['pay_period'],
                'Status': base_info['status'],
                'Total Employees': base_info['totals']['total_employees'],
                'Total Gross Salary': base_info['totals']['total_gross_salary'],
                'Total Net Salary': base_info['totals']['total_net_salary']
            })
            
            for comp_run in data['analysis_sheets']['overview_comparison']['comparison_runs_info']:
                overview_data.append({
                    'Run Type': 'Comparison Run',
                    'Run ID': comp_run['id'],
                    'Run Name': comp_run['name'],
                    'Pay Period': comp_run['pay_period'],
                    'Status': comp_run['status'],
                    'Total Employees': comp_run['totals']['total_employees'],
                    'Total Gross Salary': comp_run['totals']['total_gross_salary'],
                    'Total Net Salary': comp_run['totals']['total_net_salary'],
                    'Employee Count Change': comp_run['changes_from_base']['employee_count_change'],
                    'Gross Salary Change': comp_run['changes_from_base']['gross_salary_change'],
                    'Net Salary Change': comp_run['changes_from_base']['net_salary_change'],
                    'New Employees': comp_run['changes_from_base']['new_employees'],
                    'Departed Employees': comp_run['changes_from_base']['departed_employees']
                })
            
            df_overview = pd.DataFrame(overview_data)
            csv_buffer = io.StringIO()
            df_overview.to_csv(csv_buffer, index=False)
            zip_file.writestr(f"{filename_base}_overview_comparison.csv", csv_buffer.getvalue())
            
            # CSV 2: Employee Movements
            movements_data = []
            
            # New joinings
            for emp in data['analysis_sheets']['employee_movements']['new_joinings']:
                movements_data.append({
                    'Movement Type': 'New Joining',
                    'Employee ID': emp['employee_id'],
                    'Employee Name': emp['employee_name'],
                    'Bank Name': emp['bank_name'],
                    'Account Number': emp['account_number'],
                    'Department': emp['department'],
                    'Designation': emp['designation'],
                    'Location': emp['location'],
                    'Gross Salary': emp['latest_salary_info']['gross_salary'],
                    'Net Salary': emp['latest_salary_info']['net_salary']
                })
            
            # Departures
            for emp in data['analysis_sheets']['employee_movements']['departures']:
                movements_data.append({
                    'Movement Type': 'Departure',
                    'Employee ID': emp['employee_id'],
                    'Employee Name': emp['employee_name'],
                    'Bank Name': emp['bank_name'],
                    'Account Number': emp['account_number'],
                    'Department': emp['department'],
                    'Designation': emp['designation'],
                    'Location': emp['location'],
                    'Gross Salary': emp['last_salary_info']['gross_salary'],
                    'Net Salary': emp['last_salary_info']['net_salary']
                })
            
            if movements_data:
                df_movements = pd.DataFrame(movements_data)
                csv_buffer = io.StringIO()
                df_movements.to_csv(csv_buffer, index=False)
                zip_file.writestr(f"{filename_base}_employee_movements.csv", csv_buffer.getvalue())
            
            # CSV 3: Salary Changes
            salary_changes_data = []
            for emp in data['analysis_sheets']['salary_changes']['detailed_changes']:
                for change in emp['comparison_changes']:
                    salary_changes_data.append({
                        'Employee ID': emp['employee_id'],
                        'Employee Name': emp['employee_name'],
                        'Department': emp['department'],
                        'Designation': emp['designation'],
                        'Comparison Run': change['run_name'],
                        'Base Net Salary': emp['base_salary_info']['net_salary'],
                        'New Net Salary': change['new_salary_info']['net_salary'],
                        'Salary Change': change['salary_change'],
                        'Percentage Change': change['percentage_change']
                    })
            
            if salary_changes_data:
                df_salary_changes = pd.DataFrame(salary_changes_data)
                csv_buffer = io.StringIO()
                df_salary_changes.to_csv(csv_buffer, index=False)
                zip_file.writestr(f"{filename_base}_salary_changes.csv", csv_buffer.getvalue())
            
            # CSV 4: Cost Analysis
            cost_data = []
            base_costs = data['analysis_sheets']['cost_analysis']['base_costs']
            cost_data.append({
                'Run Type': 'Base Run',
                'Total Employees': base_costs['total_employees'],
                'Total Gross Salary': base_costs['total_gross_salary'],
                'Total Net Salary': base_costs['total_net_salary'],
                'Total Deductions': base_costs['total_deductions'],
                'Total Tax Deductions': base_costs['total_tax_deductions'],
                'Total Allowances': base_costs['total_allowances'],
                'Total Bonuses': base_costs['total_bonuses']
            })
            
            for comp_cost in data['analysis_sheets']['cost_analysis']['comparison_costs']:
                cost_data.append({
                    'Run Type': 'Comparison Run',
                    'Run Name': comp_cost['run_name'],
                    'Total Employees': comp_cost['costs']['total_employees'],
                    'Total Gross Salary': comp_cost['costs']['total_gross_salary'],
                    'Total Net Salary': comp_cost['costs']['total_net_salary'],
                    'Total Deductions': comp_cost['costs']['total_deductions'],
                    'Total Tax Deductions': comp_cost['costs']['total_tax_deductions'],
                    'Total Allowances': comp_cost['costs']['total_allowances'],
                    'Total Bonuses': comp_cost['costs']['total_bonuses'],
                    'Gross Salary Change': comp_cost['cost_changes']['gross_salary_change'],
                    'Net Salary Change': comp_cost['cost_changes']['net_salary_change'],
                    'Deduction Change': comp_cost['cost_changes']['deduction_change'],
                    'Tax Change': comp_cost['cost_changes']['tax_change']
                })
            
            df_costs = pd.DataFrame(cost_data)
            csv_buffer = io.StringIO()
            df_costs.to_csv(csv_buffer, index=False)
            zip_file.writestr(f"{filename_base}_cost_analysis.csv", csv_buffer.getvalue())
            
            # CSV 5: Department Analysis (if available)
            if 'department_analysis' in data['analysis_sheets']:
                dept_data = []
                for dept in data['analysis_sheets']['department_analysis']['departments']:
                    base_metrics = dept['base_metrics']
                    dept_row = {
                        'Department': dept['department_name'],
                        'Base Employee Count': base_metrics['employee_count'],
                        'Base Total Gross': base_metrics['total_gross_salary'],
                        'Base Average Gross': base_metrics['average_gross_salary']
                    }
                    
                    # Add comparison metrics
                    for comp_metric in dept['comparison_metrics']:
                        prefix = f"{comp_metric['run_name']}_"
                        dept_row.update({
                            f"{prefix}Employee Count": comp_metric['employee_count'],
                            f"{prefix}Total Gross": comp_metric['total_gross_salary'],
                            f"{prefix}Average Gross": comp_metric['average_gross_salary'],
                            f"{prefix}Count Change": comp_metric['changes_from_base']['employee_count_change'],
                            f"{prefix}Gross Change": comp_metric['changes_from_base']['total_gross_change']
                        })
                    
                    dept_data.append(dept_row)
                
                if dept_data:
                    df_dept = pd.DataFrame(dept_data)
                    csv_buffer = io.StringIO()
                    df_dept.to_csv(csv_buffer, index=False)
                    zip_file.writestr(f"{filename_base}_department_analysis.csv", csv_buffer.getvalue())
        
        zip_buffer.seek(0)
        
        response = HttpResponse(zip_buffer.getvalue(), content_type='application/zip')
        response['Content-Disposition'] = f'attachment; filename="{filename_base}.zip"'
        
        return response


    @action(detail=False, methods=['get'])
    def export_payroll_doc(self, request):
        """Export individual payroll statements as PDF or Excel files"""
        try:
            # Get parameters
            month = request.query_params.get('month')
            year = request.query_params.get('year')
            company_id = request.query_params.get('company')
            location_id = request.query_params.get('location')
            department_id = request.query_params.get('department')
            employee_id = request.query_params.get('employee_id')
            file_format = request.query_params.get('file_format', 'pdf')
            
            # Validate required parameters
            if not all([month, year, company_id]):
                return Response(
                    {"error": "month, year, and company parameters are required"},
                    status=status.HTTP_400_BAD_REQUEST
                )
            
            if file_format not in ['pdf', 'excel']:
                return Response(
                    {"error": "file_format must be either 'pdf' or 'excel'"},
                    status=status.HTTP_400_BAD_REQUEST
                )
            
            
            try:
                month = int(month)
                year = int(year)
                if month < 1 or month > 12:
                    raise ValueError()
            except ValueError:
                return Response(
                    {"error": "Invalid month or year format"},
                    status=status.HTTP_400_BAD_REQUEST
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
            
            # Build query for payroll records
            query = Q(
                payroll_run__company=company,
                payroll_run__pay_period__start_date__year=year,
                payroll_run__pay_period__start_date__month=month
            )
            
            # Filter by location if provided
            if location_id:
                try:
                    location = CompanyLocation.objects.get(id=location_id, company=company)
                    if location not in user_locations:
                        return Response(
                            {"error": "You don't have access to this location"},
                            status=status.HTTP_403_FORBIDDEN
                        )
                    query &= Q(employee__employee_working_location=location)
                except CompanyLocation.DoesNotExist:
                    return Response(
                        {"error": "Location not found"},
                        status=status.HTTP_404_NOT_FOUND
                    )
            
            # Filter by department if provided
            if department_id:
                try:
                    department = CompanyDepartment.objects.get(id=department_id, company=company)
                    query &= Q(employee__employee_department=department)
                except CompanyDepartment.DoesNotExist:
                    return Response(
                        {"error": "Department not found"},
                        status=status.HTTP_404_NOT_FOUND
                    )
            
            # Filter by employee if provided
            if employee_id:
                query &= Q(employee__employee_id=employee_id)
            
            # Get payroll records
            payroll_records = PayrollRecord.objects.filter(query).select_related(
                'employee',
                'payroll_run',
                'payroll_run__pay_period'
            ).prefetch_related('line_items')
            
            if not payroll_records.exists():
                return Response(
                    {"error": "No payroll records found for the specified criteria"},
                    status=status.HTTP_404_NOT_FOUND
                )
            
            def generate_pdf_payroll(context):
                """Generate PDF payroll statement with simple, clean design"""
                from reportlab.lib.pagesizes import letter, A4
                from reportlab.platypus import SimpleDocTemplate, Table, TableStyle, Paragraph, Spacer, Image
                import requests
                from PIL import Image as PILImage
                from reportlab.lib.styles import getSampleStyleSheet
                from reportlab.lib import colors
                from reportlab.lib.units import inch
                import io
                
                buffer = io.BytesIO()
                doc = SimpleDocTemplate(buffer, pagesize=A4, 
                                    rightMargin=30, leftMargin=30, topMargin=30, bottomMargin=30)
                
                elements = []

                if context.get('company_logo'):
                    try:
                        logo_path = context['company_logo']
                        if logo_path.startswith('http'):
                            # Download image from URL
                            response = requests.get(logo_path)
                            response.raise_for_status()
                            
                            # Create BytesIO object from response content
                            img_buffer = io.BytesIO(response.content)
                            
                            # Use the buffer for ReportLab Image
                            logo = Image(img_buffer, width=2*inch, height=2*inch)
                        else:
                            # Local file path
                            logo = Image(logo_path, width=2*inch, height=2*inch)
                            
                        logo.hAlign = 'CENTER'
                        elements.append(logo)
                        elements.append(Spacer(1, 12))  # Add some space after logo
                    except Exception as e:
                        print(f"Logo loading failed: {e}")
                        pass  # If logo fails to load, continue without it
                
                # Company Header - Blue background like the image
                header_data = [[context['company_name']]]
                header_table = Table(header_data, colWidths=[7.5*inch])
                header_table.setStyle(TableStyle([
                    ('FONTNAME', (0, 0), (-1, -1), 'Helvetica-Bold'),
                    ('FONTSIZE', (0, 0), (-1, -1), 16),
                    ('BACKGROUND', (0, 0), (-1, -1), colors.green),  # Blue like image
                    ('TEXTCOLOR', (0, 0), (-1, -1), colors.white),
                    ('ALIGN', (0, 0), (-1, -1), 'CENTER'),
                    ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
                    ('TOPPADDING', (0, 0), (-1, -1), 12),
                    ('BOTTOMPADDING', (0, 0), (-1, -1), 12),
                    ('GRID', (0, 0), (-1, -1), 1, colors.black),
                ]))
                elements.append(header_table)
                
                # Title - Gray background like the image
                title_data = [[f"Salary Calculation Sheet for {context['month_year']}"]]
                title_table = Table(title_data, colWidths=[7.5*inch])
                title_table.setStyle(TableStyle([
                    ('FONTNAME', (0, 0), (-1, -1), 'Helvetica-Bold'),
                    ('FONTSIZE', (0, 0), (-1, -1), 11),
                    ('BACKGROUND', (0, 0), (-1, -1), colors.Color(0.9, 0.9, 0.9)),  # Light gray
                    ('TEXTCOLOR', (0, 0), (-1, -1), colors.black),
                    ('ALIGN', (0, 0), (-1, -1), 'CENTER'),
                    ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
                    ('TOPPADDING', (0, 0), (-1, -1), 8),
                    ('BOTTOMPADDING', (0, 0), (-1, -1), 8),
                    ('GRID', (0, 0), (-1, -1), 1, colors.black),
                ]))
                elements.append(title_table)
                
                # Employee Information
                emp_data = [
                    ['ID No', ':', context['employee_id']],
                    ['Name of Employee', ':', context['employee_name']],
                    ['Designation', ':', context['designation']],
                ]
                
                emp_table = Table(emp_data, colWidths=[2.5*inch, 0.3*inch, 4.7*inch])
                emp_table.setStyle(TableStyle([
                    ('FONTNAME', (0, 0), (-1, -1), 'Helvetica'),
                    ('FONTSIZE', (0, 0), (-1, -1), 10),
                    ('FONTNAME', (0, 0), (0, -1), 'Helvetica-Bold'),  # First column bold
                    ('GRID', (0, 0), (-1, -1), 1, colors.black),
                    ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
                    ('LEFTPADDING', (0, 0), (-1, -1), 6),
                    ('RIGHTPADDING', (0, 0), (-1, -1), 6),
                    ('TOPPADDING', (0, 0), (-1, -1), 4),
                    ('BOTTOMPADDING', (0, 0), (-1, -1), 4),
                ]))
                elements.append(emp_table)
                
                # Leave Information
                leave_data = [
                    ['Casual Leave', str(context['attendance'].get('casual_leave', 0))],
                    ['Sick Leave', str(context['attendance'].get('sick_leave', 0))],
                    ['Absent /Non duty days', str(context['attendance']['absent_days'])],
                    ['Annual Leave', str(context['attendance']['leave_days'])],
                    ['Deduction Day', str(context['attendance'].get('deduction_days', 0))],
                ]
                
                leave_table = Table(leave_data, colWidths=[5.5*inch, 2*inch])
                leave_table.setStyle(TableStyle([
                    ('FONTNAME', (0, 0), (-1, -1), 'Helvetica'),
                    ('FONTSIZE', (0, 0), (-1, -1), 10),
                    ('FONTNAME', (0, 0), (0, -1), 'Helvetica-Bold'),
                    ('GRID', (0, 0), (-1, -1), 1, colors.black),
                    ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
                    ('ALIGN', (1, 0), (1, -1), 'CENTER'),
                    ('LEFTPADDING', (0, 0), (-1, -1), 6),
                    ('RIGHTPADDING', (0, 0), (-1, -1), 6),
                    ('TOPPADDING', (0, 0), (-1, -1), 4),
                    ('BOTTOMPADDING', (0, 0), (-1, -1), 4),
                ]))
                elements.append(leave_table)
                
                # Salary & Allowances Header
                sal_header_data = [['Gross Salary & Allowances', f"{float(context['gross_salary']):,.0f}"]]
                sal_header_table = Table(sal_header_data, colWidths=[5.5*inch, 2*inch])
                sal_header_table.setStyle(TableStyle([
                    ('FONTNAME', (0, 0), (-1, -1), 'Helvetica-Bold'),
                    ('FONTSIZE', (0, 0), (-1, -1), 10),
                    ('BACKGROUND', (0, 0), (-1, -1), colors.Color(0.9, 0.9, 0.9)),
                    ('GRID', (0, 0), (-1, -1), 1, colors.black),
                    ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
                    ('ALIGN', (1, 0), (1, -1), 'RIGHT'),
                    ('LEFTPADDING', (0, 0), (-1, -1), 6),
                    ('RIGHTPADDING', (0, 0), (-1, -1), 6),
                    ('TOPPADDING', (0, 0), (-1, -1), 4),
                    ('BOTTOMPADDING', (0, 0), (-1, -1), 4),
                ]))
                elements.append(sal_header_table)
                
                # Particulars Header
                particulars_header_data = [['Particulars', 'Amount BDT']]
                particulars_header_table = Table(particulars_header_data, colWidths=[5.5*inch, 2*inch])
                particulars_header_table.setStyle(TableStyle([
                    ('FONTNAME', (0, 0), (-1, -1), 'Helvetica-Bold'),
                    ('FONTSIZE', (0, 0), (-1, -1), 11),
                    ('BACKGROUND', (0, 0), (-1, -1), colors.Color(0.9, 0.9, 0.9)),
                    ('GRID', (0, 0), (-1, -1), 1, colors.black),
                    ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
                    ('ALIGN', (0, 0), (-1, -1), 'CENTER'),
                    ('LEFTPADDING', (0, 0), (-1, -1), 6),
                    ('RIGHTPADDING', (0, 0), (-1, -1), 6),
                    ('TOPPADDING', (0, 0), (-1, -1), 6),
                    ('BOTTOMPADDING', (0, 0), (-1, -1), 6),
                ]))
                elements.append(particulars_header_table)
                
                # Salary details (without header row)
                sal_data = []
                
                # Base salary
                sal_data.append(['Base Salary', f"{float(context['base_salary']):,.0f}"])
                
                # Allowances
                for allowance in context['allowances']:
                    sal_data.append([allowance['description'], f"{float(allowance['amount']):,.0f}"])
                
                # Overtime
                for overtime in context['overtime']:
                    sal_data.append([overtime['description'], f"{float(overtime['amount']):,.0f}"])
                
                # Bonuses
                for bonus in context['bonuses']:
                    sal_data.append([bonus['description'], f"{float(bonus['amount']):,.0f}"])
                
                # Only create salary details table if there are items
                if sal_data:
                    sal_table = Table(sal_data, colWidths=[5.5*inch, 2*inch])
                    sal_table.setStyle(TableStyle([
                        ('FONTNAME', (0, 0), (-1, -1), 'Helvetica'),
                        ('FONTSIZE', (0, 0), (-1, -1), 10),
                        ('GRID', (0, 0), (-1, -1), 1, colors.black),
                        ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
                        ('ALIGN', (1, 0), (1, -1), 'RIGHT'),
                        ('LEFTPADDING', (0, 0), (-1, -1), 6),
                        ('RIGHTPADDING', (0, 0), (-1, -1), 6),
                        ('TOPPADDING', (0, 0), (-1, -1), 4),
                        ('BOTTOMPADDING', (0, 0), (-1, -1), 4),
                    ]))
                    elements.append(sal_table)
                
                # Total Salary row
                total_sal_data = [['Total Salary', f"{float(context['gross_salary']):,.0f}"]]
                total_sal_table = Table(total_sal_data, colWidths=[5.5*inch, 2*inch])
                total_sal_table.setStyle(TableStyle([
                    ('FONTNAME', (0, 0), (-1, -1), 'Helvetica-Bold'),
                    ('FONTSIZE', (0, 0), (-1, -1), 11),
                    ('FONTSIZE', (1, 0), (1, -1), 10),
                    ('BACKGROUND', (0, 0), (-1, -1), colors.Color(0.9, 0.9, 0.9)),
                    ('GRID', (0, 0), (-1, -1), 1, colors.black),
                    ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
                    ('ALIGN', (0, 0), (-1, -1), 'CENTER'),
                    ('ALIGN', (1, 0), (1, -1), 'RIGHT'),
                    ('LEFTPADDING', (0, 0), (-1, -1), 6),
                    ('RIGHTPADDING', (0, 0), (-1, -1), 6),
                    ('TOPPADDING', (0, 0), (-1, -1), 6),
                    ('BOTTOMPADDING', (0, 0), (-1, -1), 6),
                ]))
                elements.append(total_sal_table)
                
                # Deductions Header
                deduction_header_data = [['Deduction', 'Amount BDT']]
                deduction_header_table = Table(deduction_header_data, colWidths=[5.5*inch, 2*inch])
                deduction_header_table.setStyle(TableStyle([
                    ('FONTNAME', (0, 0), (-1, -1), 'Helvetica-Bold'),
                    ('FONTSIZE', (0, 0), (-1, -1), 11),
                    ('BACKGROUND', (0, 0), (-1, -1), colors.Color(0.9, 0.9, 0.9)),
                    ('GRID', (0, 0), (-1, -1), 1, colors.black),
                    ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
                    ('ALIGN', (0, 0), (-1, -1), 'CENTER'),
                    ('LEFTPADDING', (0, 0), (-1, -1), 6),
                    ('RIGHTPADDING', (0, 0), (-1, -1), 6),
                    ('TOPPADDING', (0, 0), (-1, -1), 6),
                    ('BOTTOMPADDING', (0, 0), (-1, -1), 6),
                ]))
                elements.append(deduction_header_table)
                
                # Deduction details (without header row)
                ded_data = []
                
                # Regular deductions
                for deduction in context['deductions']:
                    ded_data.append([deduction['description'], f"{float(deduction['amount']):,.0f}"])
                
                # Loan deductions
                for loan in context['loan_deductions']:
                    ded_data.append([f"{loan['description']}", f"{float(loan['amount']):,.0f}"])
                
                # Advance deductions
                for advance in context['advance_deductions']:
                    ded_data.append([f"{advance['description']}", f"{float(advance['amount']):,.0f}"])
                
                # Tax deductions
                if float(context['tax_deductions']) > 0:
                    ded_data.append(['TAX', f"{float(context['tax_deductions']):,.0f}"])
                
                # Only create deduction details table if there are deductions
                if ded_data:
                    ded_table = Table(ded_data, colWidths=[5.5*inch, 2*inch])
                    ded_table.setStyle(TableStyle([
                        ('FONTNAME', (0, 0), (-1, -1), 'Helvetica'),
                        ('FONTSIZE', (0, 0), (-1, -1), 10),
                        ('GRID', (0, 0), (-1, -1), 1, colors.black),
                        ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
                        ('ALIGN', (1, 0), (1, -1), 'RIGHT'),
                        ('LEFTPADDING', (0, 0), (-1, -1), 6),
                        ('RIGHTPADDING', (0, 0), (-1, -1), 6),
                        ('TOPPADDING', (0, 0), (-1, -1), 4),
                        ('BOTTOMPADDING', (0, 0), (-1, -1), 4),
                    ]))
                    elements.append(ded_table)
                
                # Total Deduction row
                total_ded_data = [['Total Deduction', f"{float(context['total_deductions']):,.0f}"]]
                total_ded_table = Table(total_ded_data, colWidths=[5.5*inch, 2*inch])
                total_ded_table.setStyle(TableStyle([
                    ('FONTNAME', (0, 0), (-1, -1), 'Helvetica'),
                    ('FONTSIZE', (0, 0), (-1, -1), 10),
                    ('GRID', (0, 0), (-1, -1), 1, colors.black),
                    ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
                    ('ALIGN', (1, 0), (1, -1), 'RIGHT'),
                    ('LEFTPADDING', (0, 0), (-1, -1), 6),
                    ('RIGHTPADDING', (0, 0), (-1, -1), 6),
                    ('TOPPADDING', (0, 0), (-1, -1), 4),
                    ('BOTTOMPADDING', (0, 0), (-1, -1), 4),
                ]))
                elements.append(total_ded_table)
                
                # Net Payment
                net_data = [['Net Payment', f"{float(context['net_salary']):,.0f}"]]
                net_table = Table(net_data, colWidths=[5.5*inch, 2*inch])
                net_table.setStyle(TableStyle([
                    ('FONTNAME', (0, 0), (-1, -1), 'Helvetica-Bold'),
                    ('FONTSIZE', (0, 0), (-1, -1), 11),
                    ('FONTSIZE', (1, 0), (1, -1), 10),
                    ('BACKGROUND', (0, 0), (-1, -1), colors.Color(0.9, 0.9, 0.9)),
                    ('GRID', (0, 0), (-1, -1), 1, colors.black),
                    ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
                    ('ALIGN', (0, 0), (-1, -1), 'CENTER'),
                    ('ALIGN', (1, 0), (1, -1), 'RIGHT'),
                    ('LEFTPADDING', (0, 0), (-1, -1), 6),
                    ('RIGHTPADDING', (0, 0), (-1, -1), 6),
                    ('TOPPADDING', (0, 0), (-1, -1), 8),
                    ('BOTTOMPADDING', (0, 0), (-1, -1), 8),
                ]))
                elements.append(net_table)
                
                # Build PDF
                doc.build(elements)
                
                buffer.seek(0)
                return buffer.getvalue()
            
            def generate_excel_payroll(context):
                import openpyxl
                from openpyxl.styles import Font, Alignment, Border, Side, PatternFill
                from openpyxl.utils import get_column_letter
                
                wb = openpyxl.Workbook()
                ws = wb.active
                ws.title = "Payroll Statement"
                
                # Define styles
                title_font = Font(bold=True, size=16, color="FFFFFF")
                header_font = Font(bold=True, size=12, color="000000")
                bold_font = Font(bold=True, size=10)
                normal_font = Font(size=10)
                
                # Colors
                blue_fill = PatternFill(start_color="3366CC", end_color="3366CC", fill_type="solid")
                gray_fill = PatternFill(start_color="E6E6E6", end_color="E6E6E6", fill_type="solid")
                
                # Borders
                border = Border(
                    left=Side(style='thin', color='000000'),
                    right=Side(style='thin', color='000000'),
                    top=Side(style='thin', color='000000'),
                    bottom=Side(style='thin', color='000000')
                )
                
                # Alignments
                center_align = Alignment(horizontal='center', vertical='center')
                left_align = Alignment(horizontal='left', vertical='center')
                right_align = Alignment(horizontal='right', vertical='center')
                
                row = 2  # Start with padding
                
                # Company Header
                ws.merge_cells(f'B{row}:C{row}')
                ws[f'B{row}'] = context['company_name']
                ws[f'B{row}'].font = title_font
                ws[f'B{row}'].alignment = center_align
                ws[f'B{row}'].fill = blue_fill
                ws[f'B{row}'].border = border
                ws[f'C{row}'].border = border
                row += 1
                
                # Title
                ws.merge_cells(f'B{row}:C{row}')
                ws[f'B{row}'] = f"Salary Calculation Sheet for {context['month_year']}"
                ws[f'B{row}'].font = header_font
                ws[f'B{row}'].alignment = center_align
                ws[f'B{row}'].fill = gray_fill
                ws[f'B{row}'].border = border
                ws[f'C{row}'].border = border
                row += 2  # Gap between sections
                
                # Employee Information Section
                employee_info = [
                    ('ID No:', context['employee_id']),
                    ('Name of Employee:', context['employee_name']),
                    ('Designation:', context['designation']),
                    ('Department:', context['department']),
                    ('Bank Name:', context['bank_name']),
                    ('Account No:', context['account_number'])
                ]
                
                for label, value in employee_info:
                    ws[f'B{row}'] = label
                    ws[f'B{row}'].font = bold_font
                    ws[f'B{row}'].alignment = left_align
                    ws[f'B{row}'].border = border
                    
                    ws[f'C{row}'] = value
                    ws[f'C{row}'].font = normal_font
                    ws[f'C{row}'].alignment = left_align
                    ws[f'C{row}'].border = border
                    row += 1
                
                row += 1  # Gap between sections

                ws.merge_cells(f'B{row}:C{row}')
                ws[f'B{row}'] = f"Attendance Summary"
                ws[f'B{row}'].font = header_font
                ws[f'B{row}'].alignment = center_align
                ws[f'B{row}'].fill = gray_fill
                ws[f'B{row}'].border = border
                ws[f'C{row}'].border = border
                row += 1 
                
                # Attendance Summary Section
                attendance_data = [
                    ('Present Days:', context['attendance']['present_days']),
                    ('Late Days:', context['attendance']['late_days']),
                    ('Half Days:', context['attendance']['half_days']),
                    ('Absent Days:', context['attendance']['absent_days']),
                    ('Leave Days:', context['attendance']['leave_days']),
                    ('Total Working Days:', context['total_working_days'])
                ]
                
                for label, value in attendance_data:
                    ws[f'B{row}'] = label
                    ws[f'B{row}'].font = bold_font if 'Total' in label else normal_font
                    ws[f'B{row}'].alignment = left_align
                    ws[f'B{row}'].border = border
                    
                    ws[f'C{row}'] = str(value)
                    ws[f'C{row}'].font = bold_font if 'Total' in label else normal_font
                    ws[f'C{row}'].alignment = right_align
                    ws[f'C{row}'].border = border
                    row += 1
                
                row += 1  # Gap between sections
                
                ws.merge_cells(f'B{row}:C{row}')
                ws[f'B{row}'] = f"Salary Components"
                ws[f'B{row}'].font = header_font
                ws[f'B{row}'].alignment = center_align
                ws[f'B{row}'].fill = gray_fill
                ws[f'B{row}'].border = border
                ws[f'C{row}'].border = border
                row += 1 

                # Salary Components Header
                ws[f'B{row}'] = "Particulars"
                ws[f'B{row}'].font = bold_font
                ws[f'B{row}'].alignment = center_align
                ws[f'B{row}'].fill = gray_fill
                ws[f'B{row}'].border = border
                
                ws[f'C{row}'] = "Amount (BDT)"
                ws[f'C{row}'].font = bold_font
                ws[f'C{row}'].alignment = center_align
                ws[f'C{row}'].fill = gray_fill
                ws[f'C{row}'].border = border
                row += 1
                
                # Base Salary
                ws[f'B{row}'] = "Base Salary"
                ws[f'B{row}'].font = normal_font
                ws[f'B{row}'].alignment = left_align
                ws[f'B{row}'].border = border
                
                ws[f'C{row}'] = float(context['base_salary'])
                ws[f'C{row}'].font = normal_font
                ws[f'C{row}'].alignment = right_align
                ws[f'C{row}'].border = border
                row += 1
                
                # Allowances
                for allowance in context['allowances']:
                    ws[f'B{row}'] = allowance['description']
                    ws[f'B{row}'].font = normal_font
                    ws[f'B{row}'].alignment = left_align
                    ws[f'B{row}'].border = border
                    
                    ws[f'C{row}'] = float(allowance['amount'])
                    ws[f'C{row}'].font = normal_font
                    ws[f'C{row}'].alignment = right_align
                    ws[f'C{row}'].border = border
                    row += 1
                
                # Overtime
                for overtime in context['overtime']:
                    ws[f'B{row}'] = overtime['description']
                    ws[f'B{row}'].font = normal_font
                    ws[f'B{row}'].alignment = left_align
                    ws[f'B{row}'].border = border
                    
                    ws[f'C{row}'] = float(overtime['amount'])
                    ws[f'C{row}'].font = normal_font
                    ws[f'C{row}'].alignment = right_align
                    ws[f'C{row}'].border = border
                    row += 1
                
                # Bonuses
                for bonus in context['bonuses']:
                    ws[f'B{row}'] = bonus['description']
                    ws[f'B{row}'].font = normal_font
                    ws[f'B{row}'].alignment = left_align
                    ws[f'B{row}'].border = border
                    
                    ws[f'C{row}'] = float(bonus['amount'])
                    ws[f'C{row}'].font = normal_font
                    ws[f'C{row}'].alignment = right_align
                    ws[f'C{row}'].border = border
                    row += 1
                
                # Gross Salary
                ws[f'B{row}'] = "Gross Salary"
                ws[f'B{row}'].font = bold_font
                ws[f'B{row}'].alignment = left_align
                ws[f'B{row}'].fill = gray_fill
                ws[f'B{row}'].border = border
                
                ws[f'C{row}'] = float(context['gross_salary'])
                ws[f'C{row}'].font = bold_font
                ws[f'C{row}'].alignment = right_align
                ws[f'C{row}'].fill = gray_fill
                ws[f'C{row}'].border = border
                row += 2  # Gap between sections

                ws.merge_cells(f'B{row}:C{row}')
                ws[f'B{row}'] = f"Deductions"
                ws[f'B{row}'].font = header_font
                ws[f'B{row}'].alignment = center_align
                ws[f'B{row}'].fill = gray_fill
                ws[f'B{row}'].border = border
                ws[f'C{row}'].border = border
                row += 1 
                
                # Deductions Header
                ws[f'B{row}'] = "Deductions"
                ws[f'B{row}'].font = bold_font
                ws[f'B{row}'].alignment = center_align
                ws[f'B{row}'].fill = gray_fill
                ws[f'B{row}'].border = border
                
                ws[f'C{row}'] = "Amount (BDT)"
                ws[f'C{row}'].font = bold_font
                ws[f'C{row}'].alignment = center_align
                ws[f'C{row}'].fill = gray_fill
                ws[f'C{row}'].border = border
                row += 1
                
                # Regular deductions
                for deduction in context['deductions']:
                    ws[f'B{row}'] = deduction['description']
                    ws[f'B{row}'].font = normal_font
                    ws[f'B{row}'].alignment = left_align
                    ws[f'B{row}'].border = border
                    
                    ws[f'C{row}'] = float(deduction['amount'])
                    ws[f'C{row}'].font = normal_font
                    ws[f'C{row}'].alignment = right_align
                    ws[f'C{row}'].border = border
                    row += 1
                
                # Loan deductions
                for loan in context['loan_deductions']:
                    ws[f'B{row}'] = f"Loan - {loan['description']}"
                    ws[f'B{row}'].font = normal_font
                    ws[f'B{row}'].alignment = left_align
                    ws[f'B{row}'].border = border
                    
                    ws[f'C{row}'] = float(loan['amount'])
                    ws[f'C{row}'].font = normal_font
                    ws[f'C{row}'].alignment = right_align
                    ws[f'C{row}'].border = border
                    row += 1
                
                # Advance deductions
                for advance in context['advance_deductions']:
                    ws[f'B{row}'] = f"Advance - {advance['description']}"
                    ws[f'B{row}'].font = normal_font
                    ws[f'B{row}'].alignment = left_align
                    ws[f'B{row}'].border = border
                    
                    ws[f'C{row}'] = float(advance['amount'])
                    ws[f'C{row}'].font = normal_font
                    ws[f'C{row}'].alignment = right_align
                    ws[f'C{row}'].border = border
                    row += 1
                
                # Tax deductions
                if context['tax_deductions'] > 0:
                    ws[f'B{row}'] = "Income Tax"
                    ws[f'B{row}'].font = normal_font
                    ws[f'B{row}'].alignment = left_align
                    ws[f'B{row}'].border = border
                    
                    ws[f'C{row}'] = float(context['tax_deductions'])
                    ws[f'C{row}'].font = normal_font
                    ws[f'C{row}'].alignment = right_align
                    ws[f'C{row}'].border = border
                    row += 1
                
                # Total Deductions
                ws[f'B{row}'] = "Total Deductions"
                ws[f'B{row}'].font = bold_font
                ws[f'B{row}'].alignment = left_align
                ws[f'B{row}'].fill = gray_fill
                ws[f'B{row}'].border = border
                
                ws[f'C{row}'] = float(context['total_deductions'])
                ws[f'C{row}'].font = bold_font
                ws[f'C{row}'].alignment = right_align
                ws[f'C{row}'].fill = gray_fill
                ws[f'C{row}'].border = border
                row += 2  # Gap between sections
                
                # Net Payment
                ws[f'B{row}'] = "Net Payment"
                ws[f'B{row}'].font = Font(bold=True, size=14)
                ws[f'B{row}'].alignment = center_align
                ws[f'B{row}'].fill = gray_fill
                ws[f'B{row}'].border = border
                
                ws[f'C{row}'] = float(context['net_salary'])
                ws[f'C{row}'].font = Font(bold=True, size=14)
                ws[f'C{row}'].alignment = right_align
                ws[f'C{row}'].fill = gray_fill
                ws[f'C{row}'].border = border
                row += 5  # Gap before signature
                
                # HR Signature (bottom right area)
                ws[f'C{row}'] = "HR Department"
                ws[f'C{row}'].font = bold_font
                ws[f'C{row}'].alignment = left_align
                ws[f'C{row}'].border = Border(top=Side(style='thin', color='000000'))
                row += 1
                
                ws[f'C{row}'] = context['hr_signature']
                ws[f'C{row}'].font = normal_font
                ws[f'C{row}'].alignment = left_align
                row += 1
                
                ws[f'C{row}'] = str(context['hr_name']) if context['hr_name'] else ''
                ws[f'C{row}'].font = normal_font
                ws[f'C{row}'].alignment = left_align
                
                # Set column widths for better presentation
                ws.column_dimensions['A'].width = 2   # Padding column
                ws.column_dimensions['B'].width = 35  # Description column
                ws.column_dimensions['C'].width = 18  # Amount column
                ws.column_dimensions['D'].width = 2   # Padding column
                
                return wb
            
            hr_designation = Designation.objects.filter(department__name='HR & Admin', company=company).order_by('-designation_weight').first()
            
            # If single employee, return single file
            if len(payroll_records) == 1:
                record = payroll_records.first()
                
                # Get attendance data
                attendance_data = PayrollUtils._get_attendance_breakdown(
                    record.employee, record.payroll_run.pay_period
                )
                
                # Get line items breakdown
                line_items_breakdown = PayrollUtils._get_line_items_breakdown(record)
                
                # Get bank details
                try:
                    bank_info = record.employee.employeebankinformation
                    bank_name = bank_info.bank_name or "Not Available"
                    account_number = bank_info.account_number or "Not Available"
                except:
                    bank_name = "Not Available"
                    account_number = "Not Available"
                
                context = {
                    'company_name': company.name,
                    'company_logo': request.build_absolute_uri(company.logo.url) if company.logo else '',
                    'month_year': record.payroll_run.pay_period.period_name,
                    'employee_id': record.employee.employee_id,
                    'employee_name': f"{record.employee.employee_first_name} {record.employee.employee_last_name}",
                    'designation': record.employee.employee_designation.title if record.employee.employee_designation else '',
                    'department': record.employee.employee_department.name if record.employee.employee_department else '',
                    'bank_name': bank_name,
                    'account_number': account_number,
                    'attendance': attendance_data,
                    'allowances': line_items_breakdown['allowances'],
                    'total_allowances': record.total_allowances,
                    'overtime': line_items_breakdown['overtime'],
                    'total_overtime': record.total_overtime,
                    'bonuses': line_items_breakdown['bonuses'],
                    'total_bonuses': record.total_bonuses,
                    'base_salary': record.base_salary,
                    'gross_salary': record.gross_salary,
                    'deductions': line_items_breakdown['deductions'],
                    'loan_deductions': line_items_breakdown['loan_deductions'],
                    'advance_deductions': line_items_breakdown['advance_deductions'],
                    'tax_deductions': record.tax_deductions,
                    'total_deductions': record.total_deductions,
                    'net_salary': record.net_salary,
                    'total_working_days': record.total_working_days,
                    'days_worked': record.days_worked,
                    'days_absent': record.days_absent,
                    'days_on_leave': record.days_on_leave,
                    'hr_signature': hr_designation.title if hr_designation else '',
                    'hr_name': EmployeeBasicInformation.objects.filter(employee_designation=hr_designation).first().employee_full_name(),
                }

                if file_format == 'pdf':
                    # Generate PDF using ReportLab instead of WeasyPrint
                    try:
                        pdf_content = generate_pdf_payroll(context)
                        
                        response = HttpResponse(pdf_content, content_type='application/pdf')
                        filename = f"payroll_statement_{record.employee.employee_id}_{calendar.month_name[month]}_{year}.pdf"
                        response['Content-Disposition'] = f'attachment; filename="{filename}"'
                        return response
                    except Exception as e:
                        return Response(
                            {"error": f"Failed to generate PDF: {str(e)}"},
                            status=status.HTTP_500_INTERNAL_SERVER_ERROR
                        )
                        
                else:  # Excel format
                    try:
                        wb = generate_excel_payroll(context)
                        
                        response = HttpResponse(content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet')
                        filename = f"payroll_statement_{record.employee.employee_id}_{calendar.month_name[month]}_{year}.xlsx"
                        response['Content-Disposition'] = f'attachment; filename="{filename}"'
                        wb.save(response)
                        return response
                    except Exception as e:
                        return Response(
                            {"error": f"Failed to generate Excel: {str(e)}"},
                            status=status.HTTP_500_INTERNAL_SERVER_ERROR
                        )
            
            else:
                # Multiple employees - create ZIP file
                import zipfile
                from io import BytesIO
                
                zip_buffer = BytesIO()
                
                with zipfile.ZipFile(zip_buffer, 'w', zipfile.ZIP_DEFLATED) as zip_file:
                    for record in payroll_records:
                        # Get data for each record
                        attendance_data = PayrollUtils._get_attendance_breakdown(
                            record.employee, record.payroll_run.pay_period
                        )
                        line_items_breakdown = PayrollUtils._get_line_items_breakdown(record)
                        
                        try:
                            bank_info = record.employee.employeebankinformation
                            bank_name = bank_info.bank_name or "Not Available"
                            account_number = bank_info.account_number or "Not Available"
                        except:
                            bank_name = "Not Available"
                            account_number = "Not Available"
                        
                        context = {
                            'company_name': company.name,
                            'company_logo': request.build_absolute_uri(company.logo.url) if company.logo else '',
                            'month_year': record.payroll_run.pay_period.period_name,
                            'employee_id': record.employee.employee_id,
                            'employee_name': f"{record.employee.employee_first_name} {record.employee.employee_last_name}",
                            'designation': record.employee.employee_designation.title if record.employee.employee_designation else '',
                            'department': record.employee.employee_department.name if record.employee.employee_department else '',
                            'bank_name': bank_name,
                            'account_number': account_number,
                            'attendance': attendance_data,
                            'allowances': line_items_breakdown['allowances'],
                            'total_allowances': record.total_allowances,
                            'overtime': line_items_breakdown['overtime'],
                            'total_overtime': record.total_overtime,
                            'bonuses': line_items_breakdown['bonuses'],
                            'total_bonuses': record.total_bonuses,
                            'base_salary': record.base_salary,
                            'gross_salary': record.gross_salary,
                            'deductions': line_items_breakdown['deductions'],
                            'loan_deductions': line_items_breakdown['loan_deductions'],
                            'advance_deductions': line_items_breakdown['advance_deductions'],
                            'tax_deductions': record.tax_deductions,
                            'total_deductions': record.total_deductions,
                            'net_salary': record.net_salary,
                            'total_working_days': record.total_working_days,
                            'days_worked': record.days_worked,
                            'days_absent': record.days_absent,
                            'days_on_leave': record.days_on_leave,
                            'hr_signature': hr_designation.title if hr_designation else '',
                            'hr_name': EmployeeBasicInformation.objects.filter(employee_designation=hr_designation).first(),
                        }
                        
                        if file_format == 'pdf':
                            try:
                                pdf_content = generate_pdf_payroll(context)
                                filename = f"payroll_statement_{record.employee.employee_id}_{calendar.month_name[month]}_{year}.pdf"
                                zip_file.writestr(filename, pdf_content)
                            except Exception as e:
                                # Log error for this employee but continue with others
                                continue
                        else:  # Excel
                            try:
                                wb = generate_excel_payroll(context)
                                excel_buffer = BytesIO()
                                wb.save(excel_buffer)
                                filename = f"payroll_statement_{record.employee.employee_id}_{calendar.month_name[month]}_{year}.xlsx"
                                zip_file.writestr(filename, excel_buffer.getvalue())
                            except Exception as e:
                                # Log error for this employee but continue with others
                                continue
                
                zip_buffer.seek(0)
                
                response = HttpResponse(zip_buffer.getvalue(), content_type='application/zip')
                file_ext = 'pdf' if file_format == 'pdf' else 'xlsx'
                zip_filename = f"payroll_statements_{company.name.replace(' ', '_')}_{calendar.month_name[month]}_{year}_{file_ext}.zip"
                response['Content-Disposition'] = f'attachment; filename="{zip_filename}"'
                
                return response
        
        except Exception as e:
            return Response(
                {"error": f"Failed to export payroll: {str(e)}"},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )

    def _export_tax_report_pdf(self, data, filename_base):
        """Export tax report as PDF focused on tax details only"""
        import io
        from reportlab.lib import colors
        from reportlab.lib.pagesizes import letter, landscape, A4
        from reportlab.platypus import SimpleDocTemplate, Table, TableStyle, Paragraph, Spacer, PageBreak
        from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
        from reportlab.lib.units import inch
        from reportlab.lib.enums import TA_CENTER, TA_LEFT, TA_RIGHT
        
        buffer = io.BytesIO()
        doc = SimpleDocTemplate(
            buffer, 
            pagesize=landscape(A4), 
            rightMargin=20, 
            leftMargin=20, 
            topMargin=30, 
            bottomMargin=30
        )
        
        elements = []
        styles = getSampleStyleSheet()
        
        # Custom styles
        title_style = ParagraphStyle(
            'CustomTitle',
            parent=styles['Heading1'],
            fontSize=20,
            spaceAfter=20,
            alignment=TA_CENTER,
            textColor=colors.black,
            fontName='Helvetica-Bold'
        )
        
        section_header_style = ParagraphStyle(
            'SectionHeader',
            parent=styles['Heading2'],
            fontSize=16,
            spaceAfter=15,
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
        
        # Title
        company_name = data['metadata']['company']['name']
        company = Company.objects.get(name=company_name)
        if company.logo and os.path.exists(company.logo.path):
            logo = Image(company.logo.path, width=150, height=150)
            logo.hAlign = 'LEFT'
        else:
            logo = Spacer(1, 60)
        
        title = Paragraph(f"{company_name.upper()}", title_style)
        sub_heading = Paragraph("Tax Deduction Report by Location", subtitle_style)
        info = Paragraph(str(data['payroll_name']), subtitle_style)

        header_table = Table(
            [[logo, title, '']],
            colWidths=[90, doc.width - 180, 90] 
        )

        header_table.setStyle(TableStyle([
            ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
            ('ALIGN', (1, 0), (1, 0), 'CENTER'),
            ('LEFTPADDING', (0, 0), (-1, -1), 0),
            ('RIGHTPADDING', (0, 0), (-1, -1), 0),
            ('TOPPADDING', (0, 0), (-1, -1), 0),
            ('BOTTOMPADDING', (0, 0), (-1, -1), 0),
        ]))

        elements.append(header_table)
        elements.append(Spacer(1, 5))
        elements.append(sub_heading)
        elements.append(info)
        elements.append(Spacer(1, 10))

        # Report metadata
        metadata_text = f"""
        <b>Generated:</b> {data['metadata']['generated_at']}<br/>
        <b>Report Type:</b> {data['metadata']['report_type']}<br/>
        <b>Company:</b> {company_name}<br/>
        """
        metadata = Paragraph(metadata_text, styles['Normal'])
        elements.append(metadata)
        elements.append(Spacer(1, 20))
        
        available_width = landscape(A4)[0] - 40
        
        # ===== COMPANY TAX SUMMARY =====
        section_title = Paragraph("Company Tax Summary", section_header_style)
        elements.append(section_title)
        elements.append(Spacer(1, 10))
        
        company_summary_data = [
            ['Tax Summary', 'Value'],
            ['Total Employees with Tax Deductions', str(data['company_totals']['total_employees_with_tax'])],
            ['Total Tax Deducted', f"{data['company_totals']['total_tax_deducted']:,.0f}"],
            ['Total Payroll Runs Analyzed', str(data['company_totals']['total_payroll_runs'])],
            ['Total Locations Analyzed', str(data['company_totals']['total_locations'])],
            ['Total Records Processed', str(data['company_totals']['total_records'])],
        ]
        
        company_summary_table = Table(company_summary_data, colWidths=[available_width * 0.7, available_width * 0.3])
        company_summary_table.setStyle(TableStyle([
            # Header
            ('BACKGROUND', (0, 0), (-1, 0), colors.green),
            ('TEXTCOLOR', (0, 0), (-1, 0), colors.white),
            ('FONTNAME', (0, 0), (-1, 0), 'Helvetica-Bold'),
            ('FONTSIZE', (0, 0), (-1, 0), 14),
            ('ALIGN', (0, 0), (-1, 0), 'CENTER'),
            
            # Data
            ('FONTNAME', (0, 1), (-1, -1), 'Helvetica-Bold'),
            ('FONTSIZE', (0, 1), (-1, -1), 11),
            ('ALIGN', (0, 1), (0, -1), 'LEFT'),
            ('ALIGN', (1, 1), (1, -1), 'RIGHT'),
            
            # Borders
            ('GRID', (0, 0), (-1, -1), 1, colors.black),
            ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
            ('TOPPADDING', (0, 0), (-1, -1), 10),
            ('BOTTOMPADDING', (0, 0), (-1, -1), 10),
            ('LEFTPADDING', (0, 0), (-1, -1), 10),
            ('RIGHTPADDING', (0, 0), (-1, -1), 10),
        ]))
        
        elements.append(company_summary_table)
        elements.append(Spacer(1, 20))
        
        # ===== LOCATION TAX SUMMARY =====
        section_title = Paragraph("Tax Summary by Location", section_header_style)
        elements.append(section_title)
        elements.append(Spacer(1, 10))
        
        # Calculate summary data for each location
        location_summary_data = [['Location', 'Total Employees', 'Total Tax Deducted']]
        
        for location in data['locations']:
            location_total_tax = location['location_totals']['total_tax_deducted']
            location_employee_count = location['location_totals']['total_employees_with_tax']
            
            location_summary_data.append([
                location['location_info']['name'],
                str(location_employee_count),
                f"{location_total_tax:,.0f}"
            ])
        
        # Add company totals row
        company_totals = data['company_totals']
        location_summary_data.append([
            'COMPANY TOTAL',
            str(company_totals['total_employees_with_tax']),
            f"{company_totals['total_tax_deducted']:,.0f}"
        ])
        
        # Create summary table
        location_col_widths = [
            available_width * 0.5,   # Location
            available_width * 0.25,  # Employees  
            available_width * 0.25   # Tax
        ]
        
        location_summary_table = Table(location_summary_data, colWidths=location_col_widths, repeatRows=1)
        location_summary_table.setStyle(TableStyle([
            # Header row
            ('BACKGROUND', (0, 0), (-1, 0), colors.green),
            ('TEXTCOLOR', (0, 0), (-1, 0), colors.white),
            ('FONTNAME', (0, 0), (-1, 0), 'Helvetica-Bold'),
            ('FONTSIZE', (0, 0), (-1, 0), 10),
            ('ALIGN', (0, 0), (-1, 0), 'CENTER'),
            
            # Data rows
            ('FONTNAME', (0, 1), (-1, -2), 'Helvetica'),
            ('FONTSIZE', (0, 1), (-1, -2), 9),
            ('ALIGN', (0, 1), (0, -2), 'LEFT'),  # Location names left-aligned
            ('ALIGN', (1, 1), (-1, -2), 'RIGHT'),  # Numbers right-aligned
            
            # Total row (last row)
            ('BACKGROUND', (0, -1), (-1, -1), colors.Color(0.9, 0.95, 1.0)),
            ('FONTNAME', (0, -1), (-1, -1), 'Helvetica-Bold'),
            ('FONTSIZE', (0, -1), (-1, -1), 10),
            ('ALIGN', (0, -1), (0, -1), 'CENTER'),
            ('ALIGN', (1, -1), (-1, -1), 'RIGHT'),
            
            # Borders and padding
            ('GRID', (0, 0), (-1, -1), 0.5, colors.black),
            ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
            ('TOPPADDING', (0, 0), (-1, -1), 8),
            ('BOTTOMPADDING', (0, 0), (-1, -1), 8),
            ('LEFTPADDING', (0, 0), (-1, -1), 6),
            ('RIGHTPADDING', (0, 0), (-1, -1), 6),
        ]))
        
        elements.append(location_summary_table)
        elements.append(PageBreak())
        
        # ===== DETAILED EMPLOYEE TAX LIST =====
        section_title = Paragraph("Employee Tax Details by Location", section_header_style)
        elements.append(section_title)
        elements.append(Spacer(1, 10))
        
        for location in data['locations']:
            location_name = location['location_info']['name']
            location_subtitle = Paragraph(f"Location: {location_name}", ParagraphStyle(
                'LocationSubtitle',
                parent=styles['Heading3'],
                fontSize=14,
                spaceAfter=10,
                alignment=TA_LEFT,
                textColor=colors.Color(0.2, 0.2, 0.6),
                fontName='Helvetica-Bold'
            ))
            elements.append(location_subtitle)
            
            # Collect all employees for this location
            all_employees = []
            for run in location['payroll_runs']:
                all_employees.extend(run['employees'])
            
            if not all_employees:
                elements.append(Paragraph("No tax data available for this location.", styles['Normal']))
                elements.append(Spacer(1, 20))
                continue
            
            # Employee details table
            emp_data = [['Employee ID', 'Employee Name', 'Department', 'Designation', 'Total Tax']]
            
            for emp in all_employees:
                emp_data.append([
                    str(emp['employee_id']),
                    emp['employee_name'][:25] + "..." if len(emp['employee_name']) > 25 else emp['employee_name'],
                    emp['department']['name'][:20] + "..." if emp['department']['name'] and len(emp['department']['name']) > 20 else (emp['department']['name'] or ''),
                    emp['designation']['title'][:20] + "..." if emp['designation']['title'] and len(emp['designation']['title']) > 20 else (emp['designation']['title'] or ''),
                    f"{emp['tax_details']['total_tax_deducted']:,.0f}"
                ])
            
            # Column widths for employee table
            emp_col_widths = [
                available_width * 0.15,  # Employee ID
                available_width * 0.30,  # Name  
                available_width * 0.20,  # Department
                available_width * 0.20,  # Designation
                available_width * 0.15   # Tax
            ]
            
            emp_table = Table(emp_data, colWidths=emp_col_widths, repeatRows=1)
            emp_table.setStyle(TableStyle([
                # Header
                ('BACKGROUND', (0, 0), (-1, 0), colors.green),
                ('TEXTCOLOR', (0, 0), (-1, 0), colors.white),
                ('FONTNAME', (0, 0), (-1, 0), 'Helvetica-Bold'),
                ('FONTSIZE', (0, 0), (-1, 0), 9),
                ('ALIGN', (0, 0), (-1, 0), 'CENTER'),
                
                # Data
                ('FONTNAME', (0, 1), (-1, -1), 'Helvetica'),
                ('FONTSIZE', (0, 1), (-1, -1), 8),
                ('ALIGN', (0, 1), (3, -1), 'LEFT'),  # First 4 columns left-aligned
                ('ALIGN', (4, 1), (-1, -1), 'RIGHT'),  # Last column right-aligned
                
                # Borders and formatting
                ('GRID', (0, 0), (-1, -1), 0.5, colors.black),
                ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
                ('TOPPADDING', (0, 0), (-1, -1), 4),
                ('BOTTOMPADDING', (0, 0), (-1, -1), 4),
                ('LEFTPADDING', (0, 0), (-1, -1), 3),
                ('RIGHTPADDING', (0, 0), (-1, -1), 3),
            ]))
            
            elements.append(emp_table)
            elements.append(Spacer(1, 15))
            
            # Location totals
            location_totals = location['location_totals']
            totals_text = f"""
            <b>Location Summary:</b><br/>
            Total Employees with Tax: {location_totals['total_employees_with_tax']}<br/>
            Total Tax Deducted: {location_totals['total_tax_deducted']:,.0f}<br/>
            """
            totals_para = Paragraph(totals_text, styles['Normal'])
            elements.append(totals_para)
            elements.append(Spacer(1, 20))
        
        # Footer
        elements.append(Spacer(1, 30))
        footer_text = f"""
        <i>This report was generated on {data['metadata']['generated_at']} by the Payroll Management System.<br/>
        Report contains tax deduction data grouped by location for {company_name}.</i>
        """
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
            import traceback
            traceback.print_exc()
            return None
        
        # Create response
        buffer.seek(0)
        response = HttpResponse(buffer.getvalue(), content_type='application/pdf')
        response['Content-Disposition'] = f'attachment; filename="{filename_base}.pdf"'
        response['Access-Control-Expose-Headers'] = 'Content-Disposition'
        
        return response

    
    @staticmethod
    def _export_location_excel(data, filename_base, totals_data, export_settings=None):
        """Export location report as Excel with enhanced visual formatting"""
        if export_settings is None:
            export_settings = {}
        
        df = pd.DataFrame(data)
        
        response = HttpResponse(
            content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'
        )
        response['Content-Disposition'] = f'attachment; filename="{filename_base}.xlsx"'
        
        with pd.ExcelWriter(response, engine='openpyxl') as writer:
            from openpyxl.styles import PatternFill, Font, Alignment, Border, Side
            from openpyxl.utils import get_column_letter
            
            # ===== LOCATION SUMMARY SHEET =====
            df.to_excel(writer, sheet_name='Location Summary', index=False)
            workbook = writer.book
            worksheet = writer.sheets['Location Summary']
            
            # Header styling
            header_fill = PatternFill(start_color='00B050', end_color='00B050', fill_type='solid')
            header_font = Font(color='FFFFFF', bold=True, size=12)
            center_align = Alignment(horizontal='center', vertical='center', wrap_text=True)
            thin_border = Border(
                left=Side(style="thin"), right=Side(style="thin"),
                top=Side(style="thin"), bottom=Side(style="thin")
            )
            
            # Apply header formatting
            for cell in worksheet[1]:
                cell.fill = header_fill
                cell.font = header_font
                cell.alignment = center_align
                cell.border = thin_border
            
            # Apply data formatting
            for row in worksheet.iter_rows(min_row=2, max_row=worksheet.max_row, max_col=worksheet.max_column):
                for cell in row:
                    cell.border = thin_border
                    cell.alignment = center_align
                    # Alternate row colors
                    if row[0].row % 2 == 0:
                        cell.fill = PatternFill(start_color='F8F9FA', end_color='F8F9FA', fill_type='solid')
            
            # Auto-adjust column widths
            for column in worksheet.columns:
                max_length = max(len(str(cell.value)) if cell.value is not None else 0 for cell in column)
                worksheet.column_dimensions[get_column_letter(column[0].column)].width = min(max_length + 3, 35)
            
            # Add summary section
            if totals_data:
                start_row = len(df) + 3
                
                # Company totals section
                worksheet[f'A{start_row}'] = 'COMPANY TOTALS'
                worksheet[f'A{start_row}'].font = Font(bold=True, size=14, color='000000')
                worksheet[f'A{start_row}'].fill = PatternFill(start_color='E8F1FF', end_color='E8F1FF', fill_type='solid')
                start_row += 2
                
                # Financial summary with conditional fields
                financial_summary = [
                    ('Total Locations:', totals_data['total_locations']),
                    ('Locations with Data:', totals_data['locations_with_data']),
                    ('Total Employees:', totals_data['total_employees']),
                    ('Total Gross Salary:', f"{totals_data['total_gross_salary']:,.0f}"),
                    ('Total Deductions:', f"{totals_data['total_deductions']:,.0f}"),
                    ('Total Net Salary:', f"{totals_data['total_net_salary']:,.0f}"),
                ]
                
                # Conditionally add summary rows
                if export_settings.get('tax_calculation_enabled', True):
                    financial_summary.append(('Total Tax Deductions:', f"{totals_data.get('total_tax_deductions', 0):,.0f}"))
                if export_settings.get('include_overtime', True):
                    financial_summary.extend([
                        ('Total Overtime Hours:', f"{PayrollRunViewSet.format_hours_minutes(totals_data.get('total_overtime_hours', 0))}"),
                        ('Total Overtime Amount:', f"{totals_data.get('total_overtime_amount', 0):,.0f}")
                    ])
                if export_settings.get('include_bonuses', True):
                    financial_summary.append(('Total Bonuses:', f"{totals_data.get('total_bonuses', 0):,.0f}"))
                if export_settings.get('include_loans', True):
                    financial_summary.append(('Total Loan Deductions:', f"{totals_data.get('total_loan_deductions', 0):,.0f}"))
                if export_settings.get('include_advances', True):
                    financial_summary.append(('Total Advance Deductions:', f"{totals_data.get('total_advance_deductions', 0):,.0f}"))
                
                for i, (label, value) in enumerate(financial_summary):
                    row_num = start_row + i
                    worksheet[f'A{row_num}'] = label
                    worksheet[f'B{row_num}'] = value
                    
                    # Style labels
                    worksheet[f'A{row_num}'].font = Font(bold=True)
                    worksheet[f'A{row_num}'].border = thin_border
                    worksheet[f'A{row_num}'].fill = PatternFill(start_color='F0F0F0', end_color='F0F0F0', fill_type='solid')
                    
                    # Style values
                    worksheet[f'B{row_num}'].border = thin_border
                    worksheet[f'B{row_num}'].alignment = Alignment(horizontal='right')
                    if isinstance(value, str) and ',' in str(value):
                        worksheet[f'B{row_num}'].number_format = '#,##0'
            
            # ===== DETAILED BREAKDOWN SHEET =====
            if totals_data and data:
                # Group data by location for detailed breakdown
                location_groups = {}
                for row in data:
                    location = row.get('Location Name', 'Unknown')
                    if location not in location_groups:
                        location_groups[location] = []
                    location_groups[location].append(row)
                
                # Create matrix-style breakdown
                breakdown_data = []
                
                # Build conditional metrics list
                base_metrics = [
                    'Total Employees', 'Total Gross Salary', 'Total Base Salary',
                    'Total Allowances', 'Total Deductions', 'Net Payable Salary'
                ]
                
                conditional_metrics = []
                if export_settings.get('include_bonuses', True):
                    conditional_metrics.append('Total Bonuses')
                if export_settings.get('include_overtime', True):
                    conditional_metrics.extend(['Total Overtime', 'Total Overtime Hours'])
                if export_settings.get('tax_calculation_enabled', True):
                    conditional_metrics.append('Total Tax Deductions')
                if export_settings.get('include_loans', True):
                    conditional_metrics.append('Total Loan Deductions')
                if export_settings.get('include_advances', True):
                    conditional_metrics.append('Total Advance Deductions')
                
                all_metrics = base_metrics + conditional_metrics
                
                # Header row
                header_row = ['Metrics'] + list(location_groups.keys()) + ['TOTAL']
                breakdown_data.append(header_row)
                
                # Data rows
                for metric in all_metrics:
                    row = [metric]
                    total_value = 0
                    
                    for location_name in location_groups.keys():
                        location_data = location_groups[location_name]
                        if metric == 'Total Employees':
                            value = location_data[0].get('Total Employees', 0) if location_data else 0
                        else:
                            # Map metric names to data fields
                            field_map = {
                                'Total Gross Salary': 'Total Gross Salary',
                                'Total Base Salary': 'Total Base Salary',
                                'Total Allowances': 'Total Allowances',
                                'Total Bonuses': 'Total Bonuses',
                                'Total Overtime': 'Total Overtime',
                                'Total Overtime Hours': 'Total Overtime Hours',
                                'Total Tax Deductions': 'Total Tax Deductions',
                                'Total Loan Deductions': 'Total Loan Deductions',
                                'Total Advance Deductions': 'Total Advance Deductions',
                                'Total Deductions': 'Total Deductions',
                                'Net Payable Salary': 'Net Payable Salary'
                            }
                            
                            field_name = field_map.get(metric, metric)
                            value = sum(row.get(field_name, 0) for row in location_data)
                        
                        row.append(value)
                        total_value += value
                    
                    row.append(total_value)
                    breakdown_data.append(row)
                
                # Create breakdown sheet
                breakdown_df = pd.DataFrame(breakdown_data[1:], columns=breakdown_data[0])
                breakdown_df.to_excel(writer, sheet_name='Location Breakdown', index=False)
                
                breakdown_ws = writer.sheets['Location Breakdown']
                
                # Enhanced styling for breakdown sheet
                for cell in breakdown_ws[1]:
                    cell.fill = PatternFill(start_color='00B050', end_color='00B050', fill_type='solid')
                    cell.font = Font(color='FFFFFF', bold=True, size=11)
                    cell.alignment = center_align
                    cell.border = thin_border
                
                # Style metrics column (first column)
                for row in range(2, len(breakdown_data) + 1):
                    breakdown_ws[f'A{row}'].font = Font(bold=True)
                    breakdown_ws[f'A{row}'].fill = PatternFill(start_color='E8F1FF', end_color='E8F1FF', fill_type='solid')
                    breakdown_ws[f'A{row}'].border = thin_border
                
                # Style total column (last column)
                last_col = get_column_letter(len(breakdown_data[0]))
                for row in range(2, len(breakdown_data) + 1):
                    breakdown_ws[f'{last_col}{row}'].font = Font(bold=True)
                    breakdown_ws[f'{last_col}{row}'].fill = PatternFill(start_color='FFE6CC', end_color='FFE6CC', fill_type='solid')
                    breakdown_ws[f'{last_col}{row}'].border = thin_border
                    breakdown_ws[f'{last_col}{row}'].number_format = '#,##0'
                
                # Format data cells
                for row in range(2, len(breakdown_data) + 1):
                    for col in range(2, len(breakdown_data[0])):  # Skip metrics and total columns
                        col_letter = get_column_letter(col)
                        breakdown_ws[f'{col_letter}{row}'].border = thin_border
                        breakdown_ws[f'{col_letter}{row}'].alignment = Alignment(horizontal='right')
                        breakdown_ws[f'{col_letter}{row}'].number_format = '#,##0'
                
                # Auto-adjust column widths
                for column in breakdown_ws.columns:
                    max_length = max(len(str(cell.value)) if cell.value is not None else 0 for cell in column)
                    breakdown_ws.column_dimensions[get_column_letter(column[0].column)].width = min(max_length + 2, 20)
        
        return response

    @staticmethod
    def _export_location_pdf(data, filename_base, totals_data, export_settings=None):
        """Export location report as PDF with better formatting"""
        import io
        from reportlab.lib import colors
        from reportlab.lib.pagesizes import A3, landscape
        from reportlab.platypus import SimpleDocTemplate, Table, TableStyle, Paragraph, Spacer, PageBreak
        from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
        from reportlab.lib.units import inch
        from reportlab.lib.enums import TA_CENTER, TA_LEFT, TA_RIGHT
        import pandas as pd
        from django.utils import timezone
        
        if export_settings is None:
            export_settings = {}
        
        buffer = io.BytesIO()
        page_size = landscape(A3)  # Use A3 for more space
        
        doc = SimpleDocTemplate(
            buffer, 
            pagesize=page_size, 
            rightMargin=10, 
            leftMargin=10, 
            topMargin=15, 
            bottomMargin=15
        )
        
        elements = []
        styles = getSampleStyleSheet()
        
        # Custom styles with smaller fonts
        title_style = ParagraphStyle(
            'CustomTitle',
            parent=styles['Heading1'],
            fontSize=18,
            spaceAfter=15,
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

        
        # Extract company name from data
        company_name = totals_data['company']
        company = Company.objects.get(name=company_name)
        if company.logo and os.path.exists(company.logo.path):
            logo = Image(company.logo.path, width=150, height=150)
            logo.hAlign = 'LEFT'
        else:
            logo = Spacer(1, 60)

        title = Paragraph(f"{company_name.upper()}", title_style)
        sub_heading = Paragraph("Location-wise Payroll Report", subtitle_style)
        info = Paragraph(str(totals_data['payroll_name']), subtitle_style)

        header_table = Table(
            [[logo, title, '']],
            colWidths=[90, doc.width - 180, 90] 
        )

        header_table.setStyle(TableStyle([
            ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
            ('ALIGN', (1, 0), (1, 0), 'CENTER'),
            ('LEFTPADDING', (0, 0), (-1, -1), 0),
            ('RIGHTPADDING', (0, 0), (-1, -1), 0),
            ('TOPPADDING', (0, 0), (-1, -1), 0),
            ('BOTTOMPADDING', (0, 0), (-1, -1), 0),
        ]))
        
        elements.append(header_table)
        elements.append(Spacer(1, 5))
        elements.append(sub_heading)
        elements.append(info)
        elements.append(Spacer(1, 10))
        # Calculate available width
        available_width = page_size[0] - 20
        
        # Report metadata
        export_date = timezone.now().strftime('%Y-%m-%d %H:%M:%S')
        metadata_text = f"""
        <b>Generated:</b> {export_date}<br/>
        <b>Total Locations:</b> {totals_data.get('total_locations', 0) if totals_data else len(set(row.get('Location Name', '') for row in data))}<br/>
        """
        metadata = Paragraph(metadata_text, styles['Normal'])
        elements.append(metadata)
        elements.append(Spacer(1, 15))
        
        # Executive Summary with conditional layout
        if totals_data:
            section_title = Paragraph("Executive Summary", section_header_style)
            elements.append(section_title)
            elements.append(Spacer(1, 8))
            
            # Create conditional summary data
            summary_data = [
                ['Metric', 'Value', 'Metric', 'Value'],
                ['Total Locations', str(totals_data['total_locations']), 
                'Locations w/ Data', str(totals_data['locations_with_data'])],
                ['Total Employees', f"{totals_data['total_employees']:,}", 
                'Avg Salary/Employee', f"{totals_data['total_gross_salary']/totals_data['total_employees']:,.0f}" if totals_data['total_employees'] > 0 else "0"],
                ['Total Gross Salary', f"{totals_data['total_gross_salary']:,.0f}", 
                'Total Net Salary', f"{totals_data['total_net_salary']:,.0f}"],
                ['Total Deductions', f"{totals_data['total_deductions']:,.0f}", '', ''],
            ]
            
            # Conditionally add summary rows
            if export_settings.get('tax_calculation_enabled', True):
                summary_data.append(['Total Tax Deductions', f"{totals_data.get('total_tax_deductions', 0):,.0f}", '', ''])
            if export_settings.get('include_overtime', True):
                summary_data.append(['Total Overtime Amount', f"{totals_data.get('total_overtime_amount', 0):,.0f}", 
                                'Total Overtime Hours', f"{PayrollRunViewSet.format_hours_minutes(totals_data.get('total_overtime_hours', 0))}"])
            if export_settings.get('include_bonuses', True):
                summary_data.append(['Total Bonuses', f"{totals_data.get('total_bonuses', 0):,.0f}", '', ''])
            
            summary_col_widths = [
                available_width * 0.25,  # First metric
                available_width * 0.25,  # First value
                available_width * 0.25,  # Second metric
                available_width * 0.25   # Second value
            ]
            
            summary_table = Table(summary_data, colWidths=summary_col_widths)
            summary_table.setStyle(TableStyle([
                # Header row
                ('BACKGROUND', (0, 0), (-1, 0), colors.green),
                ('TEXTCOLOR', (0, 0), (-1, 0), colors.white),
                ('FONTNAME', (0, 0), (-1, 0), 'Helvetica-Bold'),
                ('FONTSIZE', (0, 0), (-1, 0), 10),
                ('ALIGN', (0, 0), (-1, 0), 'CENTER'),
                
                # Data rows
                ('FONTNAME', (0, 1), (-1, -1), 'Helvetica'),
                ('FONTSIZE', (0, 1), (-1, -1), 8),
                ('ALIGN', (0, 1), (0, -1), 'LEFT'),   # First column left
                ('ALIGN', (1, 1), (1, -1), 'RIGHT'),  # Second column right
                ('ALIGN', (2, 1), (2, -1), 'LEFT'),   # Third column left
                ('ALIGN', (3, 1), (3, -1), 'RIGHT'),  # Fourth column right
                
                # Borders and styling
                ('GRID', (0, 0), (-1, -1), 0.5, colors.black),
                ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
                ('TOPPADDING', (0, 0), (-1, -1), 6),
                ('BOTTOMPADDING', (0, 0), (-1, -1), 6),
                ('LEFTPADDING', (0, 0), (-1, -1), 8),
                ('RIGHTPADDING', (0, 0), (-1, -1), 8),
                
                # Alternate row colors
                ('BACKGROUND', (0, 2), (-1, 2), colors.Color(0.95, 0.97, 1.0)),
                ('BACKGROUND', (0, 4), (-1, 4), colors.Color(0.95, 0.97, 1.0)),
            ]))
            elements.append(summary_table)
            elements.append(Spacer(1, 15))
        
        # Detailed Location Breakdown with conditional columns
        section_title = Paragraph("Location Details", section_header_style)
        elements.append(section_title)
        elements.append(Spacer(1, 10))
        
        if data:
            df = pd.DataFrame(data)
            
            # Build conditional column list
            essential_columns = ['Location Name', 'Total Employees', 'Total Gross Salary']
            
            if export_settings.get('tax_calculation_enabled', True):
                essential_columns.append('Total Tax Deductions')
            if export_settings.get('include_overtime', True):
                essential_columns.append('Total Overtime')
            
            essential_columns.extend(['Net Payable Salary', 'Total Payroll Records'])
            
            available_columns = [col for col in essential_columns if col in df.columns]
            
            # Calculate column widths based on number of columns
            num_cols = len(available_columns)
            base_width = available_width / num_cols
            
            col_widths = []
            for col in available_columns:
                if col == 'Location Name':
                    col_widths.append(base_width * 1.3)
                elif col in ['Total Employees', 'Total Payroll Records']:
                    col_widths.append(base_width * 0.8)
                else:
                    col_widths.append(base_width * 1.0)
            
            # Ensure total width doesn't exceed available
            total_width = sum(col_widths)
            if total_width > available_width:
                scale_factor = available_width / total_width
                col_widths = [w * scale_factor for w in col_widths]
            
            # Prepare table data with smart truncation
            table_data = [available_columns]  # Header
            
            for _, row in df.iterrows():
                row_data = []
                for col in available_columns:
                    value = row[col]
                    if pd.isna(value):
                        row_data.append('')
                    elif col in ['Total Gross Salary', 'Total Tax Deductions', 'Net Payable Salary', 'Total Overtime']:
                        formatted_value = f"{value:,.0f}"
                        row_data.append(formatted_value)
                    elif col in ['Total Employees', 'Total Payroll Records']:
                        row_data.append(str(int(value)) if value != 0 else '0')
                    else:
                        # Truncate location names if too long
                        text = str(value)
                        row_data.append(text)
                table_data.append(row_data)
            
            # Create the table
            detail_table = Table(table_data, colWidths=col_widths, repeatRows=1)
            detail_table.setStyle(TableStyle([
                # Header styling
                ('BACKGROUND', (0, 0), (-1, 0), colors.green),
                ('TEXTCOLOR', (0, 0), (-1, 0), colors.white),
                ('FONTNAME', (0, 0), (-1, 0), 'Helvetica-Bold'),
                ('FONTSIZE', (0, 0), (-1, 0), 9),
                ('ALIGN', (0, 0), (-1, 0), 'CENTER'),
                
                # Data styling
                ('FONTNAME', (0, 1), (-1, -1), 'Helvetica'),
                ('FONTSIZE', (0, 1), (-1, -1), 7),  # Small font for data
                ('ALIGN', (0, 1), (0, -1), 'LEFT'),  # Location names left
                ('ALIGN', (1, 1), (-1, -1), 'RIGHT'),  # Numbers right-aligned
                
                # Grid and padding
                ('GRID', (0, 0), (-1, -1), 0.5, colors.Color(0.7, 0.7, 0.7)),
                ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
                ('TOPPADDING', (0, 0), (-1, -1), 4),
                ('BOTTOMPADDING', (0, 0), (-1, -1), 4),
                ('LEFTPADDING', (0, 0), (-1, -1), 3),
                ('RIGHTPADDING', (0, 0), (-1, -1), 3),
            ]))
            
            # Add alternating row colors
            for i in range(1, len(table_data)):
                if i % 2 == 0:
                    detail_table.setStyle(TableStyle([
                        ('BACKGROUND', (0, i), (-1, i), colors.Color(0.97, 0.98, 1.0))
                    ]))
            
            elements.append(detail_table)
        
        # Footer with formatting note
        elements.append(Spacer(1, 20))
        footer_text = f"""
        <i>Report generated on {export_date}. Large numbers abbreviated: K=thousands, M=millions.</i>
        """
        footer = Paragraph(footer_text, ParagraphStyle(
            'Footer',
            parent=styles['Normal'],
            fontSize=7,
            alignment=TA_CENTER,
            textColor=colors.Color(0.5, 0.5, 0.5)
        ))
        elements.append(footer)
        
        # Build PDF
        try:
            doc.build(elements)
        except Exception as e:
            print(f"Location PDF build failed: {e}")
            import traceback
            traceback.print_exc()
            return None
        
        buffer.seek(0)
        response = HttpResponse(buffer.getvalue(), content_type='application/pdf')
        response['Content-Disposition'] = f'attachment; filename="{filename_base}.pdf"'
        response['Access-Control-Expose-Headers'] = 'Content-Disposition'
        
        return response
    
    
    @staticmethod
    def _export_main_report_excel(comprehensive_data, filename_base):
        """Export comprehensive main report as Excel in single sheet with proper column widths"""
        export_settings = comprehensive_data.get('export_settings', {})
        
        response = HttpResponse(
            content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'
        )
        response['Content-Disposition'] = f'attachment; filename="{filename_base}.xlsx"'
        
        with pd.ExcelWriter(response, engine='openpyxl') as writer:
            from openpyxl.styles import PatternFill, Font, Alignment, Border, Side
            from openpyxl.utils import get_column_letter
            
            # Prepare comprehensive single sheet data
            comprehensive_sheet_data = []
            
            # Add executive summary section
            summary_totals = comprehensive_data['summary_totals']
            location_analysis = comprehensive_data['location_analysis']
            
            summary_data = [
                ['EXECUTIVE SUMMARY', '', '', '', '', '', '', '', '', '', '', '', '', '', '', '', '', '', '', '', ''],
                ['Total Employees', summary_totals['total_employees'], '', '', '', '', '', '', '', '', '', '', '', '', '', '', '', '', '', '', ''],
                ['Total Locations', len(location_analysis), '', '', '', '', '', '', '', '', '', '', '', '', '', '', '', '', '', '', ''],
                ['Total Gross Salary', summary_totals['total_gross_salary'], '', '', '', '', '', '', '', '', '', '', '', '', '', '', '', '', '', '', ''],
                ['Total Deductions', summary_totals['total_deductions'], '', '', '', '', '', '', '', '', '', '', '', '', '', '', '', '', '', '', ''],
                ['Total Net Salary', summary_totals['total_net_salary'], '', '', '', '', '', '', '', '', '', '', '', '', '', '', '', '', '', '', ''],
            ]
            
            # Conditionally add summary rows
            if export_settings.get('tax_calculation_enabled', True):
                summary_data.append(['Total Tax Deductions', summary_totals.get('total_tax_deductions', 0), '', '', '', '', '', '', '', '', '', '', '', '', '', '', '', '', '', '', ''])
            if export_settings.get('include_overtime', True):
                summary_data.extend([
                    ['Total Overtime Hours', PayrollRunViewSet.format_hours_minutes(summary_totals.get('total_overtime_hours', 0)), '', '', '', '', '', '', '', '', '', '', '', '', '', '', '', '', '', '', ''],
                    ['Total Overtime Amount', summary_totals.get('total_overtime_amount', 0), '', '', '', '', '', '', '', '', '', '', '', '', '', '', '', '', '', '', '']
                ])
            if export_settings.get('include_bonuses', True):
                summary_data.append(['Total Bonuses', summary_totals.get('total_bonuses', 0), '', '', '', '', '', '', '', '', '', '', '', '', '', '', '', '', '', '', ''])
            
            summary_data.extend([
                ['', '', '', '', '', '', '', '', '', '', '', '', '', '', '', '', '', '', '', '', ''],
                ['', '', '', '', '', '', '', '', '', '', '', '', '', '', '', '', '', '', '', '', ''],
            ])
            
            comprehensive_sheet_data.extend(summary_data)
            
            # Add location summary section
            comprehensive_sheet_data.extend([
                ['LOCATION SUMMARY', '', '', '', '', '', '', '', '', '', '', '', '', '', '', '', '', '', '', '', '', ''],
                ['Location', 'Employees', 'Gross Salary', 'Total Deductions','Tax Deductions', 'Net Salary', 'Average Salary', '', '', '', '', '', '', '', '', '', '', '', '', '', '', ''],
            ])
            
            for location_name, location_info in location_analysis.items():
                avg_salary = location_info['total_gross_salary'] / location_info['total_employees'] if location_info['total_employees'] > 0 else 0
                comprehensive_sheet_data.append([
                    location_name,
                    location_info['total_employees'],
                    location_info['total_gross_salary'],
                    location_info['total_deductions'],
                    location_info['total_tax_deductions'],
                    location_info['total_net_salary'],
                    avg_salary,
                    '', '', '', '', '', '', '', '', '', '', '', '', '', '', ''
                ])
            
            comprehensive_sheet_data.extend([
                ['', '', '', '', '', '', '', '', '', '', '', '', '', '', '', '', '', '', '', '', ''],
                ['', '', '', '', '', '', '', '', '', '', '', '', '', '', '', '', '', '', '', '', ''],
            ])
            
            # Add detailed employee data section with conditional headers
            employee_headers = ['Employee ID', 'Employee Name', 'Company', 'Location', 'Department', 'Designation', 'Pay Period', 'Base Salary', 'Total Allowances']
            
            if export_settings.get('include_overtime', True):
                employee_headers.append('Total Overtime')
            if export_settings.get('include_bonuses', True):
                employee_headers.append('Total Bonuses')
            
            employee_headers.append('Gross Salary')
            
            if export_settings.get('tax_calculation_enabled', True):
                employee_headers.append('Tax Deductions')
            
            employee_headers.extend(['Total Deductions', 'Net Salary', 'Days Worked', 'Days Absent', 'Bank Name', 'Account Number', 'Payment Method'])
            
            # Add tax rate only if tax is enabled
            if export_settings.get('tax_calculation_enabled', True):
                employee_headers.append('Tax Rate %')
            
            comprehensive_sheet_data.append(['EMPLOYEE DETAILS'] + [''] * (len(employee_headers) - 1))
            comprehensive_sheet_data.append(employee_headers)
            
            # Add employee data
            for record in comprehensive_data['employee_records']:
                employee_row = [
                    record['employee_id'],
                    record['employee_name'],
                    record['company']['name'],
                    record['location']['name'],
                    record['department']['name'],
                    record['designation']['title'],
                    record['payroll_run']['pay_period']['name'],
                    record['salary_breakdown']['base_salary'],
                    record['salary_breakdown']['total_allowances'],
                ]
                
                if export_settings.get('include_overtime', True):
                    employee_row.append(record['salary_breakdown']['total_overtime'])
                if export_settings.get('include_bonuses', True):
                    employee_row.append(record['salary_breakdown']['total_bonuses'])
                
                employee_row.append(record['salary_breakdown']['gross_salary'])
                
                if export_settings.get('tax_calculation_enabled', True):
                    employee_row.append(record['salary_breakdown']['tax_deductions'])
                
                payment_method = 'CASH' if 'cash' in record['bank_name'].lower() else 'BANK'
                
                employee_row.extend([
                    record['salary_breakdown']['total_deductions'],
                    record['salary_breakdown']['net_salary'],
                    record['attendance_info']['days_worked'],
                    record['attendance_info']['days_absent'],
                    record['bank_name'],
                    record['account_number'],
                    payment_method,
                ])
                
                # Add tax rate only if tax is enabled
                if export_settings.get('tax_calculation_enabled', True):
                    tax_rate = (record['salary_breakdown']['tax_deductions'] / record['salary_breakdown']['gross_salary'] * 100) if record['salary_breakdown']['gross_salary'] > 0 else 0
                    employee_row.append(round(tax_rate, 2))
                
                comprehensive_sheet_data.append(employee_row)
            
            # Create DataFrame and write to single sheet
            max_cols = max(len(row) for row in comprehensive_sheet_data)
            for row in comprehensive_sheet_data:
                while len(row) < max_cols:
                    row.append('')
            
            df_comprehensive = pd.DataFrame(comprehensive_sheet_data)
            df_comprehensive.to_excel(writer, sheet_name='Comprehensive Report', index=False, header=False)
            
            # Format the sheet
            workbook = writer.book
            worksheet = writer.sheets['Comprehensive Report']
            
            # Define styles
            header_fill = PatternFill(start_color='00B050', end_color='00B050', fill_type='solid')
            section_fill = PatternFill(start_color='D9E2F3', end_color='D9E2F3', fill_type='solid')
            header_font = Font(color='FFFFFF', bold=True, size=12)
            section_font = Font(bold=True, size=14, color='000000')
            bold_font = Font(bold=True, size=11)
            normal_font = Font(size=10)
            center_align = Alignment(horizontal='center', vertical='center')
            right_align = Alignment(horizontal='right', vertical='center')
            
            # Apply formatting to sections
            current_row = 1
            
            # Executive Summary formatting
            worksheet[f'A{current_row}'].font = section_font
            worksheet[f'A{current_row}'].fill = section_fill
            for col in range(1, max_cols + 1):
                worksheet[f'{get_column_letter(col)}{current_row}'].fill = section_fill
            
            # Calculate number of summary rows dynamically
            summary_rows = 6  # Base rows
            if export_settings.get('tax_calculation_enabled', True):
                summary_rows += 1
            if export_settings.get('include_overtime', True):
                summary_rows += 2
            if export_settings.get('include_bonuses', True):
                summary_rows += 1
            
            # Format summary data rows
            for i in range(summary_rows):
                current_row += 1
                worksheet[f'A{current_row}'].font = bold_font
                worksheet[f'B{current_row}'].font = normal_font
                worksheet[f'B{current_row}'].alignment = right_align
            
            current_row += 3  # Skip empty rows
            
            # Location Summary formatting
            worksheet[f'A{current_row}'].font = section_font
            worksheet[f'A{current_row}'].fill = section_fill
            for col in range(1, max_cols + 1):
                worksheet[f'{get_column_letter(col)}{current_row}'].fill = section_fill
            
            current_row += 1
            # Format location headers
            for col in range(1, 8):
                cell = worksheet[f'{get_column_letter(col)}{current_row}']
                cell.font = header_font
                cell.fill = header_fill
                cell.alignment = center_align
            
            # Format location data
            for location_name in location_analysis.keys():
                current_row += 1
                worksheet[f'A{current_row}'].font = normal_font
                for col in range(1, 8):
                    cell = worksheet[f'{get_column_letter(col)}{current_row}']
                    cell.font = normal_font
                    cell.fill = PatternFill(fill_type=None)
                    cell.alignment = right_align
                    if col > 2:  # Numeric columns
                        cell.number_format = '#,##0'
            
            current_row += 3  # Skip empty rows
            
            # Employee Details formatting
            worksheet[f'A{current_row}'].font = section_font
            worksheet[f'A{current_row}'].fill = section_fill
            for col in range(1, max_cols + 1):
                worksheet[f'{get_column_letter(col)}{current_row}'].fill = section_fill
            
            current_row += 1
            # Format employee headers
            for col in range(1, len(employee_headers) + 1):
                cell = worksheet[f'{get_column_letter(col)}{current_row}']
                cell.font = header_font
                cell.fill = header_fill
                cell.alignment = center_align
            
            # Format employee data
            for record in comprehensive_data['employee_records']:
                current_row += 1
                for col in range(1, len(employee_headers) + 1):
                    cell = worksheet[f'{get_column_letter(col)}{current_row}']
                    cell.font = normal_font
                    # Adjust salary column indices based on conditional headers
                    salary_start_col = 8  # Base Salary column
                    if col >= salary_start_col and col <= salary_start_col + 6:  # Salary columns range
                        cell.alignment = right_align
                        cell.number_format = '#,##0'
                    elif col in [2, 3, 4, 5, 6, 7]:  # Text columns
                        cell.alignment = Alignment(horizontal='left', vertical='center')
                    else:
                        cell.alignment = center_align
            
            # Auto-adjust column widths based on content
            for column in worksheet.columns:
                max_length = 0
                column_letter = get_column_letter(column[0].column)
                
                for cell in column:
                    try:
                        cell_value = str(cell.value) if cell.value is not None else ''
                        if len(cell_value) > max_length:
                            max_length = len(cell_value)
                    except:
                        pass
                
                # Set minimum and maximum width limits
                adjusted_width = min(max(max_length + 2, 10), 50)
                worksheet.column_dimensions[column_letter].width = adjusted_width
            
            # Set specific widths for important columns
            worksheet.column_dimensions['A'].width = 15  # Employee ID
            worksheet.column_dimensions['B'].width = 25  # Employee Name
            worksheet.column_dimensions['C'].width = 20  # Company
            worksheet.column_dimensions['D'].width = 20  # Location
            worksheet.column_dimensions['E'].width = 20  # Department
            worksheet.column_dimensions['F'].width = 20  # Designation
            worksheet.column_dimensions['G'].width = 15  # Pay Period
        
        return response
    
    @staticmethod
    def _export_main_report_pdf(comprehensive_data, filename_base):
        """Export comprehensive main report as PDF in single comprehensive view"""
        import io
        from reportlab.lib import colors
        from reportlab.lib.pagesizes import letter, landscape, A4
        from reportlab.platypus import SimpleDocTemplate, Table, TableStyle, Paragraph, Spacer, PageBreak
        from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
        from reportlab.lib.units import inch
        from reportlab.lib.enums import TA_CENTER, TA_LEFT, TA_RIGHT
        from django.utils import timezone
        
        export_settings = comprehensive_data.get('export_settings', {})
        
        buffer = io.BytesIO()
        doc = SimpleDocTemplate(
            buffer, 
            pagesize=landscape(A4), 
            rightMargin=15, 
            leftMargin=15, 
            topMargin=20, 
            bottomMargin=20
        )
        
        elements = []
        styles = getSampleStyleSheet()
        
        title_style = ParagraphStyle(
            'CustomTitle',
            parent=styles['Heading1'],
            fontSize=18,
            spaceAfter=15,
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

        company = Company.objects.get(name=comprehensive_data['company'])
        if company.logo and os.path.exists(company.logo.path):
            logo = Image(company.logo.path, width=150, height=150)
            logo.hAlign = 'LEFT'
        else:
            logo = Spacer(1, 60)

        title = Paragraph(f"{comprehensive_data['company'].upper()}", title_style)
        sub_heading = Paragraph("Comprehensive Payroll Report", subtitle_style)
        info = Paragraph(str(comprehensive_data['payroll_name']), subtitle_style)

        header_table = Table(
            [[logo, title, '']],
            colWidths=[90, doc.width - 180, 90] 
        )

        header_table.setStyle(TableStyle([
            ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
            ('ALIGN', (1, 0), (1, 0), 'CENTER'),
            ('LEFTPADDING', (0, 0), (-1, -1), 0),
            ('RIGHTPADDING', (0, 0), (-1, -1), 0),
            ('TOPPADDING', (0, 0), (-1, -1), 0),
            ('BOTTOMPADDING', (0, 0), (-1, -1), 0),
        ]))

        elements.append(header_table)
        elements.append(Spacer(1, 5))
        elements.append(sub_heading)
        elements.append(info)
        elements.append(Spacer(1, 10))
        
        # Get data
        summary_totals = comprehensive_data['summary_totals']
        location_analysis = comprehensive_data['location_analysis']
        employee_records = comprehensive_data['employee_records']
        
        available_width = landscape(A4)[0] - 30
        
        # Executive Summary Section
        summary_data = [
            ['EXECUTIVE SUMMARY', ''],
            ['Total Employees', f"{summary_totals['total_employees']:,}"],
            ['Total Locations', str(len(location_analysis))],
            ['Total Gross Salary', f"{summary_totals['total_gross_salary']:,.0f}"],
            ['Total Deductions', f"{summary_totals['total_deductions']:,.0f}"],
            ['Total Net Salary', f"{summary_totals['total_net_salary']:,.0f}"],
        ]
        
        # Conditionally add summary rows
        if export_settings.get('tax_calculation_enabled', True):
            summary_data.append(['Total Tax Deductions', f"{summary_totals.get('total_tax_deductions', 0):,.0f}"])
        if export_settings.get('include_overtime', True):
            summary_data.extend([
                ['Total Overtime Hours', f"{PayrollRunViewSet.format_hours_minutes(summary_totals.get('total_overtime_hours', 0))}"],
                ['Total Overtime Amount', f"{summary_totals.get('total_overtime_amount', 0):,.0f}"]
            ])
        if export_settings.get('include_bonuses', True):
            summary_data.append(['Total Bonuses', f"{summary_totals.get('total_bonuses', 0):,.0f}"])
        
        summary_table = Table(summary_data, colWidths=[available_width * 0.5, available_width * 0.5])
        summary_table.setStyle(TableStyle([
            ('BACKGROUND', (0, 0), (-1, 0), colors.green),
            ('TEXTCOLOR', (0, 0), (-1, 0), colors.white),
            ('FONTNAME', (0, 0), (-1, 0), 'Helvetica-Bold'),
            ('FONTSIZE', (0, 0), (-1, 0), 12),
            ('ALIGN', (0, 0), (-1, 0), 'CENTER'),
            ('FONTNAME', (0, 1), (-1, -1), 'Helvetica-Bold'),
            ('FONTSIZE', (0, 1), (-1, -1), 10),
            ('ALIGN', (0, 1), (0, -1), 'LEFT'),
            ('ALIGN', (1, 1), (1, -1), 'RIGHT'),
            ('GRID', (0, 0), (-1, -1), 1, colors.black),
            ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
            ('TOPPADDING', (0, 0), (-1, -1), 8),
            ('BOTTOMPADDING', (0, 0), (-1, -1), 8),
            ('LEFTPADDING', (0, 0), (-1, -1), 10),
            ('RIGHTPADDING', (0, 0), (-1, -1), 10),
        ]))
        elements.append(summary_table)
        elements.append(Spacer(1, 15))
        
        # Location Summary Section
        location_data = [
            ['LOCATION SUMMARY', '', '', '', '', ''],
            ['Location', 'Employees', 'Gross Salary', 'Total Deductions', 'Tax Deductions', 'Net Salary']
        ]
        
        for location_name, location_info in location_analysis.items():
            location_data.append([
                location_name[:15] + "..." if len(location_name) > 15 else location_name,
                str(location_info['total_employees']),
                f"{location_info['total_gross_salary']:,.0f}",
                f"{location_info['total_deductions']:,.0f}",
                f"{location_info['total_tax_deductions']:,.0f}",
                f"{location_info['total_net_salary']:,.0f}"
            ])
        
        location_col_widths = [
            available_width * 0.20,  # Location
            available_width * 0.12,  # Employees
            available_width * 0.17,  # Gross
            available_width * 0.17,  # Total Deductions
            available_width * 0.17,  # Tax Deductions
            available_width * 0.17   # Net
        ]
        
        location_table = Table(location_data, colWidths=location_col_widths, repeatRows=2)
        location_table.setStyle(TableStyle([
            ('BACKGROUND', (0, 0), (-1, 0), colors.green),
            ('TEXTCOLOR', (0, 0), (-1, 0), colors.white),
            ('FONTNAME', (0, 0), (-1, 0), 'Helvetica-Bold'),
            ('FONTSIZE', (0, 0), (-1, 0), 12),
            ('ALIGN', (0, 0), (-1, 0), 'CENTER'),
            ('SPAN', (0, 0), (-1, 0)),
            ('BACKGROUND', (0, 1), (-1, 1), colors.green),
            ('TEXTCOLOR', (0, 1), (-1, 1), colors.white),
            ('FONTNAME', (0, 1), (-1, 1), 'Helvetica-Bold'),
            ('FONTSIZE', (0, 1), (-1, 1), 10),
            ('ALIGN', (0, 1), (-1, 1), 'CENTER'),
            ('FONTNAME', (0, 2), (-1, -1), 'Helvetica'),
            ('FONTSIZE', (0, 2), (-1, -1), 8),
            ('ALIGN', (0, 2), (0, -1), 'LEFT'),
            ('ALIGN', (1, 2), (-1, -1), 'RIGHT'),
            ('GRID', (0, 0), (-1, -1), 0.5, colors.black),
            ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
            ('TOPPADDING', (0, 0), (-1, -1), 6),
            ('BOTTOMPADDING', (0, 0), (-1, -1), 6),
            ('LEFTPADDING', (0, 0), (-1, -1), 5),
            ('RIGHTPADDING', (0, 0), (-1, -1), 5),
        ]))
        elements.append(location_table)
        elements.append(PageBreak())
        
        # Employee Details Section with conditional headers
        employee_headers = ['Employee ID', 'Name', 'Location', 'Gross Salary']
        
        if export_settings.get('tax_calculation_enabled', True):
            employee_headers.append('Tax Deductions')
        
        employee_headers.extend(['Net Salary', 'Bank Name', 'Account No'])
        
        employee_data = [
            ['EMPLOYEE DETAILS'] + [''] * (len(employee_headers) - 1),
            employee_headers
        ]
        
        # Build employee data
        for record in employee_records:
            employee_row = [
                record['employee_id'],
                record['employee_name'],
                record['location']['name'][:10] + "..." if len(record['location']['name']) > 10 else record['location']['name'],
                f"{record['salary_breakdown']['gross_salary']:,.0f}",
            ]
            
            if export_settings.get('tax_calculation_enabled', True):
                employee_row.append(f"{record['salary_breakdown']['tax_deductions']:,.0f}")
            
            employee_row.extend([
                f"{record['salary_breakdown']['net_salary']:,.0f}",
                record['bank_name'],# record['bank_name'][:12] + "..." if len(record['bank_name']) > 12 else record['bank_name'],
                str(record['account_number'])[:12] + "..." if len(str(record['account_number'])) > 12 else str(record['account_number'])
            ])
            
            employee_data.append(employee_row)
        
        # Calculate column widths based on number of columns
        num_cols = len(employee_headers)
        base_width = available_width / num_cols
        
        if export_settings.get('tax_calculation_enabled', True):  # With tax deductions
            employee_col_widths = [
                base_width * 1.0,   # ID
                base_width * 1.3,   # Name  
                base_width * 0.9,   # Location
                base_width * 1.1,   # Gross
                base_width * 1.0,   # Tax
                base_width * 1.1,   # Net
                base_width * 0.8,   # Bank
                base_width * 0.8    # Account
            ]
        else:  # Without tax deductions
            employee_col_widths = [
                base_width * 1.1,   # ID
                base_width * 1.5,   # Name
                base_width * 1.0,   # Location  
                base_width * 1.2,   # Gross
                base_width * 1.2,   # Net
                base_width * 0.9,   # Bank
                base_width * 1.1    # Account
            ]
        
        employee_table = Table(employee_data, colWidths=employee_col_widths, repeatRows=2)
        employee_table.setStyle(TableStyle([
            ('BACKGROUND', (0, 0), (-1, 0), colors.green),
            ('TEXTCOLOR', (0, 0), (-1, 0), colors.white),
            ('FONTNAME', (0, 0), (-1, 0), 'Helvetica-Bold'),
            ('FONTSIZE', (0, 0), (-1, 0), 12),
            ('ALIGN', (0, 0), (-1, 0), 'CENTER'),
            ('SPAN', (0, 0), (-1, 0)),
            ('BACKGROUND', (0, 1), (-1, 1), colors.green),
            ('TEXTCOLOR', (0, 1), (-1, 1), colors.white),
            ('FONTNAME', (0, 1), (-1, 1), 'Helvetica-Bold'),
            ('FONTSIZE', (0, 1), (-1, 1), 9),
            ('ALIGN', (0, 1), (-1, 1), 'CENTER'),
            ('FONTNAME', (0, 2), (-1, -1), 'Helvetica'),
            ('FONTSIZE', (0, 2), (-1, -1), 7),
            ('ALIGN', (0, 2), (2, -1), 'LEFT'),
            ('ALIGN', (3, 2), (-1, -1), 'RIGHT'),
            ('GRID', (0, 0), (-1, -1), 0.5, colors.black),
            ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
            ('TOPPADDING', (0, 0), (-1, -1), 4),
            ('BOTTOMPADDING', (0, 0), (-1, -1), 4),
            ('LEFTPADDING', (0, 0), (-1, -1), 3),
            ('RIGHTPADDING', (0, 0), (-1, -1), 3),
        ]))
        
        elements.append(employee_table)
        
        # Build PDF
        try:
            doc.build(elements)
        except Exception as e:
            print(f"Main report PDF build failed: {e}")
            return None
        
        buffer.seek(0)
        response = HttpResponse(buffer.getvalue(), content_type='application/pdf')
        response['Content-Disposition'] = f'attachment; filename="{filename_base}.pdf"'
        response['Access-Control-Expose-Headers'] = 'Content-Disposition'
        
        return response
    
    @staticmethod
    def format_hours_minutes(decimal_hours):

        if not decimal_hours or decimal_hours == 0:
            return "0 hr 0 mint"
        
        hours = int(decimal_hours)
        minutes = int((decimal_hours - hours) * 60)
        
        # Handle singular/plural
        hour_text = "hr" if hours == 1 else "hrs"
        minute_text = "min" if minutes == 1 else "mints"
        
        if hours == 0:
            return f"{minutes} {minute_text}"
        elif minutes == 0:
            return f"{hours} {hour_text}"
        else:
            return f"{hours} {hour_text} {minutes} {minute_text}"