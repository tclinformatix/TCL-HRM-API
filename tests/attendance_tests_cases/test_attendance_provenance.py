"""
Records that admit what they do not know, and rewrites that can be undone.

Two guarantees, both learned the hard way:

1. A day computed from punch data we never fetched must not present itself as fact.
   The 2026-08-31 incident produced a company-wide record of everyone arriving after
   lunch, stated with exactly the same confidence as a correct day.
2. An automated rewrite must leave evidence and be reversible. Repairing one company's
   August rewrote 7,203 records from a single command; before this, the only way back
   was a database restore.
"""

import datetime as dt
from decimal import Decimal
from io import StringIO

from django.core.management import call_command
from django.test import TestCase
from django.utils import timezone

from attendance.attendance_engine import recompute_days, recompute_range, start_run
from attendance.ingest_coverage import record_fetch
from attendance.models import (
    AttendanceRecomputeRun,
    AttendanceRecord,
    AttendanceRecordRevision,
    AttendanceSettings,
    AttendanceStatus,
    BioTime,
    BiotimePunch,
    PunchState,
    WorkShift,
)
from business_company.models import Company, CompanyLocation
from employee.models import EmployeeBasicInformation, EmployeeWorkSchedule


class ProvenanceTestBase(TestCase):

    def setUp(self):
        self.company = Company.objects.create(name='Provenance Co', employee_id_prefix='PC')
        self.location = CompanyLocation.objects.create(company=self.company, name='HQ')
        BioTime.objects.create(
            company=self.company, bio_time_base_url='http://biotime.invalid',
            bio_time_username='u', bio_time_password='p',
        )
        AttendanceSettings.objects.create(
            company=self.company,
            tracking_methods=['biometric'],
            working_days=['sunday', 'monday', 'tuesday', 'wednesday', 'thursday'],
            standard_work_hours=8,
            time_zone='Asia/Dhaka',
        )
        self.date = dt.date(2026, 8, 31)
        self.tz = timezone.get_current_timezone()

        self.employee = EmployeeBasicInformation.objects.create(
            employee_id='PC001', employee_first_name='Prov', employee_last_name='Enance',
            employee_company=self.company, employee_working_location=self.location,
            employee_joining_date=self.date - dt.timedelta(days=365),
        )
        shift = WorkShift.objects.create(
            name='Day', start_time=dt.time(10, 0), end_time=dt.time(18, 0),
            grace_period_minutes=15, break_duration_minutes=60,
        )
        shift.company.add(self.company)
        shift.location.add(self.location)
        EmployeeWorkSchedule.objects.create(
            employee=self.employee, workshift=shift,
            effective_from=self.date - dt.timedelta(days=30), effective_to=None,
            is_current=True,
        )

    def at(self, hour, minute=0, second=0, day=None):
        return timezone.make_aware(
            dt.datetime(2026, 8, day or self.date.day, hour, minute, second), self.tz
        )

    def punch(self, when, state=PunchState.CHECK_IN):
        return BiotimePunch.objects.create(
            company=self.company, employee=self.employee,
            emp_code=self.employee.employee_id, punch_time=when,
            punch_state=int(state), area_alias='HO',
        )

    def end_of_day(self):
        # The day owns punches up to the next day's 00:00 handover, so a fetch that
        # stops at 23:59 leaves its last minute unfetched.
        return timezone.make_aware(dt.datetime.combine(self.date + dt.timedelta(days=1), dt.time(0, 0)), self.tz)

    def cover_whole_day(self):
        record_fetch(self.company, self.at(0, 0, day=30), self.end_of_day())

    def recompute(self, run=None):
        return recompute_days(self.company, [(self.employee.pk, self.date)], run=run)


