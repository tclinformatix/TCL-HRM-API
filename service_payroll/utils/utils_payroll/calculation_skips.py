"""Employees a payroll run's calculation skipped, kept so the run page can keep showing them.

The calculate response used to be the only place a skip was reported, so reloading the page
or pressing Dismiss lost it for good. Each whole-run calculate rewrites the run's rows here;
users snooze or dismiss them until the next calculation.
"""
from datetime import timedelta

from django.utils import timezone

SNOOZE_HOURS = 24


def skip_message(employee, reason):
    """How one skip reads on screen: ``Skipped employee Jane Doe (TCL1): <reason>``."""
    return f"Skipped employee {employee.employee_full_name()} ({employee.employee_id}): {reason}"


def sync_calculation_skips(payroll_run, skips):
    """Make ``payroll_run``'s stored skips exactly ``skips`` — ``[(employee, reason), ...]``.

    A new calculation is a new result, so every snooze and dismissal is cleared and each skip
    shows again; an employee no longer skipped is removed.
    """
    from service_payroll.models import PayrollRunCalculationSkip

    reasons = {}
    for employee, reason in skips:
        reasons.setdefault(employee.pk, (employee, str(reason)[:500]))

    existing = {
        skip.employee_id: skip
        for skip in PayrollRunCalculationSkip.objects.filter(payroll_run=payroll_run)
    }
    PayrollRunCalculationSkip.objects.filter(payroll_run=payroll_run).exclude(
        employee_id__in=reasons.keys(),
    ).delete()

    for employee_pk, (employee, reason) in reasons.items():
        skip = existing.get(employee_pk)
        if skip is None:
            PayrollRunCalculationSkip.objects.create(
                payroll_run=payroll_run, employee=employee, reason=reason,
            )
        else:
            skip.reason = reason
            _clear_dismissal(skip)
            skip.save()


def clear_calculation_skips(payroll_run, employee_pks):
    """Drop the stored skips of these employees — they were just calculated successfully."""
    from service_payroll.models import PayrollRunCalculationSkip

    PayrollRunCalculationSkip.objects.filter(
        payroll_run=payroll_run, employee_id__in=list(employee_pks),
    ).delete()


def visible_skips(queryset, now=None):
    """``queryset`` without dismissed skips and skips still snoozed."""
    from service_payroll.models import PayrollRunCalculationSkip

    now = now or timezone.now()
    return queryset.exclude(dismissal=PayrollRunCalculationSkip.DISMISS_PERMANENT).exclude(
        dismissal=PayrollRunCalculationSkip.DISMISS_SNOOZED, dismissed_until__gt=now,
    )


def dismiss_skip(skip, mode, actor=None):
    """Hide ``skip``: ``SNOOZED`` for :data:`SNOOZE_HOURS`, or ``DISMISSED`` until the next calculation."""
    from service_payroll.models import PayrollRunCalculationSkip

    if mode not in (PayrollRunCalculationSkip.DISMISS_SNOOZED, PayrollRunCalculationSkip.DISMISS_PERMANENT):
        raise ValueError(f'Unknown dismissal: {mode}')
    now = timezone.now()
    skip.dismissal = mode
    skip.dismissed_at = now
    skip.dismissed_until = (
        now + timedelta(hours=SNOOZE_HOURS)
        if mode == PayrollRunCalculationSkip.DISMISS_SNOOZED else None
    )
    skip.dismissed_by = actor
    skip.save(update_fields=['dismissal', 'dismissed_at', 'dismissed_until', 'dismissed_by'])
    return skip


def _clear_dismissal(skip):
    skip.dismissal = ''
    skip.dismissed_at = None
    skip.dismissed_until = None
    skip.dismissed_by = None
