"""
Regression tests for ``PayrollUtils._calculate_working_data`` and the money it drives.

None of this was covered before: there was no test anywhere for working days, absent days
or the holiday counts, which is how an employee came to be billed 77 absent days in a
31-day month.

The invariant every case here rests on, and the one the payroll record sheet validates a
row against before it will save:

    total_working_days + weekly_holidays + special_holidays + unpaid_days
        == total_days_in_the_month
    days_present + days_late + days_half_day + days_on_leave + days_absent
        + days_unrecorded == total_working_days
"""

from datetime import date, timedelta
from decimal import Decimal

from django.test import TestCase

from attendance.models import AttendanceRecord, AttendanceSettings, AttendanceStatus
from business_company.models import (
    Company, CompanyDepartment, CompanyLocation, Designation, Holiday,
)
from employee.models import EmployeeBasicInformation, EmployeeSpecificHoliday
from service_payroll.models import (
    AttendancePayrollRule, EmployeeSalaryStructure, PayPeriod, PayrollRun,
    PayrollSettings, SalaryStructure,
)
from service_payroll.utils.utils_payroll.employment_period import (
    annotate_exit_date, employment_overlap_filter, get_paid_window, is_employed_during,
)
from service_payroll.utils.utils_payroll.utils_payroll import PayrollUtils
from service_payroll.utils.utils_workhours import get_employee_salary_for_the_month


class WorkingDataTestCase(TestCase):
    """One company, Friday+Saturday weekly off, one salaried employee, a 31-day period."""

    def setUp(self):
        self.company = Company.objects.create(
            name='Working Data Co', short_name='WDC', company_type='LLC',
            email='wd@test.com', status='ACTIVE',
        )
        self.location = CompanyLocation.objects.create(
            company=self.company, name='Head Office', short_name='HO',
            location_id_prefix='H', address_line1='1 Road', city='Dhaka', country='BD',
        )
        self.department = CompanyDepartment.objects.create(
            company=self.company, name='Operations',
        )
        # Approving a LeaveRequest fixture (LeaveBreakdownTests) sends a notification email
        # that dereferences employee_designation.title unconditionally, so every test
        # employee needs one even though nothing here asserts on it.
        self.designation = Designation.objects.create(
            company=self.company, title='Tester',
        )
        AttendanceSettings.objects.create(
            company=self.company, tracking_methods=['manual'],
            working_days=['sunday', 'monday', 'tuesday', 'wednesday', 'thursday'],
            standard_work_hours=Decimal('8.00'),
        )
        self.settings = PayrollSettings.objects.create(
            company=self.company, payroll_frequency='MONTHLY', currency='BDT',
            pay_period_start_day=1, pay_period_end_day=31, default_payment_date=5,
            standard_working_hours_per_day=8, overtime_multiplier=Decimal('1.5'),
            tax_calculation_enabled=False, fiscal_start=date(2024, 7, 1),
            fiscal_end=date(2025, 6, 30),
        )

        # The canonical weekly-off row is company-wide: location is left NULL. That is
        # exactly the shape payroll's old resolver could not match.
        self.weekly_off = Holiday.objects.create(
            company=self.company, name='Weekly Holidays', is_recurring_weekly=True,
            non_working_days='friday,saturday',
        )

        # January 2025: 31 days, starts on a Wednesday.
        # 8 weekend days (3rd, 4th, 10th, 11th, 17th, 18th, 24th, 25th, 31st -> Fri 3,
        # Sat 4, Fri 10, Sat 11, Fri 17, Sat 18, Fri 24, Sat 25, Fri 31 = 9).
        self.period = PayPeriod.objects.create(
            company=self.company, period_name='January 2025', start_date=date(2025, 1, 1),
            end_date=date(2025, 1, 31), payment_date=date(2025, 2, 5), status='OPEN',
        )
        self.structure = SalaryStructure.objects.create(
            company=self.company, structure_name='Standard',
            base_salary=Decimal('30000.00'), is_active=True,
        )
        self.employee = self._employee('EMP-1')

    # -- fixture helpers --------------------------------------------------

    def _employee(self, employee_id, joining=date(2024, 1, 1), **kwargs):
        employee = EmployeeBasicInformation.objects.create(
            employee_id=employee_id, employee_first_name=employee_id,
            employee_last_name='Tester', employee_company=self.company,
            employee_department=self.department, employee_working_location=self.location,
            employee_designation=self.designation,
            employee_status='Active', employee_joining_date=joining, **kwargs
        )
        EmployeeSalaryStructure.objects.create(
            employee=employee, salary_structure=self.structure,
            effective_from=date(2024, 1, 1), is_active=True,
        )
        return employee

    def _record(self, employee, day, status):
        return AttendanceRecord.objects.create(
            employee=employee, date=date(2025, 1, day), status=status,
            check_in_method='manual', check_out_method='manual',
            check_in_location='', check_out_location='',
        )

    def _weekend_count(self, start, end):
        """Fridays and Saturdays in an inclusive range, counted independently."""
        total = 0
        cursor = start
        while cursor <= end:
            if cursor.weekday() in (4, 5):   # Friday, Saturday
                total += 1
            cursor += timedelta(days=1)
        return total

    def assertDaysReconcile(self, data):
        self.assertEqual(
            data['total_working_days'] + data['weekly_holidays']
            + data['special_holidays'] + data['unpaid_days'],
            data['total_days_in_the_month'],
            f"days do not add up to the period: {data}",
        )
        self.assertEqual(
            data['days_present'] + data['days_late'] + data['days_half_day']
            + data['days_on_leave'] + data['days_absent'] + data['days_unrecorded'],
            data['total_working_days'],
            f"attendance does not add up to the working days: {data}",
        )
        self.assertEqual(
            sum(data['leave_breakdown'].values()),
            data['days_on_leave'],
            f"leave breakdown does not add up to the leave days: {data}",
        )


