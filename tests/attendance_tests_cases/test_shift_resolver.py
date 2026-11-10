"""
Shift resolution: which shift an employee is on, and which shift owns a punch.

Every case here was silently wrong before the resolver existed. The first two are the
ones that mattered most in production - an open-ended work schedule was invisible to
the lookup, so the employee fell through to a hardcoded 10:00-18:00 day shift, and a
night shift whose ``is_night_shift`` flag was never ticked produced a negative duration.
"""

import datetime as dt

from django.test import TestCase
from django.utils import timezone

from attendance.models import AttendanceSettings, LocationAttendanceSettings, WorkShift
from attendance.shift_resolver import (
    build_window,
    owning_dates_for,
    ownership_window,
    resolve_window,
    resolve_windows,
)
from business_company.models import Company, CompanyLocation
from employee.models import EmployeeBasicInformation, EmployeeWorkSchedule


class ShiftResolverTestBase(TestCase):

    def setUp(self):
        self.company = Company.objects.create(name='Shift Co')
        self.location = CompanyLocation.objects.create(company=self.company, name='HQ')
        AttendanceSettings.objects.create(
            company=self.company,
            tracking_methods=['biometric'],
            working_days=['sunday', 'monday', 'tuesday', 'wednesday', 'thursday'],
            standard_work_hours=8,
            time_zone='Asia/Dhaka',
        )
        self.date = dt.date(2026, 7, 1)
        self.employee = EmployeeBasicInformation.objects.create(
            employee_id='SHIFT001',
            employee_first_name='Shift',
            employee_last_name='Worker',
            employee_company=self.company,
            employee_working_location=self.location,
            employee_joining_date=self.date - dt.timedelta(days=365),
        )

    def _shift(self, start, end, *, night=False, grace=15, break_minutes=60, name='Shift'):
        shift = WorkShift.objects.create(
            name=name,
            start_time=start,
            end_time=end,
            is_night_shift=night,
            grace_period_minutes=grace,
            break_duration_minutes=break_minutes,
        )
        shift.company.add(self.company)
        shift.location.add(self.location)
        return shift

    def _schedule(self, shift, *, effective_from=None, effective_to=None, is_current=True):
        return EmployeeWorkSchedule.objects.create(
            employee=self.employee,
            workshift=shift,
            effective_from=effective_from if effective_from is not None else self.date - dt.timedelta(days=30),
            effective_to=effective_to,
            is_current=is_current,
        )


class OpenEndedScheduleTest(ShiftResolverTestBase):
    """
    ``effective_to`` is nullable and routinely left empty for a current schedule.

    Every lookup in the old code filtered ``effective_to__gte=date`` with no isnull
    branch, so those schedules matched nothing and the employee was silently treated
    as a 10:00-18:00 day worker - catastrophic for a night-shift employee, whose
    punches then all fall outside the assumed window.
    """

    def test_schedule_with_no_end_date_is_found(self):
        shift = self._shift(dt.time(22, 0), dt.time(6, 0), night=True)
        self._schedule(shift, effective_to=None)

        window = resolve_window(self.employee, self.date)

        self.assertEqual(window.source, 'assigned')
        self.assertEqual(window.workshift.pk, shift.pk)
        self.assertTrue(window.is_night)
        self.assertEqual(window.start_dt.hour, 22)

    def test_schedule_with_no_start_date_is_found(self):
        shift = self._shift(dt.time(9, 0), dt.time(17, 0))
        self._schedule(shift, effective_from=None, effective_to=None)

        self.assertEqual(resolve_window(self.employee, self.date).source, 'assigned')

    def test_expired_schedule_is_not_used(self):
        shift = self._shift(dt.time(9, 0), dt.time(17, 0))
        self._schedule(shift, effective_to=self.date - dt.timedelta(days=1))

        window = resolve_window(self.employee, self.date)
        self.assertEqual(window.source, 'default')


class IsCurrentFallbackTest(ShiftResolverTestBase):
    """
    ``bulk_employee_workshift`` writes ``is_current=False`` unless the caller passes
    the literal string "true", so a correctly-assigned shift routinely has the flag
    unset. Requiring it dropped those employees onto the default shift.
    """

    def test_schedule_without_is_current_is_still_used(self):
        shift = self._shift(dt.time(22, 0), dt.time(6, 0), night=True)
        self._schedule(shift, is_current=False)

        window = resolve_window(self.employee, self.date)
        self.assertEqual(window.source, 'assigned')
        self.assertTrue(window.is_night)

    def test_current_schedule_wins_over_a_non_current_one(self):
        old = self._shift(dt.time(9, 0), dt.time(17, 0), name='Day')
        new = self._shift(dt.time(22, 0), dt.time(6, 0), night=True, name='Night')
        self._schedule(old, is_current=False)
        self._schedule(new, is_current=True)

        self.assertEqual(resolve_window(self.employee, self.date).workshift.pk, new.pk)


