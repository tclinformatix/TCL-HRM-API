from django.forms import ValidationError
from django.shortcuts import get_object_or_404
from django.db import transaction
from django.http import HttpResponse
from django.utils import timezone
from rest_framework import viewsets, status
from rest_framework.decorators import action
from rest_framework.response import Response
from rest_framework.permissions import IsAuthenticated,AllowAny
from django.db.models import Q
from employee.models import EmployeeBasicInformation
from openpyxl import Workbook,load_workbook
from django.http import HttpResponse
from .report_generators.generate_pdf_leave_requests import LeaveRequestPDFGenerator
from .report_generators.generate_leave_summary import LeaveSummaryPDFGenerator
from .audit_utils import AuditLogMixin
from system_manager.utils.private_user_data import PrivateUserData
from notification.utils.service import notification_service
import os,io
from datetime import datetime
from business_company.models import Company,Holiday
from attendance.utils.utils_holiday.utils_employee_specific_holiday import EmployeeSpecificHolidayUtil
from attendance.models import AttendanceRecord, AttendanceStatus
from datetime import timedelta,time
from manage_permissions.manage_permission_decorators import require_permission
from .utils.utils_service_leavel_management import ServiceLeaveManagementUtils
from .utils.utils_encashment_funcs import EncashmentUtils
from .utils.util_encashment_hr_funcs import EncashmentHRUtils
from .utils.utils_encashment_signatory import EncashmentSignatoryUtils
from system_manager.utils.pagination import Pagination
from .utils.utils_hr_leave_management import HrLeaveManagementUtils
        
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

            self.log_action(
                request=request,
                action='READ',
                model_name='EncashmentSignatoryLayer',
                record_id=str(pk), 
            )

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

            self.log_action(
                request=request,
                action='READ',
                model_name='EncashmentSignatoryLayer',
                record_id='ALL', 
            )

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
                    action='UPDATE',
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
                    action='UPDATE',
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
                    action='UPDATE',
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
    

        