class WorkingDayCountTests(WorkingDataTestCase):

    def test_weekly_offs_are_holidays_not_working_days(self):
        data = PayrollUtils._calculate_working_data(self.employee, self.period)

        weekends = self._weekend_count(date(2025, 1, 1), date(2025, 1, 31))
        self.assertEqual(data['weekly_holidays'], weekends)
        self.assertEqual(data['total_working_days'], 31 - weekends)
        self.assertEqual(data['total_days_in_the_month'], 31)
        self.assertDaysReconcile(data)

    def test_a_company_wide_holiday_applies_to_an_employee_who_has_a_location(self):
        """The regression that made every payslip report zero holidays.

        The old resolver filtered ``location=employee.employee_working_location``, so a
        company-wide row (location NULL) matched nobody and the day fell through to absent.
        """
        Holiday.objects.create(
            company=self.company, name='National Day', date=date(2025, 1, 7),
        )

        data = PayrollUtils._calculate_working_data(self.employee, self.period)

        self.assertEqual(data['special_holidays'], 1)
        weekends = self._weekend_count(date(2025, 1, 1), date(2025, 1, 31))
        self.assertEqual(data['total_working_days'], 31 - weekends - 1)
        self.assertDaysReconcile(data)

    def test_an_employee_specific_weekly_off_is_counted(self):
        EmployeeSpecificHoliday.objects.create(
            employee=self.employee, holiday_days=['wednesday'],
        )

        data = PayrollUtils._calculate_working_data(self.employee, self.period)

        wednesdays = sum(
            1 for offset in range(31)
            if (date(2025, 1, 1) + timedelta(days=offset)).weekday() == 2
        )
        weekends = self._weekend_count(date(2025, 1, 1), date(2025, 1, 31))
        self.assertEqual(data['weekly_holidays'], weekends + wednesdays)
        self.assertDaysReconcile(data)

    def test_attendance_records_are_counted_by_status(self):
        self._record(self.employee, 1, AttendanceStatus.PRESENT)
        self._record(self.employee, 2, AttendanceStatus.LATE)
        self._record(self.employee, 6, AttendanceStatus.HALF_DAY)
        self._record(self.employee, 7, AttendanceStatus.ON_LEAVE)
        self._record(self.employee, 8, AttendanceStatus.ABSENT)

        data = PayrollUtils._calculate_working_data(self.employee, self.period)

        self.assertEqual(data['days_late'], 1)
        self.assertEqual(data['days_half_day'], 1)
        self.assertEqual(data['days_on_leave'], 1)
        self.assertEqual(data['days_absent'], 1)
        # Present is the remainder *of the recorded days*: the one explicit present
        # record, and nothing else. The working days with no record at all are not
        # present - nobody said this employee was there on any of them.
        self.assertEqual(data['days_present'], 1)
        self.assertEqual(data['days_unrecorded'], data['total_working_days'] - 5)
        self.assertDaysReconcile(data)

    def test_a_period_with_no_attendance_data_is_neither_present_nor_absent(self):
        """Pay is deducted on evidence, and attendance is claimed on evidence too.

        Deriving absent as the remainder marked every working day absent for anyone the
        sync had not covered, and the cap in get_employee_salary_for_the_month then took
        a full month's pay off them - so absent stays 0 here, and that protection is what
        this half of the assertion guards.

        Deriving *present* as the remainder had the opposite failure: a month the sync
        never ran for reported every employee present for every working day, on no
        records whatsoever. Those days are `days_unrecorded` now - claimed by neither
        side, so the record stops asserting an attendance nobody took.

        What they *cost* is a separate question, and the company's to answer: the
        `unrecorded` attendance rule prices them, seeded at full pay so the default is
        unchanged. See `UnrecordedDayPricingTests`.
        """
        data = PayrollUtils._calculate_working_data(self.employee, self.period)

        self.assertEqual(data['days_absent'], 0)
        self.assertEqual(data['days_present'], 0)
        self.assertEqual(data['days_unrecorded'], data['total_working_days'])
        self.assertDaysReconcile(data)

    def test_a_record_on_a_holiday_does_not_consume_a_working_day(self):
        # 3 January 2025 is a Friday - a weekly off.
        self._record(self.employee, 3, AttendanceStatus.ABSENT)

        data = PayrollUtils._calculate_working_data(self.employee, self.period)

        weekends = self._weekend_count(date(2025, 1, 1), date(2025, 1, 31))
        self.assertEqual(data['weekly_holidays'], weekends)
        self.assertDaysReconcile(data)

    def test_absent_can_never_exceed_the_working_days(self):
        """The shape of the 77-day bug, stated directly."""
        for day in (1, 2, 6, 7, 8, 9, 13):
            self._record(self.employee, day, AttendanceStatus.ABSENT)

        data = PayrollUtils._calculate_working_data(self.employee, self.period)

        self.assertEqual(data['days_absent'], 7)
        self.assertLessEqual(data['days_absent'], data['total_working_days'])
        self.assertDaysReconcile(data)

    def test_an_exchanged_leave_counts_as_a_day_worked(self):
        self._record(self.employee, 1, AttendanceStatus.EXCHANGED_LEAVE)

        data = PayrollUtils._calculate_working_data(self.employee, self.period)

        self.assertEqual(data['days_absent'], 0)
        # Exchanged leave has no counter of its own, so it still lands in the present
        # remainder - `counts_for_rules` subtracts it back out from `status_counts`.
        self.assertEqual(data['days_present'], 1)
        self.assertEqual(data['days_unrecorded'], data['total_working_days'] - 1)
        self.assertDaysReconcile(data)


