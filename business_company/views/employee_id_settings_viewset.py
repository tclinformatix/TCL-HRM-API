from rest_framework import viewsets, status
from rest_framework.decorators import action
from rest_framework.response import Response
from rest_framework.permissions import IsAuthenticated

from ..utils.utils_employee_id_settings import CompanyEmployeeIdSettingsUtils
from manage_permissions.manage_permission_decorators import require_permission
from system_manager.utils.error_handler import flatten_error
from system_manager.utils.audit_history_utils import (
    get_instance_history,
    get_model_history,
)
from system_manager.utils.audit_history_utils import HistoryNotFound, scoped_instance_history


class CompanyEmployeeIdSettingsViewset_(viewsets.ViewSet):
    """
    ViewSet for Company Employee ID Creation Settings operations including
    CRUD, preview, ID generation, sequence analysis, validation, sync, and audit history.
    """

    permission_classes = [IsAuthenticated]
    permission_name = "employee-id-settings"

    @property
    def employee_id_settings_utils(self):
        return CompanyEmployeeIdSettingsUtils(self.request)

    # ── Standard REST Routes ──────────────────────────────────────────────────

    @require_permission([permission_name], ['view'])
    def list(self, request):
        return self.fetch_employee_id_settings(request)

    @require_permission([permission_name], ['view'])
    def retrieve(self, request, pk=None):
        return self.employee_id_settings_details(request, pk=pk)

    @require_permission([permission_name], ['create'])
    def create(self, request):
        return self.create_employee_id_settings(request)

    @require_permission([permission_name], ['update'])
    def update(self, request, pk=None):
        return self.update_employee_id_settings(request, pk=pk)

    @require_permission([permission_name], ['update'])
    def partial_update(self, request, pk=None):
        return self.update_employee_id_settings(request, pk=pk)

    @require_permission([permission_name], ['delete'])
    def destroy(self, request, pk=None):
        return self.delete_employee_id_settings(request, pk=pk)

    # ── Action Routes ─────────────────────────────────────────────────────────

    @require_permission([permission_name], ['view'])
    @action(detail=False, methods=["GET"], url_path="utils")
    def utils(self, request):
        try:
            return Response(self.employee_id_settings_utils.employee_id_settings_utils(), status=status.HTTP_200_OK)
        except Exception as e:
            return Response(
                {"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST
            )

    @require_permission([permission_name], ['view'])
    @action(detail=False, methods=["GET"], url_path="fetch-all")
    def fetch_employee_id_settings(self, request):
        try:
            return Response(self.employee_id_settings_utils.fetch_all_employee_id_settings(), status=status.HTTP_200_OK)
        except Exception as e:
            return Response(
                {"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST
            )

    @require_permission([permission_name], ['view'])
    @action(detail=True, methods=["GET"], url_path="details")
    def employee_id_settings_details(self, request, pk=None):
        try:
            return Response(self.employee_id_settings_utils.details(pk), status=status.HTTP_200_OK)
        except Exception as e:
            return Response(
                {"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST
            )

    @require_permission([permission_name], ['create'])
    @action(detail=False, methods=["POST"], url_path="create")
    def create_employee_id_settings(self, request):
        try:
            return Response(self.employee_id_settings_utils.create_employee_id_settings(), status=status.HTTP_201_CREATED)
        except Exception as e:
            return Response(
                {"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST
            )

    @require_permission([permission_name], ['update'])
    @action(detail=True, methods=["PATCH"], url_path="update")
    def update_employee_id_settings(self, request, pk=None):
        try:
            return Response(self.employee_id_settings_utils.update_employee_id_settings(pk), status=status.HTTP_200_OK)
        except Exception as e:
            return Response(
                {"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST
            )

    @require_permission([permission_name], ['delete'])
    @action(detail=True, methods=["DELETE"], url_path="delete")
    def delete_employee_id_settings(self, request, pk=None):
        try:
            return Response(self.employee_id_settings_utils.delete_employee_id_settings(pk), status=status.HTTP_200_OK)
        except Exception as e:
            return Response(
                {"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST
            )

    @require_permission([permission_name, 'add-employee'], ['view', 'preview', 'generate'])
    @action(detail=False, methods=["POST"], url_path="preview")
    def preview(self, request):
        try:
            return Response(self.employee_id_settings_utils.preview_employee_id(), status=status.HTTP_200_OK)
        except Exception as e:
            return Response(
                {"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST
            )

    @require_permission([permission_name, 'add-employee'], ['view', 'generate'])
    @action(detail=False, methods=["POST"], url_path="generate-employee-id")
    def generate_employee_id(self, request):
        try:
            return Response(self.employee_id_settings_utils.generate_employee_id(), status=status.HTTP_201_CREATED)
        except Exception as e:
            return Response(
                {"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST
            )

    @require_permission([permission_name], ['view', 'analysis'])
    @action(detail=True, methods=["GET"], url_path="analyze-existing-ids")
    def analyze_existing_ids(self, request, pk=None):
        try:
            return Response(self.employee_id_settings_utils.analyze_existing_ids(pk), status=status.HTTP_200_OK)
        except Exception as e:
            return Response(
                {"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST
            )

    @require_permission([permission_name], ['view', 'analysis'])
    @action(detail=False, methods=["POST"], url_path="analyze-specific-combination")
    def analyze_specific_combination(self, request):
        try:
            return Response(self.employee_id_settings_utils.analyze_specific_combination(), status=status.HTTP_200_OK)
        except Exception as e:
            return Response(
                {"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST
            )

    @require_permission([permission_name], ['view', 'update'])
    @action(detail=True, methods=["POST"], url_path="validate-settings")
    def validate_settings(self, request, pk=None):
        try:
            return Response(self.employee_id_settings_utils.validate_settings(pk), status=status.HTTP_200_OK)
        except Exception as e:
            return Response(
                {"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST
            )

    @require_permission([permission_name], ['update', 'analysis'])
    @action(detail=True, methods=["POST"], url_path="sync-with-existing-data")
    def sync_with_existing_data(self, request, pk=None):
        try:
            return Response(self.employee_id_settings_utils.sync_with_existing_data(pk), status=status.HTTP_200_OK)
        except Exception as e:
            return Response(
                {"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST
            )

    @require_permission([permission_name], ['view'])
    @action(detail=False, methods=["GET"], url_path="usage-statistics")
    def usage_statistics(self, request):
        try:
            return Response(self.employee_id_settings_utils.usage_statistics(), status=status.HTTP_200_OK)
        except Exception as e:
            return Response(
                {"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST
            )

    @require_permission([permission_name, 'add-employee'], ['view'])
    @action(detail=False, methods=["POST"], url_path="validate-employee-id")
    def validate_employee_id(self, request):
        try:
            return Response(self.employee_id_settings_utils.validate_employee_id(), status=status.HTTP_200_OK)
        except Exception as e:
            return Response(
                {"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST
            )

    @require_permission([permission_name], ['audit-view'])
    @action(detail=True, methods=["GET"], url_path="history")
    def get_history(self, request, pk=None):
        try:
            history = scoped_instance_history(
                request, 'business_company.EmployeeIDCreationSettings', company='company',
                model_name="EmployeeIDCreationSettings",
                record_id=pk,
                label="Employee ID Setting",
            )
            return Response(history, status=status.HTTP_200_OK)
        except HistoryNotFound as e:
            return Response({"error": str(e)}, status=status.HTTP_404_NOT_FOUND)
        except Exception as e:
            return Response(
                {"error": f"{flatten_error(e)}"},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR,
            )

    @require_permission([permission_name], ['audit-view-model'])
    @action(detail=False, methods=["GET"], url_path="model-history")
    def get_model_history(self, request):
        try:
            from ..models import EmployeeIDCreationSettings
            history = get_model_history(EmployeeIDCreationSettings, request)
            return Response(history, status=status.HTTP_200_OK)
        except Exception as e:
            return Response(
                {
                    "error": f"Error fetching Employee ID Settings model history: {flatten_error(e)}"
                },
                status=status.HTTP_400_BAD_REQUEST,
            )
