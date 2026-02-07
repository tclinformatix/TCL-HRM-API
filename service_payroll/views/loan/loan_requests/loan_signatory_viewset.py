from service_leave_management.audit_utils import AuditLogMixin
from rest_framework import viewsets, status
from rest_framework.permissions import IsAuthenticated
from manage_permissions.manage_permission_decorators import require_permission
from rest_framework.decorators import action
from django.db import transaction
from ....utils._utils_loan.utils_loan_signatory_layer import LoanSignatoryLayerUtils
from rest_framework.response import Response


class LoanSignatoryLayerViewset(AuditLogMixin,viewsets.ModelViewSet):

    permission_classes = [IsAuthenticated]

    @require_permission(['loan-signatory'],['view'])
    @action(detail=False, methods=['get'])
    def fetch_utils(self,request):
        try:
            loan_signatory_layer_utils = LoanSignatoryLayerUtils(request)
            data = loan_signatory_layer_utils.fetch_utils()
            return Response(data,status=status.HTTP_200_OK)
        except Exception as e:
            return Response(
                {'error': f"Error fetching utils for signatory: {str(e)}"},
                status=status.HTTP_400_BAD_REQUEST
            )

    @require_permission(['loan-signatory'],['create'])
    @action(detail=False, methods=['post'])
    def create_loan_signatory_layer(self, request):
        try:
            loan_signatory_layer_utils = LoanSignatoryLayerUtils(request)

            with transaction.atomic():
                create_data = loan_signatory_layer_utils.create_loan_signatory()

                if 'error' in create_data or 'id' not in create_data:
                    return Response(create_data, status=status.HTTP_400_BAD_REQUEST)
                
                self.log_action(
                    request=request,
                    action='CREATE',
                    model_name='LoanSignatoryLayer',
                    record_id=str(create_data['id']), 
                )

                return Response(create_data, status=status.HTTP_201_CREATED)

        except Exception as e:
            return Response(
                {'error': f"Error creating loan signatory layer: {str(e)}"},
                status=status.HTTP_400_BAD_REQUEST
            )
    
    @require_permission(['loan-signatory'],['update'])
    @action(detail=True, methods=['patch'])
    def update_loan_signatory_layer(self, request, pk=None):
        try:
            loan_signatory_layer_utils = LoanSignatoryLayerUtils(request)
            with transaction.atomic():
                update_data = loan_signatory_layer_utils.update_loan_signatory(pk)

                if 'error' in update_data or 'id' not in update_data:
                    return Response(update_data, status=status.HTTP_400_BAD_REQUEST)
                
                self.log_action(
                    request=request,
                    action='UPDATE',
                    model_name='LoanSignatoryLayer',
                    record_id=str(update_data['id']),
                )

                return Response(update_data, status=status.HTTP_200_OK)

        except Exception as e:
            return Response(
                {'error': f"Error updating loan signatory layer: {str(e)}"},
                status=status.HTTP_400_BAD_REQUEST
            )

    @require_permission(['loan-signatory'],['delete'])
    @action(detail=True, methods=['delete'])
    def delete_loan_signatory_layer(self, request, pk=None):
        try:
            loan_signatory_layer_utils = LoanSignatoryLayerUtils(request)
            with transaction.atomic():
                delete_data = loan_signatory_layer_utils.delete_loan_signatory(pk)

                if 'error' in delete_data:
                    return Response(delete_data, status=status.HTTP_404_NOT_FOUND)

                self.log_action(
                    request=request,
                    action='DELETE',
                    model_name='LoanSignatoryLayer',
                    record_id=str(pk),
                )

                return Response(delete_data, status=status.HTTP_200_OK)

        except Exception as e:
            return Response(
                {'error': f"Error deleting loan signatory layer: {str(e)}"},
                status=status.HTTP_400_BAD_REQUEST
            )


    @require_permission(['loan-signatory'],['view'])
    @action(detail=True, methods=['get'])
    def get_individual_signatory_layer(self, request, pk=None):
        try:
            loan_signatory_layer_utils = LoanSignatoryLayerUtils(request)
            get_data = loan_signatory_layer_utils.get_individual_signatory(pk)

            if 'error' in get_data:
                return Response(get_data, status=status.HTTP_404_NOT_FOUND)

            return Response(get_data, status=status.HTTP_200_OK)

        except Exception as e:
            return Response(
                {'error': f"Error retrieving loan signatory layer: {str(e)}"},
                status=status.HTTP_400_BAD_REQUEST
            )


    @require_permission(['loan-signatory'],['view'])
    @action(detail=False, methods=['get'])
    def get_all_signatory_layers(self, request):
        try:
            loan_signatory_layer_utils = LoanSignatoryLayerUtils(request)
            all_data = loan_signatory_layer_utils.get_all_signatory()

            if 'error' in all_data:
                return Response(all_data, status=status.HTTP_400_BAD_REQUEST)

            return Response(all_data, status=status.HTTP_200_OK)

        except Exception as e:
            return Response(
                {'error': f"Error retrieving all loan signatory layer: {str(e)}"},
                status=status.HTTP_400_BAD_REQUEST
            )