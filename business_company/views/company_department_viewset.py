from rest_framework import viewsets, status
from rest_framework.decorators import action
from rest_framework.response import Response
from rest_framework.permissions import IsAuthenticated
from ..utils.utils_company_department import CompanyDepartmentUtils
from manage_permissions.manage_permission_decorators import require_permission
from system_manager.utils.error_handler import flatten_error
from system_manager.utils.audit_history_utils import (
    get_instance_history,
    get_model_history,
)


class CompanyDepartmentViewset_(viewsets.ViewSet):

    permission_classes = [IsAuthenticated]
    permission_name = "company-department"

    @property
    def company_department_utils(self):
        return CompanyDepartmentUtils(self.request)

    @require_permission([permission_name], ['view'])
    @action(detail=False, methods=["GET"], url_path="utils")
    def utils(self, request):
        try:
            return Response(self.company_department_utils.company_department_utils(), status=status.HTTP_200_OK)
        except Exception as e:
            return Response(
                {"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST
            )

    @require_permission([permission_name], ['view'])
    @action(detail=False, methods=["GET"], url_path="fetch-all")
    def fetch_company_departments(self, request):
        try:
            return Response(self.company_department_utils.fetch_all_company_departments(), status=status.HTTP_200_OK)
        except Exception as e:
            return Response(
                {"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST
            )

    @require_permission([permission_name], ['view'])
    @action(detail=True, methods=["GET"], url_path="details")
    def company_department_details(self, request, pk=None):
        try:
            return Response(self.company_department_utils.details(pk), status=status.HTTP_200_OK)
        except Exception as e:
            return Response(
                {"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST
            )

    @require_permission([permission_name], ['create'])
    @action(detail=False, methods=["POST"], url_path="create")
    def create_company_department(self, request):
        try:
            return Response(self.company_department_utils.create_company_department(), status=status.HTTP_200_OK)
        except Exception as e:
            return Response(
                {"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST
            )

    @require_permission([permission_name], ['update'])
    @action(detail=True, methods=["PATCH"], url_path="update")
    def update_company_department(self, request, pk=None):
        try:
            return Response(self.company_department_utils.update_company_department(pk), status=status.HTTP_200_OK)
        except Exception as e:
            return Response(
                {"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST
            )

    @require_permission([permission_name], ['delete'])
    @action(detail=True, methods=["DELETE"], url_path="delete")
    def delete_company_department(self, request, pk=None):
        try:
            return Response(self.company_department_utils.delete_company_department(pk), status=status.HTTP_200_OK)
        except Exception as e:
            return Response(
                {"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST
            )

    @require_permission([permission_name], ['create'])
    @action(detail=False, methods=["POST"], url_path="bulk-create")
    def bulk_create_departments(self, request):
        try:
            return Response(self.company_department_utils.bulk_create_departments(), status=status.HTTP_201_CREATED)
        except Exception as e:
            return Response(
                {"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST
            )

    @require_permission([permission_name], ['assign'])
    @action(detail=False, methods=["POST"], url_path="assign-employee")
    def assign_employee(self, request):
        try:
            return Response(self.company_department_utils.assign_employee_to_department(), status=status.HTTP_200_OK)
        except Exception as e:
            return Response(
                {"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST
            )

    @require_permission([permission_name], ['assign'])
    @action(detail=False, methods=["POST"], url_path="bulk-assign")
    def bulk_assign_employees(self, request):
        try:
            return Response(self.company_department_utils.bulk_assign_employees(), status=status.HTTP_200_OK)
        except Exception as e:
            return Response(
                {"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST
            )

    @require_permission([permission_name], ['audit-view'])
    @action(detail=True, methods=["get"], url_path="history")
    def get_history(self, request, pk=None):
        try:
            history = get_instance_history(
                model_name="CompanyDepartment",
                record_id=pk,
                label="Company Department",
            )
            return Response(history, status=status.HTTP_200_OK)
        except Exception as e:
            return Response(
                {"error": f"{flatten_error(e)}"},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR,
            )

    @require_permission([permission_name], ['audit-view-model'])
    @action(detail=False, methods=["get"], url_path="model-history")
    def get_model_history(self, request):
        try:
            from ..models import CompanyDepartment
            history = get_model_history(CompanyDepartment, request)
            return Response(history, status=status.HTTP_200_OK)
        except Exception as e:
            return Response(
                {
                    "error": f"Error fetching company department model history: {flatten_error(e)}"
                },
                status=status.HTTP_400_BAD_REQUEST,
            )
