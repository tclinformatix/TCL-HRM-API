from django.forms import ValidationError
from django.shortcuts import get_object_or_404
from django.db import transaction
from django.http import Http404,HttpResponse
from django.utils import timezone
from rest_framework import viewsets, status
from rest_framework.decorators import action
from rest_framework.response import Response
from rest_framework.permissions import IsAuthenticated,AllowAny
from django.db.models import Q,Max
from employee.models import EmployeeBasicInformation
from openpyxl import Workbook,load_workbook
from django.http import HttpResponse
from .models import (
    CompanyLeavePolicy, 
    CompanyLeaveSignatoryLayer, 
    LeaveRequest, 
    LeaveRequestApproval, 
    EmployeeLeaveBalance,
    LeaveRequestDocuments
)
from .serializers import (
    CompanyLeavePolicySerializer,
    CompanyLeaveSignatoryLayerSerializer,
    LeaveRequestSerializer,
    LeaveRequestDetailSerializer,
    LeaveRequestApprovalSerializer,
    EmployeeLeaveBalanceSerializer
)
from .report_generators.generate_pdf_leave_requests import LeaveRequestPDFGenerator
from .report_generators.generate_leave_summary import LeaveSummaryPDFGenerator,LeaveSummaryCanvas

from .audit_utils import AuditLogMixin
from system_manager.utils import PrivateUserData
from notification.utils.service import notification_service
import os,io
from datetime import datetime
from business_company.models import Company,Holiday
from attendance.models import AttendanceRecord
from datetime import timedelta,time
from manage_permissions.manage_permission_decorators import require_permission
from .utils.utils_service_leavel_management import ServiceLeaveManagementUtils
from .utils.utils_encashment_funcs import EncashmentUtils
from .utils.util_encashment_hr_funcs import EncashmentHRUtils
from .utils.utils_encashment_signatory import EncashmentSignatoryUtils

class CompanyLeavePolicyViewSet(AuditLogMixin, viewsets.ViewSet):
    """
    ViewSet for HR/Admin to manage leave policies.
    """
    permission_classes = [IsAuthenticated]
    
    def get_queryset(self,request):
        companies,locations = PrivateUserData._get_user_company_and_location(request)
        return CompanyLeavePolicy.objects.filter(company__in=companies)
    
    @require_permission(['attendance-regularization-request','manual-attendance',
                         'hr-leave-requests','leave-balance','leave-policy','signatory-layers',
                         'employee-encashment'],['view'])
    @action(detail=False, methods=['get'])
    def fetch_all(self, request):
        """Fetch all leave policies"""
        queryset = self.get_queryset(request)
        queryset = queryset.filter(is_active=True)
        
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
    
    @require_permission(['leave-policy'],['view'])
    @action(detail=False, methods=['get'])
    def fetch_all_active_inactive(self, request):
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
    
    @require_permission(['leave-policy'],['view'])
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
    
    @require_permission(['leave-policy'],['create'])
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
    
    @require_permission(['leave-policy'],['update'])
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
    
    @require_permission(['leave-policy'],['delete'])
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
    
    @require_permission(['signatory-layers'],['view'])
    @action(detail=False, methods=['get'])
    def fetch_all(self, request):
        """Fetch all signatory layers"""
        queryset = self.get_queryset(request)
        
        # Filter by policy if provided
        policy_id = request.query_params.get('policy_id', None)
        if policy_id:
            queryset = queryset.filter(company_leave_policy_id=policy_id)
        location_id = request.query_params.get('location_id',None)
        if location_id:
            queryset = queryset.filter(signatory_location__id = location_id)
            
        serializer = CompanyLeaveSignatoryLayerSerializer(queryset, many=True)
        
        # Log the read action
        self.log_action(
            request=request,
            action='READ',
            model_name='CompanyLeaveSignatoryLayer',
            record_id='all'
        )
        
        return Response(serializer.data)
    
    @require_permission(['restricted'],['view'])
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
    
    @require_permission(['signatory-layers'],['create'])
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
    
    @require_permission(['signatory-layers'],['update'])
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
    
    @require_permission(['signatory-layers'],['delete'])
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
        return LeaveRequest.objects.filter(employee__employee_company__in=companies,employee__employee_working_location__in=locations).order_by('-pk')
    
    @require_permission(['hr-leave-requests'],['view'])
    @action(detail=False, methods=['get'])
    def fetch_employee_earned_leave_eligiblity(self, request):
        try:

            employee_id = request.query_params.get('employee_id')
            if not employee_id:
                return Response({'error':'Employee Id is required'},status=status.HTTP_400_BAD_REQUEST)
            current_date = timezone.now().year
            employee = EmployeeBasicInformation.objects.get(employee_id=employee_id)
            if abs(current_date - employee.employee_joining_date.year) >= 1:
                return Response({'is_eligible':True},status=status.HTTP_200_OK)
            else:
                return Response({'is_eligible':False},status=status.HTTP_200_OK)

        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_404_NOT_FOUND)
    
    @require_permission(['hr-leave-requests'],['view'])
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
            
        serializer = LeaveRequestSerializer(queryset, many=True,context={'request': request})
        
        # Log the read action
        self.log_action(
            request=request,
            action='READ',
            model_name='LeaveRequest',
            record_id='all'
        )
        
        return Response(serializer.data)
    
    @require_permission(['hr-leave-requests','leave-approval'],['view'])
    @action(detail=True, methods=['get'])
    def fetch_request(self, request, pk=None):
        """Fetch a single leave request with detailed information"""
        try:
            leave_request = get_object_or_404(LeaveRequest, pk=pk)
            serializer = LeaveRequestDetailSerializer(leave_request,context={'request': request})
            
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
    
    @require_permission(['hr-leave-requests'],['create'])
    @action(detail=False, methods=['post'])
    def create_request(self, request):
        """Create a new leave request (HR on behalf of employee)"""

        try:
            data = request.data.copy()
            data['created_by_hr'] = True
            employee_id = data.get('employee')
            if not employee_id:
                return Response({"error": "Employee ID is required."}, status=status.HTTP_400_BAD_REQUEST)
            company_leave_policy_id = data.get('leave_policy')
            if not company_leave_policy_id:
                return Response({"error": "Company Leave Policy ID is required."}, status=status.HTTP_400_BAD_REQUEST)
            
            serializer = LeaveRequestSerializer(data=data,context={'request': request})

            employee = EmployeeBasicInformation.objects.get(employee_id=employee_id)
            company_leave_policy = CompanyLeavePolicy.objects.get(id=company_leave_policy_id)

            if not company_leave_policy.is_active:
                return Response({'error':'Leave Policy no longer active'},status=status.HTTP_400_BAD_REQUEST)
            if company_leave_policy.include_earned_leave:
                if not ServiceLeaveManagementUtils.can_take_earned_leave(employee,company_leave_policy):
                    return Response({'error':'You are not eligible for this leave policy'},status=status.HTTP_400_BAD_REQUEST)
            elif company_leave_policy.is_special_leave:
                if not ServiceLeaveManagementUtils.has_no_regular_leave_balance():
                    return Response({'error':'Cannot take special leave, as other leave is available'},status=status.HTTP_400_BAD_REQUEST)
                
            if not EmployeeLeaveBalance.objects.filter(employee=employee,leave_policy=company_leave_policy,year=timezone.now().year).exists():
                current_year = timezone.now().year
                EmployeeLeaveBalance.objects.create(
                    employee=employee,
                    leave_policy=company_leave_policy,
                    year=current_year,
                    total_used_days=0,
                    leave_balance=company_leave_policy.leave_days_per_year
                )
            
            if serializer.is_valid():
                with transaction.atomic():
                    leave_request = serializer.save()
                    documents = request.FILES.getlist('documents')
                    for doc in documents:
                        LeaveRequestDocuments.objects.create(
                            leave_request=leave_request,
                            document=doc
                        )
                    try:
                        logged_in_user = EmployeeBasicInformation.objects.get(employee_id=request.user.username)
                    except:
                        logged_in_user  = None

                    leave_request.created_by = logged_in_user
                    leave_request.save()

                    # Send confirmation to employee
                    link = notification_service.generate_link(f'leave-management/employee-leave?id={leave_request.pk}')
                    
                    employee_title = "Leave Request Submitted"
                    employee_notification = notification_service.create_notification(
                        title=employee_title,
                        link=link,
                        description=f"Your {leave_request.leave_policy.leave_type} leave request for {leave_request.leave_days} days has been submitted and is pending approval. Leave Request created by HR.",
                        company=employee.employee_company  
                    )
                    notification_service.send_to_user(employee_notification, employee.employee_id)
                    
                    # Send notifications to relevant approvers
                    employee_location = leave_request.employee.employee_working_location
                    
                    first_approval = LeaveRequestApproval.objects.filter(
                        leave_request=leave_request,
                        signatory_layer__isnull=False,
                        status='Pending'
                    ).order_by('signatory_layer__signatory_layer').first()

                    if first_approval:
                        # Get the layer number of the first approval
                        first_layer_num = first_approval.signatory_layer.signatory_layer
                        
                        # Get ALL signatories in this first layer
                        first_layer_signatories = CompanyLeaveSignatoryLayer.objects.filter(
                            company_leave_policy=leave_request.leave_policy,
                            signatory_location=employee_location,
                            signatory_layer=first_layer_num
                        ).prefetch_related('signatories')

                        if not first_layer_signatories.exists():
                            first_layer_signatories = CompanyLeaveSignatoryLayer.objects.filter(
                                company_leave_policy=leave_request.leave_policy,
                                signatory_location__isnull=True,
                                signatory_layer=first_layer_num
                            ).prefetch_related('signatories')

                        # Get all approvals for this layer
                        created_approvals = LeaveRequestApproval.objects.filter(
                            leave_request=leave_request,
                            signatory_layer__in=first_layer_signatories,
                            status='Pending'
                        )
                        
                        signatory_title = "New Leave Request for Approval"
                        for approval in created_approvals:
                            layer = approval.signatory_layer 
                            signatory_description = f"Leave request from {leave_request.employee.employee_id} for {leave_request.leave_policy.leave_type} ({leave_request.leave_days} days) requires your approval at layer {first_layer_num}."
                            
                            signatory_link = notification_service.generate_link(f'leave-management/leave-approval?id={approval.pk}')
                                
                            signatory_notification = notification_service.create_notification(
                                title=signatory_title,
                                link=signatory_link,
                                description=signatory_description,
                                company=employee.employee_company
                            )
                            
                            if approval.signatory_employee and approval.signatory_employee != leave_request.employee:  
                                notification_service.send_to_user(signatory_notification, approval.signatory_employee.employee_id)  
                            elif layer.signatory_department:
                                department_employees = layer.signatory_department.employees.all()
                                for dept_employee in department_employees:
                                    notification_service.send_to_user(signatory_notification, dept_employee.employee_id)
                    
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
        except Exception as e:
            return Response({'error':f'Error creating leave request: {e}'},status=status.HTTP_400_BAD_REQUEST)
    
    @require_permission(['hr-leave-requests'],['update'])
    @action(detail=True, methods=['put'])
    def update_request(self, request, pk=None):
        """Update an existing leave request"""
        try:
            leave_request = get_object_or_404(LeaveRequest, pk=pk)
            try:
                logged_in_user = EmployeeBasicInformation.objects.get(employee_id=request.user.username)
            except:
                logged_in_user  = None
                
            leave_request.created_by = logged_in_user
            leave_request.save()

            leave_policy_id = request.data.get('leave_policy')
            leave_policy = CompanyLeavePolicy.objects.get(pk=leave_policy_id)

            if leave_policy != leave_request.leave_policy:
                if not leave_policy.is_active:
                    return Response({'error':'Leave Policy no longer active'},status=status.HTTP_400_BAD_REQUEST)
                
                if leave_policy.include_earned_leave:
                    if not ServiceLeaveManagementUtils.can_take_earned_leave(leave_request.employee,leave_policy):
                        return Response({'error':'You are not eligible for this leave policy'},status=status.HTTP_400_BAD_REQUEST)
                elif leave_policy.is_special_leave:
                    if not ServiceLeaveManagementUtils.has_no_regular_leave_balance():
                        return Response({'error':'Cannot take special leave, as other leave is available'},status=status.HTTP_400_BAD_REQUEST)
            
            if leave_request.status != 'Pending':
                return Response(
                    {"error": f"Cannot update leave request with status '{leave_request.status}'"},
                    status=status.HTTP_400_BAD_REQUEST
                )
            
            if LeaveRequestApproval.objects.filter(leave_request=leave_request,status__in=['Approved','Rejected']).exists():
                return Response(
                    {"error": f"Cannot update leave request now, as already approved/rejected by signatory layers"},
                    status=status.HTTP_400_BAD_REQUEST
                )
            
            # Get old data for change tracking
            old_data = LeaveRequestSerializer(leave_request,context={'request': request}).data
            
            serializer = LeaveRequestSerializer(leave_request, data=request.data,context={'request': request})
            if serializer.is_valid():
                with transaction.atomic():
                    serializer.save()
                    documents = request.FILES.getlist('documents')
                    removed_docs = request.data.getlist('removed_docs',[])
                    for doc in removed_docs:
                        file = LeaveRequestDocuments.objects.get(pk=doc)
                        path = file.document.path
                        if os.path.isfile(path):
                            os.remove(path)
                        file.delete()
                    for doc in documents:
                        LeaveRequestDocuments.objects.create(
                            leave_request=leave_request,
                            document=doc
                        )
                    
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
    
    @require_permission(['hr-leave-requests'],['delete'])
    @action(detail=True, methods=['delete'])
    def delete_request(self, request, pk=None):
        """Delete a leave request (admin function)"""
        try:
            leave_request = get_object_or_404(LeaveRequest, pk=pk)

            if leave_request.status != 'Pending':
                return Response(
                    {"error": f"Cannot update leave request with status '{leave_request.status}'"},
                    status=status.HTTP_400_BAD_REQUEST
                )
            
            if LeaveRequestApproval.objects.filter(leave_request=leave_request,status__in=['Approved','Rejected']).exists():
                return Response(
                    {"error": f"Cannot update leave request now, as already approved/rejected by signatory layers"},
                    status=status.HTTP_400_BAD_REQUEST
                )
            
            # Get data for logging before deleting
            request_data = LeaveRequestSerializer(leave_request,context={'request': request}).data
            
            with transaction.atomic():
                docs = LeaveRequestDocuments.objects.filter(leave_request=leave_request)
                for doc in docs:
                    path = doc.document.path
                    if os.path.isfile(path):
                        os.remove(path)
                    doc.delete()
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

