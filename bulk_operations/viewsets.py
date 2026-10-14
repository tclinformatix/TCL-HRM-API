"""
Shared logic for every feature's bulk upload viewset.

This mixin holds the bodies; each feature module owns a small
`viewsets.ViewSet` that declares `bulk_feature` / `bulk_specs` and the
`@require_permission`-decorated `@action` methods. That split exists so the
permission check can carry a *static* feature/action pair — which is both
how the rest of this codebase gates endpoints
(`manage_permissions.manage_permission_decorators.require_permission`) and
how `register_requirement` learns the requirement exists.

Consequently there is no permission logic in here at all — every action on a
concrete viewset (template download, upload, status, rows, history,
error-report, commit, cancel) is expected to carry its own
`@require_permission([FEATURE], ['bulk_upload'])`, mirroring the umbrella
`'bulk_upload'` action the previous one-off employee bulk-add endpoints
already used.

A concrete viewset looks like::

    FEATURE = 'employee'

    class EmployeeBulkUploadViewSet(BulkJobActionsMixin, viewsets.ViewSet):
        bulk_feature = FEATURE
        bulk_specs = (employee_bulk_spec,)

        @require_permission([FEATURE], ['bulk_upload'])
        @action(detail=False, methods=['GET'], url_path='template/excel')
        def template_excel(self, request):
            return self._template(request, UploadFormat.XLSX)
"""
import json
import logging

from business_company.models import Company
from django.db.models import Q
from django.http import HttpResponse
from django.shortcuts import get_object_or_404
from django.utils import timezone
from rest_framework import status as STATUS
from rest_framework.exceptions import ValidationError
from rest_framework.response import Response
from system_manager.utils.error_handler import flatten_error
from system_manager.utils.private_user_data import PrivateUserData

from . import runner
from .constants import (
    CONTENT_TYPES,
    FORMAT_EXTENSIONS,
    MAX_UPLOAD_BYTES,
    BulkJobKind,
    BulkJobStatus,
    RowCommitState,
    UploadFormat,
)
from .engine.error_report import build_error_report
from .models import BulkUploadJob
from .serializers import (
    BulkUploadJobListSerializer,
    BulkUploadJobRowSerializer,
    BulkUploadJobStatusSerializer,
    build_spec_payload,
)
from .spec import SpecContext
from .templates_engine import build_template
from .utils.audit import log_job_event
from .utils.filenames import build_error_report_filename, build_template_filename

logger = logging.getLogger(__name__)

DEFAULT_PAGE_SIZE = 25
MAX_PAGE_SIZE = 200


