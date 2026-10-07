from rest_framework import viewsets, status
from rest_framework.decorators import action
from rest_framework.response import Response
from rest_framework.exceptions import PermissionDenied
from rest_framework.permissions import IsAuthenticated
from ...serializers import BONUS_RECORD_MARK_AS_PAID_ACTION
from ...utils.utils_bonuses.utils_bonus_record import BonusRecordUtils
from bulk_operations.constants import UploadFormat
from bulk_operations.viewsets import BulkJobActionsMixin
from service_payroll.bulk_upload.specs.bonus_record import SCOPE_USERNAME_CACHE_KEY, bonus_record_bulk_spec
from manage_permissions.manage_permission_decorators import require_permission
from system_manager.utils.error_handler import flatten_error
from system_manager.utils.audit_history_utils import get_model_history
from system_manager.utils.audit_history_utils import HistoryNotFound, scoped_instance_history


class BonusRecordViewSet(BulkJobActionsMixin, viewsets.ViewSet):

    permission_classes = [IsAuthenticated]
    permission_name = "bonus-records"
    bulk_feature = "bonus-records"
    bulk_specs = (bonus_record_bulk_spec,)

    @property
    def bonus_record_utils(self):
        return BonusRecordUtils(self.request)

    @require_permission([permission_name],['view'])
    @action(detail=False, methods=["GET"], url_path="utils")
    def utils(self, request):
        try:
            return Response(self.bonus_record_utils.utils(),status=status.HTTP_200_OK)
        except Exception as e:
            return Response(
                {"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST
            )

    @require_permission([permission_name],['view'])
    @action(detail=False, methods=["GET"], url_path="fetch-all")
    def fetch_all(self, request):
        try:
            return Response(self.bonus_record_utils.fetch_all(),status=status.HTTP_200_OK)
        except Exception as e:
            return Response(
                {"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST
            )

    @require_permission([permission_name],['view'])
    @action(detail=True, methods=["GET"], url_path="details")
    def fetch_details(self, request, pk=None):
        try:
            return Response(self.bonus_record_utils.details(pk),status=status.HTTP_200_OK)
        except Exception as e:
            return Response(
                {"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST
            )

    @require_permission([permission_name],['view'])
    @action(detail=False, methods=["GET"], url_path="calculate-amount")
    def calculate_amount(self, request):
        try:
            return Response(self.bonus_record_utils.calculate_amount(),status=status.HTTP_200_OK)
        except Exception as e:
            return Response(
                {"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST
            )

    @require_permission([permission_name],['create'])
    @action(detail=False, methods=["POST"], url_path="create")
    def create_bonus_record(self, request):
        try:
            return Response(self.bonus_record_utils.create(),status=status.HTTP_201_CREATED)
        except Exception as e:
            return Response(
                {"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST
            )

    @require_permission([permission_name],['update'])
    @action(detail=True, methods=["PATCH"], url_path="update")
    def update_bonus_record(self, request, pk=None):
        try:
            return Response(self.bonus_record_utils.update(pk),status=status.HTTP_200_OK)
        except Exception as e:
            return Response(
                {"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST
            )

    @require_permission([permission_name],['delete'])
    @action(detail=True, methods=["DELETE"], url_path="delete")
    def delete_bonus_record(self, request, pk=None):
        try:
            return Response(self.bonus_record_utils.delete(pk),status=status.HTTP_200_OK)
        except Exception as e:
            return Response(
                {"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST
            )

    @require_permission([permission_name],['approve'])
    @action(detail=True, methods=["POST"], url_path="approve")
    def approve_bonus(self, request, pk=None):
        try:
            return Response(self.bonus_record_utils.approve(pk),status=status.HTTP_200_OK)
        except Exception as e:
            return Response(
                {"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST
            )

    @require_permission([permission_name],['reject'])
    @action(detail=True, methods=["POST"], url_path="reject")
    def reject_bonus(self, request, pk=None):
        try:
            return Response(self.bonus_record_utils.reject(pk),status=status.HTTP_200_OK)
        except Exception as e:
            return Response(
                {"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST
            )

    @require_permission([permission_name],['approve', 'reject'])
    @action(detail=False, methods=["POST"], url_path="bulk-action")
    def bulk_action(self, request):
        try:
            return Response(self.bonus_record_utils.bulk_decide(),status=status.HTTP_200_OK)
        except PermissionDenied as e:
            return Response({"error": flatten_error(e)}, status=status.HTTP_403_FORBIDDEN)
        except Exception as e:
            return Response(
                {"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST
            )

    @require_permission([permission_name],[BONUS_RECORD_MARK_AS_PAID_ACTION])
    @action(detail=True, methods=["POST"], url_path="mark-as-paid")
    def mark_as_paid(self, request, pk=None):
        try:
            return Response(self.bonus_record_utils.mark_as_paid(pk),status=status.HTTP_200_OK)
        except Exception as e:
            return Response(
                {"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST
            )

    # ── Bulk upload (bulk_operations engine) ─────────────────────────────────

    def _context(self, company, params=None):
        # Template references are scoped to the requester's locations; a job
        # body reads the same username from the job instead.
        ctx = super()._context(company, params)
        ctx.cache[SCOPE_USERNAME_CACHE_KEY] = str(getattr(self.request.user, 'username', '') or '')
        return ctx

    @require_permission([permission_name], ['bulk_upload', 'bulk-upload-excel', 'bulk-upload-csv', 'bulk-upload-json'])
    @action(detail=False, methods=['GET'], url_path='bulk/options')
    def bulk_options(self, request):
        return self._options(request)

    @require_permission([permission_name], ['bulk_upload', 'bulk-upload-excel'])
    @action(detail=False, methods=['GET'], url_path='bulk/template/excel')
    def bulk_template_excel(self, request):
        return self._template(request, UploadFormat.XLSX)

    @require_permission([permission_name], ['bulk_upload', 'bulk-upload-csv'])
    @action(detail=False, methods=['GET'], url_path='bulk/template/csv')
    def bulk_template_csv(self, request):
        return self._template(request, UploadFormat.CSV)

    @require_permission([permission_name], ['bulk_upload', 'bulk-upload-json'])
    @action(detail=False, methods=['GET'], url_path='bulk/template/json')
    def bulk_template_json(self, request):
        return self._template(request, UploadFormat.JSON)

    @require_permission([permission_name], ['bulk_upload', 'bulk-upload-excel'])
    @action(detail=False, methods=['POST'], url_path='bulk/upload/excel')
    def bulk_upload_excel(self, request):
        return self._upload(request, UploadFormat.XLSX)

    @require_permission([permission_name], ['bulk_upload', 'bulk-upload-csv'])
    @action(detail=False, methods=['POST'], url_path='bulk/upload/csv')
    def bulk_upload_csv(self, request):
        return self._upload(request, UploadFormat.CSV)

    @require_permission([permission_name], ['bulk_upload', 'bulk-upload-json'])
    @action(detail=False, methods=['POST'], url_path='bulk/upload/json')
    def bulk_upload_json(self, request):
        return self._upload(request, UploadFormat.JSON)

    @require_permission([permission_name], ['bulk_upload', 'bulk-upload-excel', 'bulk-upload-csv', 'bulk-upload-json'])
    @action(detail=True, methods=['GET'], url_path='bulk/status')
    def bulk_job_status(self, request, pk=None):
        return self._status(request, pk)

    @require_permission([permission_name], ['bulk_upload', 'bulk-upload-excel', 'bulk-upload-csv', 'bulk-upload-json'])
    @action(detail=True, methods=['GET'], url_path='bulk/rows')
    def bulk_job_rows(self, request, pk=None):
        return self._rows(request, pk)

    @require_permission([permission_name], ['bulk_upload', 'bulk-upload-excel', 'bulk-upload-csv', 'bulk-upload-json'])
    @action(detail=True, methods=['GET'], url_path='bulk/error-report')
    def bulk_job_error_report(self, request, pk=None):
        return self._error_report(request, pk)

    @require_permission([permission_name], ['bulk_upload', 'bulk-upload-excel', 'bulk-upload-csv', 'bulk-upload-json'])
    @action(detail=False, methods=['GET'], url_path='bulk/history')
    def bulk_history(self, request):
        return self._history(request)

    @require_permission([permission_name], ['bulk_upload', 'bulk-upload-excel', 'bulk-upload-csv', 'bulk-upload-json'])
    @action(detail=True, methods=['POST'], url_path='bulk/commit')
    def bulk_job_commit(self, request, pk=None):
        return self._commit(request, pk)

    @require_permission([permission_name], ['bulk_upload', 'bulk-upload-excel', 'bulk-upload-csv', 'bulk-upload-json'])
    @action(detail=True, methods=['POST'], url_path='bulk/cancel')
    def bulk_job_cancel(self, request, pk=None):
        return self._cancel(request, pk)

    @require_permission([permission_name],['audit-view'])
    @action(detail=True, methods=["get"], url_path="history")
    def get_history(self, request, pk=None):
        try:
            history = scoped_instance_history(
                request, 'service_payroll.BonusRecord', company='employee__employee_company', location='employee__employee_working_location',
                model_name="BonusRecord",
                record_id=pk,
                label="Bonus Record",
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
            from ...models import BonusRecord
            history = get_model_history(BonusRecord, request)
            return Response(history, status=status.HTTP_200_OK)
        except Exception as e:
            return Response(
                {
                    "error": f"Error fetching Bonus Record model history: {flatten_error(e)}"
                },
                status=status.HTTP_400_BAD_REQUEST,
            )
