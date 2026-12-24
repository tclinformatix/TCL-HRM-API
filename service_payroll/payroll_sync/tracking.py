"""
Turns saves and deletes of payroll inputs into ``PayrollSyncIssue`` rows.

Only runs in CALCULATED or FINALIZED status are tracked. A DRAFT run has no records yet,
and an APPROVED or PAID run cannot be recalculated without a reversal, so a warning there
would be noise the user can do nothing about.

Payroll's own writes must not flag anything: approving a run marks overtime PAID, reversing
one puts advance balances back. Those paths run inside :func:`suppressed`. Bulk writes
(``bulk_create``, ``bulk_update``, ``QuerySet.update``) fire no signals at all, so code that
changes payroll inputs that way calls :func:`flag_objects` itself.
"""

import copy
import logging
import threading
from contextlib import contextmanager
from datetime import timedelta
from functools import wraps

from django.db import transaction
from django.db.models import Q
from django.db.models.signals import post_delete, post_save, pre_delete, pre_save
from django.utils import timezone

from .registry import SOURCES, source_by_key, source_for

logger = logging.getLogger(__name__)

TRACKED_RUN_STATUSES = ('CALCULATED', 'FINALIZED')

_state = threading.local()


# --- context -----------------------------------------------------------------------------

def _suppress_depth():
    return getattr(_state, 'suppress', 0)


@contextmanager
def suppressed():
    """Payroll's own writes: nothing inside this block raises a sync issue."""
    _state.suppress = _suppress_depth() + 1
    try:
        yield
    finally:
        _state.suppress = _suppress_depth() - 1


def suppress_tracking(func):
    """Decorator form of :func:`suppressed` for payroll's calculate/approve/pay methods."""
    @wraps(func)
    def wrapper(*args, **kwargs):
        with suppressed():
            return func(*args, **kwargs)
    return wrapper


def set_current_request(request):
    _state.request = request


def _current_actor():
    """The employee behind the current request, or None (Celery, shell, anonymous)."""
    request = getattr(_state, 'request', None)
    user = getattr(request, 'user', None)
    if not user or not getattr(user, 'is_authenticated', False):
        return None
    from employee.models import EmployeeBasicInformation
    return EmployeeBasicInformation.objects.filter(employee_id=user.username).first()