class BulkJobActionsMixin:
    """Endpoint bodies shared by every feature's bulk viewset."""

    #: Permission feature this viewset belongs to, e.g. 'employee'.
    bulk_feature = None
    #: Registered spec instances this feature exposes. One-element tuples
    #: make the `spec` request parameter optional.
    bulk_specs = ()

    # ── Resolution ───────────────────────────────────────────────────────────

    def _resolve_company(self, company_id):
        """Scope check. Runs before any job is created, never inside a job body."""
        if not company_id:
            raise ValidationError('company_id is required.')
        PrivateUserData.can_action(
            self.request, company_id,
            message='You do not have access to this company.',
        )
        return get_object_or_404(Company, pk=company_id)

    def _resolve_spec(self, spec_key):
        """
        Pick one of *this feature's* specs.

        Never consults the global registry: a request for `employee` must
        not be able to name another feature's spec and inherit its
        permissions.
        """
        specs = tuple(self.bulk_specs or ())
        if not specs:
            raise ValidationError('No bulk upload is configured for this module.')
        if not spec_key:
            if len(specs) == 1:
                return specs[0]
            options = ', '.join(spec.key for spec in specs)
            raise ValidationError(f'spec is required. Choose one of: {options}.')
        for spec in specs:
            if spec.key == str(spec_key):
                return spec
        options = ', '.join(spec.key for spec in specs)
        raise ValidationError(
            f'Unknown spec "{spec_key}" for this module. Choose one of: {options}.'
        )

    def _employee(self):
        """Acting employee, resolved the way every other view in this app does."""
        user = getattr(self.request, 'user', None)
        return getattr(user, 'employee_profile', None) if user else None

    def _context(self, company, params=None):
        return SpecContext(
            company=company,
            employee=self._employee(),
            params=dict(params or {}),
        )

    def _job_or_error(self, pk):
        """Load a job, refusing one that belongs to another feature or company."""
        try:
            job = (
                BulkUploadJob.objects
                .select_related('company', 'created_by')
                .get(pk=pk)
            )
        except (BulkUploadJob.DoesNotExist, ValueError, TypeError):
            return None, Response(
                {'error': 'Bulk job not found.'}, status=STATUS.HTTP_404_NOT_FOUND,
            )

        if job.feature != self.bulk_feature:
            return None, Response(
                {'error': 'Bulk job not found.'}, status=STATUS.HTTP_404_NOT_FOUND,
            )

        try:
            PrivateUserData.can_action(
                self.request, job.company_id,
                message='You do not have access to this job.',
            )
        except Exception:
            return None, Response(
                {'error': 'You do not have access to this job.'},
                status=STATUS.HTTP_403_FORBIDDEN,
            )
        return job, None

    @staticmethod
    def _page_args(request):
        try:
            page = max(1, int(request.query_params.get('page') or 1))
        except (TypeError, ValueError):
            page = 1
        try:
            page_size = int(request.query_params.get('page_size') or DEFAULT_PAGE_SIZE)
        except (TypeError, ValueError):
            page_size = DEFAULT_PAGE_SIZE
        return page, max(1, min(page_size, MAX_PAGE_SIZE))

    @staticmethod
    def _paginate(queryset, page, page_size, serializer_class):
        total = queryset.count()
        start = (page - 1) * page_size
        rows = list(queryset[start:start + page_size])
        total_pages = (total + page_size - 1) // page_size
        return {
            'data': serializer_class(rows, many=True).data,
            'pagination': {
                'current_page': page,
                'total_pages': total_pages,
                'page_size': page_size,
                'total_count': total,
                'has_previous': page > 1,
                'has_next': page < total_pages,
            },
        }

    # ── Options ──────────────────────────────────────────────────────────────

    def _options(self, request):
        """This feature's specs, for the upload form to render itself."""
        try:
            self._resolve_company(request.query_params.get('company_id'))
        except ValidationError as exc:
            return Response({'error': flatten_error(exc)}, status=STATUS.HTTP_400_BAD_REQUEST)

        payload = [build_spec_payload(spec) for spec in (self.bulk_specs or ())]
        return Response({'data': payload}, status=STATUS.HTTP_200_OK)

    # ── Template download ────────────────────────────────────────────────────

    def _template(self, request, upload_format):
        upload_format = str(getattr(upload_format, 'value', upload_format))
        try:
            spec = self._resolve_spec(request.query_params.get('spec'))
            company = self._resolve_company(request.query_params.get('company_id'))
        except ValidationError as exc:
            return Response({'error': flatten_error(exc)}, status=STATUS.HTTP_400_BAD_REQUEST)

        params = {
            key: value for key, value in request.query_params.items()
            if key not in ('spec', 'format', 'company_id')
        }

        try:
            ctx = self._context(company, params)
            payload, extension = build_template(spec, ctx, upload_format)
        except Exception as exc:
            logger.exception('Bulk template generation failed for %s', spec.key)
            return Response(
                {'error': f'Could not build the template: {flatten_error(exc)}'},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR,
            )

        filename = build_template_filename(company, spec.label, extension)
        response = HttpResponse(
            payload,
            content_type=CONTENT_TYPES.get(upload_format, 'application/octet-stream'),
        )
        response['Content-Disposition'] = f'attachment; filename="{filename}"'
        response['Access-Control-Expose-Headers'] = 'Content-Disposition'
        return response

    # ── Upload (phase one) ───────────────────────────────────────────────────

    def _upload(self, request, upload_format):
        """
        Store the file, create the job, hand it to a background executor, return 202.

        Validation deliberately does not happen here: the client gets an id
        it can poll, so it can show real progress instead of blocking on a
        spinner.
        """
        upload_format = str(getattr(upload_format, 'value', upload_format))
        try:
            spec = self._resolve_spec(request.data.get('spec'))
            company = self._resolve_company(request.data.get('company_id'))
        except ValidationError as exc:
            return Response({'error': flatten_error(exc)}, status=STATUS.HTTP_400_BAD_REQUEST)

        upload = request.FILES.get('file')
        error = self._validate_upload(upload, upload_format)
        if error:
            return error

        params, error = self._parse_params(request.data.get('params'))
        if error:
            return error

        strict = str(request.data.get('strict_mode', '')).strip().lower() in (
            '1', 'true', 'yes', 'on',
        )

        job = BulkUploadJob(
            feature=self.bulk_feature,
            spec_key=spec.key,
            kind=BulkJobKind.UPLOAD,
            upload_format=upload_format,
            company=company,
            original_filename=str(upload.name or '')[:255],
            status=BulkJobStatus.QUEUED,
            status_message='Queued — the file will be checked in a moment.',
            strict_mode=strict,
            params=params,
            created_by=self._employee(),
            requested_by_username=str(getattr(request.user, 'username', '') or '')[:150],
        )
        job.source_file = upload
        job.save()

        log_job_event(
            request, job, 'CREATE',
            operation=f'Uploaded "{job.original_filename}" for bulk {spec.label} import',
            changes={
                'feature': job.feature,
                'spec': spec.key,
                'company': str(company),
                'file': job.original_filename,
                'format': upload_format,
                'strict_mode': strict,
            },
        )

        executor = runner.enqueue(job, runner.JOB_VALIDATE)
        logger.info('Bulk job %s queued for %s via %s', job.pk, spec.key, executor)

        return Response(
            {
                'message': 'Upload received. Checking your file now.',
                'data': BulkUploadJobStatusSerializer(job).data,
            },
            status=STATUS.HTTP_202_ACCEPTED,
        )

    @staticmethod
    def _validate_upload(upload, upload_format):
        if not upload:
            return Response(
                {'error': 'No file was uploaded. Attach the filled-in template as "file".'},
                status=STATUS.HTTP_400_BAD_REQUEST,
            )
        if upload.size == 0:
            return Response(
                {'error': 'The uploaded file is empty.'},
                status=STATUS.HTTP_400_BAD_REQUEST,
            )
        if upload.size > MAX_UPLOAD_BYTES:
            limit = MAX_UPLOAD_BYTES // (1024 * 1024)
            return Response(
                {'error': f'The file is larger than {limit} MB. Please split it up.'},
                status=STATUS.HTTP_400_BAD_REQUEST,
            )
        allowed = FORMAT_EXTENSIONS[upload_format]
        if not str(upload.name or '').lower().endswith(allowed):
            return Response(
                {
                    'error': (
                        f'Expected a {", ".join(allowed)} file for this format, '
                        f'but got "{upload.name}".'
                    )
                },
                status=STATUS.HTTP_400_BAD_REQUEST,
            )
        return None

    @staticmethod
    def _parse_params(raw):
        if isinstance(raw, dict):
            return raw, None
        if not raw:
            return {}, None
        try:
            parsed = json.loads(raw)
        except Exception:
            return None, Response(
                {'error': 'params must be a JSON object.'},
                status=STATUS.HTTP_400_BAD_REQUEST,
            )
        if not isinstance(parsed, dict):
            return None, Response(
                {'error': 'params must be a JSON object.'},
                status=STATUS.HTTP_400_BAD_REQUEST,
            )
        return parsed, None

    # ── Polling / results ────────────────────────────────────────────────────

    def _status(self, request, pk):
        job, error = self._job_or_error(pk)
        if error:
            return error
        return Response(
            {'data': BulkUploadJobStatusSerializer(job).data}, status=STATUS.HTTP_200_OK,
        )

    def _rows(self, request, pk):
        """
        Paginated row results.

        `state=invalid` is the default because that is what the user came
        to see: which rows failed and why. It covers both rows that failed
        validation and rows that validated but blew up at commit.
        `valid`/`committed`/`failed` narrow further; anything else (`all`)
        returns every row.
        """
        job, error = self._job_or_error(pk)
        if error:
            return error

        queryset = job.rows.all()
        state = (request.query_params.get('state') or 'invalid').strip().lower()
        if state == 'invalid':
            queryset = queryset.filter(
                Q(is_valid=False) | Q(commit_state=RowCommitState.FAILED)
            )
        elif state == 'valid':
            queryset = queryset.filter(is_valid=True)
        elif state == 'committed':
            queryset = queryset.filter(commit_state=RowCommitState.COMMITTED)
        elif state == 'failed':
            queryset = queryset.filter(commit_state=RowCommitState.FAILED)

        search = (request.query_params.get('search') or '').strip()
        if search:
            queryset = queryset.filter(
                Q(document_key__icontains=search)
                | Q(commit_error__icontains=search)
                | Q(created_object_label__icontains=search)
            )

        page, page_size = self._page_args(request)
        return Response(
            self._paginate(queryset, page, page_size, BulkUploadJobRowSerializer),
            status=STATUS.HTTP_200_OK,
        )

    def _history(self, request):
        """Past jobs for this feature and company — results survive a page reload."""
        try:
            company = self._resolve_company(request.query_params.get('company_id'))
        except ValidationError as exc:
            return Response({'error': flatten_error(exc)}, status=STATUS.HTTP_400_BAD_REQUEST)

        queryset = (
            BulkUploadJob.objects
            .filter(feature=self.bulk_feature, company=company)
            .select_related('created_by')
        )
        spec_key = request.query_params.get('spec')
        if spec_key:
            queryset = queryset.filter(spec_key=spec_key)
        kind = request.query_params.get('kind')
        if kind:
            queryset = queryset.filter(kind=str(kind).upper())

        page, page_size = self._page_args(request)
        return Response(
            self._paginate(queryset, page, page_size, BulkUploadJobListSerializer),
            status=STATUS.HTTP_200_OK,
        )

    # ── Commit (phase two) ───────────────────────────────────────────────────

    def _commit(self, request, pk):
        """Import the validated rows. This is the user's explicit go-ahead."""
        job, error = self._job_or_error(pk)
        if error:
            return error

        if job.status != BulkJobStatus.VALIDATED:
            return Response(
                {
                    'error': (
                        f'This job cannot be imported from status '
                        f'"{job.get_status_display()}".'
                    )
                },
                status=STATUS.HTTP_400_BAD_REQUEST,
            )
        if not job.valid_rows:
            return Response(
                {'error': 'There are no valid rows to import.'},
                status=STATUS.HTTP_400_BAD_REQUEST,
            )

        raw_skip = request.data.get('skip_invalid', True)
        skip_invalid = str(raw_skip).strip().lower() not in ('0', 'false', 'no', 'off')

        job.touch(
            status=BulkJobStatus.COMMITTING,
            progress_percent=0,
            strict_mode=not skip_invalid,
            status_message='Import queued…',
        )
        log_job_event(
            request, job, 'UPDATE',
            operation=f'Confirmed bulk import of "{job.original_filename}"',
            changes={
                'status': {'old': BulkJobStatus.VALIDATED, 'new': BulkJobStatus.COMMITTING},
                'valid_rows': job.valid_rows,
                'skip_invalid': skip_invalid,
            },
        )
        executor = runner.enqueue(job, runner.JOB_COMMIT, skip_invalid=skip_invalid)
        logger.info('Bulk job %s commit queued via %s', job.pk, executor)

        return Response(
            {
                'message': f'Importing {job.valid_rows:,} row(s).',
                'data': BulkUploadJobStatusSerializer(job).data,
            },
            status=STATUS.HTTP_202_ACCEPTED,
        )

    def _cancel(self, request, pk):
        job, error = self._job_or_error(pk)
        if error:
            return error

        if job.status not in (BulkJobStatus.QUEUED, BulkJobStatus.VALIDATED,
                              BulkJobStatus.PARSING, BulkJobStatus.VALIDATING):
            return Response(
                {'error': f'A {job.get_status_display()} job cannot be cancelled.'},
                status=STATUS.HTTP_400_BAD_REQUEST,
            )

        previous_status = job.status
        job.touch(
            status=BulkJobStatus.CANCELLED,
            status_message='Cancelled — nothing was imported.',
            finished_at=timezone.now(),
        )
        log_job_event(
            request, job, 'UPDATE',
            operation=f'Cancelled bulk import of "{job.original_filename}"',
            changes={'status': {'old': previous_status, 'new': BulkJobStatus.CANCELLED}},
        )
        return Response(
            {'message': 'Cancelled. Nothing was imported.',
             'data': BulkUploadJobStatusSerializer(job).data},
            status=STATUS.HTTP_200_OK,
        )

    # ── Error report ─────────────────────────────────────────────────────────

    def _error_report(self, request, pk):
        """The failed rows with their reasons, shaped for fix-and-re-upload."""
        job, error = self._job_or_error(pk)
        if error:
            return error
        try:
            spec = self._resolve_spec(job.spec_key)
        except ValidationError as exc:
            return Response({'error': flatten_error(exc)}, status=STATUS.HTTP_400_BAD_REQUEST)

        requested = (request.query_params.get('format') or '').strip().lower() or None
        if requested and requested not in FORMAT_EXTENSIONS:
            requested = None

        try:
            # The report lists the job's own columns, so it is bound to the job's params.
            from .jobs import build_context
            spec = spec.for_context(build_context(job))
            payload, extension = build_error_report(job, spec, upload_format=requested)
        except Exception as exc:
            logger.exception('Bulk error report failed for job %s', job.pk)
            return Response(
                {'error': f'Could not build the report: {flatten_error(exc)}'},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR,
            )

        filename = build_error_report_filename(job.company, spec.label, extension)
        content_type = (
            'text/csv' if extension == 'csv'
            else CONTENT_TYPES[UploadFormat.XLSX.value]
        )
        response = HttpResponse(payload, content_type=content_type)
        response['Content-Disposition'] = f'attachment; filename="{filename}"'
        response['Access-Control-Expose-Headers'] = 'Content-Disposition'
        return response

    # ── Bulk submit ──────────────────────────────────────────────────────────

    def _bulk_submit(self, request):
        """Submit a selection of existing draft documents for approval."""
        try:
            spec = self._resolve_spec(request.data.get('spec'))
            company = self._resolve_company(request.data.get('company_id'))
        except ValidationError as exc:
            return Response({'error': flatten_error(exc)}, status=STATUS.HTTP_400_BAD_REQUEST)

        ids = request.data.get('ids') or []
        if isinstance(ids, str):
            ids = [part.strip() for part in ids.split(',') if part.strip()]
        ids = [str(value) for value in ids if str(value).strip()]
        if not ids:
            return Response(
                {'error': 'Select at least one document to submit.'},
                status=STATUS.HTTP_400_BAD_REQUEST,
            )

        try:
            ctx = self._context(company)
            eligible = {
                str(value) for value in
                spec.submittable_queryset(ctx).values_list('pk', flat=True)
            }
        except NotImplementedError:
            return Response(
                {'error': f'{spec.label} does not support bulk submit.'},
                status=STATUS.HTTP_400_BAD_REQUEST,
            )
        except Exception as exc:
            logger.exception('Bulk submit eligibility check failed for %s', spec.key)
            return Response({'error': flatten_error(exc)}, status=STATUS.HTTP_400_BAD_REQUEST)

        unknown = [value for value in ids if value not in eligible]
        if unknown:
            return Response(
                {
                    'error': (
                        f'{len(unknown)} of the selected document(s) are not in a '
                        f'submittable state — they may already have been submitted. '
                        f'Refresh the list and try again.'
                    ),
                    'ids': unknown[:20],
                },
                status=STATUS.HTTP_400_BAD_REQUEST,
            )

        job = BulkUploadJob.objects.create(
            feature=self.bulk_feature,
            spec_key=spec.key,
            kind=BulkJobKind.SUBMIT,
            upload_format=UploadFormat.NA,
            company=company,
            status=BulkJobStatus.QUEUED,
            status_message=f'Queued — submitting {len(ids)} document(s).',
            total_rows=len(ids),
            total_documents=len(ids),
            params={'ids': ids},
            created_by=self._employee(),
            requested_by_username=str(getattr(request.user, 'username', '') or '')[:150],
        )

        executor = runner.enqueue(job, runner.JOB_SUBMIT)
        logger.info('Bulk submit job %s queued for %s via %s', job.pk, spec.key, executor)

        return Response(
            {
                'message': f'Submitting {len(ids)} document(s).',
                'data': BulkUploadJobStatusSerializer(job).data,
            },
            status=STATUS.HTTP_202_ACCEPTED,
        )