class LeaveApprovalViewSet(AuditLogMixin, viewsets.ViewSet):
    """
    ViewSet for managing leave request approvals.
    """
    permission_classes = [IsAuthenticated]
    
    def get_queryset(self,request):
        companies,locations = PrivateUserData._get_user_company_and_location(request)
        return LeaveRequestApproval.objects.filter(leave_request__employee__employee_company__in=companies,leave_request__employee__employee_working_location__in=locations,
                                                   leave_request__status__in = ['Pending','Approved','Rejected']).order_by('-pk')
    
    @require_permission(['leave-approval'],['view'])
    @action(detail=False, methods=['get'])
    def fetch_all(self, request):
        """Fetch all leave approvals"""
        # Get logged in user
        user = request.user
        try:
            employee = EmployeeBasicInformation.objects.get(employee_id=user.username)
        except EmployeeBasicInformation.DoesNotExist:
            employee = None
        
        if not employee:
            return Response({"error": "Employee profile not found"}, status=status.HTTP_400_BAD_REQUEST)
        
        # Check if user is in any signatory layers
        user_signatory_layers = CompanyLeaveSignatoryLayer.objects.filter(signatories=employee)
        
        # Get approvals where user is either signatory or department head
        queryset = self.get_queryset(request).filter(
            Q(signatory_employee=employee) |
            Q(department_lead=employee)
        )
        
        # If user is highest layer or superuser, show all approvals
        if user.is_superuser:
            queryset = self.get_queryset(request)
        
        # Apply additional filters
        request_id = request.query_params.get('request_id', None)
        if request_id:
            queryset = queryset.filter(leave_request_id=request_id)
            
        employee_id = request.query_params.get('employee_id', None)
        if employee_id:
            queryset = queryset.filter(
                Q(signatory_employee_id=employee_id) |  # FIXED
                Q(department_lead_id=employee_id)
            )
            
        status_filter = request.query_params.get('status', None)
        if status_filter:
            queryset = queryset.filter(status=status_filter)
            
        serializer = LeaveRequestApprovalSerializer(queryset, many=True,context={'request': request})
    
        self.log_action(
            request=request,
            action='READ',
            model_name='LeaveRequestApproval',
            record_id='all'
        )
        
        return Response(serializer.data)
    
    @require_permission(['leave-approval'],['view'])
    @action(detail=True, methods=['get'])
    def fetch_approval(self, request, pk=None):
        """Fetch a single approval record"""
        try:
            user = request.user
            try:
                employee = EmployeeBasicInformation.objects.get(employee_id=user.username)
            except EmployeeBasicInformation.DoesNotExist:
                employee = None

            if not employee:
                return Response({"error": "Employee profile not found"}, status=status.HTTP_400_BAD_REQUEST)
            
            # Get approvals where user is either signatory or department head
            approval = self.get_queryset(request).filter(pk=pk).filter(
                Q(signatory_employee=employee) |
                Q(department_lead=employee)
            ).first()
            if not approval:
                self.log_action(
                    request=request,
                    action='READ',
                    model_name='LeaveRequestApproval',
                    record_id=pk
                )
                return Response({},status=status.HTTP_200_OK)
            
            serializer = LeaveRequestApprovalSerializer(approval,many=False,context={'request': request})
            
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
    
    @require_permission(['leave-approval'],['approve'])
    @action(detail=True, methods=['post'])
    def approve(self, request, pk=None):
        """Approve a leave request at the current approval level"""
        try:
            approval = get_object_or_404(LeaveRequestApproval, pk=pk)
            
            # Get current user's employee record
            try:
                current_employee = EmployeeBasicInformation.objects.get(employee_id=request.user.username)
            except EmployeeBasicInformation.DoesNotExist:
                return Response({"error": "Employee profile not found"}, status=status.HTTP_400_BAD_REQUEST)
            
            if approval.department_lead:
                if approval.department_lead != current_employee:
                    return Response(
                        {"error": "You are not authorized to approve this request"},
                        status=status.HTTP_403_FORBIDDEN
                    )
                
                approver_type = "Department Head"
                approver_name = approval.department_lead.employee_id
                current_layer_info = "Department Head"
            elif approval.signatory_layer:
                if approval.signatory_employee != current_employee:
                    return Response(
                        {"error": "You are not authorized to approve this request"},
                        status=status.HTTP_403_FORBIDDEN
                    )
                
                if not approval._can_user_act_now():
                    return Response(
                        {"error": "You cannot approve this request at this time. Either the request got rejected/approved by previous signatory layers or you are not the current approver."},
                        status=status.HTTP_400_BAD_REQUEST
                    )
                
                approver_type = f"Signatory Layer {approval.signatory_layer.signatory_layer}"
                approver_name = approval.signatory_employee.employee_id
                current_layer_info = f"Layer {approval.signatory_layer.signatory_layer}"
            else:
                return Response(
                    {"error": "Invalid approval record"},
                    status=status.HTTP_400_BAD_REQUEST
                )
            
            # Get old data for change tracking
            old_data = LeaveRequestApprovalSerializer(approval,context={'request': request}).data
            
            comments = request.data.get('comments', 'Approved')
            
            with transaction.atomic():
                # Store information before changing status
                leave_request = approval.leave_request
                employee = leave_request.employee
                leave_dates = f"{leave_request.leave_start_date} to {leave_request.leave_end_date}"
                employee_location = employee.employee_working_location
                
                # Update approval status
                approval.status = 'Approved'
                approval.comments = comments
                approval.save()  # This triggers model-level logic
                
                # Check if ALL approvals are now complete
                all_approvals = LeaveRequestApproval.objects.filter(leave_request=leave_request)
                pending_approvals = all_approvals.filter(status='Pending')
                all_approvals_complete = not pending_approvals.exists()
                
                # Refresh to get updated status
                leave_request.refresh_from_db()
                
                # Handle notifications based on ACTUAL approval completion
                if all_approvals_complete:
                    # FINAL APPROVAL - Send success notification to employee
                    try:
                        link = notification_service.generate_link(f'leave-management/employee-leave?id={approval.leave_request.pk}')
                        
                        title = "Your Leave Request has been Approved"
                        description = f"Your leave request from {leave_dates} for {leave_request.leave_policy.leave_type} ({leave_request.leave_days} days) has been approved."
                        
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
                    # PARTIAL APPROVAL - More approvals needed
                    
                    # 1. Send progress notification to employee
                    try:
                        link = notification_service.generate_link(f'leave-management/employee-leave?id={approval.leave_request.pk}')
                        
                        title = "Leave Request Approved - More Approvals Pending"
                        description = f"Your leave request from {leave_dates} has been approved by {approver_name} ({approver_type}). Your request is progressing through the approval workflow and additional approvals are still required."
                        
                        notification = notification_service.create_notification(
                            title=title,
                            description=description,
                            link=link,
                            company=employee.employee_company
                        )
                        
                        notification_service.send_to_user(notification, employee.employee_id)
                        print(f"Progress notification sent to employee {employee.employee_id} for {approver_type}")
                        
                    except Exception as e:
                        print(f"Error sending progress notification: {str(e)}")
                    
                    # 2. Notify next approval layers
                    try:
                        pending_dept_approvals = pending_approvals.filter(department_lead__isnull=False)
                        pending_signatory_approvals = pending_approvals.filter(signatory_layer__isnull=False) 
                        
                        if pending_approvals.exists():
                            next_layer_number = None
                            
                            # Find next layer to notify
                            if approval.department_lead:
                                # Department head approved, notify first signatory layer
                                next_layer_approval = pending_signatory_approvals.order_by('signatory_layer__signatory_layer').first() 
                                if next_layer_approval:
                                    next_layer_number = next_layer_approval.signatory_layer.signatory_layer 
                            else:
                                # Signatory approved, find next layer
                                current_layer_num = approval.signatory_layer.signatory_layer 
                                next_layer_approvals = pending_signatory_approvals.filter(
                                    signatory_layer__signatory_layer__gt=current_layer_num 
                                ).order_by('signatory_layer__signatory_layer') 
                                
                                if next_layer_approvals.exists():
                                    next_layer_number = next_layer_approvals.first().signatory_layer.signatory_layer 
                            
                            if next_layer_number:
                                # Get ALL signatories in next layer
                                next_layer_signatories = CompanyLeaveSignatoryLayer.objects.filter(
                                    company_leave_policy=leave_request.leave_policy,
                                    signatory_location=employee_location,
                                    signatory_layer=next_layer_number
                                ).prefetch_related('signatories')

                                if not next_layer_signatories.exists():
                                    next_layer_signatories = CompanyLeaveSignatoryLayer.objects.filter(
                                        company_leave_policy=leave_request.leave_policy,
                                        signatory_location__isnull=True,
                                        signatory_layer=next_layer_number
                                    ).prefetch_related('signatories')
                                
                                # Check if this is highest layer
                                all_layers = CompanyLeaveSignatoryLayer.objects.filter(
                                    company_leave_policy=leave_request.leave_policy,
                                    signatory_location=employee_location
                                )
                                if not all_layers.exists():
                                    all_layers = CompanyLeaveSignatoryLayer.objects.filter(
                                        company_leave_policy=leave_request.leave_policy,
                                        signatory_location__isnull=True
                                    )
                                highest_layer_num = all_layers.aggregate(Max('signatory_layer'))['signatory_layer__max']
                                is_final_layer = (next_layer_number == highest_layer_num)
                                
                                # Send notifications to ALL signatories in next layer
                                next_layer_approvals = LeaveRequestApproval.objects.filter(
                                    leave_request=leave_request,
                                    signatory_layer__in=next_layer_signatories,
                                    status='Pending'
                                )
                                title = "Leave Approval Required"
                                for next_approval in next_layer_approvals:
                                    layer = next_approval.signatory_layer
                                    description = f"Leave request from {leave_request.employee.employee_id} for {leave_request.leave_policy.leave_type} ({leave_request.leave_days} days, {leave_request.leave_start_date} to {leave_request.leave_end_date}) is now ready for your approval at layer {next_layer_number}."

                                    notification_link = notification_service.generate_link(f'leave-management/leave-approval?id={next_approval.pk}')

                                    notification = notification_service.create_notification(
                                        title=title,
                                        description=description,
                                        link=notification_link,
                                        company=leave_request.employee.employee_company
                                    )
                                    
                                    if next_approval.signatory_employee:
                                        notification_service.send_to_user(notification, next_approval.signatory_employee.employee_id)
                                    elif layer.signatory_department:
                                        department_employees = layer.signatory_department.employees.all()
                                        for dept_employee in department_employees:
                                            notification_service.send_to_user(notification, dept_employee.employee_id)
                            
                            # Notify highest layer about override capability if there are multiple pending layers
                            if pending_signatory_approvals.count() > 1:
                                try:
                                    all_layers = CompanyLeaveSignatoryLayer.objects.filter(
                                        company_leave_policy=leave_request.leave_policy,
                                        signatory_location=employee_location
                                    )
                                    if not all_layers.exists():
                                        all_layers = CompanyLeaveSignatoryLayer.objects.filter(
                                            company_leave_policy=leave_request.leave_policy,
                                            signatory_location__isnull=True
                                        )
                                    
                                    highest_layer_num = all_layers.aggregate(Max('signatory_layer'))['signatory_layer__max']
                                    highest_layer_signatories = CompanyLeaveSignatoryLayer.objects.filter(
                                        company_leave_policy=leave_request.leave_policy,
                                        signatory_location=employee_location,
                                        signatory_layer=highest_layer_num
                                    ).prefetch_related('signatories')

                                    if not highest_layer_signatories.exists():
                                        highest_layer_signatories = CompanyLeaveSignatoryLayer.objects.filter(
                                            company_leave_policy=leave_request.leave_policy,
                                            signatory_location__isnull=True,
                                            signatory_layer=highest_layer_num
                                        ).prefetch_related('signatories')
                                    
                                    # override_title = "Leave Approval Available"
                                    # override_description = f"Leave request from {leave_request.employee.employee_id} for {leave_request.leave_policy.leave_type} ({leave_request.leave_days} days, {leave_request.leave_start_date} to {leave_request.leave_end_date}) is progressing through approvals. As the highest-level approver, you can review and approve this request at any time to override the sequential workflow."
                                    
                                    # override_link = notification_service.generate_link(f'leave-management/leave-approval?id={approval.pk}')
                                    
                                    # override_notification = notification_service.create_notification(
                                    #     title=override_title,
                                    #     description=override_description,
                                    #     link=override_link,
                                    #     company=leave_request.employee.employee_company
                                    # )
                                    
                                    # for layer in highest_layer_signatories:
                                    #     for signatory in layer.signatories.all():
                                    #         if signatory:
                                    #             notification_service.send_to_user(override_notification, signatory.employee_id)
                                    #     if layer.signatory_department:
                                    #         department_employees = layer.signatory_department.employees.all()
                                    #         for dept_employee in department_employees:
                                    #             notification_service.send_to_user(override_notification, dept_employee.employee_id)
                                except Exception as e:
                                    print(f"Error sending override notification: {str(e)}")
                            
                    except Exception as e:
                        print(f"Error notifying next approval layers: {str(e)}")
                    
                    response_message = f"Leave request approved by {approver_type}. Additional approvals pending."
                
                # Log the action
                new_data = LeaveRequestApprovalSerializer(approval,context={'request': request}).data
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
                    "approved_by": approver_type,
                    "is_final_approval": all_approvals_complete,
                    "approver": approver_name,
                    "pending_approvals": pending_approvals.count()
                })
                    
        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_400_BAD_REQUEST)
                
    @require_permission(['leave-approval'],['reject'])
    @action(detail=True, methods=['post'])
    def reject(self, request, pk=None):
        """Reject a leave request at the current approval level"""
        try:
            approval = get_object_or_404(LeaveRequestApproval, pk=pk)
            
            # Get current user's employee record
            try:
                current_employee = EmployeeBasicInformation.objects.get(employee_id=request.user.username)
            except EmployeeBasicInformation.DoesNotExist:
                return Response({"error": "Employee profile not found"}, status=status.HTTP_400_BAD_REQUEST)
            
            # Check if user is authorized to reject this request
            if approval.department_lead:
                if approval.department_lead != current_employee:
                    return Response(
                        {"error": "You are not authorized to reject this request"},
                        status=status.HTTP_403_FORBIDDEN
                    )
                rejector_type = "Department Head"
                rejector_name = approval.department_lead.employee_id
            elif approval.signatory_layer:
                if approval.signatory_employee != current_employee:
                    return Response(
                        {"error": "You are not authorized to reject this request"},
                        status=status.HTTP_403_FORBIDDEN
                    )
                rejector_type = f"Signatory Layer {approval.signatory_layer.signatory_layer}"
                rejector_name = approval.signatory_employee.employee_id
            else:
                return Response(
                    {"error": "Invalid approval record"},
                    status=status.HTTP_400_BAD_REQUEST
                )
            
            if not approval._can_user_act_now():
                return Response(
                    {"error": "You cannot reject this request at this time. Either the request got rejected/approved by previous signatory layers or you are not the current approver."},
                    status=status.HTTP_403_FORBIDDEN
                )
            
            # Get old data for change tracking
            old_data = LeaveRequestApprovalSerializer(approval,context={'request': request}).data
            
            # Comments required for rejection
            comments = request.data.get('comments')
            if not comments:
                return Response({"error": "Rejection reason is required"}, status=status.HTTP_400_BAD_REQUEST)
            
            with transaction.atomic():
                # Store information before changing status
                leave_request = approval.leave_request
                employee = leave_request.employee
                leave_dates = f"{leave_request.leave_start_date} to {leave_request.leave_end_date}"
                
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
                    description = f"Your leave request from {leave_dates} for {leave_request.leave_policy.leave_type} has been rejected by {rejector_name} ({rejector_type}). Reason: {comments}"
                    
                    link = notification_service.generate_link(f'leave-management/employee-leave?id={approval.leave_request.pk}')
                    
                    notification = notification_service.create_notification(
                        title=title,
                        description=description,
                        link=link,  
                        company=employee.employee_company  
                    )
                    notification_service.send_to_user(notification, employee.employee_id)
                    
                    print(f"Rejection notification sent to employee {employee.employee_id} - rejected by {rejector_name} ({rejector_type})")
                    
                except Exception as e:
                    print(f"Error sending rejection notification: {str(e)}")
                
                # Get updated data for audit logging
                new_data = LeaveRequestApprovalSerializer(approval,context={'request': request}).data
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
                    "rejected_by": rejector_type,
                    "rejector": rejector_name,
                    "rejection_reason": comments
                })
                
        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_400_BAD_REQUEST)
        
    @require_permission(['leave-approval'],['approve','reject'])
    @action(detail=True, methods=['post'])
    def cancel_leave_request(self, request, pk=None):

        try:
            approval = get_object_or_404(LeaveRequestApproval, pk=pk)
            leave_request = approval.leave_request
            
            # Get current user's employee record
            try:
                current_employee = EmployeeBasicInformation.objects.get(employee_id=request.user.username)
            except EmployeeBasicInformation.DoesNotExist:
                return Response({"error": "Employee profile not found"}, status=status.HTTP_400_BAD_REQUEST)
            
            # Check if user is authorized to cancel this request
            is_authorized = False
            canceller_info = ""
            
            if approval.department_lead and approval.department_lead == current_employee:
                is_authorized = True
                canceller_info = f"Department Head ({current_employee.employee_id})"
            elif approval.signatory_layer and approval.signatory_employee == current_employee:
                is_authorized = True
                canceller_info = f"Layer {approval.signatory_layer.signatory_layer} Signatory ({current_employee.employee_id})"
            elif request.user.is_superuser:
                is_authorized = True
                canceller_info = f"System Admin ({current_employee.employee_id})"
            
            if not is_authorized:
                return Response(
                    {"error": "You are not authorized to cancel this request"},
                    status=status.HTTP_403_FORBIDDEN
                )
            
            # Check if request can be cancelled
            if leave_request.status in ['Cancelled']:
                return Response(
                    {"error": f"Cannot cancel leave request with status '{leave_request.status}'"},
                    status=status.HTTP_400_BAD_REQUEST
                )
            
            # Get old data for change tracking
            old_data = LeaveRequestApprovalSerializer(approval,context={'request': request}).data
            
            # Get cancellation reason
            cancellation_reason = request.data.get('reason', 'Cancelled by approver')
            
            with transaction.atomic():
                # Store information before changing status
                employee = leave_request.employee
                leave_dates = f"{leave_request.leave_start_date} to {leave_request.leave_end_date}"
                was_approved = leave_request.status == 'Approved'
                
                # Update leave request status to cancelled
                leave_request.status = 'Cancelled'
                
                # If the leave was previously approved, restore the leave balance
                if was_approved:
                    leave_request._restore_leave_balance()
                
                leave_request.save()
                
                # Update all related approvals to cancelled
                LeaveRequestApproval.objects.filter(
                    leave_request=leave_request
                ).update(
                    status='Rejected',
                    comments=f'Request cancelled by {canceller_info}. Reason: {cancellation_reason}'
                )
                
                # Send cancellation notification to employee
                try:
                    title = "Leave Request Cancelled"
                    description = f"Your leave request from {leave_dates} for {leave_request.leave_policy.leave_type} has been cancelled by {canceller_info}. Reason: {cancellation_reason}"
                    
                    link = notification_service.generate_link(f'leave-management/employee-leave?id={approval.leave_request.pk}')
                    
                    notification = notification_service.create_notification(
                        title=title,
                        description=description,
                        link=link,
                        company=employee.employee_company
                    )
                    notification_service.send_to_user(notification, employee.employee_id)
                    
                    print(f"Cancellation notification sent to employee {employee.employee_id}")
                    
                except Exception as e:
                    print(f"Error sending cancellation notification: {str(e)}")
                
                # Log the action
                self.log_action(
                    request=request,
                    action='UPDATE',
                    model_name='LeaveRequest',
                    record_id=str(leave_request.id),
                    changes={
                        "action": "cancel_leave_request",
                        "cancelled_by": canceller_info,
                        "reason": cancellation_reason,
                        "balance_restored": was_approved
                    }
                )
                
                return Response({
                    "message": "Leave request cancelled successfully",
                    "leave_status": "Cancelled",
                    "cancelled_by": canceller_info,
                    "cancellation_reason": cancellation_reason,
                    "balance_restored": was_approved
                })
                
        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_400_BAD_REQUEST)

    @require_permission(['leave-approval'],['view'])
    @action(detail=False, methods=['get'])
    def pending_approvals(self, request):
        """Get pending approvals for the current user"""
        current_user = request.user

        try:
            employee = EmployeeBasicInformation.objects.get(employee_id=current_user.username)
            if not employee:
                return Response({"error": "No employee profile found for this user"}, status=status.HTTP_200_OK)
                
            # Find pending approvals where this employee is either signatory or department head
            pending_approvals = LeaveRequestApproval.objects.filter(
                Q(signatory_employee=employee) | Q(department_lead=employee),
                status='Pending'
            )
               
            # Filter based on user role and turn
            valid_approvals = []
            for approval in pending_approvals:
                if approval.department_lead:
                    # Department head approvals - can always act if policy requires it
                    if approval.leave_request.leave_policy.is_department_lead_first_signatory:
                        approval_data = LeaveRequestApprovalSerializer(approval,context={'request': request}).data
                        approval_data['can_override'] = False
                        approval_data['approver_type'] = 'Department Head'
                        valid_approvals.append(approval_data)
                elif approval.signatory_layer:
                    # Signatory approvals - check if it's their turn or if they're highest layer
                    all_layers = CompanyLeaveSignatoryLayer.objects.filter(
                        company_leave_policy=approval.leave_request.leave_policy
                    ).order_by('signatory_layer')
                    
                    highest_layer = all_layers.last()
                    is_highest_layer = (approval.signatory_layer == highest_layer)
                    
                    if is_highest_layer:
                        # Highest layer can see all and can override
                        approval_data = LeaveRequestApprovalSerializer(approval,context={'request': request}).data
                        service_leave_management = ServiceLeaveManagementUtils()
                        approval_data['all_layer_statuses'] = service_leave_management._get_all_layer_statuses(approval.leave_request)
                        approval_data['can_override'] = True
                        approval_data['approver_type'] = f'Highest Layer ({approval.signatory_layer.signatory_layer})'
                        valid_approvals.append(approval_data)
                    else:
                        # Lower layers - check if it's their turn
                        if approval._can_user_act_now():
                            approval_data = LeaveRequestApprovalSerializer(approval,context={'request': request}).data
                            approval_data['can_override'] = False
                            approval_data['approver_type'] = f'Layer {approval.signatory_layer.signatory_layer}'
                            valid_approvals.append(approval_data)
            
            return Response(valid_approvals)
        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_400_BAD_REQUEST)