class DataConfidenceTest(ProvenanceTestBase):

    def test_a_day_we_never_fetched_is_provisional(self):
        """The 31 August case: no punches, and no evidence anyone ever looked."""
        self.recompute()

        record = AttendanceRecord.objects.get(employee=self.employee, date=self.date)
        self.assertEqual(record.data_confidence, AttendanceRecord.CONFIDENCE_UNVERIFIED)

    def test_a_partially_fetched_day_is_provisional(self):
        """
        Coverage from 12:38 onward, exactly as the 48-hour reconcile left it. The
        afternoon punches are real; the morning is unknown, so the day is not confirmed.
        """
        record_fetch(self.company, self.at(12, 38), self.end_of_day())
        self.punch(self.at(16, 15), PunchState.CHECK_OUT)
        self.punch(self.at(18, 7), PunchState.CHECK_IN)

        self.recompute()

        record = AttendanceRecord.objects.get(employee=self.employee, date=self.date)
        self.assertEqual(record.data_confidence, AttendanceRecord.CONFIDENCE_PROVISIONAL)
        self.assertTrue(record.provisional_reason)

    def test_a_fully_fetched_day_is_confirmed(self):
        record_fetch(self.company, self.at(0, 0, day=30), self.end_of_day())
        self.punch(self.at(10, 16), PunchState.CHECK_IN)
        self.punch(self.at(18, 7), PunchState.CHECK_OUT)

        self.recompute()

        record = AttendanceRecord.objects.get(employee=self.employee, date=self.date)
        self.assertEqual(record.data_confidence, AttendanceRecord.CONFIDENCE_CONFIRMED)
        self.assertEqual(record.provisional_reason, '')
        self.assertEqual(record.source_punch_count, 2)

    def test_an_absence_on_an_unfetched_day_says_it_is_unproven(self):
        """The dangerous case: absent, but only because nothing was ever fetched."""
        record_fetch(self.company, self.at(0, 0, day=20), self.at(23, 59, day=20))

        self.recompute()

        record = AttendanceRecord.objects.get(employee=self.employee, date=self.date)
        self.assertEqual(record.status, AttendanceStatus.ABSENT)
        self.assertEqual(record.data_confidence, AttendanceRecord.CONFIDENCE_PROVISIONAL)
        self.assertIn('never fetched', record.provisional_reason)

    def test_a_leading_checkout_marks_the_day_provisional(self):
        """First punch typed as a departure - either a bad reader or missing punches."""
        record_fetch(self.company, self.at(0, 0, day=30), self.end_of_day())
        self.punch(self.at(16, 15), PunchState.CHECK_OUT)
        self.punch(self.at(18, 7), PunchState.CHECK_IN)

        self.recompute()

        record = AttendanceRecord.objects.get(employee=self.employee, date=self.date)
        self.assertEqual(record.data_confidence, AttendanceRecord.CONFIDENCE_PROVISIONAL)
        self.assertIn('check-out', record.provisional_reason)

    def test_filling_the_gap_promotes_the_record_unattended(self):
        """The whole point: once the punches arrive, the hedge goes away by itself."""
        record_fetch(self.company, self.at(12, 38), self.end_of_day())
        self.punch(self.at(16, 15), PunchState.CHECK_OUT)
        self.recompute()
        self.assertEqual(
            AttendanceRecord.objects.get(employee=self.employee, date=self.date).data_confidence,
            AttendanceRecord.CONFIDENCE_PROVISIONAL,
        )

        record_fetch(self.company, self.at(0, 0, day=30), self.at(12, 38))
        self.punch(self.at(10, 16), PunchState.CHECK_IN)
        self.recompute()

        record = AttendanceRecord.objects.get(employee=self.employee, date=self.date)
        self.assertEqual(record.data_confidence, AttendanceRecord.CONFIDENCE_CONFIRMED)
        self.assertEqual(record.check_in_time, self.at(10, 16))


class RevisionTrailTest(ProvenanceTestBase):

    def test_a_run_records_what_it_changed(self):
        record_fetch(self.company, self.at(0, 0, day=30), self.end_of_day())
        self.punch(self.at(10, 16), PunchState.CHECK_IN)
        self.punch(self.at(18, 7), PunchState.CHECK_OUT)
        self.recompute()

        # A later, different answer for the same day.
        BiotimePunch.objects.all().delete()
        self.punch(self.at(9, 0), PunchState.CHECK_IN)
        self.punch(self.at(17, 0), PunchState.CHECK_OUT)

        run = start_run(self.company, trigger=AttendanceRecomputeRun.TRIGGER_REPAIR)
        self.recompute(run=run)

        revision = AttendanceRecordRevision.objects.get(run=run)
        self.assertIn('check_in_time', revision.deltas)
        before, after = revision.deltas['check_in_time']
        # Compared as instants: the column stores UTC, so the string form differs from
        # the local-time literal even though the moment is identical.
        self.assertEqual(dt.datetime.fromisoformat(before), self.at(10, 16))
        self.assertEqual(dt.datetime.fromisoformat(after), self.at(9, 0))

    def test_an_unchanged_record_writes_no_revision(self):
        """Revisions must not become a per-run copy of the whole table."""
        record_fetch(self.company, self.at(0, 0, day=30), self.end_of_day())
        self.punch(self.at(10, 16), PunchState.CHECK_IN)
        self.punch(self.at(18, 7), PunchState.CHECK_OUT)
        self.recompute()

        run = start_run(self.company, trigger=AttendanceRecomputeRun.TRIGGER_REPAIR)
        self.recompute(run=run)

        self.assertEqual(AttendanceRecordRevision.objects.filter(run=run).count(), 0)

    def test_recompute_range_opens_and_closes_a_run(self):
        record_fetch(self.company, self.at(0, 0, day=30), self.end_of_day())
        self.punch(self.at(10, 16), PunchState.CHECK_IN)

        result = recompute_range(self.company, self.date, self.date)

        run = AttendanceRecomputeRun.objects.get()
        self.assertEqual(str(run.run_id), result.run_id)
        self.assertIsNotNone(run.finished_at)
        self.assertEqual(run.created_count, 1)


