"""
The analytics behind the Attendance Records page.

Deliberately a separate endpoint from ``list-attendance-records`` rather than a bigger
``summary`` block on it, for one reason: **the KPI numbers must not move when the user
filters the table**. The page's stat cards double as status filters, and when the
summary was computed from the same post-filter queryset as the list, clicking "Late"
zeroed every other card and rewrote "Total" to the late count. The cards destroyed the
numbers they exist to show.

So this endpoint takes every filter the list takes *except* ``status``.

Everything here is aggregate SQL. It runs on every page load, and the shape it
replaces did seven `COUNT(*)` round-trips for the status split alone and then built
its department chart in the browser out of whichever twenty rows were on the current
page - presenting one page of a paginated list as a company-wide breakdown.
"""

from __future__ import annotations
from system_manager.utils.private_user_data import PrivateUserData

import datetime as dt
from decimal import Decimal

from django.core.exceptions import ValidationError
from django.db.models import Avg, Count, Q, Sum
from django.db.models.functions import Coalesce
from django.utils import timezone

from business_company.models import Company, CompanyLocation
from ...attendance_queries import (
    attendance_scope,
    count_by_status,
    parse_date,
    resolve_holiday,
)
from ...ingest_coverage import MERGE_TOLERANCE, is_covered
from ...metrics import ATTENDED_STATUSES, NON_WORKING_STATUSES
from ...models import (
    AttendanceRecord,
    AttendanceSettings,
    AttendanceStatus,
    BiotimeFetchWindow,
)
from ...shift_resolver import company_tz, make_aware_in

#: How many days of history the trend line carries by default, and the ceiling a
#: caller may ask for. The cap is not politeness - the trend is one grouped query
#: over a date range, and an uncapped `trend_days` lets a URL parameter ask for the
#: whole table.
DEFAULT_TREND_DAYS = 30
MAX_TREND_DAYS = 90

#: An attended day below this fraction of the standard working day is flagged as
#: short. Deliberately generous: the point is to surface days that look like a
#: missed punch or a half-shift, not to police ten-minute shortfalls.
SHORT_DAY_FRACTION = 0.75

#: How many people the "needs attention" lists name. Long enough to act on, short
#: enough to read.
WORST_LIST_SIZE = 5


def _pct(numerator, denominator):
    """A percentage, or ``None`` when the denominator is empty.

    ``None`` rather than ``0`` throughout: a day with nobody scheduled has no
    attendance rate, and rendering that as 0% reads as a total no-show.
    """
    if not denominator:
        return None
    return round(numerator / denominator * 100, 1)


def _float(value):
    return round(float(value or 0), 2)