class EmployeeLeaveBalanceViewSet(AuditLogMixin, viewsets.ViewSet):
    """
    ViewSet for managing employee leave balances.
    """
    permission_classes = [IsAuthenticated]
    
    def get_queryset(self,request):
        companies,locations = PrivateUserData._get_user_company_and_location(request)
        return EmployeeLeaveBalance.objects.filter(employee__employee_company__in=companies,employee__employee_working_location__in=locations)
    
    @require_permission(['attendance-regularization-request','leave-balance'],['view'])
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
    
    @require_permission(['restricted'],['view'])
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
    
    @require_permission(['leave-balance'],['create'])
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
    
    @require_permission(['leave-balance'],['update'])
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
    
    @require_permission(['leave-balance'],['update'])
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
    
    @require_permission(['leave-balance'],['update'])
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
        
    @require_permission(['leave-balance'],['bulk_upload'])
    @action(detail=False, methods=['get'])
    def download_leave_request_template(self, request):

        try:
            company_id = request.query_params.get('company_id')
            year = request.query_params.get('year', timezone.now().year)
            
            if not company_id:
                return Response(
                    {"error": "Company ID is required"}, 
                    status=status.HTTP_400_BAD_REQUEST
                )
            
            try:
                company = Company.objects.get(pk=company_id)
            except Company.DoesNotExist:
                return Response(
                    {"error": "Company not found"}, 
                    status=status.HTTP_404_NOT_FOUND
                )
            
            # Get company employees with their current leave balances
            employees = EmployeeBasicInformation.objects.filter(
                employee_company=company
            ).prefetch_related('leave_balances')
            
            # Get company leave policies
            leave_policies = CompanyLeavePolicy.objects.filter(company=company,is_active=True)
            
            # Create workbook
            wb = Workbook()
            
            # 1) Template sheet
            ws = wb.active
            ws.title = 'Template - Bulk Leave Requests'
            headers = [
                'Employee ID', 'Leave Policy ID', 'Leave Start Date', 'Leave End Date',
                'Leave Days', 'Leave Reason'
            ]
            ws.append(headers)
            
            # Add sample data with real employee and policy data
            if employees and leave_policies:
                sample_employee = employees.first()
                sample_policy = leave_policies.first()  
                
                # Add sample rows
                ws.append([
                    sample_employee.employee_id,
                    sample_policy.id,
                    '2024-12-01',
                    '2024-12-03',
                    3,
                    'Personal work'
                ])
                ws.append([
                    sample_employee.employee_id,
                    sample_policy.id,
                    '2024-12-15',
                    '2024-12-15',
                    1,
                    'Medical appointment'
                ])
            
            # 2) Employee Leave Balances sheet
            ws_balance = wb.create_sheet('Employee Leave Balances')
            ws_balance.append([
                'Employee ID', 'Employee Name', 'Leave Policy ID', 'Leave Type', 
                'Total Allowed', 'Used Days', 'Carry Forward', 'Available Balance'
            ])
            
            for employee in employees:
                for policy in leave_policies:
                    try:
                        balance = EmployeeLeaveBalance.objects.get(
                            employee=employee,
                            leave_policy=policy,
                            year=year
                        )
                        available = balance.get_available_balance()
                        used_days = balance.total_used_days
                        carry_forward = balance.carry_forward_balance
                    except EmployeeLeaveBalance.DoesNotExist:
                        # Create default balance if doesn't exist
                        available = policy.leave_days_per_year
                        used_days = 0
                        carry_forward = 0
                    
                    ws_balance.append([
                        employee.employee_id,
                        employee.employee_full_name(),
                        policy.id,
                        policy.leave_type,
                        policy.leave_days_per_year,
                        used_days,
                        carry_forward,
                        available
                    ])
            
            # 3) Leave Policies sheet
            ws_policy = wb.create_sheet('Leave Policies')
            ws_policy.append([
                'Policy ID', 'Leave Type', 'Days Per Year', 'Is Paid', 
                'Requires Approval', 'Include Holidays'
            ])
            for policy in leave_policies:
                ws_policy.append([
                    policy.id,
                    policy.leave_type,
                    policy.leave_days_per_year,
                    'Yes' if policy.is_paid else 'No',
                    'Yes' if policy.requires_approval else 'No',
                    'Yes' if policy.include_holidays else 'No'
                ])
            
            # 5) Instructions sheet
            ws_inst = wb.create_sheet('Instructions')
            instructions = [
                ['Field', 'Description', 'Required', 'Format/Example'],
                ['Employee ID', 'Must match existing employee ID', 'Yes', 'EMP001'],
                ['Leave Policy ID', 'Must match existing leave policy ID (See Leave Policy Reference sheet)', 'Yes', '1'],
                ['Leave Start Date', 'Start date of leave', 'Yes', 'YYYY-MM-DD (2024-12-01)'],
                ['Leave End Date', 'End date of leave', 'Yes', 'YYYY-MM-DD (2024-12-03)'],
                ['Leave Days', 'Number of leave days (auto-calculated if empty)', 'No', '3'],
                ['Leave Reason', 'Reason for leave', 'No', 'Personal work'],
                ['Available Balance', 'Current available balance (for reference)', 'No', '15'],
                ['', '', '', ''],
                ['QUICK REFERENCE - LEAVE POLICY IDs:', '', '', ''],
            ]
            
            # Add leave policy IDs to instructions for quick reference
            for policy in leave_policies:
                instructions.append([f'ID {policy.id}', policy.leave_type, f'{policy.leave_days_per_year} days/year', ''])
            
            instructions.extend([
                ['', '', '', ''],
                ['IMPORTANT NOTES:', '', '', ''],
                ['- All leave requests will be automatically APPROVED upon upload', '', '', ''],
                ['- Leave balances will be automatically updated', '', '', ''],
                ['- Check Employee Leave Balances sheet for available days', '', '', ''],
                ['- Check Leave Policy Reference sheet for ID to name mapping', '', '', ''],
                ['- Cannot exceed available balance for each leave type', '', '', ''],
                ['- Leave Days will be calculated from dates if not provided', '', '', ''],
                ['- Overlapping leave dates for same employee not allowed', '', '', ''],
                ['- End date must be same or after start date', '', '', ''],
                ['- Company holidays may be excluded based on policy settings', '', '', '']
            ])
            
            for instruction in instructions:
                ws_inst.append(instruction)
            
            # Save to buffer
            output = io.BytesIO()
            wb.save(output)
            output.seek(0)
            
            filename = f"{company.name.replace(' ', '_')}_bulk_leave_requests_template_{year}.xlsx"
            response = HttpResponse(
                output, 
                content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'
            )
            response['Content-Disposition'] = f'attachment; filename="{filename}"'
            
            # Log the action
            self.log_action(
                request=request,
                action='READ',
                model_name='LeaveRequest',
                record_id=f'template-{company_id}-{year}'
            )
            
            return response
            
        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_400_BAD_REQUEST)
        
    @require_permission(['leave-balance'],['bulk_upload'])
    @action(detail=False, methods=['post'])
    def bulk_create_leave_requests(self, request):
        """Bulk create approved leave requests from Excel file"""
        try:
            company_id = request.data.get('company_id')
            file_obj = request.FILES.get('file')
            year = request.data.get('year', timezone.now().year)
            
            if not company_id:
                return Response(
                    {"error": "Company ID is required"}, 
                    status=status.HTTP_400_BAD_REQUEST
                )
            if not file_obj:
                return Response(
                    {"error": "Excel file is required"}, 
                    status=status.HTTP_400_BAD_REQUEST
                )
            
            try:
                company = Company.objects.get(pk=company_id)
            except Company.DoesNotExist:
                return Response(
                    {"error": "Company not found"}, 
                    status=status.HTTP_404_NOT_FOUND
                )
            
            # Load workbook
            wb = load_workbook(filename=io.BytesIO(file_obj.read()), data_only=True)
            
            try:
                ws = wb['Template - Bulk Leave Requests']
            except KeyError:
                return Response(
                    {"error": "Template sheet not found in uploaded file"}, 
                    status=status.HTTP_400_BAD_REQUEST
                )
            
            leave_requests_to_create = []
            errors = []
            success_count = 0
            
            # Process rows (skip header)
            for index, row in enumerate(ws.iter_rows(min_row=2, values_only=True), start=2):
                if not any(row):  # Skip empty rows
                    continue
                    
                employee_id, leave_policy_id, leave_start_date, leave_end_date, leave_days, leave_reason = row[:6]
                
                # Validate required fields
                if not all([employee_id, leave_policy_id, leave_start_date, leave_end_date]):
                    errors.append(f"Row {index}: Employee ID, Leave Policy ID, Start Date, and End Date are required")
                    continue
                
                # Parse dates
                try:
                    if isinstance(leave_start_date, str):
                        leave_start_date = datetime.strptime(leave_start_date, '%Y-%m-%d').date()
                    if isinstance(leave_end_date, str):
                        leave_end_date = datetime.strptime(leave_end_date, '%Y-%m-%d').date()
                        
                    if leave_end_date < leave_start_date:
                        errors.append(f"Row {index}: End date cannot be before start date")
                        continue
                        
                except (ValueError, TypeError):
                    errors.append(f"Row {index}: Invalid date format. Use YYYY-MM-DD")
                    continue
                
                # Look up related objects
                try:
                    employee = EmployeeBasicInformation.objects.get(
                        employee_id=employee_id, 
                        employee_company=company
                    )
                    leave_policy = CompanyLeavePolicy.objects.get(
                        id=int(leave_policy_id), 
                        company=company
                    )
                except EmployeeBasicInformation.DoesNotExist:
                    errors.append(f"Row {index}: Employee '{employee_id}' not found in company")
                    continue
                except (CompanyLeavePolicy.DoesNotExist, ValueError):
                    errors.append(f"Row {index}: Leave policy with ID '{leave_policy_id}' not found")
                    continue
                
                if not leave_policy.is_active:
                    errors.append(f"Row {index}: Leave Policy no longer active. Cannot apply this leave policy type: {employee_id}")
                    continue

                if leave_policy.include_earned_leave:
                    if not ServiceLeaveManagementUtils.can_take_earned_leave(employee,leave_policy):
                        errors.append(f"Row {index}: Earned Leave cannot be applied, as employee is not yet eligible: {employee_id}")
                        continue
                elif leave_policy.is_special_leave:
                    if not ServiceLeaveManagementUtils.has_no_regular_leave_balance():
                        errors.append(f"Row {index}: Special Leave cannot be applied, as other leave types are available for: {employee_id}")
                        continue
                
                # Check for overlapping leave requests
                overlapping_requests = LeaveRequest.objects.filter(
                    employee=employee,
                    status__in=['Pending', 'Approved'],
                    leave_start_date__lte=leave_end_date,
                    leave_end_date__gte=leave_start_date
                )
                
                if overlapping_requests.exists():
                    errors.append(f"Row {index}: Overlapping leave request found for employee {employee_id}")
                    continue
                
                # Create temporary leave request to calculate days and validate
                temp_request = LeaveRequest(
                    employee=employee,
                    leave_policy=leave_policy,
                    leave_start_date=leave_start_date,
                    leave_end_date=leave_end_date,
                    leave_reason=leave_reason or "Bulk upload",
                    status='Approved',
                    created_by_hr=True
                )
                
                # Calculate working days
                try:
                    calculated_days = temp_request._calculate_working_days(leave_policy.include_holidays)
                    
                    # Use provided leave_days or calculated days
                    if leave_days:
                        try:
                            leave_days = int(leave_days)
                            if leave_days != calculated_days:
                                errors.append(f"Row {index}: Provided leave days ({leave_days}) doesn't match calculated days ({calculated_days}). If leave policy also includes weekly/government holiday as leave days, then include those.")
                                continue
                        except (ValueError, TypeError):
                            errors.append(f"Row {index}: Invalid leave days format")
                            continue
                    else:
                        leave_days = calculated_days
                    
                    temp_request.leave_days = leave_days
                    
                except Exception as e:
                    errors.append(f"Row {index}: Error calculating leave days: {str(e)}")
                    continue
                
                # Check leave balance
                try:
                    balance = EmployeeLeaveBalance.objects.get(
                        employee=employee,
                        leave_policy=leave_policy,
                        year=year
                    )
                    available = balance.get_available_balance()
                except EmployeeLeaveBalance.DoesNotExist:
                    # Create balance record if doesn't exist
                    balance = EmployeeLeaveBalance.objects.create(
                        employee=employee,
                        leave_policy=leave_policy,
                        year=year,
                        total_used_days=0,
                        carry_forward_balance=0
                    )
                    available = balance.get_available_balance()
                
                if leave_days > available:
                    errors.append(f"Row {index}: Insufficient leave balance. Requested: {leave_days}, Available: {available}")
                    continue
                
                # Add to creation list
                leave_requests_to_create.append(temp_request)
                success_count += 1
            
            # Create leave requests in transaction
            with transaction.atomic():
                created_requests = []
                
                for leave_request in leave_requests_to_create:
                    # Save with skip_custom_logic to avoid duplicate approval workflow
                    leave_request.save(skip_custom_logic=True)
                    
                    # Manually update leave balance
                    try:
                        balance = EmployeeLeaveBalance.objects.get(
                            employee=leave_request.employee,
                            leave_policy=leave_request.leave_policy,
                            year=year
                        )
                        balance.total_used_days += leave_request.leave_days
                        balance.save()
                    except EmployeeLeaveBalance.DoesNotExist:
                        EmployeeLeaveBalance.objects.create(
                            employee=leave_request.employee,
                            leave_policy=leave_request.leave_policy,
                            year=year,
                            total_used_days=leave_request.leave_days,
                            carry_forward_balance=0
                        )
                    
                    current_date = leave_request.leave_start_date
                    while current_date <= leave_request.leave_end_date:
                        is_holiday = Holiday.is_date_off(
                            leave_request.employee.employee_company,
                            current_date,
                            leave_request.employee.employee_working_location
                        )
                        should_create_record = (
                            not is_holiday or 
                            leave_request.leave_policy.include_holidays
                        )
                        if should_create_record:
                            AttendanceRecord.objects.update_or_create(
                                employee=leave_request.employee,
                                date=current_date,
                                defaults={
                                    'status': 'on leave',
                                    'check_in_time': None,
                                    'check_out_time': None,
                                    'check_in_method': 'manual',
                                    'check_out_method': 'manual',
                                    'check_in_location': 'N/A',
                                    'check_out_location': 'N/A',
                                    'workhours': 0,
                                    'overtime_hours': 0,
                                    'late_minutes': 0,
                                    'notes': f'On approved leave: {leave_request.leave_policy.leave_type}',
                                }
                            )
                        current_date += timedelta(days=1)
                    
                    created_requests.append(leave_request)
            
            # Log the action
            self.log_action(
                request=request,
                action='CREATE',
                model_name='LeaveRequest',
                record_id=f'bulk-create-{company_id}',
                changes={
                    "created": len(created_requests),
                    "errors": len(errors),
                    "year": year
                }
            )
            
            return Response({
                "message": f"Bulk leave request creation completed. Created: {len(created_requests)} approved leave requests",
                "created_count": len(created_requests),
                "success_count": success_count,
                "error_count": len(errors),
                "errors": errors
            }, status=status.HTTP_201_CREATED if not errors else status.HTTP_207_MULTI_STATUS)
            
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
    
    @require_permission(['employee-leave'],['view'])
    @action(detail=False, methods=['get'])
    def fetch_employee_earned_leave_eligiblity(self, request):
        try:

            employee_id = request.user.username
            current_date = timezone.now().year
            try:
                employee = EmployeeBasicInformation.objects.get(employee_id=employee_id)
            except:
                return Response({'is_eligible':False},status=status.HTTP_200_OK)
            if abs(current_date - employee.employee_joining_date.year) >= 1:
                return Response({'is_eligible':True},status=status.HTTP_200_OK)
            else:
                return Response({'is_eligible':False},status=status.HTTP_200_OK)

        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_404_NOT_FOUND)


    @require_permission(['employee-leave'],['view'])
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

        #only show approve or rejected or pending requests
        queryset = queryset.filter(status__in=['Approved', 'Rejected', 'Pending','Cancelled'])
        
        serializer = LeaveRequestSerializer(queryset, many=True,context={'request': request})
        
        # Log the read action
        self.log_action(
            request=request,
            action='READ',
            model_name='LeaveRequest',
            record_id='my-requests'
        )
        
        return Response(serializer.data)
    
    @require_permission(['employee-leave'],['view'])
    @action(detail=True, methods=['get'])
    def fetch_request(self, request, pk=None):
        """Fetch a single leave request with detailed information for the employee"""
        try:
            # Ensure the request belongs to the current employee
            employee = request.user.employee_profile
            leave_request = get_object_or_404(LeaveRequest, pk=pk, employee=employee)
            
            serializer = LeaveRequestDetailSerializer(leave_request,context={'request': request})
            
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
    
    @require_permission(['employee-leave'],['create'])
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

        current_date = timezone.now().date()
        leave_start_date = datetime.strptime(data.get('leave_start_date'), "%Y-%m-%d").date()
        if leave_start_date < current_date:
            if not ServiceLeaveManagementUtils.check_previous_date_leave_eligibility(data.get('leave_policy')):
                return Response({'error':"You cannot take previous days leave"},status=status.HTTP_400_BAD_REQUEST)
            
        leave_policy_id = request.data.get('leave_policy')
        leave_policy = CompanyLeavePolicy.objects.get(id=leave_policy_id)

        if not leave_policy.is_active:
            return Response({'error':'Leave Policy no longer active'},status=status.HTTP_400_BAD_REQUEST)
        
        if leave_policy.include_earned_leave:
            if not ServiceLeaveManagementUtils.can_take_earned_leave(employee,leave_policy):
                return Response({'error':'You are not eligible for this leave policy'},status=status.HTTP_400_BAD_REQUEST)
        elif leave_policy.is_special_leave:
            if not ServiceLeaveManagementUtils.has_no_regular_leave_balance():
                return Response({'error':'Cannot take special leave, as other leave is available'},status=status.HTTP_400_BAD_REQUEST)
        
        serializer = LeaveRequestSerializer(data=data,context={'request': request})

        all_leave_types = CompanyLeavePolicy.objects.filter(company=employee.employee_company,is_active=True)
        for _ in all_leave_types:
            if not EmployeeLeaveBalance.objects.filter(employee=employee,year=timezone.now().year,leave_policy=_).exists():
                EmployeeLeaveBalance.objects.create(
                    employee = employee,
                    year = timezone.now().year,
                    leave_policy = _,
                    total_used_days = 0,
                    leave_balance = _.leave_days_per_year   
                )

        if serializer.is_valid():
            try:
                with transaction.atomic():
                    leave_request = serializer.save()                    
                    documents = request.FILES.getlist('documents')
                    for doc in documents:
                        LeaveRequestDocuments.objects.create(
                            leave_request = leave_request,
                            document = doc
                        )
                    try:
                        logged_in_user = EmployeeBasicInformation.objects.get(employee_id=request.user.username)
                    except:
                        logged_in_user  = None
                        
                    leave_request.created_by = logged_in_user
                    leave_request.save()

                    # Send confirmation to employee
                    link = notification_service.generate_link(f'leave-management/employee-leave?id={leave_request.pk}')
                    
                    employee_title = "Leave Request Submitted"
                    employee_notification = notification_service.create_notification(
                        title=employee_title,
                        link=link,
                        description=f"Your {leave_request.leave_policy.leave_type} leave request for {leave_request.leave_days} days has been submitted and is pending approval.",
                        company=employee.employee_company  
                    )
                    notification_service.send_to_user(employee_notification, employee.employee_id)
                    
                    # Send notifications to relevant approvers
                    employee_location = leave_request.employee.employee_working_location
                    
                    skip_deparment_head = False
                    department_heads = leave_request.get_department_head()
                    if not department_heads:
                        skip_deparment_head = True
                    # Notify department head if required
                    if leave_request.leave_policy.is_department_lead_first_signatory and not skip_deparment_head:
                        if department_heads and  leave_request.employee not in department_heads:

                            dept_head_approvals = LeaveRequestApproval.objects.filter(
                                leave_request=leave_request,
                                department_lead__isnull=False,
                                status='Pending'
                            )
                            dept_head_title = "Leave Request Required for Approval"
                            for approval in dept_head_approvals:
                                dept_head_description = f"Leave request from {leave_request.employee.employee_id} ({leave_request.employee.employee_full_name()} ) for {leave_request.leave_policy.leave_type} ({leave_request.leave_days} days, {leave_request.leave_start_date} to {leave_request.leave_end_date}) requires your approval."

                                dept_link = notification_service.generate_link(f'leave-management/leave-approval?id={approval.pk}')
                                
                                dept_head_notification = notification_service.create_notification(
                                    title=dept_head_title,
                                    link=dept_link,
                                    description=dept_head_description,
                                    company=employee.employee_company
                                )
                                notification_service.send_to_user(dept_head_notification, approval.department_lead.employee_id)
                    else:
                        # Get ALL signatories in first layer and notify them
                        first_layer_signatories = CompanyLeaveSignatoryLayer.objects.filter(
                            company_leave_policy=leave_request.leave_policy,
                            signatory_location=employee_location
                        ).order_by('signatory_layer').prefetch_related('signatories')

                        if not first_layer_signatories.exists():
                            first_layer_signatories = CompanyLeaveSignatoryLayer.objects.filter(
                                company_leave_policy=leave_request.leave_policy,
                                signatory_location__isnull=True
                            ).order_by('signatory_layer').prefetch_related('signatories')

                        # Get first layer number and notify ALL signatories in that layer
                        if first_layer_signatories.exists():
                            first_approval = LeaveRequestApproval.objects.filter(
                                leave_request=leave_request,
                                signatory_layer__isnull=False,
                                status='Pending'
                            ).order_by('signatory_layer__signatory_layer').first()
                            
                            if first_approval:
                                # Get the layer number of the first approval
                                first_layer_num = first_approval.signatory_layer.signatory_layer
                                
                                # Get ALL signatories in this first layer
                                first_layer_signatories = CompanyLeaveSignatoryLayer.objects.filter(
                                    company_leave_policy=leave_request.leave_policy,
                                    signatory_location=employee_location,
                                    signatory_layer=first_layer_num
                                ).prefetch_related('signatories')

                                if not first_layer_signatories.exists():
                                    first_layer_signatories = CompanyLeaveSignatoryLayer.objects.filter(
                                        company_leave_policy=leave_request.leave_policy,
                                        signatory_location__isnull=True,
                                        signatory_layer=first_layer_num
                                    ).prefetch_related('signatories')

                                created_approvals = LeaveRequestApproval.objects.filter(
                                    leave_request=leave_request,
                                    signatory_layer__in=first_layer_signatories,
                                    status='Pending'
                                )
                                
                                signatory_title = "Leave Request for Approval"
                                for approval in created_approvals:
                                    layer = approval.signatory_layer
                                    signatory_description = f"Leave request from {leave_request.employee.employee_id} for {leave_request.leave_policy.leave_type} ({leave_request.leave_days} days) requires your approval."

                                    signatory_link = notification_service.generate_link(f'leave-management/leave-approval?id={approval.pk}')                   
                                    signatory_notification = notification_service.create_notification(
                                        title=signatory_title,
                                        link=signatory_link,
                                        description=signatory_description,
                                        company=employee.employee_company
                                    )
                                    
                                    if approval.signatory_employee and approval.signatory_employee != leave_request.employee:
                                        notification_service.send_to_user(signatory_notification, approval.signatory_employee.employee_id)
                                    elif layer.signatory_department:
                                        department_employees = layer.signatory_department.employees.all()
                                        for dept_employee in department_employees:
                                            notification_service.send_to_user(signatory_notification, dept_employee.employee_id)
                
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
    
    @require_permission(['employee-leave'],['update'])
    @action(detail=True, methods=['put'])
    def update_request(self, request, pk=None):
        """Update an existing leave request (allowed only if pending)"""
        try:
            # Ensure the request belongs to the current employee
            employee = request.user.employee_profile
            leave_request = get_object_or_404(LeaveRequest, pk=pk, employee=employee)
            try:
                logged_in_user = EmployeeBasicInformation.objects.get(employee_id=request.user.username)
            except:
                logged_in_user  = None
                
            leave_request.created_by = logged_in_user
            leave_request.save()
            
            # Only allow updates to pending requests
            if leave_request.status != 'Pending':
                return Response(
                    {"error": f"Cannot update leave request with status '{leave_request.status}'. You may delete the request and apply for new one."},
                    status=status.HTTP_400_BAD_REQUEST
                )

            if LeaveRequestApproval.objects.filter(leave_request=leave_request,status__in=['Approved','Rejected']).exists():
                return Response(
                    {"error": f"Cannot update leave request now, as already approved by signatory layers. You may delete the request and apply for new one."},
                    status=status.HTTP_400_BAD_REQUEST
                )
            
            # Get old data for change tracking
            old_data = LeaveRequestSerializer(leave_request,context={'request': request}).data
            
            # Add employee ID to the request data
            data = request.data.copy()
            data['employee'] = employee.employee_id


            current_date = timezone.now().date()
            leave_start_date = data.get('leave_start_date')
            leave_start_date = datetime.strptime(leave_start_date, "%Y-%m-%d").date()
            if leave_start_date != leave_request.leave_start_date:
                if leave_start_date < current_date:
                    if not ServiceLeaveManagementUtils.check_previous_date_leave_eligibility(data.get('leave_policy')):
                        return Response({'error':"You cannot take previous days leave"},status=status.HTTP_400_BAD_REQUEST)
            
            leave_policy_id = data.get('leave_policy')
            leave_policy = CompanyLeavePolicy.objects.get(id=leave_policy_id)
            if leave_request.leave_policy != leave_policy:
                if not leave_policy.is_active:
                    return Response({'error':'Leave Policy no longer active'},status=status.HTTP_400_BAD_REQUEST)
                
                if leave_policy.include_earned_leave:
                    if not ServiceLeaveManagementUtils.can_take_earned_leave(leave_request.employee,leave_policy):
                        return Response({'error':'You are not eligible for this leave policy'},status=status.HTTP_400_BAD_REQUEST)
                elif leave_policy.is_special_leave:
                    if not ServiceLeaveManagementUtils.has_no_regular_leave_balance():
                        return Response({'error':'Cannot take special leave, as other leave is available'},status=status.HTTP_400_BAD_REQUEST)
            
            serializer = LeaveRequestSerializer(leave_request, data=data, partial=True,context={'request': request})
            if serializer.is_valid():
                with transaction.atomic():
                    serializer.save()
                    removed_docs = request.data.getlist('removed_docs',[])
                    for doc in removed_docs:
                        file = LeaveRequestDocuments.objects.get(pk=doc)
                        path = file.document.path
                        if os.path.isfile(path):
                            os.remove(path)
                        file.delete()
                    documents = request.FILES.getlist('documents')
                    for doc in documents:
                        LeaveRequestDocuments.objects.create(
                            leave_request=leave_request,
                            document=doc
                        )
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
    
    @require_permission(['employee-leave'],['update'])
    @action(detail=True, methods=['post'])
    def cancel_request(self, request, pk=None):
        """Cancel a leave request (only allowed if still pending)"""
        try:
            # Ensure the request belongs to the current employee
            employee = request.user.employee_profile
            leave_request = get_object_or_404(LeaveRequest, pk=pk, employee=employee)
            
            
            now = timezone.now()
            cutoff_date = leave_request.leave_start_date - timedelta(days=1)
            cutoff_datetime = timezone.make_aware(
                datetime.combine(cutoff_date, time(23, 59, 59))
            )
            
            
            if now > cutoff_datetime and not leave_request.leave_policy.allow_previous_date:
                return Response(
                    {"error": f"Cannot cancel leave request. Cancellation is only allowed until 11:59 PM on {cutoff_date.strftime('%d %B %Y')}"},
                    status=status.HTTP_400_BAD_REQUEST
                )
            
            # Get old data for change tracking
            old_data = LeaveRequestSerializer(leave_request,context={'request': request}).data
            
            with transaction.atomic():
                # Update request status

                if leave_request.status == 'Approved':
                    leave_policy = leave_request.leave_policy
                    employee_leave_balance = EmployeeLeaveBalance.objects.get(employee=leave_request.employee,year=timezone.now().year,leave_policy=leave_policy)
                    employee_leave_balance.total_used_days -= leave_request.leave_days
                    employee_leave_balance.leave_balance += leave_request.leave_days
                    employee_leave_balance.save()
                
                # Get updated data
                new_data = LeaveRequestSerializer(leave_request,context={'request': request}).data
                changes = self._get_changes(old_data, new_data)

                docs = LeaveRequestDocuments.objects.filter(leave_request=leave_request)
                for doc in docs:
                    path = doc.document.path
                    if os.path.isfile(path):
                        os.remove(path)
                    doc.delete()

                leave_request.delete()
                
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
    
    @require_permission(['employee-leave'],['view'])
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
                year=year,
                leave_policy__is_special_leave=False
            )
            balances
            
            # If no balances found for the year, try to generate them
            if not balances.exists():
                # Get company leave policies
                company = employee.employee_company
                if not company:
                    return Response({"error": "No company associated with this employee"}, status=status.HTTP_400_BAD_REQUEST)
                
                policies = CompanyLeavePolicy.objects.filter(company=company,is_active=True)
                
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
                    if not policy.is_special_leave:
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
    
    @require_permission(['employee-leave'],['view'])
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
            
            policies = CompanyLeavePolicy.objects.filter(company=company,is_active=True)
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
    
    @require_permission(['hr-leave-requests','employee-leave','leave-approval'],['view'])
    @action(detail=False, methods=['post'])
    def download_leave_request_pdf(self,request,pk=None):
        try:
            leave_request_id = request.data.get('leave_request_id')
            if not leave_request_id:
                return Response({"error": "Leave Request ID is required"}, status=status.HTTP_400_BAD_REQUEST)
            try:
                leave_request=LeaveRequest.objects.get(id=leave_request_id)
                pdf_generator = LeaveRequestPDFGenerator(request=request)
                response=pdf_generator.generate_pdf(leave_request=leave_request)
                return response
            except LeaveRequest.DoesNotExist:
                return Response({"error": "Leave Request with id not found"}, status=status.HTTP_404_NOT_FOUND)
            
        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)
        
    @require_permission(['hr-leave-requests','employee-leave','leave-approval'],['view'])
    @action(detail=False, methods=['post'])
    def download_leave_request_summary(self, request):
        try:
            selected_date = request.data.get('selected_date')
            start_date = request.data.get('start_date')
            end_date = request.data.get('end_date')
            company_id = request.data.get('company_id')
            leave_status = request.data.get('leave_status',[])
            location_ids = request.data.get('location_ids',[])

            if not leave_status:
                leave_status = ['Pending','Approved','Rejected','Cancelled']
            
            # Get company if provided
            company = None
            if company_id:
                try:
                    company = Company.objects.get(id=company_id)
                except Company.DoesNotExist:
                    return Response({"error": "Company not found"}, status=status.HTTP_404_NOT_FOUND)
            
            # Convert date strings to date objects if provided
            if selected_date:
                try:
                    selected_date = datetime.strptime(selected_date, '%Y-%m-%d').date()
                except ValueError:
                    return Response({"error": "Invalid selected_date format. Use YYYY-MM-DD"}, status=status.HTTP_400_BAD_REQUEST)
            
            if start_date:
                try:
                    start_date = datetime.strptime(start_date, '%Y-%m-%d').date()
                except ValueError:
                    return Response({"error": "Invalid start_date format. Use YYYY-MM-DD"}, status=status.HTTP_400_BAD_REQUEST)
                    
            if end_date:
                try:
                    end_date = datetime.strptime(end_date, '%Y-%m-%d').date()
                except ValueError:
                    return Response({"error": "Invalid end_date format. Use YYYY-MM-DD"}, status=status.HTTP_400_BAD_REQUEST)
            
            # Generate PDF
            pdf_generator = LeaveSummaryPDFGenerator()
            response = pdf_generator.generate_leave_summary_pdf(
                leave_status=leave_status,
                selected_date=selected_date,
                start_date=start_date,
                end_date=end_date,
                company=company, 
                location_ids=location_ids
            )
            return response
            
        except ValidationError as e:
            return Response({"error": str(e)}, status=status.HTTP_400_BAD_REQUEST)
        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)   

