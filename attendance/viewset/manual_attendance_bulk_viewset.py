"""
Bulk upload endpoints for Manual Attendance.

Every action is gated with the umbrella `'bulk-upload'` action on the
`manual-attendance` feature — the same grant the retired one-off
`download-template` / `bulk-upload` endpoints used, so existing roles keep
their access.
"""
from rest_framework import viewsets
from rest_framework.decorators import action
from rest_framework.permissions import IsAuthenticated

from bulk_operations.constants import UploadFormat
from bulk_operations.viewsets import BulkJobActionsMixin
from manage_permissions.manage_permission_decorators import require_permission

from ..bulk_upload.specs.manual_attendance import attendance_bulk_spec

FEATURE = 'manual-attendance'


class ManualAttendanceBulkUploadViewSet(BulkJobActionsMixin, viewsets.ViewSet):
    """`/api/service_attendance/manual-attendance/bulk/...`"""

    permission_classes = [IsAuthenticated]
    bulk_feature = FEATURE
    bulk_specs = (attendance_bulk_spec,)

    # ── Discovery ────────────────────────────────────────────────────────────

    @require_permission([FEATURE], ['bulk-upload'])
    @action(detail=False, methods=['get'], url_path='options')
    def bulk_options(self, request):
        return self._options(request)

    # ── Template download ────────────────────────────────────────────────────

    @require_permission([FEATURE], ['bulk-upload'])
    @action(detail=False, methods=['get'], url_path='template/excel')
    def template_excel(self, request):
        return self._template(request, UploadFormat.XLSX)

    @require_permission([FEATURE], ['bulk-upload'])
    @action(detail=False, methods=['get'], url_path='template/csv')
    def template_csv(self, request):
        return self._template(request, UploadFormat.CSV)

    @require_permission([FEATURE], ['bulk-upload'])
    @action(detail=False, methods=['get'], url_path='template/json')
    def template_json(self, request):
        return self._template(request, UploadFormat.JSON)

    # ── Upload ───────────────────────────────────────────────────────────────

    @require_permission([FEATURE], ['bulk-upload'])
    @action(detail=False, methods=['post'], url_path='upload/excel')
    def upload_excel(self, request):
        return self._upload(request, UploadFormat.XLSX)

    @require_permission([FEATURE], ['bulk-upload'])
    @action(detail=False, methods=['post'], url_path='upload/csv')
    def upload_csv(self, request):
        return self._upload(request, UploadFormat.CSV)

    @require_permission([FEATURE], ['bulk-upload'])
    @action(detail=False, methods=['post'], url_path='upload/json')
    def upload_json(self, request):
        return self._upload(request, UploadFormat.JSON)

    # ── Progress & results ───────────────────────────────────────────────────

    @require_permission([FEATURE], ['bulk-upload'])
    @action(detail=True, methods=['get'], url_path='status')
    def job_status(self, request, pk=None):
        return self._status(request, pk)

    @require_permission([FEATURE], ['bulk-upload'])
    @action(detail=True, methods=['get'], url_path='rows')
    def job_rows(self, request, pk=None):
        return self._rows(request, pk)

    @require_permission([FEATURE], ['bulk-upload'])
    @action(detail=True, methods=['get'], url_path='error-report')
    def job_error_report(self, request, pk=None):
        return self._error_report(request, pk)

    @require_permission([FEATURE], ['bulk-upload'])
    @action(detail=False, methods=['get'], url_path='history')
    def job_history(self, request):
        return self._history(request)

    # ── Commit / cancel ──────────────────────────────────────────────────────

    @require_permission([FEATURE], ['bulk-upload'])
    @action(detail=True, methods=['post'], url_path='commit')
    def job_commit(self, request, pk=None):
        return self._commit(request, pk)

    @require_permission([FEATURE], ['bulk-upload'])
    @action(detail=True, methods=['post'], url_path='cancel')
    def job_cancel(self, request, pk=None):
        return self._cancel(request, pk)
