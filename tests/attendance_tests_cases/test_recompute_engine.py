"""
The bulk recompute engine: correctness, protection, and cost.

The cost test is the important one. The engine replaced a per-employee loop that ran
ten to fifteen point queries per employee per day - roughly 225,000 queries to sync a
month for 500 people, which is where the hour went. Asserting that the query count does
not grow with the number of employees is the only thing that stops that from creeping
back in.
"""

import datetime as dt
from decimal import Decimal

from django.test import TestCase
from django.test.utils import CaptureQueriesContext
from django.db import connection
from django.utils import timezone

from attendance.attendance_engine import recompute_days, recompute_range
from attendance.models import (
    AttendanceRecord,
    AttendanceSettings,
    AttendanceStatus,
    BioTime,
    BiotimePunch,
    PunchState,
    WorkShift,
)
from business_company.models import Company, CompanyLocation, Holiday
from employee.models import EmployeeBasicInformation, EmployeeWorkSchedule
from service_leave_management.models import LeaveRequest


class EngineTestBase(TestCase):

    strict = False
    overtime = False

    def setUp(self):
        self.company = Company.objects.create(name='Engine Co', employee_id_prefix='EC')
        self.location = CompanyLocation.objects.create(company=self.company, name='HQ')
        BioTime.objects.create(
            company=self.company,
            bio_time_base_url='http://biotime.invalid',
            bio_time_username='u', bio_time_password='p',
        )
        AttendanceSettings.objects.create(
            company=self.company,
            tracking_methods=['biometric'],
            working_days=['sunday', 'monday', 'tuesday', 'wednesday', 'thursday'],
            standard_work_hours=8,
            strict_attendance=self.strict,
            overtime_enabled=self.overtime,
            time_zone='Asia/Dhaka',
        )
        self.date = dt.date(2026, 7, 1)
        self.tz = timezone.get_current_timezone()

    def _employee(self, suffix='001'):
        return EmployeeBasicInformation.objects.create(
            employee_id=f'EC{suffix}',
            employee_first_name='Test',
            employee_last_name=suffix,
            employee_company=self.company,
            employee_working_location=self.location,
            employee_joining_date=self.date - dt.timedelta(days=365),
        )

    def _shift(self, start, end, *, night=False, name='Shift', grace=15, break_minutes=60):
        shift = WorkShift.objects.create(
            name=name, start_time=start, end_time=end, is_night_shift=night,
            grace_period_minutes=grace, break_duration_minutes=break_minutes,
        )
        shift.company.add(self.company)
        shift.location.add(self.location)
        return shift

    def _assign(self, employee, shift):
        return EmployeeWorkSchedule.objects.create(
            employee=employee, workshift=shift,
            effective_from=self.date - dt.timedelta(days=30),
            effective_to=None,  # open ended, the shape the old lookup could not see
            is_current=True,
        )

    def _punch(self, employee, when, state=PunchState.CHECK_IN):
        return BiotimePunch.objects.create(
            company=self.company,
            employee=employee,
            emp_code=employee.employee_id,
            punch_time=when,
            punch_state=int(state),
            area_alias='HO',
        )

    def _at(self, day, hour, minute=0):
        return timezone.make_aware(dt.datetime.combine(day, dt.time(hour, minute)), self.tz)


