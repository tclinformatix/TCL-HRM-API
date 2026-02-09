from service_leave_management.audit_utils import AuditLogMixin
from rest_framework import viewsets, status
from rest_framework.permissions import IsAuthenticated
from manage_permissions.manage_permission_decorators import require_permission
from rest_framework.decorators import action
from service_payroll.utils._utils_loan.utils_loan_settings import LoanSettingsUtils
from django.db import transaction

from rest_framework.response import Response

class LoanSettingsViewset(AuditLogMixin,viewsets.ViewSet):

    permission_classes = [IsAuthenticated]

    @require_permission(['loan-settings'],['view'])
    @action(detail=False,methods=['get'])
    def fetch_utils(self,request):
        try:
            loan_settings_utils = LoanSettingsUtils(request)
            self.log_action(
                request=request,
                action='READ',
                model_name='LoanSettings',
                record_id='ALL',
            )
            fetch_utils = loan_settings_utils.fetch_utils()
            if 'error' in fetch_utils:
                return Response(fetch_utils, status=status.HTTP_400_BAD_REQUEST)
            return Response(fetch_utils, status=status.HTTP_200_OK)
        
        except Exception as e:
            return Response({'error': f'Error fetching loan settings utils: {str(e)}'}, status=status.HTTP_400_BAD_REQUEST)

    @require_permission(['loan-settings'],['view'])
    @action(detail=False,methods=['get'])
    def fetch_loan_settings(self,request):
        try:
            loan_settings_utils = LoanSettingsUtils(request)
            self.log_action(
                request=request,
                action='READ',
                model_name='LoanSettings',
                record_id='ALL',
            )
            fetch = loan_settings_utils.fetch_loan_settings()
            if 'error' in fetch:
                return Response(fetch, status=status.HTTP_400_BAD_REQUEST)
            return Response(fetch, status=status.HTTP_200_OK)
        
        except Exception as e:
            return Response({'error': f'Error fetching loan settings: {str(e)}'}, status=status.HTTP_400_BAD_REQUEST)
        
    @require_permission(['loan-settings'],['create'])
    @action(detail=False,methods=['post'])
    def create_loan_settings(self,request):
        try:
            loan_settings_utils = LoanSettingsUtils(request)
            with transaction.atomic():
                create_data = loan_settings_utils.create_loan_settings()
                if 'error' in create_data or 'id' not in create_data:
                    return Response(create_data, status=status.HTTP_400_BAD_REQUEST)
                
                self.log_action(
                    request=request,
                    action='CREATE',
                    model_name='LoanSettings',
                    record_id=str(create_data['id'])
                )
                return Response(create_data, status=status.HTTP_201_CREATED)
        except Exception as e:
            return Response({'error': f'Error creating loan settings: {str(e)}'}, status=status.HTTP_400_BAD_REQUEST)
        
    @require_permission(['loan-settings'],['update'])
    @action(detail=False,methods=['patch'])
    def update_loan_settings(self,request,pk=None):
        try:
            loan_settings_utils = LoanSettingsUtils(request)
            with transaction.atomic():
                update_data = loan_settings_utils.update_loan_settings(pk)
                if 'error' in update_data or 'id' not in update_data:
                    return Response(update_data, status=status.HTTP_400_BAD_REQUEST)
                
                self.log_action(
                    request=request,
                    action='UPDATE',
                    model_name='LoanSettings',
                    record_id=str(update_data['id']),  
                )
                return Response(update_data,status=status.HTTP_200_OK)
        except Exception as e:
            return Response({'error': f'Error updating loan settings: {str(e)}'}, status=status.HTTP_400_BAD_REQUEST)
        
    @require_permission(['loan-settings'],['delete'])
    @action(detail=False,methods=['delete'])
    def delete_loan_settings(self,request,pk=None):
        try:
            loan_settings_utils = LoanSettingsUtils(request)
            with transaction.atomic():
                deleted_data = loan_settings_utils.delete_loan_settings(pk)
                if 'error' in deleted_data or 'id' not in deleted_data:
                    return Response(deleted_data, status=status.HTTP_400_BAD_REQUEST)
                self.log_action(
                    request=request,
                    action='DELETE',
                    model_name='LoanSettings',
                    record_id=str(deleted_data['id']),  
                )
                return Response(status=status.HTTP_204_NO_CONTENT)
        except Exception as e:
            return Response({'error': f'Error deleting loan settings: {str(e)}'}, status=status.HTTP_400_BAD_REQUEST)