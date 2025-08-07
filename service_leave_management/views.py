from django.forms import ValidationError
from django.shortcuts import get_object_or_404
from django.db import transaction
from django.utils import timezone
from rest_framework import viewsets, status
from rest_framework.decorators import action
from rest_framework.response import Response
from rest_framework.permissions import IsAuthenticated,AllowAny

from employee.models import EmployeeBasicInformation

from .models import (
    CompanyLeavePolicy, 
    CompanyLeaveSignatoryLayer, 
    LeaveRequest, 
    LeaveRequestApproval, 
    EmployeeLeaveBalance
)
from .serializers import (
    CompanyLeavePolicySerializer,
    CompanyLeaveSignatoryLayerSerializer,
    LeaveRequestSerializer,
    LeaveRequestDetailSerializer,
    LeaveRequestApprovalSerializer,
    EmployeeLeaveBalanceSerializer
)
from .audit_utils import AuditLogMixin
from system_manager.utils import PrivateUserData
from notification.service import notification_service
import os

class CompanyLeavePolicyViewSet(AuditLogMixin, viewsets.ViewSet):
    """
    ViewSet for HR/Admin to manage leave policies.
    """
    permission_classes = [IsAuthenticated]
    
    def get_queryset(self,request):
        companies,locations = PrivateUserData._get_user_company_and_location(request)
        return CompanyLeavePolicy.objects.filter(company__in=companies)
    
    @action(detail=False, methods=['get'])
    def fetch_all(self, request):
        """Fetch all leave policies"""
        queryset = self.get_queryset(request)
        
        # Filter by company if provided
        company_id = request.query_params.get('company_id', None)
        if company_id:
            queryset = queryset.filter(company_id=company_id)
            
        serializer = CompanyLeavePolicySerializer(queryset, many=True)
        
        # Log the read action
        self.log_action(
            request=request,
            action='READ',
            model_name='CompanyLeavePolicy',
            record_id='all'
        )
        
        return Response(serializer.data)
    
    @action(detail=True, methods=['get'])
    def fetch_policy(self, request, pk=None):
        """Fetch a single leave policy"""
        try:
            policy = get_object_or_404(CompanyLeavePolicy, pk=pk)
            serializer = CompanyLeavePolicySerializer(policy)
            
            # Log the read action
            self.log_action(
                request=request,
                action='READ',
                model_name='CompanyLeavePolicy',
                record_id=pk
            )
            
            return Response(serializer.data)
        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_404_NOT_FOUND)
    
    @action(detail=False, methods=['post'])
    def create_policy(self, request):
        """Create a new leave policy"""
        serializer = CompanyLeavePolicySerializer(data=request.data)
        
        if serializer.is_valid():
            with transaction.atomic():
                policy = serializer.save()
                
                # Log the create action
                self.log_action(
                    request=request,
                    action='CREATE',
                    model_name='CompanyLeavePolicy',
                    record_id=str(policy.id),
                    changes=serializer.data
                )
                
                return Response(serializer.data, status=status.HTTP_201_CREATED)
        return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)
    
    @action(detail=True, methods=['put'])
    def update_policy(self, request, pk=None):
        """Update an existing leave policy"""
        try:
            policy = get_object_or_404(CompanyLeavePolicy, pk=pk)
            
            # Get old data for change tracking
            old_data = CompanyLeavePolicySerializer(policy).data
            
            serializer = CompanyLeavePolicySerializer(policy, data=request.data)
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
                        model_name='CompanyLeavePolicy',
                        record_id=pk,
                        changes=changes
                    )
                    
                    return Response(serializer.data)
            return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)
        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_404_NOT_FOUND)
    
    @action(detail=True, methods=['delete'])
    def delete_policy(self, request, pk=None):
        """Delete a leave policy"""
        try:
            policy = get_object_or_404(CompanyLeavePolicy, pk=pk)
            
            # Get data for logging before deleting
            policy_data = CompanyLeavePolicySerializer(policy).data
            
            with transaction.atomic():
                policy.delete()
                
                # Log the delete action
                self.log_action(
                    request=request,
                    action='DELETE',
                    model_name='CompanyLeavePolicy',
                    record_id=pk,
                    changes=policy_data
                )
                
                return Response(status=status.HTTP_204_NO_CONTENT)
        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_404_NOT_FOUND)

class CompanyLeaveSignatoryLayerViewSet(AuditLogMixin, viewsets.ViewSet):
    """
    ViewSet for HR/Admin to manage leave signatory layers.
    """
    permission_classes = [IsAuthenticated]
    
    def get_queryset(self,request):
        companies,locations = PrivateUserData._get_user_company_and_location(request)
        return CompanyLeaveSignatoryLayer.objects.filter(company_leave_policy__company__in=companies)
    
    @action(detail=False, methods=['get'])
    def fetch_all(self, request):
        """Fetch all signatory layers"""
        queryset = self.get_queryset(request)
        
        # Filter by policy if provided
        policy_id = request.query_params.get('policy_id', None)
        if policy_id:
            queryset = queryset.filter(company_leave_policy_id=policy_id)
            
        serializer = CompanyLeaveSignatoryLayerSerializer(queryset, many=True)
        
        # Log the read action
        self.log_action(
            request=request,
            action='READ',
            model_name='CompanyLeaveSignatoryLayer',
            record_id='all'
        )
        
        return Response(serializer.data)
    
    @action(detail=True, methods=['get'])
    def fetch_layer(self, request, pk=None):
        """Fetch a single signatory layer"""
        try:
            layer = get_object_or_404(CompanyLeaveSignatoryLayer, pk=pk)
            serializer = CompanyLeaveSignatoryLayerSerializer(layer)
            
            # Log the read action
            self.log_action(
                request=request,
                action='READ',
                model_name='CompanyLeaveSignatoryLayer',
                record_id=pk
            )
            
            return Response(serializer.data)
        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_404_NOT_FOUND)
    
    @action(detail=False, methods=['post'])
    def create_layer(self, request):
        """Create a new signatory layer"""
        serializer = CompanyLeaveSignatoryLayerSerializer(data=request.data)
        
        if serializer.is_valid():
            try:
                with transaction.atomic():
                    layer = serializer.save()
                    
                    # Log the create action
                    self.log_action(
                        request=request,
                        action='CREATE',
                        model_name='CompanyLeaveSignatoryLayer',
                        record_id=str(layer.id),
                        changes=serializer.data
                    )
                    
                    return Response(serializer.data, status=status.HTTP_201_CREATED)
            except ValidationError as e:
                return Response({"error": str(e)}, status=status.HTTP_400_BAD_REQUEST)
        return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)
    
    @action(detail=True, methods=['put'])
    def update_layer(self, request, pk=None):
        """Update an existing signatory layer"""
        try:
            layer = get_object_or_404(CompanyLeaveSignatoryLayer, pk=pk)
            
            # Get old data for change tracking
            old_data = CompanyLeaveSignatoryLayerSerializer(layer).data
            
            serializer = CompanyLeaveSignatoryLayerSerializer(layer, data=request.data)
            if serializer.is_valid():
                try:
                    with transaction.atomic():
                        serializer.save()
                        
                        # Get new data and compare for changes
                        new_data = serializer.data
                        changes = self._get_changes(old_data, new_data)
                        
                        # Log the update action
                        self.log_action(
                            request=request,
                            action='UPDATE',
                            model_name='CompanyLeaveSignatoryLayer',
                            record_id=pk,
                            changes=changes
                        )
                        
                        return Response(serializer.data)
                except ValidationError as e:
                    return Response({"error": str(e)}, status=status.HTTP_400_BAD_REQUEST)
            return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)
        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_404_NOT_FOUND)
    
    @action(detail=True, methods=['delete'])
    def delete_layer(self, request, pk=None):
        """Delete a signatory layer"""
        try:
            layer = get_object_or_404(CompanyLeaveSignatoryLayer, pk=pk)
            
            # Get data for logging before deleting
            layer_data = CompanyLeaveSignatoryLayerSerializer(layer).data
            
            with transaction.atomic():
                layer.delete()
                
                # Log the delete action
                self.log_action(
                    request=request,
                    action='DELETE',
                    model_name='CompanyLeaveSignatoryLayer',
                    record_id=pk,
                    changes=layer_data
                )
                
                return Response(status=status.HTTP_204_NO_CONTENT)
        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_404_NOT_FOUND)

