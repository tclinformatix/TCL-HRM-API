from django.db import transaction
from django.db.models import Sum, Q
from django.shortcuts import get_object_or_404
from django.utils import timezone
from rest_framework import viewsets, status
from rest_framework.decorators import action
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from decimal import Decimal

from system_manager.utils.audit_log import AuditLogMixin
from service_payroll.serializers import *
from system_manager.utils.private_user_data import PrivateUserData
import os
from notification.utils.service import notification_service
from manage_permissions.models import Permission
from manage_permissions.utils.util_manage_permission import ManagePermission
from datetime import timedelta
from manage_permissions.manage_permission_decorators import require_permission

class MyLoanViewSet(AuditLogMixin, viewsets.ViewSet):
    """
    ViewSet for managing employee loans with employee functionality.
    """
    permission_classes = [IsAuthenticated]

    def get_employee_queryset(self, request):
        """Get loans for the current employee or all loans if admin"""
        companies, locations = PrivateUserData._get_user_company_and_location(request)
        try:
            employee_username = request.user.username
            employee = EmployeeBasicInformation.objects.get(employee_id=employee_username)
            return EmployeeLoan.objects.filter(
                employee=employee,
                employee__employee_company__in=companies,
                employee__employee_working_location__in=locations
            ).select_related('loan_type', 'approved_by')
        except EmployeeBasicInformation.DoesNotExist:
            return EmployeeLoan.objects.none()
        
    @require_permission(['my-loan-requests'],['view'])
    @action(detail=False, methods=['GET'])
    def loan_type_eligibility(self, request):
        
        try:
            companies, locations = PrivateUserData._get_user_company_and_location(request)
            
            # Get current employee
            employee_username = request.user.username
            try:
                employee = EmployeeBasicInformation.objects.get(
                    employee_id=employee_username,
                    employee_company__in=companies,
                    employee_working_location__in=locations
                )
            except EmployeeBasicInformation.DoesNotExist:
                return Response(
                    {"error": "No employee found with this Employee ID in your scope"},
                    status=status.HTTP_400_BAD_REQUEST
                )
            
            # Get loan type ID from query params
            loan_type_id = request.query_params.get('loan_type_id')
            if not loan_type_id:
                return Response(
                    {"error": "loan_type_id parameter is required"},
                    status=status.HTTP_400_BAD_REQUEST
                )
            
            # Get loan type
            try:
                loan_type = LoanType.objects.get(
                    id=loan_type_id,
                    company__in=companies,
                    is_active=True
                )
            except LoanType.DoesNotExist:
                return Response(
                    {"error": "Invalid or inactive loan type"},
                    status=status.HTTP_404_NOT_FOUND
                )
            
            # Calculate maximum loan amount for this employee
            max_loan_amount = loan_type.get_max_loan_amount_for_employee(employee)
            
            # Check if employee has active loans of the same type.
            # LIVE_STATUSES so a disbursed loan still counts: the literal ['APPROVED',
            # 'ACTIVE'] stopped matching once DISBURSED existed, which would have let an
            # employee take a second loan of a type that allows only one.
            has_active_loan = EmployeeLoan.objects.filter(
                employee=employee,
                loan_type=loan_type,
                status__in=EmployeeLoan.LIVE_STATUSES
            ).exists()
            
            response_data = {
                'loan_type_id': loan_type.id,
                'loan_type_name': loan_type.loan_name,
                'loan_type_code': loan_type.loan_code,
                'calculation_type': loan_type.max_loan_calculation_type,
                'max_eligible_amount': max_loan_amount,
                'interest_rate': loan_type.interest_rate,
                'max_repayment_months': loan_type.max_repayment_period_months,
                'has_active_loan': has_active_loan,
                'can_apply': not has_active_loan and max_loan_amount > 0
            }
            
            # Log the read action
            self.log_action(
                request=request,
                action='READ',
                model_name='LoanType',
                record_id=f'eligibility_{loan_type_id}'
            )
            
            return Response(response_data)
            
        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)
        
    @require_permission(['my-loan-requests'],['view'])
    @action(detail=False, methods=['GET'])
    def my_loans(self, request):
        """Fetch loans for the current employee or all loans if admin"""
        try:
            queryset = self.get_employee_queryset(request)
            serializer = EmployeeLoanSerializer(queryset, many=True)

            # Log the read action
            self.log_action(
                request=request,
                action='READ',
                model_name='EmployeeLoan',
                record_id='my_loans'
            )

            return Response(serializer.data)
        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)
        
    @require_permission(['my-loan-requests'],['view'])
    @action(detail=False, methods=['GET'])
    def pending_requests(self, request):
        """Fetch pending loan requests for the current employee or all pending if admin"""
        try:
            queryset = self.get_employee_queryset(request).filter(status='PENDING')
            serializer = EmployeeLoanSerializer(queryset, many=True)

            # Log the read action
            self.log_action(
                request=request,
                action='READ',
                model_name='EmployeeLoan',
                record_id='my_pending_requests'
            )

            return Response(serializer.data)
        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_permission(['my-loan-requests'],['view'])
    @action(detail=False, methods=['GET'])
    def available_loan_types(self, request):
        """Get available loan types for the employee's company"""
        try:
            companies, locations = PrivateUserData._get_user_company_and_location(request)
            
            loan_types = LoanType.objects.filter(
                company__in=companies,
                is_active=True
            )
            
            serializer = LoanTypeSerializer(loan_types, many=True)
            
            # Log the read action
            self.log_action(
                request=request,
                action='READ',
                model_name='LoanType',
                record_id='available_types'
            )

            return Response(serializer.data)
        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)
        
    @require_permission(['my-loan-requests'],['create'])
    @action(detail=False, methods=['POST'])
    def request_loan(self, request):
        """Create a new loan request"""
        try:
            companies, locations = PrivateUserData._get_user_company_and_location(request)
            
            if request.user.is_superuser:
                # Admin can create loan for any employee
                employee_id = request.data.get('employee')
                if not employee_id:
                    return Response(
                        {"error": "Employee ID is required for admin"},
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
            else:
                # Regular employee creates loan for themselves
                employee_username = request.user.username
                try:
                    employee = EmployeeBasicInformation.objects.get(
                        employee_id=employee_username,
                        employee_company__in=companies,
                        employee_working_location__in=locations
                    )
                except EmployeeBasicInformation.DoesNotExist:
                    return Response(
                        {"error": "No employee found with this Employee ID in your scope"},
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

            if not loan_type.allow_multiple:
                # LIVE_STATUSES — a disbursed loan still blocks a second one of a type that
                # allows only one.
                existing_active = EmployeeLoan.objects.filter(
                    employee=employee,
                    loan_type_id=loan_type_id,
                    status__in=EmployeeLoan.LIVE_STATUSES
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

                    permissions = Permission.objects.filter(feature__name='employee-loans',action__name__in=['approve', 'reject'])
                    users = ManagePermission.get_users_with_permission(permissions)

                    link = notification_service.generate_link('employees/employee-loans')

                    title = f"Employee ({employee.employee_id}), requested for a loan"
                    description = f"Loan amount requested - {loan_amount}."
                    
                    notification = notification_service.create_notification(
                        title=title,
                        description=description,
                        link=link,
                        company=employee.employee_company
                    )
                    
                    notification_service.send_to_multiple_users(notification=notification,users=users)

                    return Response(serializer.data, status=status.HTTP_201_CREATED)
            return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)
            
        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)
        
    @require_permission(['my-loan-requests'],['update'])
    @action(detail=True, methods=['PUT'])
    def update_loan_request(self, request, pk=None):
        """Update a pending loan request"""
        try:
            companies, locations = PrivateUserData._get_user_company_and_location(request)
            
            if request.user.is_superuser:
                # Admin can update any loan in their scope
                loan = get_object_or_404(
                    EmployeeLoan.objects.filter(
                        employee__employee_company__in=companies,
                        employee__employee_working_location__in=locations
                    ), 
                    pk=pk, 
                    status='PENDING'
                )
            else:
                # Regular employee can only update their own loans
                employee_username = request.user.username
                try:
                    employee = EmployeeBasicInformation.objects.get(
                        employee_id=employee_username,
                        employee_company__in=companies,
                        employee_working_location__in=locations
                    )
                except EmployeeBasicInformation.DoesNotExist:
                    return Response(
                        {"error": "No employee found with this Employee ID in your scope"},
                        status=status.HTTP_400_BAD_REQUEST
                    )
                
                loan = get_object_or_404(
                    EmployeeLoan, 
                    pk=pk, 
                    employee=employee, 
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
        
    @require_permission(['my-loan-requests'],['delete'])
    @action(detail=True, methods=['DELETE'])
    def cancel_loan_request(self, request, pk=None):
        """Cancel/delete a pending loan request"""
        try:
            companies, locations = PrivateUserData._get_user_company_and_location(request)
            
            if request.user.is_superuser:
                # Admin can delete any pending loan in their scope
                loan = get_object_or_404(
                    EmployeeLoan.objects.filter(
                        employee__employee_company__in=companies,
                        employee__employee_working_location__in=locations
                    ), 
                    pk=pk, 
                    status='PENDING'
                )
            else:
                # Regular employee can only delete their own pending loans
                employee_username = request.user.username
                try:
                    employee = EmployeeBasicInformation.objects.get(
                        employee_id=employee_username,
                        employee_company__in=companies,
                        employee_working_location__in=locations
                    )
                except EmployeeBasicInformation.DoesNotExist:
                    return Response(
                        {"error": "No employee found with this Employee ID in your scope"},
                        status=status.HTTP_400_BAD_REQUEST
                    )
                
                loan = get_object_or_404(
                    EmployeeLoan, 
                    pk=pk, 
                    employee=employee, 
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
                {"error": "Loan request not found or cannot be cancelled"},
                status=status.HTTP_404_NOT_FOUND
            )
        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_permission(['restricted'],['view'])
    @action(detail=False, methods=['GET'])
    def loan_summary(self, request):
        """Get loan summary for current employee or all employees if admin"""
        try:
            queryset = self.get_employee_queryset(request)
            
            summary_data = {
                'total_loans': queryset.count(),
                'pending_loans': queryset.filter(status='PENDING').count(),
                # See EmployeeLoan.APPROVED_STATUSES — a disbursed loan is still approved,
                # and the bare literal reported zero once DISBURSED was introduced.
                'approved_loans': queryset.filter(
                    status__in=EmployeeLoan.APPROVED_STATUSES).count(),
                'active_loans': queryset.filter(status='ACTIVE').count(),
                'completed_loans': queryset.filter(status='COMPLETED').count(),
                'rejected_loans': queryset.filter(status='REJECTED').count(),
                'total_loan_amount': queryset.aggregate(
                    total=Sum('loan_amount'))['total'] or Decimal('0'),
                'total_outstanding': queryset.filter(
                    status__in=EmployeeLoan.LIVE_STATUSES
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
                record_id='loan_summary'
            )

            return Response(summary_data)
        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)
        
    @require_permission(['my-loan-requests'],['view'])
    @action(detail=False, methods=['GET'])
    def loan_details_table(self, request):

        try:
            companies, locations = PrivateUserData._get_user_company_and_location(request)
            
            # Get current employee
            employee_username = request.user.username
            try:
                employee = EmployeeBasicInformation.objects.get(
                    employee_id=employee_username,
                    employee_company__in=companies,
                    employee_working_location__in=locations
                )
            except EmployeeBasicInformation.DoesNotExist:
                return Response(
                    {"error": "No employee found with this Employee ID in your scope"},
                    status=status.HTTP_400_BAD_REQUEST
                )
            
            # Get all loans for this employee (current and past)
            loans = EmployeeLoan.objects.filter(
                employee=employee
            ).select_related('loan_type').prefetch_related('repayments').order_by('-created_at')
            
            loan_details = []
            
            for loan in loans:
                # Calculate next deduction date
                last_repayment = loan.repayments.order_by('-repayment_date').first()
                if last_repayment:
                    next_deduction_date = last_repayment.repayment_date + timedelta(days=30)
                elif loan.repayment_start_date:
                    next_deduction_date = loan.repayment_start_date
                else:
                    next_deduction_date = None
                
                # Calculate total repayments made
                repayments_made = loan.repayments.count()
                remaining_installments = max(0, loan.total_installments - repayments_made)
                
                loan_detail = {
                    'loan_id': loan.id,
                    'loan_type_name': loan.loan_type.loan_name,
                    'loan_type_code': loan.loan_type.loan_code,
                    'loan_amount': loan.loan_amount,
                    'remaining_balance': loan.remaining_balance,
                    'monthly_installment': loan.installment_amount,
                    'next_deduction_date': next_deduction_date,
                    'loan_date': loan.loan_date,
                    'repayment_start_date': loan.repayment_start_date,
                    'status': loan.status,
                    'status_display': loan.get_status_display(),
                    'total_installments': loan.total_installments,
                    'repayments_made': repayments_made,
                    'remaining_installments': remaining_installments,
                    'total_paid': loan.total_paid,
                    'interest_rate': loan.interest_rate,
                    'approved_at': loan.approved_at,
                    'approved_by': loan.approved_by.employee_full_name() if loan.approved_by else None,
                    'progress_percentage': round((loan.total_paid / loan.loan_amount * 100), 2) if loan.loan_amount > 0 else 0
                }
                
                loan_details.append(loan_detail)
            
            response_data = {
                'employee_id': employee.employee_id,
                'employee_name': employee.employee_full_name(),
                'total_loans': len(loan_details),
                # LIVE_STATUSES, not the ['APPROVED', 'ACTIVE'] literal it used to be: a
                # disbursed loan is very much still the employee's to see.
                'active_loans_count': len([l for l in loan_details if l['status'] in EmployeeLoan.LIVE_STATUSES]),
                'completed_loans_count': len([l for l in loan_details if l['status'] == 'COMPLETED']),
                'loans': loan_details
            }
            
            # Log the read action
            self.log_action(
                request=request,
                action='READ',
                model_name='EmployeeLoan',
                record_id='loan_details_table'
            )
            
            return Response(response_data)
            
        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)