class LeaveBreakdownTests(WorkingDataTestCase):
    """``leave_breakdown`` must always sum to ``days_on_leave``.

    That identity is what the payroll record sheet validates a row against, and before this
    it almost never held: the breakdown summed ``LeaveRequest.leave_days`` over requests
    *contained* by the pay period, so a leave crossing a month boundary vanished from both
    months while attendance still counted its days, and a request's weekends and its days in
    other months were added to whichever month did keep it.
    """

    def setUp(self):
        super().setUp()
        from service_leave_management.models import CompanyLeavePolicy

        self.casual = CompanyLeavePolicy.objects.create(
            company=self.company, leave_type='Casual Leave', leave_days_per_year=10,
            is_paid=True,
        )
        self.medical = CompanyLeavePolicy.objects.create(
            company=self.company, leave_type='Medical Leave', leave_days_per_year=14,
            is_paid=True,
        )

    def _leave(self, start, end, policy=None, status='Approved', employee=None):
        """An approved LeaveRequest row, without the application's approval workflow.

        ``LeaveRequest.save()`` sends a notification email and creates approval records
        against a signatory layer - real application behaviour, but no part of what
        ``_calculate_leave_breakdown`` reads, and standing up a signatory layer just to
        create a fixture row would test the approval workflow instead of the breakdown.
        ``bulk_create`` writes the row directly, bypassing ``save()`` and its side effects.
        """
        from service_leave_management.models import LeaveRequest

        request = LeaveRequest(
            employee=employee or self.employee,
            leave_policy=policy or self.casual,
            leave_start_date=start, leave_end_date=end,
            leave_days=(end - start).days + 1, status=status,
        )
        LeaveRequest.objects.bulk_create([request])
        return request

    def test_a_leave_straddling_the_period_start_is_counted_for_its_own_days(self):
        """The TCL10051 case: 31 Dec -> 1 Jan, one day of which lands in this period.

        The old containment filter dropped the request from January because it started in
        December, so attendance reported a leave day that appeared in no leave column and
        the row read one day short of the month.
        """
        self._leave(date(2024, 12, 31), date(2025, 1, 1))
        self._record(self.employee, 1, AttendanceStatus.ON_LEAVE)

        data = PayrollUtils._calculate_working_data(self.employee, self.period)

        self.assertEqual(data['days_on_leave'], 1)
        self.assertEqual(data['leave_breakdown']['Casual Leave'], 1)
        self.assertDaysReconcile(data)

    def test_a_leave_straddling_the_period_end_is_counted_for_its_own_days(self):
        # 30 Jan (Thursday) is a working day; 31 Jan is a Friday weekly off, and 1 Feb is
        # outside the period entirely. Only one day of the three belongs here.
        self._leave(date(2025, 1, 30), date(2025, 2, 1))
        self._record(self.employee, 30, AttendanceStatus.ON_LEAVE)

        data = PayrollUtils._calculate_working_data(self.employee, self.period)

        self.assertEqual(data['days_on_leave'], 1)
        self.assertEqual(data['leave_breakdown']['Casual Leave'], 1)
        self.assertDaysReconcile(data)

    def test_leave_on_a_weekly_off_is_not_counted_as_a_leave_day(self):
        """3 January 2025 is a Friday. It is a holiday, and cannot also be a leave day.

        The old code added ``leave_days`` regardless of whether the day was worked, so a
        weekend inside a leave request was counted once as a holiday and once as leave.
        """
        self._leave(date(2025, 1, 3), date(2025, 1, 3))
        self._record(self.employee, 3, AttendanceStatus.ON_LEAVE)

        data = PayrollUtils._calculate_working_data(self.employee, self.period)

        self.assertEqual(data['days_on_leave'], 0)
        self.assertEqual(data['leave_breakdown']['Casual Leave'], 0)
        self.assertDaysReconcile(data)

    def test_a_multi_week_request_contributes_only_its_working_days(self):
        # 6 Jan (Mon) - 16 Jan (Thu): 11 calendar days containing 4 weekly offs
        # (10th, 11th Fri/Sat and... only 10 and 11 fall inside), so 9 working days.
        self._leave(date(2025, 1, 6), date(2025, 1, 16), policy=self.medical)
        for day in (6, 7, 8, 9, 13, 14, 15, 16):
            self._record(self.employee, day, AttendanceStatus.ON_LEAVE)

        data = PayrollUtils._calculate_working_data(self.employee, self.period)

        self.assertEqual(data['days_on_leave'], 8)
        self.assertEqual(data['leave_breakdown']['Medical Leave'], 8)
        self.assertEqual(data['leave_breakdown']['Casual Leave'], 0)
        self.assertDaysReconcile(data)

    def test_an_on_leave_day_no_request_explains_becomes_unspecified_leave(self):
        """Attendance says ON_LEAVE, no approved request covers it.

        Dropping the day is what broke the identity, so it is named instead: the day is
        real, only its classification is missing.
        """
        self._record(self.employee, 6, AttendanceStatus.ON_LEAVE)

        data = PayrollUtils._calculate_working_data(self.employee, self.period)

        self.assertEqual(data['days_on_leave'], 1)
        self.assertEqual(data['leave_breakdown'][PayrollUtils.UNSPECIFIED_LEAVE], 1)
        self.assertDaysReconcile(data)

    def test_a_rejected_request_does_not_classify_the_day(self):
        self._leave(date(2025, 1, 6), date(2025, 1, 6), status='Rejected')
        self._record(self.employee, 6, AttendanceStatus.ON_LEAVE)

        data = PayrollUtils._calculate_working_data(self.employee, self.period)

        self.assertEqual(data['leave_breakdown']['Casual Leave'], 0)
        self.assertEqual(data['leave_breakdown'][PayrollUtils.UNSPECIFIED_LEAVE], 1)
        self.assertDaysReconcile(data)

    def test_overlapping_requests_do_not_count_a_day_twice(self):
        self._leave(date(2025, 1, 6), date(2025, 1, 8))
        self._leave(date(2025, 1, 7), date(2025, 1, 9), policy=self.medical)
        for day in (6, 7, 8, 9):
            self._record(self.employee, day, AttendanceStatus.ON_LEAVE)

        data = PayrollUtils._calculate_working_data(self.employee, self.period)

        self.assertEqual(data['days_on_leave'], 4)
        self.assertDaysReconcile(data)

    def test_leave_before_joining_is_not_counted(self):
        joiner = self._employee('EMP-LV-JOIN', joining=date(2025, 1, 16))
        self._leave(date(2025, 1, 6), date(2025, 1, 8), employee=joiner)

        data = PayrollUtils._calculate_working_data(joiner, self.period)

        self.assertEqual(data['days_on_leave'], 0)
        self.assertEqual(data['leave_breakdown']['Casual Leave'], 0)
        self.assertDaysReconcile(data)

    def test_every_active_policy_is_seeded_so_the_sheet_columns_stay_stable(self):
        data = PayrollUtils._calculate_working_data(self.employee, self.period)

        self.assertEqual(
            set(data['leave_breakdown']), {'Casual Leave', 'Medical Leave'},
        )
        self.assertDaysReconcile(data)