class HRLeaveRequestViewSet(AuditLogMixin, viewsets.ViewSet):
    """
    ViewSet for HR/Admin to manage leave requests.
    """
    permission_classes = [IsAuthenticated]
    
    def get_queryset(self,request):
        companies,locations = PrivateUserData._get_user_company_and_location(request)
        return LeaveRequest.objects.filter(employee__employee_company__in=companies,employee__employee_working_location__in=locations)
    
    @action(detail=False, methods=['get'])
    def fetch_all(self, request):
        """Fetch all leave requests"""
        queryset = self.get_queryset(request)
        
        # Support various filters
        company_id = request.query_params.get('company_id', None)
        employee_id = request.query_params.get('employee_id', None)
        status_filter = request.query_params.get('status', None)
        policy_id = request.query_params.get('policy_id', None)
        
        if company_id:
            queryset = queryset.filter(employee__employee_company_id=company_id)
        if employee_id:
            queryset = queryset.filter(employee_id=employee_id)
        if status_filter:
            queryset = queryset.filter(status=status_filter)
        if policy_id:
            queryset = queryset.filter(leave_policy_id=policy_id)
            
        # Optional date range filter
        start_date = request.query_params.get('start_date', None)
        end_date = request.query_params.get('end_date', None)
        
        if start_date:
            queryset = queryset.filter(leave_start_date__gte=start_date)
        if end_date:
            queryset = queryset.filter(leave_end_date__lte=end_date)
            
        serializer = LeaveRequestSerializer(queryset, many=True)
        
        # Log the read action
        self.log_action(
            request=request,
            action='READ',
            model_name='LeaveRequest',
            record_id='all'
        )
        
        return Response(serializer.data)
    
    @action(detail=True, methods=['get'])
    def fetch_request(self, request, pk=None):
        """Fetch a single leave request with detailed information"""
        try:
            leave_request = get_object_or_404(LeaveRequest, pk=pk)
            serializer = LeaveRequestDetailSerializer(leave_request)
            
            # Log the read action
            self.log_action(
                request=request,
                action='READ',
                model_name='LeaveRequest',
                record_id=pk
            )
            
            return Response(serializer.data)
        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_404_NOT_FOUND)
    
    @action(detail=False, methods=['post'])
    def create_request(self, request):
        """Create a new leave request (HR on behalf of employee)"""
        serializer = LeaveRequestSerializer(data=request.data)
        
        if serializer.is_valid():
            with transaction.atomic():
                leave_request = serializer.save()
                
                # Log the create action
                self.log_action(
                    request=request,
                    action='CREATE',
                    model_name='LeaveRequest',
                    record_id=str(leave_request.id),
                    changes=serializer.data
                )
                
                return Response(serializer.data, status=status.HTTP_201_CREATED)
        return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)
    
    @action(detail=True, methods=['put'])
    def update_request(self, request, pk=None):
        """Update an existing leave request"""
        try:
            leave_request = get_object_or_404(LeaveRequest, pk=pk)
            
            # Get old data for change tracking
            old_data = LeaveRequestSerializer(leave_request).data
            
            serializer = LeaveRequestSerializer(leave_request, data=request.data)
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
                        model_name='LeaveRequest',
                        record_id=pk,
                        changes=changes
                    )
                    
                    return Response(serializer.data)
            return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)
        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_404_NOT_FOUND)
    
    @action(detail=True, methods=['delete'])
    def delete_request(self, request, pk=None):
        """Delete a leave request (admin function)"""
        try:
            leave_request = get_object_or_404(LeaveRequest, pk=pk)
            
            # Get data for logging before deleting
            request_data = LeaveRequestSerializer(leave_request).data
            
            with transaction.atomic():
                leave_request.delete()
                
                # Log the delete action
                self.log_action(
                    request=request,
                    action='DELETE',
                    model_name='LeaveRequest',
                    record_id=pk,
                    changes=request_data
                )
                
                return Response(status=status.HTTP_204_NO_CONTENT)
        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_404_NOT_FOUND)
    
    @action(detail=True, methods=['post'])
    def approve_request(self, request, pk=None):
        """Admin direct approval of a leave request (bypassing workflow)"""
        try:
            leave_request = get_object_or_404(LeaveRequest, pk=pk)
            
            # Don't update if already approved
            if leave_request.status == 'Approved':
                return Response({"message": "Leave request is already approved"})
            
            # Get old data for change tracking
            old_data = LeaveRequestSerializer(leave_request).data
            
            with transaction.atomic():
                # Add a custom flag to the request object to prevent double updates
                # This doesn't require a model change, just a runtime attribute
                leave_request._balance_updated = True
                
                # Update employee leave balance first
                try:
                    balance = EmployeeLeaveBalance.objects.get(
                        employee=leave_request.employee,
                        leave_policy=leave_request.leave_policy,
                        year=timezone.now().year
                    )
                    balance.total_used_days += leave_request.leave_days
                    balance.save()
                except EmployeeLeaveBalance.DoesNotExist:
                    # Create new balance
                    EmployeeLeaveBalance.objects.create(
                        employee=leave_request.employee,
                        leave_policy=leave_request.leave_policy,
                        year=timezone.now().year,
                        total_used_days=leave_request.leave_days
                    )
                
                # Monkey patch the _update_leave_balance method to do nothing
                original_update_balance = leave_request._update_leave_balance
                
                def no_op_update_balance():
                    pass
                
                leave_request._update_leave_balance = no_op_update_balance
                
                # Now update the status
                leave_request.status = 'Approved'
                leave_request.save()
                
                # Restore the original method
                leave_request._update_leave_balance = original_update_balance
                
                # Update all approval records
                # Monkey patch each approval's _check_all_approvals method
                approvals = LeaveRequestApproval.objects.filter(leave_request=leave_request)
                for approval in approvals:
                    original_check_approvals = approval._check_all_approvals
                    
                    def no_op_check_approvals(self):
                        pass
                    
                    approval._check_all_approvals = lambda: no_op_check_approvals(approval)
                    approval.status = 'Approved'
                    approval.comments = f"Auto-approved by admin: {request.user.username}"
                    approval.save()
                    
                    # Restore original method
                    approval._check_all_approvals = original_check_approvals
                
                # Get updated data
                new_data = LeaveRequestSerializer(leave_request).data
                changes = self._get_changes(old_data, new_data)

                employee=leave_request.employee
                leave_dates=f"{leave_request.leave_start_date} to {leave_request.leave_end_date}"
                title="Leave Request approved"
                description=f"Your leave request from {leave_dates} has been directly approved"

                if os.environ.get('PROJECT_ENVIRONMENT') == 'development':
                    link = 'http://localhost:3000/leave-management/employee-leave'
                else:
                    link = 'https://hrm.tclinformatix.com/leave-management/employee-leave'

                notification=notification_service.create_notification(
                    title=title,
                    description=description,
                    link=link,
                    company=employee.employee_company
                )
                notification_service.send_to_user(notification,employee.employee_id)
                
                # Log the update action
                self.log_action(
                    request=request,
                    action='UPDATE',
                    model_name='LeaveRequest',
                    record_id=pk,
                    changes=changes
                )
                
                return Response({"message": "Leave request approved successfully"})
        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_400_BAD_REQUEST)
    
    @action(detail=True, methods=['post'])
    def reject_request(self, request, pk=None):
        """Admin direct rejection of a leave request (bypassing workflow)"""
        try:
            leave_request = get_object_or_404(LeaveRequest, pk=pk)
            
            # Get old data for change tracking
            old_data = LeaveRequestSerializer(leave_request).data
            
            # Get rejection reason from request data
            reason = request.data.get('reason', 'Rejected by admin')
            
            with transaction.atomic():
                # Update request status
                leave_request.status = 'Rejected'
                leave_request.save()
                
                # Update all approval records
                approvals = LeaveRequestApproval.objects.filter(leave_request=leave_request)
                for approval in approvals:
                    approval.status = 'Rejected'
                    approval.comments = f"Rejected by admin: {reason}"
                    approval.save()
                
                # Get updated data
                new_data = LeaveRequestSerializer(leave_request).data
                changes = self._get_changes(old_data, new_data)

                employee=leave_request.employee
                leave_dates=f"{leave_request.leave_start_date} to {leave_request.leave_end_date}"
                title="Leave Request directly rejected"
                description=f"Your leave request from {leave_dates} has been directly rejected"

                if os.environ.get('PROJECT_ENVIRONMENT') == 'development':
                    link = 'http://localhost:3000/leave-management/employee-leave'
                else:
                    link = 'https://hrm.tclinformatix.com/leave-management/employee-leave'

                notification=notification_service.create_notification(
                    title=title,
                    description=description,
                    link=link,
                    employee=employee.employee_company
                )
                notification_service.send_to_user(notification, employee.employee_id)
                
                # Log the update action
                self.log_action(
                    request=request,
                    action='UPDATE',
                    model_name='LeaveRequest',
                    record_id=pk,
                    changes=changes
                )
                
                return Response({"message": "Leave request rejected successfully"})
        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_400_BAD_REQUEST)

