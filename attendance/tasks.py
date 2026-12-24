# attendance/tasks.py
from celery import shared_task,current_task
from celery.utils.log import get_task_logger
from django.utils import timezone
from django.db import transaction
from django.db.models import F, Q
from datetime import datetime, timedelta, time
from .models import (
    AttendanceSettings, AttendanceRecord, WorkShift, AttendanceStatus,
    AttendanceRecomputeQueue, AttendanceRecomputeRun, BiotimePunch, BiotimeSyncState,
)
from .biotime_client import BiotimeClient, store_punches
from .ingest_coverage import record_fetch
from .attendance_engine import (
    RecomputeResult, enqueue_recompute, finish_run, recompute_days, recompute_range, start_run,
)
from .attendance_calculator import late_minutes_for
from .shift_resolver import owning_dates_for, resolve_windows
from business_company.models import Company,CompanyLocation
from employee.models import EmployeeBasicInformation, EmployeeWorkSchedule
from .attendance_lock import AttendanceLock
from notification.utils.service import notification_service
from system_manager.utils.private_user_data import PrivateUserData
import os, uuid
from django.conf import settings
from authentication.models import HRMUser
from attendance.utils.utils_attendance_record_export.utils_export_attendance_record import ExportAttendanceRecordUtils
from audit.utils import log_system_action

logger = get_task_logger(__name__)

# Nothing in this project set a task time limit, so a stuck sync held a prefork slot
# indefinitely - on the single shared queue that also carries every webhook delivery.
REALTIME_SOFT_LIMIT = 120
REALTIME_HARD_LIMIT = 180
BULK_SYNC_SOFT_LIMIT = 60 * 50
BULK_SYNC_HARD_LIMIT = 60 * 60

#: How far back each ingestion mode re-reads.
#:
#: BioTime offers no usable cursor - ``id__gte``, ``ordering`` and ``upload_time__gte``
#: are all silently ignored by this build, leaving a ``punch_time`` range as the only
#: server-side filter. And punches arrive late: measured upload lag over one production
#: day was p50 0.0h, p90 0.2h, p99 8.0h, max 13.0h. A high-water mark on punch_time
#: would therefore advance past punches that had not been uploaded yet and never look
#: back at them.
#:
#: So each mode re-reads an overlapping window and lets BiotimePunch's unique
#: constraint absorb the repeats. The fast poll makes punches feel live; the reconcile
#: is what makes the data *correct* despite the upload lag; the sweep is the backstop.
POLL_LOOKBACK = timedelta(hours=2)
RECONCILE_LOOKBACK = timedelta(hours=48)
SWEEP_LOOKBACK = timedelta(days=14)

#: Punches can be stamped slightly ahead of server time by a drifting device clock.
POLL_LOOKAHEAD = timedelta(minutes=5)

class _TaskRequest:
    def __init__(self, params: dict, user):
        self.query_params = params
        self.user = user
        self.META = {}

@shared_task
def generate_company_monthly_excel_report(date_str, company_id, location_id, department_id, requesting_user_id):
    try:
        user = HRMUser.objects.get(id=requesting_user_id)
        company = Company.objects.get(id=company_id)

        fake_request = _TaskRequest(
            params={
                'date':          date_str,
                'company_id':    company_id,
                'location_id':   location_id,
                'department_id': department_id,
            },
            user=user,
        )

        export_utils = ExportAttendanceRecordUtils(fake_request)
        result = export_utils.export_company_monthly_calendar_attendance_excel()

        # result is (HttpResponse, status_code) on success, (dict, status_code) on error
        if isinstance(result, tuple):
            response_obj, status_code = result
        else:
            logger.error("Unexpected return from export_company_monthly_calendar_attendance_excel")
            return

        if not hasattr(response_obj, 'content'):
            logger.error(f"Excel export failed: {response_obj}")
            return

        # ── Save file to temporary directory ──────────────────────────────────
        token    = str(uuid.uuid4())
        temp_dir = os.path.join(settings.MEDIA_ROOT, 'Temporary_Files')
        os.makedirs(temp_dir, exist_ok=True)

        # Derive filename from Content-Disposition header
        content_disp = response_obj.get('Content-Disposition', '')
        raw_filename  = content_disp.split('filename=')[-1].strip('"') if 'filename=' in content_disp else 'report.xlsx'
        file_name     = f"{token}_{raw_filename}"
        file_path     = os.path.join(temp_dir, file_name)

        with open(file_path, 'wb') as f:
            f.write(response_obj.content)

        # ── Notification ──────────────────────────────────────────────────────
        if os.environ.get('PROJECT_ENVIRONMENT') == 'development':
            api_base = os.environ.get('API_DEVELOPMENT_BASE_LINK', '')
        else:
            api_base = os.environ.get('API_PRODUCTION_BASE_LINK', '')

        download_link = f"{api_base}api/service_attendance/attendance-records/download-temp/?token={token}"

        notification = notification_service.create_notification(
            title='Monthly Attendance Excel Report Ready',
            description='Your monthly attendance Excel report has been generated. Click to download.',
            notification_type='info',
            link=download_link,
            company=company,
            created_by=user,
        )
        notification_service.send_to_user(notification, user)

    except Exception as e:
        logger.error(f"[generate_company_monthly_excel_report] {str(e)}", exc_info=True)

# ---------------------------------------------------------------------------
# BioTime ingestion
# ---------------------------------------------------------------------------

