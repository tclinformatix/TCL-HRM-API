from rest_framework import viewsets, status
from rest_framework.decorators import action
from rest_framework.response import Response
from rest_framework.permissions import IsAuthenticated

from ..utils.utils_company_designation import CompanyDesignationUtils
from manage_permissions.manage_permission_decorators import require_permission
from system_manager.utils.error_handler import flatten_error
from system_manager.utils.audit_history_utils import (
    get_instance_history,
    get_model_history,
)


class CompanyDesignationViewset_(viewsets.ViewSet):
    """
    ViewSet for Company Designation operations including CRUD, bulk actions,
    employee assignments, and audit logs.
    """

    permission_classes = [IsAuthenticated]
    permission_name = "designation"

    @property
    def company_designation_utils(self):
        return CompanyDesignationUtils(self.request)

    @require_permission([permission_name], ['view'])
    @action(detail=False, methods=["GET"], url_path="utils")
    def utils(self, request):
        try:
            return Response(self.company_designation_utils.company_designation_utils(), status=status.HTTP_200_OK)
        except Exception as e:
            return Response(
                {"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST
            )

    @require_permission([permission_name, 'employee-list', 'add-employee', 'generate-documents', 'salary-increment-approval'], ['view'])
    @action(detail=False, methods=["GET"], url_path="fetch-all")
    def fetch_all_designations(self, request):
        try:
            return Response(self.company_designation_utils.fetch_all_designations(), status=status.HTTP_200_OK)
        except Exception as e:
            return Response(
                {"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST
            )

    @require_permission([permission_name], ['view'])
    @action(detail=True, methods=["GET"], url_path="details")
    def designation_details(self, request, pk=None):
        try:
            return Response(self.company_designation_utils.details(pk), status=status.HTTP_200_OK)
        except Exception as e:
            return Response(
                {"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST
            )

    @require_permission([permission_name], ['view'])
    @action(detail=True, methods=["GET"], url_path="fetch-designation")
    def fetch_designation(self, request, pk=None):
        try:
            return Response(self.company_designation_utils.details(pk), status=status.HTTP_200_OK)
        except Exception as e:
            return Response(
                {"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST
            )

    @require_permission([permission_name, 'company-department'], ['create'])
    @action(detail=False, methods=["POST"], url_path="create")
    def create_designation(self, request):
        try:
            return Response(self.company_designation_utils.create_company_designation(), status=status.HTTP_201_CREATED)
        except Exception as e:
            return Response(
                {"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST
            )

    @require_permission([permission_name], ['update'])
    @action(detail=True, methods=["PUT", "PATCH"], url_path="update")
    def update_designation(self, request, pk=None):
        try:
            return Response(self.company_designation_utils.update_company_designation(pk), status=status.HTTP_200_OK)
        except Exception as e:
            return Response(
                {"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST
            )

    @require_permission([permission_name], ['delete'])
    @action(detail=True, methods=["DELETE"], url_path="delete")
    def delete_designation(self, request, pk=None):
        try:
            self.company_designation_utils.delete_company_designation(pk)
            return Response(
                {"message": "Designation deleted successfully"},
                status=status.HTTP_204_NO_CONTENT
            )
        except Exception as e:
            return Response(
                {"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST
            )

    @require_permission([permission_name], ['create'])
    @action(detail=False, methods=["POST"], url_path="bulk-create")
    def bulk_create_designations(self, request):
        try:
            return Response(self.company_designation_utils.bulk_create_designations(), status=status.HTTP_201_CREATED)
        except Exception as e:
            return Response(
                {"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST
            )

    @require_permission([permission_name, 'company-department'], ['assign'])
    @action(detail=False, methods=["POST"], url_path="assign-employee")
    def assign_employee(self, request):
        try:
            return Response(self.company_designation_utils.assign_employee_to_designation(), status=status.HTTP_200_OK)
        except Exception as e:
            return Response(
                {"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST
            )

    @require_permission([permission_name, 'company-department'], ['assign'])
    @action(detail=False, methods=["POST"], url_path="assign-employee-designation")
    def assign_employee_designation(self, request):
        try:
            return Response(self.company_designation_utils.assign_employee_to_designation(), status=status.HTTP_200_OK)
        except Exception as e:
            return Response(
                {"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST
            )

    @require_permission([permission_name], ['assign'])
    @action(detail=False, methods=["POST"], url_path="remove-employee-designation")
    def remove_employee_designation(self, request):
        try:
            return Response(self.company_designation_utils.remove_employee_designation(), status=status.HTTP_200_OK)
        except Exception as e:
            return Response(
                {"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST
            )

    @require_permission([permission_name], ['assign'])
    @action(detail=False, methods=["POST"], url_path="bulk-assign")
    def bulk_assign(self, request):
        try:
            return Response(self.company_designation_utils.bulk_assign_employees(), status=status.HTTP_200_OK)
        except Exception as e:
            return Response(
                {"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST
            )

    @require_permission([permission_name], ['assign'])
    @action(detail=False, methods=["POST"], url_path="bulk-assign-employees")
    def bulk_assign_employees(self, request):
        try:
            return Response(self.company_designation_utils.bulk_assign_employees(), status=status.HTTP_200_OK)
        except Exception as e:
            return Response(
                {"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST
            )

    @require_permission([permission_name, 'company-department'], ['view'])
    @action(detail=True, methods=["GET"], url_path="employees")
    def get_employees(self, request, pk=None):
        try:
            return Response(self.company_designation_utils.get_designation_employees(pk), status=status.HTTP_200_OK)
        except Exception as e:
            return Response(
                {"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST
            )

    @require_permission([permission_name, 'company-department'], ['view'])
    @action(detail=True, methods=["GET"], url_path="get-employees-designation")
    def get_employees_designation(self, request, pk=None):
        try:
            return Response(self.company_designation_utils.get_designation_employees(pk), status=status.HTTP_200_OK)
        except Exception as e:
            return Response(
                {"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST
            )

    @require_permission([permission_name, 'company-department'], ['view'])
    @action(detail=False, methods=["GET"], url_path="by-department/(?P<department_id>[^/.]+)")
    def get_by_department(self, request, department_id=None):
        try:
            return Response(self.company_designation_utils.get_by_department(department_id), status=status.HTTP_200_OK)
        except Exception as e:
            return Response(
                {"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST
            )

    @require_permission([permission_name], ['audit-view'])
    @action(detail=True, methods=["GET"], url_path="history")
    def get_history(self, request, pk=None):
        try:
            history = get_instance_history(
                model_name="Designation",
                record_id=pk,
                label="Designation",
            )
            return Response(history, status=status.HTTP_200_OK)
        except Exception as e:
            return Response(
                {"error": f"{flatten_error(e)}"},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR,
            )

    @require_permission([permission_name], ['audit-view-model'])
    @action(detail=False, methods=["GET"], url_path="model-history")
    def get_model_history(self, request):
        try:
            from ..models import Designation
            history = get_model_history(Designation, request)
            return Response(history, status=status.HTTP_200_OK)
        except Exception as e:
            return Response(
                {
                    "error": f"Error fetching designation model history: {flatten_error(e)}"
                },
                status=status.HTTP_400_BAD_REQUEST,
            )
