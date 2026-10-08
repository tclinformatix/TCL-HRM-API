"""
Shared attendance statistics.

Every report used to compute its own attendance percentage, and they did not agree.
The employee monthly report divided ``present_days`` alone by working days, while the
PDF and Excel exports of *the same employee and the same month* divided
``present + late + half_day + leave`` — and printed that formula in their own column
label. So an employee who arrived late every day read 0% on screen and ~100% in the
file HR actually sent them.

Neither side counted ``exchanged_leave`` at all, so a day swapped under the company's
leave-exchange policy silently lowered the employee's attendance.

There is one definition here now, and every caller uses it.
"""

from __future__ import annotations

from .models import AttendanceStatus

#: Statuses that mean "this person met their obligation for the day". Leave is
#: included because approved leave is not absence — an employee on sanctioned leave
#: has not failed to attend, and docking them for it is what the exports were
#: already (correctly) avoiding.
CREDITED_STATUSES = (
    AttendanceStatus.PRESENT,
    AttendanceStatus.LATE,
    AttendanceStatus.HALF_DAY,
    AttendanceStatus.ON_LEAVE,
    AttendanceStatus.EXCHANGED_LEAVE,
)

#: Statuses that count as physically at work. Distinct from CREDITED_STATUSES: leave
#: is credited but nobody attended, so headcount-style questions ("how many people are
#: in today") use this one.
ATTENDED_STATUSES = (
    AttendanceStatus.PRESENT,
    AttendanceStatus.LATE,
    AttendanceStatus.HALF_DAY,
)

#: Statuses under which no work was owed, so they do not belong in any denominator.
NON_WORKING_STATUSES = (
    AttendanceStatus.HOLIDAY,
)

#: The label the exports print beside the number, kept here so the formula and its
#: description cannot drift apart.
ATTENDANCE_RATE_LABEL = 'Attendance ((P + L + Half + Leave)/ Working Days) %'

#: The label for the hours average, for the same reason.
AVERAGE_WORK_HOURS_LABEL = 'Average Work Hours (per day worked)'


def credited_days(present=0, late=0, half_day=0, on_leave=0, exchanged_leave=0):
    """Days that count toward the attendance rate's numerator."""
    return (present or 0) + (late or 0) + (half_day or 0) + (on_leave or 0) + (exchanged_leave or 0)


def attendance_rate(present=0, late=0, half_day=0, on_leave=0, exchanged_leave=0,
                    working_days=0):
    """
    Percentage of owed working days the employee met, as a float 0-100.

    Returns ``None`` — not ``0.0`` — when there are no working days in the period.
    A month of nothing but holidays has an *undefined* attendance rate; reporting it
    as 0% reads as "never showed up" and is how a fully-compliant employee ends up
    flagged on a summary sheet.
    """
    if not working_days:
        return None
    numerator = credited_days(present, late, half_day, on_leave, exchanged_leave)
    # Days worked on a weekend or holiday are credited but not owed, so the numerator
    # can pass the denominator; the rate is a share of owed days and stops at 100.
    return min(100.0, numerator / working_days * 100)


def format_rate(rate, decimals=1):
    """Render a rate from :func:`attendance_rate` for display. ``None`` reads as N/A."""
    if rate is None:
        return 'N/A'
    return f"{rate:.{decimals}f}%"


def rate_or_zero(rate):
    """
    A rate for callers whose output format cannot carry ``None`` (a numeric Excel
    cell, an arithmetic mean across employees). Prefer ``format_rate`` anywhere the
    distinction between "0%" and "no working days" is visible to a reader.
    """
    return 0.0 if rate is None else rate


def worked_a_day(status):
    """
    Whether this status means the employee was at work and put hours in.

    ``ATTENDED_STATUSES``, phrased as a question, so the hours average and the
    headcount question share one answer. A half day counts: half a day is worked,
    and its hours are real hours.
    """
    return status in ATTENDED_STATUSES


def worked_hours(rows):
    """
    Total hours recorded on the days that were actually WORKED.

    The companion to :func:`average_work_hours`, and the reason it exists: a
    report showing "41 total hours, 3 days worked, 8.33 average" invites the
    reader to divide 41 by 3, get 13.7, and conclude one of the three is wrong.
    This is the numerator the average really used, so the pair reconciles and
    the difference from the all-rows total stays visible as its own figure.
    """
    return sum(
        float(value) for status, value in rows
        if worked_a_day(status) and value is not None
    )


def average_work_hours(rows):
    """
    Mean hours over the days that were ACTUALLY WORKED.

    ``rows`` is an iterable of ``(status, hours)``.

    The denominator is the thing that was wrong everywhere. Every caller used to
    divide total hours by *every* row in the range, and a holiday, an approved
    leave and an absence all arrive from the sync as a row carrying ``0``
    hours -- so an employee who worked eight hours on each of their twenty
    working days, in a month holding eight weekend rows and two holidays,
    averaged ``160 / 30 = 5.3`` and read as chronically short-houred. The days
    nobody was expected to work do not belong in an average of how long the
    working days were.

    Returns ``None``, never ``0.0``, when no day in the range was worked: a
    fortnight of approved leave has no average working day, and 0.0h reads as
    "turned up and did nothing".
    """
    hours = [
        float(value) for status, value in rows
        if worked_a_day(status) and value is not None
    ]
    if not hours:
        return None
    return sum(hours) / len(hours)