def ingest_window(company, since, until, source=BiotimePunch.SOURCE_POLL):
    """
    Pull ``[since, until]`` from BioTime, store what is new, and queue the affected days.

    Returns ``(punches_stored, pairs_queued)``.

    The days a punch affects are decided by shift *ownership*, not by the punch's
    calendar date - a 06:00 punch closing a night shift dirties the previous day's
    record, which is exactly the case the old date-keyed sync could not express.
    """
    client = BiotimeClient(company)
    raw = client.fetch_transactions(since, until)
    fresh = store_punches(company, raw, client, source=source)

    # Recorded only after the fetch returned, and before the early exit below: a window
    # that came back empty is still a window we *asked* for, and that is the whole point
    # of the record. Claiming coverage for a request that raised would assert data we do
    # not have, so this sits after fetch_transactions rather than before it.
    record_fetch(company, since, until, punches_returned=len(raw), source=source)

    if not fresh:
        return 0, 0

    tz = client.tz
    employee_ids = {p.employee_id for p in fresh if p.employee_id}
    if not employee_ids:
        # Every new punch belongs to an emp_code we do not recognise yet. The punches
        # are stored regardless, so they will be picked up once the person exists.
        return len(fresh), 0

    employees = list(EmployeeBasicInformation.objects.filter(pk__in=employee_ids))

    # A punch near midnight can belong to the previous or the next day's shift, so
    # resolve a day either side of every punch and let ownership decide.
    candidate_dates = set()
    for punch in fresh:
        local_date = timezone.localtime(punch.punch_time, tz).date()
        candidate_dates.update((local_date - timedelta(days=1), local_date, local_date + timedelta(days=1)))

    windows = resolve_windows(employees, candidate_dates, tz=tz, company=company)
    windows_by_employee = {}
    for (employee_id, _date), window in windows.items():
        windows_by_employee.setdefault(employee_id, []).append(window)

    # The same ownership rule the recompute files punches by, so the day queued here is
    # the day the punch is later found under.
    pairs = set()
    for punch in fresh:
        for window in owning_dates_for(punch.punch_time, windows_by_employee.get(punch.employee_id, ())):
            pairs.add((punch.employee_id, window.date))

    enqueue_recompute(pairs, reason=source)
    return len(fresh), len(pairs)


def ingest_range(company, start_date, end_date, source=BiotimePunch.SOURCE_BACKFILL):
    """Pull a whole date range in one crawl. Used by range syncs and the backfill command."""
    client = BiotimeClient(company)
    tz = client.tz
    since = timezone.make_aware(datetime.combine(start_date, time.min), tz)
    # Widen the tail by a day so an overnight shift starting on end_date keeps its
    # early-morning check-out.
    until = timezone.make_aware(datetime.combine(end_date + timedelta(days=1), time.max), tz)

    raw = client.fetch_transactions(since, until)
    fresh = store_punches(company, raw, client, source=source)
    record_fetch(company, since, until, punches_returned=len(raw), source=source)
    return len(fresh)


def _companies_with_biotime():
    return Company.objects.filter(
        bio_time__isnull=False,
        bio_time__bio_time_base_url__isnull=False,
    ).exclude(bio_time__bio_time_base_url='').distinct()


def _record_sync_health(company, *, error=None, ingested=0, field=None):
    state, _ = BiotimeSyncState.objects.get_or_create(company=company)
    now = timezone.now()
    if field:
        setattr(state, field, now)
    if error:
        state.last_error = str(error)[:2000]
        state.last_error_at = now
        state.consecutive_failures += 1
    else:
        state.consecutive_failures = 0
        state.punches_ingested_total += ingested
        if ingested:
            latest = (BiotimePunch.objects.filter(company=company)
                      .order_by('-punch_time').values_list('punch_time', flat=True).first())
            state.last_punch_time_seen = latest
    state.save()
    return state


@shared_task(soft_time_limit=REALTIME_SOFT_LIMIT, time_limit=REALTIME_HARD_LIMIT)
def poll_biotime_punches(company_id, lookback_seconds=None, source=BiotimePunch.SOURCE_POLL,
                         health_field='last_poll_at'):
    """
    The real-time path. Reads a short trailing window and queues whatever is new.

    Measured cost of the default 2-hour window against the live instance: about 160
    punches, under a second. A quiet minute stores nothing and therefore queues
    nothing, so the downstream recompute does no work at all.
    """
    from django.core.cache import cache

    try:
        company = Company.objects.select_related('bio_time').get(pk=company_id)
    except Company.DoesNotExist:
        return {'success': False, 'error': f'company {company_id} not found'}

    state = BiotimeSyncState.objects.filter(company=company).first()
    if state and not state.enabled:
        return {'success': True, 'skipped': 'ingestion disabled for this company'}

    # A company with no BioTime credentials has nothing to poll. Without this it reaches
    # BiotimeClient, raises DoesNotExist, and is filed as an ingestion *failure* - which
    # is how one company sat at consecutive_failures with an alarming last_error for
    # hours when the truth was simply that it has no device.
    if not getattr(company, 'bio_time', None) or not company.bio_time.bio_time_base_url:
        return {'success': True, 'skipped': 'no BioTime configuration for this company'}

    # Skip rather than stack: if the previous poll is still running, this one has
    # nothing to add - the next tick covers the same window anyway.
    lock_key = f"biotime-poll-{company_id}-{source}"
    if not cache.add(lock_key, '1', timeout=REALTIME_HARD_LIMIT):
        return {'success': True, 'skipped': 'poll already running'}

    try:
        lookback = timedelta(seconds=lookback_seconds) if lookback_seconds else POLL_LOOKBACK
        now = timezone.now()
        stored, queued = ingest_window(company, now - lookback, now + POLL_LOOKAHEAD, source=source)
        _record_sync_health(company, ingested=stored, field=health_field)
        return {'success': True, 'punches_stored': stored, 'pairs_queued': queued}
    except Exception as e:
        logger.error("BioTime poll failed for company %s: %s", company_id, e, exc_info=True)
        _record_sync_health(company, error=e, field=health_field)
        return {'success': False, 'error': str(e)}
    finally:
        cache.delete(lock_key)