class DayShiftRecomputeTest(EngineTestBase):

    def setUp(self):
        super().setUp()
        self.employee = self._employee()
        self._assign(self.employee, self._shift(dt.time(9, 0), dt.time(17, 0)))

    def test_a_normal_day_is_recorded_present(self):
        self._punch(self.employee, self._at(self.date, 8, 55), PunchState.CHECK_IN)
        self._punch(self.employee, self._at(self.date, 17, 30), PunchState.CHECK_OUT)

        recompute_days(self.company, [(self.employee.pk, self.date)])

        record = AttendanceRecord.objects.get(employee=self.employee, date=self.date)
        self.assertEqual(record.status, AttendanceStatus.PRESENT)
        self.assertEqual(record.check_in_time, self._at(self.date, 8, 55))
        self.assertEqual(record.check_out_time, self._at(self.date, 17, 30))
        # 8h35m gross, less the 60-minute break.
        self.assertEqual(record.workhours, Decimal('7.58'))
        self.assertEqual(record.late_minutes, 0)

    def test_no_punches_is_absent(self):
        recompute_days(self.company, [(self.employee.pk, self.date)])

        record = AttendanceRecord.objects.get(employee=self.employee, date=self.date)
        self.assertEqual(record.status, AttendanceStatus.ABSENT)

    def test_the_exit_date_is_not_recorded_but_the_day_before_is(self):
        # An exit date is the first day gone: no absence is written for it.
        self.employee.employee_resigned_date = self.date
        self.employee.save(update_fields=['employee_resigned_date'])
        day_before = self.date - dt.timedelta(days=1)

        recompute_days(self.company, [(self.employee.pk, day_before), (self.employee.pk, self.date)])

        self.assertTrue(AttendanceRecord.objects.filter(employee=self.employee, date=day_before).exists())
        self.assertFalse(AttendanceRecord.objects.filter(employee=self.employee, date=self.date).exists())

    def test_recompute_is_idempotent_and_the_second_run_writes_nothing(self):
        self._punch(self.employee, self._at(self.date, 9, 0), PunchState.CHECK_IN)
        self._punch(self.employee, self._at(self.date, 18, 0), PunchState.CHECK_OUT)

        first = recompute_days(self.company, [(self.employee.pk, self.date)])
        second = recompute_days(self.company, [(self.employee.pk, self.date)])

        self.assertEqual(first.created, 1)
        self.assertEqual((second.created, second.updated), (0, 0))
        self.assertEqual(second.unchanged, 1,
                         'an unchanged record was rewritten, which re-floods the ERP outbox')

    def test_approved_leave_outranks_absence(self):
        from service_leave_management.models import CompanyLeavePolicy

        policy = CompanyLeavePolicy.objects.create(
            company=self.company, leave_type='Casual', leave_days_per_year=10,
            include_holidays=True,
        )
        # skip_custom_logic bypasses balance deduction, approval-layer creation and
        # the notification email. What is under test is how the engine *reads* an
        # approved leave, not how one comes to be approved.
        LeaveRequest(
            employee=self.employee,
            leave_policy=policy,
            leave_start_date=self.date,
            leave_end_date=self.date,
            leave_days=1,
            status='Approved',
        ).save(skip_custom_logic=True)

        recompute_days(self.company, [(self.employee.pk, self.date)])

        record = AttendanceRecord.objects.get(employee=self.employee, date=self.date)
        self.assertEqual(record.status, AttendanceStatus.ON_LEAVE)

    def test_company_holiday_outranks_absence(self):
        Holiday.objects.create(
            company=self.company, name='Founders Day', date=self.date,
        )

        recompute_days(self.company, [(self.employee.pk, self.date)])

        record = AttendanceRecord.objects.get(employee=self.employee, date=self.date)
        self.assertEqual(record.status, AttendanceStatus.HOLIDAY)


class NightShiftRecomputeTest(EngineTestBase):
    """End-to-end proof that an overnight shift lands on one record, on its start date."""

    def setUp(self):
        super().setUp()
        self.employee = self._employee()
        self._assign(self.employee, self._shift(dt.time(22, 0), dt.time(6, 0), night=True))
        self.next_day = self.date + dt.timedelta(days=1)

    def test_an_overnight_shift_is_one_record_on_its_start_date(self):
        self._punch(self.employee, self._at(self.date, 21, 55), PunchState.CHECK_IN)
        self._punch(self.employee, self._at(self.next_day, 6, 10), PunchState.CHECK_OUT)

        recompute_days(self.company, [
            (self.employee.pk, self.date),
            (self.employee.pk, self.next_day),
        ])

        record = AttendanceRecord.objects.get(employee=self.employee, date=self.date)
        self.assertEqual(record.status, AttendanceStatus.PRESENT)
        self.assertEqual(record.check_in_time, self._at(self.date, 21, 55))
        self.assertEqual(record.check_out_time, self._at(self.next_day, 6, 10))
        self.assertGreater(record.workhours, Decimal('7'))

    def test_the_morning_after_is_not_a_phantom_check_in(self):
        self._punch(self.employee, self._at(self.date, 22, 0), PunchState.CHECK_IN)
        self._punch(self.employee, self._at(self.next_day, 6, 0), PunchState.CHECK_OUT)

        recompute_days(self.company, [
            (self.employee.pk, self.date),
            (self.employee.pk, self.next_day),
        ])

        next_record = AttendanceRecord.objects.get(employee=self.employee, date=self.next_day)
        self.assertIsNone(
            next_record.check_in_time,
            "the previous night's 06:00 check-out became the next day's check-in",
        )
        self.assertEqual(next_record.status, AttendanceStatus.ABSENT)


