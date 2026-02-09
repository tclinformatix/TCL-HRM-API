from service_leave_management.audit_utils import AuditLogMixin
from rest_framework import viewsets, status
from rest_framework.permissions import IsAuthenticated
from manage_permissions.manage_permission_decorators import require_permission
from rest_framework.decorators import action
from django.db import transaction
from ....utils._utils_loan.utils_loan_creation_workflow import LoanUtils
from rest_framework.response import Response

class LoanApprovalViewset(AuditLogMixin,viewsets.ViewSet):

    permission_classes = [IsAuthenticated]

    @require_permission(['loan-approval'],['view'])
    @action(detail=False,methods=['get'])
    def fetch_signatory_requests(self,request):
        try:
            loan_utils = LoanUtils(request)
            self.log_action(
                request=request,
                action='READ',
                model_name='LoanApprovalLayer',
                record_id='ALL',
            )
            fetch = loan_utils.fetch_signatory_approvals()
        
            if isinstance(fetch, Response):
                return fetch
            
            return Response(fetch, status=status.HTTP_200_OK)
        
        except Exception as e:
            return Response({'error': f'Error fetching loan signatory approval list: {str(e)}'}, status=status.HTTP_400_BAD_REQUEST)
    
    @require_permission(['loan-approval'],['view'])
    @action(detail=True,methods=['get'])
    def fetch_request(self,request,pk=None):
        try:
            loan_utils = LoanUtils(request)
            self.log_action(
                request=request,
                action='READ',
                model_name='LoanApprovalLayer',
                record_id=str(pk),
            )
            fetch = loan_utils.fetch_a_signatory_approval(pk)
        
            if isinstance(fetch, Response):
                return fetch
            
            return Response(fetch, status=status.HTTP_200_OK)
        
        except Exception as e:
            return Response({'error': f'Error fetching loan approval list: {str(e)}'}, status=status.HTTP_400_BAD_REQUEST)
    
    @require_permission(['loan-approval'],['override'])
    @action(detail=False,methods=['get'])
    def fetch_can_override(self,request):
        try:
            loan_utils = LoanUtils(request)
            self.log_action(
                request=request,
                action='READ',
                record_id='ALL',
                model_name='LoanApprovalLayer',
            )
            if loan_utils.can_override():
                return Response({'can_override':'true'},status=status.HTTP_200_OK)
            return Response({'can_override':'false'},status=status.HTTP_200_OK)
        except Exception as e:
            return Response({'error': f'Error determining can override or not: {str(e)}'}, status=status.HTTP_400_BAD_REQUEST)
        
    @require_permission(['loan-approval'],['approve','reject'])
    @action(detail=True,methods=['get'])
    def can_approve_or_reject(self,request,pk=None):
        try:
            loan_utils = LoanUtils(request)
            can_approve_or_reject = loan_utils.can_approve_or_reject(pk)
            self.log_action(
                request=request,
                action='READ',
                record_id=str(pk),
                model_name='LoanApprovalLayer',
            )
            if can_approve_or_reject:
                return Response({'success':'true'},status=status.HTTP_200_OK)
            else:
                return Response({'success':'false'},status=status.HTTP_200_OK)
        except Exception as e:
            return Response({'error': f'Error processing can approve or can reject: {str(e)}'}, status=status.HTTP_400_BAD_REQUEST)
    
    @require_permission(['loan-approval'],['approve'])
    @action(detail=True,methods=['post'])
    def approve(self,request,pk=None):
        try:
            loan_utils = LoanUtils(request)
            with transaction.atomic():
                result = loan_utils.approve_loan(pk)
                self.log_action(
                    request=request,
                    action='UPDATE',
                    model_name='LoanApprovalLayer',
                    record_id=str(pk)
                )
                if isinstance(result, Response):
                    return result
                if result:
                    return Response({'success':f'Layer Approved'},status=status.HTTP_200_OK)
                else:
                    return Response({'error':f'Layer could not be Approved'},status=status.HTTP_400_BAD_REQUEST)
        except Exception as e:
            return Response({'error': f'Error approving loan: {str(e)}'}, status=status.HTTP_400_BAD_REQUEST)
    
    @require_permission(['loan-approval'],['reject'])
    @action(detail=True,methods=['post'])
    def reject(self,request,pk=None):
        try:
            loan_utils = LoanUtils(request)
            with transaction.atomic():
                result = loan_utils.reject_loan(pk)
                self.log_action(
                    request=request,
                    action='UPDATE',
                    model_name='LoanApprovalLayer',
                    record_id=str(pk)
                )
                if isinstance(result, Response):
                    return result
                if result:
                    return Response({'success':f'Layer Rejected'},status=status.HTTP_200_OK)
                else:
                    return Response({'error':f'Layer could not be Rejected'},status=status.HTTP_400_BAD_REQUEST)
        except Exception as e:
            return Response({'error': f'Error rejecting loan: {str(e)}'}, status=status.HTTP_400_BAD_REQUEST)
    
    @require_permission(['loan-approval'],['override'])
    @action(detail=True,methods=['post'])
    def override(self,request,pk=None):
        try:
            loan_utils = LoanUtils(request)
            with transaction.atomic():
                result = loan_utils.override_loan_by_highest_layer(pk)
                self.log_action(
                    request=request,
                    action='UPDATE',
                    model_name='LoanApprovalLayer',
                    record_id=str(pk)
                )
                if isinstance(result, Response):
                    return result
                if result:
                    return Response({'success':f'Override successful'},status=status.HTTP_200_OK)
                else:
                    return Response({'error':f'Override failed'},status=status.HTTP_400_BAD_REQUEST)
        except Exception as e:
            return Response({'error': f'Error overriding loan: {str(e)}'}, status=status.HTTP_400_BAD_REQUEST)
        
    @require_permission(['loan-approval'],['update'])
    @action(detail=True,methods=['get'])
    def can_update(self,request,pk=None):
        try:
            loan_utils = LoanUtils(request)
            with transaction.atomic():
                result = loan_utils.can_update_loan_in_signatory(pk)
                self.log_action(
                    request=request,
                    action='UPDATE',
                    model_name='LoanApprovalLayer',
                    record_id=str(pk)
                )
                if result:
                    return Response({'success':'true'},status=status.HTTP_200_OK)
                else:
                    return Response({'error':'false'},status=status.HTTP_200_OK)
        except Exception as e:
            return Response({'error': f'Error checking if loan can be updated in signatory layer: {str(e)}'}, status=status.HTTP_400_BAD_REQUEST)
        
    @require_permission(['loan-approval'],['update'])
    @action(detail=True,methods=['put'])
    def update_loan_in_signatory(self,request,pk=None):
        try:
            loan_utils = LoanUtils(request)
            with transaction.atomic():
                result = loan_utils.update_loan_in_signatory(pk)
                if 'error' in result or 'id' not in result:
                    return Response(result, status=status.HTTP_400_BAD_REQUEST)
                self.log_action(
                    request=request,
                    action='UPDATE',
                    model_name='EmployeeLoanApprovalLayer',
                    record_id=str(pk)
                )
                return Response(result,status=status.HTTP_200_OK)
        except Exception as e:
            return Response({'error': f'Error checking if employee loan can be updated in signatory layer: {str(e)}'}, status=status.HTTP_400_BAD_REQUEST)