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

from attendance.models import AttendanceSettings, WorkShift
from attendance.shift_resolver import (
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

    def test_a_punch_well_after_the_shift_is_not_claimed_by_it(self):
        # 14:00 the following day is neither this night shift nor its successor's
        # window, so nothing owns it.
        owners = self._owner_of(self._at(self.date + dt.timedelta(days=1), 14, 0))
        self.assertNotIn(self.date, owners)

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

        with self.assertNumQueries(1):
            windows = resolve_windows(employees, dates, company=self.company)

        self.assertEqual(len(windows), 10 * 30)
        self.assertTrue(all(w.source == 'assigned' for w in windows.values()))
