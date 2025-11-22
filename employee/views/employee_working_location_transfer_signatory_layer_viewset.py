from service_leave_management.audit_utils import AuditLogMixin
from rest_framework import viewsets, status
from rest_framework.permissions import IsAuthenticated
from manage_permissions.manage_permission_decorators import require_permission
from rest_framework.decorators import action
from django.db import transaction
from ..utils.employee_working_location_transfer_signatory_layer_utils import EmployeeWorkingLocationTransferSignatoryLayerUtils
from rest_framework.response import Response
from system_manager.utils import PrivateUserData
from business_company.models import Company
from employee.models import EmployeeBasicInformation
from business_company.serializers import CompanySerializer
from employee.serializers import EmployeeBasicInformationSerializer

class EmployeeWorkingLocationTransferSignatoryLayerViewset(AuditLogMixin,viewsets.ModelViewSet):

    permission_classes = [IsAuthenticated]


    @require_permission(['employee-working-location-transfer'],['view'])
    @action(detail=False, methods=['get'])
    def fetch_utils(self,request):
        try:
            #company and employees
            
            companies = PrivateUserData._get_user_company_and_location(request)[0]
            companies_pk = [i.pk for i in companies]
            company = Company.objects.filter(pk__in=companies_pk)
            employee = EmployeeBasicInformation.objects.filter(employee_company__in=companies)

            data = {
                'companies':CompanySerializer(company,many=True).data,
                'employees': EmployeeBasicInformationSerializer(employee,many=True).data
            }

            return Response(data,status=status.HTTP_200_OK)

        except Exception as e:
            return Response(
                {'error': f"Error fetching utils for signatory: {str(e)}"},
                status=status.HTTP_400_BAD_REQUEST
            )

    @require_permission(['employee-working-location-transfer'],['create'])
    @action(detail=False, methods=['post'])
    def create_employee_working_location_transfer_signatory_layer(self, request):
        try:
            employee_working_location_transfer_signatory_layer_utils = EmployeeWorkingLocationTransferSignatoryLayerUtils(request)

            with transaction.atomic():
                create_data = employee_working_location_transfer_signatory_layer_utils.create_employee_working_location_transfer_signatory()

                if 'error' in create_data or 'id' not in create_data:
                    return Response(create_data, status=status.HTTP_400_BAD_REQUEST)
                
                self.log_action(
                    request=request,
                    action='CREATE',
                    model_name='EmployeeWorkingLocationTransferSignatoryLayer',
                    record_id=str(create_data['id']), 
                )

                return Response(create_data, status=status.HTTP_201_CREATED)

        except Exception as e:
            return Response(
                {'error': f"Error creating employee working location transfer signatory layer: {str(e)}"},
                status=status.HTTP_400_BAD_REQUEST
            )
    
    @require_permission(['employee-working-location-transfer'],['update'])
    @action(detail=True, methods=['patch'])
    def update_employee_working_location_transfer_signatory_layer(self, request, pk=None):
        try:
            employee_working_location_transfer_signatory_layer_utils = EmployeeWorkingLocationTransferSignatoryLayerUtils(request)

            with transaction.atomic():
                update_data = employee_working_location_transfer_signatory_layer_utils.update_employee_working_location_transfer_signatory(pk)

                if 'error' in update_data or 'id' not in update_data:
                    return Response(update_data, status=status.HTTP_400_BAD_REQUEST)
                
                self.log_action(
                    request=request,
                    action='UPDATE',
                    model_name='EmployeeWorkingLocationTransferSignatoryLayer',
                    record_id=str(update_data['id']),
                )

                return Response(update_data, status=status.HTTP_200_OK)

        except Exception as e:
            return Response(
                {'error': f"Error updating employee working location transfer signatory layer: {str(e)}"},
                status=status.HTTP_400_BAD_REQUEST
            )

    @require_permission(['employee-working-location-transfer'],['delete'])
    @action(detail=True, methods=['delete'])
    def delete_employee_working_location_transfer_signatory_layer(self, request, pk=None):
        try:
            employee_working_location_transfer_signatory_layer_utils = EmployeeWorkingLocationTransferSignatoryLayerUtils(request)
            with transaction.atomic():
                delete_data = employee_working_location_transfer_signatory_layer_utils.delete_employee_working_location_transfer_signatory(pk)

                if 'error' in delete_data:
                    return Response(delete_data, status=status.HTTP_404_NOT_FOUND)

                self.log_action(
                    request=request,
                    action='DELETE',
                    model_name='EmployeeWorkingLocationTransferSignatoryLayer',
                    record_id=str(pk),
                )

                return Response(delete_data, status=status.HTTP_200_OK)

        except Exception as e:
            return Response(
                {'error': f"Error deleting employee working location transfer signatory layer: {str(e)}"},
                status=status.HTTP_400_BAD_REQUEST
            )


    @require_permission(['employee-working-location-transfer'],['view'])
    @action(detail=True, methods=['get'])
    def get_individual_signatory_layer(self, request, pk=None):
        try:
            employee_working_location_transfer_signatory_layer_utils = EmployeeWorkingLocationTransferSignatoryLayerUtils(request)
            get_data = employee_working_location_transfer_signatory_layer_utils.get_individual_signatory(pk)

            if 'error' in get_data:
                return Response(get_data, status=status.HTTP_404_NOT_FOUND)

            return Response(get_data, status=status.HTTP_200_OK)

        except Exception as e:
            return Response(
                {'error': f"Error retrieving employee working location transfer signatory layer: {str(e)}"},
                status=status.HTTP_400_BAD_REQUEST
            )


    @require_permission(['employee-working-location-transfer'],['view'])
    @action(detail=False, methods=['get'])
    def get_all_signatory_layers(self, request):
        try:
            employee_working_location_transfer_signatory_layer_utils = EmployeeWorkingLocationTransferSignatoryLayerUtils(request)
            all_data = employee_working_location_transfer_signatory_layer_utils.get_all_signatory()

            if 'error' in all_data:
                return Response(all_data, status=status.HTTP_400_BAD_REQUEST)

            return Response(all_data, status=status.HTTP_200_OK)

        except Exception as e:
            return Response(
                {'error': f"Error retrieving all employee working location transfer signatory layer: {str(e)}"},
                status=status.HTTP_400_BAD_REQUEST
            )