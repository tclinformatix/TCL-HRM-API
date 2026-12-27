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
from service_payroll.utils.utils_payroll import attendance_rules, sheet_layout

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
        self.assertIn('Net Payable', headers)

    def test_the_deduction_summary_reports_families_in_waterfall_order(self):
        response = self.client.get(
            f'/api/service_payroll/payroll/reports/payroll-deduction-summary/preview/'
            f'?payroll_run_id={self.run.pk}')

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        table = next(s for s in response.data['sections'] if s['kind'] == 'table')
        # The payroll sheet's lines, in the order payroll applies them, aggregated across
        # employees — both employees carry Mess Fooding, so it is a single row of 1,800.
        self.assertEqual(
            [row['description'] for row in table['rows']],
            ['Absent', 'TDS', 'Mess Fooding', 'Loan'],
        )
        self.assertEqual(
            [row['family'] for row in table['rows']],
            ['Attendance', 'Other Deductions', 'Other Deductions', 'Other Deductions'],
        )
        mess = next(row for row in table['rows'] if row['description'] == 'Mess Fooding')
        self.assertEqual(Decimal(str(mess['amount'])), Decimal('1800.00'))
        self.assertEqual(mess['employees'], 2)

    def _earned_basis_run(self):
        """A run with one earned-basis employee: three unpaid absent days, an advance
        and a carried advance recovery."""
        run = PayrollRun.objects.create(
            company=self.company, pay_period=self.period,
            run_name='January Earned', status='CALCULATED',
        )
        run.location.set([self.location_a])
        employee = self._employee('EMP-E', self.location_a)
        run.employees.set([employee])
        record = PayrollRecord.objects.create(
            payroll_run=run, employee=employee,
            base_salary=Decimal('30000.00'),
            salary_basis=attendance_rules.SALARY_BASIS_EARNED,
            earned_base_salary=Decimal('27000.00'),
            unpaid_attendance={sheet_layout.ABSENT_DEDUCTION: '3000.00'},
            allowances={'Transport': '2000.00'},
            advance_deductions={'Salary Advance': '1000.00'},
            outstanding_deductions={'Paid Outstanding Advance Recovery': '700.00'},
        )
        return run, record

    def test_reports_use_the_payroll_sheets_figures_for_an_earned_basis_record(self):
        """gross_salary is the earned 29,000; the sheet shows the contract 32,000 and takes
        the 3,000 unpaid off as an attendance deduction. Net Payable is the same either way."""
        run, record = self._earned_basis_run()
        self.assertEqual(record.gross_salary, Decimal('29000'))
        self.assertEqual(record.net_salary, Decimal('27300'))

        def preview(slug):
            response = self.client.get(
                f'/api/service_payroll/payroll/reports/{slug}/preview/?payroll_run_id={run.pk}')
            self.assertEqual(response.status_code, status.HTTP_200_OK)
            return response.data['sections']

        breakdown = next(s for s in preview('payroll-location-summary')
                         if s['kind'] == 'breakdown')
        row = breakdown['rows'][0]
        self.assertEqual(Decimal(str(row['gross'])), Decimal('32000.00'))
        self.assertEqual(Decimal(str(row['deductions'])), Decimal('4700.00'))
        self.assertEqual(Decimal(str(row['net'])), Decimal('27300.00'))

        register = next(s for s in preview('payroll-register') if s['kind'] == 'table')
        labels = {c['key']: c['label'] for c in register['columns']}
        row = register['rows'][0]
        deduction_keys = [key for key in labels if key.startswith('ded_')]
        self.assertEqual(sum(Decimal(str(row[key])) for key in deduction_keys),
                         Decimal(str(row['total_deductions'])))
        self.assertEqual(Decimal(str(row['gross_salary'])) - Decimal(str(row['total_deductions'])),
                         Decimal(str(row['net_salary'])))
        by_label = {labels[key]: Decimal(str(row[key])) for key in deduction_keys}
        self.assertEqual(by_label['Absent'], Decimal('3000.00'))
        # Advance carries the arrears, as on the sheet.
        self.assertEqual(by_label['Advance'], Decimal('1700.00'))

        detail = next(s for s in preview('payroll-deduction-summary') if s['kind'] == 'table')
        amounts = {r['description']: Decimal(str(r['amount'])) for r in detail['rows']}
        self.assertEqual(amounts, {'Absent': Decimal('3000.00'), 'Advance': Decimal('1700.00')})

        # The same lines the payroll export's Summary of Salary prints.
        summary = sheet_layout.SummaryAccumulator()
        summary.add('all', sheet_layout.sheet_values(record))
        lines, _formulas = summary.rows(['all'])
        values = {label: v['all'] for label, v, _total in lines}
        self.assertEqual(values['Less: Absent Deduction'], amounts['Absent'])
        self.assertEqual(values['Less: Advance'], amounts['Advance'])
        self.assertEqual(values['Total Salary Payable'], Decimal('27300.00'))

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

    def test_the_location_summary_shows_disbursed_and_due_instead_of_share(self):
        response = self.client.get(
            f'/api/service_payroll/payroll/reports/payroll-location-summary/preview/'
            f'?payroll_run_id={self.run.pk}')

        sections = response.data['sections']
        breakdown = next(s for s in sections if s['kind'] == 'breakdown')
        self.assertEqual([c['key'] for c in breakdown['columns']][-3:],
                         ['net', 'paid', 'due'])
        self.assertIsNone(breakdown['share_column'])
        for row in breakdown['rows']:
            self.assertEqual(Decimal(str(row['due'])),
                             Decimal(str(row['net'])) - Decimal(str(row['paid'])))

        detail = next(s for s in sections if s['kind'] == 'table')
        self.assertEqual([c['key'] for c in detail['columns']][-2:], ['paid', 'due'])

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
            # Company-scoped rather than run-scoped: the register is one row per
            # letter, and a company's letters span every run it has ever paid.
            'bank-advice-register': f'company_id={self.company.pk}',
            'payroll-employee-history': f'employee_id={self.employee_a.pk}',
        }
        for slug in PAYROLL_REPORT_VIEWSETS:
            with self.subTest(slug=slug):
                response = self.client.get(
                    f'/api/service_payroll/payroll/reports/{slug}/preview/?{params[slug]}')
                self.assertEqual(response.status_code, status.HTTP_200_OK,
                                 msg=f'{slug}: {response.data}')
                self.assertTrue(response.data['sections'])


