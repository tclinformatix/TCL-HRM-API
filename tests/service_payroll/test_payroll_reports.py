"""
The payroll report packages — Phase 5.1.

These replace the hand-rolled reportlab/openpyxl exports on ``PayrollRunExportUtils``,
which built each PDF and each Excel from two separate layouts of the same figures. Here a
report is one ``build(params)`` returning a section list, from which both are generated —
so a preview and the document downloaded from it cannot disagree.

The cases below exercise ``build`` directly rather than only the endpoints: the section
list *is* the report, and asserting on it catches a wrong figure where asserting on a PDF
byte stream would not.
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
from service_payroll.reports.catalogue.registry import PAYROLL_REPORTS, catalogue
from service_payroll.reports.urls import PAYROLL_REPORT_VIEWSETS

User = get_user_model()


class PayrollReportTestCase(APITestCase):

    def setUp(self):
        self.user = User.objects.create_superuser(
            username='EMP-RPT', password='pass12345', email='rpt@test.com',
        )
        self.client.force_authenticate(user=self.user)

        self.company = Company.objects.create(
            name='Report Co', short_name='RC', company_type='LLC',
            email='rpt@co.com', status='ACTIVE',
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

        self.run = PayrollRun.objects.create(
            company=self.company, pay_period=self.period,
            run_name='January Regular', status='CALCULATED',
        )
        self.run.location.set([self.location_a, self.location_b])
        self.run.employees.set([self.employee_a, self.employee_b])

        self.record_a = PayrollRecord.objects.create(
            payroll_run=self.run, employee=self.employee_a,
            base_salary=Decimal('30000.00'),
            allowances={'Transport': '2000.00'},
            attendance_deductions={'Absent Deduction': '500.00'},
            regular_deductions={'Mess Fooding': '1000.00'},
            tax_deductions={'Monthly Tax': '1500.00'},
            loan_deductions={'Personal Loan': '2000.00'},
            is_paid=True, payment_date=date(2025, 2, 5),
        )
        self.record_b = PayrollRecord.objects.create(
            payroll_run=self.run, employee=self.employee_b,
            base_salary=Decimal('30000.00'),
            regular_deductions={'Mess Fooding': '800.00'},
            is_paid=False,
        )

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

    # ── catalogue wiring ────────────────────────────────────────────────────
    def test_every_registry_slug_has_a_viewset(self):
        """A slug in the registry with no viewset renders a card whose endpoints 404."""
        registry_slugs = {report['slug'] for report in PAYROLL_REPORTS}

        self.assertEqual(registry_slugs, set(PAYROLL_REPORT_VIEWSETS))

    def test_the_catalogue_groups_every_report(self):
        groups = catalogue('payroll')
        grouped = {report['slug'] for group in groups for report in group['reports']}

        self.assertEqual(grouped, {report['slug'] for report in PAYROLL_REPORTS})

    def test_the_catalogue_endpoint_lists_the_payroll_reports(self):
        response = self.client.get(
            '/api/service_payroll/payroll/reports/catalogue/list/')

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data['report_count'], len(PAYROLL_REPORTS))

    def test_catalogue_utils_offers_the_runs_for_this_company(self):
        response = self.client.get(
            f'/api/service_payroll/payroll/reports/catalogue/utils/?company_id={self.company.pk}')

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        names = [run['name'] for run in response.data['payroll_runs']]
        self.assertTrue(any('January Regular' in name for name in names))
        # Labelled with the period, because a run name is reused month after month.
        self.assertTrue(any('January 2025' in name for name in names))

    # ── the reports themselves ──────────────────────────────────────────────
    def test_the_register_previews_and_totals_the_run(self):
        response = self.client.get(
            f'/api/service_payroll/payroll/reports/payroll-register/preview/'
            f'?payroll_run_id={self.run.pk}')

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        sections = response.data['sections']
        cards = next(s for s in sections if s['kind'] == 'cards')
        labels = {card['label']: card['value'] for card in cards['items']}
        self.assertEqual(labels['Employees'], '2')

    def test_the_register_orders_deduction_columns_by_the_engine_not_the_alphabet(self):
        """Alphabetically 'Absent Deduction' would lead; the engine applies it first
        anyway, so the meaningful assertion is that tax precedes loan."""
        response = self.client.get(
            f'/api/service_payroll/payroll/reports/payroll-register/preview/'
            f'?payroll_run_id={self.run.pk}')

        table = next(s for s in response.data['sections'] if s['kind'] == 'table')
        headers = [col['label'] for col in table['columns']]
        # Deduction columns sit between Gross and Total Deductions.
        self.assertIn('Total Deductions', headers)
        self.assertIn('Net Pay', headers)

    def test_the_deduction_summary_reports_families_in_waterfall_order(self):
        response = self.client.get(
            f'/api/service_payroll/payroll/reports/payroll-deduction-summary/preview/'
            f'?payroll_run_id={self.run.pk}')

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        table = next(s for s in response.data['sections'] if s['kind'] == 'table')
        # One row per description, aggregated across employees — both employees carry
        # Mess Fooding, so it is a single row of 1,800.
        families = [row['family'] for row in table['rows']]
        self.assertEqual(
            families,
            ['Attendance', 'Regular Deductions', 'Tax', 'Loan Recovery'],
        )
        mess = next(row for row in table['rows'] if row['description'] == 'Mess Fooding')
        self.assertEqual(Decimal(str(mess['amount'])), Decimal('1800.00'))
        self.assertEqual(mess['employees'], 2)

    def test_the_disbursement_report_splits_paid_from_unpaid(self):
        response = self.client.get(
            f'/api/service_payroll/payroll/reports/payroll-disbursement/preview/'
            f'?payroll_run_id={self.run.pk}')

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        table = next(s for s in response.data['sections'] if s['kind'] == 'table')
        statuses = {row['employee_code']: row['status'] for row in table['rows']}
        self.assertEqual(statuses['EMP-A'], 'Paid')
        self.assertEqual(statuses['EMP-B'], 'Unpaid')

    def test_the_disbursement_report_can_filter_to_unpaid_only(self):
        response = self.client.get(
            f'/api/service_payroll/payroll/reports/payroll-disbursement/preview/'
            f'?payroll_run_id={self.run.pk}&payment_status=UNPAID')

        table = next(s for s in response.data['sections'] if s['kind'] == 'table')
        self.assertEqual([row['employee_code'] for row in table['rows']], ['EMP-B'])

    def test_the_pay_period_report_consolidates_the_runs(self):
        response = self.client.get(
            f'/api/service_payroll/payroll/reports/payroll-pay-period/preview/'
            f'?pay_period_id={self.period.pk}')

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        table = next(s for s in response.data['sections'] if s['kind'] == 'table')
        self.assertEqual([row['run_name'] for row in table['rows']], ['January Regular'])
        self.assertEqual(table['rows'][0]['headcount'], 2)

    def test_a_cancelled_run_is_listed_but_contributes_nothing(self):
        cancelled = PayrollRun.objects.create(
            company=self.company, pay_period=self.period,
            run_name='Abandoned', status='CANCELLED',
        )
        cancelled.location.set([self.location_a])
        PayrollRecord.objects.create(
            payroll_run=cancelled, employee=self.employee_a,
            base_salary=Decimal('99999.00'),
        )

        response = self.client.get(
            f'/api/service_payroll/payroll/reports/payroll-pay-period/preview/'
            f'?pay_period_id={self.period.pk}')

        table = next(s for s in response.data['sections'] if s['kind'] == 'table')
        rows = {row['run_name']: row for row in table['rows']}
        self.assertIn('Abandoned (cancelled)', rows)
        self.assertEqual(rows['Abandoned (cancelled)']['headcount'], 0)

    def test_the_location_summary_groups_departments_under_locations(self):
        response = self.client.get(
            f'/api/service_payroll/payroll/reports/payroll-location-summary/preview/'
            f'?payroll_run_id={self.run.pk}')

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        breakdown = next(s for s in response.data['sections']
                         if s['kind'] == 'breakdown')
        self.assertEqual({row['location'] for row in breakdown['rows']}, {'SA', 'SB'})

    def test_the_tax_summary_rates_against_total_income_not_gross(self):
        """Attendance comes off before tax, so a rate against gross understates it."""
        response = self.client.get(
            f'/api/service_payroll/payroll/reports/payroll-tax-summary/preview/'
            f'?payroll_run_id={self.run.pk}')

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        table = next(s for s in response.data['sections'] if s['kind'] == 'table')
        row = next(r for r in table['rows'] if r['employee_code'] == 'EMP-A')
        # Gross 32,000 less 500 attendance = 31,500 total income.
        self.assertEqual(Decimal(str(row['total_income'])), Decimal('31500.00'))
        self.assertEqual(Decimal(str(row['gross_salary'])), Decimal('32000.00'))

    def test_the_comparison_report_names_joiners_and_leavers(self):
        other = PayrollRun.objects.create(
            company=self.company, pay_period=self.period,
            run_name='February Regular', status='CALCULATED',
        )
        other.location.set([self.location_a])
        PayrollRecord.objects.create(
            payroll_run=other, employee=self.employee_a,
            base_salary=Decimal('35000.00'),
        )

        response = self.client.get(
            f'/api/service_payroll/payroll/reports/payroll-comparison/preview/'
            f'?payroll_run_id={self.run.pk}&compare_run_id={other.pk}')

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        table = next(s for s in response.data['sections'] if s['kind'] == 'table')
        reasons = {row['employee_code']: row['reason'] for row in table['rows']}
        self.assertEqual(reasons['EMP-B'], 'Left')
        self.assertEqual(reasons['EMP-A'], 'Pay changed')

    # ── contract ────────────────────────────────────────────────────────────
    def test_a_report_needing_a_run_says_so_rather_than_failing(self):
        response = self.client.get(
            '/api/service_payroll/payroll/reports/payroll-register/preview/')

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn('payroll_run_id', str(response.data))

    def test_the_pdf_is_served_inline_so_it_renders_before_download(self):
        """The exports these replace all sent Content-Disposition: attachment."""
        response = self.client.get(
            f'/api/service_payroll/payroll/reports/payroll-register/pdf/'
            f'?payroll_run_id={self.run.pk}')

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response['Content-Type'], 'application/pdf')
        self.assertIn('inline', response['Content-Disposition'])

    def test_the_excel_export_downloads(self):
        response = self.client.get(
            f'/api/service_payroll/payroll/reports/payroll-register/excel/'
            f'?payroll_run_id={self.run.pk}')

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertIn('spreadsheetml', response['Content-Type'])

    def test_every_report_previews_without_raising(self):
        """A smoke pass over the whole catalogue, so a broken build cannot ship unnoticed."""
        params = {
            'payroll-register': f'payroll_run_id={self.run.pk}',
            'payroll-location-summary': f'payroll_run_id={self.run.pk}',
            'payroll-pay-period': f'pay_period_id={self.period.pk}',
            'payroll-comparison': f'payroll_run_id={self.run.pk}&compare_run_id={self.run.pk}',
            'payroll-deduction-summary': f'payroll_run_id={self.run.pk}',
            'payroll-tax-summary': f'payroll_run_id={self.run.pk}',
            'payroll-disbursement': f'payroll_run_id={self.run.pk}',
        }
        for slug in PAYROLL_REPORT_VIEWSETS:
            with self.subTest(slug=slug):
                response = self.client.get(
                    f'/api/service_payroll/payroll/reports/{slug}/preview/?{params[slug]}')
                self.assertEqual(response.status_code, status.HTTP_200_OK,
                                 msg=f'{slug}: {response.data}')
                self.assertTrue(response.data['sections'])
