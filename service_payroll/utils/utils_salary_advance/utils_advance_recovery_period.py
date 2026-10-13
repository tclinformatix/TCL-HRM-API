"""
Which pay periods a salary advance's recovery may start in.

Payroll runs are cut per location, so one pay period can be paid for one group of
employees while another group's run for the same period is still a draft. The cutoff
used to be company-wide — the latest approved/paid run anywhere in the company — so a
paid run at one site closed the period for every employee, including those whose own
payroll for it had not been processed. The cutoff is now the employee's own: a period
is closed to a new advance only once a posted run *that includes this employee* covers it.

The dropdown (``MetadataBuilder.add_pay_period``) and the API check
(``SalaryAdvanceSerializer.validate_recovery_start_period``) both read this module, so
what the form offers is exactly what the server accepts.
"""

from django.db.models import Q
from django.utils import timezone

from ...models import PayPeriod, PayrollRun
from ..utils_payroll.payroll_location import payroll_location
from ...reports.base.recovery import (
    RECOVERY_PENDING_RUN_STATUSES, RECOVERY_POSTED_RUN_STATUSES, SETTLED_PERIOD_STATUSES,
)


def employee_recovery_cutoff(employee):
    """End date of the latest period whose payroll is posted for ``employee``, or ``None``."""
    return (
        PayrollRun.objects
        .filter(employees=employee, status__in=RECOVERY_POSTED_RUN_STATUSES)
        .order_by('-pay_period__end_date')
        .values_list('pay_period__end_date', flat=True)
        .first()
    )


def company_recovery_cutoff(company_id):
    """End date of the latest period with a posted run anywhere in the company, or ``None``.

    Only for when no employee is known yet (the form before one is picked); it is stricter
    than any single employee's cutoff, so it never offers a period the employee lacks.
    """
    return (
        PayrollRun.objects
        .filter(company_id=company_id, status__in=RECOVERY_POSTED_RUN_STATUSES)
        .order_by('-pay_period__end_date')
        .values_list('pay_period__end_date', flat=True)
        .first()
    )


def payroll_frontier(employee):
    """End date of the latest period payroll has started on for ``employee``'s site, or ``None``.

    Any non-cancelled run counts, posted or not, since a draft already decides who is in
    that month. Runs are per location, so the employee's payroll location is used; with no
    location, or a site that has never had a run, the company's latest run stands in.
    """
    runs = (
        PayrollRun.objects
        .filter(company_id=employee.employee_company_id)
        .exclude(status='CANCELLED')
        .order_by('-pay_period__end_date')
        .values_list('pay_period__end_date', flat=True)
    )
    location = payroll_location(employee)
    if location is not None:
        frontier = runs.filter(location=location).first()
        if frontier:
            return frontier
    return runs.first()


def recovery_period_filter(employee, today=None):
    """``Q`` on PayPeriod selecting the periods ``employee``'s advance recovery may start in.

    * not settled (CLOSED/FINALIZED);
    * starts after the employee's own cutoff (see :func:`employee_recovery_cutoff`);
    * not already in the past for them. An ended period still counts when the employee is
      in a run for it that has not been posted yet, or when payroll has not reached it at
      their site (see :func:`payroll_frontier`) — e.g. September in October while August
      is still being processed; its run will take the first installment. An ended month
      that was run at their site without them (left out, on leave) is not offered: no run
      would ever take the first installment.
    """
    today = today or timezone.localdate()
    pending_periods = (
        PayrollRun.objects
        .filter(employees=employee, status__in=RECOVERY_PENDING_RUN_STATUSES)
        .values('pay_period')
    )
    not_past = Q(end_date__gte=today) | Q(pk__in=pending_periods)
    frontier = payroll_frontier(employee)
    if frontier:
        not_past |= Q(start_date__gt=frontier)
    condition = ~Q(status__in=SETTLED_PERIOD_STATUSES) & not_past
    cutoff = employee_recovery_cutoff(employee)
    if cutoff:
        condition &= Q(start_date__gt=cutoff)
    return condition


def is_valid_recovery_start(period, employee, today=None):
    return PayPeriod.objects.filter(
        recovery_period_filter(employee, today), pk=period.pk,
    ).exists()