class RollbackTest(ProvenanceTestBase):

    def _first_then_second(self):
        record_fetch(self.company, self.at(0, 0, day=30), self.end_of_day())
        self.punch(self.at(10, 16), PunchState.CHECK_IN)
        self.punch(self.at(18, 7), PunchState.CHECK_OUT)
        recompute_range(self.company, self.date, self.date)
        original = AttendanceRecord.objects.get(employee=self.employee, date=self.date)
        before = (original.check_in_time, original.check_out_time,
                  original.status, original.workhours)

        BiotimePunch.objects.all().delete()
        self.punch(self.at(14, 0), PunchState.CHECK_IN)
        self.punch(self.at(15, 0), PunchState.CHECK_OUT)
        result = recompute_range(self.company, self.date, self.date)
        return before, result.run_id

    def test_a_run_can_be_undone(self):
        before, run_id = self._first_then_second()

        changed = AttendanceRecord.objects.get(employee=self.employee, date=self.date)
        self.assertNotEqual(changed.check_in_time, before[0])

        call_command('rollback_attendance_run', '--run', run_id, '--apply', stdout=StringIO())

        restored = AttendanceRecord.objects.get(employee=self.employee, date=self.date)
        self.assertEqual(restored.check_in_time, before[0])
        self.assertEqual(restored.check_out_time, before[1])
        self.assertEqual(restored.status, before[2])
        self.assertEqual(Decimal(str(restored.workhours)), Decimal(str(before[3])))

    def test_a_dry_run_changes_nothing(self):
        _before, run_id = self._first_then_second()
        after_second = AttendanceRecord.objects.get(employee=self.employee, date=self.date)

        call_command('rollback_attendance_run', '--run', run_id, stdout=StringIO())

        unchanged = AttendanceRecord.objects.get(employee=self.employee, date=self.date)
        self.assertEqual(unchanged.check_in_time, after_second.check_in_time)

    def test_a_record_changed_since_the_run_is_not_clobbered(self):
        """
        Reverting over somebody else's newer decision would be the same class of mistake
        this command exists to undo.
        """
        _before, run_id = self._first_then_second()

        record = AttendanceRecord.objects.get(employee=self.employee, date=self.date)
        record.check_in_time = self.at(11, 11)
        record.save(update_fields=['check_in_time'])

        call_command('rollback_attendance_run', '--run', run_id, '--apply', stdout=StringIO())

        kept = AttendanceRecord.objects.get(employee=self.employee, date=self.date)
        self.assertEqual(kept.check_in_time, self.at(11, 11))

    def test_a_regularized_record_is_never_reverted(self):
        _before, run_id = self._first_then_second()

        record = AttendanceRecord.objects.get(employee=self.employee, date=self.date)
        record.is_regularized = True
        record.save(update_fields=['is_regularized'])
        protected_check_in = record.check_in_time

        call_command('rollback_attendance_run', '--run', run_id, '--apply', stdout=StringIO())

        kept = AttendanceRecord.objects.get(employee=self.employee, date=self.date)
        self.assertEqual(kept.check_in_time, protected_check_in)

    def test_a_run_is_marked_rolled_back(self):
        _before, run_id = self._first_then_second()

        call_command('rollback_attendance_run', '--run', run_id, '--apply', stdout=StringIO())

        run = AttendanceRecomputeRun.objects.get(run_id=run_id)
        self.assertIsNotNone(run.rolled_back_at)


class RealTimeDrainAuditTest(ProvenanceTestBase):
    """
    The poller is the most frequent writer of attendance, so it needs the same trail as
    an operator command. Without one, the audit guarantee would hold only for the rare
    paths and not for the one that runs every sixty seconds.
    """

    def _queue(self):
        from attendance.attendance_engine import enqueue_recompute

        enqueue_recompute({(self.employee.pk, self.date)}, reason='poll')

    def test_a_drain_that_changes_something_records_a_run(self):
        from attendance.tasks import drain_attendance_recompute_queue

        record_fetch(self.company, self.at(0, 0, day=30), self.end_of_day())
        self.punch(self.at(10, 16), PunchState.CHECK_IN)
        self.punch(self.at(18, 7), PunchState.CHECK_OUT)
        self._queue()

        drain_attendance_recompute_queue()

        run = AttendanceRecomputeRun.objects.get()
        self.assertEqual(run.trigger, AttendanceRecomputeRun.TRIGGER_POLL)
        self.assertIsNotNone(run.finished_at)
        self.assertEqual(run.created_count, 1)

    def test_a_quiet_drain_leaves_no_run_behind(self):
        """One row a minute for 'nothing happened' is how an audit trail stops being read."""
        from attendance.tasks import drain_attendance_recompute_queue

        record_fetch(self.company, self.at(0, 0, day=30), self.end_of_day())
        self.punch(self.at(10, 16), PunchState.CHECK_IN)
        self._queue()
        drain_attendance_recompute_queue()
        AttendanceRecomputeRun.objects.all().delete()

        self._queue()
        drain_attendance_recompute_queue()

        self.assertEqual(AttendanceRecomputeRun.objects.count(), 0)
