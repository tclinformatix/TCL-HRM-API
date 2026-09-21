from rest_framework import viewsets, status
from rest_framework.decorators import action
from rest_framework.response import Response
from rest_framework.permissions import IsAuthenticated
from ..utils.utils_industry import IndustryUtils
from manage_permissions.manage_permission_decorators import require_permission
from system_manager.utils.error_handler import flatten_error
from system_manager.utils.audit_history_utils import (
    get_instance_history,
    get_model_history,
)

class IndustryViewset_(viewsets.ViewSet):

    permission_classes = [IsAuthenticated]
    permission_name = "industry"

    @property
    def industry_utils(self):
        return IndustryUtils(self.request)

    # @require_permission([permission_name],['view'])
    @action(detail=False, methods=["GET"], url_path="utils")
    def utils(self, request):
        try:
            return Response(self.industry_utils.industry_utils(),status=status.HTTP_200_OK)
        except Exception as e:
            return Response(
                {"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST
            )

    # @require_permission([permission_name],['view'])
    @action(detail=False, methods=["GET"], url_path="fetch-all")
    def fetch_industries(self, request):
        try:
            return Response(self.industry_utils.fetch_all_industries(),status=status.HTTP_200_OK)
        except Exception as e:
            return Response(
                {"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST
            )

    # @require_permission([permission_name],['create'])
    @action(detail=False, methods=["POST"], url_path="create")
    def create_industry(self, request):
        try:
            return Response(self.industry_utils.create_industry(),status=status.HTTP_200_OK)
        except Exception as e:
            return Response(
                {"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST
            )

    # @require_permission([permission_name],['update'])
    @action(detail=True, methods=["PATCH"], url_path="update")
    def update_industry(self, request,pk=None):
        try:
            return Response(self.industry_utils.update_industry(pk),status=status.HTTP_200_OK)
        except Exception as e:
            return Response(
                {"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST
            )

    # @require_permission([permission_name],['delete'])
    @action(detail=True, methods=["DELETE"], url_path="delete")
    def delete_industry(self, request,pk=None):
        try:
            return Response(self.industry_utils.delete_industry(pk),status=status.HTTP_200_OK)
        except Exception as e:
            return Response(
                {"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST
            )

    # @require_permission([permission_name],['audit-view'])
    @action(detail=True, methods=["get"], url_path="history")
    def get_history(self, request, pk=None):
        try:
            history = get_instance_history(
                model_name="Industry",
                record_id=pk,
                label="Industry",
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
            from ..models import Industry
            history = get_model_history(Industry, request)
            return Response(history, status=status.HTTP_200_OK)
        except Exception as e:
            return Response(
                {
                    "error": f"Error fetching industry model history: {flatten_error(e)}"
                },
                status=status.HTTP_400_BAD_REQUEST,
            )