class NightShiftShapeTest(ShiftResolverTestBase):

    def test_night_shift_end_rolls_to_the_next_day(self):
        shift = self._shift(dt.time(22, 0), dt.time(6, 0), night=True)
        self._schedule(shift)

        window = resolve_window(self.employee, self.date)

        self.assertEqual(window.start_dt.date(), self.date)
        self.assertEqual(window.end_dt.date(), self.date + dt.timedelta(days=1))
        self.assertAlmostEqual(window.duration_hours, 8.0, places=3)
        self.assertTrue(window.crosses_midnight)

    def test_midnight_crossing_is_detected_without_the_flag(self):
        """
        The flag is a hint, not the truth. A 22:00-06:00 shift with is_night_shift
        left False used to give ``end - start = -16 hours``, which the reports
        rendered as a negative duty duration.
        """
        shift = self._shift(dt.time(22, 0), dt.time(6, 0), night=False)
        self._schedule(shift)

        window = resolve_window(self.employee, self.date)

        self.assertTrue(window.is_night)
        self.assertGreater(window.duration_hours, 0)
        self.assertAlmostEqual(window.duration_hours, 8.0, places=3)


class TwentyFourHourShiftTest(ShiftResolverTestBase):

    def test_equal_start_and_end_is_a_full_day(self):
        shift = self._shift(dt.time(9, 0), dt.time(9, 0))
        self._schedule(shift)

        window = resolve_window(self.employee, self.date)

        self.assertTrue(window.is_24h)
        self.assertFalse(window.is_night)
        self.assertAlmostEqual(window.duration_hours, 24.0, places=3)
        self.assertEqual(window.end_dt, window.start_dt + dt.timedelta(hours=24))

    def test_ownership_window_has_no_slack(self):
        """Slack would make two consecutive 24-hour days claim the same punch."""
        shift = self._shift(dt.time(9, 0), dt.time(9, 0))
        self._schedule(shift)

        window = resolve_window(self.employee, self.date)
        lower, upper = ownership_window(window)

        self.assertEqual(lower, window.start_dt)
        self.assertEqual(upper, window.end_dt)


class OwnershipWindowTest(ShiftResolverTestBase):
    """
    Which calendar date owns a punch. Records are filed under the shift's *start*
    date, so a 06:00 punch closing a 22:00 night shift belongs to the previous day.
    """

    def setUp(self):
        super().setUp()
        shift = self._shift(dt.time(22, 0), dt.time(6, 0), night=True)
        self._schedule(shift)
        self.windows = resolve_windows(
            [self.employee],
            [self.date, self.date + dt.timedelta(days=1)],
        )

    def _owner_of(self, moment):
        owners = [
            window.date for window in self.windows.values()
            if ownership_window(window)[0] <= moment < ownership_window(window)[1]
        ]
        return owners

    def _at(self, day, hour, minute=0):
        window = self.windows[(self.employee.pk, self.date)]
        return dt.datetime.combine(day, dt.time(hour, minute), tzinfo=window.start_dt.tzinfo)

    def test_checkout_the_morning_after_belongs_to_the_shift_start_date(self):
        owners = self._owner_of(self._at(self.date + dt.timedelta(days=1), 6, 0))
        self.assertEqual(owners, [self.date])

    def test_a_punch_well_after_the_shift_goes_to_the_next_shift(self):
        # The 00:00 day start falls inside the night shift, so the handover moves to the
        # middle of the 06:00-22:00 gap: 14:00 is the next night's, not this one's.
        self.assertEqual(self._owner_of(self._at(self.date + dt.timedelta(days=1), 13, 59)), [self.date])
        self.assertEqual(
            self._owner_of(self._at(self.date + dt.timedelta(days=1), 14, 0)),
            [self.date + dt.timedelta(days=1)],
        )

    def test_an_early_arrival_still_belongs_to_its_own_shift(self):
        owners = self._owner_of(self._at(self.date, 21, 0))
        self.assertEqual(owners, [self.date])

    def test_no_punch_is_ever_owned_by_two_days(self):
        cursor = self._at(self.date, 0, 0)
        end = self._at(self.date + dt.timedelta(days=2), 0, 0)
        while cursor < end:
            self.assertLessEqual(
                len(self._owner_of(cursor)), 1,
                f"{cursor} was claimed by more than one attendance date",
            )
            cursor += dt.timedelta(minutes=15)


class BulkResolutionTest(ShiftResolverTestBase):

    def test_resolves_a_month_for_many_employees_in_one_query(self):
        """
        The point of the resolver: this was one EmployeeWorkSchedule query per
        employee per day - the single largest contributor to the old sync's cost.
        """
        shift = self._shift(dt.time(9, 0), dt.time(17, 0))
        self._schedule(shift)

        employees = [self.employee]
        for index in range(9):
            employee = EmployeeBasicInformation.objects.create(
                employee_id=f'BULK{index:03d}',
                employee_first_name='Bulk',
                employee_last_name=str(index),
                employee_company=self.company,
                employee_working_location=self.location,
                employee_joining_date=self.date - dt.timedelta(days=365),
            )
            EmployeeWorkSchedule.objects.create(
                employee=employee, workshift=shift,
                effective_from=self.date - dt.timedelta(days=30),
                effective_to=None, is_current=True,
            )
            employees.append(employee)

        dates = [self.date + dt.timedelta(days=i) for i in range(30)]

        # Schedules, plus the location punch-window overrides.
        with self.assertNumQueries(2):
            windows = resolve_windows(employees, dates, company=self.company)

        self.assertEqual(len(windows), 10 * 30)
        self.assertTrue(all(w.source == 'assigned' for w in windows.values()))