@shared_task
def poll_all_biotime_punches():
    """Fan the 60-second poll out across every company with BioTime configured."""
    company_ids = list(_companies_with_biotime().values_list('pk', flat=True))
    for company_id in company_ids:
        poll_biotime_punches.delay(company_id)
    return {'success': True, 'companies': len(company_ids)}


@shared_task
def reconcile_all_biotime_punches():
    """
    The 15-minute sweep that catches late uploads.

    This is not redundant with the 60-second poll. Punches reach BioTime up to ~13
    hours after they happen, and the API can only be filtered by ``punch_time``, so a
    punch uploaded at 20:00 for an 08:00 arrival is invisible to every short window
    that ran in between. Without this, those punches would never be seen.
    """
    company_ids = list(_companies_with_biotime().values_list('pk', flat=True))
    for company_id in company_ids:
        poll_biotime_punches.delay(
            company_id,
            lookback_seconds=int(RECONCILE_LOOKBACK.total_seconds()),
            source=BiotimePunch.SOURCE_RECONCILE,
            health_field='last_reconcile_at',
        )
    return {'success': True, 'companies': len(company_ids)}


@shared_task
def sweep_all_biotime_punches():
    """Nightly backstop over the last two weeks."""
    company_ids = list(_companies_with_biotime().values_list('pk', flat=True))
    for company_id in company_ids:
        poll_biotime_punches.delay(
            company_id,
            lookback_seconds=int(SWEEP_LOOKBACK.total_seconds()),
            source=BiotimePunch.SOURCE_RECONCILE,
            health_field='last_sweep_at',
        )
    return {'success': True, 'companies': len(company_ids)}


#: A request that has failed this many times is dropped (and logged) instead of retried forever.
RECOMPUTE_MAX_ATTEMPTS = 10


@shared_task(soft_time_limit=REALTIME_SOFT_LIMIT, time_limit=REALTIME_HARD_LIMIT)
def drain_attendance_recompute_queue(batch_size=2000):
    """
    Rebuild the attendance days that ingestion marked dirty.

    Rows stay queued until their recompute succeeds, so a failure retries on the next
    tick instead of vanishing with the task that was holding it - the same durability
    property as ``sync_provider.SyncOutbox``.
    """
    # Claim the rows by deleting them in the same transaction that reads them (skip_locked
    # keeps two overlapping drains off the same rows). A punch that arrives while the
    # recompute runs then inserts a fresh row instead of conflicting with one this drain
    # is about to delete, which is how it used to be lost. A failure puts the rows back.
    with transaction.atomic():
        rows = list(
            AttendanceRecomputeQueue.objects
            .select_for_update(skip_locked=True, of=('self',))
            .select_related('employee__employee_company')
            .order_by('created_at')[:batch_size]
        )
        AttendanceRecomputeQueue.objects.filter(pk__in=[row.pk for row in rows]).delete()
    if not rows:
        return {'success': True, 'processed': 0}

    by_company = {}
    for row in rows:
        company = row.employee.employee_company
        if company is None:
            # Nothing to rebuild against; the row was claimed above, so it is dropped.
            logger.warning("Dropping recompute request for %s: employee has no company", row.employee_id)
            continue
        by_company.setdefault(company, []).append(row)

    processed = 0
    result = RecomputeResult()
    for company, company_rows in by_company.items():
        pairs = [(row.employee_id, row.date) for row in company_rows]
        dates = sorted({row.date for row in company_rows})
        try:
            # The real-time path is the *most frequent* writer of attendance, so it needs
            # a run of its own. Without one it would rewrite records all day leaving no
            # trail and nothing to roll back - the audit guarantee would hold only for
            # the operator-triggered paths, which are the rare ones.
            run = start_run(
                company,
                trigger=AttendanceRecomputeRun.TRIGGER_POLL,
                reason='real-time recompute queue drain',
                range_start=dates[0], range_end=dates[-1],
                mark_absent=False,
            )
            batch = recompute_days(company, pairs, mark_absent=False, run=run)
            if batch.created or batch.updated:
                finish_run(run, batch)
            else:
                # A quiet drain - punches arrived but changed no derived value. Keeping a
                # row for it would bury the runs that did change something under thousands
                # that did not, one per minute, which is how an audit trail stops being read.
                run.delete()
            result.merge(batch)
            processed += len(company_rows)
            _broadcast_attendance_updated(company, {row.date for row in company_rows})
        except Exception as e:
            logger.error("Recompute failed for company %s: %s", company.pk, e, exc_info=True)
            # Put the claimed rows back, with the failure recorded. A newer row for the
            # same employee-day wins the conflict, which is the one to keep.
            AttendanceRecomputeQueue.objects.bulk_create(
                [
                    AttendanceRecomputeQueue(
                        employee_id=row.employee_id, date=row.date, reason=row.reason,
                        attempts=row.attempts + 1, last_error=str(e)[:2000],
                    )
                    for row in company_rows
                    if row.attempts + 1 < RECOMPUTE_MAX_ATTEMPTS
                ],
                ignore_conflicts=True,
            )

    return {'success': True, 'processed': processed, **result.as_dict()}


