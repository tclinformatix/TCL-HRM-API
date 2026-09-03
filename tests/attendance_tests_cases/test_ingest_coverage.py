"""
Knowing the difference between "nobody punched" and "we never asked".

Those two are identical in ``BiotimePunch`` - an empty result - and they lead to
opposite conclusions. On 2026-08-31 a rolling 48-hour reconcile was the deepest ingest
that had ever run, so no punch before 12:38 existed for anybody in the company, and
every morning arrival that day was computed from an empty set that the engine had no
way to recognise as empty for the wrong reason.

``BiotimeSyncState`` could not have caught it: it tracks liveness, and every one of its
fields looked healthy throughout.
"""

import datetime as dt

from django.test import TestCase
from django.utils import timezone

from attendance.ingest_coverage import (
    CoverageIndex,
    covered_windows,
    coverage_gaps,
    is_covered,
    record_fetch,
)
from attendance.models import BiotimeFetchWindow, BiotimePunch
from business_company.models import Company


class CoverageTestBase(TestCase):

    def setUp(self):
        self.company = Company.objects.create(name='Coverage Co')
        self.tz = timezone.get_current_timezone()

    def at(self, hour, minute=0, day=31):
        return timezone.make_aware(dt.datetime(2026, 8, day, hour, minute), self.tz)


class RecordFetchTest(CoverageTestBase):

    def test_a_fetch_is_recorded(self):
        record_fetch(self.company, self.at(10), self.at(12), punches_returned=5)

        window = BiotimeFetchWindow.objects.get()
        self.assertEqual(window.window_start, self.at(10))
        self.assertEqual(window.window_end, self.at(12))
        self.assertEqual(window.punches_returned, 5)

    def test_overlapping_fetches_merge_into_one_row(self):
        """
        The poller runs every 60 seconds with a two-hour lookback. Without merging that
        is 1,440 rows per company per day and a gap query that degrades with age.
        """
        record_fetch(self.company, self.at(10), self.at(12))
        record_fetch(self.company, self.at(11), self.at(14))

        window = BiotimeFetchWindow.objects.get()
        self.assertEqual((window.window_start, window.window_end), (self.at(10), self.at(14)))

    def test_adjacent_fetches_merge(self):
        record_fetch(self.company, self.at(10), self.at(12))
        record_fetch(self.company, self.at(12), self.at(14))

        self.assertEqual(BiotimeFetchWindow.objects.count(), 1)

    def test_a_bridging_fetch_collapses_both_neighbours(self):
        record_fetch(self.company, self.at(8), self.at(10))
        record_fetch(self.company, self.at(14), self.at(16))
        self.assertEqual(BiotimeFetchWindow.objects.count(), 2)

        record_fetch(self.company, self.at(9), self.at(15))

        window = BiotimeFetchWindow.objects.get()
        self.assertEqual((window.window_start, window.window_end), (self.at(8), self.at(16)))

    def test_disjoint_fetches_stay_separate(self):
        record_fetch(self.company, self.at(2), self.at(4))
        record_fetch(self.company, self.at(18), self.at(20))

        self.assertEqual(BiotimeFetchWindow.objects.count(), 2)

    def test_an_empty_fetch_still_counts_as_coverage(self):
        """A window that returned nothing is still a window we asked for."""
        record_fetch(self.company, self.at(2), self.at(4), punches_returned=0)

        self.assertTrue(is_covered(self.company, self.at(2), self.at(4)))


class CoverageGapTest(CoverageTestBase):

    def test_nothing_fetched_is_one_whole_gap(self):
        gaps = coverage_gaps(self.company, self.at(0), self.at(23, 59))

        self.assertEqual(len(gaps), 1)
        self.assertEqual(gaps[0], (self.at(0), self.at(23, 59)))

    def test_the_31_august_incident(self):
        """
        A 48-hour reconcile from midday 2 Sep reaches back only to midday 31 Aug, so the
        morning is uncovered. That is the fact nothing recorded at the time.
        """
        record_fetch(self.company, self.at(12, 38), self.at(23, 59))

        self.assertFalse(is_covered(self.company, self.at(10), self.at(11)))
        self.assertTrue(is_covered(self.company, self.at(13), self.at(14)))

        gaps = coverage_gaps(self.company, self.at(0), self.at(23, 59))
        self.assertEqual(len(gaps), 1)
        self.assertEqual(gaps[0][0], self.at(0))
        self.assertEqual(gaps[0][1], self.at(12, 38))

    def test_a_hole_between_two_fetches_is_found(self):
        record_fetch(self.company, self.at(0), self.at(8))
        record_fetch(self.company, self.at(16), self.at(23, 59))

        gaps = coverage_gaps(self.company, self.at(0), self.at(23, 59))

        self.assertEqual(len(gaps), 1)
        self.assertEqual(gaps[0], (self.at(8), self.at(16)))

    def test_full_coverage_reports_no_gaps(self):
        record_fetch(self.company, self.at(0), self.at(23, 59))

        self.assertEqual(coverage_gaps(self.company, self.at(9), self.at(17)), [])

    def test_coverage_is_scoped_per_company(self):
        other = Company.objects.create(name='Someone Else')
        record_fetch(other, self.at(0), self.at(23, 59))

        self.assertFalse(is_covered(self.company, self.at(9), self.at(17)))


class CoverageIndexTest(CoverageTestBase):
    """
    The engine holds a constant query budget however many employee-days it rebuilds, so
    coverage cannot be asked per record. The index answers from one read.
    """

    def test_the_index_answers_without_further_queries(self):
        record_fetch(self.company, self.at(8), self.at(18))

        index = CoverageIndex(self.company, self.at(0), self.at(23, 59))

        with self.assertNumQueries(0):
            self.assertTrue(index.covers(self.at(9), self.at(17)))
            self.assertFalse(index.covers(self.at(6), self.at(9)))
            self.assertFalse(index.covers(self.at(17), self.at(20)))

    def test_an_index_over_nothing_reports_no_coverage(self):
        index = CoverageIndex(self.company, self.at(0), self.at(23, 59))

        self.assertFalse(index.has_any_coverage)
        self.assertFalse(index.covers(self.at(9), self.at(17)))

    def test_a_span_crossing_two_merged_windows_is_covered(self):
        record_fetch(self.company, self.at(8), self.at(12))
        record_fetch(self.company, self.at(12), self.at(18))

        index = CoverageIndex(self.company, self.at(0), self.at(23, 59))

        self.assertTrue(index.covers(self.at(9), self.at(17)))
