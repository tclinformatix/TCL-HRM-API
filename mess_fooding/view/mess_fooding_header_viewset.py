import logging
from rest_framework import viewsets, status
from rest_framework.permissions import IsAuthenticated
from rest_framework.decorators import action
from rest_framework.response import Response
from django.core.exceptions import ObjectDoesNotExist, ValidationError as DjangoValidationError
from rest_framework.exceptions import ValidationError as DRFValidationError
from ..util.mess_fooding_header_util import BULK_ACTION_LIMIT, MessFoodingHeaderUtil
from system_manager.utils.error_handler import flatten_error
from system_manager.utils.audit_history_utils import (
    HistoryNotFound,
    get_model_history,
    scoped_instance_history,
)
from manage_permissions.manage_permission_decorators import require_permission
from django.http import HttpResponse
from django.utils.timezone import now

logger = logging.getLogger(__name__)

# The utils raise DRF's ValidationError (directly, via PrivateUserData.can_action and via
# serializer.is_valid) and occasionally Django's; both are the caller's mistake.
VALIDATION_ERRORS = (DjangoValidationError, DRFValidationError)


class MessFoodingHeaderViewSet(viewsets.ViewSet):

    permission_name = 'mess-fooding-management'

    def _util(self, request):
        return MessFoodingHeaderUtil(request)

    @require_permission([permission_name],['view'])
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

    @require_permission([permission_name],['view'])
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

    @require_permission([permission_name],['create'])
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

    @require_permission([permission_name],['update'])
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

    @require_permission([permission_name],['delete'])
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

    @require_permission([permission_name],['submit'])
    @action(detail=True, methods=["POST"], url_path="submit", permission_classes=[IsAuthenticated])
    def submit_mess_fooding_header(self, request, pk=None):
        try:
            data = self._util(request).submit_mess_fooding_header(pk)
            return Response(data, status=status.HTTP_200_OK)
        except VALIDATION_ERRORS as e:
            return Response({"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST)
        except ObjectDoesNotExist as e:
            return Response({"error": flatten_error(e)}, status=status.HTTP_404_NOT_FOUND)
        except Exception as e:
            logger.error(f"Error submitting mess fooding header with pk {pk}: {flatten_error(e)}", exc_info=True)
            return Response({"error": flatten_error(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)
        
    @require_permission([permission_name],['submit'])
    @action(detail=False, methods=["POST"], url_path="bulk-submit", permission_classes=[IsAuthenticated])
    def bulk_submit_mess_fooding_headers(self, request):
        """JSON body: company_id, ids (header pks). Reports per header; never all-or-nothing."""
        try:
            data = self._util(request).bulk_submit_mess_fooding_headers()
            return Response(data, status=status.HTTP_200_OK)
        except VALIDATION_ERRORS as e:
            return Response({"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error bulk submitting mess fooding headers: {flatten_error(e)}", exc_info=True)
            return Response({"error": flatten_error(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_permission([permission_name],['finalize'])
    @action(detail=False, methods=["POST"], url_path="bulk-finalize", permission_classes=[IsAuthenticated])
    def bulk_finalize_mess_fooding_headers(self, request):
        """JSON body: company_id, ids (header pks). Reports per header; never all-or-nothing."""
        try:
            data = self._util(request).bulk_finalize_mess_fooding_headers()
            return Response(data, status=status.HTTP_200_OK)
        except VALIDATION_ERRORS as e:
            return Response({"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error(f"Error bulk finalizing mess fooding headers: {flatten_error(e)}", exc_info=True)
            return Response({"error": flatten_error(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_permission([permission_name],['finalize'])
    @action(detail=True, methods=["POST"], url_path="finalize", permission_classes=[IsAuthenticated])
    def finalize_mess_fooding_header(self, request, pk=None):
        try:
            data = self._util(request).finalize_mess_fooding_header(pk)
            return Response(data, status=status.HTTP_200_OK)
        except VALIDATION_ERRORS as e:
            return Response({"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST)
        except ObjectDoesNotExist as e:
            return Response({"error": flatten_error(e)}, status=status.HTTP_404_NOT_FOUND)
        except Exception as e:
            logger.error(f"Error finalizing mess fooding header with pk {pk}: {flatten_error(e)}", exc_info=True)
            return Response({"error": flatten_error(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)
        
    @require_permission([permission_name], ['export'])
    @action(detail=False, methods=["GET"], url_path="export-pdf", permission_classes=[IsAuthenticated])
    def export_pdf(self, request):
        try:
            pay_period_id = request.query_params.get('pay_period_id')
            mess_fooding_header_id = request.query_params.get('mess_fooding_header_id')

            if not pay_period_id:
                return Response({"error": "Pay Period ID is required."}, status=status.HTTP_400_BAD_REQUEST)

            buffer = self._util(request).export_pdf(
                pay_period_pk=pay_period_id,
                mess_fooding_header_pk=mess_fooding_header_id,
            )

            if buffer is None:
                return Response({"error": "No mess fooding records found for the given filters."}, status=status.HTTP_404_NOT_FOUND)

            filename = f"Mess_Fooding_Adjustment_{now().strftime('%Y%m%d_%H%M%S')}.pdf"
            response = HttpResponse(buffer.getvalue(), content_type='application/pdf')
            response['Content-Disposition'] = f'attachment; filename="{filename}"'
            return response

        except VALIDATION_ERRORS as e:
            return Response({"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST)
        except ObjectDoesNotExist as e:
            return Response({"error": flatten_error(e)}, status=status.HTTP_404_NOT_FOUND)
        except Exception as e:
            logger.error(f"Error exporting mess fooding header PDF: {flatten_error(e)}", exc_info=True)
            return Response({"error": flatten_error(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_permission([permission_name], ['export'])
    @action(detail=False, methods=["GET"], url_path="export-summary-pdf", permission_classes=[IsAuthenticated])
    def export_summary_pdf(self, request):
        """
        A pay period's summary PDF: a disbursement summary of the chosen locations, then each
        location's own report. ``mess_fooding_header_ids`` (comma-separated) picks the
        headers; left out, every header of the period the caller can see is included.
        """
        try:
            pay_period_id = request.query_params.get('pay_period_id')
            company_id = request.query_params.get('company_id') or None
            raw_ids = (request.query_params.get('mess_fooding_header_ids') or '').strip()

            if not pay_period_id:
                return Response({"error": "Pay Period ID is required."}, status=status.HTTP_400_BAD_REQUEST)

            header_ids = None
            if raw_ids:
                try:
                    header_ids = sorted({int(part) for part in raw_ids.split(',') if part.strip()})
                except ValueError:
                    return Response(
                        {"error": "mess_fooding_header_ids must be a comma-separated list of IDs."},
                        status=status.HTTP_400_BAD_REQUEST,
                    )
                if len(header_ids) > BULK_ACTION_LIMIT:
                    return Response(
                        {"error": f"At most {BULK_ACTION_LIMIT} locations can be exported at once."},
                        status=status.HTTP_400_BAD_REQUEST,
                    )

            buffer = self._util(request).export_summary_pdf(
                pay_period_pk=pay_period_id,
                header_pks=header_ids,
                company_id=company_id,
            )

            if buffer is None:
                return Response({"error": "No mess fooding records found for the given filters."}, status=status.HTTP_404_NOT_FOUND)

            filename = f"Mess_Fooding_Summary_{now().strftime('%Y%m%d_%H%M%S')}.pdf"
            response = HttpResponse(buffer.getvalue(), content_type='application/pdf')
            response['Content-Disposition'] = f'attachment; filename="{filename}"'
            return response

        except VALIDATION_ERRORS as e:
            return Response({"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST)
        except ObjectDoesNotExist as e:
            return Response({"error": flatten_error(e)}, status=status.HTTP_404_NOT_FOUND)
        except Exception as e:
            logger.error(f"Error exporting mess fooding summary PDF: {flatten_error(e)}", exc_info=True)
            return Response({"error": flatten_error(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_permission([permission_name],['audit-view'])
    @action(detail=True, methods=["GET"], url_path="history", permission_classes=[IsAuthenticated])
    def get_history(self, request, pk=None):
        try:
            history = scoped_instance_history(
                request, 'mess_fooding.MessFoodingHeader', company='mess_fooding__company', location='mess_fooding__location',
                model_name="MessFoodingHeader",
                record_id=pk,
                label="Mess Fooding Header",
            )
            return Response(history, status=status.HTTP_200_OK)
        except HistoryNotFound as e:
            return Response({"error": str(e)}, status=status.HTTP_404_NOT_FOUND)
        except Exception as e:
            logger.error(f"Error fetching mess fooding header history with pk {pk}: {flatten_error(e)}", exc_info=True)
            return Response({"error": flatten_error(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_permission([permission_name],['audit-view-model'])
    @action(detail=False, methods=["GET"], url_path="model-history", permission_classes=[IsAuthenticated])
    def get_model_history(self, request):
        try:
            from ..models import MessFoodingHeader
            history = get_model_history(MessFoodingHeader, request)
            return Response(history, status=status.HTTP_200_OK)
        except Exception as e:
            logger.error(f"Error fetching mess fooding header model history: {flatten_error(e)}", exc_info=True)
            return Response({"error": f"Error fetching mess fooding header model history: {flatten_error(e)}"}, status=status.HTTP_400_BAD_REQUEST)