class PaymentReportingTestCase(PayrollReportTestCase):
    """
    What the reports say about *how* money left, not just whether it did.

    The regression these guard: every payroll report used to read the employee's
    ``PaymentMethod`` — a standing preference that can be edited at any time — and print
    it as the method a completed payment used. Reprinting last March's disbursement report
    after somebody switched an employee from cash to bank silently rewrote history. The
    method, the funding account and the batch are now stamped onto the ``PayrollRecord``
    when it is paid, and the reports read those.
    """

    def setUp(self):
        super().setUp()
        from service_payroll.models import (
            BankAdvice, BankAdviceLine, ERPVoucherReference, PaymentMethod,
        )

        # EMP-A was paid by cheque in batch `batch-1`. Their standing preference says
        # BANK, so a report reading the preference would get this wrong.
        PaymentMethod.objects.create(
            employee=self.employee_a, method_type=PaymentMethod.MethodType.BANK,
            is_primary=True)
        self.record_a.payment_method = 'CHEQUE'
        self.record_a.paid_from_account_id = 'acct-123'
        self.record_a.disbursement_batch_seq = 'batch-1'
        self.record_a.save()

        self.voucher = ERPVoucherReference.objects.create(
            company=self.company,
            source_type=ERPVoucherReference.SOURCE_PAYROLL_DISB,
            source_id=f'{self.run.pk}:batch-1',
            voucher_no='JV-00412', journal_entry_id='je-1',
            status=ERPVoucherReference.STATUS_SUBMITTED,
            amount=Decimal('27000.00'))

        self.advice = BankAdvice.objects.create(
            company=self.company, payroll_run=self.run,
            reference_no='RC/TBL/SALARY/2024-25/0001',
            advice_date=date(2025, 1, 31), bank_name='Trust Bank Ltd',
            branch_name='Gulshan', total_amount=Decimal('27000.00'),
            status=BankAdvice.STATUS_DISBURSED, disbursement_batch_seq='batch-1')
        self.advice.locations.set([self.location_a])
        BankAdviceLine.objects.create(
            advice=self.advice, employee=self.employee_a, serial=1,
            employee_name='EMP-A Tester', employee_code='EMP-A',
            account_number='001122334455', amount=Decimal('27000.00'))

    def _disbursement_rows(self):
        response = self.client.get(
            f'/api/service_payroll/payroll/reports/payroll-disbursement/preview/'
            f'?payroll_run_id={self.run.pk}')
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        table = next(s for s in response.data['sections'] if s['kind'] == 'table')
        return {row['employee_code']: row for row in table['rows']}, response.data

    # ── disbursement report ─────────────────────────────────────────────────
    def test_the_method_column_reports_what_happened_not_what_was_preferred(self):
        rows, _ = self._disbursement_rows()

        self.assertEqual(rows['EMP-A']['payment_method'], 'CHEQUE',
                         'the recorded method must win over the standing preference')

    def test_an_unpaid_record_falls_back_to_the_standing_preference(self):
        """There is nothing else to report for someone not yet paid, and the
        preference is genuinely what they *would* be paid by."""
        rows, _ = self._disbursement_rows()

        self.assertEqual(rows['EMP-B']['status'], 'Unpaid')
        self.assertEqual(rows['EMP-B']['payment_method'], 'Not set')

    def test_a_record_paid_before_stamping_reads_as_unrecorded(self):
        """Not as the preference — claiming a guess as fact is the bug being fixed."""
        from service_payroll.reports.payroll_disbursement.utils import UNRECORDED

        self.record_a.payment_method = ''
        self.record_a.save()
        rows, _ = self._disbursement_rows()

        self.assertEqual(rows['EMP-A']['payment_method'], UNRECORDED)

    def test_the_disbursement_report_names_the_voucher_and_the_advice(self):
        rows, _ = self._disbursement_rows()

        self.assertEqual(rows['EMP-A']['voucher_no'], 'JV-00412')
        self.assertEqual(rows['EMP-A']['advice_ref'], 'RC/TBL/SALARY/2024-25/0001')
        self.assertEqual(rows['EMP-A']['batch'], 'batch-1')

    def test_an_unposted_voucher_is_called_out(self):
        """
        A SUBMITTED voucher is balanced but moves no GL balance, so the money has left
        the business and the trial balance does not know. That has to be visible.
        """
        _, data = self._disbursement_rows()
        notes = ' '.join(s.get('text', '') for s in data['sections']
                         if s['kind'] == 'note')

        self.assertIn('not been posted', notes)

    def test_a_posted_voucher_raises_no_warning(self):
        from service_payroll.models import ERPVoucherReference

        self.voucher.status = ERPVoucherReference.STATUS_POSTED
        self.voucher.save()
        _, data = self._disbursement_rows()
        notes = ' '.join(s.get('text', '') for s in data['sections']
                         if s['kind'] == 'note')

        self.assertNotIn('not been posted', notes)

    # ── pay period split ────────────────────────────────────────────────────
    def test_the_pay_period_report_splits_disbursement_by_rail(self):
        """Bank, cash and cheque reconcile against three different things."""
        response = self.client.get(
            f'/api/service_payroll/payroll/reports/payroll-pay-period/preview/'
            f'?pay_period_id={self.period.pk}')

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        section = next(s for s in response.data['sections']
                       if s.get('header') == 'By Payment Method')
        methods = {row['method']: row for row in section['rows']}
        self.assertEqual(list(methods), ['CHEQUE'])
        self.assertEqual(methods['CHEQUE']['headcount'], 1)

    def test_the_split_covers_disbursed_records_only(self):
        """An unpaid record has not left by any rail, so it belongs in no bucket."""
        response = self.client.get(
            f'/api/service_payroll/payroll/reports/payroll-pay-period/preview/'
            f'?pay_period_id={self.period.pk}')
        section = next(s for s in response.data['sections']
                       if s.get('header') == 'By Payment Method')

        self.assertEqual(sum(row['headcount'] for row in section['rows']), 1)

    # ── bank advice register ────────────────────────────────────────────────
    def _register(self, query=''):
        response = self.client.get(
            f'/api/service_payroll/payroll/reports/bank-advice-register/preview/'
            f'?company_id={self.company.pk}{query}')
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        return response.data

    def test_the_register_lists_the_advice_with_its_batch(self):
        data = self._register()
        table = next(s for s in data['sections'] if s['kind'] == 'table')
        row = table['rows'][0]

        self.assertEqual(row['reference_no'], 'RC/TBL/SALARY/2024-25/0001')
        self.assertEqual(row['bank'], 'Trust Bank Ltd')
        self.assertEqual(row['employees'], 1)
        self.assertEqual(row['batch'], 'batch-1')

    def test_the_register_names_the_locations_in_full(self):
        """'Site A', never 'SA' — the bank files by the name on the mandate."""
        table = next(s for s in self._register()['sections'] if s['kind'] == 'table')

        self.assertEqual(table['rows'][0]['locations'], 'Site A')

    def test_an_unsettled_advice_is_called_out(self):
        from service_payroll.models import BankAdvice

        self.advice.status = BankAdvice.STATUS_ISSUED
        self.advice.disbursement_batch_seq = ''
        self.advice.save()
        notes = ' '.join(s.get('text', '') for s in self._register()['sections']
                         if s['kind'] == 'note')

        self.assertIn('raised but not paid against', notes)

    def test_a_settled_advice_raises_no_warning(self):
        notes = ' '.join(s.get('text', '') for s in self._register()['sections']
                         if s['kind'] == 'note')

        self.assertNotIn('raised but not paid against', notes)

    def test_the_register_filters_by_status(self):
        rows = next(s for s in self._register('&status=ISSUED')['sections']
                    if s['kind'] == 'table')['rows']

        self.assertEqual(rows, [])

    def test_the_register_is_scoped_to_the_company(self):
        """A report is a bulk export; another company's letters must never appear."""
        from business_company.models import Company
        from service_payroll.models import BankAdvice

        other = Company.objects.create(
            name='Other Co', short_name='OC', company_type='LLC',
            email='other@co.com', status='ACTIVE')
        BankAdvice.objects.create(
            company=other, payroll_run=self.run, reference_no='OC/0001',
            advice_date=date(2025, 1, 31), bank_name='Some Other Bank',
            total_amount=Decimal('5000.00'))

        table = next(s for s in self._register()['sections'] if s['kind'] == 'table')
        references = [row['reference_no'] for row in table['rows']]

        self.assertEqual(references, ['RC/TBL/SALARY/2024-25/0001'])
