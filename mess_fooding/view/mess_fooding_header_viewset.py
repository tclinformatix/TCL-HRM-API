import logging
from rest_framework import viewsets, status
from rest_framework.permissions import IsAuthenticated
from rest_framework.decorators import action
from rest_framework.response import Response
from django.core.exceptions import ObjectDoesNotExist, ValidationError as DjangoValidationError
from rest_framework.exceptions import ValidationError as DRFValidationError
from ..util.mess_fooding_header_util import MessFoodingHeaderUtil
from system_manager.utils.error_handler import flatten_error
from system_manager.utils.audit_history_utils import (
    get_instance_history,
    get_model_history,
)
from manage_permissions.manage_permission_decorators import require_permission

logger = logging.getLogger(__name__)

# The utils raise DRF's ValidationError (directly, via PrivateUserData.can_action and via
# serializer.is_valid) and occasionally Django's; both are the caller's mistake.
VALIDATION_ERRORS = (DjangoValidationError, DRFValidationError)


class MessFoodingHeaderViewSet(viewsets.ViewSet):

    def _util(self, request):
        return MessFoodingHeaderUtil(request)

    @require_permission(['mess-fooding-header'],['view'])
    @action(detail=False, methods=["GET"], url_path="list", permission_classes=[IsAuthenticated])
    def list_mess_fooding_header(self, request):
        try:
            data = self._util(request).fetch_mess_fooding_header()
            return Response(data, status=status.HTTP_200_OK)
        except VALIDATION_ERRORS as e:
            return Response({"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST)
        except ObjectDoesNotExist as e:
            return Response({"error": flatten_error(e)}, status=status.HTTP_404_NOT_FOUND)
        except Exception as e:
            logger.error(f"Error listing mess fooding header: {flatten_error(e)}", exc_info=True)
            return Response({"error": flatten_error(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_permission(['mess-fooding-header'],['view'])
    @action(detail=True, methods=["GET"], url_path="details", permission_classes=[IsAuthenticated])
    def get_mess_fooding_header(self, request, pk=None):
        try:
            data = self._util(request).get_mess_fooding_header(pk)
            return Response(data, status=status.HTTP_200_OK)
        except VALIDATION_ERRORS as e:
            return Response({"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST)
        except ObjectDoesNotExist as e:
            return Response({"error": flatten_error(e)}, status=status.HTTP_404_NOT_FOUND)
        except Exception as e:
            logger.error(f"Error getting mess fooding header with pk {pk}: {flatten_error(e)}", exc_info=True)
            return Response({"error": flatten_error(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_permission(['mess-fooding-header'],['create'])
    @action(detail=False, methods=["POST"], url_path="create", permission_classes=[IsAuthenticated])
    def create_mess_fooding_header(self, request):
        try:
            data = self._util(request).create_mess_fooding_header()
            return Response(data, status=status.HTTP_200_OK)
        except VALIDATION_ERRORS as e:
            return Response({"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST)
        except ObjectDoesNotExist as e:
            return Response({"error": flatten_error(e)}, status=status.HTTP_404_NOT_FOUND)
        except Exception as e:
            logger.error(f"Error creating mess fooding header: {flatten_error(e)}", exc_info=True)
            return Response({"error": flatten_error(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_permission(['mess-fooding-header'],['update'])
    @action(detail=True, methods=["PATCH"], url_path="update", permission_classes=[IsAuthenticated])
    def update_mess_fooding_header(self, request, pk=None):
        try:
            data = self._util(request).update_mess_fooding_header(pk)
            return Response(data, status=status.HTTP_200_OK)
        except VALIDATION_ERRORS as e:
            return Response({"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST)
        except ObjectDoesNotExist as e:
            return Response({"error": flatten_error(e)}, status=status.HTTP_404_NOT_FOUND)
        except Exception as e:
            logger.error(f"Error updating mess fooding header with pk {pk}: {flatten_error(e)}", exc_info=True)
            return Response({"error": flatten_error(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_permission(['mess-fooding-header'],['delete'])
    @action(detail=True, methods=["DELETE"], url_path="delete", permission_classes=[IsAuthenticated])
    def delete_mess_fooding_header(self, request, pk=None):
        try:
            self._util(request).delete_mess_fooding_header(pk)
            return Response({'success': True, 'message': f'Mess Fooding Header with pk: {pk} Deleted Successfully'}, status=status.HTTP_200_OK)
        except VALIDATION_ERRORS as e:
            return Response({"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST)
        except ObjectDoesNotExist as e:
            return Response({"error": flatten_error(e)}, status=status.HTTP_404_NOT_FOUND)
        except Exception as e:
            logger.error(f"Error deleting mess fooding header with pk {pk}: {flatten_error(e)}", exc_info=True)
            return Response({"error": flatten_error(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_permission(['mess-fooding-header'],['audit-view'])
    @action(detail=True, methods=["GET"], url_path="history", permission_classes=[IsAuthenticated])
    def get_history(self, request, pk=None):
        try:
            self._util(request).ensure_accessible(pk)
            history = get_instance_history(
                model_name="MessFoodingHeader",
                record_id=pk,
                label="Mess Fooding Header",
            )
            return Response(history, status=status.HTTP_200_OK)
        except VALIDATION_ERRORS as e:
            return Response({"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST)
        except ObjectDoesNotExist as e:
            return Response({"error": flatten_error(e)}, status=status.HTTP_404_NOT_FOUND)
        except Exception as e:
            logger.error(f"Error fetching mess fooding header history with pk {pk}: {flatten_error(e)}", exc_info=True)
            return Response({"error": flatten_error(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_permission(['mess-fooding-header'],['audit-view-model'])
    @action(detail=False, methods=["GET"], url_path="model-history", permission_classes=[IsAuthenticated])
    def get_model_history(self, request):
        try:
            from ..models import MessFoodingHeader
            history = get_model_history(MessFoodingHeader, request)
            return Response(history, status=status.HTTP_200_OK)
        except Exception as e:
            logger.error(f"Error fetching mess fooding header model history: {flatten_error(e)}", exc_info=True)
            return Response({"error": f"Error fetching mess fooding header model history: {flatten_error(e)}"}, status=status.HTTP_400_BAD_REQUEST)
