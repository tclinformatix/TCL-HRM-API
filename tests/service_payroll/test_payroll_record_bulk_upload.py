"""
Payroll records bulk update through the bulk_operations engine.

Replaces the pandas `export_template` / `bulk_update_from_excel` pair. Driven end to end
here - template built, cells edited the way an operator would, file run through the
real validate and commit jobs - because the spec's columns are resolved per run
(`for_context`), and the guarantee that matters is that the template a user downloads
and the file they upload are read against the same columns.
"""

import shutil
import tempfile
from decimal import Decimal
from io import BytesIO
from unittest import mock

from django.contrib.auth import get_user_model
from django.core.files.base import ContentFile
from django.test import override_settings
from openpyxl import load_workbook
from rest_framework.test import APIClient

from bulk_operations import jobs
from bulk_operations.constants import BulkJobKind, BulkJobStatus
from bulk_operations.models import BulkUploadJob, BulkUploadJobRow
from bulk_operations.spec import SpecContext
from bulk_operations.templates_engine import build_template
from bulk_operations.templates_engine.xlsx_builder import DATA_START_ROW, HEADER_ROW
from service_payroll.bulk_upload.specs.payroll_record import payroll_record_bulk_spec
from service_payroll.models import AllowanceType, DeductionType, PayrollRecord

from .test_payroll_calculation import PayrollEngineTestCase

MEDIA_ROOT = tempfile.mkdtemp(prefix='payroll-bulk-tests-')