class LeaveBreakdownReconciliationTests(WorkingDataTestCase):
    """``_reconcile_leave_breakdown`` keeps the identity after a manual edit.

    The record sheet lets an operator set ``days_on_leave`` by hand. The breakdown behind it
    is derived from attendance and cannot follow, so the difference has to go somewhere
    visible rather than being left to break the row.
    """

    def test_an_increase_lands_in_unspecified_leave(self):
        result = PayrollUtils._reconcile_leave_breakdown({'Casual Leave': 2}, 5)

        self.assertEqual(result[PayrollUtils.UNSPECIFIED_LEAVE], 3)
        self.assertEqual(sum(result.values()), 5)

    def test_a_decrease_is_taken_from_unspecified_leave_first(self):
        result = PayrollUtils._reconcile_leave_breakdown(
            {'Casual Leave': 2, PayrollUtils.UNSPECIFIED_LEAVE: 3}, 3,
        )

        self.assertEqual(result[PayrollUtils.UNSPECIFIED_LEAVE], 1)
        self.assertEqual(result['Casual Leave'], 2)
        self.assertEqual(sum(result.values()), 3)

    def test_classified_types_are_trimmed_once_unspecified_runs_out(self):
        result = PayrollUtils._reconcile_leave_breakdown(
            {'Casual Leave': 2, 'Medical Leave': 2, PayrollUtils.UNSPECIFIED_LEAVE: 1}, 1,
        )

        self.assertEqual(sum(result.values()), 1)
        self.assertEqual(result[PayrollUtils.UNSPECIFIED_LEAVE], 0)

    def test_a_breakdown_that_already_agrees_is_left_alone(self):
        breakdown = {'Casual Leave': 2, 'Medical Leave': 0}

        self.assertEqual(PayrollUtils._reconcile_leave_breakdown(breakdown, 2), breakdown)


