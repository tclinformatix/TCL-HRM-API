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
    return numerator / working_days * 100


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