class PunchPolicyTest(ShiftResolverTestBase):
    """
    Which punches a day owns, from the attendance settings rather than a hardcoded
    three hours either side of the shift. With nothing configured a punch at any hour
    belongs to exactly one day.
    """

    def setUp(self):
        super().setUp()
        self.days = [self.date + dt.timedelta(days=i) for i in range(-1, 3)]

    def _windows(self):
        self.employee.refresh_from_db()
        self.company.refresh_from_db()
        return resolve_windows([self.employee], self.days, company=self.company)

    def _at(self, day, hour, minute=0):
        return timezone.make_aware(dt.datetime.combine(day, dt.time(hour, minute)), timezone.get_current_timezone())

    def _owners(self, windows, moment):
        return [w.date for w in owning_dates_for(moment, windows.values())]

    def test_a_just_after_midnight_punch_belongs_to_its_calendar_day(self):
        """TCL10032: 00:03 against a 10:00-18:00 shift used to belong to no day at all."""
        self._schedule(self._shift(dt.time(10, 0), dt.time(18, 0)))
        windows = self._windows()

        self.assertEqual(self._owners(windows, self._at(self.date, 0, 3)), [self.date])

    def test_a_punch_far_before_the_shift_still_counts(self):
        """TCL18005: 07:29 against a 20:00-21:00 shift was dropped, and the day marked absent."""
        self._schedule(self._shift(dt.time(20, 0), dt.time(21, 0)))
        windows = self._windows()

        self.assertEqual(self._owners(windows, self._at(self.date, 7, 29)), [self.date])

    def test_unlimited_windows_leave_no_gap_and_no_overlap(self):
        self._schedule(self._shift(dt.time(10, 0), dt.time(18, 0)))
        windows = self._windows()

        cursor = self._at(self.date, 0, 0)
        while cursor < self._at(self.date + dt.timedelta(days=2), 0, 0):
            self.assertEqual(len(self._owners(windows, cursor)), 1, cursor)
            cursor += dt.timedelta(minutes=10)

    def test_a_later_day_start_moves_early_punches_to_the_previous_day(self):
        settings_obj = self.company.attendance_settings
        settings_obj.day_start_time = dt.time(6, 0)
        settings_obj.save()
        self._schedule(self._shift(dt.time(10, 0), dt.time(18, 0)))
        windows = self._windows()

        self.assertEqual(self._owners(windows, self._at(self.date, 5, 0)), [self.date - dt.timedelta(days=1)])
        self.assertEqual(self._owners(windows, self._at(self.date, 6, 0)), [self.date])

    def test_company_limits_clamp_the_window(self):
        settings_obj = self.company.attendance_settings
        settings_obj.punch_before_shift_minutes = 60
        settings_obj.punch_after_shift_minutes = 120
        settings_obj.save()
        self._schedule(self._shift(dt.time(10, 0), dt.time(18, 0)))
        lower, upper = ownership_window(self._windows()[(self.employee.pk, self.date)])

        self.assertEqual(lower, self._at(self.date, 9, 0))
        self.assertEqual(upper, self._at(self.date, 20, 0))

    def test_a_location_override_beats_the_company_default(self):
        settings_obj = self.company.attendance_settings
        settings_obj.punch_before_shift_minutes = 60
        settings_obj.save()
        LocationAttendanceSettings.objects.create(
            company=self.company, location=self.location,
            punch_before_shift_minutes=None, punch_after_shift_minutes=30,
        )
        self._schedule(self._shift(dt.time(10, 0), dt.time(18, 0)))
        lower, upper = ownership_window(self._windows()[(self.employee.pk, self.date)])

        # NULL in the override means any time for this location, not "use the company's".
        self.assertEqual(lower, self._at(self.date, 0, 0))
        self.assertEqual(upper, self._at(self.date, 18, 30))

    def test_a_24_hour_shift_still_owns_exactly_its_day(self):
        self._schedule(self._shift(dt.time(9, 0), dt.time(9, 0)))
        window = self._windows()[(self.employee.pk, self.date)]

        self.assertEqual(ownership_window(window), (window.start_dt, window.end_dt))

    def test_a_bare_window_assumes_the_same_shift_either_side(self):
        self._schedule(self._shift(dt.time(10, 0), dt.time(18, 0)))
        resolved = self._windows()[(self.employee.pk, self.date)]
        bare = build_window(self.employee.pk, self.date, resolved.workshift, timezone.get_current_timezone())

        self.assertEqual(ownership_window(bare), ownership_window(resolved))

