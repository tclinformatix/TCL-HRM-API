from rest_framework import viewsets, status
from rest_framework.decorators import action
from rest_framework.response import Response
from rest_framework.permissions import IsAuthenticated
from ..utils.utils_company_group import CompanyGroupUtils
from manage_permissions.manage_permission_decorators import require_permission
from system_manager.utils.error_handler import flatten_error
from system_manager.utils.audit_history_utils import (
    get_instance_history,
    get_model_history,
)

class CompanyGroupViewset_(viewsets.ViewSet):

    permission_classes = [IsAuthenticated]
    permission_name = "company_group"

    @property
    def company_group_utils(self):
        return CompanyGroupUtils(self.request)

    # @require_permission([permission_name],['view'])
    @action(detail=False, methods=["GET"], url_path="fetch-all")
    def fetch_company_groups(self, request):
        try:
            return Response(self.company_group_utils.fetch_all_company_groups(),status=status.HTTP_200_OK)
        except Exception as e:
            return Response(
                {"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST
            )

    # @require_permission([permission_name],['view'])
    @action(detail=True, methods=["GET"], url_path="detail")
    def fetch_company_group(self, request,pk=None):
        try:
            return Response(self.company_group_utils.details(pk),status=status.HTTP_200_OK)
        except Exception as e:
            return Response(
                {"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST
            )

    # @require_permission([permission_name],['create'])
    @action(detail=False, methods=["POST"], url_path="create")
    def create_company_group(self, request):
        try:
            return Response(self.company_group_utils.create_company_group(),status=status.HTTP_200_OK)
        except Exception as e:
            return Response(
                {"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST
            )

    # @require_permission([permission_name],['update'])
    @action(detail=True, methods=["PATCH"], url_path="update")
    def update_company_group(self, request,pk=None):
        try:
            return Response(self.company_group_utils.update_company_group(pk),status=status.HTTP_200_OK)
        except Exception as e:
            return Response(
                {"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST
            )

    # @require_permission([permission_name],['delete'])
    @action(detail=True, methods=["DELETE"], url_path="delete")
    def delete_company_group(self, request,pk=None):
        try:
            return Response(self.company_group_utils.delete_company_group(pk),status=status.HTTP_200_OK)
        except Exception as e:
            return Response(
                {"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST
            )

    # @require_permission([permission_name],['audit-view'])
    @action(detail=True, methods=["get"], url_path="history")
    def get_history(self, request, pk=None):
        try:
            history = get_instance_history(
                model_name="CompanyGroup",
                record_id=pk,
                label="Company Group",
            )
            return Response(history, status=status.HTTP_200_OK)
        except Exception as e:
            return Response(
                {"error": f"{flatten_error(e)}"},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR,
            )

    # @require_permission([permission_name],['audit-view-model'])
    @action(detail=False, methods=["get"], url_path="model-history")
    def get_model_history(self, request):
        try:
            from ..models import CompanyGroup
            history = get_model_history(CompanyGroup, request)
            return Response(history, status=status.HTTP_200_OK)
        except Exception as e:
            return Response(
                {
                    "error": f"Error fetching Company Group model history: {flatten_error(e)}"
                },
                status=status.HTTP_400_BAD_REQUEST,
            )