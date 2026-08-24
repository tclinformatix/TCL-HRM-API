"""
The pay-period dashboard endpoint — Phase 5.2.

Payroll had no pay-period detail page: a period was a list row and a small read-only modal,
and seeing what had happened in one meant opening each of its runs and adding them up by
eye. These cases pin the payload the new page is built from, and in particular that its
figures come from the same maths the reports use rather than a second implementation.
"""

from datetime import date
from decimal import Decimal

from django.contrib.auth import get_user_model
from rest_framework import status
from rest_framework.test import APITestCase

from attendance.models import AttendanceSettings
from business_company.models import Company, CompanyDepartment, CompanyLocation
from employee.models import EmployeeBasicInformation
from service_payroll.models import (
    EmployeeSalaryStructure, PayPeriod, PayrollRecord, PayrollRun, PayrollSettings,
    SalaryStructure,
)

User = get_user_model()


class PayPeriodDashboardTestCase(APITestCase):

    def setUp(self):
        self.user = User.objects.create_superuser(
            username='EMP-DASH', password='pass12345', email='dash@test.com',
        )
        self.client.force_authenticate(user=self.user)

        self.company = Company.objects.create(
            name='Dashboard Co', short_name='DC', company_type='LLC',
            email='dash@co.com', status='ACTIVE',
        )
        self.location_a = CompanyLocation.objects.create(
            company=self.company, name='Site A', short_name='SA',
            location_id_prefix='A', address_line1='1 A Rd', city='Dhaka', country='BD',
        )
        self.location_b = CompanyLocation.objects.create(
            company=self.company, name='Site B', short_name='SB',
            location_id_prefix='B', address_line1='2 B Rd', city='Dhaka', country='BD',
        )
        self.department = CompanyDepartment.objects.create(
            company=self.company, name='Operations',
        )
        AttendanceSettings.objects.create(
            company=self.company, tracking_methods=['manual'],
            working_days=['sunday', 'monday', 'tuesday', 'wednesday', 'thursday'],
            standard_work_hours=Decimal('8.00'),
        )
        PayrollSettings.objects.create(
            company=self.company, payroll_frequency='MONTHLY', currency='BDT',
            pay_period_start_day=1, pay_period_end_day=31, default_payment_date=5,
            standard_working_hours_per_day=8, overtime_multiplier=Decimal('1.5'),
            tax_calculation_enabled=False,
        )

        self.period = PayPeriod.objects.create(
            company=self.company, period_name='January 2025',
            start_date=date(2025, 1, 1), end_date=date(2025, 1, 31),
            payment_date=date(2025, 2, 5), status='OPEN',
        )
        self.structure = SalaryStructure.objects.create(
            company=self.company, structure_name='Standard',
            base_salary=Decimal('30000.00'), is_active=True,
        )

        self.employee_a = self._employee('EMP-A', self.location_a)
        self.employee_b = self._employee('EMP-B', self.location_b)

        self.url = f'/api/service_payroll/pay-periods/{self.period.pk}/dashboard/'

    def _employee(self, employee_id, location):
        employee = EmployeeBasicInformation.objects.create(
            employee_id=employee_id, employee_first_name=employee_id,
            employee_last_name='Tester', employee_company=self.company,
            employee_department=self.department, employee_working_location=location,
            employee_status='Active', employee_joining_date=date(2024, 1, 1),
        )
        EmployeeSalaryStructure.objects.create(
            employee=employee, salary_structure=self.structure,
            effective_from=date(2024, 1, 1), is_active=True,
        )
        return employee

    def _run(self, name, locations, status_value='CALCULATED'):
        run = PayrollRun.objects.create(
            company=self.company, pay_period=self.period,
            run_name=name, status=status_value,
        )
        run.location.set(locations)
        return run

    def _record(self, run, employee, **kwargs):
        return PayrollRecord.objects.create(
            payroll_run=run, employee=employee,
            base_salary=kwargs.pop('base_salary', Decimal('30000.00')),
            **kwargs
        )

    # ── the payload ─────────────────────────────────────────────────────────
    def test_an_empty_period_still_returns_a_payload(self):
        """A period with no runs is the normal starting state, not an error."""
        response = self.client.get(self.url)

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data['pay_period']['name'], 'January 2025')
        self.assertEqual(response.data['kpis']['employee_count'], 0)
        self.assertEqual(response.data['runs'], [])
        self.assertTrue(
            any(alert['action'] == 'create_run' for alert in response.data['alerts'])
        )

    def test_a_missing_period_is_a_404(self):
        response = self.client.get('/api/service_payroll/pay-periods/999999/dashboard/')

        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)

    def test_every_run_in_the_period_is_listed_with_its_allowed_actions(self):
        """A period legitimately holds several runs — that is why this page exists."""
        self._run('Run A', [self.location_a], 'CALCULATED')
        self._run('Run B', [self.location_b], 'DRAFT')

        response = self.client.get(self.url)

        rows = {row['run_name']: row for row in response.data['runs']}
        self.assertEqual(set(rows), {'Run A', 'Run B'})
        self.assertTrue(rows['Run A']['can_finalize'])
        self.assertFalse(rows['Run B']['can_finalize'])
        self.assertTrue(rows['Run B']['can_delete'])
        self.assertFalse(rows['Run A']['can_delete'])

    def test_the_kpis_total_every_run_in_the_period(self):
        run_a = self._run('Run A', [self.location_a])
        run_b = self._run('Run B', [self.location_b])
        self._record(run_a, self.employee_a, regular_deductions={'Mess Fooding': '1000.00'})
        self._record(run_b, self.employee_b, regular_deductions={'Mess Fooding': '500.00'})

        response = self.client.get(self.url)

        kpis = response.data['kpis']
        self.assertEqual(kpis['employee_count'], 2)
        self.assertEqual(kpis['run_count'], 2)
        self.assertEqual(Decimal(kpis['total_deductions']), Decimal('1500.00'))
        self.assertEqual(Decimal(kpis['net_pay']), Decimal('58500.00'))

    def test_a_cancelled_run_is_listed_but_not_counted(self):
        """Its records are not money that moved; counting them inflates every total."""
        run = self._run('Live', [self.location_a])
        cancelled = self._run('Cancelled', [self.location_b], 'CANCELLED')
        self._record(run, self.employee_a)
        self._record(cancelled, self.employee_b)

        response = self.client.get(self.url)

        self.assertEqual(response.data['kpis']['employee_count'], 1)
        self.assertIn('Cancelled', [row['run_name'] for row in response.data['runs']])

    def test_deductions_are_reported_by_family_in_waterfall_order(self):
        run = self._run('Run A', [self.location_a])
        self._record(
            run, self.employee_a,
            attendance_deductions={'Absent Deduction': '100.00'},
            regular_deductions={'Mess Fooding': '1000.00'},
            loan_deductions={'Personal Loan': '2000.00'},
        )

        response = self.client.get(self.url)

        families = [row['family'] for row in response.data['deductions']]
        self.assertEqual(
            families,
            ['attendance_deductions', 'regular_deductions', 'loan_deductions'],
        )
        loan_row = response.data['deductions'][2]
        self.assertEqual(Decimal(loan_row['total']), Decimal('2000.00'))
        self.assertEqual(loan_row['items'][0]['label'], 'Personal Loan')

    def test_the_location_breakdown_uses_the_short_name(self):
        run = self._run('Run A', [self.location_a, self.location_b])
        self._record(run, self.employee_a)
        self._record(run, self.employee_b)

        response = self.client.get(self.url)

        labels = {row['label'] for row in response.data['by_location']}
        self.assertEqual(labels, {'SA', 'SB'})

    def test_the_salary_location_wins_in_the_breakdown(self):
        """Payroll pays against the salary location, so the page must group by it."""
        self.employee_a.employee_salary_location = self.location_b
        self.employee_a.save()
        run = self._run('Run A', [self.location_a])
        self._record(run, self.employee_a)

        response = self.client.get(self.url)

        self.assertEqual([row['label'] for row in response.data['by_location']], ['SB'])

    def test_disbursement_splits_paid_from_unpaid_per_location(self):
        run = self._run('Run A', [self.location_a, self.location_b], 'APPROVED')
        self._record(run, self.employee_a, is_paid=True)
        self._record(run, self.employee_b, is_paid=False)

        response = self.client.get(self.url)

        rows = {row['label']: row for row in response.data['disbursement']}
        self.assertEqual(rows['SA']['paid'], 1)
        self.assertEqual(rows['SA']['unpaid'], 0)
        self.assertEqual(rows['SB']['unpaid'], 1)
        self.assertEqual(response.data['kpis']['unpaid_count'], 1)

    def test_undisbursed_approved_records_raise_an_alert(self):
        run = self._run('Run A', [self.location_a], 'APPROVED')
        self._record(run, self.employee_a, is_paid=False)

        response = self.client.get(self.url)

        self.assertTrue(
            any(alert['action'] == 'disburse' for alert in response.data['alerts'])
        )

    def test_no_future_periods_is_surfaced_as_actionable(self):
        """Pay periods are only ever created by an explicit generate call.

        A company that generated twelve a year ago and consumed them gets silently empty
        recovery forecasts everywhere, with nothing on any screen saying why.
        """
        response = self.client.get(self.url)

        alerts = {alert['action'] for alert in response.data['alerts']}
        self.assertIn('generate_periods', alerts)

    def test_a_future_period_clears_that_alert(self):
        PayPeriod.objects.create(
            company=self.company, period_name='Far Future',
            start_date=date(2099, 1, 1), end_date=date(2099, 1, 31),
            payment_date=date(2099, 2, 5), status='OPEN',
        )

        response = self.client.get(self.url)

        alerts = {alert['action'] for alert in response.data['alerts']}
        self.assertNotIn('generate_periods', alerts)

    def test_a_draft_run_is_flagged_as_uncalculated(self):
        self._run('Not Calculated', [self.location_a], 'DRAFT')

        response = self.client.get(self.url)

        self.assertTrue(
            any(alert['action'] == 'calculate' for alert in response.data['alerts'])
        )

    def test_the_endpoint_requires_authentication(self):
        self.client.logout()

        response = self.client.get(self.url)

        self.assertEqual(response.status_code, status.HTTP_401_UNAUTHORIZED)
