from service_leave_management.audit_utils import AuditLogMixin
from rest_framework import viewsets, status
from rest_framework.permissions import IsAuthenticated
from manage_permissions.manage_permission_decorators import require_permission
from rest_framework.decorators import action
from django.db import transaction
from ....utils.utils_salary_advance.utils_salary_advance_settings import SalaryAdvanceSettingsUtils
from rest_framework.response import Response
from system_manager.utils.audit_history_utils import get_instance_history, get_model_history
import json
class SalaryAdvanceSettingsViewset(AuditLogMixin,viewsets.ViewSet):

    permission_classes = [IsAuthenticated]

    @require_permission(['salary-advance-settings'],['view'])
    @action(detail=False,methods=['get'])
    def fetch_utils(self,request):
        try:
            salary_advance_settings_utils = SalaryAdvanceSettingsUtils(request)
            self.log_action(
                request=request,
                action='READ',
                model_name='SalaryAdvanceSettings',
                record_id='ALL',
            )
            fetch_utils = salary_advance_settings_utils.fetch_utils()
            if 'error' in fetch_utils:
                return Response(fetch_utils, status=status.HTTP_400_BAD_REQUEST)
            return Response(fetch_utils, status=status.HTTP_200_OK)
        
        except Exception as e:
            return Response({'error': f'Error fetching salary advance settings utils: {str(e)}'}, status=status.HTTP_400_BAD_REQUEST)

    @require_permission(['salary-advance-settings'],['view'])
    @action(detail=False,methods=['get'])
    def fetch_salary_advance_settings(self,request):
        try:
            salary_advance_settings_utils = SalaryAdvanceSettingsUtils(request)
            self.log_action(
                request=request,
                action='READ',
                model_name='SalaryAdvanceSettings',
                record_id='ALL',
            )
            fetch = salary_advance_settings_utils.fetch_salary_advance_settings()
            if isinstance(fetch, Response):
                return fetch
            
            return Response(fetch, status=status.HTTP_200_OK)
        
        except Exception as e:
            return Response({'error': f'Error fetching salary advance settings: {str(e)}'}, status=status.HTTP_400_BAD_REQUEST)
        
    @require_permission(['salary-advance-settings'],['create'])
    @action(detail=False,methods=['post'])
    def create_salary_advance_settings(self,request):
        try:
            salary_advance_settings_utils = SalaryAdvanceSettingsUtils(request)
            with transaction.atomic():
                create_data = salary_advance_settings_utils.create_salary_advance_settings()
                if 'error' in create_data or 'id' not in create_data:
                    return Response(create_data, status=status.HTTP_400_BAD_REQUEST)
                self.log_action(
                    request=request,
                    action='CREATE',
                    model_name='SalaryAdvanceSettings',
                    record_id=str(create_data['id'])
                )
                return Response(create_data, status=status.HTTP_201_CREATED)
        except Exception as e:
            return Response({'error': f'Error creating salary advance settings: {str(e)}'}, status=status.HTTP_400_BAD_REQUEST)
        
    @require_permission(['salary-advance-settings'],['update'])
    @action(detail=False,methods=['patch'])
    def update_salary_advance_settings(self,request,pk=None):
        try:
            salary_advance_settings_utils = SalaryAdvanceSettingsUtils(request)
            with transaction.atomic():
                update_data = salary_advance_settings_utils.update_salary_advance_settings(pk)
                if 'error' in update_data or 'id' not in update_data:
                    return Response(update_data, status=status.HTTP_400_BAD_REQUEST)
                
                self.log_action(
                    request=request,
                    action='UPDATE',
                    model_name='SalaryAdvanceSettings',
                    record_id=str(update_data['id']),  
                )
                return Response(update_data,status=status.HTTP_200_OK)
        except Exception as e:
            return Response({'error': f'Error updating salary advance settings: {str(e)}'}, status=status.HTTP_400_BAD_REQUEST)
        
    @require_permission(['salary-advance-settings'],['delete'])
    @action(detail=False,methods=['delete'])
    def delete_salary_advance_settings(self,request,pk=None):
        try:
            salary_advance_settings_utils = SalaryAdvanceSettingsUtils(request)
            with transaction.atomic():
                deleted_data = salary_advance_settings_utils.delete_salary_advance_settings(pk)
                if 'error' in deleted_data or 'id' not in deleted_data:
                    return Response(deleted_data, status=status.HTTP_400_BAD_REQUEST)
                self.log_action(
                    request=request,
                    action='DELETE',
                    model_name='SalaryAdvanceSettings',
                    record_id=str(deleted_data['id']),  
                )
                return Response({'success':'deleted successfully'},status=status.HTTP_204_NO_CONTENT)
        except Exception as e:
            return Response({'error': f'Error deleting salary advance settings: {str(e)}'}, status=status.HTTP_400_BAD_REQUEST)

    # @require_permission(['salary-advance-settings'],['audit-view'])
    @action(detail=False,methods=['get'])
    def get_salary_advance_settings_history(self,request,pk=None):
        try:
            history = get_instance_history(model_name='SalaryAdvanceSettings',record_id=pk,label='Salary Advance Settings')
            return Response(history, status=status.HTTP_200_OK)
        except Exception as e:
            return Response({'error': f'Error fetching salary advance settings history: {str(e)}'}, status=status.HTTP_400_BAD_REQUEST)

    # @require_permission(['salary-advance-settings'],['audit-view-model'])
    @action(detail=False,methods=['get'])
    def get_salary_advance_settings_model_history(self,request):
        try:
            search = request.query_params.get('search')
            history = get_model_history(model_name='SalaryAdvanceSettings',search=search)
            return Response(history, status=status.HTTP_200_OK)
        except Exception as e:
            return Response({'error': f'Error fetching salary advance settings model history: {str(e)}'}, status=status.HTTP_400_BAD_REQUEST)