def _broadcast_attendance_updated(company, dates):
    """
    Tell connected clients that a company's attendance changed.

    Channels is already configured for notifications, so the attendance page can
    refresh itself instead of waiting for a manual reload. Best-effort: a websocket
    problem must never fail an ingest.
    """
    try:
        from asgiref.sync import async_to_sync
        from channels.layers import get_channel_layer

        layer = get_channel_layer()
        if layer is None:
            return
        async_to_sync(layer.group_send)(
            f"attendance_company_{company.pk}",
            {
                'type': 'attendance.updated',
                'company_id': str(company.pk),
                'dates': sorted(str(d) for d in dates),
            },
        )
    except Exception:
        logger.debug("Attendance websocket broadcast skipped", exc_info=True)


def _notify(sync_by, company, title, description, start_date):
    link = notification_service.generate_link(
        f"attendance/record-attendance?date={start_date:%d-%m-%Y}"
    )
    notification = notification_service.create_notification(
        title=title, link=link, description=description, company=company,
    )
    notification_service.send_to_user(notification, sync_by)


@shared_task(soft_time_limit=BULK_SYNC_SOFT_LIMIT, time_limit=BULK_SYNC_HARD_LIMIT)
def sync_biotime(company_id, start_date, end_date, location_id, sync_by):
    """
    Operator-triggered resync of a date range.

    Two passes, where there used to be one interleaved loop:

    1. Pull the **whole range** into ``BiotimePunch`` in a single paginated crawl.
       The old version called ``fetch_all_records`` once per date - 30 separate
       crawls for a month, each paging at 100 records with a half-second sleep
       between pages. Measured against the live instance, a month is 46,166 punches
       and five pages: about two minutes rather than the better part of an hour.
    2. Recompute the range from stored punches, which touches no network at all.
       Re-running the same range afterwards costs zero BioTime calls.

    Failures are now reported. Previously every exception was swallowed by the
    handler at the bottom, and because the success notification sat inside the same
    ``try``, a failed sync simply notified nobody and looked like it was still running.
    """
    from django.core.cache import cache

    started = timezone.now()
    company = None
    start_date_formatted = end_date_formatted = None

    try:
        company_id = int(company_id)
        location_id = int(location_id) if location_id else None

        company = Company.objects.get(pk=company_id)

        start_date_formatted = datetime.strptime(start_date, "%Y-%m-%d").date()
        end_date_formatted = datetime.strptime(end_date, "%Y-%m-%d").date()
        if start_date_formatted > end_date_formatted:
            raise ValueError('start_date cannot be after end_date')

        user_companies, user_locations = PrivateUserData._get_user_company_and_location_by_username(sync_by)
        allowed_location_ids = [loc.id for loc in user_locations]

        if location_id:
            if location_id not in allowed_location_ids:
                _notify(
                    sync_by, company,
                    f"Error in Biotime Sync for {start_date_formatted:%d-%m-%Y} to {end_date_formatted:%d-%m-%Y}",
                    "You do not have permission to sync for this location.",
                    start_date_formatted,
                )
                return {'success': False, 'error': 'location not permitted'}
            locations = list(CompanyLocation.objects.filter(pk=location_id))
        else:
            locations = list(CompanyLocation.objects.filter(pk__in=allowed_location_ids))

        # One company-wide sync at a time. Overlapping runs used to fight over a
        # per-employee cache lock whose loser silently *skipped* those employees,
        # so a colliding run produced quietly partial data.
        lock_key = f"biotime-range-sync-{company_id}"
        if not cache.add(lock_key, str(started), timeout=BULK_SYNC_HARD_LIMIT):
            _notify(
                sync_by, company,
                "Biotime Sync Already Running",
                "Another sync for this company is still in progress. Try again once it finishes.",
                start_date_formatted,
            )
            return {'success': False, 'error': 'sync already running'}

        try:
            ingested = ingest_range(company, start_date_formatted, end_date_formatted,
                                    source=BiotimePunch.SOURCE_BACKFILL)

            result = RecomputeResult()
            if locations:
                for location in locations:
                    result.merge(recompute_range(
                        company, start_date_formatted, end_date_formatted, location=location,
                    ))
            else:
                result.merge(recompute_range(company, start_date_formatted, end_date_formatted))
        finally:
            cache.delete(lock_key)

        elapsed = (timezone.now() - started).total_seconds()
        summary = result.as_dict()

        log_system_action(
            action='SYNC',
            model_name='AttendanceRecord',
            record_id=f"sync-{company_id}-{start_date_formatted}-{end_date_formatted}",
            operation=f"BioTime range sync {start_date_formatted}..{end_date_formatted}",
            actor_label=f"BioTime Sync ({sync_by})",
            changes={
                'action': 'BIOTIME_RANGE_SYNC',
                'company_id': str(company_id),
                'start_date': str(start_date_formatted),
                'end_date': str(end_date_formatted),
                'location_ids': [loc.pk for loc in locations],
                'punches_ingested': ingested,
                'elapsed_seconds': round(elapsed, 1),
                **summary,
            },
        )

        _notify(
            sync_by, company,
            f"Biotime Sync Completed for {start_date_formatted:%d-%m-%Y} to {end_date_formatted:%d-%m-%Y}",
            (f"{ingested} punch(es) ingested. "
             f"{summary['created']} record(s) created, {summary['updated']} updated, "
             f"{summary['skipped_protected']} left untouched (locked or regularized). "
             f"Finished in {elapsed:.0f}s."),
            start_date_formatted,
        )
        return {'success': True, 'punches_ingested': ingested, 'elapsed_seconds': elapsed, **summary}

    except Exception as e:
        logger.error(f"[Biotime Sync Error] {str(e)}", exc_info=True)
        if company is not None and start_date_formatted is not None:
            try:
                _notify(
                    sync_by, company,
                    f"Biotime Sync Failed for {start_date_formatted:%d-%m-%Y} to {end_date_formatted:%d-%m-%Y}",
                    f"The sync did not complete: {e}",
                    start_date_formatted,
                )
            except Exception:
                logger.exception("Could not deliver the Biotime sync failure notification")
        return {'success': False, 'error': str(e)}


    
