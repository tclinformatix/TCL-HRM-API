"""
The punch payload behind the attendance records page's "View" button.

That modal showed the day's punch times, the punch count and the shift window, and it
derived all three by regex over the free-text ``notes`` field. The sync rewrite changed
the note's wording - ``Total punches: 4 ... ALL punches: ['09:00:00 AM', ...]`` became
``4 punch(es) (3 in, 1 out) ... All punches: 01 Jul 09:00:00 AM, ...`` - so every one
of those regexes stopped matching and the modal reported "Total Punches: 0" with an
empty log while the punches themselves sat untouched in ``BiotimePunch``.

Prose is not an API. These tests pin the structured payload the detail endpoint now
serves, so a future change to the note's wording cannot silently empty the view again.
"""

import datetime as dt

from django.test import TestCase
from django.utils import timezone

from attendance.models import (
    AttendanceRecord,
    AttendanceSettings,
    AttendanceStatus,
    BiotimePunch,
    PunchState,
    WorkShift,
)
from attendance.utils.utils_attendance_record.utils_attendance_record import AttendanceRecordUtil
from business_company.models import Company, CompanyLocation
from employee.models import EmployeeBasicInformation, EmployeeWorkSchedule


class PunchDetailTestBase(TestCase):

    def setUp(self):
        self.company = Company.objects.create(name='Detail Co', employee_id_prefix='DC')
        self.location = CompanyLocation.objects.create(company=self.company, name='HQ')
        AttendanceSettings.objects.create(
            company=self.company,
            tracking_methods=['biometric'],
            working_days=['sunday', 'monday', 'tuesday', 'wednesday', 'thursday'],
            standard_work_hours=8,
            time_zone='Asia/Dhaka',
        )
        self.date = dt.date(2026, 7, 1)
        self.tz = timezone.get_current_timezone()

        self.shift = WorkShift.objects.create(
            name='Day', start_time=dt.time(9, 0), end_time=dt.time(17, 0),
            grace_period_minutes=15, break_duration_minutes=60,
        )
        self.shift.company.add(self.company)

        self.employee = EmployeeBasicInformation.objects.create(
            employee_id='DC001',
            employee_first_name='Detail',
            employee_last_name='One',
            employee_company=self.company,
            employee_working_location=self.location,
            employee_joining_date=self.date - dt.timedelta(days=365),
        )
        EmployeeWorkSchedule.objects.create(
            employee=self.employee, workshift=self.shift,
            effective_from=self.date - dt.timedelta(days=30),
            effective_to=None, is_current=True,
        )

    def _aware(self, date, time):
        return timezone.make_aware(dt.datetime.combine(date, time), self.tz)

    def _record(self, **extra):
        defaults = dict(
            employee=self.employee, date=self.date, status=AttendanceStatus.PRESENT,
            check_in_method='biometric', check_out_method='biometric',
            check_in_location='HO', check_out_location='HO',
            workhours=7, overtime_hours=0, late_minutes=0,
        )
        defaults.update(extra)
        return AttendanceRecord.objects.create(**defaults)

    def _punch(self, when, state=PunchState.CHECK_IN, area='HO', terminal='Gate 1'):
        return BiotimePunch.objects.create(
            company=self.company, employee=self.employee,
            emp_code=self.employee.employee_id, punch_time=when,
            punch_state=int(state), area_alias=area, terminal_alias=terminal,
        )