class FuturePayPeriodTests(WorkingDataTestCase):
    """The 77-day regression.

    The old "days not yet reached" loop ran from ``today + 1`` to the period end rather
    than from the period start, so a pay period in the future accrued one absent day for
    every working day between *now* and the period end - including every day before the
    period had begun. Two months out on a five-day week that is far more days than the
    period contains.
    """

    def test_a_future_pay_period_cannot_exceed_its_own_length(self):
        future_start = date.today() + timedelta(days=60)
        period = PayPeriod.objects.create(
            company=self.company, period_name='Future', start_date=future_start,
            end_date=future_start + timedelta(days=29),
            payment_date=future_start + timedelta(days=34), status='OPEN',
        )

        data = PayrollUtils._calculate_working_data(self.employee, period)

        self.assertEqual(data['total_days_in_the_month'], 30)
        self.assertLessEqual(data['days_absent'], data['total_working_days'])
        self.assertLessEqual(data['days_absent'], 30)
        self.assertDaysReconcile(data)


class EmploymentWindowTests(WorkingDataTestCase):

    def test_days_before_joining_are_unpaid_not_absent(self):
        joiner = self._employee('EMP-JOIN', joining=date(2025, 1, 16))

        data = PayrollUtils._calculate_working_data(joiner, self.period)

        # Calendar days, not working days: the daily rate this is prorated at is
        # salary / 30 (or / period length), so counting only the working days before
        # joining would pay a mid-month joiner for the weekends before they existed.
        # A holiday outside the paid window is not a paid holiday either.
        self.assertEqual(data['unpaid_days'], 15)
        self.assertEqual(data['weekly_holidays'],
                         self._weekend_count(date(2025, 1, 16), date(2025, 1, 31)))
        self.assertEqual(data['days_absent'], 0)
        self.assertDaysReconcile(data)

    def test_days_after_exit_are_unpaid_not_absent(self):
        leaver = self._employee(
            'EMP-EXIT', employee_termination_date=date(2025, 1, 15),
        )

        data = PayrollUtils._calculate_working_data(leaver, self.period)

        # The exit date is the first day gone, so the 14th is the last paid day and the
        # 15th onwards is unpaid.
        self.assertEqual(data['unpaid_days'], 17)
        self.assertEqual(data['weekly_holidays'],
                         self._weekend_count(date(2025, 1, 1), date(2025, 1, 14)))
        self.assertDaysReconcile(data)

    def test_every_exit_field_ends_employment_the_day_before(self):
        for field in ('employee_termination_date', 'employee_resigned_date',
                      'employee_retired_date', 'employee_inactive_date'):
            with self.subTest(field=field):
                leaver = self._employee(f'EMP-{field[9:13]}', **{field: date(2025, 1, 15)})

                data = PayrollUtils._calculate_working_data(leaver, self.period)

                self.assertEqual(data['unpaid_days'], 17)
                self.assertDaysReconcile(data)

    def test_absence_on_the_exit_date_is_not_counted(self):
        # The TCL17010 case: worked the 5th-8th, resigned on the 9th, and the sync wrote
        # an absent row for the 9th. The 9th is the first day gone, not a missed day.
        leaver = self._employee('EMP-RESIGN', employee_resigned_date=date(2025, 1, 9))
        # 1-9 Jan: Wed 1, Thu 2, (Fri 3, Sat 4 off), Sun 5, Mon 6, Tue 7, Wed 8, Thu 9.
        for day in (1, 2, 5, 6, 7, 8):
            self._record(leaver, day, AttendanceStatus.PRESENT)
        self._record(leaver, 9, AttendanceStatus.ABSENT)

        data = PayrollUtils._calculate_working_data(leaver, self.period)

        self.assertEqual(data['total_working_days'], 6)
        self.assertEqual(data['days_present'], 6)
        self.assertEqual(data['days_absent'], 0)
        self.assertEqual(data['unpaid_days'], 23)
        self.assertDaysReconcile(data)

    def test_leaving_on_the_period_start_is_not_employed_in_it(self):
        leaver = self._employee('EMP-START', employee_resigned_date=date(2025, 1, 1))

        self.assertFalse(is_employed_during(leaver, self.period))
        data = PayrollUtils._calculate_working_data(leaver, self.period)
        self.assertEqual(data['total_working_days'], 0)
        self.assertEqual(data['unpaid_days'], 31)

    def test_leaving_the_day_after_the_period_start_pays_one_day(self):
        leaver = self._employee('EMP-ONE', employee_resigned_date=date(2025, 1, 2))

        self.assertTrue(is_employed_during(leaver, self.period))
        self.assertEqual(get_paid_window(leaver, self.period), (date(2025, 1, 1), date(2025, 1, 1)))
        self.assertTrue(
            annotate_exit_date(EmployeeBasicInformation.objects.filter(pk=leaver.pk))
            .filter(employment_overlap_filter(self.period)).exists()
        )

    def test_someone_not_employed_at_all_gets_a_fully_unpaid_period(self):
        outsider = self._employee('EMP-LATE', joining=date(2025, 6, 1))

        data = PayrollUtils._calculate_working_data(outsider, self.period)

        self.assertEqual(data['total_working_days'], 0)
        self.assertEqual(data['days_absent'], 0)
        self.assertEqual(data['unpaid_days'], 31)
        self.assertDaysReconcile(data)


