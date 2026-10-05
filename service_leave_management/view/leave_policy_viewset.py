from rest_framework import viewsets, status
from rest_framework.decorators import action
from rest_framework.response import Response
from rest_framework.permissions import IsAuthenticated
from manage_permissions.manage_permission_decorators import require_permission
from system_manager.utils.error_handler import flatten_error
from ..utils.leave_policy import CompanyLeavePolicyUtils
from system_manager.utils.audit_history_utils import get_model_history,get_instance_history
from system_manager.utils.audit_history_utils import HistoryNotFound, scoped_instance_history


class LeavePolicyViewSet(viewsets.ViewSet):

    permission_classes = [IsAuthenticated]
    permission_name = "leave-policy"

    @property
    def leave_policy(self):
        return CompanyLeavePolicyUtils(self.request)

    @require_permission([permission_name],['view'])
    @action(detail=False, methods=['GET'], url_path='utils')
    def utils(self, request):
        try:
            return Response(self.leave_policy.utils(), status=status.HTTP_200_OK)
        except Exception as e:
            return Response({"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST)

    @require_permission([permission_name],['view'])
    @action(detail=False, methods=['GET'], url_path='fetch')
    def fetch(self, request):
        try:
            return Response(self.leave_policy.fetch(), status=status.HTTP_200_OK)
        except Exception as e:
            return Response({"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST)

    @require_permission([permission_name],['view'])
    @action(detail=True, methods=['GET'], url_path='detail')
    def get_details(self, request, pk=None):
        try:
            return Response(self.leave_policy.get_details(pk), status=status.HTTP_200_OK)
        except Exception as e:
            return Response({"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST)

    @require_permission([permission_name],['create'])
    @action(detail=False, methods=['POST'], url_path='create')
    def create_policy(self, request):
        try:
            return Response(self.leave_policy.create_policy(), status=status.HTTP_201_CREATED)
        except Exception as e:
            return Response({"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST)

    @require_permission([permission_name],['update'])
    @action(detail=True, methods=['PATCH'], url_path='update')
    def update_policy(self, request, pk=None):
        try:
            return Response(self.leave_policy.update_policy(pk), status=status.HTTP_200_OK)
        except Exception as e:
            return Response({"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST)

    @require_permission([permission_name],['delete'])
    @action(detail=True, methods=['DELETE'], url_path='delete')
    def delete_policy(self, request, pk=None):
        try:
            self.leave_policy.delete_policy(pk)
            return Response(status=status.HTTP_204_NO_CONTENT)
        except Exception as e:
            return Response({"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST)

    @require_permission([permission_name],['audit-view'])
    @action(detail=True, methods=['GET'],url_path='history')
    def get_history(self,request,pk=None):
        try:
            history = scoped_instance_history(request, 'service_leave_management.CompanyLeavePolicy', company='company', model_name='CompanyLeavePolicy',record_id=pk,label='Company Leave Policy')
            return Response(history, status=status.HTTP_200_OK)
        except HistoryNotFound as e:
            return Response({"error": str(e)}, status=status.HTTP_404_NOT_FOUND)
        except Exception as e:
            return Response({"error": f"{flatten_error(e)}"},status=status.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_permission([permission_name],['audit-view-model'])
    @action(detail=False, methods=['GET'],url_path='model-history')
    def get_model_history(self, request):
        try:
            from ..models import CompanyLeavePolicy
            history = get_model_history(CompanyLeavePolicy,request)
            return Response(history, status=status.HTTP_200_OK)
        except Exception as e:
            return Response(
                {'error': f"Error fetching company leave policy model history: {flatten_error(e)}"},
                status=status.HTTP_400_BAD_REQUEST
            )