class LeaveApprovalViewSet(AuditLogMixin, viewsets.ViewSet):
    """
    ViewSet for managing leave request approvals.
    """
    permission_classes = [IsAuthenticated]
    
    def get_queryset(self,request):
        companies,locations = PrivateUserData._get_user_company_and_location(request)
        return LeaveRequestApproval.objects.filter(leave_request__employee__employee_company__in=companies,leave_request__employee__employee_working_location__in=locations).order_by()
    
    @action(detail=False, methods=['get'])
    def fetch_all(self, request):
        """Fetch all leave approvals"""

        #logged in user
        user = request.user
        try:
            employee = EmployeeBasicInformation.objects.get(employee_id=user.username)
        except:
            employee = None
        try:
            user_signatory_layer = CompanyLeaveSignatoryLayer.objects.get(signatory=employee)
        except:
            user_signatory_layer = None
        if user_signatory_layer:
            if user_signatory_layer.is_highest_layer() or user.is_superuser:
                queryset =  self.get_queryset(request)
            queryset = self.get_queryset(request).filter(signatory__signatory=employee)
        else:
            queryset = self.get_queryset(request).none()

        print(queryset)

        # Filter by request if provided
        request_id = request.query_params.get('request_id', None)
        if request_id:
            queryset = queryset.filter(leave_request_id=request_id)
            
        # Filter by approver (current user might be approver for multiple requests)
        employee_id = request.query_params.get('employee_id', None)
        if employee_id:
            queryset = queryset.filter(signatory__signatory_id=employee_id)
            
        # Filter by status
        status_filter = request.query_params.get('status', None)
        if status_filter:
            queryset = queryset.filter(status=status_filter)
            
        serializer = LeaveRequestApprovalSerializer(queryset, many=True)
        
        # Log the read action
        self.log_action(
            request=request,
            action='READ',
            model_name='LeaveRequestApproval',
            record_id='all'
        )
        
        return Response(serializer.data)
    
    @action(detail=True, methods=['get'])
    def fetch_approval(self, request, pk=None):
        """Fetch a single approval record"""
        try:
            approval = get_object_or_404(LeaveRequestApproval, pk=pk)
            serializer = LeaveRequestApprovalSerializer(approval)
            
            # Log the read action
            self.log_action(
                request=request,
                action='READ',
                model_name='LeaveRequestApproval',
                record_id=pk
            )
            
            return Response(serializer.data)
        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_404_NOT_FOUND)
    
    @action(detail=True, methods=['post'])
    def approve(self, request, pk=None):
        """Approve a leave request at the current approval level"""
        try:
            approval = get_object_or_404(LeaveRequestApproval, pk=pk)
            # Check if user can approve at this time
            if not approval._can_user_act_now():
                return Response(
                    {"error": "It's not your turn to approve yet. Wait for previous layers to approve."},
                    status=status.HTTP_400_BAD_REQUEST
                )
            
            # Get old data for change tracking
            old_data = LeaveRequestApprovalSerializer(approval).data
            
            comments = request.data.get('comments', 'Approved')
            
            with transaction.atomic():
                # Store information before changing status
                leave_request = approval.leave_request
                employee = leave_request.employee
                current_layer_num = approval.signatory.signatory_layer
                leave_dates = f"{leave_request.leave_start_date} to {leave_request.leave_end_date}"
                
                # Get all layers for this policy to determine workflow
                all_layers = CompanyLeaveSignatoryLayer.objects.filter(
                    company_leave_policy=leave_request.leave_policy
                ).order_by('signatory_layer')
                
                """If no policy-specific layers, use company-wide layers"""
                if not all_layers.exists():
                    all_layers = CompanyLeaveSignatoryLayer.objects.filter(
                        company_leave_policy__company=leave_request.leave_policy.company
                    ).order_by('signatory_layer')
                
                highest_layer = all_layers.last() if all_layers.exists() else None
                is_highest_layer = (highest_layer and approval.signatory == highest_layer)
                
                # Update approval status
                approval.status = 'Approved'
                approval.comments = comments
                approval.save()  # This triggers model-level logic
                
                """Check if ALL approvals are now complete"""
                all_approvals = LeaveRequestApproval.objects.filter(leave_request=leave_request)
                pending_approvals = all_approvals.filter(status='Pending')
                all_approvals_complete = not pending_approvals.exists()
                
                # Debug information
                print(f"DEBUG: Layer {current_layer_num} approved by {approval.signatory.signatory.employee_id}")
                print(f"DEBUG: Total approvals: {all_approvals.count()}, Pending: {pending_approvals.count()}")
                print(f"DEBUG: All approvals complete: {all_approvals_complete}")
                print(f"DEBUG: Is highest layer: {is_highest_layer}")
                
                # Refresh to get updated status
                leave_request.refresh_from_db()
                
                """Handle notifications based on ACTUAL approval completion"""
                if all_approvals_complete:
                    """ FINAL APPROVAL - Send success notification to employee"""
                    try:
                        if os.environ.get('PROJECT_ENVIRONMENT') == 'development':
                            link = 'http://localhost:3000/leave-management/employee-leave'
                        else:
                            link = 'https://hrm.tclinformatix.com/leave-management/employee-leave'
                        title = "Leave Request Fully Approved"
                        description = f"Congratulations! Your leave request from {leave_dates} for {leave_request.leave_policy.leave_type} ({leave_request.leave_days} days) has been fully approved by all required signatories and is now active."
                        
                        notification = notification_service.create_notification(
                            title=title,
                            description=description,
                            link=link,
                            company=employee.employee_company
                        )

                        
                        notification_service.send_to_user(notification, employee.employee_id)
                        print(f"Final approval notification sent to employee {employee.employee_id}")
                        
                    except Exception as e:
                        print(f"Error sending final approval notification: {str(e)}")
                    
                    response_message = "Leave request fully approved successfully"
                    
                else:
                    """PARTIAL APPROVAL - More approvals needed"""
                    
                    """1. Send progress notification to employee"""
                    try:
                        approver_name = approval.signatory.signatory.employee_id if approval.signatory.signatory else f"Department {approval.signatory.signatory_department.name}"
                        if os.environ.get('PROJECT_ENVIRONMENT') == 'development':
                            link = 'http://localhost:3000/leave-management/employee-leave'
                        else:
                            link = 'https://hrm.tclinformatix.com/leave-management/employee-leave'
                        title = "Leave Request Approved - More Approvals Pending"
                        description = f"Your leave request from {leave_dates} has been approved by {approver_name} at approval layer {current_layer_num}. Your request is progressing through the approval workflow and additional approvals are still required."
                        
                        notification = notification_service.create_notification(
                            title=title,
                            description=description,
                            link=link,
                            company=employee.employee_company
                        )
                        
                        notification_service.send_to_user(notification, employee.employee_id)
                        print(f"Progress notification sent to employee {employee.employee_id} for layer {current_layer_num}")
                        
                    except Exception as e:
                        print(f"Error sending progress notification: {str(e)}")
                    
                    """2. Notify next approval layers"""
                    try:
                        # Debug the layers first
                        print(f"=== NOTIFICATION DEBUG ===")
                        print(f"Current layer that just approved: {current_layer_num}")
                        print(f"All layers: {[layer.signatory_layer for layer in all_layers]}")
                        print(f"Highest layer: {highest_layer.signatory_layer if highest_layer else 'None'}")
                        
                        # Find remaining pending approval layers
                        remaining_pending_approvals = pending_approvals.select_related('signatory').order_by('signatory__signatory_layer')
                        
                        print(f"Remaining pending approvals: {[appr.signatory.signatory_layer for appr in remaining_pending_approvals]}")
                        
                        if remaining_pending_approvals.exists():
                            # Find the next layer to approve
                            next_approval = remaining_pending_approvals.first()
                            next_layer = next_approval.signatory
                            
                            print(f"Next layer to notify: {next_layer.signatory_layer}")
                            
                            # Check if this is the highest/final layer
                            if highest_layer and next_layer == highest_layer:
                                # This is the final approval layer
                                title = "Leave Approval Required - Final Approval"
                                description = f"Leave request from {leave_request.employee.employee_id} for {leave_request.leave_policy.leave_type} ({leave_request.leave_days} days, {leave_request.leave_start_date} to {leave_request.leave_end_date}) is now ready for your final approval at layer {next_layer.signatory_layer}."
                                print("Sending final approval notification to highest layer")
                            else:
                                # This is an intermediate layer
                                title = "Leave Approval Required - Your Turn"
                                description = f"Leave request from {leave_request.employee.employee_id} for {leave_request.leave_policy.leave_type} ({leave_request.leave_days} days, {leave_request.leave_start_date} to {leave_request.leave_end_date}) is now ready for your approval at layer {next_layer.signatory_layer}."
                                print(f"Sending approval notification to layer {next_layer.signatory_layer}")

                            if os.environ.get('PROJECT_ENVIRONMENT') == 'development':
                                link = 'http://localhost:3000/leave-management/leave-approval'
                            else:
                                link = 'https://hrm.tclinformatix.com/leave-management/leave-approval'
                            
                            notification = notification_service.create_notification(
                                title=title,
                                description=description,
                                link=link,
                                company=leave_request.employee.employee_company
                            )
                            
                            # Send to specific signatory or department
                            if next_layer.signatory:
                                notification_service.send_to_user(notification, next_layer.signatory.employee_id)
                                print(f"Notification sent to signatory {next_layer.signatory.employee_id} at layer {next_layer.signatory_layer}")
                            elif next_layer.signatory_department:
                                department_employees = next_layer.signatory_department.employees.all()
                                for dept_employee in department_employees:
                                    notification_service.send_to_user(notification, dept_employee.employee_id)
                                print(f"Notification sent to {len(department_employees)} employees in department {next_layer.signatory_department.name}")
                            
                            # If there are multiple remaining layers, also notify the highest layer about override capability
                            if remaining_pending_approvals.count() > 1 and highest_layer and next_layer != highest_layer:
                                try:
                                    override_title = "Leave Approval Available - Override Capability"
                                    override_description = f"Leave request from {leave_request.employee.employee_id} for {leave_request.leave_policy.leave_type} ({leave_request.leave_days} days, {leave_request.leave_start_date} to {leave_request.leave_end_date}) is progressing through approvals. As the highest-level approver, you can review and approve this request at any time to override the sequential workflow."
                                    if os.environ.get('PROJECT_ENVIRONMENT') == 'development':
                                        link = 'http://localhost:3000/leave-management/leave-approval'
                                    else:
                                        link = 'https://hrm.tclinformatix.com/leave-management/leave-approval'
                                    override_notification = notification_service.create_notification(
                                        title=override_title,
                                        description=override_description,
                                        link=link,
                                        company=leave_request.employee.employee_company
                                    )
                                    
                                    if highest_layer.signatory:
                                        notification_service.send_to_user(override_notification, highest_layer.signatory.employee_id)
                                        print(f"Override notification sent to highest layer signatory {highest_layer.signatory.employee_id}")
                                    elif highest_layer.signatory_department:
                                        department_employees = highest_layer.signatory_department.employees.all()
                                        for dept_employee in department_employees:
                                            notification_service.send_to_user(override_notification, dept_employee.employee_id)
                                        print(f"Override notification sent to highest layer department {highest_layer.signatory_department.name}")
                                except Exception as e:
                                    print(f"Error sending override notification: {str(e)}")
                        else:
                            print("No remaining pending approvals found")
                            
                    except Exception as e:
                        print(f"Error notifying next approval layers: {str(e)}")
                    
                    response_message = f"Leave request approved at layer {current_layer_num}. Additional approvals pending."
                
                new_data = LeaveRequestApprovalSerializer(approval).data
                changes = self._get_changes(old_data, new_data)
                
                self.log_action(
                    request=request,
                    action='UPDATE',
                    model_name='LeaveRequestApproval',
                    record_id=pk,
                    changes=changes
                )
                
                return Response({
                    "message": response_message,
                    "leave_status": "Approved" if all_approvals_complete else "Pending",
                    "approved_layer": current_layer_num,
                    "is_final_approval": all_approvals_complete,
                    "approver": approval.signatory.signatory.employee_id if approval.signatory.signatory else "Department",
                    "pending_approvals": pending_approvals.count()
                })
                    
        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_400_BAD_REQUEST)
                
    @action(detail=True, methods=['post'])
    def reject(self, request, pk=None):
        """Reject a leave request at the current approval level"""
        try:
            approval = get_object_or_404(LeaveRequestApproval, pk=pk)
            
            # Get old data for change tracking
            old_data = LeaveRequestApprovalSerializer(approval).data
            
            # Comments required for rejection
            comments = request.data.get('comments')
            if not comments:
                return Response({"error": "Rejection reason is required"}, status=status.HTTP_400_BAD_REQUEST)
            
            with transaction.atomic():
                # Store information before changing status
                leave_request = approval.leave_request
                employee = leave_request.employee
                current_layer_num = approval.signatory.signatory_layer
                leave_dates = f"{leave_request.leave_start_date} to {leave_request.leave_end_date}"
                rejector_name = approval.signatory.signatory.employee_id if approval.signatory.signatory else f"Department {approval.signatory.signatory_department.name}"
                
                # Update approval status
                approval.status = 'Rejected'
                approval.comments = comments
                approval.save()
                
                # Always update leave request status to Rejected when any approval is rejected
                leave_request.status = 'Rejected'
                leave_request.save()
                
                # Send detailed rejection notification to employee
                try:
                    title = "Leave Request Rejected"
                    description = f"Your leave request from {leave_dates} for {leave_request.leave_policy.leave_type} has been rejected by {rejector_name} at approval layer {current_layer_num}. Reason: {comments}"
                    if os.environ.get('PROJECT_ENVIRONMENT') == 'development':
                        link = 'http://localhost:3000/leave-management/employee-leave'
                    else:
                        link = 'https://hrm.tclinformatix.com/leave-management/employee-leave'
                    notification = notification_service.create_notification(
                        title=title,
                        description=description,
                        link=link,  
                        company=employee.employee_company  
                    )
                    notification_service.send_to_user(notification, employee.employee_id)
                    
                    print(f"Rejection notification sent to employee {employee.employee_id} - rejected by {rejector_name} at layer {current_layer_num}")
                    
                except Exception as e:
                    print(f"Error sending rejection notification: {str(e)}")
                
                # Get updated data for audit logging
                new_data = LeaveRequestApprovalSerializer(approval).data
                changes = self._get_changes(old_data, new_data)
                
                # Log the update action
                self.log_action(
                    request=request,
                    action='UPDATE',
                    model_name='LeaveRequestApproval',
                    record_id=pk,
                    changes=changes
                )
                
                return Response({
                    "message": "Leave request rejected successfully",
                    "leave_status": "Rejected",
                    "rejected_layer": current_layer_num,
                    "rejector": rejector_name,
                    "rejection_reason": comments
                })
                
        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_400_BAD_REQUEST)

    @action(detail=False, methods=['get'])
    def pending_approvals(self, request):
        """Get pending approvals for the current user"""
        current_user = request.user

        try:
            employee = current_user.employee_profile
            if not employee:
                return Response({"error": "No employee profile found for this user"}, status=status.HTTP_200_OK)
                
            # Find all signatory layers where this employee is the approver
            signatory_layers = CompanyLeaveSignatoryLayer.objects.filter(signatory=employee)
            
            # Find pending approvals for these layers
            pending_approvals = LeaveRequestApproval.objects.filter(
                signatory__in=signatory_layers,
                status='Pending'
            )
            
            # Filter based on user role
            valid_approvals = []
            for approval in pending_approvals:
                all_layers = CompanyLeaveSignatoryLayer.objects.filter(
                    company_leave_policy=approval.leave_request.leave_policy
                ).order_by('signatory_layer')
                
                highest_layer = all_layers.last()
                is_highest_layer = (approval.signatory == highest_layer)
                
                if is_highest_layer:
                    # Highest layer can see ALL pending approvals with full status
                    approval_data = LeaveRequestApprovalSerializer(approval).data
                    # Add extra info for highest layer
                    approval_data['all_layer_statuses'] = self._get_all_layer_statuses(approval.leave_request)
                    approval_data['can_override'] = True
                    valid_approvals.append(approval_data)
                else:
                    # Lower layers can only see if it's their turn
                    if self._is_employees_turn_in_sequence(approval, employee):
                        approval_data = LeaveRequestApprovalSerializer(approval).data
                        approval_data['can_override'] = False
                        valid_approvals.append(approval_data)
            
            return Response(valid_approvals)
        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_400_BAD_REQUEST)

    def _get_all_layer_statuses(self, leave_request):
        """Get status of all layers for highest layer view"""
        all_approvals = LeaveRequestApproval.objects.filter(
            leave_request=leave_request
        ).order_by('signatory__signatory_layer')
        
        return [
            {
                'layer': approval.signatory.signatory_layer,
                'signatory_name': approval.signatory.signatory.employee_first_name + ' ' + 
                                approval.signatory.signatory.employee_last_name if approval.signatory.signatory else None,
                'department': approval.signatory.signatory_department.name if approval.signatory.signatory_department else None,
                'status': approval.status,
                'comments': approval.comments
            }
            for approval in all_approvals
        ]

    def _is_employees_turn_in_sequence(self, approval, employee):
        """Check if it's this employee's turn to approve in the sequence"""
        all_layers = CompanyLeaveSignatoryLayer.objects.filter(
            company_leave_policy=approval.leave_request.leave_policy
        ).order_by('signatory_layer')
        
        employee_layer_num = approval.signatory.signatory_layer
        
        # Check if all previous layers have been approved
        previous_layers = all_layers.filter(
            signatory_layer__lt=employee_layer_num
        )
        
        for prev_layer in previous_layers:
            try:
                prev_approval = LeaveRequestApproval.objects.get(
                    leave_request=approval.leave_request,
                    signatory=prev_layer
                )
                if prev_approval.status != 'Approved':
                    return False
            except LeaveRequestApproval.DoesNotExist:
                return False
        
        return True

