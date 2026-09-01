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
        == total_working_days
"""

from datetime import date, timedelta
from decimal import Decimal

from django.test import TestCase

from attendance.models import AttendanceRecord, AttendanceSettings, AttendanceStatus
from business_company.models import Company, CompanyDepartment, CompanyLocation, Holiday
from employee.models import EmployeeBasicInformation, EmployeeSpecificHoliday
from service_payroll.models import (
    EmployeeSalaryStructure, PayPeriod, PayrollRun, PayrollSettings, SalaryStructure,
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
            + data['days_on_leave'] + data['days_absent'],
            data['total_working_days'],
            f"attendance does not add up to the working days: {data}",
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
        # Present is the remainder: the one explicit present record plus every working
        # day the sync has not covered.
        self.assertEqual(data['days_present'], data['total_working_days'] - 4)
        self.assertDaysReconcile(data)

    def test_a_period_with_no_attendance_data_is_not_all_absent(self):
        """Pay is deducted on evidence, never on the absence of evidence.

        Deriving absent as the remainder marked every working day absent for anyone the
        sync had not covered, and the cap in get_employee_salary_for_the_month then took
        a full month's pay off them.
        """
        data = PayrollUtils._calculate_working_data(self.employee, self.period)

        self.assertEqual(data['days_absent'], 0)
        self.assertEqual(data['days_present'], data['total_working_days'])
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
        self.assertEqual(data['days_present'], data['total_working_days'])
        self.assertDaysReconcile(data)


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

        # The exit date is the last paid day, so the 16th onwards is unpaid.
        self.assertEqual(data['unpaid_days'], 16)
        self.assertEqual(data['weekly_holidays'],
                         self._weekend_count(date(2025, 1, 1), date(2025, 1, 15)))
        self.assertDaysReconcile(data)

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
