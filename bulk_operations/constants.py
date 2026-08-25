"""
Enumerations and shared constants for the bulk upload / bulk submit framework.

Kept free of model imports so any module (specs, views, tasks, the runner) can
import from here without triggering app-loading order problems.
"""
from django.db import models


class BulkJobKind(models.TextChoices):
    """What a job actually does."""
    UPLOAD = 'UPLOAD', 'File Upload'
    SUBMIT = 'SUBMIT', 'Bulk Submit'


class UploadFormat(models.TextChoices):
    XLSX = 'xlsx', 'Excel'
    CSV = 'csv', 'CSV'
    JSON = 'json', 'JSON'
    NA = 'na', 'Not Applicable'


class BulkJobStatus(models.TextChoices):
    QUEUED = 'QUEUED', 'Queued'
    PARSING = 'PARSING', 'Reading File'
    VALIDATING = 'VALIDATING', 'Checking Rows'
    VALIDATED = 'VALIDATED', 'Checked — Awaiting Confirmation'
    COMMITTING = 'COMMITTING', 'Importing'
    COMPLETED = 'COMPLETED', 'Completed'
    PARTIAL = 'PARTIAL', 'Completed With Errors'
    FAILED = 'FAILED', 'Failed'
    CANCELLED = 'CANCELLED', 'Cancelled'


class RowCommitState(models.TextChoices):
    PENDING = 'PENDING', 'Pending'
    COMMITTED = 'COMMITTED', 'Committed'
    SKIPPED = 'SKIPPED', 'Skipped'
    FAILED = 'FAILED', 'Failed'


class ExecutorMode(models.TextChoices):
    """
    How a job body gets off the request thread. Resolved by `runner.enqueue`.

    AUTO is the default: uses a live Celery worker when one is reachable and
    falls back to an in-process thread pool otherwise, so a job never parks in
    QUEUED waiting for a worker that isn't running.
    """
    AUTO = 'auto', 'Auto-detect'
    CELERY = 'celery', 'Celery Worker'
    THREAD = 'thread', 'In-process Thread'
    EAGER = 'eager', 'Inline (synchronous)'


# ── Status groupings ─────────────────────────────────────────────────────────

#: Nothing further will happen to a job in one of these states.
TERMINAL_STATUSES = frozenset({
    BulkJobStatus.COMPLETED,
    BulkJobStatus.PARTIAL,
    BulkJobStatus.FAILED,
    BulkJobStatus.CANCELLED,
})

#: Work is (or should be) happening right now — the frontend polls while here.
ACTIVE_STATUSES = frozenset({
    BulkJobStatus.QUEUED,
    BulkJobStatus.PARSING,
    BulkJobStatus.VALIDATING,
    BulkJobStatus.COMMITTING,
})

#: Validated but not yet committed: the two-phase pause where the user decides.
AWAITING_STATUSES = frozenset({BulkJobStatus.VALIDATED})

#: A job in one of these with a stale heartbeat was abandoned mid-flight (web
#: process restart, worker kill) and can be re-driven by `manage.py run_bulk_jobs`.
RECOVERABLE_STATUSES = frozenset({
    BulkJobStatus.QUEUED,
    BulkJobStatus.PARSING,
    BulkJobStatus.VALIDATING,
    BulkJobStatus.COMMITTING,
})

#: How long a job may go without a heartbeat before it is considered abandoned.
STALE_HEARTBEAT_SECONDS = 300

#: How long a VALIDATED job may sit unconfirmed before it is treated as
#: abandoned and cancelled, which releases its uploaded file.
ABANDONED_VALIDATED_SECONDS = 3 * 24 * 60 * 60

#: Progress/heartbeat writes are batched to avoid one UPDATE per row.
PROGRESS_FLUSH_EVERY = 25


# ── File handling ────────────────────────────────────────────────────────────

FORMAT_EXTENSIONS = {
    UploadFormat.XLSX.value: ('.xlsx', '.xlsm'),
    UploadFormat.CSV.value: ('.csv', '.zip'),
    UploadFormat.JSON.value: ('.json',),
}

#: Guard against someone uploading a huge file into a worker thread.
MAX_UPLOAD_BYTES = 25 * 1024 * 1024

#: Hard ceiling on rows accepted from one file, so a runaway sheet cannot
#: exhaust memory.
MAX_ROWS = 20000

CONTENT_TYPES = {
    UploadFormat.XLSX.value: 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
    UploadFormat.CSV.value: 'application/zip',
    UploadFormat.JSON.value: 'application/json',
}
