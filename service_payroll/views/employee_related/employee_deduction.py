from rest_framework import viewsets, status
from rest_framework.decorators import action
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from manage_permissions.manage_permission_decorators import require_permission
from system_manager.utils.error_handler import flatten_error
from system_manager.utils.audit_history_utils import (
    get_instance_history,
    get_model_history,
)
from service_payroll.utils.utils_employee_benefits_and_deductions.utils_employee_deduction import EmployeeDeductionsUtils


class EmployeeDeductionViewSet(viewsets.ViewSet):
    """
    ViewSet for managing employee deductions.
    """
    permission_classes = [IsAuthenticated]
    permission_name = "employee-deductions"

    @property
    def _employee_deductions_utils(self):
        return EmployeeDeductionsUtils(self.request)

    @require_permission([permission_name],['view'])
    @action(detail=False, methods=["GET"], url_path="utils")
    def employee_deduction_utils(self, request):
        try:
            return Response(
                self._employee_deductions_utils.utils(),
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
                self._employee_deductions_utils.fetch_all(),
                status=status.HTTP_200_OK,
            )
        except Exception as e:
            return Response(
                {"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST
            )

    @require_permission([permission_name],['view'])
    @action(detail=True, methods=["GET"], url_path="details")
    def fetch_details(self, request, pk=None):
        try:
            return Response(
                self._employee_deductions_utils.details(pk),
                status=status.HTTP_200_OK,
            )
        except Exception as e:
            return Response(
                {"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST
            )

    @require_permission([permission_name],['create'])
    @action(detail=False, methods=["POST"], url_path="create")
    def create_deduction(self, request):
        try:
            return Response(
                self._employee_deductions_utils.create(),
                status=status.HTTP_201_CREATED,
            )
        except Exception as e:
            return Response(
                {"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST
            )

    @require_permission([permission_name],['update'])
    @action(detail=True, methods=["PATCH"], url_path="update")
    def update_deduction(self, request, pk=None):
        try:
            return Response(
                self._employee_deductions_utils.update(pk),
                status=status.HTTP_200_OK,
            )
        except Exception as e:
            return Response(
                {"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST
            )

    @require_permission([permission_name],['delete'])
    @action(detail=True, methods=["DELETE"], url_path="delete")
    def delete_deduction(self, request, pk=None):
        try:
            return Response(
                self._employee_deductions_utils.delete(pk),
                status=status.HTTP_200_OK,
            )
        except Exception as e:
            return Response(
                {"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST
            )

    @require_permission([permission_name],['create'])
    @action(detail=False, methods=["POST"], url_path="bulk-create")
    def bulk_create_deductions(self, request):
        try:
            return Response(
                self._employee_deductions_utils.bulk_create(),
                status=status.HTTP_201_CREATED,
            )
        except Exception as e:
            return Response(
                {"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST
            )

    @require_permission([permission_name],['bulk_upload'])
    @action(detail=False, methods=["GET"], url_path="download-template")
    def download_template_file(self, request):
        try:
            return self._employee_deductions_utils.download_template()
        except Exception as e:
            return Response(
                {"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST
            )

    @require_permission([permission_name],['bulk_upload'])
    @action(detail=False, methods=["POST"], url_path="bulk-create-from-excel")
    def bulk_add_deductions(self, request):
        try:
            data = self._employee_deductions_utils.bulk_create_from_excel()
            return Response(
                data,
                status=status.HTTP_207_MULTI_STATUS if data['errors'] else status.HTTP_201_CREATED,
            )
        except Exception as e:
            return Response(
                {"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST
            )

    @require_permission([permission_name],['audit-view'])
    @action(detail=True, methods=["get"], url_path="history")
    def get_history(self, request, pk=None):
        try:
            history = get_instance_history(
                model_name="EmployeeDeduction",
                record_id=pk,
                label="Employee Deduction",
            )
            return Response(history, status=status.HTTP_200_OK)
        except Exception as e:
            return Response(
                {"error": f"{flatten_error(e)}"},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR,
            )

    @require_permission([permission_name],['audit-view-model'])
    @action(detail=False, methods=["get"], url_path="model-history")
    def get_model_history(self, request):
        try:
            from service_payroll.models import EmployeeDeduction

            history = get_model_history(EmployeeDeduction, request)
            return Response(history, status=status.HTTP_200_OK)
        except Exception as e:
            return Response(
                {
                    "error": f"Error fetching employee deduction model history: {flatten_error(e)}"
                },
                status=status.HTTP_400_BAD_REQUEST,
            )