class AttendanceAnalyticsUtil:
    """Day-level attendance analytics for one company, plus a short trend."""

    def __init__(self, request):
        self.request = request

    # -- request parsing ---------------------------------------------------

    def _params(self):
        params = self.request.query_params
        company_id = params.get('company_id')
        if not company_id:
            raise ValidationError("Company ID is required")

        PrivateUserData.can_action(
            self.request, company_id, params.get('location_id') or None
        )

        trend_days = params.get('trend_days') or DEFAULT_TREND_DAYS
        try:
            trend_days = int(trend_days)
        except (TypeError, ValueError):
            raise ValidationError("trend_days must be a whole number")
        trend_days = max(1, min(trend_days, MAX_TREND_DAYS))

        return {
            'company_id': company_id,
            'date': parse_date(params.get('date')),
            'location_id': params.get('location_id') or None,
            'department_id': params.get('department_id') or None,
            'employee_status': params.get('employee_status') or None,
            'search': params.get('search') or None,
            'trend_days': trend_days,
        }

    # -- public ------------------------------------------------------------

    def analytics(self):
        opts = self._params()
        day = opts['date']

        scope = attendance_scope(
            company_id=opts['company_id'],
            location_id=opts['location_id'],
            department_id=opts['department_id'],
            employee_status=opts['employee_status'],
            search=opts['search'],
        )
        today = scope.filter(date=day)

        counts = count_by_status(today)
        headcount = self._headcount(counts)

        company = Company.objects.filter(id=opts['company_id']).first()
        if company is None:
            raise ValidationError("Company not found")
        location = (
            CompanyLocation.objects.filter(id=opts['location_id']).first()
            if opts['location_id'] else None
        )

        return {
            'day': {
                'date': day.strftime('%Y-%m-%d'),
                'weekday': day.strftime('%A'),
                'is_locked': today.filter(is_locked=True).exists(),
                **resolve_holiday(company, day, location),
            },
            'headcount': headcount,
            'rates': self._rates(headcount),
            'status_breakdown': self._status_breakdown(counts),
            'punctuality': self._punctuality(today),
            'hours': self._hours(today, company),
            'coverage': self._coverage(today, company, day),
            'department_breakdown': self._grouped(
                today, 'employee__employee_department__id', 'employee__employee_department__name',
            ),
            'location_breakdown': self._grouped(
                today, 'employee__employee_working_location__id',
                'employee__employee_working_location__name',
            ),
            'trend': self._trend(scope, day, opts['trend_days']),
        }

    # -- sections ----------------------------------------------------------

    def _headcount(self, counts):
        """
        The denominators everything else divides by.

        ``scheduled`` excludes holiday, leave and exchanged-leave rows, because those
        people did not owe a day. The old "present rate" divided by *every* row, so
        the number fell on public holidays purely because more people were off.
        """
        per_status = {
            status.value: counts.get(status.value, 0) for status in AttendanceStatus
        }
        total = sum(per_status.values())
        attended = sum(per_status[s.value] for s in ATTENDED_STATUSES)
        excused = (
            per_status[AttendanceStatus.ON_LEAVE]
            + per_status[AttendanceStatus.EXCHANGED_LEAVE]
            + sum(per_status[s.value] for s in NON_WORKING_STATUSES)
        )
        return {
            'total': total,
            'scheduled': total - excused,
            'attended': attended,
            **per_status,
        }

    def _rates(self, headcount):
        scheduled = headcount['scheduled']
        attended = headcount['attended']
        return {
            'attendance_rate': _pct(attended, scheduled),
            'absence_rate': _pct(headcount[AttendanceStatus.ABSENT], scheduled),
            # Of the people who turned up, how many were on time.
            'punctuality_rate': _pct(attended - headcount[AttendanceStatus.LATE], attended),
            'half_day_rate': _pct(headcount[AttendanceStatus.HALF_DAY], scheduled),
        }

    def _status_breakdown(self, counts):
        labels = dict(AttendanceStatus.choices)
        return [
            {'status': status.value, 'label': labels[status.value],
             'count': counts.get(status.value, 0)}
            for status in AttendanceStatus
            if counts.get(status.value, 0)
        ]

    def _punctuality(self, today):
        late = today.filter(status=AttendanceStatus.LATE)
        totals = late.aggregate(
            total_late_minutes=Coalesce(Sum('late_minutes'), 0),
            avg_late_minutes=Avg('late_minutes'),
            late_count=Count('id'),
        )
        worst = (
            late.select_related('employee')
            .order_by('-late_minutes')[:WORST_LIST_SIZE]
        )
        return {
            'late_count': totals['late_count'],
            'total_late_minutes': totals['total_late_minutes'] or 0,
            'avg_late_minutes': _float(totals['avg_late_minutes']),
            'worst_late': [
                {
                    # Both identifiers: `employee_id` is the human-facing code the
                    # reports key on, `pk` is what the employee detail route takes.
                    'pk': record.employee.pk,
                    'employee_id': record.employee.employee_id,
                    'name': record.employee.employee_full_name(),
                    'late_minutes': record.late_minutes or 0,
                }
                for record in worst
            ],
        }

    def _hours(self, today, company):
        settings = AttendanceSettings.objects.filter(company=company).first()
        standard = float(settings.standard_work_hours) if settings else 8.0

        attended = today.filter(status__in=[s.value for s in ATTENDED_STATUSES])
        # `workhours` and `overtime_hours` are DecimalFields, so the Coalesce default
        # has to be a Decimal - a float there raises "Expression contains mixed types".
        totals = attended.aggregate(
            total_workhours=Coalesce(Sum('workhours'), Decimal('0')),
            avg_workhours=Avg('workhours'),
            total_overtime_hours=Coalesce(Sum('overtime_hours'), Decimal('0')),
            overtime_employee_count=Count('id', filter=Q(overtime_hours__gt=0)),
            short_day_count=Count(
                'id', filter=Q(workhours__lt=standard * SHORT_DAY_FRACTION),
            ),
        )
        # A count alone is not actionable - "184 short days" tells nobody which 184.
        # Name the worst of them so the panel can link straight to those people.
        short_threshold = standard * SHORT_DAY_FRACTION
        shortest = (
            attended.filter(workhours__lt=short_threshold)
            .select_related('employee')
            .order_by('workhours')[:WORST_LIST_SIZE]
        )

        return {
            'standard_work_hours': standard,
            'short_day_threshold': round(short_threshold, 2),
            'total_workhours': _float(totals['total_workhours']),
            'avg_workhours': _float(totals['avg_workhours']),
            'total_overtime_hours': _float(totals['total_overtime_hours']),
            'overtime_employee_count': totals['overtime_employee_count'],
            'short_day_count': totals['short_day_count'],
            'shortest_days': [
                {
                    'pk': record.employee.pk,
                    'employee_id': record.employee.employee_id,
                    'name': record.employee.employee_full_name(),
                    'workhours': _float(record.workhours),
                }
                for record in shortest
            ],
        }

    def _coverage(self, today, company, day):
        """
        How much of this day can actually be trusted.

        These are the rows a human should look at before treating the day as final:
        somebody who never punched out, a record computed from punches we may not have
        fetched, a figure that was typed rather than measured.
        """
        counts = today.aggregate(
            missing_checkout=Count(
                'id', filter=Q(check_in_time__isnull=False, check_out_time__isnull=True),
            ),
            provisional=Count(
                'id', filter=Q(data_confidence=AttendanceRecord.CONFIDENCE_PROVISIONAL),
            ),
            unverified=Count(
                'id', filter=Q(data_confidence=AttendanceRecord.CONFIDENCE_UNVERIFIED),
            ),
            manual_entries=Count('id', filter=Q(check_in_method='manual')),
            regularized=Count('id', filter=Q(is_regularized=True)),
            locked=Count('id', filter=Q(is_locked=True)),
        )
        counts.update(self._verifiability(company, day))
        return counts

    def _verifiability(self, company, day):
        """
        Whether the *unverified* rows on this day could still be settled, and how.

        ``unverified`` is not a per-record defect anybody can fix by hand - it is the
        stamp migration 0059 put on every row that existed before ingest coverage was
        tracked, so it lands on entire historical days at once. A count on its own
        therefore tells the user nothing except that the whole day is old, and offers
        them nothing to do about it.

        These two facts are what turn it into an answer. ``coverage_tracked_from`` is
        the earliest fetch this company ever recorded; ``day_covered`` says whether the
        punches behind this particular day have since been fetched. Together they
        separate "re-run the sync for this day and these become Confirmed" from "this
        day is older than the coverage table and can never be settled retroactively" -
        opposite instructions that the count alone cannot distinguish.
        """
        tracked_from = (
            BiotimeFetchWindow.objects
            .filter(company=company)
            .order_by('window_start')
            .values_list('window_start', flat=True)
            .first()
        )
        if tracked_from is None:
            return {'coverage_tracked_from': None, 'day_covered': False}

        tz = company_tz(company)
        start = make_aware_in(dt.datetime.combine(day, dt.time.min), tz)
        # Only ever ask about time that has already happened, and stop short of the
        # present moment. Coverage necessarily trails "now" by however long it has been
        # since the last fetch, so asking whether the day is covered up to this exact
        # second reports a gap on every day still in progress - the one screen people
        # actually look at. `MERGE_TOLERANCE` is the resolution this table already
        # works at, so it is the right size of slack to allow.
        end = min(start + dt.timedelta(days=1), timezone.now() - MERGE_TOLERANCE)

        return {
            'coverage_tracked_from': timezone.localtime(tracked_from, tz).strftime('%Y-%m-%d'),
            'day_covered': end <= start or is_covered(company, start, end),
        }

    def _grouped(self, today, id_field, name_field):
        """
        A real breakdown, over every row in scope rather than one page of them.

        Ordered by absence *count* first, then by rate. Sorting on rate alone put a
        one-person department with a single absence (100%) above a 44-person one
        missing 19 people (43%), so the "worst departments" chart listed the least
        significant ones. Rate stays the tie-breaker, so among equal counts the
        smaller, harder-hit team still ranks higher.
        """
        attended = [s.value for s in ATTENDED_STATUSES]
        rows = (
            today.order_by()
            .values(id_field, name_field)
            .annotate(
                total=Count('id'),
                attended=Count('id', filter=Q(status__in=attended)),
                absent=Count('id', filter=Q(status=AttendanceStatus.ABSENT)),
                late=Count('id', filter=Q(status=AttendanceStatus.LATE)),
                on_leave=Count('id', filter=Q(status=AttendanceStatus.ON_LEAVE)),
                holiday=Count('id', filter=Q(status=AttendanceStatus.HOLIDAY)),
                exchanged_leave=Count(
                    'id', filter=Q(status=AttendanceStatus.EXCHANGED_LEAVE),
                ),
            )
        )

        breakdown = []
        for row in rows:
            excused = row['on_leave'] + row['holiday'] + row['exchanged_leave']
            scheduled = row['total'] - excused
            breakdown.append({
                'id': row[id_field],
                'name': row[name_field] or 'Not Assigned',
                'total': row['total'],
                'scheduled': scheduled,
                'attended': row['attended'],
                'absent': row['absent'],
                'late': row['late'],
                'on_leave': row['on_leave'],
                'attendance_rate': _pct(row['attended'], scheduled),
                'absence_rate': _pct(row['absent'], scheduled),
            })

        breakdown.sort(key=lambda row: (-row['absent'], -(row['absence_rate'] or 0), row['name']))
        return breakdown

    def _trend(self, scope, day, trend_days):
        """
        The last ``trend_days`` days ending on the selected date, one grouped query.

        Days with no records at all are omitted rather than emitted as zero: a
        company that had not yet been synced for a date did not have a 0% day, it has
        no data for that day, and a zero there reads as a mass absence.
        """
        start = day - dt.timedelta(days=trend_days - 1)
        attended = [s.value for s in ATTENDED_STATUSES]
        rows = (
            scope.filter(date__range=(start, day))
            .order_by()
            .values('date')
            .annotate(
                total=Count('id'),
                attended=Count('id', filter=Q(status__in=attended)),
                absent=Count('id', filter=Q(status=AttendanceStatus.ABSENT)),
                late=Count('id', filter=Q(status=AttendanceStatus.LATE)),
                on_leave=Count('id', filter=Q(status=AttendanceStatus.ON_LEAVE)),
                holiday=Count('id', filter=Q(status=AttendanceStatus.HOLIDAY)),
                exchanged_leave=Count(
                    'id', filter=Q(status=AttendanceStatus.EXCHANGED_LEAVE),
                ),
            )
            .order_by('date')
        )

        trend = []
        for row in rows:
            excused = row['on_leave'] + row['holiday'] + row['exchanged_leave']
            scheduled = row['total'] - excused
            trend.append({
                'date': row['date'].strftime('%Y-%m-%d'),
                'scheduled': scheduled,
                'attended': row['attended'],
                'absent': row['absent'],
                'late': row['late'],
                'attendance_rate': _pct(row['attended'], scheduled),
            })
        return trend
