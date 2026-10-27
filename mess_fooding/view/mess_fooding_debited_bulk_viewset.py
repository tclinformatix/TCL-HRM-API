"""
Bulk upload endpoints for Mess Fooding Collection (debited entries).

Replaces the one-off `bulk-upload` / `bulk-download-template` actions on
`MessFoodingDebitedViewSet`. The umbrella `'bulk_upload'` action on the
`mess-fooding-collection` feature — the grant those endpoints used — still
opens every format, so existing roles keep their access; the per-format
actions narrow it.

The header comes from `mess_fooding_header_id`, sent as a template query
param and as the upload's `params`.
"""
from rest_framework import viewsets
from rest_framework.decorators import action
from rest_framework.permissions import IsAuthenticated

from bulk_operations.constants import UploadFormat
from bulk_operations.viewsets import BulkJobActionsMixin
from manage_permissions.manage_permission_decorators import require_permission

from ..bulk_upload.specs.mess_fooding_debited import (
    FEATURE,
    SCOPE_USERNAME_CACHE_KEY,
    mess_fooding_debited_bulk_spec,
)

BULK_ANY = ['bulk_upload', 'bulk-upload-excel', 'bulk-upload-csv', 'bulk-upload-json']


class MessFoodingDebitedBulkUploadViewSet(BulkJobActionsMixin, viewsets.ViewSet):
    """`/api/mess-fooding/mess-fooding-debited/bulk/...`"""

    permission_classes = [IsAuthenticated]
    bulk_feature = FEATURE
    bulk_specs = (mess_fooding_debited_bulk_spec,)

    def _context(self, company, params=None):
        # The header is scoped to the requester's locations; a job body reads
        # the same username from the job instead.
        ctx = super()._context(company, params)
        ctx.cache[SCOPE_USERNAME_CACHE_KEY] = str(getattr(self.request.user, 'username', '') or '')
        return ctx

    # ── Discovery ────────────────────────────────────────────────────────────

    @require_permission([FEATURE], BULK_ANY)
    @action(detail=False, methods=['get'], url_path='options')
    def bulk_options(self, request):
        return self._options(request)

    # ── Template download ────────────────────────────────────────────────────

    @require_permission([FEATURE], ['bulk_upload', 'bulk-upload-excel'])
    @action(detail=False, methods=['get'], url_path='template/excel')
    def template_excel(self, request):
        return self._template(request, UploadFormat.XLSX)

    @require_permission([FEATURE], ['bulk_upload', 'bulk-upload-csv'])
    @action(detail=False, methods=['get'], url_path='template/csv')
    def template_csv(self, request):
        return self._template(request, UploadFormat.CSV)

    @require_permission([FEATURE], ['bulk_upload', 'bulk-upload-json'])
    @action(detail=False, methods=['get'], url_path='template/json')
    def template_json(self, request):
        return self._template(request, UploadFormat.JSON)

    # ── Upload ───────────────────────────────────────────────────────────────

    @require_permission([FEATURE], ['bulk_upload', 'bulk-upload-excel'])
    @action(detail=False, methods=['post'], url_path='upload/excel')
    def upload_excel(self, request):
        return self._upload(request, UploadFormat.XLSX)

    @require_permission([FEATURE], ['bulk_upload', 'bulk-upload-csv'])
    @action(detail=False, methods=['post'], url_path='upload/csv')
    def upload_csv(self, request):
        return self._upload(request, UploadFormat.CSV)

    @require_permission([FEATURE], ['bulk_upload', 'bulk-upload-json'])
    @action(detail=False, methods=['post'], url_path='upload/json')
    def upload_json(self, request):
        return self._upload(request, UploadFormat.JSON)

    # ── Progress & results ───────────────────────────────────────────────────

    @require_permission([FEATURE], BULK_ANY)
    @action(detail=True, methods=['get'], url_path='status')
    def job_status(self, request, pk=None):
        return self._status(request, pk)

    @require_permission([FEATURE], BULK_ANY)
    @action(detail=True, methods=['get'], url_path='rows')
    def job_rows(self, request, pk=None):
        return self._rows(request, pk)

    @require_permission([FEATURE], BULK_ANY)
    @action(detail=True, methods=['get'], url_path='error-report')
    def job_error_report(self, request, pk=None):
        return self._error_report(request, pk)

    @require_permission([FEATURE], BULK_ANY)
    @action(detail=False, methods=['get'], url_path='history')
    def job_history(self, request):
        return self._history(request)

    # ── Commit / cancel ──────────────────────────────────────────────────────

    @require_permission([FEATURE], BULK_ANY)
    @action(detail=True, methods=['post'], url_path='commit')
    def job_commit(self, request, pk=None):
        return self._commit(request, pk)

    @require_permission([FEATURE], BULK_ANY)
    @action(detail=True, methods=['post'], url_path='cancel')
    def job_cancel(self, request, pk=None):
        return self._cancel(request, pk)