@shared_task(bind=True, soft_time_limit=BULK_SYNC_SOFT_LIMIT, time_limit=BULK_SYNC_HARD_LIMIT)
def process_company_attendance(self,company_id: str, date: str = None, periodic_task_name: str = None, process_previous_day: bool = False):

    try:
        print(f"RUNNING TASK PROCESS COMPANY ATTENDANCE - COMPANY ID:{company_id}\n\n")
        logger.info(f"Starting attendance processing for company {company_id}")
        # The periodic tasks encode their workshift id as the name prefix. Callers that
        # invoke this task directly (process_all_companies_attendance, ad-hoc runs) pass
        # no name at all - that used to raise AttributeError here.
        workshift = None
        if periodic_task_name:
            workshift_id = periodic_task_name.split('_')[0]
            workshift = WorkShift.objects.filter(id=workshift_id).first()
            if workshift is None:
                logger.warning(f"No workshift {workshift_id} for periodic task {periodic_task_name}")
        locations = workshift.location.all() if workshift else None
        # Get company
        try:
            company = Company.objects.get(id=company_id)
        except Company.DoesNotExist:
            logger.error(f"Company {company_id} not found")
            return {'success': False, 'error': f'Company {company_id} not found'}
        
        # Get attendance settings (back to OneToOne)
        try:
            attendance_settings = AttendanceSettings.objects.get(company=company)
        except AttendanceSettings.DoesNotExist:
            logger.error(f"No attendance settings found for company {company.name}")
            return {'success': False, 'error': f'No attendance settings for company {company.name}'}
        
        # Get all locations for the company
        all_locations = CompanyLocation.objects.filter(company=company)
        if not all_locations.exists():
            logger.error(f"No locations found for company {company.name}")
            return {'success': False, 'error': f'No locations found for company {company.name}'}
        if locations:
            all_locations = locations
        
        # Use provided date, else today - or yesterday for the night-shift end-of-day
        # run, which closes out the previous day's shift.
        if not date:
            target_date = timezone.localdate()
            if process_previous_day:
                target_date = target_date - timedelta(days=1)
            date = target_date.strftime('%Y-%m-%d')
        
        # Check biometric tracking once (applies to all locations)
        if 'biometric' not in attendance_settings.tracking_methods:
            logger.info(f"Biometric tracking not enabled for company {company.name}")
            return {
                'success': True,
                'message': 'Biometric tracking not enabled',
                'tracking_methods': list(attendance_settings.tracking_methods),
                'processed': False
            }
        
        # Process each location for holidays and attendance
        location_results = []
        holiday_locations = []
        processed_locations = []

        target = datetime.strptime(date, '%Y-%m-%d').date()

        # One ingest for the whole company, then recompute per location from stored
        # punches. The old shape fetched once but then re-ran the *entire* per-employee
        # pipeline once per location, each pass re-reading the same schedules, leave and
        # settings for the same full punch set.
        ingest_range(company, target, target, source=BiotimePunch.SOURCE_RECONCILE)

        for location in all_locations:
            try:
                result = recompute_range(company, target, target, location=location)

                location_results.append({
                    'location_id': location.id,
                    'location_name': location.name,
                    'status': 'processed',
                    'message': f'Attendance processed successfully for location {location.name}',
                    'processed': True,
                    'attendance_result': result.as_dict(),
                })
                processed_locations.append(location.name)
                logger.info(f"Completed attendance processing for location {location.name}")

            except Exception as e:
                location_results.append({
                    'location_id': location.id,
                    'location_name': location.name,
                    'status': 'error',
                    'message': f'Error processing attendance for location {location.name}: {str(e)}',
                    'processed': False
                })
                logger.error(f"Error processing attendance for location {location.name}: {str(e)}")

        _broadcast_attendance_updated(company, {target})

        # Prepare final result
        final_result = {
            # A location that errored is not a success, however many others worked.
            'success': not any(r.get('status') == 'error' for r in location_results),
            'company_id': company_id,
            'company_name': company.name,
            'date': date,
            'total_locations': len(all_locations),
            'holiday_locations': holiday_locations,
            'processed_locations': processed_locations,
            'location_results': location_results,
            'processed': len(processed_locations) > 0
        }
             
        return final_result
        
    except Exception as e:
        logger.error(f"Error processing attendance for company {company_id}: {str(e)}")
        return {'success': False, 'error': str(e)}


