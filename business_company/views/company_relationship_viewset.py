from rest_framework import viewsets, status
from rest_framework.decorators import action
from rest_framework.response import Response
from rest_framework.permissions import IsAuthenticated

from ..utils.utils_company_relationship import CompanyRelationshipUtils
from manage_permissions.manage_permission_decorators import require_permission
from system_manager.utils.error_handler import flatten_error
from system_manager.utils.audit_history_utils import (
    get_instance_history,
    get_model_history,
)
from system_manager.utils.audit_history_utils import HistoryNotFound, scoped_instance_history


class CompanyRelationshipViewset_(viewsets.ViewSet):
    """
    ViewSet for Company Relationship operations including CRUD,
    subsidiary/sister/partner lookups, hierarchy mapping, and audit history.
    """

    permission_classes = [IsAuthenticated]
    permission_name = "company-relationship"

    @property
    def company_relationship_utils(self):
        return CompanyRelationshipUtils(self.request)

    # ── Standard REST Routes ──────────────────────────────────────────────────

    @require_permission([permission_name], ['view'])
    def list(self, request):
        return self.fetch_all_relationships(request)

    @require_permission([permission_name], ['view'])
    def retrieve(self, request, pk=None):
        return self.relationship_details(request, pk=pk)

    @require_permission([permission_name], ['create'])
    def create(self, request):
        return self.create_relationship(request)

    @require_permission([permission_name], ['update'])
    def update(self, request, pk=None):
        return self.update_relationship(request, pk=pk)

    @require_permission([permission_name], ['update'])
    def partial_update(self, request, pk=None):
        return self.update_relationship(request, pk=pk)

    @require_permission([permission_name], ['delete'])
    def destroy(self, request, pk=None):
        return self.delete_relationship(request, pk=pk)

    # ── Action Routes ─────────────────────────────────────────────────────────

    @require_permission([permission_name], ['view'])
    @action(detail=False, methods=["GET"], url_path="utils")
    def utils(self, request):
        try:
            return Response(self.company_relationship_utils.company_relationship_utils(), status=status.HTTP_200_OK)
        except Exception as e:
            return Response(
                {"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST
            )

    @require_permission([permission_name], ['view'])
    @action(detail=False, methods=["GET"], url_path="fetch-all")
    def fetch_all_relationships(self, request):
        try:
            return Response(self.company_relationship_utils.fetch_all_company_relationships(), status=status.HTTP_200_OK)
        except Exception as e:
            return Response(
                {"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST
            )

    @require_permission([permission_name], ['view'])
    @action(detail=True, methods=["GET"], url_path="details")
    def relationship_details(self, request, pk=None):
        try:
            return Response(self.company_relationship_utils.details(pk), status=status.HTTP_200_OK)
        except Exception as e:
            return Response(
                {"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST
            )

    @require_permission([permission_name], ['create'])
    @action(detail=False, methods=["POST"], url_path="create")
    def create_relationship(self, request):
        try:
            return Response(self.company_relationship_utils.create_company_relationship(), status=status.HTTP_201_CREATED)
        except Exception as e:
            return Response(
                {"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST
            )

    @require_permission([permission_name], ['update'])
    @action(detail=True, methods=["PATCH", "PUT"], url_path="update")
    def update_relationship(self, request, pk=None):
        try:
            return Response(self.company_relationship_utils.update_company_relationship(pk), status=status.HTTP_200_OK)
        except Exception as e:
            return Response(
                {"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST
            )

    @require_permission([permission_name], ['delete'])
    @action(detail=True, methods=["DELETE"], url_path="delete")
    def delete_relationship(self, request, pk=None):
        try:
            return Response(self.company_relationship_utils.delete_company_relationship(pk), status=status.HTTP_200_OK)
        except Exception as e:
            return Response(
                {"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST
            )

    @require_permission([permission_name], ['view'])
    @action(detail=False, methods=["GET"], url_path=r'hierarchy/(?P<company_id>[^/.]+)')
    def hierarchy(self, request, company_id=None):
        try:
            return Response(self.company_relationship_utils.get_hierarchy(company_id), status=status.HTTP_200_OK)
        except Exception as e:
            return Response(
                {"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST
            )

    @require_permission([permission_name], ['audit-view'])
    @action(detail=True, methods=["GET"], url_path="history")
    def get_history(self, request, pk=None):
        try:
            history = scoped_instance_history(
                request, 'business_company.CompanyRelationship', company=('from_company', 'to_company'),
                model_name="CompanyRelationship",
                record_id=pk,
                label="Company Relationship",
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
            from ..models import CompanyRelationship
            history = get_model_history(CompanyRelationship, request)
            return Response(history, status=status.HTTP_200_OK)
        except Exception as e:
            return Response(
                {
                    "error": f"Error fetching Company Relationship model history: {flatten_error(e)}"
                },
                status=status.HTTP_400_BAD_REQUEST,
            )