class LeaveReportViewSet(AuditLogMixin, viewsets.ViewSet):
    """
    ViewSet for generating leave-related reports.
    """
    permission_classes = [IsAuthenticated]
    
    @require_permission(['leave-reports'],['generate'])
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
                "requests": LeaveRequestSerializer(requests, many=True,context={'request': request}).data,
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
    
    @require_permission(['leave-reports'],['generate'])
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
                    "employee_name": f"{emp.employee_full_name()}",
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
    
    @require_permission(['leave-reports'],['generate'])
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
            policies = CompanyLeavePolicy.objects.filter(company_id=company_id,is_active=True)
            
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
        

class HREncashmentViewset(AuditLogMixin,viewsets.ViewSet):

    permission_classes = [IsAuthenticated]
    
    @require_permission(['hr-encashment'],['view'])
    @action(detail=False,methods=['get'])
    def fetch_encashment_requests(self,request):
        try:
            year = request.data.get('encashment_year',None)
            encashment_hr_utils = EncashmentHRUtils(request)
            with transaction.atomic():
                encashments = encashment_hr_utils.fetch_encashments(year)
                self.log_action(
                    request=request,
                    action='READ',
                    model_name='EncashmentRequests',
                    record_id='ALL',  
                    )
                return Response({'encashemnts':encashments},status=status.HTTP_200_OK)
        
        except Exception as e:
            return Response({'error':f'Error in fetching encashments: {str(e)}'},status=status.HTTP_400_BAD_REQUEST)
        
    @require_permission(['hr-encashment'],['create'])
    @action(detail=False,methods=['post'])
    def create_encashment(self,request):
        try:
            encashment_hr_utils = EncashmentHRUtils(request)
            with transaction.atomic():
                encashments = encashment_hr_utils.create_encashment()
                if 'error' in encashments or 'id' not in encashments:
                    return Response(encashments, status=status.HTTP_400_BAD_REQUEST)
                self.log_action(
                    request=request,
                    action='CREATE',
                    model_name='EncashmentRequests',
                    record_id=encashments['id'],  
                    )
                return Response({'success':encashments},status=status.HTTP_200_OK)
        
        except Exception as e:
            return Response({'error':f'Error in creating encashments: {str(e)}'},status=status.HTTP_400_BAD_REQUEST)
        
    @require_permission(['hr-encashment'],['update'])
    @action(detail=False,methods=['put'])
    def update_encashment(self,request,pk=None):
        try:
            encashment_hr_utils = EncashmentHRUtils(request)
            with transaction.atomic():
                encashments = encashment_hr_utils.update_encashment(pk=pk)
                self.log_action(
                    request=request,
                    action='UPDATE',
                    model_name='EncashmentRequests',
                    record_id=encashments['id'],  
                    )
                return Response({'success':encashments},status=status.HTTP_200_OK)
        
        except Exception as e:
            return Response({'error':f'Error in updating encashments: {str(e)}'},status=status.HTTP_400_BAD_REQUEST)

    @require_permission(['hr-encashment'],['delete'])
    @action(detail=False,methods=['delete'])
    def delete_encashment(self,request,pk=None):
        try:
            encashment_hr_utils = EncashmentHRUtils(request)
            with transaction.atomic():
                delete_encashment = encashment_hr_utils.delete_encashment(pk=pk)
                if delete_encashment:
                    return Response({'success':'deleted'},status=status.HTTP_200_OK)
            
        except Exception as e:
            return Response({'error':f'Error in deleting encashments: {str(e)}'},status=status.HTTP_400_BAD_REQUEST)
        
    @require_permission(['hr-encashment'],['view'])
    @action(detail=False, methods=['get'])
    def earned_leave_balance_summary(self, request):
        try:
            year = request.query_params.get('year', None)
            employee_id = request.query_params.get('employee_id', None)
            
            encashment_hr_utils = EncashmentHRUtils(request)
            with transaction.atomic():
                summary = encashment_hr_utils.earned_leave_balance_summary(year,employee_id)
                
                self.log_action(
                    request=request,
                    action='READ',
                    model_name='EmployeeLeaveBalance',
                    record_id='ALL',
                )
                return Response({'summary': summary}, status=status.HTTP_200_OK)
        except Exception as e:
            return Response({'error': f'Error fetching earned leave balance summary: {str(e)}'}, status=status.HTTP_400_BAD_REQUEST)

    @require_permission(['hr-encashment'],['view'])
    @action(detail=False, methods=['get'])
    def encashment_summary(self, request):
        try:
            year = request.query_params.get('year', None)
            employee_id = request.query_params.get('employee_id', None)
            
            encashment_hr_utils = EncashmentHRUtils(request)
            with transaction.atomic():
                result = encashment_hr_utils.encashment_summary(year,employee_id)
                
                self.log_action(
                    request=request,
                    action='READ',
                    model_name='EncashmentRequest',
                    record_id='ALL',
                )
                
                return Response({'summary': result}, status=status.HTTP_200_OK)
            
        except Exception as e:
            return Response({'error': f'Error fetching encashment summary: {str(e)}'}, status=status.HTTP_400_BAD_REQUEST)
    
    @require_permission(['hr-encashment'],['view'])
    @action(detail=False,methods=['get'])
    def fetch_employees(self,request):
        try:
            encashment_hr_utils = EncashmentHRUtils(request)
            with transaction.atomic():
                employee_data = encashment_hr_utils.fetch_all_employee()
                self.log_action(
                    request=request,
                    action='READ',
                    model_name='EmployeeBasicInformation',
                    record_id='all'
                )
                return Response(employee_data,status=status.HTTP_200_OK)
        except Exception as e:
            return Response({'error': f'Error fetching employee: {str(e)}'}, status=status.HTTP_400_BAD_REQUEST)
        