@shared_task
def mark_absent_employees(company_id: str, date: str):
    """
    Mark employees as absent if they haven't punched in for the day.
    Skips marking if the date is a holiday.
    """
    try:
        logger.info(f"Marking absent employees for company {company_id} on {date}")
        
        # Parse date
        attendance_date = datetime.strptime(date, '%Y-%m-%d').date()
        
        # Get company
        try:
            company = Company.objects.get(id=company_id)
        except Company.DoesNotExist:
            logger.error(f"Company {company_id} not found")
            return {'success': False, 'error': f'Company {company_id} not found'}
        
        # Import Holiday model
        from business_company.models import Holiday
        
        # Check if the date is a holiday - if so, skip marking absent
        if Holiday.is_date_off(company, attendance_date):
            logger.info(f"{date} is a holiday for company {company.name} - skipping absent marking")
            return {
                'success': True,
                'message': f'{date} is a holiday - no absent marking needed',
                'holiday': True,
                'absent_count': 0,
                'date': date,
                'company_id': company_id
            }
        
        # Get all active employees of the company
        active_employees = list(EmployeeBasicInformation.objects.filter(
            employee_company_id=company_id,
            employee_status='Active'
        ))

        # Three bulk reads and one bulk insert, replacing two queries plus a possible
        # insert per employee. Note the effective_to condition now admits NULL: an
        # open-ended current schedule used to match nothing, so those employees were
        # skipped here entirely.
        scheduled_employee_ids = set(
            EmployeeWorkSchedule.objects.filter(
                Q(effective_from__isnull=True) | Q(effective_from__lte=attendance_date),
                Q(effective_to__isnull=True) | Q(effective_to__gte=attendance_date),
                employee__in=active_employees,
                is_current=True,
            ).values_list('employee_id', flat=True)
        )

        already_recorded = set(
            AttendanceRecord.objects.filter(
                employee__in=active_employees, date=attendance_date
            ).values_list('employee_id', flat=True)
        )

        to_create = [
            AttendanceRecord(
                employee=employee,
                date=attendance_date,
                check_in_time=None,
                check_out_time=None,
                status=AttendanceStatus.ABSENT,
                check_in_method='',
                check_out_method='',
                check_in_location='N/A',
                check_out_location='N/A',
                workhours=0,
                overtime_hours=0,
                is_regularized=False,
                notes='Auto-marked absent - No punch records found',
            )
            for employee in active_employees
            if employee.pk in scheduled_employee_ids and employee.pk not in already_recorded
        ]

        with transaction.atomic():
            if to_create:
                AttendanceRecord.objects.bulk_create(to_create, batch_size=500, ignore_conflicts=True)
        absent_count = len(to_create)
        if to_create:
            # ignore_conflicts leaves the instances without primary keys: read them back.
            from service_payroll.payroll_sync.tracking import flag_attendance
            flag_attendance(
                AttendanceRecord.objects.filter(
                    employee_id__in=[r.employee_id for r in to_create], date=attendance_date,
                ),
                'CREATED',
            )

        logger.info(f"Marked {absent_count} employees as absent for {date}")
        return {
            'success': True,
            'absent_count': absent_count,
            'date': date,
            'company_id': company_id
        }
        
    except Exception as e:
        logger.error(f"Error marking absent employees: {str(e)}")
        return {'success': False, 'error': str(e)}


@shared_task
def process_all_companies_attendance():
    """
    Process attendance for all companies that have attendance settings.
    This task should be scheduled to run daily.
    """
    try:
        logger.info("Starting daily attendance processing for all companies")
        
        # Get all companies with attendance settings
        companies_with_settings = AttendanceSettings.objects.select_related('company').all()
        
        results = []
        for company_settings in companies_with_settings:
            company = company_settings.company

            # Named company_settings, not settings: the latter shadowed the
            # module-level django.conf.settings import for the rest of this function.
            if 'biometric' in company_settings.tracking_methods:
                result = process_company_attendance.delay(str(company.id))
                results.append({
                    'company_id': str(company.id),
                    'company_name': company.name,
                    'task_id': result.id
                })
                logger.info(f"Queued attendance processing for {company.name}")
            else:
                logger.info(f"Skipping {company.name} - biometric tracking not enabled")
        
        return {
            'success': True,
            'companies_processed': len(results),
            'results': results
        }
        
    except Exception as e:
        logger.error(f"Error in daily attendance processing: {str(e)}")
        return {'success': False, 'error': str(e)}