class EmployeeLeaveBalanceViewSet(AuditLogMixin, viewsets.ViewSet):
    """
    ViewSet for managing employee leave balances.
    """
    permission_classes = [IsAuthenticated]
    
    def get_queryset(self,request):
        companies,locations = PrivateUserData._get_user_company_and_location(request)
        return EmployeeLeaveBalance.objects.filter(employee__employee_company__in=companies,employee__employee_working_location__in=locations)
    
    @action(detail=False, methods=['get'])
    def fetch_all(self, request):
        """Fetch all leave balances (admin function)"""
        queryset = self.get_queryset(request)
        
        # Filter options
        employee_id = request.query_params.get('employee_id', None)
        company_id = request.query_params.get('company_id', None)
        policy_id = request.query_params.get('policy_id', None)
        year = request.query_params.get('year', timezone.now().year)
        
        if employee_id:
            queryset = queryset.filter(employee_id=employee_id)
        if company_id:
            queryset = queryset.filter(leave_policy__company_id=company_id)
        if policy_id:
            queryset = queryset.filter(leave_policy_id=policy_id)
        
        # Filter by year
        queryset = queryset.filter(year=year)
            
        serializer = EmployeeLeaveBalanceSerializer(queryset, many=True)
        
        # Log the read action
        self.log_action(
            request=request,
            action='READ',
            model_name='EmployeeLeaveBalance',
            record_id='all'
        )
        
        return Response(serializer.data)
    
    @action(detail=True, methods=['get'])
    def fetch_balance(self, request, pk=None):
        """Fetch a single leave balance record"""
        try:
            balance = get_object_or_404(EmployeeLeaveBalance, pk=pk)
            serializer = EmployeeLeaveBalanceSerializer(balance)
            
            # Log the read action
            self.log_action(
                request=request,
                action='READ',
                model_name='EmployeeLeaveBalance',
                record_id=pk
            )
            
            return Response(serializer.data)
        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_404_NOT_FOUND)
    
    @action(detail=False, methods=['post'])
    def create_balance(self, request):
        """Create a new leave balance record (admin function)"""
        serializer = EmployeeLeaveBalanceSerializer(data=request.data)
        
        if serializer.is_valid():
            with transaction.atomic():
                balance = serializer.save()
                
                # Log the create action
                self.log_action(
                    request=request,
                    action='CREATE',
                    model_name='EmployeeLeaveBalance',
                    record_id=str(balance.id),
                    changes=serializer.data
                )
                
                return Response(serializer.data, status=status.HTTP_201_CREATED)
        return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)
    
    @action(detail=True, methods=['put'])
    def update_balance(self, request, pk=None):
        """Update an existing leave balance record (admin function)"""
        try:
            balance = get_object_or_404(EmployeeLeaveBalance, pk=pk)
            
            # Get old data for change tracking
            old_data = EmployeeLeaveBalanceSerializer(balance).data
            
            serializer = EmployeeLeaveBalanceSerializer(balance, data=request.data)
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
                        model_name='EmployeeLeaveBalance',
                        record_id=pk,
                        changes=changes
                    )
                    
                    return Response(serializer.data)
            return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)
        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_404_NOT_FOUND)
    
    @action(detail=True, methods=['post'])
    def carry_forward(self, request, pk=None):
        """Carry forward leave balance to next year (admin function)"""
        try:
            balance = get_object_or_404(EmployeeLeaveBalance, pk=pk)
            
            with transaction.atomic():
                next_year_balance = balance.carry_forward_to_next_year()
                serializer = EmployeeLeaveBalanceSerializer(next_year_balance)
                
                # Log the action
                self.log_action(
                    request=request,
                    action='CREATE',
                    model_name='EmployeeLeaveBalance',
                    record_id=str(next_year_balance.id),
                    changes={"action": "carry_forward", "from_year": balance.year, "to_year": next_year_balance.year}
                )
                
                return Response(serializer.data)
        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_400_BAD_REQUEST)
    
    @action(detail=False, methods=['post'])
    def bulk_carry_forward(self, request):
        """Bulk carry forward all leave balances for a company to next year"""
        company_id = request.data.get('company_id')
        year = request.data.get('year', timezone.now().year)
        
        if not company_id:
            return Response({"error": "Company ID is required"}, status=status.HTTP_400_BAD_REQUEST)
        
        try:
            with transaction.atomic():
                # Get all balances for the company and year
                balances = EmployeeLeaveBalance.objects.filter(
                    leave_policy__company_id=company_id,
                    year=year
                )
                
                results = []
                for balance in balances:
                    next_year_balance = balance.carry_forward_to_next_year()
                    results.append({
                        "employee_id": balance.employee.employee_id,
                        "leave_type": balance.leave_policy.leave_type,
                        "carried_forward": next_year_balance.carry_forward_balance
                    })
                
                # Log the action
                self.log_action(
                    request=request,
                    action='UPDATE',
                    model_name='EmployeeLeaveBalance',
                    record_id=f"bulk-{company_id}-{year}",
                    changes={"action": "bulk_carry_forward", "company_id": company_id, "from_year": year}
                )
                
                return Response({"message": f"Carried forward {len(results)} leave balances", "details": results})
        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_400_BAD_REQUEST)