class EmployeeEncashmentViewset(AuditLogMixin,viewsets.ViewSet):

    permission_classes = [IsAuthenticated]

    @require_permission(['employee-encashment'],['view'])
    @action(detail=False,methods=['get'])
    def my_earned_leave_balance(self,request):
        try:
            encashment_utils = EncashmentUtils(request)
            my_earned_leave_balance = encashment_utils.fetch_my_earned_leave_balance()
            self.log_action(
                request=request,
                action='READ',
                model_name='EmployeeLeaveBalance',
                record_id='ALL',  
                )
            return Response({'earned_leave_balance':my_earned_leave_balance},status=status.HTTP_200_OK)
        except Exception as e:
            return Response({'error':f'Error in fetching my earned leave balance: {str(e)}'},status=status.HTTP_400_BAD_REQUEST)
    
    @require_permission(['employee-encashment'],['view'])
    @action(detail=False,methods=['get'])
    def my_encashment_requests(self,request):
        try:
            
            encashment_utils = EncashmentUtils(request)
            my_encashments = encashment_utils.fetch_my_encashment_requests()
            self.log_action(
                request=request,
                action='READ',
                model_name='EncashmentRequest',
                record_id='ALL',  
                )
            return Response(my_encashments,status=status.HTTP_200_OK)

        except Exception as e:
            return Response({'error':f'Error in fetching my encashment requests: {str(e)}'},status=status.HTTP_400_BAD_REQUEST)
    
    @require_permission(['employee-encashment'],['create'])
    @action(detail=False, methods=['post'])
    def create_encashment_request(self, request):
        try:
            encashment_utils = EncashmentUtils(request)
            with transaction.atomic():
                create_data = encashment_utils.create_encashment_request()
                if 'error' in create_data or 'id' not in create_data:
                    return Response(create_data, status=status.HTTP_400_BAD_REQUEST)
                
                self.log_action(
                    request=request,
                    action='CREATE',
                    model_name='EncashmentRequest',
                    record_id=str(create_data['id']),  
                )
                
            return Response(create_data, status=status.HTTP_201_CREATED)
            
        except Exception as e:
            return Response(
                {'error': f'Error creating encashment request: {str(e)}'}, 
                status=status.HTTP_400_BAD_REQUEST
            )
    
    @require_permission(['employee-encashment'],['update'])
    @action(detail=True, methods=['put'])
    def update_encashment_request(self, request,pk=None):
        try:
            encashment_utils = EncashmentUtils(request)
            with transaction.atomic():
                update_data = encashment_utils.update_encashment_request(pk)
                if 'error' in update_data or 'id' not in update_data:
                    return Response(update_data, status=status.HTTP_400_BAD_REQUEST)
                
                self.log_action(
                    request=request,
                    action='UPDATE',
                    model_name='EncashmentRequest',
                    record_id=str(update_data['id']),  
                )
                
            return Response(update_data, status=status.HTTP_201_CREATED)
            
        except Exception as e:
            return Response(
                {'error': f'Error updating encashment request: {str(e)}'}, 
                status=status.HTTP_400_BAD_REQUEST
            )
        
    @require_permission(['employee-encashment'],['delete'])
    @action(detail=True,methods=['put'])
    def cancel_encashment_request(self,request,pk=None):
        try:
            encashment_utils = EncashmentUtils(request)
            with transaction.atomic():
                cancel_data = encashment_utils.cancel_encashment_request(pk)
                if 'error' in cancel_data or 'id' not in cancel_data:
                    return Response(cancel_data, status=status.HTTP_400_BAD_REQUEST)
                self.log_action(
                    request=request,
                    action='CANCEL',
                    model_name='EncashmentRequest',
                    record_id=str(cancel_data['id']),  
                )
            return Response(cancel_data, status=status.HTTP_200_OK)
        except Exception as e:
            return Response({'error': f'Error deleting encashment request: {str(e)}'}, status=status.HTTP_400_BAD_REQUEST)
      
