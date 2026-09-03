"""
What we have actually fetched from BioTime, as opposed to what we happen to hold.

An empty punch set has two completely different meanings - "nobody punched" and "we
never asked" - and ``BiotimePunch`` cannot tell them apart. That ambiguity is what let
31 Aug 2026 be recorded as a day where a whole company arrived after lunch: a rolling
48-hour reconcile was the deepest ingest that had ever run, so nothing before 12:38 had
ever been requested, and the engine computed everyone's morning from an empty set with
no way to know it was empty for the wrong reason.

``BiotimeSyncState`` does not answer this. It tracks liveness - last poll, last error,
failure count - and every one of its fields looked healthy throughout. Coverage is a
different question, so it gets its own record: :class:`~attendance.models.BiotimeFetchWindow`
stores the ranges actually requested, and this module turns those rows into answers.

Windows are merged on write. A 60-second poll would otherwise leave 1,440 rows per
company per day; overlapping and adjacent ranges collapse into one, so continuous
polling settles at a handful of rows and the gap query stays trivial.
"""

from __future__ import annotations

import datetime as dt
from typing import Iterable, Optional

from django.db import transaction
from django.utils import timezone

from .models import BiotimeFetchWindow, BiotimePunch

#: Two windows this close together are treated as continuous. The poller runs on a
#: 60-second interval with a two-hour lookback, so consecutive windows overlap heavily
#: in practice; this only matters for the seam between a poll and a backfill.
MERGE_TOLERANCE = dt.timedelta(minutes=5)


def record_fetch(company, window_start: dt.datetime, window_end: dt.datetime, *,
                 punches_returned: int = 0,
                 source: str = BiotimePunch.SOURCE_POLL) -> BiotimeFetchWindow:
    """
    Note that ``[window_start, window_end]`` was fetched, merging into any neighbour.

    Call this only after a fetch has *succeeded*. A window recorded for a request that
    errored would assert coverage the system does not have, which is the one failure
    mode this table exists to prevent.
    """
    if window_end < window_start:
        window_start, window_end = window_end, window_start

    now = timezone.now()

    with transaction.atomic():
        overlapping = list(
            BiotimeFetchWindow.objects
            .select_for_update()
            .filter(
                company=company,
                window_start__lte=window_end + MERGE_TOLERANCE,
                window_end__gte=window_start - MERGE_TOLERANCE,
            )
            .order_by('window_start')
        )

        merged_start = min([window_start] + [w.window_start for w in overlapping])
        merged_end = max([window_end] + [w.window_end for w in overlapping])
        total_punches = punches_returned + sum(w.punches_returned for w in overlapping)

        if overlapping:
            keep, drop = overlapping[0], overlapping[1:]
            if drop:
                BiotimeFetchWindow.objects.filter(pk__in=[w.pk for w in drop]).delete()
            keep.window_start = merged_start
            keep.window_end = merged_end
            keep.fetched_at = now
            keep.punches_returned = total_punches
            keep.source = source
            keep.save(update_fields=['window_start', 'window_end', 'fetched_at',
                                     'punches_returned', 'source', 'updated_at'])
            return keep

        return BiotimeFetchWindow.objects.create(
            company=company,
            window_start=merged_start,
            window_end=merged_end,
            fetched_at=now,
            punches_returned=total_punches,
            source=source,
        )


def covered_windows(company, start: dt.datetime, end: dt.datetime) -> list[tuple]:
    """Merged ``(start, end)`` ranges we have fetched that intersect ``[start, end]``."""
    rows = (
        BiotimeFetchWindow.objects
        .filter(company=company, window_start__lte=end, window_end__gte=start)
        .order_by('window_start')
        .values_list('window_start', 'window_end')
    )

    merged: list[list] = []
    for window_start, window_end in rows:
        if merged and window_start <= merged[-1][1] + MERGE_TOLERANCE:
            merged[-1][1] = max(merged[-1][1], window_end)
        else:
            merged.append([window_start, window_end])
    return [(a, b) for a, b in merged]


