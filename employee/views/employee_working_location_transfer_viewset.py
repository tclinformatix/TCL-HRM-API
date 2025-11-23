from service_leave_management.audit_utils import AuditLogMixin
from rest_framework import viewsets, status
from rest_framework.permissions import IsAuthenticated
from manage_permissions.manage_permission_decorators import require_permission
from rest_framework.decorators import action
from django.db import transaction
from ..utils.employee_working_location_transfer_creation_workflow_utils import EmployeeWorkingLocationTransferUtils
from rest_framework.response import Response

class EmployeeWorkingLocationTransferRequestViewset(AuditLogMixin,viewsets.ViewSet):

    permission_classes = [IsAuthenticated]

    @require_permission(['employee-working-location-transfer-requests'],['view'])
    @action(detail=False,methods=['get'])
    def fetch_utils(self,request):
        try:

            employee_working_location_transfer_utils = EmployeeWorkingLocationTransferUtils(request)
            data = employee_working_location_transfer_utils.fetch_utils()
            return Response(data,status=status.HTTP_200_OK)

        except Exception as e:
            return Response({'error':f'Error fetching utils: {e}'},status=status.HTTP_400_BAD_REQUEST)

    @require_permission(['employee-working-location-transfer-requests'],['view'])
    @action(detail=False,methods=['get'])
    def fetch_initiator_request(self,request):
        try:
            employee_working_location_transfer_utils = EmployeeWorkingLocationTransferUtils(request)
            initiator_requests = employee_working_location_transfer_utils.fetch_initiator_requests()
            self.log_action(
                request=request,
                action='READ',
                model_name='EmployeeWorkingLocationTransferRequest',
                record_id='ALL',  
                )
            return Response({'initiator_requests':initiator_requests},status=status.HTTP_200_OK)
        except Exception as e:
            return Response({'error':f'Error in fetching employee working location transfer requests made by initiator: {str(e)}'},status=status.HTTP_400_BAD_REQUEST)
    
    @require_permission(['employee-working-location-transfer-requests'],['view'])
    @action(detail=False,methods=['get'])
    def fetch_location_transfer_history(self,request):
        try:
            
            employee_working_location_transfer_utils = EmployeeWorkingLocationTransferUtils(request)
            location_transfers = employee_working_location_transfer_utils.fetch_location_transfer_history_requests()
            self.log_action(
                request=request,
                action='READ',
                model_name='EmployeeWorkingLocationTransferRequest',
                record_id='ALL',  
                )
            return Response(location_transfers,status=status.HTTP_200_OK)

        except Exception as e:
            return Response({'error':f'Error in fetching employee working location transfer requests for the location: {str(e)}'},status=status.HTTP_400_BAD_REQUEST)
        
    @require_permission(['employee-working-location-transfer-requests'],['view'])
    @action(detail=True,methods=['get'])
    def fetch_request(self,request,pk=None):
        try:
            
            employee_working_location_transfer_utils = EmployeeWorkingLocationTransferUtils(request)
            trasnfer_request = employee_working_location_transfer_utils.fetch_request(pk)
            self.log_action(
                request=request,
                action='READ',
                model_name='EmployeeWorkingLocationTransferRequest',
                record_id=str(pk),  
                )
            return Response(trasnfer_request,status=status.HTTP_200_OK)

        except Exception as e:
            return Response({'error':f'Error in fetching request: {str(e)}'},status=status.HTTP_400_BAD_REQUEST)
    
    @require_permission(['employee-working-location-transfer-requests'],['create'])
    @action(detail=False, methods=['post'])
    def create_transfer_request(self, request):
        try:
            employee_working_location_transfer_utils = EmployeeWorkingLocationTransferUtils(request)
            with transaction.atomic():
                create_data = employee_working_location_transfer_utils.create_transfer_request()
                if 'error' in create_data or 'id' not in create_data:
                    return Response(create_data, status=status.HTTP_400_BAD_REQUEST)
                
                self.log_action(
                    request=request,
                    action='CREATE',
                    model_name='EmployeeWorkingLocationTransferRequest',
                    record_id=str(create_data['id']),  
                )
                
            return Response(create_data, status=status.HTTP_201_CREATED)
            
        except Exception as e:
            return Response(
                {'error': f'Error creating employee working location transfer request: {str(e)}'}, 
                status=status.HTTP_400_BAD_REQUEST
            )
    
    @require_permission(['employee-working-location-transfer-requests'],['update'])
    @action(detail=True, methods=['put'])
    def update_transfer_request(self, request,pk=None):
        try:
            employee_working_location_transfer_utils = EmployeeWorkingLocationTransferUtils(request)
            with transaction.atomic():
                update_data = employee_working_location_transfer_utils.update_transfer_request(pk)
                if 'error' in update_data or 'id' not in update_data:
                    return Response(update_data, status=status.HTTP_400_BAD_REQUEST)
                
                self.log_action(
                    request=request,
                    action='UPDATE',
                    model_name='EmployeeWorkingLocationTransferRequest',
                    record_id=str(update_data['id']),  
                )
                
            return Response(update_data, status=status.HTTP_201_CREATED)
            
        except Exception as e:
            return Response(
                {'error': f'Error updating employee working location transfer request: {str(e)}'}, 
                status=status.HTTP_400_BAD_REQUEST
            )
        
    @require_permission(['employee-working-location-transfer-requests'],['delete'])
    @action(detail=True,methods=['put'])
    def delete_transfer_request(self,request,pk=None):
        try:
            employee_working_location_transfer_utils = EmployeeWorkingLocationTransferUtils(request)
            with transaction.atomic():
                deleted_data = employee_working_location_transfer_utils.delete_transfer_request(pk)
                if 'error' in deleted_data or 'id' not in deleted_data:
                    return Response(deleted_data, status=status.HTTP_400_BAD_REQUEST)
                self.log_action(
                    request=request,
                    action='DELETE',
                    model_name='EncashmentRequest',
                    record_id=str(deleted_data['id']),  
                )
            return Response(deleted_data, status=status.HTTP_200_OK)
        except Exception as e:
            return Response({'error': f'Error deleting employee working location transfer request: {str(e)}'}, status=status.HTTP_400_BAD_REQUEST)