@shared_task
def check_late_arrivals(company_id: str, date: str = None, workshift_id: str = None):
    """
    Check for late arrivals and update attendance status after grace period.
    Now supports checking for specific workshift.
    """
    try:
        print(f"RUNNING TASK CHECK LATE ARRIVALS - COMPANY ID:{company_id}\n\n")
        logger.info(f"Checking late arrivals for company {company_id}, workshift {workshift_id}")
        
        if not date:
            date = timezone.localdate()
        else:
            date = datetime.strptime(date, '%Y-%m-%d').date()
        
        # Base query for attendance records. .mutable() keeps this off locked periods
        # and off records a human has regularized - a manually entered 'present' day
        # must not be flipped to 'late' by an automated sweep.
        attendance_query = AttendanceRecord.objects.mutable().filter(
            employee__employee_company_id=company_id,
            date=date,
            status=AttendanceStatus.PRESENT  # Only check present employees
        ).select_related('employee')
        
        # If specific workshift is provided, filter by employees with that workshift
        if workshift_id:
            try:
                workshift = WorkShift.objects.get(id=workshift_id)
                # Get employees with this specific workshift
                from employee.models import EmployeeWorkSchedule
                # NULL bounds mean "open ended", not "never applies" - without the
                # isnull branch, employees on an open-ended schedule were excluded
                # from their own shift's late check.
                employees_with_shift = EmployeeWorkSchedule.objects.filter(
                    Q(effective_from__isnull=True) | Q(effective_from__lte=date),
                    Q(effective_to__isnull=True) | Q(effective_to__gte=date),
                    workshift=workshift,
                    is_current=True
                ).values_list('employee_id', flat=True)
                
                attendance_query = attendance_query.filter(
                    employee_id__in=employees_with_shift
                )
                logger.info(f"Filtering for workshift: {workshift.name}")
                
            except WorkShift.DoesNotExist:
                logger.warning(f"Workshift {workshift_id} not found, checking all employees")
        
        attendance_records = list(attendance_query)
        late_count = 0

        # One bulk shift resolution instead of an EmployeeWorkSchedule query per record,
        # and it goes through the shared resolver - so this sweep now agrees with the
        # sync about what "late" means for night and 24-hour shifts, which it did not
        # when it built its own naive `datetime.combine(date, start_time)` window.
        employees = [record.employee for record in attendance_records]
        windows = resolve_windows(employees, [date], company=Company.objects.filter(pk=company_id).first())

        to_update = []
        for record in attendance_records:
            window = windows.get((record.employee_id, date))
            if window is None or window.workshift is None:
                continue
            if window.flexible:
                continue  # a flexible shift has no lateness; the calculator never marks it late
            if workshift_id and str(window.workshift.id) != str(workshift_id):
                continue
            if not record.check_in_time:
                continue

            if late_minutes_for(record.check_in_time, window) <= 0:
                continue

            record.status = AttendanceStatus.LATE
            record.notes = f"{record.notes or ''}\nMarked late - arrived after grace period ({window.workshift.name})".strip()
            to_update.append(record)

        if to_update:
            with transaction.atomic():
                AttendanceRecord.objects.bulk_update(to_update, ['status', 'notes'], batch_size=500)
            late_count = len(to_update)
            from service_payroll.payroll_sync.tracking import flag_attendance
            flag_attendance(to_update)

        logger.info(f"Found {late_count} late arrivals for {date}")
        print("FINISHED RUNNING CHECK LATE ARRIVALS\n\n")

        if late_count:
            # This task silently rewrites status on records nobody is watching, so the
            # sweep needs to leave a trace even though it is not per-record.
            log_system_action(
                action='UPDATE',
                model_name='AttendanceRecord',
                record_id=f'late-check-{company_id}-{date}',
                operation=f'Marked {late_count} record(s) late for {date}',
                actor_label='Late Arrival Check',
                changes={
                    'action': 'LATE_CHECK_SWEEP',
                    'company_id': str(company_id),
                    'workshift_id': str(workshift_id) if workshift_id else None,
                    'date': str(date),
                    'records_marked_late': late_count,
                },
            )
        
        return {
            'success': True,
            'late_count': late_count,
            'date': str(date),
            'company_id': company_id,
            'workshift_id': workshift_id
        }
        
    except Exception as e:
        logger.error(f"Error checking late arrivals: {str(e)}")
        return {'success': False, 'error': str(e)}


@shared_task
def generate_daily_attendance_report(company_id: str, date: str = None):
    """
    Generate daily attendance report for a company.
    """
    try:
        print(f"RUNNING TASK GENERATE DAILY ATTENDANCE REPORT, COMPANY ID-{company_id}\n\n")
        logger.info(f"Generating daily attendance report for company {company_id}")
        
        if not date:
            date = timezone.localdate()
        else:
            date = datetime.strptime(date, '%Y-%m-%d').date()
        
        # Get company
        company = Company.objects.get(id=company_id)
        
        # Import Holiday model
        from business_company.models import Holiday
        
        # Check if the date is a holiday
        is_holiday = Holiday.is_date_off(company, date)
        holiday_info = None
        
        if is_holiday:
            # Try to get holiday details
            holiday = Holiday.objects.filter(
                company_id=company_id
            ).filter(
                Q(date=date) | 
                Q(date__lte=date, end_date__gte=date) |
                Q(is_recurring_monthly=True, date__day=date.day) |
                Q(is_recurring_yearly=True, date__day=date.day, date__month=date.month)
            ).first()
            
            if not holiday:
                # Check weekly holidays
                day_name = date.strftime('%A').lower()
                holiday = Holiday.objects.filter(
                    company_id=company_id,
                    is_recurring_weekly=True,
                    non_working_days__icontains=day_name
                ).first()
            
            if holiday:
                holiday_info = {
                    'name': holiday.name,
                    'type': 'weekly' if holiday.is_recurring_weekly else 
                           'monthly' if holiday.is_recurring_monthly else 
                           'yearly' if holiday.is_recurring_yearly else 'one-time'
                }
        
        # Get attendance statistics
        attendance_records = AttendanceRecord.objects.filter(
            employee__employee_company_id=company_id,
            date=date
        )
        
        total_employees = EmployeeBasicInformation.objects.filter(
            employee_company_id=company_id,
            employee_status='Active'
        ).count()
        
        present_count = attendance_records.filter(status=AttendanceStatus.PRESENT).count()
        absent_count = attendance_records.filter(status=AttendanceStatus.ABSENT).count()
        late_count = attendance_records.filter(status=AttendanceStatus.LATE).count()
        half_day_count = attendance_records.filter(status='half_day').count()
        on_leave_count = attendance_records.filter(status='on_leave').count()
        
        # Department-wise breakdown
        department_stats = {}
        departments = attendance_records.values_list('employee__employee_department__name', flat=True).distinct()
        
        for dept in departments:
            if dept:
                dept_records = attendance_records.filter(employee__employee_department__name=dept)
                department_stats[dept] = {
                    'present': dept_records.filter(status=AttendanceStatus.PRESENT).count(),
                    'absent': dept_records.filter(status=AttendanceStatus.ABSENT).count(),
                    'late': dept_records.filter(status=AttendanceStatus.LATE).count(),
                    'half_day': dept_records.filter(status='half_day').count(),
                    'on_leave': dept_records.filter(status='on_leave').count(),
                    'total': dept_records.count()
                }
        
        report = {
            'success': True,
            'company_name': company.name,
            'date': str(date),
            'is_holiday': is_holiday,
            'holiday_info': holiday_info,
            'summary': {
                'total_employees': total_employees,
                'present': present_count,
                'absent': absent_count,
                'late': late_count,
                'half_day': half_day_count,
                'on_leave': on_leave_count,
                'attendance_rate': round((present_count / total_employees * 100), 2) if total_employees > 0 else 0
            },
            'department_breakdown': department_stats
        }
        
        logger.info(f"Generated attendance report for {company.name}: {report['summary']}")
        print("FINISHED RUNNING GENERATE DAILY REPORT\n\n")
        return report
        
    except Exception as e:
        logger.error(f"Error generating attendance report: {str(e)}")
        return {'success': False, 'error': str(e)}