def coverage_gaps(company, start: dt.datetime, end: dt.datetime) -> list[tuple]:
    """
    The sub-ranges of ``[start, end]`` we have never fetched.

    An empty list means the range is fully accounted for. Anything else is a stretch of
    time where an absence of punches proves nothing.
    """
    if end <= start:
        return []

    gaps = []
    cursor = start
    for window_start, window_end in covered_windows(company, start, end):
        if window_start > cursor:
            gaps.append((cursor, min(window_start, end)))
        cursor = max(cursor, window_end)
        if cursor >= end:
            break

    if cursor < end:
        gaps.append((cursor, end))

    return [(a, b) for a, b in gaps if b > a]


def is_covered(company, start: dt.datetime, end: dt.datetime) -> bool:
    """True when every moment of ``[start, end]`` has been fetched at least once."""
    return not coverage_gaps(company, start, end)


class CoverageIndex:
    """
    Coverage answers for one recompute batch, from two small queries.

    The engine holds a constant query budget regardless of how many employee-days it is
    rebuilding - a tested invariant - so coverage cannot be looked up per record. This
    loads the merged windows across the whole batch once and answers from memory.

    ``tracking_start`` is deliberately a *company-wide* fact rather than one scoped to
    this batch, because the two questions it separates need opposite answers. A range
    with no windows over it might mean "we never fetched that" - actionable, the record
    should hedge - or it might simply predate the existence of this table, in which case
    hedging every historical record would make the flag meaningless noise. Only the
    earliest window the company has ever recorded can tell those apart.
    """

    def __init__(self, company, start: dt.datetime, end: dt.datetime):
        self.company = company
        self.start = start
        self.end = end
        self._windows = covered_windows(company, start, end) if end > start else []
        self.tracking_start = (
            BiotimeFetchWindow.objects
            .filter(company=company)
            .order_by('window_start')
            .values_list('window_start', flat=True)
            .first()
        )

    def covers(self, start: dt.datetime, end: dt.datetime) -> bool:
        """Whether ``[start, end]`` falls entirely inside what we fetched."""
        if end <= start:
            return True

        cursor = start
        for window_start, window_end in self._windows:
            if window_start > cursor:
                return False
            cursor = max(cursor, window_end)
            if cursor >= end:
                return True
        return cursor >= end

    def predates_tracking(self, start: dt.datetime, end: dt.datetime) -> bool:
        """
        Whether this span is entirely older than the first fetch we ever recorded.

        Such a span is genuinely unknowable - the table did not exist while it passed -
        so its records are marked ``unverified`` rather than flagged as suspect. Flagging
        all of history would drown the flag that matters.

        A span that *straddles* the boundary is a different matter and is not covered by
        this: we hold part of it and can see the part we are missing, which is exactly
        the 31 Aug shape - tracking began at 12:38 and the 07:00-21:00 shift window ran
        either side of it. That is a real, reportable gap, not a blind spot.
        """
        if self.tracking_start is None:
            return True
        return end <= self.tracking_start

    @property
    def has_any_coverage(self) -> bool:
        return self.tracking_start is not None


def backfill_windows_from_punches(company, *, chunk: dt.timedelta = dt.timedelta(days=1)) -> int:
    """
    Seed coverage from punches already on disk, for the ranges we can safely infer.

    Only used once, when this table is introduced: every punch already stored was
    fetched by *something*, so a day that holds punches was at least partially covered.
    It deliberately claims only the span between the first and last punch of each chunk
    rather than the whole chunk, because the edges are exactly what we cannot infer -
    31 Aug held punches from 12:38 onward and claiming the whole day would re-assert the
    very gap this module exists to expose.

    Returns the number of windows written.
    """
    from django.db.models import Max, Min

    bounds = (
        BiotimePunch.objects
        .filter(company=company)
        .aggregate(lo=Min('punch_time'), hi=Max('punch_time'))
    )
    if not bounds['lo']:
        return 0

    written = 0
    cursor = bounds['lo']
    while cursor <= bounds['hi']:
        chunk_end = cursor + chunk
        span = (
            BiotimePunch.objects
            .filter(company=company, punch_time__gte=cursor, punch_time__lt=chunk_end)
            .aggregate(lo=Min('punch_time'), hi=Max('punch_time'))
        )
        if span['lo'] and span['hi'] > span['lo']:
            record_fetch(
                company, span['lo'], span['hi'],
                punches_returned=0, source=BiotimePunch.SOURCE_BACKFILL,
            )
            written += 1
        cursor = chunk_end

    return written
