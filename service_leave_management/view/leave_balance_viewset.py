from rest_framework import viewsets, status
from rest_framework.decorators import action
from rest_framework.response import Response
from rest_framework.permissions import IsAuthenticated
from manage_permissions.manage_permission_decorators import require_permission
from system_manager.utils.error_handler import flatten_error
from system_manager.utils.audit_history_utils import get_model_history, get_instance_history
from system_manager.utils.audit_history_utils import HistoryNotFound, scoped_instance_history
from ..utils.leave_balance import LeaveBalanceUtils


class EmployeeLeaveBalanceViewSet(viewsets.ViewSet):

    permission_classes = [IsAuthenticated]
    permission_name = "leave-balance"

    @property
    def leave_balance(self):
        return LeaveBalanceUtils(self.request)

    @require_permission([permission_name], ['view'])
    @action(detail=False, methods=['GET'], url_path='utils')
    def utils(self, request):
        try:
            return Response(self.leave_balance.utils(), status=status.HTTP_200_OK)
        except Exception as e:
            return Response({"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST)

    @require_permission([permission_name], ['view'])
    @action(detail=False, methods=['GET'], url_path='fetch')
    def fetch(self, request):
        try:
            return Response(self.leave_balance.fetch(), status=status.HTTP_200_OK)
        except Exception as e:
            return Response({"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST)

    @require_permission([permission_name], ['view'])
    @action(detail=True, methods=['GET'], url_path='detail')
    def get_details(self, request, pk=None):
        try:
            return Response(self.leave_balance.get_details(pk), status=status.HTTP_200_OK)
        except Exception as e:
            return Response({"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST)

    @require_permission([permission_name], ['create'])
    @action(detail=False, methods=['POST'], url_path='create')
    def create_balance(self, request):
        try:
            return Response(self.leave_balance.create_balance(), status=status.HTTP_201_CREATED)
        except Exception as e:
            return Response({"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST)

    @require_permission([permission_name], ['update'])
    @action(detail=True, methods=['PATCH'], url_path='update')
    def update_balance(self, request, pk=None):
        try:
            return Response(self.leave_balance.update_balance(pk), status=status.HTTP_200_OK)
        except Exception as e:
            return Response({"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST)

    @require_permission([permission_name], ['update'])
    @action(detail=True, methods=['POST'], url_path='carry-forward')
    def carry_forward(self, request, pk=None):
        try:
            return Response(self.leave_balance.carry_forward(pk), status=status.HTTP_200_OK)
        except Exception as e:
            return Response({"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST)

    @require_permission([permission_name], ['update'])
    @action(detail=False, methods=['POST'], url_path='bulk-carry-forward')
    def bulk_carry_forward(self, request):
        try:
            return Response(self.leave_balance.bulk_carry_forward(), status=status.HTTP_200_OK)
        except Exception as e:
            return Response({"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST)

    @require_permission([permission_name], ['audit-view'])
    @action(detail=True, methods=['GET'], url_path='history')
    def get_history(self, request, pk=None):
        try:
            history = scoped_instance_history(
                request, 'service_leave_management.EmployeeLeaveBalance', company='employee__employee_company', location='employee__employee_working_location',
                model_name='EmployeeLeaveBalance',
                record_id=pk,
                label='Employee Leave Balance',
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
            from ..models import EmployeeLeaveBalance
            history = get_model_history(EmployeeLeaveBalance, request)
            return Response(history, status=status.HTTP_200_OK)
        except Exception as e:
            return Response(
                {'error': f"Error fetching employee leave balance model history: {flatten_error(e)}"},
                status=status.HTTP_400_BAD_REQUEST,
            )
