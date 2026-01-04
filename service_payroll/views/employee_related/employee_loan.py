from django.db import transaction
from django.db.models import Sum,Prefetch
from django.shortcuts import get_object_or_404
from django.utils import timezone
from rest_framework import viewsets, status
from rest_framework.decorators import action
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
import os,io
from service_payroll.audit_utils import AuditLogMixin
from service_payroll.serializers import *
from system_manager.utils import PrivateUserData
from notification.utils.service import notification_service
from openpyxl import Workbook
from openpyxl.styles import Font, PatternFill, Alignment,Border, Side
from openpyxl.utils import get_column_letter
from django.http import HttpResponse
import openpyxl
from datetime import datetime
from manage_permissions.manage_permission_decorators import require_permission
from attendance.attendance_record_viewset import NumberedCanvas
from reportlab.lib.pagesizes import A4, landscape
from reportlab.lib.units import inch
from reportlab.lib import colors
from reportlab.platypus import SimpleDocTemplate, Table, TableStyle, Paragraph, Spacer, Image
from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
from ..loan.loan_analytics import LoanAnalytics



class EmployeeLoanViewSet(AuditLogMixin, viewsets.ViewSet):
    """
    ViewSet for managing employee loans - Reviewer/Admin functionality.
    """
    permission_classes = [IsAuthenticated]


    def get_queryset(self, request,filter_status=''):
        companies, locations = PrivateUserData._get_user_company_and_location(request)
        if filter_status:
            return EmployeeLoan.objects.filter(
                employee__employee_company__in=companies,
                employee__employee_working_location__in=locations,
                status=filter_status
            ).select_related('employee', 'loan_type', 'approved_by')
        else:
            return EmployeeLoan.objects.filter(
            employee__employee_company__in=companies,
            employee__employee_working_location__in=locations
        ).select_related('employee', 'loan_type', 'approved_by')

    @require_permission(['loan-calculator','loan-repayments',
                         'employee-loans'],['view'])
    @action(detail=False, methods=['get'])
    def fetch_all(self, request):
        """Fetch all employee loans in reviewer's scope"""
        
        # Optional filters
        status_filter = request.query_params.get('status','')
        employee_id = request.query_params.get('employee_id')
        loan_type_id = request.query_params.get('loan_type_id')

        queryset = self.get_queryset(request,status_filter)
        
        if employee_id:
            queryset = queryset.filter(employee__employee_id=employee_id)
        if loan_type_id:
            queryset = queryset.filter(loan_type_id=loan_type_id)
            
        queryset = queryset.order_by('-created_at')
        serializer = EmployeeLoanSerializer(queryset, many=True)

        # Log the read action
        self.log_action(
            request=request,
            action='READ',
            model_name='EmployeeLoan',
            record_id='all'
        )

        return Response(serializer.data)
    
    @require_permission(['employee-loans'],['view'])
    @action(detail=False, methods=['get'])
    def fetch_utils(self,request):
        try:
            informations = {}
            company_id = request.query_params.get('company_id')
            if not company_id:
                return Response({'error':'Company Id is required'},status=status.HTTP_400_BAD_REQUEST)
            try:
                company = Company.objects.get(pk=company_id)
            except Company.DoesNotExist:
                return Response({'error':'Company with this ID does not exists'},status=status.HTTP_400_BAD_REQUEST)
            payperiods = PayPeriod.objects.filter(company=company).order_by('-pk')
            informations['payperiods'] = PayPeriodListSerializer(payperiods,many=True).data
            return Response(informations,status=status.HTTP_200_OK)
        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_permission(['restricted'],['view'])
    @action(detail=False, methods=['get'])
    def pending_for_review(self, request):
        """Fetch all pending loan requests for review"""
        queryset = self.get_queryset(request,filter_status='PENDING').order_by('created_at')
        serializer = EmployeeLoanSerializer(queryset, many=True)

        # Log the read action
        self.log_action(
            request=request,
            action='READ',
            model_name='EmployeeLoan',
            record_id='pending_for_review'
        )

        return Response(serializer.data)

    @require_permission(['restricted'],['view'])
    @action(detail=True, methods=['get'])
    def fetch_loan(self, request, pk=None):
        """Fetch a single employee loan"""
        try:
            loan = get_object_or_404(self.get_queryset(request), pk=pk)
            serializer = EmployeeLoanSerializer(loan)

            # Log the read action
            self.log_action(
                request=request,
                action='READ',
                model_name='EmployeeLoan',
                record_id=pk
            )

            return Response(serializer.data)
        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_404_NOT_FOUND)

    @require_permission(['employee-loans'],['view'])
    @action(detail=True, methods=['get'])
    def fetch_loan_detail(self, request, pk=None):
        """Fetch detailed employee loan with repayment history"""
        try:
            loan = get_object_or_404(
                self.get_queryset(request).prefetch_related('repayments'),
                pk=pk
            )
            serializer = EmployeeLoanDetailSerializer(loan)

            # Log the read action
            self.log_action(
                request=request,
                action='READ',
                model_name='EmployeeLoan',
                record_id=f'{pk}_detail'
            )

            return Response(serializer.data)
        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_404_NOT_FOUND)

    @require_permission(['employee-loans'],['approve'])
    @action(detail=True, methods=['post'])
    def approve_loan(self, request, pk=None):
        """Approve a pending loan request"""
        try:
            loan = get_object_or_404(
                self.get_queryset(request,filter_status='PENDING'), 
                pk=pk
            )

            # Get old data for change tracking
            old_data = EmployeeLoanSerializer(loan).data

            # Get approval data
            remarks = request.data.get('remarks', '')
            repayment_start_date = request.data.get('repayment_start_date')
            custom_interest_rate = request.data.get('custom_interest_rate')
            custom_installments = request.data.get('custom_installments')

            with transaction.atomic():
                loan.status = 'APPROVED'
                
                # Set approver
                try:
                    if hasattr(request.user, 'employee_profile') and request.user.employee_profile:
                        loan.approved_by = request.user.employee_profile
                    else:
                        # Fallback: try to find employee by username
                        employee = EmployeeBasicInformation.objects.get(employee_id=request.user.username)
                        loan.approved_by = employee
                except EmployeeBasicInformation.DoesNotExist:
                    pass
                
                loan.approved_at = timezone.now()
                
                # Update remarks
                if remarks:
                    current_remarks = loan.remarks or ""
                    timestamp = timezone.now().strftime("%Y-%m-%d %H:%M")
                    approver_name = loan.approved_by.employee_first_name if loan.approved_by else "Reviewer"
                    new_remark = f"[{timestamp}] Approved by {approver_name}: {remarks}"
                    
                    if current_remarks:
                        loan.remarks = f"{current_remarks}\n\n{new_remark}"
                    else:
                        loan.remarks = new_remark
                
                # Set repayment start date if provided
                if repayment_start_date:
                    loan.repayment_start_date = repayment_start_date
                
                # Handle interest rate - use custom if provided, else use loan type's default
                if custom_interest_rate:
                    try:
                        custom_rate = Decimal(str(custom_interest_rate))
                        if custom_rate < 0 or custom_rate > 100:
                            return Response(
                                {"error": "Custom interest rate must be between 0 and 100"},
                                status=status.HTTP_400_BAD_REQUEST
                            )
                        loan.interest_rate = custom_rate
                    except (ValueError, TypeError):
                        return Response(
                            {"error": "Invalid custom interest rate format"},
                            status=status.HTTP_400_BAD_REQUEST
                        )
                else:
                    # Use loan type's default interest rate
                    loan.interest_rate = loan.loan_type.interest_rate
                
                # Handle custom installments
                if custom_installments:
                    try:
                        installments = int(custom_installments)
                        if installments <= 0 or installments > loan.loan_type.max_repayment_period_months:
                            return Response(
                                {"error": f"Installments must be between 1 and {loan.loan_type.max_repayment_period_months}"},
                                status=status.HTTP_400_BAD_REQUEST
                            )
                        loan.total_installments = installments
                    except (ValueError, TypeError):
                        return Response(
                            {"error": "Invalid installments format"},
                            status=status.HTTP_400_BAD_REQUEST
                        )
                
                # Always recalculate installment amount based on final interest rate and installments
                if loan.interest_rate > 0:
                    # Simple interest calculation
                    total_with_interest = loan.loan_amount * (1 + (loan.interest_rate / 100))
                else:
                    total_with_interest = loan.loan_amount
                
                loan.installment_amount = total_with_interest / loan.total_installments

                loan.save()

                # Get new data
                new_data = EmployeeLoanSerializer(loan).data
                changes = self._get_changes(old_data, new_data)

                # Log the approval action
                self.log_action(
                    request=request,
                    action='APPROVE',
                    model_name='EmployeeLoan',
                    record_id=pk,
                    changes=changes
                )

                link = notification_service.generate_link('employees/my-loan-requests')

                title = f"Loan Approved"
                description = f"Your requested loan amount - {loan.loan_amount} has been approved"
                
                notification = notification_service.create_notification(
                    title=title,
                    description=description,
                    link=link,
                    company=loan.employee.employee_company
                )

                notification_service.send_to_user(notification, loan.employee.employee_id)

                return Response({
                    'message': 'Loan approved successfully',
                    'loan': new_data
                })
        except EmployeeLoan.DoesNotExist:
            return Response(
                {"error": "Pending loan request not found"},
                status=status.HTTP_404_NOT_FOUND
            )
        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_permission(['employee-loans'],['reject'])
    @action(detail=True, methods=['post'])
    def reject_loan(self, request, pk=None):
        """Reject a pending loan request"""
        try:
            loan = get_object_or_404(
                self.get_queryset(request,filter_status='PENDING'), 
                pk=pk
            )

            # Get old data for change tracking
            old_data = EmployeeLoanSerializer(loan).data

            # Rejection reason is required
            rejection_reason = request.data.get('rejection_reason', '').strip()
            if not rejection_reason:
                return Response(
                    {"error": "Rejection reason is required"},
                    status=status.HTTP_400_BAD_REQUEST
                )

            with transaction.atomic():
                loan.status = 'REJECTED'
                
                # Set reviewer info
                try:
                    if hasattr(request.user, 'employee_profile') and request.user.employee_profile:
                        reviewer = request.user.employee_profile
                    else:
                        reviewer = EmployeeBasicInformation.objects.get(employee_id=request.user.username)
                except EmployeeBasicInformation.DoesNotExist:
                    reviewer = None
                
                # Update remarks with rejection reason
                current_remarks = loan.remarks or ""
                timestamp = timezone.now().strftime("%Y-%m-%d %H:%M")
                reviewer_name = reviewer.employee_first_name if reviewer else "Reviewer"
                rejection_note = f"[{timestamp}] Rejected by {reviewer_name}: {rejection_reason}"
                
                if current_remarks:
                    loan.remarks = f"{current_remarks}\n\n{rejection_note}"
                else:
                    loan.remarks = rejection_note
                
                loan.save()

                # Get new data
                new_data = EmployeeLoanSerializer(loan).data
                changes = self._get_changes(old_data, new_data)

                # Log the rejection action
                self.log_action(
                    request=request,
                    action='REJECT',
                    model_name='EmployeeLoan',
                    record_id=pk,
                    changes=changes
                )

                link = notification_service.generate_link('employees/my-loan-requests')

                title = f"Loan Rejected"
                description = f"Your requested loan amount - {loan.loan_amount} has been rejected"
                
                notification = notification_service.create_notification(
                    title=title,
                    description=description,
                    link=link,
                    company=loan.employee.employee_company
                )

                notification_service.send_to_user(notification, loan.employee.employee_id)

                return Response({
                    'message': 'Loan rejected successfully',
                    'loan': new_data
                })
        except EmployeeLoan.DoesNotExist:
            return Response(
                {"error": "Pending loan request not found"},
                status=status.HTTP_404_NOT_FOUND
            )
        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)
        
    @require_permission(['employee-loans'],['create'])
    @action(detail=False, methods=['post'])
    def create_loan(self, request):
        """Create a new employee loan request"""
        try:
            companies, locations = PrivateUserData._get_user_company_and_location(request)
            
            # Get employee from request data
            employee_id = request.data.get('employee')
            if not employee_id:
                return Response(
                    {"error": "Employee ID is required"},
                    status=status.HTTP_400_BAD_REQUEST
                )
            
            try:
                employee = EmployeeBasicInformation.objects.get(
                    employee_id=employee_id,
                    employee_company__in=companies,
                    employee_working_location__in=locations
                )
            except EmployeeBasicInformation.DoesNotExist:
                return Response(
                    {"error": "Employee not found or not in your scope"},
                    status=status.HTTP_400_BAD_REQUEST
                )
            
            request_data = request.data.copy()
            request_data['employee'] = employee.employee_id
            request_data['status'] = 'PENDING'
            
            # Validate that employee doesn't have too many pending requests
            pending_count = EmployeeLoan.objects.filter(
                employee=employee, 
                status='PENDING'
            ).count()
            
            if pending_count >= 3:
                return Response(
                    {"error": "Cannot have more than 3 pending loan requests"},
                    status=status.HTTP_400_BAD_REQUEST
                )
            
            # Check loan type exists and validate max amount
            loan_type_id = request_data.get('loan_type')
            loan_amount = Decimal(str(request_data.get('loan_amount', 0)))
            
            try:
                loan_type = LoanType.objects.get(
                    id=loan_type_id,
                    company__in=companies,
                    is_active=True
                )
                max_allowed = loan_type.get_max_loan_amount_for_employee(employee)
                if loan_amount > max_allowed:
                    return Response(
                        {"error": f"Loan amount cannot exceed maximum limit of {max_allowed}"},
                        status=status.HTTP_400_BAD_REQUEST
                    )
            except LoanType.DoesNotExist:
                return Response(
                    {"error": "Invalid loan type"},
                    status=status.HTTP_400_BAD_REQUEST
                )
            
            # Check if employee has active loans of the same type
            existing_active = EmployeeLoan.objects.filter(
                employee=employee,
                loan_type_id=loan_type_id,
                status__in=['APPROVED', 'ACTIVE']
            ).exists()
            
            if existing_active:
                return Response(
                    {"error": "Employee already has an active loan of this type"},
                    status=status.HTTP_400_BAD_REQUEST
                )
            
            request_data['interest_rate'] = loan_type.interest_rate
            
            serializer = EmployeeLoanSerializer(data=request_data)
            
            if serializer.is_valid():
                with transaction.atomic():
                    loan = serializer.save()
                    
                    # Log the create action
                    self.log_action(
                        request=request,
                        action='CREATE',
                        model_name='EmployeeLoan',
                        record_id=str(loan.id),
                        changes=serializer.data
                    )
                    
                    return Response(serializer.data, status=status.HTTP_201_CREATED)
            return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)
            
        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_permission(['employee-loans'],['update'])
    @action(detail=True, methods=['put', 'patch'])
    def update_loan(self, request, pk=None):
        """Update a pending loan request"""
        try:
            companies, locations = PrivateUserData._get_user_company_and_location(request)
            
            # Get the loan - must be in scope and PENDING status
            loan = get_object_or_404(
                EmployeeLoan.objects.filter(
                    employee__employee_company__in=companies,
                    employee__employee_working_location__in=locations
                ), 
                pk=pk, 
                status='PENDING'
            )
            
            # Get old data for change tracking
            old_data = EmployeeLoanSerializer(loan).data
            
            # Ensure certain fields cannot be changed
            restricted_fields = ['employee', 'status', 'approved_by', 'approved_at', 'total_paid', 'remaining_balance']
            request_data = request.data.copy()
            for field in restricted_fields:
                if field in request_data:
                    del request_data[field]
            
            # Handle loan_type change and update interest_rate accordingly
            loan_type_changed = False
            if 'loan_type' in request_data:
                new_loan_type_id = request_data['loan_type']
                if str(new_loan_type_id) != str(loan.loan_type_id):
                    loan_type_changed = True
                    # Validate the new loan type
                    try:
                        new_loan_type = LoanType.objects.get(
                            id=new_loan_type_id,
                            company__in=companies,
                            is_active=True
                        )
                        # Update interest rate to match new loan type
                        request_data['interest_rate'] = new_loan_type.interest_rate
                    except LoanType.DoesNotExist:
                        return Response(
                            {"error": "Invalid loan type"},
                            status=status.HTTP_400_BAD_REQUEST
                        )
            
            # Validate loan amount against loan type if changed
            if 'loan_amount' in request_data:
                loan_amount = Decimal(str(request_data['loan_amount']))
                
                # Use the new loan type if it was changed, otherwise use the current one
                if loan_type_changed:
                    max_amount = new_loan_type.get_max_loan_amount_for_employee(loan.employee)
                else:
                    max_amount = loan.loan_type.get_max_loan_amount_for_employee(loan.employee)
                    
                if loan_amount > max_amount:
                    return Response(
                        {"error": f"Loan amount cannot exceed maximum limit of {max_amount} for this employee"},
                        status=status.HTTP_400_BAD_REQUEST
                    )
            
            # Ensure all numeric fields are properly converted to Decimal
            numeric_fields = ['loan_amount', 'interest_rate']
            for field in numeric_fields:
                if field in request_data and request_data[field] is not None:
                    request_data[field] = Decimal(str(request_data[field]))
            
            serializer = EmployeeLoanSerializer(loan, data=request_data, partial=True)
            
            if serializer.is_valid():
                with transaction.atomic():
                    serializer.save()
                    
                    # Get new data and compare for changes
                    new_data = serializer.data
                    changes = self._get_changes(old_data, new_data)
                    
                    # Log the update action
                    self.log_action(
                        request=request,
                        action='UPDATE',
                        model_name='EmployeeLoan',
                        record_id=pk,
                        changes=changes
                    )
                    
                    return Response(serializer.data)
            return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)
            
        except EmployeeLoan.DoesNotExist:
            return Response(
                {"error": "Loan request not found or cannot be modified"},
                status=status.HTTP_404_NOT_FOUND
            )
        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_permission(['employee-loans'],['delete'])
    @action(detail=True, methods=['delete'])
    def delete_loan(self, request, pk=None):
        """Delete a pending loan request"""
        try:
            companies, locations = PrivateUserData._get_user_company_and_location(request)
            
            # Only PENDING loans can be deleted
            loan = get_object_or_404(
                EmployeeLoan.objects.filter(
                    employee__employee_company__in=companies,
                    employee__employee_working_location__in=locations
                ), 
                pk=pk, 
                status='PENDING'
            )
            
            # Get data for logging before deleting
            loan_data = EmployeeLoanSerializer(loan).data
            
            with transaction.atomic():
                loan.delete()
                
                # Log the delete action
                self.log_action(
                    request=request,
                    action='DELETE',
                    model_name='EmployeeLoan',
                    record_id=pk,
                    changes=loan_data
                )
                
                return Response(
                    {"message": "Loan request cancelled successfully"},
                    status=status.HTTP_204_NO_CONTENT
                )
                
        except EmployeeLoan.DoesNotExist:
            return Response(
                {"error": "Loan request not found or cannot be cancelled. Only pending loans can be deleted."},
                status=status.HTTP_404_NOT_FOUND
            )
        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)


    @require_permission(['employee-loans'],['view'])
    @action(detail=False, methods=['get'])
    def loan_summary(self, request):
        """Get loan summary statistics for reviewer scope"""
        try:
            companies, locations = PrivateUserData._get_user_company_and_location(request)
            queryset = EmployeeLoan.objects.filter(
                    employee__employee_company__in=companies,
                    employee__employee_working_location__in=locations
                ).select_related('employee', 'loan_type', 'approved_by')
            
            summary_data = {
                'total_loans': queryset.count(),
                'pending_loans': queryset.filter(status='PENDING').count(),
                'approved_loans': queryset.filter(status='APPROVED').count(),
                'active_loans': queryset.filter(status='ACTIVE').count(),
                'completed_loans': queryset.filter(status='COMPLETED').count(),
                'rejected_loans': queryset.filter(status='REJECTED').count(),
                'total_loan_amount': queryset.aggregate(
                    total=Sum('loan_amount'))['total'] or Decimal('0'),
                'total_outstanding': queryset.filter(
                    status__in=['APPROVED', 'ACTIVE']
                ).aggregate(
                    total=Sum('remaining_balance'))['total'] or Decimal('0'),
                'total_paid': queryset.aggregate(
                    total=Sum('total_paid'))['total'] or Decimal('0'),
            }

            # Log the read action
            self.log_action(
                request=request,
                action='READ',
                model_name='EmployeeLoan',
                record_id='summary'
            )

            return Response(summary_data)
        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)
        
    @require_permission(['employee-loans'],['bulk_upload'])
    @action(detail=False, methods=['get'])
    def download_loan_template(self, request):
        """Download Excel template for bulk loan creation (FIXED loan types only)"""
        try:
            companies, locations = PrivateUserData._get_user_company_and_location(request)
            
            # Create workbook
            wb = Workbook()
            
            # Remove default sheet
            wb.remove(wb.active)
            
            # Sheet 1: Instructions
            ws_instructions = wb.create_sheet("Instructions", 0)
            ws_instructions.merge_cells('A1:D1')
            ws_instructions['A1'] = "Employee Loan Bulk Upload Template - Instructions"
            ws_instructions['A1'].font = Font(bold=True, size=14)
            ws_instructions['A1'].alignment = Alignment(horizontal='center')
            
            instructions = [
                "",
                "Instructions:",
                "1. This template is for FIXED loan types only",
                "2. Check the 'Loan Types' sheet for available loan types and their codes",
                "3. Fill in the 'Employee Loan Data' sheet with the required information",
                "4. Mandatory fields: employee_id, loan_type_code, loan_amount, loan_date, total_installments",
                "5. Optional fields: repayment_start_date, remarks",
                "6. Date format: YYYY-MM-DD (e.g., 2025-01-15)",
                "7. Do not modify the header row",
                "8. All loans will be auto-approved upon successful upload",
                "9. Employee must exist in the system",
                "10. Loan amount cannot exceed the maximum limit for the loan type",
                "",
                "Field Descriptions:",
                "- employee_id: Employee ID (must exist in system)",
                "- loan_type_code: Loan type code from 'Loan Types' sheet",
                "- loan_amount: Amount to be loaned (must be <= max_loan_amount)",
                "- loan_date: Date when loan is given (YYYY-MM-DD)",
                "- total_installments: Number of installments (must be <= max_repayment_period)",
                "- repayment_start_date: Date when repayment starts (YYYY-MM-DD) - Optional",
                "- remarks: Any additional notes - Optional",
            ]
            
            for idx, instruction in enumerate(instructions, start=2):
                ws_instructions[f'A{idx}'] = instruction
            
            # Adjust column width
            ws_instructions.column_dimensions['A'].width = 80
            
            # Sheet 2: Loan Types (FIXED only)
            ws_loan_types = wb.create_sheet("Loan Types", 1)
            
            # Headers
            headers = ['Loan Code', 'Loan Name', 'Max Loan Amount', 'Interest Rate (%)', 'Max Repayment Period (Months)', 'Description']
            for col_num, header in enumerate(headers, 1):
                cell = ws_loan_types.cell(row=1, column=col_num)
                cell.value = header
                cell.font = Font(bold=True, color="FFFFFF")
                cell.fill = PatternFill(start_color="00B050", end_color="00B050", fill_type="solid")
                cell.alignment = Alignment(horizontal='center')
            
            # Get FIXED loan types
            loan_types = LoanType.objects.filter(
                company__in=companies,
                is_active=True,
                max_loan_calculation_type='FIXED'
            ).order_by('loan_code')
            
            # Add loan type data
            for row_num, loan_type in enumerate(loan_types, start=2):
                ws_loan_types.cell(row=row_num, column=1, value=loan_type.loan_code)
                ws_loan_types.cell(row=row_num, column=2, value=loan_type.loan_name)
                ws_loan_types.cell(row=row_num, column=3, value=float(loan_type.max_loan_amount))
                ws_loan_types.cell(row=row_num, column=4, value=float(loan_type.interest_rate))
                ws_loan_types.cell(row=row_num, column=5, value=loan_type.max_repayment_period_months)
                ws_loan_types.cell(row=row_num, column=6, value=loan_type.description)
            
            # Adjust column widths
            for col_num in range(1, 7):
                ws_loan_types.column_dimensions[get_column_letter(col_num)].width = 20
            
            # Sheet 3: Employee Loan Data Template
            ws_data = wb.create_sheet("Employee Loan Data", 2)
            
            # Headers
            data_headers = ['employee_id', 'loan_type_code', 'loan_amount', 'loan_date', 'total_installments', 'repayment_start_date', 'remarks']
            for col_num, header in enumerate(data_headers, 1):
                cell = ws_data.cell(row=1, column=col_num)
                cell.value = header
                cell.font = Font(bold=True, color="FFFFFF")
                cell.fill = PatternFill(start_color="00B050", end_color="00B050", fill_type="solid")
                cell.alignment = Alignment(horizontal='center')
            
            # Add sample row
            sample_data = ['EMP001', 'LOAN001', '50000', '2025-01-15', '12', '2025-02-01', 'Sample loan']
            for col_num, value in enumerate(sample_data, 1):
                cell = ws_data.cell(row=2, column=col_num)
                cell.value = value
                cell.font = Font(italic=False, color="000000")
            
            # Adjust column widths
            for col_num in range(1, 8):
                ws_data.column_dimensions[get_column_letter(col_num)].width = 20
            
            # Log the action
            self.log_action(
                request=request,
                action='DOWNLOAD',
                model_name='EmployeeLoan',
                record_id='template'
            )
            
            # Prepare response
            response = HttpResponse(
                content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'
            )
            response['Content-Disposition'] = f'attachment; filename=Employee_Loan_Template_{datetime.now().strftime("%Y%m%d_%H%M%S")}.xlsx'
            
            wb.save(response)
            return response
            
        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_permission(['employee-loans'],['bulk_upload'])
    @action(detail=False, methods=['post'])
    def upload_bulk_loans(self, request):
        """Upload and create employee loans in bulk with auto-approval"""
        try:
            companies, locations = PrivateUserData._get_user_company_and_location(request)
            
            # Check if file is provided
            if 'file' not in request.FILES:
                return Response(
                    {"error": "No file provided. Please upload an Excel file."},
                    status=status.HTTP_400_BAD_REQUEST
                )
            
            uploaded_file = request.FILES['file']
            
            # Validate file extension
            if not uploaded_file.name.endswith(('.xlsx', '.xls')):
                return Response(
                    {"error": "Invalid file format. Please upload an Excel file (.xlsx or .xls)"},
                    status=status.HTTP_400_BAD_REQUEST
                )
            
            # Get uploader as approver
            approver = None
            try:
                if hasattr(request.user, 'employee_profile') and request.user.employee_profile:
                    approver = request.user.employee_profile
                else:
                    approver = EmployeeBasicInformation.objects.get(employee_id=request.user.username)
            except EmployeeBasicInformation.DoesNotExist:
                pass
            
            # Read Excel file
            try:
                wb = openpyxl.load_workbook(uploaded_file)
                ws = wb['Employee Loan Data']
            except Exception as e:
                return Response(
                    {"error": f"Error reading Excel file: {str(e)}"},
                    status=status.HTTP_400_BAD_REQUEST
                )
            
            # Get headers
            headers = [cell.value for cell in ws[1]]
            
            # Validate required headers
            required_headers = ['employee_id', 'loan_type_code', 'loan_amount', 'loan_date', 'total_installments']
            missing_headers = [h for h in required_headers if h not in headers]
            if missing_headers:
                return Response(
                    {"error": f"Missing required columns: {', '.join(missing_headers)}"},
                    status=status.HTTP_400_BAD_REQUEST
                )
            
            # Process rows
            created_loans = []
            failed_rows = []
            
            for row_num, row in enumerate(ws.iter_rows(min_row=2, values_only=True), start=2):
                # Skip empty rows
                if not any(row):
                    continue
                
                # Create dictionary from row
                row_data = dict(zip(headers, row))
                
                # Skip sample/header rows
                if row_data.get('employee_id') in ['employee_id', 'EMP001', None]:
                    continue
                
                try:
                    with transaction.atomic():
                        # Get employee
                        employee_id = str(row_data.get('employee_id', '')).strip()
                        if not employee_id:
                            failed_rows.append({
                                'row': row_num,
                                'employee_id': employee_id,
                                'error': 'Employee ID is required'
                            })
                            continue
                        
                        try:
                            employee = EmployeeBasicInformation.objects.get(
                                employee_id=employee_id,
                                employee_company__in=companies,
                                employee_working_location__in=locations
                            )
                        except EmployeeBasicInformation.DoesNotExist:
                            failed_rows.append({
                                'row': row_num,
                                'employee_id': employee_id,
                                'error': 'Employee not found or not in your scope'
                            })
                            continue
                        
                        # Get loan type
                        loan_type_code = str(row_data.get('loan_type_code', '')).strip()
                        try:
                            loan_type = LoanType.objects.get(
                                loan_code=loan_type_code,
                                company__in=companies,
                                is_active=True,
                                max_loan_calculation_type='FIXED'
                            )
                        except LoanType.DoesNotExist:
                            failed_rows.append({
                                'row': row_num,
                                'employee_id': employee_id,
                                'error': f'Loan type "{loan_type_code}" not found or not a FIXED type'
                            })
                            continue
                        
                        # Validate loan amount
                        try:
                            loan_amount = Decimal(str(row_data.get('loan_amount', 0)))
                        except (ValueError, TypeError):
                            failed_rows.append({
                                'row': row_num,
                                'employee_id': employee_id,
                                'error': 'Invalid loan amount format'
                            })
                            continue
                        
                        if loan_amount <= 0:
                            failed_rows.append({
                                'row': row_num,
                                'employee_id': employee_id,
                                'error': 'Loan amount must be greater than 0'
                            })
                            continue
                        
                        # Check max loan amount
                        if loan_amount > loan_type.max_loan_amount:
                            failed_rows.append({
                                'row': row_num,
                                'employee_id': employee_id,
                                'error': f'Loan amount exceeds maximum limit of {loan_type.max_loan_amount}'
                            })
                            continue
                        
                        # Check for existing active loans of same type
                        existing_active = EmployeeLoan.objects.filter(
                            employee=employee,
                            loan_type=loan_type,
                            status__in=['APPROVED', 'ACTIVE']
                        ).exists()
                        
                        if existing_active:
                            failed_rows.append({
                                'row': row_num,
                                'employee_id': employee_id,
                                'error': f'Employee already has an active loan of type {loan_type_code}'
                            })
                            continue
                        
                        # Parse loan date
                        loan_date_value = row_data.get('loan_date')
                        if isinstance(loan_date_value, datetime):
                            loan_date = loan_date_value.date()
                        elif isinstance(loan_date_value, str):
                            try:
                                loan_date = datetime.strptime(loan_date_value, '%Y-%m-%d').date()
                            except ValueError:
                                failed_rows.append({
                                    'row': row_num,
                                    'employee_id': employee_id,
                                    'error': 'Invalid loan_date format. Use YYYY-MM-DD'
                                })
                                continue
                        else:
                            failed_rows.append({
                                'row': row_num,
                                'employee_id': employee_id,
                                'error': 'Loan date is required'
                            })
                            continue
                        
                        # Validate total installments
                        try:
                            total_installments = int(row_data.get('total_installments', 0))
                        except (ValueError, TypeError):
                            failed_rows.append({
                                'row': row_num,
                                'employee_id': employee_id,
                                'error': 'Invalid total_installments format'
                            })
                            continue
                        
                        if total_installments <= 0 or total_installments > loan_type.max_repayment_period_months:
                            failed_rows.append({
                                'row': row_num,
                                'employee_id': employee_id,
                                'error': f'Installments must be between 1 and {loan_type.max_repayment_period_months}'
                            })
                            continue
                        
                        # Parse repayment start date (optional)
                        repayment_start_date = None
                        repayment_date_value = row_data.get('repayment_start_date')
                        if repayment_date_value:
                            if isinstance(repayment_date_value, datetime):
                                repayment_start_date = repayment_date_value.date()
                            elif isinstance(repayment_date_value, str):
                                try:
                                    repayment_start_date = datetime.strptime(repayment_date_value, '%Y-%m-%d').date()
                                except ValueError:
                                    failed_rows.append({
                                        'row': row_num,
                                        'employee_id': employee_id,
                                        'error': 'Invalid repayment_start_date format. Use YYYY-MM-DD'
                                    })
                                    continue
                        
                        # Calculate installment amount
                        interest_rate = loan_type.interest_rate
                        if interest_rate > 0:
                            total_with_interest = loan_amount * (1 + (interest_rate / 100))
                        else:
                            total_with_interest = loan_amount
                        
                        installment_amount = total_with_interest / total_installments
                        
                        # Get remarks
                        remarks = str(row_data.get('remarks', '')).strip() if row_data.get('remarks') else ''
                        
                        # Add upload info to remarks
                        timestamp = timezone.now().strftime("%Y-%m-%d %H:%M")
                        approver_name = approver.employee_first_name if approver else "System"
                        upload_remark = f"[{timestamp}] Bulk uploaded and auto-approved by {approver_name}"
                        
                        if remarks:
                            final_remarks = f"{remarks}\n\n{upload_remark}"
                        else:
                            final_remarks = upload_remark
                        
                        # Create loan
                        loan = EmployeeLoan.objects.create(
                            employee=employee,
                            loan_type=loan_type,
                            loan_amount=loan_amount,
                            interest_rate=interest_rate,
                            loan_date=loan_date,
                            repayment_start_date=repayment_start_date,
                            total_installments=total_installments,
                            installment_amount=installment_amount,
                            total_paid=Decimal('0'),
                            remaining_balance=loan_amount,
                            status='APPROVED',  # Auto-approve
                            approved_by=approver,
                            approved_at=timezone.now(),
                            remarks=final_remarks
                        )
                        
                        created_loans.append({
                            'row': row_num,
                            'loan_id': loan.id,
                            'employee_id': employee_id,
                            'loan_amount': float(loan_amount),
                            'loan_type': loan_type_code
                        })
                        
                except Exception as e:
                    failed_rows.append({
                        'row': row_num,
                        'employee_id': row_data.get('employee_id', 'Unknown'),
                        'error': str(e)
                    })
            
            # Log the bulk upload action
            self.log_action(
                request=request,
                action='BULK_UPLOAD',
                model_name='EmployeeLoan',
                record_id='bulk',
                changes={
                    'total_processed': len(created_loans) + len(failed_rows),
                    'successful': len(created_loans),
                    'failed': len(failed_rows)
                }
            )
            
            # Prepare response
            response_data = {
                'message': f'Bulk upload completed. {len(created_loans)} loans created, {len(failed_rows)} failed.',
                'summary': {
                    'total_processed': len(created_loans) + len(failed_rows),
                    'successful': len(created_loans),
                    'failed': len(failed_rows)
                },
                'created_loans': created_loans,
                'failed_rows': failed_rows
            }
            
            return Response(response_data, status=status.HTTP_201_CREATED)
            
        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)
        
    @require_permission(['employee-loans'],['export'])
    @action(detail=False, methods=['get'], url_path='export-pdf')
    def export_loans_pdf(self, request):
        """Export employee loans as PDF report"""
        try:
            company_id = request.query_params.get('company_id')
            employee_id = request.query_params.get('employee_id')
            status_filter = request.query_params.get('status')
            start_date = request.query_params.get('start_date')
            end_date = request.query_params.get('end_date')
            location_id = request.query_params.get('location_id')
            loan_type_id = request.query_params.get('loan_type_id')
            detailed_breakdown = request.query_params.get('detailed_breakdown')

            if detailed_breakdown == 'true':
                detailed_breakdown = True
            else:
                detailed_breakdown = False
            
            if not company_id:
                return Response(
                    {"error": "company_id parameter is required"},
                    status=status.HTTP_400_BAD_REQUEST
                )
            
            try:
                company = Company.objects.get(id=company_id)
            except Company.DoesNotExist:
                return Response(
                    {"error": f"Company with ID {company_id} not found"},
                    status=status.HTTP_404_NOT_FOUND
                )
            
            queryset = EmployeeLoan.objects.filter(
                employee__employee_company_id=company_id
            ).select_related(
                'employee__employee_department',
                'employee__employee_designation',
                'employee__employee_working_location',
                'loan_type',
                'approved_by'
            ).prefetch_related(
                Prefetch(
                    'repayments',
                    queryset=LoanRepayment.objects.select_related('pay_period').order_by('repayment_date')
                )
            ).order_by('employee__employee_id')
            
            if employee_id:
                queryset = queryset.filter(employee__employee_id=employee_id)
            if status_filter:
                queryset = queryset.filter(status=status_filter)
            if start_date:
                queryset = queryset.filter(loan_date__gte=start_date)
            if end_date:
                queryset = queryset.filter(loan_date__lte=end_date)
            if location_id:
                queryset = queryset.filter(employee__employee_working_location__id=location_id)
            if loan_type_id:
                queryset = queryset.filter(loan_type__id=loan_type_id)
            
            queryset = queryset.order_by('-loan_date')
            
            
            buffer = io.BytesIO()
            doc = SimpleDocTemplate(
                buffer, 
                pagesize=landscape(A4),
                rightMargin=0.5*inch,
                leftMargin=0.5*inch,
                topMargin=0.3*inch,
                bottomMargin=0.7*inch
            )
            
            styles = getSampleStyleSheet()
            story = []
            
            title_style = ParagraphStyle(
                'CustomTitle',
                parent=styles['Heading1'],
                fontSize=15,
                spaceAfter=10,
                alignment=1
            )
            
            subtitle_style = ParagraphStyle(
                'CustomSubtitle',
                parent=styles['Heading2'],
                fontSize=12,
                spaceAfter=10,
                alignment=1
            )
            
            if company.logo and os.path.exists(company.logo.path):
                logo = Image(company.logo.path, width=90, height=90)
                logo.hAlign = 'LEFT'
            else:
                logo = Spacer(1, 90)
            
            title = Paragraph(f"{company.name.upper()}<br/>", title_style)
            
            filter_text = "Employee Loan Report"
            if employee_id:
                emp = EmployeeBasicInformation.objects.filter(employee_id=employee_id).first()
                if emp:
                    filter_text += f"<br/>Employee: {emp.employee_full_name()} ({employee_id})"
            if status_filter:
                filter_text += f"<br/>Status: {status_filter}"
            if start_date or end_date:
                date_range = f"<br/>Period: {start_date or 'Start'} to {end_date or 'Present'}"
                filter_text += date_range
            
            sub_heading = Paragraph(filter_text, subtitle_style)
            
            nexora_logo = NumberedCanvas.get_nexora_logo()
            
            header_table = Table(
                [[logo, title, nexora_logo]],
                colWidths=[90, doc.width - 180, 90],
                rowHeights=90
            )
            
            header_table.setStyle(TableStyle([
                ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
                ('ALIGN', (0, 0), (0, 0), 'LEFT'),
                ('ALIGN', (1, 0), (1, 0), 'CENTER'),
                ('ALIGN', (2, 0), (2, 0), 'RIGHT'),
                ('LEFTPADDING', (0, 0), (-1, -1), 0),
                ('RIGHTPADDING', (0, 0), (-1, -1), 0),
                ('TOPPADDING', (0, 0), (-1, -1), 0),
                ('BOTTOMPADDING', (0, 0), (-1, -1), 0),
            ]))
            
            story.append(header_table)
            story.append(Spacer(1, 5))
            story.append(sub_heading)
            story.append(Spacer(1, 15))
            
            total_loans = queryset.count()
            total_amount = queryset.aggregate(Sum('loan_amount'))['loan_amount__sum'] or 0
            total_paid = queryset.aggregate(Sum('total_paid'))['total_paid__sum'] or 0
            total_outstanding = queryset.aggregate(Sum('remaining_balance'))['remaining_balance__sum'] or 0
            
            summary_style = ParagraphStyle(
                'Summary',
                parent=styles['Normal'],
                fontSize=10,
                spaceAfter=5
            )
            
            summary_text = f"""
            <b>Summary:</b> Total Loans: {total_loans} | 
            Total Amount: {total_amount:,.2f} | 
            Total Paid: {total_paid:,.2f} | 
            Outstanding: {total_outstanding:,.2f}
            """
            story.append(Paragraph(summary_text, summary_style))
            story.append(Spacer(1, 10))

            cell_style = ParagraphStyle(
                'CellStyle',
                parent=styles['Normal'],
                fontSize=7,
                leading=9,
                alignment=0
            )

            cell_style_center = ParagraphStyle(
                'CellStyleCenter',
                parent=styles['Normal'],
                fontSize=7,
                leading=9,
                alignment=1
            )

            header_style_center = ParagraphStyle(
                'CellStyleCenter',
                parent=styles['Normal'],
                fontSize=8,
                leading=9,
                alignment=1,
                textColor=colors.white
            )

            loan_header_style = ParagraphStyle(
                'LoanHeader',
                parent=styles['Normal'],
                fontSize=9,
                spaceAfter=5,
                spaceBefore=10,
                textColor=colors.darkblue
            )

            cell_style_right = ParagraphStyle(
                'CellStyleRight',
                parent=styles['Normal'],
                fontSize=7,
                leading=9,
                alignment=2
            )
            
            table_data = [[
                Paragraph('<b>S/N</b>', header_style_center),
                Paragraph('<b>Employee ID</b>', header_style_center),
                Paragraph('<b>Employee Name</b>', header_style_center),
                Paragraph('<b>Department</b>', header_style_center),
                Paragraph('<b>Designation</b>', header_style_center),
                Paragraph('<b>Loan Type</b>', header_style_center),
                Paragraph('<b>Loan Date</b>', header_style_center),
                Paragraph('<b>Amount</b>', header_style_center),
                Paragraph('<b>Interest Rate</b>', header_style_center),
                Paragraph('<b>Paid</b>', header_style_center),
                Paragraph('<b>Balance</b>', header_style_center),
                Paragraph('<b>Installments</b>', header_style_center),
                Paragraph('<b>Installment Amount</b>', header_style_center),
                Paragraph('<b>Status</b>', header_style_center),
                Paragraph('<b>Approved By</b>', header_style_center)
            ]]
            
            for idx, loan in enumerate(queryset, start=1):
                table_data.append([
                    Paragraph(str(idx), cell_style_center),
                    Paragraph(loan.employee.employee_id, cell_style),
                    Paragraph(loan.employee.employee_full_name(), cell_style),
                    Paragraph(loan.employee.employee_department.name if loan.employee.employee_department else 'N/A', cell_style),
                    Paragraph(loan.employee.employee_designation.title if loan.employee.employee_designation else 'N/A', cell_style),
                    Paragraph(loan.loan_type.loan_name, cell_style),
                    Paragraph(loan.loan_date.strftime('%Y-%m-%d'), cell_style_center),
                    Paragraph(f"{loan.loan_amount:,.2f}", cell_style_right),
                    Paragraph(f"{loan.interest_rate}%", cell_style_center),
                    Paragraph(f"{loan.total_paid:,.2f}", cell_style_right),
                    Paragraph(f"{loan.remaining_balance:,.2f}", cell_style_right),
                    Paragraph(str(loan.total_installments), cell_style_center),
                    Paragraph(str(loan.installment_amount), cell_style_center),
                    Paragraph(loan.get_status_display(), cell_style_center),
                    Paragraph(loan.approved_by.employee_full_name() if loan.approved_by else 'N/A', cell_style)
                ])
            
            totals_row = [
                Paragraph('<b>TOTAL</b>', header_style_center),
                Paragraph('', cell_style),
                Paragraph('', cell_style),
                Paragraph('', cell_style),
                Paragraph('', cell_style),
                Paragraph('', cell_style),
                Paragraph('', cell_style),
                Paragraph(f"<b>{total_amount:,.2f}</b>", cell_style_right),
                Paragraph('', cell_style),
                Paragraph(f"<b>{total_paid:,.2f}</b>", cell_style_right),
                Paragraph(f"<b>{total_outstanding:,.2f}</b>", cell_style_right),
                Paragraph('', cell_style),
                Paragraph('', cell_style),
                Paragraph('', cell_style),
                Paragraph('', cell_style)
            ]
            table_data.append(totals_row)
            
            col_widths = [
                0.35*inch,   # S/N
                0.7*inch,    # Employee ID
                1.0*inch,    # Employee Name
                0.75*inch,   # Department
                0.75*inch,   # Designation
                0.75*inch,   # Loan Type
                0.7*inch,    # Loan Date
                0.7*inch,    # Amount
                0.55*inch,   # Interest Rate
                0.7*inch,    # Paid
                0.7*inch,    # Balance
                0.55*inch,   # Installments
                0.7*inch,    # Installment Amount
                0.75*inch,   # Status
                1.0*inch     # Approved By
            ]
            
            data_table = Table(table_data, colWidths=col_widths, repeatRows=1)
            data_table.setStyle(TableStyle([
                ('BACKGROUND', (0, 0), (-1, 0), colors.seagreen),
                ('TEXTCOLOR', (0, 0), (-1, 0), colors.white),
                ('ALIGN', (0, 0), (-1, 0), 'CENTER'),
                ('FONTNAME', (0, 0), (-1, 0), 'Helvetica-Bold'),
                ('FONTSIZE', (0, 0), (-1, 0), 8),
                ('BOTTOMPADDING', (0, 0), (-1, 0), 8),
                ('ALIGN', (0, 1), (0, -1), 'CENTER'),
                ('ALIGN', (1, 1), (5, -1), 'LEFT'),
                ('ALIGN', (6, 1), (6, -1), 'CENTER'),
                ('ALIGN', (7, 1), (7, -1), 'RIGHT'),
                ('ALIGN', (8, 1), (8, -1), 'CENTER'),
                ('ALIGN', (9, 1), (10, -1), 'RIGHT'),
                ('ALIGN', (11, 1), (-1, -1), 'CENTER'),
                ('FONTNAME', (0, 1), (-1, -1), 'Helvetica'),
                ('FONTSIZE', (0, 1), (-1, -1), 7),
                ('ROWBACKGROUNDS', (0, 1), (-1, -1), [colors.white]),
                ('GRID', (0, 0), (-1, -1), 0.5, colors.black),
                ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
                ('LEFTPADDING', (0, 0), (-1, -1), 3),
                ('RIGHTPADDING', (0, 0), (-1, -1), 3),
                ('TOPPADDING', (0, 0), (-1, -1), 4),
                ('BOTTOMPADDING', (0, 0), (-1, -1), 4),
            ]))
            
            story.append(data_table)

            if detailed_breakdown:
                story.append(Spacer(1, 30))

                breakdown_title_style = ParagraphStyle(
                    'BreakdownTitle',
                    parent=styles['Heading2'],
                    fontSize=12,
                    spaceAfter=10,
                    spaceBefore=15,
                    alignment=1
                )

                story.append(Paragraph("<b>DETAILED REPAYMENT BREAKDOWN</b>", breakdown_title_style))
                story.append(Spacer(1, 15))

                for loan in queryset:
                    repayments = loan.repayments.all()
                    loan_info = (
                        f"<b>Employee:</b> {loan.employee.employee_full_name()} ({loan.employee.employee_id}) | {loan.employee.employee_department.name}, {loan.employee.employee_designation.title }"
                    )
                    story.append(Paragraph(loan_info, loan_header_style))
                    # Loan info header table
                    loan_info_data = [[
                        Paragraph('<b>Employee ID</b>', header_style_center),
                        Paragraph('<b>Employee Name</b>', header_style_center),
                        Paragraph('<b>Loan Type</b>', header_style_center),
                        Paragraph('<b>Loan Date</b>', header_style_center),
                        Paragraph('<b>Loan Amount</b>', header_style_center),
                        Paragraph('<b>Total Paid</b>', header_style_center),
                        Paragraph('<b>Remaining Balance</b>', header_style_center),
                        Paragraph('<b>Status</b>', header_style_center),
                    ]]
                    
                    loan_info_data.append([
                        Paragraph(loan.employee.employee_id, cell_style),
                        Paragraph(loan.employee.employee_full_name(), cell_style),
                        Paragraph(loan.loan_type.loan_name, cell_style),
                        Paragraph(loan.loan_date.strftime('%Y-%m-%d'), cell_style_center),
                        Paragraph(f"{loan.loan_amount:,.2f}", cell_style_right),
                        Paragraph(f"{loan.total_paid:,.2f}", cell_style_right),
                        Paragraph(f"{loan.remaining_balance:,.2f}", cell_style_right),
                        Paragraph(loan.get_status_display(), cell_style_center),
                    ])
                    
                    loan_info_col_widths = [
                        1.2*inch,    # Employee ID
                        1.85*inch,   # Employee Name
                        1.4*inch,    # Loan Type
                        1.1*inch,    # Loan Date
                        1.2*inch,    # Loan Amount
                        1.2*inch,    # Total Paid
                        1.45*inch,   # Remaining Balance
                        1.25*inch,   # Status
                    ]
                    
                    loan_info_table = Table(loan_info_data, colWidths=loan_info_col_widths, repeatRows=1)
                    loan_info_table.setStyle(TableStyle([
                        ('BACKGROUND', (0, 0), (-1, 0), colors.seagreen),
                        ('TEXTCOLOR', (0, 0), (-1, 0), colors.white),
                        ('ALIGN', (0, 0), (-1, 0), 'CENTER'),
                        ('FONTNAME', (0, 0), (-1, 0), 'Helvetica-Bold'),
                        ('FONTSIZE', (0, 0), (-1, 0), 8),
                        ('BOTTOMPADDING', (0, 0), (-1, 0), 8),
                        ('FONTNAME', (0, 1), (-1, -1), 'Helvetica'),
                        ('FONTSIZE', (0, 1), (-1, -1), 7),
                        ('ROWBACKGROUNDS', (0, 1), (-1, -1), [colors.white]),
                        ('GRID', (0, 0), (-1, -1), 0.5, colors.black),
                        ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
                        ('LEFTPADDING', (0, 0), (-1, -1), 3),
                        ('RIGHTPADDING', (0, 0), (-1, -1), 3),
                        ('TOPPADDING', (0, 0), (-1, -1), 4),
                        ('BOTTOMPADDING', (0, 0), (-1, -1), 4),
                    ]))
                    
                    story.append(loan_info_table)
                    story.append(Spacer(1, 5))
                    
                    # Repayment details table
                    repayment_data = [[
                        Paragraph('<b>S/N</b>', header_style_center),
                        Paragraph('<b>Pay Period</b>', header_style_center),
                        Paragraph('<b>Repayment Date</b>', header_style_center),
                        Paragraph('<b>Principal</b>', header_style_center),
                        Paragraph('<b>Interest</b>', header_style_center),
                        Paragraph('<b>Amount Paid</b>', header_style_center),
                        Paragraph('<b>Balance After</b>', header_style_center),
                        Paragraph('<b>Remarks</b>', header_style_center),
                    ]]
                    
                    if repayments.exists():
                        running_balance = loan.loan_amount
                        for idx, repayment in enumerate(repayments, start=1):
                            running_balance -= repayment.amount_paid
                            repayment_data.append([
                                Paragraph(str(idx), cell_style_center),
                                Paragraph(
                                    repayment.pay_period.period_name if repayment.pay_period else 'N/A', 
                                    cell_style
                                ),
                                Paragraph(repayment.repayment_date.strftime('%Y-%m-%d'), cell_style_center),
                                Paragraph(f"{repayment.principal_amount:,.2f}", cell_style_right),
                                Paragraph(f"{repayment.interest_amount:,.2f}", cell_style_right),
                                Paragraph(f"{repayment.amount_paid:,.2f}", cell_style_right),
                                Paragraph(f"{max(running_balance, 0):,.2f}", cell_style_right),
                                Paragraph(repayment.remarks[:30] + '...' if len(repayment.remarks) > 30 else repayment.remarks, cell_style),
                            ])
                        
                        # Totals row for repayments
                        total_principal = sum(r.principal_amount for r in repayments)
                        total_interest = sum(r.interest_amount for r in repayments)
                        total_amount_paid = sum(r.amount_paid for r in repayments)
                        
                        repayment_data.append([
                            Paragraph('<b>TOTAL</b>', header_style_center),
                            Paragraph('', cell_style),
                            Paragraph('', cell_style),
                            Paragraph(f"<b>{total_principal:,.2f}</b>", cell_style_right),
                            Paragraph(f"<b>{total_interest:,.2f}</b>", cell_style_right),
                            Paragraph(f"<b>{total_amount_paid:,.2f}</b>", cell_style_right),
                            Paragraph(f"<b>{loan.remaining_balance:,.2f}</b>", cell_style_right),
                            Paragraph('', cell_style),
                        ])
                    else:
                        # No repayments row
                        repayment_data.append([
                            Paragraph('-', cell_style_center),
                            Paragraph('No repayments recorded', cell_style),
                            Paragraph('-', cell_style_center),
                            Paragraph('0.00', cell_style_right),
                            Paragraph('0.00', cell_style_right),
                            Paragraph('0.00', cell_style_right),
                            Paragraph(f"{loan.remaining_balance:,.2f}", cell_style_right),
                            Paragraph('', cell_style),
                        ])
                    
                    repayment_col_widths = [
                        1.2*inch,    # S/N
                        1.85*inch,    # Pay Period
                        1.4*inch,    # Repayment Date
                        1.1*inch,    # Principal
                        1.2*inch,    # Interest
                        1.2*inch,    # Amount Paid
                        1.45*inch,    # Balance After
                        1.25*inch,   # Remarks
                    ]
                    
                    repayment_table = Table(repayment_data, colWidths=repayment_col_widths, repeatRows=1)
                    
                    table_style_list = [
                        ('BACKGROUND', (0, 0), (-1, 0), colors.gray),
                        ('TEXTCOLOR', (0, 0), (-1, 0), colors.white),
                        ('ALIGN', (0, 0), (-1, 0), 'CENTER'),
                        ('FONTNAME', (0, 0), (-1, 0), 'Helvetica-Bold'),
                        ('FONTSIZE', (0, 0), (-1, 0), 8),
                        ('BOTTOMPADDING', (0, 0), (-1, 0), 8),
                        ('FONTNAME', (0, 1), (-1, -1), 'Helvetica'),
                        ('FONTSIZE', (0, 1), (-1, -1), 7),
                        ('ROWBACKGROUNDS', (0, 1), (-1, -1), [colors.white]),
                        ('GRID', (0, 0), (-1, -1), 0.5, colors.black),
                        ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
                        ('LEFTPADDING', (0, 0), (-1, -1), 3),
                        ('RIGHTPADDING', (0, 0), (-1, -1), 3),
                        ('TOPPADDING', (0, 0), (-1, -1), 4),
                        ('BOTTOMPADDING', (0, 0), (-1, -1), 4),
                    ]
                    
                    # Add totals row styling only if there are repayments
                    if repayments.exists():
                        table_style_list.append(('BACKGROUND', (0, -1), (-1, -1), colors.lightgrey))
                    
                    repayment_table.setStyle(TableStyle(table_style_list))
                    
                    story.append(repayment_table)
                    story.append(Spacer(1, 10))
                    # Separator line
                    separator_style = ParagraphStyle(
                        'Separator',
                        parent=styles['Normal'],
                        fontSize=8,
                        alignment=1,
                        textColor=colors.grey
                    )
                    story.append(Paragraph('-' * 150, separator_style))
                    story.append(Spacer(1, 15))
                    

            doc.build(story, canvasmaker=NumberedCanvas)
            
            self.log_action(
                request=request,
                action='EXPORT',
                model_name='EmployeeLoan',
                record_id=f'pdf_export_company_{company_id}',
                changes={'filters': request.query_params.dict()}
            )
            
            buffer.seek(0)
            response = HttpResponse(buffer.getvalue(), content_type='application/pdf')
            filename = f'{company.name}_Employee_Loans_{datetime.now().strftime("%Y%m%d_%H%M%S")}.pdf'
            response['Content-Disposition'] = f'attachment; filename="{filename}"'
            
            return response
            
        except Exception as e:
            return Response(
                {"error": str(e)},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )
        
    @require_permission(['employee-loans'],['excel_export'])
    @action(detail=False, methods=['get'], url_path='export-excel')
    def export_loans_excel(self, request):
        """Export employee loans as Excel spreadsheet"""
        try:
            company_id = request.query_params.get('company_id')
            employee_id = request.query_params.get('employee_id')
            status_filter = request.query_params.get('status')
            start_date = request.query_params.get('start_date')
            end_date = request.query_params.get('end_date')
            location_id = request.query_params.get('location_id')
            loan_type_id = request.query_params.get('loan_type_id')
            detailed_breakdown = request.query_params.get('detailed_breakdown')

            if detailed_breakdown == 'true':
                detailed_breakdown = True
            else:
                detailed_breakdown = False
            
            if not company_id:
                return Response(
                    {"error": "company_id parameter is required"},
                    status=status.HTTP_400_BAD_REQUEST
                )
            
            try:
                company = Company.objects.get(id=company_id)
            except Company.DoesNotExist:
                return Response(
                    {"error": f"Company with ID {company_id} not found"},
                    status=status.HTTP_404_NOT_FOUND
                )
            
            queryset = EmployeeLoan.objects.filter(
                employee__employee_company_id=company_id
            ).select_related(
                'employee__employee_department',
                'employee__employee_designation',
                'employee__employee_working_location',
                'loan_type',
                'approved_by'
            ).prefetch_related(
                Prefetch(
                    'repayments',
                    queryset=LoanRepayment.objects.select_related('pay_period').order_by('repayment_date')
                )
            ).order_by('employee__employee_id')
            
            if employee_id:
                queryset = queryset.filter(employee__employee_id=employee_id)
            if status_filter:
                queryset = queryset.filter(status=status_filter)
            if start_date:
                queryset = queryset.filter(loan_date__gte=start_date)
            if end_date:
                queryset = queryset.filter(loan_date__lte=end_date)
            if location_id:
                queryset = queryset.filter(employee__employee_working_location__id=location_id)
            if loan_type_id:
                queryset = queryset.filter(loan_type__id=loan_type_id)
            
            queryset = queryset.order_by('-loan_date')
            
            wb = Workbook()
            ws = wb.active
            ws.title = "Employee Loans"
            
            header_font = Font(bold=True, color="FFFFFF", size=11)
            header_fill = PatternFill(start_color="00B050", end_color="00B050", fill_type="solid")
            header_alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
            
            title_font = Font(bold=True, size=14)
            title_alignment = Alignment(horizontal="center", vertical="center")
            
            border = Border(
                left=Side(style='thin'),
                right=Side(style='thin'),
                top=Side(style='thin'),
                bottom=Side(style='thin')
            )
            
            ws.merge_cells('A1:Q1')
            ws['A1'] = f"{company.name.upper()} - Employee Loan Report"
            ws['A1'].font = title_font
            ws['A1'].alignment = title_alignment
            
            filter_info = f"Generated: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}"
            if employee_id:
                emp = EmployeeBasicInformation.objects.filter(employee_id=employee_id).first()
                if emp:
                    filter_info += f" | Employee: {emp.employee_full_name()} ({employee_id})"
            if status_filter:
                filter_info += f" | Status: {status_filter}"
            if start_date or end_date:
                filter_info += f" | Period: {start_date or 'Start'} to {end_date or 'Present'}"
            
            ws.merge_cells('A2:Q2')
            ws['A2'] = filter_info
            ws['A2'].alignment = Alignment(horizontal="center")
            
            total_loans = queryset.count()
            total_amount = queryset.aggregate(Sum('loan_amount'))['loan_amount__sum'] or 0
            total_paid = queryset.aggregate(Sum('total_paid'))['total_paid__sum'] or 0
            total_outstanding = queryset.aggregate(Sum('remaining_balance'))['remaining_balance__sum'] or 0
            
            ws.merge_cells('A4:Q4')
            summary_text = (f"Summary: Total Loans: {total_loans} | "
                        f"Total Amount: {total_amount:,.2f} | "
                        f"Total Paid: {total_paid:,.2f} | "
                        f"Outstanding: {total_outstanding:,.2f}")
            ws['A4'] = summary_text
            ws['A4'].font = Font(bold=True)
            ws['A4'].alignment = Alignment(horizontal="center")
            
            headers = [
                'S/N',
                'Employee ID',
                'Employee Name',
                'Department',
                'Designation',
                'Location',
                'Loan Type',
                'Loan Date',
                'Repayment Start',
                'Amount',
                'Interest Rate',
                'Installments',
                'Installment Amount',
                'Total Paid',
                'Balance',
                'Status',
                'Approved By',
                'Approved Date',
                'Remarks'
            ]
            
            row = 6
            for col, header in enumerate(headers, start=1):
                cell = ws.cell(row=row, column=col, value=header)
                cell.font = header_font
                cell.fill = header_fill
                cell.alignment = header_alignment
                cell.border = border
            
            row = 7
            for idx, loan in enumerate(queryset, start=1):
                ws.cell(row=row, column=1, value=idx)
                ws.cell(row=row, column=2, value=loan.employee.employee_id)
                ws.cell(row=row, column=3, value=loan.employee.employee_full_name())
                ws.cell(row=row, column=4, value=loan.employee.employee_department.name if loan.employee.employee_department else 'N/A')
                ws.cell(row=row, column=5, value=loan.employee.employee_designation.title if loan.employee.employee_designation else 'N/A')
                ws.cell(row=row, column=6, value=loan.employee.employee_working_location.name if loan.employee.employee_working_location else 'N/A')
                ws.cell(row=row, column=7, value=loan.loan_type.loan_name)
                ws.cell(row=row, column=8, value=loan.loan_date.strftime('%Y-%m-%d'))
                ws.cell(row=row, column=9, value=loan.repayment_start_date.strftime('%Y-%m-%d') if loan.repayment_start_date else 'N/A')
                ws.cell(row=row, column=10, value=float(loan.loan_amount))
                ws.cell(row=row, column=11, value=float(loan.interest_rate))
                ws.cell(row=row, column=12, value=loan.total_installments)
                ws.cell(row=row, column=13, value=float(loan.installment_amount))
                ws.cell(row=row, column=14, value=float(loan.total_paid))
                ws.cell(row=row, column=15, value=float(loan.remaining_balance))
                ws.cell(row=row, column=16, value=loan.get_status_display())
                ws.cell(row=row, column=17, value=loan.approved_by.employee_full_name() if loan.approved_by else 'N/A')
                ws.cell(row=row, column=18, value=loan.approved_at.strftime('%Y-%m-%d %H:%M') if loan.approved_at else 'N/A')
                ws.cell(row=row, column=19, value=loan.remarks or '')
                
                for col in range(1, 20):
                    cell = ws.cell(row=row, column=col)
                    cell.border = border
                    if col == 1:
                        cell.alignment = Alignment(horizontal="center")
                    elif col in [10, 13, 14, 15]:
                        cell.alignment = Alignment(horizontal="right")
                        cell.number_format = '#,##0.00'
                    elif col == 11:
                        cell.alignment = Alignment(horizontal="center")
                        cell.number_format = '0.00"%"'
                    elif col == 12:
                        cell.alignment = Alignment(horizontal="center")
                
                row += 1

            totals_row = row
            ws.cell(row=totals_row, column=1, value='TOTAL').font = Font(bold=True)
            ws.cell(row=totals_row, column=10, value=float(total_amount)).font = Font(bold=True)
            ws.cell(row=totals_row, column=10).number_format = '#,##0.00'
            ws.cell(row=totals_row, column=14, value=float(total_paid)).font = Font(bold=True)
            ws.cell(row=totals_row, column=14).number_format = '#,##0.00'
            ws.cell(row=totals_row, column=15, value=float(total_outstanding)).font = Font(bold=True)
            ws.cell(row=totals_row, column=15).number_format = '#,##0.00'
            
            totals_fill = PatternFill(start_color="ADD8E6", end_color="ADD8E6", fill_type="solid")
            for col in range(1, 20):
                cell = ws.cell(row=totals_row, column=col)
                cell.fill = totals_fill
                cell.border = border
                if col in [10, 14, 15]:
                    cell.alignment = Alignment(horizontal="right")
                elif col == 1:
                    cell.alignment = Alignment(horizontal="center")
            
            column_widths = {
                'A': 6,   # S/N
                'B': 12,  # Employee ID
                'C': 20,  # Employee Name
                'D': 15,  # Department
                'E': 15,  # Designation
                'F': 15,  # Location
                'G': 15,  # Loan Type
                'H': 12,  # Loan Date
                'I': 15,  # Repayment Start
                'J': 12,  # Amount
                'K': 12,  # Interest Rate
                'L': 12,  # Installments
                'M': 15,  # Installment Amount
                'N': 12,  # Total Paid
                'O': 12,  # Balance
                'P': 15,  # Status
                'Q': 20,  # Approved By
                'R': 18,  # Approved Date
                'S': 30   # Remarks
            }
            
            for col_letter, width in column_widths.items():
                ws.column_dimensions[col_letter].width = width
            
            ws.freeze_panes = 'B7'

            if detailed_breakdown:
                employee_loans = {}
                for loan in queryset:
                    emp_key = loan.employee.employee_id
                    if emp_key not in employee_loans:
                        employee_loans[emp_key] = {
                            'employee': loan.employee,
                            'loans': []
                        }
                    employee_loans[emp_key]['loans'].append(loan)
                
                for emp_id, data in employee_loans.items():
                    employee = data['employee']
                    loans = data['loans']
                    
                    # Create sheet name (max 31 characters for Excel)
                    emp_name = employee.employee_full_name()[:15]
                    dept = employee.employee_department.name[:8] if employee.employee_department else 'N/A'
                    desig = employee.employee_designation.title[:8] if employee.employee_designation else 'N/A'
                    sheet_name = f"{emp_name} ({emp_id})"[:31]
                    
                    # Create new sheet
                    ws_emp = wb.create_sheet(title=sheet_name)
                    
                    # Employee header info
                    ws_emp.merge_cells('A1:H1')
                    ws_emp['A1'] = f"{employee.employee_full_name()} ({employee.employee_id})"
                    ws_emp['A1'].font = Font(bold=True, size=14)
                    ws_emp['A1'].alignment = Alignment(horizontal="center")
                    
                    ws_emp.merge_cells('A2:H2')
                    dept_name = employee.employee_department.name if employee.employee_department else 'N/A'
                    desig_name = employee.employee_designation.title if employee.employee_designation else 'N/A'
                    ws_emp['A2'] = f"{dept_name} | {desig_name}"
                    ws_emp['A2'].font = Font(bold=True, size=11)
                    ws_emp['A2'].alignment = Alignment(horizontal="center")
                    
                    current_row = 4
                    
                    for loan in loans:
                        repayments = loan.repayments.all()
                        
                        # Loan info header
                        ws_emp.merge_cells(f'A{current_row}:H{current_row}')
                        ws_emp[f'A{current_row}'] = f"Loan: {loan.loan_type.loan_name} | Date: {loan.loan_date.strftime('%Y-%m-%d')} | Amount: {loan.loan_amount:,.2f} | Status: {loan.get_status_display()}"
                        ws_emp[f'A{current_row}'].font = Font(bold=True, color="FFFFFF")
                        ws_emp[f'A{current_row}'].fill = PatternFill(start_color="00B050", end_color="00B050", fill_type="solid")
                        ws_emp[f'A{current_row}'].alignment = Alignment(horizontal="center")
                        current_row += 1
                        
                        # Loan summary table headers
                        loan_headers = ['Loan Amount', 'Interest Rate', 'Installments', 'Installment Amt', 'Total Paid', 'Remaining Balance', 'Repayment Start', 'Approved By']
                        for col, header in enumerate(loan_headers, start=1):
                            cell = ws_emp.cell(row=current_row, column=col, value=header)
                            cell.font = Font(bold=True, color="FFFFFF")
                            cell.fill = PatternFill(start_color="4472C4", end_color="4472C4", fill_type="solid")
                            cell.alignment = Alignment(horizontal="center")
                            cell.border = border
                        current_row += 1
                        
                        # Loan summary data
                        loan_data = [
                            float(loan.loan_amount),
                            f"{loan.interest_rate}%",
                            loan.total_installments,
                            float(loan.installment_amount),
                            float(loan.total_paid),
                            float(loan.remaining_balance),
                            loan.repayment_start_date.strftime('%Y-%m-%d') if loan.repayment_start_date else 'N/A',
                            loan.approved_by.employee_full_name() if loan.approved_by else 'N/A'
                        ]
                        for col, value in enumerate(loan_data, start=1):
                            cell = ws_emp.cell(row=current_row, column=col, value=value)
                            cell.border = border
                            if col in [1, 4, 5, 6]:
                                cell.number_format = '#,##0.00'
                                cell.alignment = Alignment(horizontal="right")
                            else:
                                cell.alignment = Alignment(horizontal="center")
                        current_row += 2
                        
                        # Repayment details header
                        ws_emp[f'A{current_row}'] = "Repayment Details"
                        ws_emp[f'A{current_row}'].font = Font(bold=True, size=11)
                        current_row += 1
                        
                        # Repayment table headers
                        repayment_headers = ['S/N', 'Pay Period', 'Repayment Date', 'Principal', 'Interest', 'Amount Paid', 'Balance After', 'Remarks']
                        for col, header in enumerate(repayment_headers, start=1):
                            cell = ws_emp.cell(row=current_row, column=col, value=header)
                            cell.font = Font(bold=True, color="FFFFFF")
                            cell.fill = PatternFill(start_color="808080", end_color="808080", fill_type="solid")
                            cell.alignment = Alignment(horizontal="center")
                            cell.border = border
                        current_row += 1
                        
                        if repayments.exists():
                            running_balance = loan.loan_amount
                            total_principal = 0
                            total_interest = 0
                            total_amount_paid = 0
                            
                            for idx, repayment in enumerate(repayments, start=1):
                                running_balance -= repayment.amount_paid
                                total_principal += repayment.principal_amount
                                total_interest += repayment.interest_amount
                                total_amount_paid += repayment.amount_paid
                                
                                repayment_data = [
                                    idx,
                                    repayment.pay_period.period_name if repayment.pay_period else 'N/A',
                                    repayment.repayment_date.strftime('%Y-%m-%d'),
                                    float(repayment.principal_amount),
                                    float(repayment.interest_amount),
                                    float(repayment.amount_paid),
                                    float(max(running_balance, 0)),
                                    repayment.remarks[:50] if repayment.remarks else ''
                                ]
                                
                                for col, value in enumerate(repayment_data, start=1):
                                    cell = ws_emp.cell(row=current_row, column=col, value=value)
                                    cell.border = border
                                    if col in [4, 5, 6, 7]:
                                        cell.number_format = '#,##0.00'
                                        cell.alignment = Alignment(horizontal="right")
                                    elif col in [1, 3]:
                                        cell.alignment = Alignment(horizontal="center")
                                current_row += 1
                            
                            # Totals row
                            totals_data = ['TOTAL', '', '', float(total_principal), float(total_interest), float(total_amount_paid), float(loan.remaining_balance), '']
                            for col, value in enumerate(totals_data, start=1):
                                cell = ws_emp.cell(row=current_row, column=col, value=value)
                                cell.font = Font(bold=True)
                                cell.fill = PatternFill(start_color="D9D9D9", end_color="D9D9D9", fill_type="solid")
                                cell.border = border
                                if col in [4, 5, 6, 7]:
                                    cell.number_format = '#,##0.00'
                                    cell.alignment = Alignment(horizontal="right")
                                elif col == 1:
                                    cell.alignment = Alignment(horizontal="center")
                            current_row += 1
                        else:
                            # No repayments row
                            ws_emp.cell(row=current_row, column=1, value='-').alignment = Alignment(horizontal="center")
                            ws_emp.cell(row=current_row, column=2, value='No repayments recorded')
                            ws_emp.cell(row=current_row, column=3, value='-').alignment = Alignment(horizontal="center")
                            ws_emp.cell(row=current_row, column=4, value=0).number_format = '#,##0.00'
                            ws_emp.cell(row=current_row, column=5, value=0).number_format = '#,##0.00'
                            ws_emp.cell(row=current_row, column=6, value=0).number_format = '#,##0.00'
                            ws_emp.cell(row=current_row, column=7, value=float(loan.remaining_balance)).number_format = '#,##0.00'
                            ws_emp.cell(row=current_row, column=8, value='')
                            for col in range(1, 9):
                                ws_emp.cell(row=current_row, column=col).border = border
                            current_row += 1
                        
                        current_row += 2  # Space between loans
                    
                    # Set column widths for employee sheet
                    emp_col_widths = {'A': 10, 'B': 20, 'C': 15, 'D': 12, 'E': 12, 'F': 12, 'G': 15, 'H': 30}
                    for col_letter, width in emp_col_widths.items():
                        ws_emp.column_dimensions[col_letter].width = width

            buffer = io.BytesIO()
            wb.save(buffer)
            
            self.log_action(
                request=request,
                action='EXPORT',
                model_name='EmployeeLoan',
                record_id=f'excel_export_company_{company_id}',
                changes={'filters': request.query_params.dict()}
            )
            
            buffer.seek(0)
            response = HttpResponse(
                buffer.getvalue(),
                content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'
            )
            filename = f'{company.name}_Employee_Loans_{datetime.now().strftime("%Y%m%d_%H%M%S")}.xlsx'
            response['Content-Disposition'] = f'attachment; filename="{filename}"'
            
            return response
            
        except Exception as e:
            return Response(
                {"error": str(e)},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )
        
    @require_permission(['employee-loans-period-details'],['export'])
    @action(detail=False, methods=['get'], url_path='export-employee-loan-periods')
    def export_employee_loan_period_details(self, request):
        try:
            export_type = request.query_params.get('export_type', 'PDF').upper()
            company_id = request.query_params.get('company_id')
            employee_id = request.query_params.get('employee_id')
            status_filter = request.query_params.get('status')
            location_id = request.query_params.get('location_id')
            pay_period_id = request.query_params.get('pay_period_id')
            
            loan_analytics = LoanAnalytics()

            if not company_id:
                return Response(
                    {"error": "company_id parameter is required"},
                    status=status.HTTP_400_BAD_REQUEST
                )
            
            try:
                company = Company.objects.get(id=company_id)
            except Company.DoesNotExist:
                return Response(
                    {"error": f"Company with ID {company_id} not found"},
                    status=status.HTTP_404_NOT_FOUND
                )
            
            if export_type == 'PDF':
                response = loan_analytics.export_employee_loan_period_details_pdf(
                    company=company,
                    employee_id=employee_id,
                    status_filter=status_filter,
                    location_id=location_id,
                    pay_period_id=pay_period_id
                )
            elif export_type == 'EXCEL':
                response = loan_analytics.export_employee_loan_period_details_excel(
                    company=company,
                    employee_id=employee_id,
                    status_filter=status_filter,
                    location_id=location_id,
                    pay_period_id=pay_period_id
                )
            else:
                return Response(
                    {"error": "export_type must be 'PDF' or 'EXCEL'"},
                    status=status.HTTP_400_BAD_REQUEST
                )
            
            self.log_action(
                request=request,
                action='EXPORT',
                model_name='LoanAnalytics',
                record_id=f'period_details_export_{export_type.lower()}_company_{company_id}',
                changes={'filters': request.query_params.dict()}
            )
            
            return response
            
        except Exception as e:
            return Response(
                {"error": str(e)},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )