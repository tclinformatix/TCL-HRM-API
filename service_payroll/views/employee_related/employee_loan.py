from django.db import transaction
from django.db.models import Sum
from django.shortcuts import get_object_or_404
from django.utils import timezone
from rest_framework import viewsets, status
from rest_framework.decorators import action
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
import os
from service_payroll.audit_utils import AuditLogMixin
from service_payroll.serializers import *
from system_manager.utils import PrivateUserData
from notification.service import notification_service
from openpyxl import Workbook
from openpyxl.styles import Font, PatternFill, Alignment
from openpyxl.utils import get_column_letter
from django.http import HttpResponse
import openpyxl
from datetime import datetime
from manage_permissions.manage_permission_decorators import require_permission



class EmployeeLoanViewSet(AuditLogMixin, viewsets.ViewSet):
    """
    ViewSet for managing employee loans - Reviewer/Admin functionality.
    """
    permission_classes = [IsAuthenticated]

    def get_queryset(self, request):
        companies, locations = PrivateUserData._get_user_company_and_location(request)
        return EmployeeLoan.objects.filter(
            employee__employee_company__in=companies,
            employee__employee_working_location__in=locations
        ).select_related('employee', 'loan_type', 'approved_by')

    @require_permission(['loan-calculator','loan-repayments',
                         'employee-loans'],['view'])
    @action(detail=False, methods=['get'])
    def fetch_all(self, request):
        """Fetch all employee loans in reviewer's scope"""
        queryset = self.get_queryset(request)
        
        # Optional filters
        status_filter = request.query_params.get('status')
        employee_id = request.query_params.get('employee_id')
        loan_type_id = request.query_params.get('loan_type_id')
        
        if status_filter:
            queryset = queryset.filter(status=status_filter)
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

    @action(detail=False, methods=['get'])
    def pending_for_review(self, request):
        """Fetch all pending loan requests for review"""
        queryset = self.get_queryset(request).filter(status='PENDING').order_by('created_at')
        serializer = EmployeeLoanSerializer(queryset, many=True)

        # Log the read action
        self.log_action(
            request=request,
            action='READ',
            model_name='EmployeeLoan',
            record_id='pending_for_review'
        )

        return Response(serializer.data)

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
                self.get_queryset(request).filter(status='PENDING'), 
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
                self.get_queryset(request).filter(status='PENDING'), 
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
                    
                    # permissions = Permission.objects.filter(
                    #     feature__name='employee-loans',
                    #     actions__name__in=['approve', 'reject']
                    # )
                    # users = ManagePermission.get_users_with_permission(permissions)
                    
                    # if os.environ.get('PROJECT_ENVIRONMENT') == 'development':
                    #     link = f'{DEVELOPMENT_BASE_LINK}employees/employee-loans'
                    # else:
                    #     link = f'{PRODUCTION_BASE_LINK}employees/employee-loans'
                    
                    # title = f"Employee ({employee.employee_id}), requested for a loan"
                    # description = f"Loan amount requested - {loan_amount}."
                    
                    # notification = notification_service.create_notification(
                    #     title=title,
                    #     description=description,
                    #     link=link,
                    #     company=employee.employee_company
                    # )
                    
                    # notification_service.send_to_multiple_users(
                    #     notification=notification,
                    #     users=users
                    # )
                    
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


    @require_permission(['employee-loans'],['views'])
    @action(detail=False, methods=['get'])
    def loan_summary(self, request):
        """Get loan summary statistics for reviewer scope"""
        try:
            queryset = self.get_queryset(request)
            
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