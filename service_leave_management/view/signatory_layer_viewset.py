from rest_framework import viewsets, status
from rest_framework.decorators import action
from rest_framework.response import Response
from rest_framework.permissions import IsAuthenticated
from manage_permissions.manage_permission_decorators import require_permission
from system_manager.utils.error_handler import flatten_error
from system_manager.utils.audit_history_utils import get_model_history, get_instance_history
from system_manager.utils.audit_history_utils import HistoryNotFound, scoped_instance_history
from ..utils.signatory_layers import LeaveSignatoryLayerUtils


class LeaveSignatoryLayerViewSet(viewsets.ViewSet):

    permission_classes = [IsAuthenticated]
    permission_name = "leave-signatory-layers"

    @property
    def signatory_layers(self):
        return LeaveSignatoryLayerUtils(self.request)

    @require_permission([permission_name], ['view'])
    @action(detail=False, methods=['GET'], url_path='utils')
    def utils(self, request):
        try:
            return Response(self.signatory_layers.utils(), status=status.HTTP_200_OK)
        except Exception as e:
            return Response({"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST)

    @require_permission([permission_name], ['view'])
    @action(detail=False, methods=['GET'], url_path='fetch-companies')
    def fetch_companies(self, request):
        try:
            return Response(self.signatory_layers.fetch_companies(), status=status.HTTP_200_OK)
        except Exception as e:
            return Response({"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST)

    @require_permission([permission_name], ['view'])
    @action(detail=False, methods=['GET'], url_path='fetch-locations')
    def fetch_locations(self, request):
        try:
            return Response(self.signatory_layers.fetch_locations(), status=status.HTTP_200_OK)
        except Exception as e:
            return Response({"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST)

    @require_permission([permission_name], ['view'])
    @action(detail=False, methods=['GET'], url_path='fetch-leave-types')
    def fetch_leave_types(self, request):
        try:
            return Response(self.signatory_layers.fetch_leave_types(), status=status.HTTP_200_OK)
        except Exception as e:
            return Response({"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST)

    @require_permission([permission_name], ['view'])
    @action(detail=False, methods=['GET'], url_path='fetch')
    def fetch(self, request):
        try:
            return Response(self.signatory_layers.fetch(), status=status.HTTP_200_OK)
        except Exception as e:
            return Response({"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST)

    @require_permission([permission_name], ['view'])
    @action(detail=True, methods=['GET'], url_path='detail')
    def get_details(self, request, pk=None):
        try:
            return Response(self.signatory_layers.get_details(pk), status=status.HTTP_200_OK)
        except Exception as e:
            return Response({"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST)

    @require_permission([permission_name], ['create'])
    @action(detail=False, methods=['POST'], url_path='create')
    def create_layer(self, request):
        try:
            return Response(self.signatory_layers.create_layer(), status=status.HTTP_201_CREATED)
        except Exception as e:
            return Response({"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST)

    @require_permission([permission_name], ['create'])
    @action(detail=False, methods=['POST'], url_path='bulk-create')
    def bulk_create_layers(self, request):
        try:
            return Response(self.signatory_layers.bulk_create_layers(), status=status.HTTP_201_CREATED)
        except Exception as e:
            return Response({"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST)

    @require_permission([permission_name], ['update'])
    @action(detail=True, methods=['PATCH'], url_path='update')
    def update_layer(self, request, pk=None):
        try:
            return Response(self.signatory_layers.update_layer(pk), status=status.HTTP_200_OK)
        except Exception as e:
            return Response({"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST)

    @require_permission([permission_name], ['delete'])
    @action(detail=True, methods=['DELETE'], url_path='delete')
    def delete_layer(self, request, pk=None):
        try:
            self.signatory_layers.delete_layer(pk)
            return Response(status=status.HTTP_204_NO_CONTENT)
        except Exception as e:
            return Response({"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST)

    @require_permission([permission_name], ['audit-view'])
    @action(detail=True, methods=['GET'], url_path='history')
    def get_history(self, request, pk=None):
        try:
            history = scoped_instance_history(
                request, 'service_leave_management.CompanyLeaveSignatoryLayer', company='company_leave_policy__company', location='signatory_location',
                model_name='CompanyLeaveSignatoryLayer',
                record_id=pk,
                label='Company Leave Signatory Layer',
            )
            return Response(history, status=status.HTTP_200_OK)
        except HistoryNotFound as e:
            return Response({"error": str(e)}, status=status.HTTP_404_NOT_FOUND)
        except Exception as e:
            return Response({"error": f"{flatten_error(e)}"}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_permission([permission_name], ['audit-view-model'])
    @action(detail=False, methods=['GET'], url_path='model-history')
    def get_model_history(self, request):
        try:
            from ..models import CompanyLeaveSignatoryLayer
            history = get_model_history(CompanyLeaveSignatoryLayer, request)
            return Response(history, status=status.HTTP_200_OK)
        except Exception as e:
            return Response(
                {'error': f"Error fetching signatory layer model history: {flatten_error(e)}"},
                status=status.HTTP_400_BAD_REQUEST,
            )
