"""
Payroll approval closes the attendance of the period it paid; reversing the run
reopens it, unless another approved run still covers those days.
"""

from attendance.attendance_lock import AttendanceLock

_HELD_STATUSES = ('APPROVED', 'PAID')


def lock_attendance_for_run(payroll_run, locked_by=None):
    period = payroll_run.pay_period
    return AttendanceLock.lock_specific_period(
        payroll_run.company, period.start_date, period.end_date, locked_by
    )


def unlock_attendance_for_run(payroll_run):
    """Reopen the run's period, except for days another approved run still covers."""
    from service_payroll.models import PayrollRun

    period = payroll_run.pay_period
    others = PayrollRun.objects.filter(
        company=payroll_run.company,
        status__in=_HELD_STATUSES,
        pay_period__start_date__lte=period.end_date,
        pay_period__end_date__gte=period.start_date,
    ).exclude(pk=payroll_run.pk).select_related('pay_period')

    # Only the stretch of the period no other approved run covers is reopened.
    free = [(period.start_date, period.end_date)]
    for other in others:
        o_start, o_end = other.pay_period.start_date, other.pay_period.end_date
        remaining = []
        for start, end in free:
            if o_end < start or o_start > end:
                remaining.append((start, end))
                continue
            if start < o_start:
                remaining.append((start, o_start - _ONE_DAY))
            if end > o_end:
                remaining.append((o_end + _ONE_DAY, end))
        free = remaining

    return sum(
        AttendanceLock.unlock_period(payroll_run.company, start, end)
        for start, end in free
    )


import datetime as _dt
_ONE_DAY = _dt.timedelta(days=1)
