from rest_framework import viewsets, status
from rest_framework.decorators import action
from rest_framework.response import Response
from rest_framework.permissions import IsAuthenticated
from ...utils.utils_salary_structures.utils_salary_structures import SalaryStructureUtils
from manage_permissions.manage_permission_decorators import require_permission
from system_manager.utils.error_handler import flatten_error
from system_manager.utils.audit_history_utils import (
    get_instance_history,
    get_model_history,
)


class SalaryStructureViewSet(viewsets.ViewSet):

    permission_classes = [IsAuthenticated]
    permission_name = "salary-structures"

    @property
    def salary_structure_utils(self):
        return SalaryStructureUtils(self.request)

    @require_permission([permission_name],['view'])
    @action(detail=False, methods=["GET"], url_path="utils")
    def utils(self, request):
        try:
            return Response(self.salary_structure_utils.utils(),status=status.HTTP_200_OK)
        except Exception as e:
            return Response(
                {"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST
            )

    @require_permission([permission_name,'salary-allowance-deduction','employee-salary-management','salary-increment-approval'],['view'])
    @action(detail=False, methods=["GET"], url_path="fetch-all")
    def fetch_all(self, request):
        try:
            return Response(self.salary_structure_utils.fetch_all(),status=status.HTTP_200_OK)
        except Exception as e:
            return Response(
                {"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST
            )

    @require_permission([permission_name,'salary-allowance-deduction'],['view'])
    @action(detail=True, methods=["GET"], url_path="details")
    def fetch_details(self, request, pk=None):
        try:
            return Response(self.salary_structure_utils.details(pk),status=status.HTTP_200_OK)
        except Exception as e:
            return Response(
                {"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST
            )

    @require_permission([permission_name],['create'])
    @action(detail=False, methods=["POST"], url_path="create")
    def create_salary_structure(self, request):
        try:
            return Response(self.salary_structure_utils.create(),status=status.HTTP_201_CREATED)
        except Exception as e:
            return Response(
                {"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST
            )

    @require_permission([permission_name],['update'])
    @action(detail=True, methods=["PATCH"], url_path="update")
    def update_salary_structure(self, request, pk=None):
        try:
            return Response(self.salary_structure_utils.update(pk),status=status.HTTP_200_OK)
        except Exception as e:
            return Response(
                {"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST
            )

    @require_permission([permission_name],['delete'])
    @action(detail=True, methods=["DELETE"], url_path="delete")
    def delete_salary_structure(self, request, pk=None):
        try:
            return Response(self.salary_structure_utils.delete(pk),status=status.HTTP_200_OK)
        except Exception as e:
            return Response(
                {"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST
            )

    @require_permission([permission_name],['create'])
    @action(detail=True, methods=["POST"], url_path="clone")
    def clone_salary_structure(self, request, pk=None):
        try:
            return Response(self.salary_structure_utils.clone(pk),status=status.HTTP_201_CREATED)
        except Exception as e:
            return Response(
                {"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST
            )

    @require_permission([permission_name,'salary-allowance-deduction'],['view','analysis'])
    @action(detail=True, methods=["GET"], url_path="breakdown")
    def breakdown(self, request, pk=None):
        try:
            return Response(self.salary_structure_utils.breakdown(pk),status=status.HTTP_200_OK)
        except Exception as e:
            return Response(
                {"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST
            )

    @require_permission([permission_name],['analysis'])
    @action(detail=True, methods=["GET"], url_path="validate")
    def validate_salary_structure(self, request, pk=None):
        try:
            return Response(self.salary_structure_utils.validate(pk),status=status.HTTP_200_OK)
        except Exception as e:
            return Response(
                {"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST
            )

    @require_permission([permission_name],['analysis'])
    @action(detail=False, methods=["POST"], url_path="compare")
    def compare(self, request):
        try:
            return Response(self.salary_structure_utils.compare(),status=status.HTTP_200_OK)
        except Exception as e:
            return Response(
                {"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST
            )

    @require_permission([permission_name],['analysis'])
    @action(detail=False, methods=["GET"], url_path="summary")
    def summary(self, request):
        try:
            return Response(self.salary_structure_utils.summary(),status=status.HTTP_200_OK)
        except Exception as e:
            return Response(
                {"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST
            )

    @require_permission([permission_name],['view'])
    @action(detail=True, methods=["GET"], url_path="employees")
    def fetch_employees(self, request, pk=None):
        try:
            return Response(self.salary_structure_utils.fetch_employees(pk),status=status.HTTP_200_OK)
        except Exception as e:
            return Response(
                {"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST
            )

    @require_permission([permission_name],['assign'])
    @action(detail=True, methods=["POST"], url_path="assign-employees")
    def assign_employees(self, request, pk=None):
        try:
            return Response(self.salary_structure_utils.assign_employees(pk),status=status.HTTP_200_OK)
        except Exception as e:
            return Response(
                {"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST
            )

    @require_permission([permission_name],['delete'])
    @action(detail=True, methods=["POST"], url_path="remove-employees")
    def remove_employees(self, request, pk=None):
        try:
            return Response(self.salary_structure_utils.remove_employees(pk),status=status.HTTP_200_OK)
        except Exception as e:
            return Response(
                {"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST
            )

    @require_permission([permission_name],['audit-view'])
    @action(detail=True, methods=["get"], url_path="history")
    def get_history(self, request, pk=None):
        try:
            history = get_instance_history(
                model_name="SalaryStructure",
                record_id=pk,
                label="Salary Structure",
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
            from ...models import SalaryStructure
            history = get_model_history(SalaryStructure, request)
            return Response(history, status=status.HTTP_200_OK)
        except Exception as e:
            return Response(
                {
                    "error": f"Error fetching Salary Structure model history: {flatten_error(e)}"
                },
                status=status.HTTP_400_BAD_REQUEST,
            )