class AttendanceDeductionTests(WorkingDataTestCase):
    """``get_employee_salary_for_the_month`` turns the day counts into money."""

    def setUp(self):
        super().setUp()
        self.run = PayrollRun.objects.create(
            company=self.company, pay_period=self.period, run_name='Run', status='DRAFT',
        )

    def _line_items(self, working_data):
        return get_employee_salary_for_the_month(
            self.employee, working_data, False, self.run,
        )['line_items']

    def test_the_deduction_is_capped_at_the_divisor(self):
        """A bad absent count must not deduct more than a month's pay.

        There was no cap at all: 77 absent days against a 30-day divisor deducted ~257%
        of salary and printed "absent for 77 days out of 30 working days".
        """
        result = self._line_items({'days_absent': 77, 'days_late': 0, 'unpaid_days': 0})

        # use_fixed_30_days defaults to True: 30000 / 30 = 1000 a day, 30 days maximum.
        self.assertEqual(
            result['total_salary_deduction_due_to_late_and_absent'],
            Decimal('30000'),
        )

    def test_unpaid_days_are_a_separate_line_item_from_absence(self):
        result = self._line_items({'days_absent': 2, 'days_late': 0, 'unpaid_days': 15})

        descriptions = [item['description'] for item in result['line_items']]
        self.assertIn('Unpaid Days (Not Employed)', descriptions)
        self.assertIn('Absent Deduction', descriptions)
        self.assertEqual(
            result['total_salary_deduction_due_to_late_and_absent'],
            Decimal('17000'),   # (15 + 2) days x 1000
        )

    def test_unpaid_days_are_settled_before_absence_when_the_cap_binds(self):
        result = self._line_items({'days_absent': 40, 'days_late': 0, 'unpaid_days': 25})

        by_description = {i['description']: i['amount'] for i in result['line_items']}
        self.assertEqual(by_description['Unpaid Days (Not Employed)'], Decimal('25000'))
        self.assertEqual(by_description['Absent Deduction'], Decimal('5000'))
        self.assertEqual(
            result['total_salary_deduction_due_to_late_and_absent'],
            Decimal('30000'),
        )

    def test_no_deduction_when_nothing_is_missing(self):
        result = self._line_items({'days_absent': 0, 'days_late': 0, 'unpaid_days': 0})

        self.assertEqual(result['line_items'], [])
        self.assertEqual(
            result['total_salary_deduction_due_to_late_and_absent'], Decimal('0.00'),
        )