@override_settings(MEDIA_ROOT=MEDIA_ROOT)
class PayrollRecordBulkUploadTests(PayrollEngineTestCase):

    @classmethod
    def tearDownClass(cls):
        super().tearDownClass()
        shutil.rmtree(MEDIA_ROOT, ignore_errors=True)

    def setUp(self):
        super().setUp()
        allowance = AllowanceType.objects.create(
            company=self.company, allowance_name='House Rent', allowance_code='HR',
            calculation_type='FIXED', default_amount=Decimal('5000'))
        deduction = DeductionType.objects.create(
            company=self.company, deduction_name='Welfare Fund', deduction_code='WELF',
            category='OTHER', calculation_type='FIXED', default_amount=Decimal('500'),
            is_active=True)
        self.structure.allowances.add(allowance)
        self.structure.deductions.add(deduction)

        self.run = self._payroll_run(self.period_jan, [self.location_a, self.location_b],
                                     [self.employee_a, self.employee_b])
        self._calculate(self.run, self.employee_a)
        self._calculate(self.run, self.employee_b)
        self.run.status = 'CALCULATED'
        self.run.save(update_fields=['status'])
        self.record_a = PayrollRecord.objects.get(payroll_run=self.run, employee=self.employee_a)
        self.user = get_user_model().objects.create_superuser(
            username='payroll-bulk', password='x', email='pb@example.com')

    # ── helpers ─────────────────────────────────────────────────────────────

    def _ctx(self, **params):
        return SpecContext(company=self.company,
                           params={'payroll_run_id': str(self.run.pk), **params})

    def _template(self):
        payload, _extension = build_template(payroll_record_bulk_spec, self._ctx(), 'xlsx')
        return load_workbook(BytesIO(payload))

    @staticmethod
    def _cell(sheet, employee_id, header):
        # Required columns are headed "Name *".
        headers = {str(sheet.cell(row=HEADER_ROW, column=col).value or '').removesuffix(' *'): col
                   for col in range(1, sheet.max_column + 1)}
        for row in range(DATA_START_ROW, sheet.max_row + 1):
            if sheet.cell(row=row, column=headers['Employee ID']).value == employee_id:
                return sheet.cell(row=row, column=headers[header])
        raise AssertionError(f'{employee_id} not in the template')

    def _run_upload(self, workbook, params=None):
        buffer = BytesIO()
        workbook.save(buffer)
        job = BulkUploadJob.objects.create(
            feature=payroll_record_bulk_spec.feature, spec_key=payroll_record_bulk_spec.key,
            kind=BulkJobKind.UPLOAD, upload_format='xlsx', company=self.company,
            original_filename='payroll.xlsx', status=BulkJobStatus.QUEUED,
            requested_by_username=self.user.username,
            params=params if params is not None else {'payroll_run_id': str(self.run.pk)},
        )
        job.source_file.save('payroll.xlsx', ContentFile(buffer.getvalue()), save=True)
        jobs.validate_job(job.pk)
        job.refresh_from_db()
        return job

    def _commit(self, job):
        jobs.commit_job(job.pk)
        job.refresh_from_db()
        return job

    def _errors(self, job):
        return [error['message'] for row in BulkUploadJobRow.objects.filter(job=job, is_valid=False)
                for error in row.errors]

    # ── columns per run ─────────────────────────────────────────────────────

    def test_columns_come_from_the_run(self):
        bound = payroll_record_bulk_spec.for_context(self._ctx())
        headers = [column.header for column in bound.columns]

        self.assertIn('House Rent', headers)
        self.assertIn('Welfare Fund', headers)
        self.assertFalse(bound.column(next(k for k, (f, n) in bound.money_columns.items()
                                           if n == 'House Rent')).locked)
        # Regular deductions are system owned: shown, never read back.
        self.assertTrue(bound.column(next(k for k, (f, n) in bound.money_columns.items()
                                          if n == 'Welfare Fund')).locked)
        # The sheet's order: benefits, Monthly Salary, attendance, Gross Salary, deductions.
        self.assertLess(headers.index('House Rent'), headers.index('Monthly Salary'))
        self.assertLess(headers.index('Monthly Salary'), headers.index('Gross Salary'))
        self.assertLess(headers.index('Gross Salary'), headers.index('Welfare Fund'))
        for retired in ('Gross Pay', 'Total Income', 'Net Wages'):
            self.assertNotIn(retired, headers)
        # The registered spec is untouched.
        self.assertEqual(payroll_record_bulk_spec.money_columns, {})

    def test_absent_deduction_is_the_only_editable_unpaid_column(self):
        """Earned pay: Absent is shown beside the attendance deductions and can be typed over."""
        PayrollRecord.objects.filter(pk=self.record_a.pk).update(
            unpaid_attendance={'Absent Deduction': 968.0})
        bound = payroll_record_bulk_spec.for_context(self._ctx())
        key = next(k for k, (field, name) in bound.money_columns.items()
                   if field == 'unpaid_attendance' and name == 'Absent Deduction')
        self.assertFalse(bound.column(key).locked)
        headers = [column.header for column in bound.columns]
        self.assertLess(headers.index('Absent Deduction'), headers.index('Gross Salary'))

    def test_a_template_from_the_previous_layout_is_refused(self):
        """The old "Gross Salary" was the base salary; the new one is earnings after
        attendance. Reading an old file by header name would drop the edit silently."""
        workbook = self._template()
        sheet = workbook.worksheets[0]
        for col in range(1, sheet.max_column + 1):
            cell = sheet.cell(row=HEADER_ROW, column=col)
            if str(cell.value or '').removesuffix(' *') == 'Net Payable':
                cell.value = 'Net Wages'
        job = self._run_upload(workbook)
        self.assertEqual(job.status, BulkJobStatus.FAILED)
        self.assertIn('previous Payroll Records template', job.status_message)
        self.assertIn('Net Wages', job.status_message)

    def test_template_is_prefilled_with_every_record(self):
        sheet = self._template().worksheets[0]
        self.assertEqual(self._cell(sheet, 'EMP-A', 'House Rent').value, 5000)
        self.assertEqual(self._cell(sheet, 'EMP-B', 'Monthly Salary').value, 30000)

    # ── round trip ──────────────────────────────────────────────────────────

    def test_edited_cells_update_the_record_and_blanks_keep_it(self):
        workbook = self._template()
        sheet = workbook.worksheets[0]
        self._cell(sheet, 'EMP-A', 'House Rent').value = 6200.5   # rounds to 6201
        self._cell(sheet, 'EMP-A', 'Remarks').value = 'Bulk updated'
        self._cell(sheet, 'EMP-A', 'Monthly Salary').value = None   # blank: keep 30000

        job = self._run_upload(workbook)
        self.assertEqual(job.status, BulkJobStatus.VALIDATED, job.status_message)
        job = self._commit(job)

        self.record_a.refresh_from_db()
        self.assertEqual(Decimal(str(self.record_a.allowances['House Rent'])), Decimal('6201'))
        self.assertEqual(self.record_a.base_salary, Decimal('30000'))
        self.assertEqual(self.record_a.remarks, 'Bulk updated')
        self.assertEqual(self.record_a.gross_salary - self.record_a.total_deductions,
                         self.record_a.net_salary)
        self.run.refresh_from_db()
        self.assertEqual(
            self.run.total_gross_pay,
            sum(r.gross_salary for r in PayrollRecord.objects.filter(payroll_run=self.run)),
        )

    def test_a_system_owned_deduction_in_the_file_is_ignored(self):
        workbook = self._template()
        self._cell(workbook.worksheets[0], 'EMP-A', 'Welfare Fund').value = 1
        self._commit(self._run_upload(workbook))

        self.record_a.refresh_from_db()
        self.assertEqual(Decimal(str(self.record_a.regular_deductions['Welfare Fund'])), Decimal('500'))

    # ── validation ──────────────────────────────────────────────────────────

    def test_changing_monthly_salary_needs_its_own_permission(self):
        workbook = self._template()
        self._cell(workbook.worksheets[0], 'EMP-A', 'Monthly Salary').value = 35000
        with mock.patch('service_payroll.bulk_upload.specs.payroll_record.can_edit_monthly_salary',
                        return_value=False):
            job = self._run_upload(workbook)

        self.assertIn('You do not have permission to change Monthly Salary.', self._errors(job))

    def test_a_permitted_uploader_changes_monthly_salary(self):
        workbook = self._template()
        self._cell(workbook.worksheets[0], 'EMP-A', 'Monthly Salary').value = 35000
        with mock.patch('service_payroll.bulk_upload.specs.payroll_record.can_edit_monthly_salary',
                        return_value=True):
            job = self._run_upload(workbook)
        self.assertEqual(job.status, BulkJobStatus.VALIDATED, job.status_message)
        self._commit(job)

        self.record_a.refresh_from_db()
        self.assertEqual(self.record_a.base_salary, Decimal('35000'))

    def test_day_counts_beyond_the_working_days_are_rejected(self):
        workbook = self._template()
        self._cell(workbook.worksheets[0], 'EMP-A', 'Present').value = 400
        job = self._run_upload(workbook)

        self.assertEqual(job.invalid_rows, 1)
        self.assertTrue(any('working days' in message for message in self._errors(job)))

    def test_an_employee_outside_the_run_is_rejected(self):
        workbook = self._template()
        self._cell(workbook.worksheets[0], 'EMP-B', 'Employee ID').value = 'NOBODY'
        job = self._run_upload(workbook)

        self.assertTrue(any('has no record' in message for message in self._errors(job)))

    def test_a_paid_record_is_rejected(self):
        PayrollRecord.objects.filter(pk=self.record_a.pk).update(is_paid=True)
        job = self._run_upload(self._template())

        self.assertTrue(any('already been paid' in message for message in self._errors(job)))

    def test_an_approved_run_cannot_be_changed(self):
        workbook = self._template()
        self.run.status = 'APPROVED'
        self.run.save(update_fields=['status'])
        job = self._run_upload(workbook)

        self.assertEqual(job.valid_rows, 0)
        self.assertTrue(any('can no longer be changed' in message for message in self._errors(job)))

    def test_an_upload_without_a_run_fails_with_a_reason(self):
        job = self._run_upload(self._template(), params={})

        self.assertEqual(job.status, BulkJobStatus.FAILED)
        self.assertIn('payroll_run_id is required', job.status_message)

    # ── endpoints ───────────────────────────────────────────────────────────

    def test_template_endpoint_and_old_routes(self):
        client = APIClient()
        client.force_authenticate(self.user)
        base = '/api/service_payroll/payroll-records/'

        response = client.get(f'{base}bulk/template/excel/',
                              {'company_id': self.company.pk, 'payroll_run_id': self.run.pk})
        self.assertEqual(response.status_code, 200, getattr(response, 'data', None))
        self.assertEqual(client.get(f'{base}export-template/').status_code, 404)
        self.assertEqual(client.post(f'{base}bulk-update/').status_code, 404)