class EmployeeLeaveViewSet(AuditLogMixin, viewsets.ViewSet):
    """
    ViewSet for employees to manage their own leave requests.
    """
    permission_classes = [IsAuthenticated]
    
    def get_queryset(self):
        """Get leave requests for the current employee"""
        if not hasattr(self.request.user, 'employee_profile') or not self.request.user.employee_profile:
            return LeaveRequest.objects.none()
            
        employee = self.request.user.employee_profile
        return LeaveRequest.objects.filter(employee=employee)
    
    @action(detail=False, methods=['get'])
    def my_leave_requests(self, request):
        """Fetch all leave requests for the current employee"""
        queryset = self.get_queryset()
        
        # Status filter
        status_filter = request.query_params.get('status', None)
        if status_filter:
            queryset = queryset.filter(status=status_filter)
            
        # Year filter
        year = request.query_params.get('year', timezone.now().year)
        queryset = queryset.filter(leave_start_date__year=year)
        
        serializer = LeaveRequestSerializer(queryset, many=True)
        
        # Log the read action
        self.log_action(
            request=request,
            action='READ',
            model_name='LeaveRequest',
            record_id='my-requests'
        )
        
        return Response(serializer.data)
    
    @action(detail=True, methods=['get'])
    def fetch_request(self, request, pk=None):
        """Fetch a single leave request with detailed information for the employee"""
        try:
            # Ensure the request belongs to the current employee
            employee = request.user.employee_profile
            leave_request = get_object_or_404(LeaveRequest, pk=pk, employee=employee)
            
            serializer = LeaveRequestDetailSerializer(leave_request)
            
            # Log the read action
            self.log_action(
                request=request,
                action='READ',
                model_name='LeaveRequest',
                record_id=pk
            )
            
            return Response(serializer.data)
        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_404_NOT_FOUND)
    
    @action(detail=False, methods=['post'])
    def create_request(self, request):
        """Create a new leave request for the employee"""
        # Get the employee profile for the current user
        employee = request.user.employee_profile
        if not employee:
            return Response({"error": "No employee profile found for this user"}, status=status.HTTP_400_BAD_REQUEST)
        
        # Add employee ID to the request data
        data = request.data.copy()
        data['employee'] = employee.employee_id
        
        serializer = LeaveRequestSerializer(data=data)

        if serializer.is_valid():
            try:
                with transaction.atomic():
                    leave_request = serializer.save()
                    
                    # Send confirmation to employee
                    if os.environ.get('PROJECT_ENVIRONMENT') == 'development':
                        link = 'http://localhost:3000/leave-management/employee-leave'
                    else:
                        link = 'https://hrm.tclinformatix.com/leave-management/employee-leave'
                    
                    employee_title = "Leave Request Submitted"
                    employee_notification = notification_service.create_notification(
                        title=employee_title,
                        link=link,
                        description=f"Your {leave_request.leave_policy.leave_type} leave request for {leave_request.leave_days} days has been submitted and is pending approval.",
                        company=employee.employee_company  
                    )
                    notification_service.send_to_user(employee_notification, employee.employee_id)
                    
                    # Get the created approval records (which now include dept head logic)
                    approvals = LeaveRequestApproval.objects.filter(
                        leave_request=leave_request
                    ).select_related('signatory__signatory', 'signatory__signatory_department')
                    
                    # Send notifications to relevant approvers
                    for approval in approvals:
                        layer = approval.signatory
                        
                        # Determine notification content based on layer
                        if layer.signatory_layer == 1 and leave_request.leave_policy.is_department_lead_first_signatory:
                            signatory_title = "Department Leave Request for Approval"
                            signatory_description = f"Leave request from {leave_request.employee.employee_id} ({leave_request.employee.employee_first_name} {leave_request.employee.employee_last_name}) for {leave_request.leave_policy.leave_type} ({leave_request.leave_days} days, {leave_request.leave_start_date} to {leave_request.leave_end_date}) requires your approval as department head."
                        else:
                            signatory_title = "New Leave Request for Approval"
                            signatory_description = f"Leave request from {leave_request.employee.employee_id} for {leave_request.leave_policy.leave_type} ({leave_request.leave_days} days) requires your approval at layer {layer.signatory_layer}."
                        
                        if os.environ.get('PROJECT_ENVIRONMENT') == 'development':
                            link = 'http://localhost:3000/leave-management/leave-approval'
                        else:
                            link = 'https://hrm.tclinformatix.com/leave-management/leave-approval'
                            
                        signatory_notification = notification_service.create_notification(
                            title=signatory_title,
                            link=link,  
                            description=signatory_description,
                            company=employee.employee_company
                        )
                        
                        # Send to specific signatory if assigned
                        if layer.signatory:
                            notification_service.send_to_user(
                                signatory_notification, 
                                layer.signatory.employee_id
                            )
                        elif layer.signatory_department:
                            department_employees = layer.signatory_department.employees.all()
                            for dept_employee in department_employees:
                                notification_service.send_to_user(
                                    signatory_notification,
                                    dept_employee.employee_id
                                )
                    
                    # Log the create action
                    self.log_action(
                        request=request,
                        action='CREATE',
                        model_name='LeaveRequest',
                        record_id=str(leave_request.id),
                        changes=serializer.data
                    )
                    
                    return Response(serializer.data, status=status.HTTP_201_CREATED)
            except ValidationError as e:
                return Response({"error": str(e)}, status=status.HTTP_400_BAD_REQUEST)
        return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)
    
    @action(detail=True, methods=['put'])
    def update_request(self, request, pk=None):
        """Update an existing leave request (allowed only if pending)"""
        try:
            # Ensure the request belongs to the current employee
            employee = request.user.employee_profile
            leave_request = get_object_or_404(LeaveRequest, pk=pk, employee=employee)
            
            # Only allow updates to pending requests
            if leave_request.status != 'Pending':
                return Response(
                    {"error": f"Cannot update leave request with status '{leave_request.status}'"},
                    status=status.HTTP_400_BAD_REQUEST
                )
            
            if LeaveRequestApproval.objects.filter(leave_request=leave_request).exists():
                return Response(
                    {"error": f"Cannot update leave request now, as already approved by signatory layers"},
                    status=status.HTTP_400_BAD_REQUEST
                )
            
            # Get old data for change tracking
            old_data = LeaveRequestSerializer(leave_request).data
            
            # Add employee ID to the request data
            data = request.data.copy()
            data['employee'] = employee.employee_id
            
            serializer = LeaveRequestSerializer(leave_request, data=data, partial=True)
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
                        model_name='LeaveRequest',
                        record_id=pk,
                        changes=changes
                    )
                    
                    return Response(serializer.data)
            return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)
        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_404_NOT_FOUND)
    
    @action(detail=True, methods=['post'])
    def cancel_request(self, request, pk=None):
        """Cancel a leave request (only allowed if still pending)"""
        try:
            # Ensure the request belongs to the current employee
            employee = request.user.employee_profile
            leave_request = get_object_or_404(LeaveRequest, pk=pk, employee=employee)
            
            # Only allow cancellation of pending requests
            if leave_request.status != 'Pending':
                return Response(
                    {"error": f"Cannot cancel leave request with status '{leave_request.status}'"},
                    status=status.HTTP_400_BAD_REQUEST
                )
            
            if LeaveRequestApproval.objects.filter(leave_request=leave_request).exists():
                return Response(
                    {"error": f"Cannot cancel leave request now, as already approved by signatory layers"},
                    status=status.HTTP_400_BAD_REQUEST
                )
            
            # Get old data for change tracking
            old_data = LeaveRequestSerializer(leave_request).data
            
            with transaction.atomic():
                # Update request status
                leave_request.status = 'Cancelled'
                leave_request.save()
                
                # Get updated data
                new_data = LeaveRequestSerializer(leave_request).data
                changes = self._get_changes(old_data, new_data)
                
                # Log the update action
                self.log_action(
                    request=request,
                    action='UPDATE',
                    model_name='LeaveRequest',
                    record_id=pk,
                    changes=changes
                )
                
                return Response({"message": "Leave request cancelled successfully"})
        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_400_BAD_REQUEST)
    
    @action(detail=False, methods=['get'])
    def my_leave_balance(self, request):
        """Get leave balances for the current employee"""
        # Get the employee profile for the current user
        employee = request.user.employee_profile
        if not employee:
            return Response({"error": "No employee profile found for this user"}, status=status.HTTP_400_BAD_REQUEST)
        
        # Get the year, default to current year
        year = request.query_params.get('year', timezone.now().year)
        
        try:
            balances = EmployeeLeaveBalance.objects.filter(
                employee=employee,
                year=year
            )
            
            # If no balances found for the year, try to generate them
            if not balances.exists():
                # Get company leave policies
                company = employee.employee_company
                if not company:
                    return Response({"error": "No company associated with this employee"}, status=status.HTTP_400_BAD_REQUEST)
                
                policies = CompanyLeavePolicy.objects.filter(company=company)
                
                # Create balance records for each policy
                new_balances = []
                for policy in policies:
                    balance = EmployeeLeaveBalance.objects.create(
                        employee=employee,
                        leave_policy=policy,
                        year=year,
                        total_used_days=0,
                        carry_forward_balance=0
                    )
                    new_balances.append(balance)
                
                # Use the newly created balances
                balances = new_balances
            
            serializer = EmployeeLeaveBalanceSerializer(balances, many=True)
            
            # Log the read action
            self.log_action(
                request=request,
                action='READ',
                model_name='EmployeeLeaveBalance',
                record_id=f"employee-{employee.employee_id}"
            )
            
            return Response(serializer.data)
        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_400_BAD_REQUEST)
    
    @action(detail=False, methods=['get'])
    def available_leave_types(self, request):
        """Get available leave types for the current employee"""
        # Get the employee profile for the current user
        employee = request.user.employee_profile
        if not employee:
            return Response({"error": "No employee profile found for this user"}, status=status.HTTP_400_BAD_REQUEST)
        
        try:
            # Get company leave policies
            company = employee.employee_company
            if not company:
                return Response({"error": "No company associated with this employee"}, status=status.HTTP_400_BAD_REQUEST)
            
            policies = CompanyLeavePolicy.objects.filter(company=company)
            serializer = CompanyLeavePolicySerializer(policies, many=True)
            
            # Log the read action
            self.log_action(
                request=request,
                action='READ',
                model_name='CompanyLeavePolicy',
                record_id=f"company-{company.id}"
            )
            
            return Response(serializer.data)
        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_400_BAD_REQUEST)

