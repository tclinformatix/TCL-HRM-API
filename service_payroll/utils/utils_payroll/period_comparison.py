"""
One pay period against an earlier one, employee by employee.

Used by the Payroll Records comparison and the Payroll Comparison report, so the list on
screen and its file sort people into the same groups. Everyone paid in either period is in
exactly one group, so the groups add up to the whole change. An employee with records in two
runs of a period counts once, with the runs summed: finalizing refuses such a pair, but a
calculated period can hold one.

A change is always **this period minus the earlier one**.
"""

from django.db.models import Case, CharField, Count, DecimalField, F, Q, Sum, Value, When
from django.db.models.functions import Abs, Coalesce

from ...models import PayPeriod
from .record_browser import DEDUCTIONS_TOTAL, MONTHLY_TOTAL, NET_PAYABLE

THIS_ONLY, EARLIER_ONLY, CHANGED, SAME = 'THIS_ONLY', 'EARLIER_ONLY', 'CHANGED', 'SAME'

GROUP_LABELS = {
    THIS_ONLY: 'Paid this period only',
    EARLIER_ONLY: 'Paid earlier period only',
    CHANGED: 'Pay changed',
    SAME: 'No change',
}

DEPARTED_STATUSES = ('Resigned', 'Terminated', 'Retired', 'Inactive')

_MONEY = DecimalField(max_digits=18, decimal_places=2)
_ZERO = Value(0, output_field=_MONEY)


def previous_period(records, period):
    """The latest period before ``period`` holding one of ``records``. Periods are created a
    year ahead, so the one just before is often empty."""
    return (PayPeriod.objects
            .filter(pk__in=records.values('payroll_run__pay_period'))
            .filter(Q(start_date__lt=period.start_date)
                    | Q(start_date=period.start_date, pk__lt=period.pk))
            .order_by('-start_date', '-pk').first())


def by_employee(records, period, earlier):
    """One row per employee paid in either period, with both sides, the change and the group."""
    side = {'now': Q(payroll_run__pay_period=period), 'then': Q(payroll_run__pay_period=earlier)}
    figures = {'monthly': MONTHLY_TOTAL, 'deductions': DEDUCTIONS_TOTAL, 'net': NET_PAYABLE}
    return (records.order_by()
            .filter(side['now'] | side['then'])
            .values('employee')
            .annotate(
                **{f'records_{name}': Count('pk', filter=q) for name, q in side.items()},
                **{f'{figure}_{name}': Coalesce(
                    Sum(expression, filter=q, output_field=_MONEY), _ZERO)
                   for figure, expression in figures.items() for name, q in side.items()})
            .annotate(change=F('net_now') - F('net_then'))
            .annotate(size=Abs('change'), group=Case(
                When(records_then=0, then=Value(THIS_ONLY)),
                When(records_now=0, then=Value(EARLIER_ONLY)),
                When(change=0, then=Value(SAME)),
                default=Value(CHANGED), output_field=CharField())))


def summary(rows):
    """Both sides' totals, and each group's count and change, over rows of :func:`by_employee`."""
    groups = {key: {'count': 0, 'change': 0} for key in GROUP_LABELS}
    totals = {'employees_now': 0, 'employees_then': 0, 'net_now': 0, 'net_then': 0, 'change': 0}
    for row in rows.values_list('group', 'net_now', 'net_then', 'change'):
        group, now, then, change = row
        groups[group]['count'] += 1
        groups[group]['change'] += change
        totals['employees_now'] += group != EARLIER_ONLY
        totals['employees_then'] += group != THIS_ONLY
        totals['net_now'] += now
        totals['net_then'] += then
        totals['change'] += change
    return {**totals, 'groups': groups}


def movement(employee, group, period, earlier):
    """``JOINED``, ``LEFT`` or ``None``.

    Being paid in one period only is not proof of either: a transfer, a hold or a missed run
    looks the same. The joining date and employment status decide.
    """
    if period.start_date <= earlier.start_date:
        return None
    joined, resigned = employee.employee_joining_date, employee.employee_resigned_date
    if group == THIS_ONLY and joined and earlier.start_date <= joined <= period.end_date:
        return 'JOINED'
    if group == EARLIER_ONLY and (
            employee.employee_status in DEPARTED_STATUSES
            or (resigned and resigned <= period.end_date)):
        return 'LEFT'
    return None