class TwentyFourHourRecomputeTest(EngineTestBase):

    def setUp(self):
        super().setUp()
        self.employee = self._employee()
        self._assign(self.employee, self._shift(dt.time(9, 0), dt.time(9, 0)))

    def test_a_24_hour_shift_records_its_full_span(self):
        self._punch(self.employee, self._at(self.date, 9, 0), PunchState.CHECK_IN)
        self._punch(self.employee, self._at(self.date + dt.timedelta(days=1), 8, 30),
                    PunchState.CHECK_OUT)

        recompute_days(self.company, [(self.employee.pk, self.date)])

        record = AttendanceRecord.objects.get(employee=self.employee, date=self.date)
        self.assertEqual(record.status, AttendanceStatus.PRESENT)
        self.assertGreater(record.workhours, Decimal('22'))


class ProtectionInvariantTest(EngineTestBase):
    """
    The invariant the whole regularization incident was about: no automated process
    may modify a locked or regularized record. Enforced twice - once when deciding
    what to write, once in the SQL that writes it.
    """

    def setUp(self):
        super().setUp()
        self.employee = self._employee()
        self._assign(self.employee, self._shift(dt.time(9, 0), dt.time(17, 0)))

    def _protected(self, **flags):
        return AttendanceRecord.objects.create(
            employee=self.employee, date=self.date,
            status=AttendanceStatus.PRESENT,
            check_in_method='manual', check_out_method='manual',
            check_in_location='Manual Entry', check_out_location='Manual Entry',
            workhours=8, overtime_hours=0,
            manually_attendance_notes='Entered by HR',
            **flags,
        )

    def test_a_regularized_record_is_untouched(self):
        record = self._protected(is_regularized=True)
        self._punch(self.employee, self._at(self.date, 11, 0), PunchState.CHECK_IN)

        result = recompute_days(self.company, [(self.employee.pk, self.date)])

        record.refresh_from_db()
        self.assertTrue(record.is_regularized)
        self.assertEqual(record.status, AttendanceStatus.PRESENT)
        self.assertEqual(record.workhours, Decimal('8.00'))
        self.assertEqual(record.check_in_method, 'manual')
        self.assertEqual(result.skipped_protected, 1)

    def test_a_locked_record_is_untouched(self):
        record = self._protected(is_locked=True)
        self._punch(self.employee, self._at(self.date, 11, 0), PunchState.CHECK_IN)

        recompute_days(self.company, [(self.employee.pk, self.date)])

        record.refresh_from_db()
        self.assertTrue(record.is_locked)
        self.assertEqual(record.workhours, Decimal('8.00'))

    def test_the_skip_is_reported_rather_than_swallowed(self):
        self._protected(is_regularized=True)

        result = recompute_days(self.company, [(self.employee.pk, self.date)])

        self.assertTrue(
            any('regularized' in e['error'] for e in result.errors),
            f"expected a skip reason, got {result.errors}",
        )

    def test_an_unprotected_record_is_still_updated(self):
        """The guard must not over-reach."""
        record = AttendanceRecord.objects.create(
            employee=self.employee, date=self.date,
            status=AttendanceStatus.ABSENT,
            check_in_method='', check_out_method='',
            check_in_location='N/A', check_out_location='N/A',
            workhours=0, overtime_hours=0,
        )
        self._punch(self.employee, self._at(self.date, 9, 0), PunchState.CHECK_IN)
        self._punch(self.employee, self._at(self.date, 18, 0), PunchState.CHECK_OUT)

        recompute_days(self.company, [(self.employee.pk, self.date)])

        record.refresh_from_db()
        self.assertEqual(record.status, AttendanceStatus.PRESENT)
        self.assertGreater(record.workhours, 0)


class QueryCountTest(EngineTestBase):
    """
    The regression guard for the problem this rewrite exists to solve.

    The old pipeline's cost grew as employees x days. Here it must not grow with
    either, so the assertion is that ten employees cost the same as one.
    """

    def _populate(self, count, offset=0, shift=None):
        shift = shift or self._shift(dt.time(9, 0), dt.time(17, 0))
        employees = []
        for index in range(offset, offset + count):
            employee = self._employee(f'{index:03d}')
            self._assign(employee, shift)
            self._punch(employee, self._at(self.date, 9, 0), PunchState.CHECK_IN)
            self._punch(employee, self._at(self.date, 18, 0), PunchState.CHECK_OUT)
            employees.append(employee)
        return employees

    def _queries_for(self, employees, dates):
        pairs = [(e.pk, d) for e in employees for d in dates]
        with CaptureQueriesContext(connection) as ctx:
            recompute_days(self.company, pairs)
        return len(ctx.captured_queries)

    def test_query_count_does_not_grow_with_employee_count(self):
        shift = self._shift(dt.time(9, 0), dt.time(17, 0))
        one = self._populate(1, shift=shift)
        baseline = self._queries_for(one, [self.date])

        AttendanceRecord.objects.all().delete()
        many = one + self._populate(9, offset=1, shift=shift)
        scaled = self._queries_for(many, [self.date])

        self.assertLessEqual(
            scaled, baseline,
            f"cost grew with employee count ({baseline} -> {scaled}); an N+1 is back",
        )

    def test_a_full_week_for_ten_employees_stays_in_double_digits(self):
        employees = self._populate(10)
        dates = [self.date + dt.timedelta(days=offset) for offset in range(7)]

        count = self._queries_for(employees, dates)

        # 70 employee-days. The old pipeline would have issued several hundred.
        self.assertLess(
            count, 40,
            f"a 10-employee week took {count} queries; the engine should be ~constant",
        )