class EncashmentSignatoryLayerViewset(AuditLogMixin,viewsets.ModelViewSet):

    permission_classes = [IsAuthenticated]

    @require_permission(['encashment-signatory-layers'],['create'])
    @action(detail=False, methods=['post'])
    def create_encashment_signatory_layer(self, request):
        try:
            encashment_signatory_utils = EncashmentSignatoryUtils(request)

            with transaction.atomic():
                create_data = encashment_signatory_utils.create_encashment_signatory()

                if 'error' in create_data or 'id' not in create_data:
                    return Response(create_data, status=status.HTTP_400_BAD_REQUEST)
                
                self.log_action(
                    request=request,
                    action='CREATE',
                    model_name='EncashmentSignatoryLayer',
                    record_id=str(create_data['id']), 
                )

                return Response(create_data, status=status.HTTP_201_CREATED)

        except Exception as e:
            return Response(
                {'error': f"Error creating encashment signatory layer: {str(e)}"},
                status=status.HTTP_400_BAD_REQUEST
            )
    
    @require_permission(['encashment-signatory-layers'],['update'])
    @action(detail=True, methods=['patch'])
    def update_encashment_signatory_layer(self, request, pk=None):
        try:
            encashment_signatory_utils = EncashmentSignatoryUtils(request)

            with transaction.atomic():
                update_data = encashment_signatory_utils.update_encashment_signatory(pk)

                if 'error' in update_data or 'id' not in update_data:
                    return Response(update_data, status=status.HTTP_400_BAD_REQUEST)
                
                self.log_action(
                    request=request,
                    action='UPDATE',
                    model_name='EncashmentSignatoryLayer',
                    record_id=str(update_data['id']),
                )

                return Response(update_data, status=status.HTTP_200_OK)

        except Exception as e:
            return Response(
                {'error': f"Error updating encashment signatory layer: {str(e)}"},
                status=status.HTTP_400_BAD_REQUEST
            )

    @require_permission(['encashment-signatory-layers'],['delete'])
    @action(detail=True, methods=['delete'])
    def delete_encashment_signatory_layer(self, request, pk=None):
        try:
            encashment_signatory_utils = EncashmentSignatoryUtils(request)
            with transaction.atomic():
                delete_data = encashment_signatory_utils.delete_encashment_signatory(pk)

                if 'error' in delete_data:
                    return Response(delete_data, status=status.HTTP_404_NOT_FOUND)

                self.log_action(
                    request=request,
                    action='DELETE',
                    model_name='EncashmentSignatoryLayer',
                    record_id=str(pk),
                )

                return Response(delete_data, status=status.HTTP_200_OK)

        except Exception as e:
            return Response(
                {'error': f"Error deleting encashment signatory layer: {str(e)}"},
                status=status.HTTP_400_BAD_REQUEST
            )


    @require_permission(['encashment-signatory-layers'],['view'])
    @action(detail=True, methods=['get'])
    def get_individual_signatory_layer(self, request, pk=None):
        try:
            encashment_signatory_utils = EncashmentSignatoryUtils(request)
            get_data = encashment_signatory_utils.get_individual_signatory(pk)

            if 'error' in get_data:
                return Response(get_data, status=status.HTTP_404_NOT_FOUND)

            return Response(get_data, status=status.HTTP_200_OK)

        except Exception as e:
            return Response(
                {'error': f"Error retrieving encashment signatory layer: {str(e)}"},
                status=status.HTTP_400_BAD_REQUEST
            )


    @require_permission(['encashment-signatory-layers'],['view'])
    @action(detail=False, methods=['get'])
    def get_all_signatory_layers(self, request):
        try:
            encashment_signatory_utils = EncashmentSignatoryUtils(request)
            all_data = encashment_signatory_utils.get_all_signatory()

            if 'error' in all_data:
                return Response(all_data, status=status.HTTP_400_BAD_REQUEST)

            return Response(all_data, status=status.HTTP_200_OK)

        except Exception as e:
            return Response(
                {'error': f"Error retrieving all encashment signatory layers: {str(e)}"},
                status=status.HTTP_400_BAD_REQUEST
            )

