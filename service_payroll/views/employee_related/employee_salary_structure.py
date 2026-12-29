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
from system_manager.utils.audit_history_utils import HistoryNotFound, scoped_instance_history
from employee.utils.utils_employee_onboarding.submission import OnboardingSubmission
from service_payroll.utils.utils_employee_salary_structure.utils_employee_salary_structure import EmployeeSalaryStructureUtils


class EmployeeSalaryStructureViewSet(viewsets.ViewSet):
    """
    ViewSet for managing employee salary structure assignments.

    Create, update and delete file an onboarding request; the assignment changes when the
    "Employee Onboarding" signatories approve it.
    """
    permission_classes = [IsAuthenticated]
    permission_name = "employee-salary-structures"

    @property
    def _employee_salary_structure_utils(self):
        return EmployeeSalaryStructureUtils(self.request)

    @require_permission([permission_name],['view'])
    @action(detail=False, methods=["GET"], url_path="utils")
    def employee_salary_structure_utils(self, request):
        try:
            return Response(
                self._employee_salary_structure_utils.utils(),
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
                self._employee_salary_structure_utils.fetch_salary_structure(),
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
                self._employee_salary_structure_utils.details(pk),
                status=status.HTTP_200_OK,
            )
        except Exception as e:
            return Response(
                {"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST
            )

    @require_permission([permission_name],['create'])
    @action(detail=False, methods=["POST"], url_path="create")
    def create_salary_structure(self, request):
        try:
            return Response(
                OnboardingSubmission(request).change_salary_assignment('create'),
                status=status.HTTP_201_CREATED,
            )
        except Exception as e:
            return Response(
                {"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST
            )

    @require_permission([permission_name],['update'])
    @action(detail=True, methods=["PATCH"], url_path="update")
    def update_salary_structure(self, request, pk=None):
        try:
            return Response(
                OnboardingSubmission(request).change_salary_assignment('update', pk),
                status=status.HTTP_200_OK,
            )
        except Exception as e:
            return Response(
                {"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST
            )

    @require_permission([permission_name],['delete'])
    @action(detail=True, methods=["DELETE"], url_path="delete")
    def delete_salary_structure(self, request, pk=None):
        try:
            return Response(
                OnboardingSubmission(request).change_salary_assignment('delete', pk),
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
                request, 'service_payroll.EmployeeSalaryStructure', company='employee__employee_company', location='employee__employee_working_location',
                model_name="EmployeeSalaryStructure",
                record_id=pk,
                label="Employee Salary Structure",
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
            from service_payroll.models import EmployeeSalaryStructure

            history = get_model_history(EmployeeSalaryStructure, request)
            return Response(history, status=status.HTTP_200_OK)
        except Exception as e:
            return Response(
                {
                    "error": f"Error fetching employee salary structure model history: {flatten_error(e)}"
                },
                status=status.HTTP_400_BAD_REQUEST,
            )