class RecomputeRangeTest(EngineTestBase):

    def test_a_range_covers_every_employee_and_day(self):
        shift = self._shift(dt.time(9, 0), dt.time(17, 0))
        for index in range(3):
            self._assign(self._employee(f'{index:03d}'), shift)

        end = self.date + dt.timedelta(days=6)
        result = recompute_range(self.company, self.date, end)

        self.assertEqual(result.created, 3 * 7)
        self.assertEqual(AttendanceRecord.objects.count(), 21)

    def test_a_location_filter_scopes_the_range(self):
        other_location = CompanyLocation.objects.create(company=self.company, name='Branch')
        shift = self._shift(dt.time(9, 0), dt.time(17, 0))

        here = self._employee('001')
        self._assign(here, shift)
        there = self._employee('002')
        there.employee_working_location = other_location
        there.save()
        self._assign(there, shift)

        recompute_range(self.company, self.date, self.date, location=self.location)

        self.assertTrue(AttendanceRecord.objects.filter(employee=here).exists())
        self.assertFalse(AttendanceRecord.objects.filter(employee=there).exists())


class HistoricalRepairSafetyTest(EngineTestBase):
    """
    Recomputing history over days whose raw punches were never stored.

    ``BiotimePunch`` only reaches back to the first ingest. Everything before that has
    real attendance records and no punches behind them, so a recompute that reads "no
    punches" as "nobody came in" rewrites months of real data to 'absent' and nulls the
    check-in and check-out times - unrecoverable without a database restore. These pin
    the two settings apart.
    """

    def setUp(self):
        super().setUp()
        self.employee = self._employee()
        self._assign(self.employee, self._shift(dt.time(9, 0), dt.time(17, 0)))

    def _legacy_record(self):
        """A record written before raw punch storage existed - no BiotimePunch rows."""
        return AttendanceRecord.objects.create(
            employee=self.employee,
            date=self.date,
            status=AttendanceStatus.PRESENT,
            check_in_time=self._at(self.date, 9, 5),
            check_out_time=self._at(self.date, 17, 30),
            workhours=7.4,
        )

    def test_repairing_history_leaves_a_punchless_record_alone(self):
        original = self._legacy_record()

        recompute_range(self.company, self.date, self.date, mark_absent=False)

        record = AttendanceRecord.objects.get(pk=original.pk)
        self.assertEqual(record.status, AttendanceStatus.PRESENT)
        self.assertEqual(record.check_in_time, original.check_in_time)
        self.assertEqual(record.check_out_time, original.check_out_time)

    def test_marking_absent_over_uningested_history_destroys_it(self):
        """
        Documents the destructive path so it stays a deliberate choice.

        This is what a plain `recompute_range(...)` does, and why the repair command
        does not default to it.
        """
        original = self._legacy_record()

        recompute_range(self.company, self.date, self.date, mark_absent=True)

        record = AttendanceRecord.objects.get(pk=original.pk)
        self.assertEqual(record.status, AttendanceStatus.ABSENT)
        self.assertIsNone(record.check_in_time)

    def test_repairing_history_still_rewrites_days_that_do_have_punches(self):
        """The whole point: days backed by punches are corrected, the rest are skipped."""
        self._punch(self.employee, self._at(self.date, 8, 55), PunchState.CHECK_IN)
        self._punch(self.employee, self._at(self.date, 17, 30), PunchState.CHECK_OUT)
        stale = AttendanceRecord.objects.create(
            employee=self.employee, date=self.date,
            status=AttendanceStatus.ABSENT, notes='written by the old sync',
        )

        recompute_range(self.company, self.date, self.date, mark_absent=False)

        record = AttendanceRecord.objects.get(pk=stale.pk)
        self.assertEqual(record.status, AttendanceStatus.PRESENT)
        self.assertEqual(record.check_in_time, self._at(self.date, 8, 55))
        self.assertIn('Auto-imported from BioTime', record.notes)

    def test_repairing_history_creates_nothing_for_a_day_with_no_punches(self):
        """
        The guard used to read `if not punches and not mark_absent and record is not None`,
        so a day with no record *and* no punches fell through and had an absence created
        for it - the exact rows the safe mode exists to avoid writing.
        """
        recompute_range(self.company, self.date, self.date, mark_absent=False)

        self.assertFalse(
            AttendanceRecord.objects.filter(employee=self.employee, date=self.date).exists(),
            'a repair pass invented an absence for an un-ingested day',
        )

    def test_the_repaired_note_is_in_company_time(self):
        """End to end: the UTC-rendered note is what history most needs rewritten."""
        self._punch(self.employee, self._at(self.date, 10, 42), PunchState.CHECK_IN)
        self._punch(self.employee, self._at(self.date, 17, 30), PunchState.CHECK_OUT)
        AttendanceRecord.objects.create(
            employee=self.employee, date=self.date,
            status=AttendanceStatus.ABSENT, notes='All punches: 01 Jul 04:42:00 AM',
        )

        recompute_range(self.company, self.date, self.date, mark_absent=False)

        record = AttendanceRecord.objects.get(employee=self.employee, date=self.date)
        self.assertIn('10:42:00 AM', record.notes)
        self.assertNotIn('04:42:00 AM', record.notes)


