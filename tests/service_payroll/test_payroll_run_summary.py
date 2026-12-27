"""
The payroll run's Summary of Salary as JSON (``payroll-runs/<pk>/run-summary/``).

The records page's Summary tab reads it, and promises the same tables as page one of the run
export. Both now build the location columns and payment tables through ``run_summary``; these
pin the JSON's shape and figures, and that the Excel export's Summary sheet agrees with it.
"""

import io
from datetime import date
from decimal import Decimal

from django.contrib.auth import get_user_model
from openpyxl import load_workbook
from rest_framework import status
from rest_framework.test import APITestCase

from attendance.models import AttendanceSettings
from business_company.models import Company, CompanyDepartment, CompanyLocation
from employee.models import EmployeeBankInformation, EmployeeBasicInformation
from service_payroll.models import (
    EmployeeSalaryStructure, PayPeriod, PayrollRecord, PayrollRun, PayrollSettings,
    SalaryStructure,
)

User = get_user_model()


class PayrollRunSummaryTests(APITestCase):

    def setUp(self):
        self.user = User.objects.create_superuser(
            username='EMP-SUM', password='pass12345', email='sum@test.com',
        )
        self.client.force_authenticate(user=self.user)

        self.company = Company.objects.create(
            name='Summary Co', short_name='SC', company_type='LLC',
            email='sum@co.com', status='ACTIVE',
        )
        self.location_a = CompanyLocation.objects.create(
            company=self.company, name='Site A', short_name='SA',
            location_id_prefix='A', address_line1='1 A Rd', city='Dhaka', country='BD',
        )
        self.location_b = CompanyLocation.objects.create(
            company=self.company, name='Site B', short_name='SB',
            location_id_prefix='B', address_line1='2 B Rd', city='Dhaka', country='BD',
        )
        self.department = CompanyDepartment.objects.create(company=self.company, name='Operations')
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
        period = PayPeriod.objects.create(
            company=self.company, period_name='January 2025',
            start_date=date(2025, 1, 1), end_date=date(2025, 1, 31),
            payment_date=date(2025, 2, 5), status='OPEN',
        )
        self.structure = SalaryStructure.objects.create(
            company=self.company, structure_name='Standard',
            base_salary=Decimal('30000.00'), is_active=True,
        )

        employee_a = self._employee('EMP-A', self.location_a)
        employee_b = self._employee('EMP-B', self.location_b)
        EmployeeBankInformation.objects.create(
            employee_id=employee_a, bank_name='City Bank', account_number='123',
        )

        self.run = PayrollRun.objects.create(
            company=self.company, pay_period=period,
            run_name='January Regular', status='CALCULATED',
        )
        self.run.location.set([self.location_a, self.location_b])
        self.run.employees.set([employee_a, employee_b])

        PayrollRecord.objects.create(
            payroll_run=self.run, employee=employee_a,
            base_salary=Decimal('30000.00'),
            allowances={'Transport': '2000.00'},
            attendance_deductions={'Absent Deduction': '500.00'},
            regular_deductions={'Mess Fooding': '1000.00'},
            loan_deductions={'Personal Loan': '2000.00'},
            is_paid=True, payment_date=date(2025, 2, 5),
        )
        PayrollRecord.objects.create(
            payroll_run=self.run, employee=employee_b,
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

    def _summary(self):
        response = self.client.get(f'/api/service_payroll/payroll-runs/{self.run.pk}/run-summary/')
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.data)
        return response.data

    @staticmethod
    def _table(summary, title):
        return next(table for table in summary['tables'] if table['title'] == title)

    @staticmethod
    def _row(table, label):
        return next(row for row in table['rows'] if row['label'] == label)

    def test_columns_are_the_run_locations_by_short_name(self):
        summary = self._summary()

        self.assertEqual(summary['columns'], [
            {'key': 'Site A', 'header': 'SA'}, {'key': 'Site B', 'header': 'SB'},
        ])
        self.assertEqual(summary['title'], 'Summary of Salary')
        self.assertEqual(summary['subtitle'], 'SA, SB for January - 2025')
        self.assertEqual(
            [table['title'] for table in summary['tables']],
            ['Particulars', 'Salary Payment', 'Salary Already Paid', 'Due Salary'],
        )

    def test_particulars_follow_the_sheet_order(self):
        particulars = self._table(self._summary(), 'Particulars')

        self.assertEqual([row['label'] for row in particulars['rows']], [
            'Month', 'Monthly Salary', 'Add: Total Benefits',
            'Less: Absent Deduction', 'Less: Late Deduction', 'Less: Unrecorded Deduction',
            'Total Gross Salary',
            'Less: TDS', 'Less: Mess Fooding', 'Less: Loan', 'Less: Advance',
            'Total Salary Payable',
        ])
        month = self._row(particulars, 'Month')
        self.assertTrue(month['is_text'])
        self.assertEqual(month['text'], "Jan'25")

        monthly = self._row(particulars, 'Monthly Salary')
        self.assertEqual(monthly['values'], {'Site A': '30000.00', 'Site B': '30000.00'})
        self.assertEqual(monthly['total'], '60000.00')
        self.assertFalse(monthly['is_total'])
        self.assertTrue(self._row(particulars, 'Total Salary Payable')['is_total'])
        self.assertEqual(self._row(particulars, 'Less: Mess Fooding')['total'], '1800.00')

    def test_payment_tables_split_bank_from_cash_and_paid_from_due(self):
        summary = self._summary()
        payable = self._row(self._table(summary, 'Particulars'), 'Total Salary Payable')

        payment = self._table(summary, 'Salary Payment')
        self.assertEqual([row['label'] for row in payment['rows']],
                         ['City Bank', 'Cash Payment', 'Grand Total'])
        grand_total = self._row(payment, 'Grand Total')
        self.assertTrue(grand_total['is_total'])
        self.assertEqual(grand_total['values'], payable['values'])
        self.assertEqual(self._row(payment, 'City Bank')['values']['Site B'], '0.00')

        paid = self._table(summary, 'Salary Already Paid')
        self.assertEqual([row['label'] for row in paid['rows']], ['City Bank', 'Total Payment'])
        self.assertEqual(self._row(paid, 'Total Payment')['values'],
                         {'Site A': payable['values']['Site A'], 'Site B': '0.00'})

        due = self._table(summary, 'Due Salary')
        self.assertEqual([row['label'] for row in due['rows']], ['Cash Payment', 'Total Payment'])
        self.assertEqual(self._row(due, 'Total Payment')['values'],
                         {'Site A': '0.00', 'Site B': payable['values']['Site B']})

    def _carry_tax_and_advance_arrears_into_site_a(self):
        """Site A's record collects 400 of tax arrears and 2,000 of advance arrears on top
        of this month's 400 tax."""
        record = PayrollRecord.objects.get(payroll_run=self.run, employee__employee_id='EMP-A')
        record.tax_deductions = {'Monthly Tax': '400.00'}
        record.outstanding_deductions = {
            'Paid Outstanding Monthly Tax Deduction From Salary': 400.0,
            'Paid Outstanding Advance Recovery': 2000.0,
        }
        record.save()
        record.refresh_from_db()
        return record

    def test_the_summary_puts_tax_arrears_under_tds(self):
        self._carry_tax_and_advance_arrears_into_site_a()

        particulars = self._table(self._summary(), 'Particulars')

        self.assertEqual(self._row(particulars, 'Less: TDS')['values']['Site A'], '800.00')
        self.assertEqual(self._row(particulars, 'Less: Advance')['values']['Site A'], '2000.00')
        # Moved between rows, not added: the payable still follows from the rows above.
        values = {row['label']: Decimal(row['values']['Site A'])
                  for row in particulars['rows'] if not row.get('is_text')}
        less = sum(v for label, v in values.items()
                   if label.startswith('Less: ') and 'Deduction' not in label)
        self.assertEqual(values['Total Gross Salary'] - less, values['Total Salary Payable'])

    def test_only_the_run_export_moves_tax_arrears(self):
        from service_payroll.utils.utils_payroll import sheet_layout

        record = self._carry_tax_and_advance_arrears_into_site_a()
        deductions = sheet_layout.sheet_values(record)['deductions']
        cols = sheet_layout.deduction_columns([deductions])

        def compact(**flag):
            return {label: value(deductions)
                    for _key, label, value in sheet_layout.compact_deduction_columns(cols, **flag)}

        moved = compact(tax_carried_in_tds=True)
        self.assertEqual((moved['TDS'], moved['Advance']), (Decimal('800.00'), Decimal('2000.00')))
        # The report engine and the pay-period summary keep every arrear under Advance.
        kept = compact()
        self.assertEqual((kept['TDS'], kept['Advance']), (Decimal('400.00'), Decimal('2400.00')))

    def test_a_run_without_records_has_no_tables(self):
        PayrollRecord.objects.filter(payroll_run=self.run).delete()

        summary = self._summary()

        self.assertEqual(summary['columns'], [])
        self.assertEqual(summary['tables'], [])

    def test_the_excel_summary_sheet_lists_the_same_rows(self):
        summary = self._summary()
        response = self.client.get(
            f'/api/service_payroll/payroll-runs/export-payroll/'
            f'?company={self.company.pk}&payroll_run={self.run.pk}&type=excel')
        self.assertEqual(response.status_code, status.HTTP_200_OK)

        sheet = load_workbook(io.BytesIO(response.content))['Summary']
        labels = [sheet.cell(row=r, column=1).value for r in range(5, sheet.max_row + 1)]
        headers = [sheet.cell(row=5, column=c).value for c in range(1, 5)]

        expected = []
        for table in summary['tables']:
            expected += [table['title']] + [row['label'] for row in table['rows']] + [None]
        self.assertEqual(labels, expected[:len(labels)])
        self.assertEqual(headers, ['Particulars', 'SA', 'SB', 'Total'])

    def test_the_export_honours_the_locations_param_the_export_modal_sends(self):
        response = self.client.get(
            f'/api/service_payroll/payroll-runs/export-payroll/'
            f'?company={self.company.pk}&payroll_run={self.run.pk}&type=excel'
            f'&locations={self.location_a.pk}')
        self.assertEqual(response.status_code, status.HTTP_200_OK)

        sheet = load_workbook(io.BytesIO(response.content))['Summary']
        headers = [sheet.cell(row=5, column=c).value for c in range(1, 4)]
        self.assertEqual(headers, ['Particulars', 'SA', 'Total'])

    def test_requested_location_ids_reads_every_spelling(self):
        from django.http import QueryDict
        from service_payroll.views.payroll.payroll_run import requested_location_ids

        self.assertEqual(requested_location_ids(QueryDict('locations=1%2C2%2C3')), ['1', '2', '3'])
        self.assertEqual(requested_location_ids(QueryDict('location_ids=4&location_ids=5')), ['4', '5'])
        self.assertEqual(requested_location_ids(QueryDict('location_ids[]=6,7')), ['6', '7'])
        self.assertEqual(requested_location_ids(QueryDict('locations=')), [])
        self.assertEqual(requested_location_ids(QueryDict('')), [])

    def test_the_pdf_export_still_renders(self):
        response = self.client.get(
            f'/api/service_payroll/payroll-runs/export-payroll/'
            f'?company={self.company.pk}&payroll_run={self.run.pk}&type=pdf')

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response['Content-Type'], 'application/pdf')

    def _export_workbook(self, extra=''):
        response = self.client.get(
            f'/api/service_payroll/payroll-runs/export-payroll/'
            f'?company={self.company.pk}&payroll_run={self.run.pk}&type=excel{extra}')
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        return load_workbook(io.BytesIO(response.content))

    @staticmethod
    def _header_labels(sheet):
        """Every label in the three header rows, left to right, for each column."""
        return [next((sheet.cell(row=r, column=c).value for r in (1, 2, 3)
                      if sheet.cell(row=r, column=c).value), None)
                for c in range(1, sheet.max_column + 1)]

    def test_the_excel_export_splits_employees_by_location_by_default(self):
        workbook = self._export_workbook()

        self.assertEqual(workbook.sheetnames, ['Summary', 'Site A', 'Site B'])
        self.assertNotIn('Location', self._header_labels(workbook['Site A']))

    def test_group_by_none_puts_every_employee_on_one_sheet_named_after_the_company(self):
        workbook = self._export_workbook('&group_by=none')

        self.assertEqual(workbook.sheetnames, ['Summary', 'Summary Co'])
        sheet = workbook['Summary Co']
        labels = self._header_labels(sheet)
        location_col = labels.index('Location') + 1
        self.assertEqual(labels[location_col - 2], 'Name')

        rows = {sheet.cell(row=r, column=2).value: sheet.cell(row=r, column=location_col).value
                for r in range(4, sheet.max_row)}
        self.assertEqual(rows, {'EMP-A': 'Site A', 'EMP-B': 'Site B'})
        self.assertEqual(sheet.cell(row=sheet.max_row, column=1).value, 'TOTAL')

    def test_group_by_none_pdf_still_renders(self):
        response = self.client.get(
            f'/api/service_payroll/payroll-runs/export-payroll/'
            f'?company={self.company.pk}&payroll_run={self.run.pk}&type=pdf&group_by=none')

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response['Content-Type'], 'application/pdf')
