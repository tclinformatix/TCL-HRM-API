from service_leave_management.audit_utils import AuditLogMixin
from rest_framework import viewsets, status
from rest_framework.permissions import IsAuthenticated
from manage_permissions.manage_permission_decorators import require_permission
from rest_framework.decorators import action
from django.db import transaction
from ..utils.employee_working_location_transfer_creation_workflow_utils import EmployeeWorkingLocationTransferUtils
from rest_framework.response import Response



class EmployeeWorkingLocationTransferApprovalViewset(AuditLogMixin,viewsets.ViewSet):

    permission_classes = [IsAuthenticated]

    @require_permission(['employee-working-location-transfer-approval'],['view'])
    @action(detail=False,methods=['get'])
    def fetch_signatory_requests(self,request):
        try:
            employee_working_location_transfer_utils = EmployeeWorkingLocationTransferUtils(request)
            self.log_action(
                request=request,
                action='READ',
                model_name='EmployeeWorkingLocationTransferApprovalLayer',
                record_id='ALL',
            )
            fetch = employee_working_location_transfer_utils.fetch_signatory_approvals()
        
            if isinstance(fetch, Response):
                return fetch
            
            return Response(fetch, status=status.HTTP_200_OK)
        
        except Exception as e:
            return Response({'error': f'Error fetching employee working location transfer signatory approval list: {str(e)}'}, status=status.HTTP_400_BAD_REQUEST)
    
    @require_permission(['employee-working-location-transfer-approval'],['view'])
    @action(detail=True,methods=['get'])
    def fetch_request(self,request,pk=None):
        try:
            employee_working_location_transfer_utils = EmployeeWorkingLocationTransferUtils(request)
            self.log_action(
                request=request,
                action='READ',
                model_name='EmployeeWorkingLocationTransferApprovalLayer',
                record_id=str(pk),
            )
            fetch = employee_working_location_transfer_utils.fetch_a_signatory_approval(pk)
        
            if isinstance(fetch, Response):
                return fetch
            
            return Response(fetch, status=status.HTTP_200_OK)
        
        except Exception as e:
            return Response({'error': f'Error fetching employee working location transfer signatory approval list: {str(e)}'}, status=status.HTTP_400_BAD_REQUEST)
    
    @require_permission(['employee-working-location-transfer-approval'],['override'])
    @action(detail=False,methods=['get'])
    def fetch_can_override(self,request):
        try:
            employee_working_location_transfer_utils = EmployeeWorkingLocationTransferUtils(request)
            self.log_action(
                request=request,
                action='READ',
                record_id='ALL',
                model_name='EmployeeWorkingLocationTransferApprovalLayer',
            )
            if employee_working_location_transfer_utils.can_override():
                return Response({'can_override':'true'},status=status.HTTP_200_OK)
            return Response({'can_override':'false'},status=status.HTTP_200_OK)
        except Exception as e:
            return Response({'error': f'Error determining can override or not: {str(e)}'}, status=status.HTTP_400_BAD_REQUEST)
        
    @require_permission(['employee-working-location-transfer-approval'],['approve','reject'])
    @action(detail=True,methods=['get'])
    def can_approve_or_reject(self,request,pk=None):
        try:
            employee_working_location_transfer_utils = EmployeeWorkingLocationTransferUtils(request)
            can_approve_or_reject = employee_working_location_transfer_utils.can_approve_or_reject(pk)
            self.log_action(
                request=request,
                action='READ',
                record_id=str(pk),
                model_name='EmployeeWorkingLocationTransferApprovalLayer',
            )
            if can_approve_or_reject:
                return Response({'success':'true'},status=status.HTTP_200_OK)
            else:
                return Response({'success':'false'},status=status.HTTP_400_BAD_REQUEST)
        except Exception as e:
            return Response({'error': f'Error processing can approve or can reject: {str(e)}'}, status=status.HTTP_400_BAD_REQUEST)
    
    @require_permission(['employee-working-location-transfer-approval'],['approve'])
    @action(detail=True,methods=['post'])
    def approve(self,request,pk=None):
        try:
            employee_working_location_transfer_utils = EmployeeWorkingLocationTransferUtils(request)
            with transaction.atomic():
                result = employee_working_location_transfer_utils.approve_transfer_request(pk)
                self.log_action(
                    request=request,
                    action='UPDATE',
                    model_name='EmployeeWorkingLocationTransferApprovalLayer',
                    record_id=str(pk)
                )
                if isinstance(result, Response):
                    return result
                if result:
                    return Response({'success':f'Layer Approved'},status=status.HTTP_200_OK)
                else:
                    return Response({'error':f'Layer could not be Approved'},status=status.HTTP_400_BAD_REQUEST)
        except Exception as e:
            return Response({'error': f'Error approving employee working location transfer: {str(e)}'}, status=status.HTTP_400_BAD_REQUEST)
    
    @require_permission(['employee-working-location-transfer-approval'],['reject'])
    @action(detail=True,methods=['post'])
    def reject(self,request,pk=None):
        try:
            employee_working_location_transfer_utils = EmployeeWorkingLocationTransferUtils(request)
            with transaction.atomic():
                result = employee_working_location_transfer_utils.reject_transfer_request(pk)
                self.log_action(
                    request=request,
                    action='UPDATE',
                    model_name='EmployeeWorkingLocationTransferApprovalLayer',
                    record_id=str(pk)
                )
                if isinstance(result, Response):
                    return result
                if result:
                    return Response({'success':f'Layer Rejected'},status=status.HTTP_200_OK)
                else:
                    return Response({'error':f'Layer could not be Rejected'},status=status.HTTP_400_BAD_REQUEST)
        except Exception as e:
            return Response({'error': f'Error rejecting employee working location transfer: {str(e)}'}, status=status.HTTP_400_BAD_REQUEST)
    
    @require_permission(['employee-working-location-transfer-approval'],['override'])
    @action(detail=True,methods=['post'])
    def override(self,request,pk=None):
        try:
            employee_working_location_transfer_utils = EmployeeWorkingLocationTransferUtils(request)
            with transaction.atomic():
                result = employee_working_location_transfer_utils.override_transfer_request_by_highest_layer(pk)
                self.log_action(
                    request=request,
                    action='UPDATE',
                    model_name='EmployeeWorkingLocationTransferApprovalLayer',
                    record_id=str(pk)
                )
                if isinstance(result, Response):
                    return result
                if result:
                    return Response({'success':f'Override successful'},status=status.HTTP_200_OK)
                else:
                    return Response({'error':f'Override failed'},status=status.HTTP_400_BAD_REQUEST)
        except Exception as e:
            return Response({'error': f'Error overriding employee working location transfer: {str(e)}'}, status=status.HTTP_400_BAD_REQUEST)