class CurrentRequestMiddleware:
    """Keeps the request reachable from signal handlers so an issue records who made the
    change. DRF authenticates inside the view and writes the user back onto this same
    Django request, so ``request.user`` is right by the time a save happens."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        set_current_request(request)
        try:
            return self.get_response(request)
        finally:
            set_current_request(None)


# --- flagging ----------------------------------------------------------------------------

def _affected_records(impacts):
    """PayrollRecords in tracked runs reached by ``impacts``, as (record, impact) pairs."""
    from service_payroll.models import PayrollRecord

    found = {}
    for impact in impacts:
        queryset = PayrollRecord.objects.filter(
            employee_id=impact.employee_id,
            payroll_run__status__in=TRACKED_RUN_STATUSES,
        )
        if impact.pay_period_id:
            queryset = queryset.filter(payroll_run__pay_period_id=impact.pay_period_id)
        else:
            if impact.start:
                queryset = queryset.filter(payroll_run__pay_period__end_date__gte=impact.start)
            if impact.end:
                queryset = queryset.filter(payroll_run__pay_period__start_date__lte=impact.end)
        for record in queryset.select_related('payroll_run').only(
            'pk', 'employee_id', 'payroll_run__id', 'payroll_run__pay_period_id',
        ):
            found[record.pk] = record
    return list(found.values())


def _record_issue(source, obj, change_type, impacts, actor):
    from service_payroll.models import PayrollSyncIssue

    records = _affected_records(impacts)
    if not records:
        return 0
    now = timezone.now()
    try:
        summary = (source.describe(obj) or '')[:255]
    except Exception:
        summary = ''
    for record in records:
        issue = PayrollSyncIssue.objects.filter(
            payroll_run_id=record.payroll_run_id,
            employee_id=record.employee_id,
            source=source.key,
            object_id=str(obj.pk),
            resolved_at__isnull=True,
        ).first()
        if issue:
            # A row created and then edited before anyone recalculated is still "created".
            if issue.change_type != PayrollSyncIssue.CHANGE_CREATED or change_type == PayrollSyncIssue.CHANGE_DELETED:
                issue.change_type = change_type
            issue.summary = summary
            issue.last_detected_at = now
            issue.changed_by = actor or issue.changed_by
            # A new change brings a dismissed issue back: it was dismissed for the old one.
            issue.dismissal = ''
            issue.dismissed_at = None
            issue.dismissed_until = None
            issue.dismissed_by = None
            issue.save(update_fields=[
                'change_type', 'summary', 'last_detected_at', 'changed_by',
                'dismissal', 'dismissed_at', 'dismissed_until', 'dismissed_by',
            ])
        else:
            PayrollSyncIssue.objects.create(
                payroll_run_id=record.payroll_run_id,
                employee_id=record.employee_id,
                pay_period_id=record.payroll_run.pay_period_id,
                source=source.key,
                source_label=source.label,
                object_id=str(obj.pk),
                change_type=change_type,
                summary=summary,
                changed_by=actor,
                first_detected_at=now,
                last_detected_at=now,
            )
    return len(records)


def _safe_impacts(source, obj):
    try:
        return list(source.impacts(obj) or [])
    except Exception:
        logger.exception('payroll_sync: could not resolve impacts of %s #%s', source.key, obj.pk)
        return []


def _safe_live(source, obj):
    try:
        return bool(source.is_live(obj))
    except Exception:
        logger.exception('payroll_sync: is_live failed for %s #%s', source.key, obj.pk)
        return False


def _flag(source, obj, change_type, impacts):
    """Never lets bookkeeping break the save that triggered it."""
    if not impacts:
        return
    try:
        with transaction.atomic():
            _record_issue(source, obj, change_type, impacts, _current_actor())
    except Exception:
        logger.exception('payroll_sync: could not record %s of %s #%s', change_type, source.key, obj.pk)


def flag_objects(objects, change_type='UPDATED'):
    """For bulk writes, which fire no signals: flag each object as changed."""
    for obj in objects:
        source = source_for(type(obj))
        if source and _safe_live(source, obj):
            _flag(source, obj, change_type, _safe_impacts(source, obj))


#: The ``AttendanceRecord`` fields payroll prices, besides employee and date. Bulk writers
#: that know which fields they moved pass only rows where one of these did.
ATTENDANCE_PAY_FIELDS = frozenset({'status', 'workhours', 'overtime_hours'})


def flag_attendance(records, change_type='UPDATED'):
    """For the attendance sync and sweeps, which write ``AttendanceRecord`` in bulk.

    Those run every day over every employee, and nearly always touch days no calculated
    run covers. One query answers whether any of these employees has a record in a tracked
    run overlapping these dates; only then is each row flagged. Never raises: attendance
    must be written whatever happens here.
    """
    if _suppress_depth():
        return 0
    records = [r for r in records if getattr(r, 'pk', None) and getattr(r, 'date', None)]
    if not records:
        return 0
    try:
        from service_payroll.models import PayrollRecord

        dates = [r.date for r in records]
        if not PayrollRecord.objects.filter(
            employee_id__in={r.employee_id for r in records},
            payroll_run__status__in=TRACKED_RUN_STATUSES,
            payroll_run__pay_period__start_date__lte=max(dates),
            payroll_run__pay_period__end_date__gte=min(dates),
        ).exists():
            return 0
        flag_objects(records, change_type)
        return len(records)
    except Exception:
        logger.exception('payroll_sync: could not flag %d attendance record(s)', len(records))
        return 0


# --- signal handlers ---------------------------------------------------------------------

def _snapshot(source, instance):
    """A copy of ``instance`` as it is in the database, or None for a new row."""
    if instance.pk is None:
        return None
    names = source.field_names()
    if 'status' not in names and hasattr(instance, 'status'):
        names = tuple(names) + ('status',)
    row = type(instance)._default_manager.filter(pk=instance.pk).values(*names).first()
    if row is None:
        return None
    old = copy.copy(instance)
    old._state = copy.copy(instance._state)
    old._state.fields_cache = {}
    for name, value in row.items():
        setattr(old, name, value)
    return old


def _on_pre_save(sender, instance, raw=False, **kwargs):
    if raw or _suppress_depth():
        return
    source = source_for(sender)
    if source is None:
        return
    try:
        instance._payroll_sync_old = _snapshot(source, instance)
    except Exception:
        logger.exception('payroll_sync: snapshot failed for %s #%s', source.key, instance.pk)
        instance._payroll_sync_old = None


def _on_post_save(sender, instance, created, raw=False, **kwargs):
    if raw or _suppress_depth():
        return
    source = source_for(sender)
    if source is None:
        return
    old = getattr(instance, '_payroll_sync_old', None)
    instance._payroll_sync_old = None
    live_now = _safe_live(source, instance)

    if created or old is None:
        if live_now:
            _flag(source, instance, 'CREATED', _safe_impacts(source, instance))
        return

    live_before = _safe_live(source, old)
    if not live_before and not live_now:
        return
    changed = live_before != live_now or any(
        getattr(old, name, None) != getattr(instance, name, None)
        for name in source.field_names()
    )
    if not changed:
        return
    # Both the old and the new window: moving an allowance's start date affects the
    # periods it left as well as the ones it entered.
    impacts = _safe_impacts(source, instance) + (_safe_impacts(source, old) if live_before else [])
    _flag(source, instance, 'UPDATED', impacts)


def _on_pre_delete(sender, instance, **kwargs):
    # Resolved before the delete, while related rows (a mess sheet's header, an advance's
    # recovery period) still exist to be read.
    if _suppress_depth():
        return
    source = source_for(sender)
    if source is None or not _safe_live(source, instance):
        return
    instance._payroll_sync_delete_impacts = _safe_impacts(source, instance)


def _on_post_delete(sender, instance, **kwargs):
    source = source_for(sender)
    impacts = getattr(instance, '_payroll_sync_delete_impacts', None)
    if source is None or not impacts:
        return
    _flag(source, instance, 'DELETED', impacts)


def connect_signals():
    for model in SOURCES:
        uid = f'payroll_sync_{model._meta.label_lower}'
        pre_save.connect(_on_pre_save, sender=model, dispatch_uid=f'{uid}_pre_save')
        post_save.connect(_on_post_save, sender=model, dispatch_uid=f'{uid}_post_save')
        pre_delete.connect(_on_pre_delete, sender=model, dispatch_uid=f'{uid}_pre_delete')
        post_delete.connect(_on_post_delete, sender=model, dispatch_uid=f'{uid}_post_delete')


# --- resolving ---------------------------------------------------------------------------

def pending_issue_ids(issues):
    """Ids of ``issues`` that a recalculation cannot resolve: their source says the change
    is still not something payroll reads (see ``PayrollSource.pending``). An object that no
    longer exists is not pending — its deletion is what payroll has to catch up with."""
    by_source = {}
    for issue in issues:
        by_source.setdefault(issue.source, []).append(issue)

    pending = set()
    for key, group in by_source.items():
        source = source_by_key(key)
        if source is None or source.pending is None:
            continue
        objects = source.model._default_manager.filter(pk__in={i.object_id for i in group})
        still_pending = set()
        for obj in objects:
            try:
                if source.pending(obj):
                    still_pending.add(str(obj.pk))
            except Exception:
                logger.exception('payroll_sync: pending check failed for %s #%s', key, obj.pk)
        pending |= {i.pk for i in group if i.object_id in still_pending}
    return pending


def resolve_issues(payroll_run, employees=None):
    """Close open issues once the run (or these employees in it) has been recalculated.

    ``employees`` is an iterable of EmployeeBasicInformation instances or pks; None means
    the whole run. Issues whose source is still pending stay open: recalculating did not
    bring them into the payroll.
    """
    from service_payroll.models import PayrollSyncIssue

    queryset = PayrollSyncIssue.objects.filter(payroll_run=payroll_run, resolved_at__isnull=True)
    if employees is not None:
        pks = [getattr(e, 'pk', e) for e in employees]
        queryset = queryset.filter(employee_id__in=pks)
    keep = pending_issue_ids(list(queryset.only('pk', 'source', 'object_id')))
    return queryset.exclude(pk__in=keep).update(resolved_at=timezone.now())


def open_issues(payroll_run=None, employee=None, pay_period=None):
    """Open issues visible to the user: on runs still CALCULATED or FINALIZED."""
    from service_payroll.models import PayrollSyncIssue

    queryset = PayrollSyncIssue.objects.filter(
        resolved_at__isnull=True,
        payroll_run__status__in=TRACKED_RUN_STATUSES,
    )
    if payroll_run is not None:
        queryset = queryset.filter(payroll_run=payroll_run)
    if employee is not None:
        queryset = queryset.filter(employee=employee)
    if pay_period is not None:
        queryset = queryset.filter(Q(pay_period=pay_period))
    return queryset


# --- dismissing --------------------------------------------------------------------------

SNOOZE_HOURS = 24


def visible_issues(queryset, now=None):
    """``queryset`` without dismissed issues and issues still snoozed."""
    from service_payroll.models import PayrollSyncIssue

    now = now or timezone.now()
    return queryset.exclude(dismissal=PayrollSyncIssue.DISMISS_PERMANENT).exclude(
        dismissal=PayrollSyncIssue.DISMISS_SNOOZED, dismissed_until__gt=now,
    )


def dismiss_issue(issue, mode, actor=None):
    """Hide an open issue: ``mode`` is SNOOZED (for ``SNOOZE_HOURS``) or DISMISSED (until
    the object changes again). The next change to the object clears either."""
    from service_payroll.models import PayrollSyncIssue

    if mode not in (PayrollSyncIssue.DISMISS_SNOOZED, PayrollSyncIssue.DISMISS_PERMANENT):
        raise ValueError(f'Unknown dismissal: {mode}')
    now = timezone.now()
    issue.dismissal = mode
    issue.dismissed_at = now
    issue.dismissed_until = now + timedelta(hours=SNOOZE_HOURS) if mode == PayrollSyncIssue.DISMISS_SNOOZED else None
    issue.dismissed_by = actor
    issue.save(update_fields=['dismissal', 'dismissed_at', 'dismissed_until', 'dismissed_by'])
    return issue