# Utility function to determine next run time for a company
def get_next_attendance_run_time(company_id: str):
    """
    Calculate the next run time for attendance processing based on company settings.
    Skips holidays when determining the next run time.
    """
    try:
        attendance_settings = AttendanceSettings.objects.get(company_id=company_id)
        company = attendance_settings.company
        
        # Import Holiday model
        from business_company.models import Holiday
        
        # Get current time
        now = timezone.now()
        today = timezone.localdate(now)
        current_weekday = now.strftime('%A').lower()
        
        # Find next working day that is not a holiday
        days_ahead = 0
        max_days_to_check = 365  # Prevent infinite loop
        
        while days_ahead < max_days_to_check:
            check_date = today + timedelta(days=days_ahead)
            weekday = check_date.strftime('%A').lower()
            
            # Check if it's a working day
            if weekday in attendance_settings.working_days:
                # Check if it's not a holiday
                if not Holiday.is_date_off(company, check_date):
                    # Found a valid working day that's not a holiday
                    
                    # Get earliest work shift start time for this company
                    earliest_shift = WorkShift.objects.filter(
                        company=attendance_settings.company
                    ).order_by('start_time').first()
                    
                    if earliest_shift:
                        # Add grace period to start time
                        run_time = timezone.make_aware(datetime.combine(
                            check_date,
                            earliest_shift.start_time
                        )) + timedelta(minutes=earliest_shift.grace_period_minutes)
                        
                        # If the calculated time is in the past, move to next working day
                        if run_time <= now:
                            days_ahead += 1
                            continue
                        
                        logger.info(f"Next attendance run for {company.name}: {run_time} (skipping holidays)")
                        return run_time
                    else:
                        # Default to 9 AM if no shifts found
                        run_time = timezone.make_aware(datetime.combine(check_date, time(9, 0)))
                        if run_time <= now:
                            days_ahead += 1
                            continue
                        return run_time
            
            days_ahead += 1
        
        logger.warning(f"Could not find a valid run time within {max_days_to_check} days for company {company.name}")
        return None
        
    except Exception as e:
        logger.error(f"Error calculating next run time: {str(e)}")
        return None
    
@shared_task
def auto_lock_attendance(company_id: str = None):
    """
    Auto lock attendance for a specific company or all companies.
    """
    try:
        print("running task - AUTO LOCK ATTENDANCE")

        if company_id:
            # Lock for specific company
            locked_count = AttendanceLock.check_and_lock_attendance(company_id=company_id)
            logger.info(f"Auto-lock completed for company {company_id}. Locked attendance for {locked_count} records.")
        else:
            # Lock for all companies (legacy behavior)
            locked_count = AttendanceLock.check_and_lock_attendance()
            logger.info(f"Auto-lock completed for all companies. Locked attendance for {locked_count} companies.")

        
        print("FINISHED RUNNING AUTO LOCK ATTENDANCE")
        return {
            'success': True,
            'locked_companies': locked_count,
            'company_id': company_id,
            'date': timezone.localdate().isoformat()
        }
        
    except Exception as e:
        logger.error(f"Error in auto-lock task: {str(e)}")
        return {
            'success': False,
            'error': str(e),
            'company_id': company_id
        }

@shared_task(soft_time_limit=REALTIME_SOFT_LIMIT, time_limit=REALTIME_HARD_LIMIT)
def check_attendance_ingest_health():
    """
    Notify when ingestion has stopped, instead of letting it stop quietly.

    Beat died at 04:15 one morning and nothing said so; the gap was found a day later by
    a person noticing one employee's punches looked wrong. This closes the loop for the
    failures that happen *while* beat is alive - a company erroring, credentials
    expiring, reconciliation falling behind.

    It cannot close the loop on beat itself dying, because it is scheduled by beat and
    dies with it. That case is covered by the health endpoint in
    ``attendance.ingest_health``, which the web process answers on request. Both exist
    because neither is sufficient alone.
    """
    from .ingest_health import SEVERITY_OK, company_health

    alerted = []
    for company in _companies_with_biotime():
        report = company_health(company)
        if report['severity'] == SEVERITY_OK:
            continue

        cache_key = f"attendance-health-alert-{company.pk}"
        from django.core.cache import cache
        if not cache.add(cache_key, '1', timeout=60 * 60):
            # Already told them within the hour. Repeating every five minutes turns a
            # real alert into noise people learn to dismiss.
            continue

        try:
            notification = notification_service.create_notification(
                title='Attendance ingestion problem',
                description=report['detail'],
                notification_type='warning',
                link=notification_service.generate_link('attendance/record-attendance'),
                company=company,
            )
            for user in _attendance_admins(company):
                notification_service.send_to_user(notification, user)
            alerted.append(str(company.pk))
        except Exception as exc:
            logger.error("Could not send attendance health alert for %s: %s", company.pk, exc)

    return {'success': True, 'alerted': alerted}


def _attendance_admins(company):
    """Users who should hear that attendance ingestion is broken."""
    return HRMUser.objects.filter(
        employee_profile__employee_company=company,
        is_active=True,
    ).filter(Q(is_superuser=True) | Q(is_staff=True))[:20]
