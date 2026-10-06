from rest_framework import viewsets, status
from rest_framework.decorators import action
from rest_framework.response import Response
from rest_framework.permissions import IsAuthenticated
from manage_permissions.manage_permission_decorators import require_permission
from system_manager.utils.error_handler import flatten_error
from ..utils.utils_salary_increment_request import SalaryIncrementManagementUtils
from system_manager.utils.audit_history_utils import get_model_history
from system_manager.utils.audit_history_utils import HistoryNotFound, scoped_instance_history


class SalaryIncrementManagementViewSet(viewsets.ViewSet):

    permission_classes = [IsAuthenticated]
    permission_name = "hr-salary-appraisal"

    @property
    def _utils(self):
        return SalaryIncrementManagementUtils(self.request)

    @require_permission([permission_name],['view_salary_requests'])
    @action(detail=False, methods=["GET"], url_path="utils")
    def fetch_utils(self, request):
        try:
            return Response(self._utils.utils(),status=status.HTTP_200_OK)
        except Exception as e:
            return Response(
                {"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST
            )

    @require_permission([permission_name],['view_salary_requests'])
    @action(detail=False, methods=["GET"], url_path="current-salary")
    def fetch_current_salary(self, request):
        try:
            return Response(self._utils.current_salary(),status=status.HTTP_200_OK)
        except Exception as e:
            return Response(
                {"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST
            )

    @require_permission([permission_name],['view_salary_requests'])
    @action(detail=False, methods=["GET"], url_path="fetch")
    def fetch_all(self, request):
        try:
            return Response(self._utils.fetch_all(),status=status.HTTP_200_OK)
        except Exception as e:
            return Response(
                {"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST
            )

    @require_permission([permission_name],['view_salary_requests'])
    @action(detail=True, methods=["GET"], url_path="details")
    def fetch_details(self, request, pk=None):
        try:
            return Response(self._utils.details(pk),status=status.HTTP_200_OK)
        except Exception as e:
            return Response(
                {"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST
            )

    @require_permission([permission_name],['create_salary_request'])
    @action(detail=False, methods=["POST"], url_path="create")
    def create_request(self, request):
        try:
            return Response(self._utils.create_request(),status=status.HTTP_201_CREATED)
        except Exception as e:
            return Response(
                {"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST
            )

    @require_permission([permission_name],['update_salary_request'])
    @action(detail=True, methods=["PATCH"], url_path="update")
    def update_request(self, request, pk=None):
        try:
            return Response(self._utils.update(pk),status=status.HTTP_200_OK)
        except Exception as e:
            return Response(
                {"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST
            )

    @require_permission([permission_name],['cancel_salary_request'])
    @action(detail=True, methods=["PATCH"], url_path="cancel")
    def cancel_request(self, request, pk=None):
        try:
            return Response(self._utils.cancel_request(pk),status=status.HTTP_200_OK)
        except Exception as e:
            return Response(
                {"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST
            )

    @require_permission([permission_name],['submit_salary_request'])
    @action(detail=True, methods=["POST"], url_path="submit")
    def submit_request(self, request, pk=None):
        try:
            return Response(self._utils.submit(pk),status=status.HTTP_200_OK)
        except Exception as e:
            return Response(
                {"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST
            )

    @require_permission([permission_name],['audit-view'])
    @action(detail=True, methods=["get"], url_path="history")
    def get_history(self, request, pk=None):
        try:
            history = scoped_instance_history(
                request, 'salary_appraisal.SalaryIncrementRequest', company='company', location='employee__employee_working_location',
                model_name="SalaryIncrementRequest",
                record_id=pk,
                label="Salary Increment Request",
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
            from ..models import SalaryIncrementRequest
            history = get_model_history(SalaryIncrementRequest, request)
            return Response(history, status=status.HTTP_200_OK)
        except Exception as e:
            return Response(
                {
                    "error": f"Error fetching Salary Increment Request model history: {flatten_error(e)}"
                },
                status=status.HTTP_400_BAD_REQUEST,
            )