class EmployeeEncashmentApprovalViewset(AuditLogMixin,viewsets.ViewSet):

    permission_classes = [IsAuthenticated]

    @require_permission(['encashment-approval'],['view'])
    @action(detail=False,methods=['get'])
    def fetch_signatory_requests(self,request):
        try:
            encashment_utils = EncashmentUtils(request)
            self.log_action(
                request=request,
                action='READ',
                model_name='EncashmentApproval',
                record_id='ALL',
            )
            fetch = encashment_utils.fetch_signatory_approvals()
        
            if isinstance(fetch, Response):
                return fetch
            
            return Response(fetch, status=status.HTTP_200_OK)
        
        except Exception as e:
            return Response({'error': f'Error fetching enashment signatory approval list: {str(e)}'}, status=status.HTTP_400_BAD_REQUEST)
    
    @require_permission(['encashment-approval'],['override'])
    @action(detail=False,methods=['get'])
    def fetch_can_override(self,request):
        try:
            encashment_utils = EncashmentUtils(request)
            self.log_action(
                request=request,
                action='READ',
                record_id='ALL',
                model_name='EncashmentApproval',
            )
            if encashment_utils.can_override():
                return Response({'can_override':'true'},status=status.HTTP_200_OK)
            return Response({'can_override':'false'},status=status.HTTP_200_OK)
        except Exception as e:
            return Response({'error': f'Error determining can override or not: {str(e)}'}, status=status.HTTP_400_BAD_REQUEST)
        
    @require_permission(['encashment-approval'],['approve','reject'])
    @action(detail=True,methods=['get'])
    def can_approve_or_reject(self,request,pk=None):
        try:
            encashment_utils = EncashmentUtils(request)
            can_approve_or_reject = encashment_utils.can_approve_or_reject(pk)
            if can_approve_or_reject:
                return Response({'success':'true'},status=status.HTTP_200_OK)
            else:
                return Response({'success':'false'},status=status.HTTP_200_OK)
        except Exception as e:
            return Response({'error': f'Error processing can approve or can reject: {str(e)}'}, status=status.HTTP_400_BAD_REQUEST)
    
    @require_permission(['encashment-approval'],['approve'])
    @action(detail=True,methods=['post'])
    def approve(self,request,pk=None):
        try:
            encashment_utils = EncashmentUtils(request)
            with transaction.atomic():
                result = encashment_utils.approve_encashment_request(pk)
                self.log_action(
                    request=request,
                    action='READ',
                    model_name='EncashmentApproval',
                    record_id=str(pk)
                )
                if isinstance(result, Response):
                    return result
                if result:
                    return Response({'success':f'Layer Approved'},status=status.HTTP_200_OK)
                else:
                    return Response({'error':f'Layer could not be Approved'},status=status.HTTP_400_BAD_REQUEST)
        except Exception as e:
            return Response({'error': f'Error approving encashment: {str(e)}'}, status=status.HTTP_400_BAD_REQUEST)
    
    @require_permission(['encashment-approval'],['reject'])
    @action(detail=True,methods=['post'])
    def reject(self,request,pk=None):
        try:
            encashment_utils = EncashmentUtils(request)
            with transaction.atomic():
                result = encashment_utils.reject_encashment_request(pk)
                self.log_action(
                    request=request,
                    action='READ',
                    model_name='EncashmentApproval',
                    record_id=str(pk)
                )
                if isinstance(result, Response):
                    return result
                if result:
                    return Response({'success':f'Layer Rejected'},status=status.HTTP_200_OK)
                else:
                    return Response({'error':f'Layer could not be Rejected'},status=status.HTTP_400_BAD_REQUEST)
        except Exception as e:
            return Response({'error': f'Error rejecting encashment: {str(e)}'}, status=status.HTTP_400_BAD_REQUEST)
    
    @require_permission(['encashment-approval'],['override'])
    @action(detail=True,methods=['post'])
    def override(self,request,pk=None):
        try:
            encashment_utils = EncashmentUtils(request)
            with transaction.atomic():
                result = encashment_utils.override_encashment_request_by_highest_layer(pk)
                self.log_action(
                    request=request,
                    action='READ',
                    model_name='EncashmentApproval',
                    record_id=str(pk)
                )
                if isinstance(result, Response):
                    return result
                if result:
                    return Response({'success':f'Override successful'},status=status.HTTP_200_OK)
                else:
                    return Response({'error':f'Override failed'},status=status.HTTP_400_BAD_REQUEST)
        except Exception as e:
            return Response({'error': f'Error overriding encashment: {str(e)}'}, status=status.HTTP_400_BAD_REQUEST)
    

        

