"""
A pay period calculated after an increment has landed is paid the salary of that period.

Applying an increment or appraisal (salary_appraisal/tasks.py) overwrites the employee's one
salary assignment in place: the salary and `effective_from` both move to the new values. So
when October is calculated on 3 November, the day an increment takes effect, the assignment
no longer covers October at all, and the employee was dropped from the run as having no
salary structure. `get_salary_structure_for_period` now rebuilds October's salary from the
SalaryChangeHistory row the increment left behind.
"""

from datetime import date
from decimal import Decimal

from django.test import TestCase

from attendance.models import AttendanceSettings
from business_company.models import Company, CompanyDepartment, CompanyLocation
from employee.models import EmployeeBasicInformation
from salary_appraisal.models import SalaryChangeHistory
from service_payroll.models import (
    EmployeeSalaryStructure, PayPeriod, PayrollRun, PayrollSettings, SalaryStructure,
)
from service_payroll.utils.utils_payroll.employment_period import (
    get_salary_structure_for_period, validate_employees_for_pay_period,
)
from service_payroll.utils.utils_payroll.utils_payroll import PayrollUtils


class SalaryPeriodHistoryTestCase(TestCase):
    """One company, one salaried employee on 40,000 since 2026, monthly periods."""

    def setUp(self):
        self.company = Company.objects.create(
            name='Increment Co', short_name='INC', company_type='LLC',
            email='inc@test.com', status='ACTIVE',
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
        # SalaryChangeHistory.save reads the company's fiscal year off these.
        self.settings = PayrollSettings.objects.create(
            company=self.company, payroll_frequency='MONTHLY', currency='BDT',
            pay_period_start_day=1, pay_period_end_day=31, default_payment_date=5,
            standard_working_hours_per_day=8, overtime_multiplier=Decimal('1.5'),
            tax_calculation_enabled=False, fiscal_start=date(2026, 7, 1),
            fiscal_end=date(2027, 6, 30),
        )
        self.structure = SalaryStructure.objects.create(
            company=self.company, structure_name='Standard',
            base_salary=Decimal('30000.00'), is_active=True,
        )
        self.employee = EmployeeBasicInformation.objects.create(
            employee_id='EMP-1', employee_first_name='EMP-1', employee_last_name='Tester',
            employee_company=self.company, employee_department=self.department,
            employee_working_location=self.location, employee_status='Active',
            employee_joining_date=date(2026, 1, 1),
        )
        self.assignment = EmployeeSalaryStructure.objects.create(
            employee=self.employee, salary_structure=self.structure,
            custom_base_salary=Decimal('40000.00'), effective_from=date(2026, 1, 1),
            is_active=True,
        )

        self.august = self._period('August 2026', date(2026, 8, 1), date(2026, 8, 31))
        self.october = self._period('October 2026', date(2026, 10, 1), date(2026, 10, 31))
        self.november = self._period('November 2026', date(2026, 11, 1), date(2026, 11, 30))

    # -- fixture helpers --------------------------------------------------

    def _period(self, name, start, end):
        return PayPeriod.objects.create(
            company=self.company, period_name=name, start_date=start, end_date=end,
            payment_date=end, status='OPEN',
        )

    def _apply_increment(self, final_salary, effective_from, final_structure=None):
        """What apply_salary_increment / apply_appraisal do to the assignment and history."""
        current_structure = self.assignment.salary_structure
        current_salary = self.assignment.salary_amount
        final_structure = final_structure or current_structure

        self.assignment.salary_structure = final_structure
        self.assignment.custom_base_salary = Decimal(final_salary)
        self.assignment.custom_hourly_rate = None
        self.assignment.effective_from = effective_from
        self.assignment.save()

        SalaryChangeHistory(
            employee=self.employee,
            current_salary=current_salary, current_salary_structure=current_structure,
            final_salary=Decimal(final_salary), final_salary_structure=final_structure,
            effective_from=effective_from,
        ).save()

    # -- tests ------------------------------------------------------------

    def test_period_before_the_increment_gets_the_old_salary(self):
        self._apply_increment('60000.00', date(2026, 11, 3))

        october = get_salary_structure_for_period(self.employee, self.october)
        self.assertIsNotNone(october)
        self.assertIsNone(october.pk)
        self.assertEqual(october.salary_type, ('BASE_SALARY', Decimal('40000.00')))
        self.assertEqual(october.salary_amount, Decimal('40000.00'))
        self.assertEqual(october.effective_to, date(2026, 11, 2))

        november = get_salary_structure_for_period(self.employee, self.november)
        self.assertEqual(november.pk, self.assignment.pk)
        self.assertEqual(november.salary_amount, Decimal('60000.00'))

    def test_each_period_gets_the_salary_in_force_at_the_time(self):
        self._apply_increment('50000.00', date(2026, 9, 1))
        self._apply_increment('60000.00', date(2026, 11, 3))

        self.assertEqual(
            get_salary_structure_for_period(self.employee, self.august).salary_amount,
            Decimal('40000.00'),
        )
        october = get_salary_structure_for_period(self.employee, self.october)
        self.assertEqual(october.salary_amount, Decimal('50000.00'))
        self.assertEqual(october.effective_from, date(2026, 9, 1))
        self.assertEqual(
            get_salary_structure_for_period(self.employee, self.november).salary_amount,
            Decimal('60000.00'),
        )

    def test_old_structure_is_restored_with_the_old_salary(self):
        senior = SalaryStructure.objects.create(
            company=self.company, structure_name='Senior',
            base_salary=Decimal('70000.00'), is_active=True,
        )
        self._apply_increment('75000.00', date(2026, 11, 3), final_structure=senior)

        october = get_salary_structure_for_period(self.employee, self.october)
        self.assertEqual(october.salary_structure, self.structure)
        self.assertEqual(october.salary_amount, Decimal('40000.00'))

    def test_hourly_structure_is_restored_as_hourly(self):
        hourly = SalaryStructure.objects.create(
            company=self.company, structure_name='Hourly',
            hourly_rate=Decimal('200.00'), is_active=True,
        )
        self.assignment.salary_structure = hourly
        self.assignment.custom_base_salary = None
        self.assignment.save()
        self._apply_increment('60000.00', date(2026, 11, 3), final_structure=self.structure)

        october = get_salary_structure_for_period(self.employee, self.october)
        salary_type, rate = october.salary_type
        self.assertEqual(salary_type, 'HOURLY_RATE')
        self.assertEqual(rate, Decimal('200.00'))

    def test_no_history_still_means_no_structure(self):
        self.assignment.effective_from = date(2026, 11, 3)
        self.assignment.save()

        self.assertIsNone(get_salary_structure_for_period(self.employee, self.october))

    def test_october_run_calculated_after_the_increment_pays_the_old_salary(self):
        self._apply_increment('60000.00', date(2026, 11, 3))

        self.assertEqual(validate_employees_for_pay_period(self.october, [self.employee]), [])

        run = PayrollRun.objects.create(
            company=self.company, pay_period=self.october, run_name='October', status='DRAFT',
        )
        run.location.set([self.location])
        run.employees.set([self.employee])
        record = PayrollUtils._calculate_employee_payroll(
            self.settings, run, self.employee,
            include_overtime=False, include_bonuses=False,
            include_loans=False, include_advances=False,
        )
        self.assertIsNotNone(record)
        record.refresh_from_db()
        self.assertEqual(record.base_salary, Decimal('40000.00'))
