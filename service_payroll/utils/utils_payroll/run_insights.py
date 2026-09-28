"""
What a payroll run's numbers say, beyond its totals — for the run page's charts.

Two views, each one grouped query:

* **By location** — headcount, net pay and how much of it has been paid, per payroll
  location (salary location, else working location — the rule in ``payroll_location``).
  The biggest sites first; the tail is folded into "Other" so a 20-site run stays readable.
* **Salary bands** — how many people take home how much. A total says what the run costs;
  the spread says who it is paying, and a band that suddenly fills up is the first sign a
  calculation went wrong for a group.
"""

from decimal import Decimal

from django.db.models import Count, F, Q, Sum, Value
from django.db.models.functions import Coalesce

from service_payroll.models import PayrollRecord

#: Upper edges of the take-home bands, in taka; the last band is open-ended.
BAND_EDGES = (15000, 30000, 50000, 80000, 120000)
#: Locations shown by name; the rest are summed into "Other".
TOP_LOCATIONS = 8

ZERO = Decimal('0.00')


def _money(value):
    return str(Decimal(value or 0).quantize(Decimal('0.01')))


def _band_label(low, high):
    def short(amount):
        return f'{amount // 1000}k'
    if low is None:
        return f'< {short(high)}'
    if high is None:
        return f'{short(low)}+'
    return f'{short(low)}–{short(high)}'


def by_location(records):
    rows = (records
            .annotate(location_name=Coalesce(
                'employee__employee_salary_location__name',
                'employee__employee_working_location__name',
                Value('Unassigned')))
            .values('location_name')
            .annotate(headcount=Count('pk'), net=Sum('net_salary'),
                      paid=Sum(Coalesce(F('amount_paid'), Value(ZERO))))
            .order_by('-net', 'location_name'))
    rows = list(rows)
    head, tail = rows[:TOP_LOCATIONS], rows[TOP_LOCATIONS:]
    if tail:
        head.append({
            'location_name': f'Other ({len(tail)})',
            'headcount': sum(r['headcount'] for r in tail),
            'net': sum((r['net'] or ZERO for r in tail), ZERO),
            'paid': sum((r['paid'] or ZERO for r in tail), ZERO),
        })
    return [
        {'name': r['location_name'], 'headcount': r['headcount'],
         'net': _money(r['net']), 'paid': _money(min(r['paid'] or ZERO, r['net'] or ZERO))}
        for r in head
    ]


def salary_bands(records):
    edges = (None, *BAND_EDGES, None)
    bands = list(zip(edges[:-1], edges[1:]))

    def band_q(low, high):
        q = Q()
        if low is not None:
            q &= Q(net_salary__gte=low)
        if high is not None:
            q &= Q(net_salary__lt=high)
        return q

    aggregates = {}
    for index, (low, high) in enumerate(bands):
        aggregates[f'c{index}'] = Count('pk', filter=band_q(low, high))
        aggregates[f's{index}'] = Sum('net_salary', filter=band_q(low, high))
    totals = records.aggregate(**aggregates)
    return [
        {'label': _band_label(low, high), 'headcount': totals[f'c{index}'] or 0,
         'net': _money(totals[f's{index}'])}
        for index, (low, high) in enumerate(bands)
    ]


def run_insights(run):
    """``{by_location, salary_bands}`` for one run; empty lists for a run with no records."""
    records = PayrollRecord.objects.filter(payroll_run=run)
    return {'by_location': by_location(records), 'salary_bands': salary_bands(records)}
