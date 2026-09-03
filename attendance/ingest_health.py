"""
Whether attendance ingestion is actually working, answered on demand.

Celery beat died at 04:15 one morning and nothing said so. Ingestion stopped, the poller
stopped, and the gap was found a day later by a person noticing that one employee's
punches looked wrong. Every stored health field looked fine throughout, because nothing
was writing to them - a stopped process does not report that it stopped.

That is the trap this module is shaped around: **a monitor scheduled by beat cannot
detect beat being dead**, because it dies with it. So the assessment here is a pure
function of what is already in the database, callable from anywhere - and it is wired to
an HTTP endpoint served by the web process, which keeps running when the workers do not.
The scheduled task that also calls it is a convenience for pushing notifications, not the
thing being relied on.
"""

from __future__ import annotations

import datetime as dt

from django.utils import timezone

from .models import BiotimePunch, BiotimeSyncState

#: A poll runs every 60s. Past this, something is wrong rather than merely slow - a
#: worker restart or a slow crawl can plausibly cost a few minutes.
POLL_STALE_AFTER = dt.timedelta(minutes=15)

#: The reconcile runs every 15 minutes and is what makes late uploads land at all.
RECONCILE_STALE_AFTER = dt.timedelta(hours=2)

#: Enough consecutive failures that it is not a blip.
FAILURE_THRESHOLD = 3

SEVERITY_OK = 'ok'
SEVERITY_WARNING = 'warning'
SEVERITY_CRITICAL = 'critical'

_RANK = {SEVERITY_OK: 0, SEVERITY_WARNING: 1, SEVERITY_CRITICAL: 2}


def _age(moment) -> dt.timedelta | None:
    return None if moment is None else timezone.now() - moment


def _humanise(delta: dt.timedelta | None) -> str:
    if delta is None:
        return 'never'
    seconds = int(delta.total_seconds())
    if seconds < 90:
        return f"{seconds}s ago"
    if seconds < 5400:
        return f"{seconds // 60}m ago"
    if seconds < 172800:
        return f"{seconds // 3600}h ago"
    return f"{seconds // 86400}d ago"


def company_health(company) -> dict:
    """Ingestion health for one company, from stored state only - no network, no beat."""
    from .tasks import _companies_with_biotime

    configured = _companies_with_biotime().filter(pk=company.pk).exists()
    if not configured:
        return {
            'company_id': str(company.pk),
            'company_name': company.name,
            'severity': SEVERITY_OK,
            'configured': False,
            'issues': [],
            'detail': 'No biometric devices are set up for this company.',
        }

    state = BiotimeSyncState.objects.filter(company=company).first()
    issues: list[dict] = []

    if state is None:
        issues.append({
            'code': 'never_polled',
            'severity': SEVERITY_CRITICAL,
            'message': ('Attendance has never been collected from the biometric devices for '
                        'this company. Please contact your system administrator.'),
            # Kept separate from `message` so the person who can act on it gets the
            # specifics without the message itself reading as a runbook to everyone else.
            'admin_hint': ('Schedules are not registered: run register_attendance_schedules '
                           'and confirm celery beat is running.'),
        })
        return _summarise(company, state, issues)

    if not state.enabled:
        return {
            'company_id': str(company.pk),
            'company_name': company.name,
            'severity': SEVERITY_OK,
            'configured': True,
            'enabled': False,
            'issues': [],
            'detail': 'Automatic attendance collection is switched off for this company.',
        }

    poll_age = _age(state.last_poll_at)
    if poll_age is None or poll_age > POLL_STALE_AFTER:
        issues.append({
            'code': 'poll_stale',
            'severity': SEVERITY_CRITICAL,
            'message': (f"New punches have not been collected since {_humanise(poll_age)}. "
                        f"Attendance shown may be out of date. Please contact your system "
                        f"administrator."),
            'admin_hint': ('The 60-second poll is not running: check celery beat and the '
                           'attendance worker.'),
        })

    reconcile_age = _age(state.last_reconcile_at)
    if reconcile_age is None or reconcile_age > RECONCILE_STALE_AFTER:
        issues.append({
            'code': 'reconcile_stale',
            'severity': SEVERITY_WARNING,
            'message': (f"Late-arriving punches have not been checked for since "
                        f"{_humanise(reconcile_age)}, so some recent days may be missing "
                        f"check-ins. Please contact your system administrator."),
            'admin_hint': ('The 15-minute reconcile is not running. Devices upload punches up '
                           'to ~13 hours late and this is what catches them.'),
        })

    if state.consecutive_failures >= FAILURE_THRESHOLD:
        issues.append({
            'code': 'repeated_failures',
            'severity': SEVERITY_CRITICAL,
            'message': ('Attendance could not be collected from the biometric devices. '
                        'Please contact your system administrator.'),
            'admin_hint': (f"{state.consecutive_failures} consecutive failures. Last error: "
                           f"{(state.last_error or 'unknown')[:200]}"),
        })

    return _summarise(company, state, issues)


def _summarise(company, state, issues) -> dict:
    severity = SEVERITY_OK
    for issue in issues:
        if _RANK[issue['severity']] > _RANK[severity]:
            severity = issue['severity']

    return {
        'company_id': str(company.pk),
        'company_name': company.name,
        'configured': True,
        'enabled': bool(state.enabled) if state else False,
        'severity': severity,
        'issues': issues,
        'last_poll_at': state.last_poll_at if state else None,
        'last_poll_age': _humanise(_age(state.last_poll_at)) if state else 'never',
        'last_reconcile_at': state.last_reconcile_at if state else None,
        'last_reconcile_age': _humanise(_age(state.last_reconcile_at)) if state else 'never',
        'consecutive_failures': state.consecutive_failures if state else 0,
        'punches_today': _punches_today(company),
        'detail': issues[0]['message'] if issues else 'Attendance is being collected normally.',
    }


def _punches_today(company) -> int:
    today = timezone.localtime(timezone.now()).date()
    return BiotimePunch.objects.filter(company=company, punch_time__date=today).count()


def health_for_companies(companies) -> dict:
    """Roll several companies' health into one payload for an API response or a banner."""
    reports = [company_health(company) for company in companies]
    severity = SEVERITY_OK
    for report in reports:
        if _RANK[report['severity']] > _RANK[severity]:
            severity = report['severity']

    return {
        'severity': severity,
        'healthy': severity == SEVERITY_OK,
        'checked_at': timezone.now(),
        'companies': reports,
    }
