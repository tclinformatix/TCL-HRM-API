import logging
from django.http import HttpResponse
from rest_framework import viewsets, status
from rest_framework.permissions import IsAuthenticated
from rest_framework.decorators import action
from rest_framework.response import Response
from django.core.exceptions import ObjectDoesNotExist, ValidationError as DjangoValidationError
from rest_framework.exceptions import ValidationError as DRFValidationError
from ..util.mess_fooding_debited_util import MessFoodingDebitedUtil
from ..util.mess_fooding_debited_excel_util import MessFoodingDebitedExcelUtil
from ..util.mess_fooding_header_util import MessFoodingHeaderUtil
from system_manager.utils.error_handler import flatten_error
from system_manager.utils.audit_history_utils import (
    get_instance_history,
    get_model_history,
)
from manage_permissions.manage_permission_decorators import require_permission
from django.http import HttpResponse
from django.utils.timezone import now

logger = logging.getLogger(__name__)

# The utils raise DRF's ValidationError (directly, via PrivateUserData.can_action and via
# serializer.is_valid) and occasionally Django's; both are the caller's mistake.
VALIDATION_ERRORS = (DjangoValidationError, DRFValidationError)


class MessFoodingDebitedViewSet(viewsets.ViewSet):

    def _util(self, request):
        return MessFoodingDebitedUtil(request)
    
    def _mess_fooding_header_util(self,request):
        return MessFoodingHeaderUtil(request)

    @require_permission(['mess-fooding-collection'],['view'])
    @action(detail=False, methods=["GET"], url_path="list", permission_classes=[IsAuthenticated])
    def list_mess_fooding_debited(self, request):
        try:
            data = self._util(request).fetch_mess_fooding_debited()
            return Response(data, status=status.HTTP_200_OK)
        except VALIDATION_ERRORS as e:
            return Response({"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST)
        except ObjectDoesNotExist as e:
            return Response({"error": flatten_error(e)}, status=status.HTTP_404_NOT_FOUND)
        except Exception as e:
            logger.error(f"Error listing mess fooding debited: {flatten_error(e)}", exc_info=True)
            return Response({"error": flatten_error(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)
        
    @require_permission(['mess-fooding-collection'],['view'])
    @action(detail=False, methods=["GET"], url_path="summary", permission_classes=[IsAuthenticated])
    def summary(self, request):
        try:
            data = self._util(request).summary()
            return Response(data, status=status.HTTP_200_OK)
        except VALIDATION_ERRORS as e:
            return Response({"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST)
        except ObjectDoesNotExist as e:
            return Response({"error": flatten_error(e)}, status=status.HTTP_404_NOT_FOUND)
        except Exception as e:
            logger.error(f"Error listing summary for mess fooding debited: {flatten_error(e)}", exc_info=True)
            return Response({"error": flatten_error(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_permission(['mess-fooding-collection'],['view'])
    @action(detail=True, methods=["GET"], url_path="details", permission_classes=[IsAuthenticated])
    def get_mess_fooding_debited(self, request, pk=None):
        try:
            data = self._util(request).get_mess_fooding_debited(pk)
            return Response(data, status=status.HTTP_200_OK)
        except VALIDATION_ERRORS as e:
            return Response({"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST)
        except ObjectDoesNotExist as e:
            return Response({"error": flatten_error(e)}, status=status.HTTP_404_NOT_FOUND)
        except Exception as e:
            logger.error(f"Error getting mess fooding debited with pk {pk}: {flatten_error(e)}", exc_info=True)
            return Response({"error": flatten_error(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_permission(['mess-fooding-collection'],['create'])
    @action(detail=False, methods=["POST"], url_path="create", permission_classes=[IsAuthenticated])
    def create_mess_fooding_debited(self, request):
        try:
            data = self._util(request).create_mess_fooding_debited()
            return Response(data, status=status.HTTP_200_OK)
        except VALIDATION_ERRORS as e:
            return Response({"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST)
        except ObjectDoesNotExist as e:
            return Response({"error": flatten_error(e)}, status=status.HTTP_404_NOT_FOUND)
        except Exception as e:
            logger.error(f"Error creating mess fooding debited: {flatten_error(e)}", exc_info=True)
            return Response({"error": flatten_error(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_permission(['mess-fooding-collection'],['update'])
    @action(detail=True, methods=["PATCH"], url_path="update", permission_classes=[IsAuthenticated])
    def update_mess_fooding_debited(self, request, pk=None):
        try:
            data = self._util(request).update_mess_fooding_debited(pk)
            return Response(data, status=status.HTTP_200_OK)
        except VALIDATION_ERRORS as e:
            return Response({"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST)
        except ObjectDoesNotExist as e:
            return Response({"error": flatten_error(e)}, status=status.HTTP_404_NOT_FOUND)
        except Exception as e:
            logger.error(f"Error updating mess fooding debited with pk {pk}: {flatten_error(e)}", exc_info=True)
            return Response({"error": flatten_error(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_permission(['mess-fooding-collection'],['delete'])
    @action(detail=True, methods=["DELETE"], url_path="delete", permission_classes=[IsAuthenticated])
    def delete_mess_fooding_debited(self, request, pk=None):
        try:
            self._util(request).delete_mess_fooding_debited(pk)
            return Response({'success': True, 'message': f'Mess Fooding Debited with pk: {pk} Deleted Successfully'}, status=status.HTTP_200_OK)
        except VALIDATION_ERRORS as e:
            return Response({"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST)
        except ObjectDoesNotExist as e:
            return Response({"error": flatten_error(e)}, status=status.HTTP_404_NOT_FOUND)
        except Exception as e:
            logger.error(f"Error deleting mess fooding debited with pk {pk}: {flatten_error(e)}", exc_info=True)
            return Response({"error": flatten_error(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_permission(['mess-fooding-collection'],['bulk_upload'])
    @action(detail=False, methods=["POST"], url_path="bulk-upload", permission_classes=[IsAuthenticated])
    def bulk_upload(self, request):
        """
        Bulk upload mess fooding debited entries from Excel.

        Form-data body:
            company_id, pay_period_id, mess_fooding_header_id, file (.xlsx)
        """
        try:
            data = self._util(request).bulk_upload_debited()
            return Response(data, status=status.HTTP_200_OK)
        except VALIDATION_ERRORS as e:
            return Response({"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST)
        except ObjectDoesNotExist as e:
            return Response({"error": flatten_error(e)}, status=status.HTTP_404_NOT_FOUND)
        except Exception as e:
            logger.error(f"Error bulk uploading mess fooding debited: {flatten_error(e)}", exc_info=True)
            return Response({"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST)

    @require_permission(['mess-fooding-collection'],['bulk_upload'])
    @action(detail=False, methods=["GET"], url_path="bulk-download-template", permission_classes=[IsAuthenticated])
    def download_template(self, request):
        try:
            buffer = MessFoodingDebitedExcelUtil(request).generate_template()
            response = HttpResponse(
                buffer.getvalue(),
                content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            )
            response["Content-Disposition"] = (
                'attachment; filename="Bulk_Upload_Mess_Fooding_template.xlsx"'
            )
            return response
        except Exception as e:
            logger.error(f"Error generating mess fooding debited template: {flatten_error(e)}", exc_info=True)
            return Response({"error": flatten_error(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)
        
    @require_permission(['mess-fooding-collection'],['submit'])
    @action(detail=True, methods=["PATCH"], url_path="submit", permission_classes=[IsAuthenticated])
    def submit_mess_fooding_header(self, request, pk=None):
        try:
            data = self._mess_fooding_header_util(request).submit_mess_fooding_header(pk)
            return Response(data, status=status.HTTP_200_OK)
        except VALIDATION_ERRORS as e:
            return Response({"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST)
        except ObjectDoesNotExist as e:
            return Response({"error": flatten_error(e)}, status=status.HTTP_404_NOT_FOUND)
        except Exception as e:
            logger.error(f"Error submitting mess fooding header with pk {pk}: {flatten_error(e)}", exc_info=True)
            return Response({"error": flatten_error(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)
        
    @require_permission(['mess-fooding-collection'],['finalize'])
    @action(detail=True, methods=["PATCH"], url_path="finalize", permission_classes=[IsAuthenticated])
    def finalize_mess_fooding_header(self, request, pk=None):
        try:
            data = self._mess_fooding_header_util(request).finalize_mess_fooding_header(pk)
            return Response(data, status=status.HTTP_200_OK)
        except VALIDATION_ERRORS as e:
            return Response({"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST)
        except ObjectDoesNotExist as e:
            return Response({"error": flatten_error(e)}, status=status.HTTP_404_NOT_FOUND)
        except Exception as e:
            logger.error(f"Error finalizing mess fooding header with pk {pk}: {flatten_error(e)}", exc_info=True)
            return Response({"error": flatten_error(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)
        
    @require_permission(['mess-fooding-collection'], ['export'])
    @action(detail=False, methods=["GET"], url_path="export-pdf", permission_classes=[IsAuthenticated])
    def export_pdf(self, request):
        try:
            pay_period_id = request.query_params.get('pay_period_id')
            mess_fooding_header_id = request.query_params.get('mess_fooding_header_id')

            if not pay_period_id:
                return Response({"error": "Pay Period ID is required."}, status=status.HTTP_400_BAD_REQUEST)

            buffer = self._mess_fooding_header_util(request).export_pdf(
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

    @require_permission(['mess-fooding-collection'],['audit-view'])
    @action(detail=True, methods=["GET"], url_path="history", permission_classes=[IsAuthenticated])
    def get_history(self, request, pk=None):
        try:
            self._util(request).ensure_accessible(pk)
            history = get_instance_history(
                model_name="MessFoodingDebited",
                record_id=pk,
                label="Mess Fooding Collection",
            )
            return Response(history, status=status.HTTP_200_OK)
        except VALIDATION_ERRORS as e:
            return Response({"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST)
        except ObjectDoesNotExist as e:
            return Response({"error": flatten_error(e)}, status=status.HTTP_404_NOT_FOUND)
        except Exception as e:
            logger.error(f"Error fetching mess fooding collection history with pk {pk}: {flatten_error(e)}", exc_info=True)
            return Response({"error": flatten_error(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_permission(['mess-fooding-collection'],['audit-view-model'])
    @action(detail=False, methods=["GET"], url_path="model-history", permission_classes=[IsAuthenticated])
    def get_model_history(self, request):
        try:
            from ..models import MessFoodingDebited
            history = get_model_history(MessFoodingDebited, request)
            return Response(history, status=status.HTTP_200_OK)
        except Exception as e:
            logger.error(f"Error fetching mess fooding collection model history: {flatten_error(e)}", exc_info=True)
            return Response({"error": f"Error fetching mess fooding collection model history: {flatten_error(e)}"}, status=status.HTTP_400_BAD_REQUEST)