class PunchDetailTest(PunchDetailTestBase):

    def test_every_punch_of_the_day_is_returned_in_order(self):
        for hour, minute, state in (
            (9, 2, PunchState.CHECK_IN),
            (13, 5, PunchState.BREAK_OUT),
            (13, 55, PunchState.BREAK_IN),
            (17, 10, PunchState.CHECK_OUT),
        ):
            self._punch(self._aware(self.date, dt.time(hour, minute)), state)

        record = self._record(
            check_in_time=self._aware(self.date, dt.time(9, 2)),
            check_out_time=self._aware(self.date, dt.time(17, 10)),
        )

        detail = AttendanceRecordUtil.get_punch_details(record)

        self.assertEqual(detail['total_punches'], 4)
        self.assertEqual(
            [p['time'] for p in detail['punches']],
            ['09:02:00 AM', '01:05:00 PM', '01:55:00 PM', '05:10:00 PM'],
        )
        self.assertEqual([p['sequence'] for p in detail['punches']], [1, 2, 3, 4])
        self.assertEqual(detail['punches'][0]['location'], 'HO')
        self.assertEqual(detail['punches'][0]['terminal'], 'Gate 1')
        self.assertEqual(detail['first_check_in'], '09:02:00 AM')
        self.assertEqual(detail['last_check_out'], '05:10:00 PM')

    def test_the_shift_window_is_reported_alongside_the_punches(self):
        self._punch(self._aware(self.date, dt.time(9, 0)))
        record = self._record(check_in_time=self._aware(self.date, dt.time(9, 0)))

        shift = AttendanceRecordUtil.get_punch_details(record)['shift']

        self.assertEqual(shift['start_time'], '09:00 AM')
        self.assertEqual(shift['end_time'], '05:00 PM')
        self.assertFalse(shift['is_night_shift'])
        self.assertFalse(shift['is_24_hour_shift'])
        # A real schedule backs this window, so it must not be flagged as assumed.
        self.assertEqual(shift['source'], 'assigned')

    def test_a_record_without_stored_punches_still_reports_its_own_times(self):
        """
        Manual entries, and days that predate punch storage, have no BiotimePunch rows.
        That is an empty punch log, not an empty modal - the record's own check-in and
        check-out are still the day's times and still have to come back.
        """
        record = self._record(
            check_in_time=self._aware(self.date, dt.time(10, 0)),
            check_out_time=self._aware(self.date, dt.time(18, 30)),
        )

        detail = AttendanceRecordUtil.get_punch_details(record)

        self.assertEqual(detail['total_punches'], 0)
        self.assertEqual(detail['punches'], [])
        self.assertEqual(detail['first_check_in'], '10:00:00 AM')
        self.assertEqual(detail['last_check_out'], '06:30:00 PM')

    def test_punches_are_read_in_the_companys_timezone(self):
        """
        Punches come back from the database in UTC. Formatting one directly printed
        UTC, which turned a 09:02 arrival into "03:02 AM" in a +06:00 company and read
        as the sync having invented punches.
        """
        self._punch(self._aware(self.date, dt.time(9, 2)))
        record = self._record(check_in_time=self._aware(self.date, dt.time(9, 2)))

        detail = AttendanceRecordUtil.get_punch_details(record)

        self.assertEqual(detail['punches'][0]['time'], '09:02:00 AM')
        self.assertIn('01 Jul 2026', detail['punches'][0]['date_time'])


class NightShiftPunchDetailTest(PunchDetailTestBase):
    """
    A record is filed under its shift's *start* date, so the night shift's
    early-morning exit belongs to the evening it started - not to the next day.
    """

    def setUp(self):
        super().setUp()
        night = WorkShift.objects.create(
            name='Night', start_time=dt.time(22, 0), end_time=dt.time(6, 0),
            is_night_shift=True, grace_period_minutes=15, break_duration_minutes=60,
        )
        night.company.add(self.company)
        EmployeeWorkSchedule.objects.filter(employee=self.employee).update(workshift=night)

    def test_the_morning_exit_is_listed_against_the_shifts_own_date(self):
        self._punch(self._aware(self.date, dt.time(22, 0)), PunchState.CHECK_IN)
        self._punch(
            self._aware(self.date + dt.timedelta(days=1), dt.time(6, 0)),
            PunchState.CHECK_OUT,
        )

        record = self._record(
            check_in_time=self._aware(self.date, dt.time(22, 0)),
            check_out_time=self._aware(self.date + dt.timedelta(days=1), dt.time(6, 0)),
        )
        next_day = self._record(date=self.date + dt.timedelta(days=1))

        detail = AttendanceRecordUtil.get_punch_details(record)
        self.assertEqual(detail['total_punches'], 2)
        self.assertEqual(
            [p['time'] for p in detail['punches']], ['10:00:00 PM', '06:00:00 AM'],
        )

        # And the following day must not claim the same punches back.
        self.assertEqual(AttendanceRecordUtil.get_punch_details(next_day)['total_punches'], 0)
