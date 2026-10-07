from rest_framework import viewsets, status
from rest_framework.decorators import action
from rest_framework.response import Response
from rest_framework.permissions import IsAuthenticated
from ..utils.utils_employee_working_location_transfer.utils_employee_working_location_transfer_management import EmployeeWorkingLocationTransferManagementUtils
from manage_permissions.manage_permission_decorators import require_permission
from system_manager.utils.error_handler import flatten_error
from system_manager.utils.audit_history_utils import (
    get_instance_history,
    get_model_history,
)
from system_manager.utils.audit_history_utils import HistoryNotFound, scoped_instance_history


class EmployeeWorkingLocationTransferManagementViewSet_(viewsets.ViewSet):

    permission_classes = [IsAuthenticated]
    permission_name = "employee-working-location-transfer-management"

    @property
    def _employee_working_location_transfer_management_utils(self):
        return EmployeeWorkingLocationTransferManagementUtils(self.request)

    @require_permission([permission_name],['view'])
    @action(detail=False, methods=["GET"], url_path="utils")
    def employee_working_location_transfer_management_utils(self, request):
        try:
            return Response(
                self._employee_working_location_transfer_management_utils.utils(),
                status=status.HTTP_200_OK,
            )
        except Exception as e:
            return Response(
                {"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST
            )

    @require_permission([permission_name],['view'])
    @action(detail=False, methods=["GET"], url_path="fetch")
    def fetch_all(self, request):
        try:
            return Response(
                self._employee_working_location_transfer_management_utils.fetch_all(),
                status=status.HTTP_200_OK,
            )
        except Exception as e:
            return Response(
                {"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST
            )

    @require_permission([permission_name],['view'])
    @action(detail=True, methods=["GET"], url_path="details")
    def fetch_details(self, request,pk=None):
        try:
            return Response(
                self._employee_working_location_transfer_management_utils.details(pk),
                status=status.HTTP_200_OK,
            )
        except Exception as e:
            return Response(
                {"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST
            )

    @require_permission([permission_name],['create'])
    @action(detail=False, methods=["POST"], url_path="create")
    def create_request(self, request):
        try:
            return Response(
                self._employee_working_location_transfer_management_utils.create_request(),
                status=status.HTTP_200_OK,
            )
        except Exception as e:
            return Response(
                {"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST
            )

    @require_permission([permission_name],['update'])
    @action(detail=True, methods=["PATCH"], url_path="update")
    def update_request(self, request,pk=None):
        try:
            return Response(
                self._employee_working_location_transfer_management_utils.update(pk),
                status=status.HTTP_200_OK,
            )
        except Exception as e:
            return Response(
                {"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST
            )

    @require_permission([permission_name],['cancel'])
    @action(detail=True, methods=["PATCH"], url_path="cancel")
    def cancel_request(self, request,pk=None):
        try:
            return Response(
                self._employee_working_location_transfer_management_utils.cancel_request(pk),
                status=status.HTTP_200_OK,
            )
        except Exception as e:
            return Response(
                {"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST
            )

    @require_permission([permission_name],['submit'])
    @action(detail=True, methods=["POST"], url_path="submit")
    def submit_request(self, request,pk=None):
        try:
            return Response(
                self._employee_working_location_transfer_management_utils.submit(pk),
                status=status.HTTP_200_OK,
            )
        except Exception as e:
            return Response(
                {"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST
            )

    @require_permission([permission_name],['audit-view'])
    @action(detail=True, methods=["get"], url_path="history")
    def get_history(self, request, pk=None):
        try:
            history = scoped_instance_history(
                request, 'employee.EmployeeWorkingLocationTransferRequest', company='employee__employee_company', location=('current_location', 'transferred_location'),
                model_name="EmployeeWorkingLocationTransferRequest",
                record_id=pk,
                label="Employee Working Location Transfer Request",
            )
            return Response(history, status=status.HTTP_200_OK)
        except HistoryNotFound as e:
            return Response({"error": str(e)}, status=status.HTTP_404_NOT_FOUND)
        except Exception as e:
            return Response(
                {"error": f"{flatten_error(e)}"},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR,
            )

    @require_permission([permission_name],['audit-view-model'])
    @action(detail=False, methods=["get"], url_path="model-history")
    def get_model_history(self, request):
        try:
            from employee.models import EmployeeWorkingLocationTransferRequest

            history = get_model_history(EmployeeWorkingLocationTransferRequest, request)
            return Response(history, status=status.HTTP_200_OK)
        except Exception as e:
            return Response(
                {
                    "error": f"Error fetching employee working location transfer model history: {flatten_error(e)}"
                },
                status=status.HTTP_400_BAD_REQUEST,
            )
