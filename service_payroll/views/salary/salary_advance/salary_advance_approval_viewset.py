from service_leave_management.audit_utils import AuditLogMixin
from rest_framework import viewsets, status
from rest_framework.permissions import IsAuthenticated
from manage_permissions.manage_permission_decorators import require_permission
from rest_framework.decorators import action
from django.db import transaction
from ....utils.utils_salary_advance.utils_salary_advance_creation_workflow import SalaryAdvanceUtils
from rest_framework.response import Response

class SalaryAdvanceApprovalViewset(AuditLogMixin,viewsets.ViewSet):

    permission_classes = [IsAuthenticated]

    @require_permission(['salary-advance-approval'],['view'])
    @action(detail=False,methods=['get'])
    def fetch_signatory_requests(self,request):
        try:
            salary_advance_utils = SalaryAdvanceUtils(request)
            self.log_action(
                request=request,
                action='READ',
                model_name='SalaryAdvanceApprovalLayer',
                record_id='ALL',
            )
            fetch = salary_advance_utils.fetch_signatory_approvals()
        
            if isinstance(fetch, Response):
                return fetch
            
            return Response(fetch, status=status.HTTP_200_OK)
        
        except Exception as e:
            return Response({'error': f'Error fetching salary advance signatory approval list: {str(e)}'}, status=status.HTTP_400_BAD_REQUEST)
    
    @require_permission(['salary-advance-approval'],['view'])
    @action(detail=True,methods=['get'])
    def fetch_request(self,request,pk=None):
        try:
            salary_advance_utils = SalaryAdvanceUtils(request)
            self.log_action(
                request=request,
                action='READ',
                model_name='SalaryAdvanceApprovalLayer',
                record_id=str(pk),
            )
            fetch = salary_advance_utils.fetch_a_signatory_approval(pk)
        
            if isinstance(fetch, Response):
                return fetch
            
            return Response(fetch, status=status.HTTP_200_OK)
        
        except Exception as e:
            return Response({'error': f'Error fetching salary advance approval list: {str(e)}'}, status=status.HTTP_400_BAD_REQUEST)
    
    @require_permission(['salary-advance-approval'],['override'])
    @action(detail=False,methods=['get'])
    def fetch_can_override(self,request):
        try:
            salary_advance_utils = SalaryAdvanceUtils(request)
            self.log_action(
                request=request,
                action='READ',
                record_id='ALL',
                model_name='SalaryAdvanceApprovalLayer',
            )
            if salary_advance_utils.can_override():
                return Response({'can_override':'true'},status=status.HTTP_200_OK)
            return Response({'can_override':'false'},status=status.HTTP_200_OK)
        except Exception as e:
            return Response({'error': f'Error determining can override or not: {str(e)}'}, status=status.HTTP_400_BAD_REQUEST)
        
    @require_permission(['salary-advance-approval'],['approve','reject'])
    @action(detail=True,methods=['get'])
    def can_approve_or_reject(self,request,pk=None):
        try:
            salary_advance_utils = SalaryAdvanceUtils(request)
            can_approve_or_reject = salary_advance_utils.can_approve_or_reject(pk)
            self.log_action(
                request=request,
                action='READ',
                record_id=str(pk),
                model_name='SalaryAdvanceApprovalLayer',
            )
            if can_approve_or_reject:
                return Response({'success':'true'},status=status.HTTP_200_OK)
            else:
                return Response({'success':'false'},status=status.HTTP_400_BAD_REQUEST)
        except Exception as e:
            return Response({'error': f'Error processing can approve or can reject: {str(e)}'}, status=status.HTTP_400_BAD_REQUEST)
    
    @require_permission(['salary-advance-approval'],['approve'])
    @action(detail=True,methods=['post'])
    def approve(self,request,pk=None):
        try:
            salary_advance_utils = SalaryAdvanceUtils(request)
            with transaction.atomic():
                result = salary_advance_utils.approve_salary_advance(pk)
                self.log_action(
                    request=request,
                    action='UPDATE',
                    model_name='SalaryAdvanceApprovalLayer',
                    record_id=str(pk)
                )
                if isinstance(result, Response):
                    return result
                if result:
                    return Response({'success':f'Layer Approved'},status=status.HTTP_200_OK)
                else:
                    return Response({'error':f'Layer could not be Approved'},status=status.HTTP_400_BAD_REQUEST)
        except Exception as e:
            return Response({'error': f'Error approving salary advance: {str(e)}'}, status=status.HTTP_400_BAD_REQUEST)
    
    @require_permission(['salary-advance-approval'],['reject'])
    @action(detail=True,methods=['post'])
    def reject(self,request,pk=None):
        try:
            salary_advance_utils = SalaryAdvanceUtils(request)
            with transaction.atomic():
                result = salary_advance_utils.reject_salary_advance(pk)
                self.log_action(
                    request=request,
                    action='UPDATE',
                    model_name='SalaryAdvanceApprovalLayer',
                    record_id=str(pk)
                )
                if isinstance(result, Response):
                    return result
                if result:
                    return Response({'success':f'Layer Rejected'},status=status.HTTP_200_OK)
                else:
                    return Response({'error':f'Layer could not be Rejected'},status=status.HTTP_400_BAD_REQUEST)
        except Exception as e:
            return Response({'error': f'Error rejecting salary advance: {str(e)}'}, status=status.HTTP_400_BAD_REQUEST)
    
    @require_permission(['salary-advance-approval'],['override'])
    @action(detail=True,methods=['post'])
    def override(self,request,pk=None):
        try:
            salary_advance_utils = SalaryAdvanceUtils(request)
            with transaction.atomic():
                result = salary_advance_utils.override_salary_advance_by_highest_layer(pk)
                self.log_action(
                    request=request,
                    action='UPDATE',
                    model_name='SalaryAdvanceApprovalLayer',
                    record_id=str(pk)
                )
                if isinstance(result, Response):
                    return result
                if result:
                    return Response({'success':f'Override successful'},status=status.HTTP_200_OK)
                else:
                    return Response({'error':f'Override failed'},status=status.HTTP_400_BAD_REQUEST)
        except Exception as e:
            return Response({'error': f'Error overriding salary advance: {str(e)}'}, status=status.HTTP_400_BAD_REQUEST)
        
    @require_permission(['salary-advance-approval'],['update'])
    @action(detail=True,methods=['get'])
    def can_update(self,request,pk=None):
        try:
            salary_advance_utils = SalaryAdvanceUtils(request)
            with transaction.atomic():
                result = salary_advance_utils.can_update_salary_advance_in_signatory(pk)
                self.log_action(
                    request=request,
                    action='UPDATE',
                    model_name='SalaryAdvanceApprovalLayer',
                    record_id=str(pk)
                )
                if result:
                    return Response({'success':'true'},status=status.HTTP_200_OK)
                else:
                    return Response({'error':'false'},status=status.HTTP_400_BAD_REQUEST)
        except Exception as e:
            return Response({'error': f'Error checking if salary advance can be updated in signatory layer: {str(e)}'}, status=status.HTTP_400_BAD_REQUEST)
        
    @require_permission(['salary-advance-approval'],['update'])
    @action(detail=True,methods=['put'])
    def update_salary_advance_in_signatory(self,request,pk=None):
        try:
            salary_advance_utils = SalaryAdvanceUtils(request)
            with transaction.atomic():
                result = salary_advance_utils.update_salary_advance_request_in_signatory(pk)
                if 'error' in result or 'id' not in result:
                    return Response(result, status=status.HTTP_400_BAD_REQUEST)
                self.log_action(
                    request=request,
                    action='UPDATE',
                    model_name='SalaryAdvanceApprovalLayer',
                    record_id=str(pk)
                )
                return Response(result,status=status.HTTP_200_OK)
        except Exception as e:
            return Response({'error': f'Error checking if salary advance can be updated in signatory layer: {str(e)}'}, status=status.HTTP_400_BAD_REQUEST)