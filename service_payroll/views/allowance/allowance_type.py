from rest_framework import viewsets, status
from rest_framework.decorators import action
from rest_framework.response import Response
from rest_framework.permissions import IsAuthenticated
from ...utils.utils_benefits_and_deduuction_type.utils_benefits import AllowanceTypeUtils
from manage_permissions.manage_permission_decorators import require_permission
from system_manager.utils.error_handler import flatten_error
from system_manager.utils.audit_history_utils import (
    get_instance_history,
    get_model_history,
)


class AllowanceTypeViewSet(viewsets.ViewSet):

    permission_classes = [IsAuthenticated]
    permission_name = "salary-allowance-type"

    @property
    def allowance_type_utils(self):
        return AllowanceTypeUtils(self.request)

    @require_permission([permission_name],['view'])
    @action(detail=False, methods=["GET"], url_path="utils")
    def utils(self, request):
        try:
            return Response(self.allowance_type_utils.utils(),status=status.HTTP_200_OK)
        except Exception as e:
            return Response(
                {"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST
            )

    @require_permission([permission_name,'salary-structures'],['view'])
    @action(detail=False, methods=["GET"], url_path="fetch-all")
    def fetch_all(self, request):
        try:
            return Response(self.allowance_type_utils.fetch_all(),status=status.HTTP_200_OK)
        except Exception as e:
            return Response(
                {"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST
            )

    @require_permission([permission_name],['view'])
    @action(detail=True, methods=["GET"], url_path="details")
    def fetch_details(self, request, pk=None):
        try:
            return Response(self.allowance_type_utils.details(pk),status=status.HTTP_200_OK)
        except Exception as e:
            return Response(
                {"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST
            )

    @require_permission([permission_name],['create'])
    @action(detail=False, methods=["POST"], url_path="create")
    def create_allowance_type(self, request):
        try:
            return Response(self.allowance_type_utils.create(),status=status.HTTP_201_CREATED)
        except Exception as e:
            return Response(
                {"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST
            )

    @require_permission([permission_name],['update'])
    @action(detail=True, methods=["PATCH"], url_path="update")
    def update_allowance_type(self, request, pk=None):
        try:
            return Response(self.allowance_type_utils.update(pk),status=status.HTTP_200_OK)
        except Exception as e:
            return Response(
                {"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST
            )

    @require_permission([permission_name],['delete'])
    @action(detail=True, methods=["DELETE"], url_path="delete")
    def delete_allowance_type(self, request, pk=None):
        try:
            return Response(self.allowance_type_utils.delete(pk),status=status.HTTP_200_OK)
        except Exception as e:
            return Response(
                {"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST
            )

    @require_permission([permission_name],['audit-view'])
    @action(detail=True, methods=["get"], url_path="history")
    def get_history(self, request, pk=None):
        try:
            history = get_instance_history(
                model_name="AllowanceType",
                record_id=pk,
                label="Allowance Type",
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
            from ...models import AllowanceType
            history = get_model_history(AllowanceType, request)
            return Response(history, status=status.HTTP_200_OK)
        except Exception as e:
            return Response(
                {
                    "error": f"Error fetching Allowance Type model history: {flatten_error(e)}"
                },
                status=status.HTTP_400_BAD_REQUEST,
            )