class UnrecordedDayPricingTests(WorkingDataTestCase):
    """What a working day with no attendance record costs.

    The bucket used to be unpriceable rather than free: it was deliberately kept out of
    ``attendance_rules.counts_for_rules``, so no rule could reach it and a pay period the
    attendance sync never covered paid a full month on no evidence at all - with no way
    for a company to decide otherwise. It is now a real rule status, seeded at full pay,
    so the default is exactly the old behaviour and the choice belongs to the company.
    """

    def setUp(self):
        super().setUp()
        self.run = PayrollRun.objects.create(
            company=self.company, pay_period=self.period, run_name='Run', status='DRAFT',
        )

    def _line_items(self, working_data):
        return get_employee_salary_for_the_month(
            self.employee, working_data, False, self.run,
        )['line_items']

    def _set_unrecorded_pay_percentage(self, percentage):
        """Point the seeded company-wide rule at a different pay percentage."""
        AttendancePayrollRule.objects.filter(
            company=self.company, status=AttendancePayrollRule.STATUS_UNRECORDED,
            location__isnull=True, department__isnull=True,
        ).update(pay_percentage=Decimal(str(percentage)))

    def test_the_rule_is_seeded_at_full_pay(self):
        """The default has to be free, or this change would move every stored payslip."""
        rule = AttendancePayrollRule.objects.get(
            company=self.company, status=AttendancePayrollRule.STATUS_UNRECORDED,
            location__isnull=True, department__isnull=True,
        )

        self.assertEqual(rule.pay_percentage, Decimal('100.00'))
        self.assertTrue(rule.is_active)
        self.assertEqual(rule.mode, AttendancePayrollRule.MODE_PER_OCCURRENCE)

    def test_unrecorded_days_cost_nothing_by_default(self):
        result = self._line_items({
            'days_absent': 0, 'days_late': 0, 'unpaid_days': 0, 'days_unrecorded': 22,
        })

        self.assertEqual(result['line_items'], [])
        self.assertEqual(
            result['total_salary_deduction_due_to_late_and_absent'], Decimal('0.00'),
        )

    def test_a_company_can_make_unrecorded_days_deduct(self):
        self._set_unrecorded_pay_percentage(0)

        result = self._line_items({
            'days_absent': 0, 'days_late': 0, 'unpaid_days': 0, 'days_unrecorded': 22,
        })

        by_description = {i['description']: i['amount'] for i in result['line_items']}
        # 30000 / 30 (use_fixed_30_days) = 1000 a day.
        self.assertEqual(by_description['Unrecorded Deduction'], Decimal('22000'))
        self.assertEqual(
            result['total_salary_deduction_due_to_late_and_absent'], Decimal('22000'),
        )

    def test_a_partial_pay_percentage_deducts_the_remainder(self):
        self._set_unrecorded_pay_percentage(50)

        result = self._line_items({
            'days_absent': 0, 'days_late': 0, 'unpaid_days': 0, 'days_unrecorded': 10,
        })

        by_description = {i['description']: i['amount'] for i in result['line_items']}
        self.assertEqual(by_description['Unrecorded Deduction'], Decimal('5000'))

    def test_an_unrecorded_month_deducts_a_whole_month_and_no_more(self):
        """A future pay period, calculated before it has happened, at 0% pay.

        Every working day is unrecorded, so the deduction is the whole month's salary and
        the cap in ``get_employee_salary_for_the_month`` is what stops it exceeding that.
        This is the December-2026 case: without the rule the run paid full gross for a
        month nobody had worked yet.
        """
        self._set_unrecorded_pay_percentage(0)
        data = PayrollUtils._calculate_working_data(self.employee, self.period)
        self.assertEqual(data['days_unrecorded'], data['total_working_days'])

        result = self._line_items(data)

        self.assertEqual(
            result['total_salary_deduction_due_to_late_and_absent'],
            Decimal('22000'),   # 22 working days x 1000, under the 30-day cap
        )

    def test_recording_attendance_shrinks_the_deduction(self):
        """The deduction is a claim about missing evidence, so evidence must clear it."""
        self._set_unrecorded_pay_percentage(0)
        # 5-9 January 2025 is Sunday to Thursday - five working days. The 10th is a
        # Friday, and a record on a weekly off would not consume a working day at all.
        for day in (5, 6, 7, 8, 9):
            self._record(self.employee, day, AttendanceStatus.PRESENT)

        data = PayrollUtils._calculate_working_data(self.employee, self.period)
        result = self._line_items(data)

        # 5 of the 22 working days now have a record, so 17 are left unrecorded.
        self.assertEqual(data['days_unrecorded'], 17)
        self.assertEqual(
            result['total_salary_deduction_due_to_late_and_absent'], Decimal('17000'),
        )

    def test_unrecorded_and_absent_are_priced_separately(self):
        """Both buckets bill, and neither absorbs the other's days."""
        self._set_unrecorded_pay_percentage(0)

        result = self._line_items({
            'days_absent': 3, 'days_late': 0, 'unpaid_days': 0, 'days_unrecorded': 5,
        })

        by_description = {i['description']: i['amount'] for i in result['line_items']}
        self.assertEqual(by_description['Absent Deduction'], Decimal('3000'))
        self.assertEqual(by_description['Unrecorded Deduction'], Decimal('5000'))
        self.assertEqual(
            result['total_salary_deduction_due_to_late_and_absent'], Decimal('8000'),
        )
