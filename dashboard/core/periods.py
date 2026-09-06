"""
Date-range arithmetic shared by every analytics provider.

Salvaged from `dashboard/utils/hr_dashboard.py`, where `_get_date_range` and
`_get_period_description` were instance methods on a class that also held ~700
lines of query code. They are pure functions of (date, period) and every
provider needs them, so they live here instead of being inherited.

Two behaviours differ from the originals, both deliberate:

  * `date_range` raises on an unknown period instead of returning `None`. The
    old form returned `None` and the caller then subscripted it, turning a typo
    in a query parameter into a `TypeError` 500 several frames away.
  * `resolve_range` exists at all. Providers take an explicit `date_from` /
    `date_to` pair; the period shorthand is a convenience that resolves into
    one, so downstream code has exactly one shape to handle.
"""
from calendar import monthrange
from datetime import date, timedelta

DAILY = 'daily'
WEEKLY = 'weekly'
MONTHLY = 'monthly'
QUARTERLY = 'quarterly'
YEARLY = 'yearly'

PERIOD_TYPES = (DAILY, WEEKLY, MONTHLY, QUARTERLY, YEARLY)

# Granularity is how a series is bucketed, which is not the same question as
# what range it covers -- a yearly range is normally bucketed by month.
GRANULARITIES = ('day', 'week', 'month', 'quarter', 'year')


def date_range(target_date, period_type=MONTHLY):
    """
    The (start, end) dates of the `period_type` containing `target_date`.

    Both ends are inclusive, matching how every attendance and leave query in
    the codebase already filters (`date__gte` / `date__lte`).
    """
    if period_type == DAILY:
        return target_date, target_date

    if period_type == WEEKLY:
        start = target_date - timedelta(days=target_date.weekday())
        return start, start + timedelta(days=6)

    if period_type == MONTHLY:
        start = target_date.replace(day=1)
        last_day = monthrange(target_date.year, target_date.month)[1]
        return start, target_date.replace(day=last_day)

    if period_type == QUARTERLY:
        first_month = 3 * ((target_date.month - 1) // 3) + 1
        last_month = first_month + 2
        start = date(target_date.year, first_month, 1)
        last_day = monthrange(target_date.year, last_month)[1]
        return start, date(target_date.year, last_month, last_day)

    if period_type == YEARLY:
        return date(target_date.year, 1, 1), date(target_date.year, 12, 31)

    raise ValueError(
        f"Unknown period type: {period_type!r}. Expected one of {PERIOD_TYPES}."
    )


def previous_range(start, end):
    """
    The comparison window immediately before (start, end), of the same length.

    Used for every "vs previous period" delta. Length rather than calendar unit,
    so a 10-day custom range compares against the preceding 10 days -- comparing
    a partial month against a whole one is the classic way to invent a trend.
    """
    span = (end - start).days
    previous_end = start - timedelta(days=1)
    return previous_end - timedelta(days=span), previous_end


def period_description(target_date, period_type=MONTHLY):
    """Human-readable label for the period containing `target_date`."""
    if period_type == DAILY:
        return target_date.strftime('%B %d, %Y')
    if period_type == WEEKLY:
        start, end = date_range(target_date, WEEKLY)
        return f"Week of {start.strftime('%B %d')} - {end.strftime('%B %d, %Y')}"
    if period_type == MONTHLY:
        return target_date.strftime('%B %Y')
    if period_type == QUARTERLY:
        return f"Q{(target_date.month - 1) // 3 + 1} {target_date.year}"
    if period_type == YEARLY:
        return target_date.strftime('%Y')
    raise ValueError(
        f"Unknown period type: {period_type!r}. Expected one of {PERIOD_TYPES}."
    )


def range_description(start, end):
    """Label for an arbitrary range, collapsing to the period name where it matches one."""
    if start == end:
        return start.strftime('%B %d, %Y')
    for period in (MONTHLY, QUARTERLY, YEARLY):
        if (start, end) == date_range(start, period):
            return period_description(start, period)
    if start.year == end.year:
        return f"{start.strftime('%b %d')} - {end.strftime('%b %d, %Y')}"
    return f"{start.strftime('%b %d, %Y')} - {end.strftime('%b %d, %Y')}"


def resolve_range(date_from=None, date_to=None, period_type=None, today=None):
    """
    Collapse the three ways a caller can express a window into one (start, end).

    Precedence: an explicit `date_from` + `date_to` pair wins; then a period
    shorthand around today; then the current month. A half-open pair (only one
    end given) fills the other end from the period containing it, so
    `?date_from=2026-03-05` means "March 5th to the end of March", not "March
    5th to whenever".
    """
    today = today or date.today()

    if date_from and date_to:
        if date_to < date_from:
            date_from, date_to = date_to, date_from
        return date_from, date_to

    period_type = period_type or MONTHLY
    if date_from:
        return date_from, date_range(date_from, period_type)[1]
    if date_to:
        return date_range(date_to, period_type)[0], date_to
    return date_range(today, period_type)


def default_granularity(start, end):
    """
    A sensible bucket size for a series over (start, end).

    Chosen by span rather than by the requested period, because a custom range
    has no period. The thresholds keep a series between roughly 7 and 60 points
    -- fewer reads as noise, more is unreadable on a dashboard card.
    """
    days = (end - start).days + 1
    if days <= 31:
        return 'day'
    if days <= 120:
        return 'week'
    if days <= 400:
        return 'month'
    if days <= 1200:
        return 'quarter'
    return 'year'


def iter_buckets(start, end, granularity):
    """
    Yield (bucket_start, bucket_end) covering (start, end), clipped to it.

    Every series provider emits one row per bucket including empty ones -- a
    chart with a missing Tuesday reads as a Tuesday with no absences, which is
    the opposite of the truth when it means no data was collected.
    """
    if granularity not in GRANULARITIES:
        raise ValueError(
            f"Unknown granularity: {granularity!r}. Expected one of {GRANULARITIES}."
        )

    cursor = start
    while cursor <= end:
        if granularity == 'day':
            bucket_end = cursor
        elif granularity == 'week':
            bucket_end = cursor + timedelta(days=6 - cursor.weekday())
        elif granularity == 'month':
            bucket_end = cursor.replace(day=monthrange(cursor.year, cursor.month)[1])
        elif granularity == 'quarter':
            bucket_end = date_range(cursor, QUARTERLY)[1]
        else:
            bucket_end = date(cursor.year, 12, 31)

        yield cursor, min(bucket_end, end)
        cursor = bucket_end + timedelta(days=1)


def bucket_label(bucket_start, granularity):
    """The x-axis label for a bucket produced by `iter_buckets`."""
    if granularity == 'day':
        return bucket_start.strftime('%Y-%m-%d')
    if granularity == 'week':
        return bucket_start.strftime('%G-W%V')
    if granularity == 'month':
        return bucket_start.strftime('%Y-%m')
    if granularity == 'quarter':
        return f"{bucket_start.year}-Q{(bucket_start.month - 1) // 3 + 1}"
    return str(bucket_start.year)