class PunchWindowRecomputeTest(EngineTestBase):
    """
    The two 1 November cases. A hardcoded three hours either side of the shift dropped
    every punch outside it, and the day was written absent with the punches on disk.
    """

    def setUp(self):
        super().setUp()
        self.employee = self._employee()

    def _record(self):
        return AttendanceRecord.objects.get(employee=self.employee, date=self.date)

    def test_a_just_after_midnight_punch_makes_the_day_present(self):
        self._assign(self.employee, self._shift(dt.time(10, 0), dt.time(18, 0)))
        self._punch(self.employee, self._at(self.date, 0, 3), PunchState.CHECK_IN)

        recompute_range(self.company, self.date, self.date)

        record = self._record()
        self.assertNotEqual(record.status, AttendanceStatus.ABSENT)
        self.assertEqual(record.check_in_time, self._at(self.date, 0, 3))

    def test_a_morning_punch_counts_against_an_evening_shift(self):
        self._assign(self.employee, self._shift(dt.time(20, 0), dt.time(21, 0)))
        self._punch(self.employee, self._at(self.date, 7, 29), PunchState.CHECK_IN)
        self._punch(self.employee, self._at(self.date, 16, 35), PunchState.CHECK_OUT)

        recompute_range(self.company, self.date, self.date)

        record = self._record()
        self.assertEqual(record.status, AttendanceStatus.PRESENT)
        self.assertEqual(record.check_in_time, self._at(self.date, 7, 29))
        self.assertEqual(record.source_punch_count, 2)

    def test_a_configured_limit_still_ignores_punches_outside_it(self):
        settings_obj = AttendanceSettings.objects.get(company=self.company)
        settings_obj.punch_before_shift_minutes = 60
        settings_obj.save()
        self.company.refresh_from_db()  # drop the settings cached on the instance in setUp
        self._assign(self.employee, self._shift(dt.time(10, 0), dt.time(18, 0)))
        self._punch(self.employee, self._at(self.date, 7, 0), PunchState.CHECK_IN)

        recompute_range(self.company, self.date, self.date)

        self.assertEqual(self._record().status, AttendanceStatus.ABSENT)

    def test_a_record_whose_punches_moved_away_is_rebuilt_by_the_drain(self):
        """
        The real-time drain runs with mark_absent=False and used to skip any day with no
        punches - leaving a 'present' record built from punches a settings change has
        since filed under another day.
        """
        self._assign(self.employee, self._shift(dt.time(10, 0), dt.time(18, 0)))
        self._punch(self.employee, self._at(self.date, 2, 0), PunchState.CHECK_IN)
        recompute_days(self.company, [(self.employee.pk, self.date)])
        self.assertEqual(self._record().source_punch_count, 1)

        settings_obj = AttendanceSettings.objects.get(company=self.company)
        settings_obj.day_start_time = dt.time(6, 0)
        settings_obj.save()
        self.company.refresh_from_db()

        recompute_days(self.company, [(self.employee.pk, self.date)], mark_absent=False)

        record = self._record()
        self.assertEqual(record.status, AttendanceStatus.ABSENT)
        self.assertEqual(record.source_punch_count, 0)
