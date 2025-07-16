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