class LeaveReportViewSet(AuditLogMixin, viewsets.ViewSet):
    """
    ViewSet for generating leave-related reports.
    """
    permission_classes = [IsAuthenticated]
    
    @action(detail=False, methods=['get'])
    def employee_leave_summary(self, request):
        """Generate leave summary for a specific employee"""
        employee_id = request.query_params.get('employee_id')
        year = request.query_params.get('year', timezone.now().year)
        
        if not employee_id:
            return Response({"error": "Employee ID is required"}, status=status.HTTP_400_BAD_REQUEST)
        
        try:
            # Get employee's leave balances
            balances = EmployeeLeaveBalance.objects.filter(
                employee_id=employee_id,
                year=year
            )
            
            # Get employee's leave requests
            requests = LeaveRequest.objects.filter(
                employee_id=employee_id,
                leave_start_date__year=year
            )
            
            # Prepare summary data
            summary = {
                "employee_id": employee_id,
                "year": year,
                "balances": EmployeeLeaveBalanceSerializer(balances, many=True).data,
                "requests": LeaveRequestSerializer(requests, many=True).data,
                "total_leave_days_taken": sum(request.leave_days for request in requests if request.status == "Approved"),
                "leave_status_summary": {
                    "approved": requests.filter(status="Approved").count(),
                    "pending": requests.filter(status="Pending").count(),
                    "rejected": requests.filter(status="Rejected").count(),
                    "cancelled": requests.filter(status="Cancelled").count()
                }
            }
            
            # Log the report generation
            self.log_action(
                request=request,
                action='READ',
                model_name='LeaveRequest',
                record_id=f"report-employee-{employee_id}-{year}"
            )
            
            return Response(summary)
        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_400_BAD_REQUEST)
    
    @action(detail=False, methods=['get'])
    def department_leave_summary(self, request):
        """Generate leave summary for a department"""
        department_id = request.query_params.get('department_id')
        year = request.query_params.get('year', timezone.now().year)
        
        if not department_id:
            return Response({"error": "Department ID is required"}, status=status.HTTP_400_BAD_REQUEST)
        
        try:
            # Get employees in the department
            employees = EmployeeBasicInformation.objects.filter(employee_department_id=department_id)
            
            if not employees:
                return Response({"error": "No employees found in this department"}, status=status.HTTP_404_NOT_FOUND)
            
            # Get leave requests for all employees in the department
            employee_ids = [emp.employee_id for emp in employees]
            requests = LeaveRequest.objects.filter(
                employee_id__in=employee_ids,
                leave_start_date__year=year
            )
            
            # Calculate department-level statistics
            department_summary = {
                "department_id": department_id,
                "year": year,
                "total_employees": len(employee_ids),
                "total_leave_requests": requests.count(),
                "approved_requests": requests.filter(status="Approved").count(),
                "pending_requests": requests.filter(status="Pending").count(),
                "rejected_requests": requests.filter(status="Rejected").count(),
                "cancelled_requests": requests.filter(status="Cancelled").count(),
                "total_leave_days_taken": sum(request.leave_days for request in requests if request.status == "Approved"),
                "employee_summaries": []
            }
            
            # Add individual employee summaries
            for emp in employees:
                emp_requests = requests.filter(employee=emp)
                
                department_summary["employee_summaries"].append({
                    "employee_id": emp.employee_id,
                    "employee_name": f"{emp.employee_first_name} {emp.employee_last_name}".strip(),
                    "total_requests": emp_requests.count(),
                    "approved_days": sum(r.leave_days for r in emp_requests if r.status == "Approved"),
                    "pending_days": sum(r.leave_days for r in emp_requests if r.status == "Pending")
                })
            
            # Log the report generation
            self.log_action(
                request=request,
                action='READ',
                model_name='LeaveRequest',
                record_id=f"report-department-{department_id}-{year}"
            )
            
            return Response(department_summary)
        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_400_BAD_REQUEST)
    
    @action(detail=False, methods=['get'])
    def company_leave_summary(self, request):
        """Generate company-wide leave summary"""
        company_id = request.query_params.get('company_id')
        year = request.query_params.get('year', timezone.now().year)
        
        if not company_id:
            return Response({"error": "Company ID is required"}, status=status.HTTP_400_BAD_REQUEST)
        
        try:
            # Get all employees in the company
            employees = EmployeeBasicInformation.objects.filter(employee_company_id=company_id)
            
            if not employees:
                return Response({"error": "No employees found in this company"}, status=status.HTTP_404_NOT_FOUND)
            
            # Get leave requests for all employees
            employee_ids = [emp.employee_id for emp in employees]
            requests = LeaveRequest.objects.filter(
                employee_id__in=employee_ids,
                leave_start_date__year=year
            )
            
            # Get leave policies for this company
            policies = CompanyLeavePolicy.objects.filter(company_id=company_id)
            
            # Calculate policy-wise statistics
            policy_stats = {}
            for policy in policies:
                policy_requests = requests.filter(leave_policy=policy)
                
                policy_stats[policy.leave_type] = {
                    "policy_id": policy.id,
                    "leave_type": policy.leave_type,
                    "is_paid": policy.is_paid,
                    "days_per_year": policy.leave_days_per_year,
                    "total_requests": policy_requests.count(),
                    "approved_requests": policy_requests.filter(status="Approved").count(),
                    "total_days_taken": sum(r.leave_days for r in policy_requests if r.status == "Approved")
                }
            
            # Calculate month-wise statistics
            monthly_stats = {}
            for month in range(1, 13):
                month_requests = requests.filter(
                    leave_start_date__month=month,
                    status="Approved"
                )
                
                monthly_stats[month] = {
                    "month": month,
                    "total_requests": month_requests.count(),
                    "total_days": sum(r.leave_days for r in month_requests)
                }
            
            # Calculate department-wise statistics
            department_stats = {}
            departments = set(emp.employee_department_id for emp in employees if emp.employee_department_id)
            
            for dept_id in departments:
                dept_employees = [emp.employee_id for emp in employees if emp.employee_department_id == dept_id]
                dept_requests = requests.filter(employee_id__in=dept_employees)
                
                department_stats[str(dept_id)] = {
                    "department_id": dept_id,
                    "total_employees": len(dept_employees),
                    "total_requests": dept_requests.count(),
                    "approved_requests": dept_requests.filter(status="Approved").count(),
                    "total_days_taken": sum(r.leave_days for r in dept_requests if r.status == "Approved")
                }
            
            company_summary = {
                "company_id": company_id,
                "year": year,
                "total_employees": len(employee_ids),
                "total_leave_requests": requests.count(),
                "approved_requests": requests.filter(status="Approved").count(),
                "pending_requests": requests.filter(status="Pending").count(),
                "total_leave_days_taken": sum(request.leave_days for request in requests if request.status == "Approved"),
                "policy_statistics": policy_stats,
                "monthly_statistics": monthly_stats,
                "department_statistics": department_stats
            }
            
            # Log the report generation
            self.log_action(
                request=request,
                action='READ',
                model_name='LeaveRequest',
                record_id=f"report-company-{company_id}-{year}"
            )
            
            return Response(company_summary)
        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_400_BAD_REQUEST)