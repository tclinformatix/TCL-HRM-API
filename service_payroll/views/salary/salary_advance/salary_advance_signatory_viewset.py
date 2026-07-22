from service_leave_management.audit_utils import AuditLogMixin
from rest_framework import viewsets, status
from rest_framework.permissions import IsAuthenticated
from manage_permissions.manage_permission_decorators import require_permission
from rest_framework.decorators import action
from django.db import transaction
from ....utils.utils_salary_advance.utils_salary_advance_signatory_layer import SalaryAdvanceSignatoryLayerUtils
from rest_framework.response import Response
from system_manager.utils.private_user_data import PrivateUserData
from system_manager.utils.audit_history_utils import get_instance_history, get_model_history


class SalaryAdvanceSignatoryLayerViewset(AuditLogMixin,viewsets.ModelViewSet):

    permission_classes = [IsAuthenticated]

    @require_permission(['salary-advance-signatory'],['view'])
    @action(detail=False, methods=['get'])
    def fetch_utils(self,request):
        try:
            salary_advance_signatory_layer_utils = SalaryAdvanceSignatoryLayerUtils(request)
            data = salary_advance_signatory_layer_utils.fetch_utils()
            return Response(data,status=status.HTTP_200_OK)
        except Exception as e:
            return Response(
                {'error': f"Error fetching utils for signatory: {str(e)}"},
                status=status.HTTP_400_BAD_REQUEST
            )

    @require_permission(['salary-advance-signatory'],['create'])
    @action(detail=False, methods=['post'])
    def create_salary_advance_signatory_layer(self, request):
        try:
            salary_advance_signatory_layer_utils = SalaryAdvanceSignatoryLayerUtils(request)

            with transaction.atomic():
                create_data = salary_advance_signatory_layer_utils.create_salary_advance_signatory()

                if 'error' in create_data or 'id' not in create_data:
                    return Response(create_data, status=status.HTTP_400_BAD_REQUEST)
                
                self.log_action(
                    request=request,
                    action='CREATE',
                    model_name='SalaryAdvanceSignatoryLayer',
                    record_id=str(create_data['id']), 
                )

                return Response(create_data, status=status.HTTP_201_CREATED)

        except Exception as e:
            return Response(
                {'error': f"Error creating salary advance signatory layer: {str(e)}"},
                status=status.HTTP_400_BAD_REQUEST
            )
    
    @require_permission(['salary-advance-signatory'],['update'])
    @action(detail=True, methods=['patch'])
    def update_salary_advance_signatory_layer(self, request, pk=None):
        try:
            salary_advance_signatory_layer_utils = SalaryAdvanceSignatoryLayerUtils(request)
            with transaction.atomic():
                update_data = salary_advance_signatory_layer_utils.update_salary_advance_signatory(pk)

                if 'error' in update_data or 'id' not in update_data:
                    return Response(update_data, status=status.HTTP_400_BAD_REQUEST)
                
                self.log_action(
                    request=request,
                    action='UPDATE',
                    model_name='SalaryAdvanceSignatoryLayer',
                    record_id=str(update_data['id']),
                )

                return Response(update_data, status=status.HTTP_200_OK)

        except Exception as e:
            return Response(
                {'error': f"Error updating salary advance signatory layer: {str(e)}"},
                status=status.HTTP_400_BAD_REQUEST
            )

    @require_permission(['salary-advance-signatory'],['delete'])
    @action(detail=True, methods=['delete'])
    def delete_salary_advance_signatory_layer(self, request, pk=None):
        try:
            salary_advance_signatory_layer_utils = SalaryAdvanceSignatoryLayerUtils(request)
            with transaction.atomic():
                delete_data = salary_advance_signatory_layer_utils.delete_salary_advance_signatory(pk)

                if 'error' in delete_data:
                    return Response(delete_data, status=status.HTTP_404_NOT_FOUND)

                self.log_action(
                    request=request,
                    action='DELETE',
                    model_name='SalaryAdvanceSignatoryLayer',
                    record_id=str(pk),
                )

                return Response(delete_data, status=status.HTTP_200_OK)

        except Exception as e:
            return Response(
                {'error': f"Error deleting salary advance signatory layer: {str(e)}"},
                status=status.HTTP_400_BAD_REQUEST
            )


    @require_permission(['salary-advance-signatory'],['view'])
    @action(detail=True, methods=['get'])
    def get_individual_signatory_layer(self, request, pk=None):
        try:
            salary_advance_signatory_layer_utils = SalaryAdvanceSignatoryLayerUtils(request)
            get_data = salary_advance_signatory_layer_utils.get_individual_signatory(pk)

            if 'error' in get_data:
                return Response(get_data, status=status.HTTP_404_NOT_FOUND)

            return Response(get_data, status=status.HTTP_200_OK)

        except Exception as e:
            return Response(
                {'error': f"Error retrieving salary advance signatory layer: {str(e)}"},
                status=status.HTTP_400_BAD_REQUEST
            )


    @require_permission(['salary-advance-signatory'],['view'])
    @action(detail=False, methods=['get'])
    def get_all_signatory_layers(self, request):
        try:
            salary_advance_signatory_layer_utils = SalaryAdvanceSignatoryLayerUtils(request)
            all_data = salary_advance_signatory_layer_utils.get_all_signatory()

            if 'error' in all_data:
                return Response(all_data, status=status.HTTP_400_BAD_REQUEST)

            return Response(all_data, status=status.HTTP_200_OK)

        except Exception as e:
            return Response(
                {'error': f"Error retrieving all salary advance signatory layer: {str(e)}"},
                status=status.HTTP_400_BAD_REQUEST
            )

    # @require_permission(['salary-advance-signatory'],['audit-view'])
    @action(detail=True, methods=['get'])
    def get_salary_advance_signatory_layer_history(self, request, pk=None):
        try:
            history = get_instance_history(model_name='SalaryAdvanceSignatoryLayer',record_id=pk,label='Salary Advance Signatory Layer')
            return Response(history, status=status.HTTP_200_OK)
        except Exception as e:
            return Response(
                {'error': f"Error fetching salary advance signatory layer history: {str(e)}"},
                status=status.HTTP_400_BAD_REQUEST
            )

    # @require_permission(['salary-advance-signatory'],['audit-view-model'])
    @action(detail=False, methods=['get'])
    def get_salary_advance_signatory_layer_model_history(self, request):
        try:
            search = request.query_params.get('search')
            history = get_model_history(model_name='SalaryAdvanceSignatoryLayer',search=search)
            return Response(history, status=status.HTTP_200_OK)
        except Exception as e:
            return Response(
                {'error': f"Error fetching salary advance signatory layer model history: {str(e)}"},
                status=status.HTTP_400_BAD_REQUEST
            )