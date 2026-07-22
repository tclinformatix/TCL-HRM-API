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