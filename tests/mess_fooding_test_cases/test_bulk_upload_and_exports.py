"""
Bulk upload of collections (bulk_operations engine), the Excel export, and the PDF
adjustment export.

Bulk upload runs through the shared engine: the file is checked into a job, the user
reviews it, then commits. An existing (employee, date) under the header is updated rather
than duplicated. The engine template is pre-filled with the header's entries and is meant
to round-trip -- download it, fill it in, upload it back.
"""
import datetime as dt
import io
import shutil
import tempfile
from decimal import Decimal

import openpyxl
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import RequestFactory, override_settings

from bulk_operations.constants import BulkJobStatus
from bulk_operations.models import BulkUploadJob, BulkUploadJobRow
from bulk_operations.templates_engine.xlsx_builder import DATA_START_ROW, HEADER_ROW
from mess_fooding.models import MessFoodingDebited
from mess_fooding.util.mess_fooding_debited_excel_util import (
    _COL_AMOUNT, _COL_EMP, _ROW_CREDITED, _ROW_DATA_START, _ROW_DEBITED, _ROW_NET_BALANCE,
)
from mess_fooding.util.mess_fooding_header_util import MessFoodingHeaderUtil

from .base import DEBITED, HEADERS, MessFoodingTestBase

XLSX = 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'
BULK = f'{DEBITED}bulk/'
MEDIA_ROOT = tempfile.mkdtemp(prefix='mess-fooding-bulk-tests-')


@override_settings(MEDIA_ROOT=MEDIA_ROOT, BULK_OPERATIONS_EXECUTOR='eager')
class BulkUploadTest(MessFoodingTestBase):

    @classmethod
    def tearDownClass(cls):
        super().tearDownClass()
        shutil.rmtree(MEDIA_ROOT, ignore_errors=True)

    def setUp(self):
        super().setUp()
        self.credit(self.header, '1000')

    # ------------------------------------------------------------------ helpers

    def template(self, user=None, header=None):
        response = self.api(user or self.root).get(f'{BULK}template/excel/', {
            'company_id': self.alpha.pk,
            'mess_fooding_header_id': (header or self.header).pk,
        })
        self.assertEqual(response.status_code, 200, getattr(response, 'data', None))
        return openpyxl.load_workbook(io.BytesIO(response.content))

    @staticmethod
    def fill(workbook, rows):
        """Write `(employee_id, date, amount)` rows after whatever the template holds."""
        sheet = workbook.worksheets[0]
        # Required columns are headed "Name *"; date columns carry "(YYYY-MM-DD)".
        headers = {
            str(sheet.cell(HEADER_ROW, col).value or '').removesuffix(' *').split(' (')[0]: col
            for col in range(1, sheet.max_column + 1)
        }
        row = DATA_START_ROW
        while sheet.cell(row, headers['Employee ID']).value not in (None, ''):
            row += 1
        for offset, (employee_id, date, amount) in enumerate(rows):
            sheet.cell(row + offset, headers['Employee ID'], employee_id)
            sheet.cell(row + offset, headers['Date'], date)
            sheet.cell(row + offset, headers['Amount'], amount)
        return workbook

    def upload(self, workbook, user=None, header=None):
        buffer = io.BytesIO()
        workbook.save(buffer)
        with self.captureOnCommitCallbacks(execute=True):
            response = self.api(user or self.root).post(f'{BULK}upload/excel/', {
                'company_id': self.alpha.pk,
                'params': f'{{"mess_fooding_header_id": {(header or self.header).pk}}}',
                'file': SimpleUploadedFile('upload.xlsx', buffer.getvalue(), content_type=XLSX),
            }, format='multipart')
        self.assertEqual(response.status_code, 202, response.data)
        return BulkUploadJob.objects.get(pk=response.data['data']['id'])

    def commit(self, job, strict=False):
        with self.captureOnCommitCallbacks(execute=True):
            response = self.api(self.root).post(
                f'{BULK}{job.pk}/commit/', {'skip_invalid': not strict}, format='json',
            )
        self.assertEqual(response.status_code, 202, response.data)
        job.refresh_from_db()
        return job

    @staticmethod
    def errors(job):
        return ' | '.join(
            error['message']
            for row in BulkUploadJobRow.objects.filter(job=job, is_valid=False)
            for error in row.errors
        )

    # ------------------------------------------------------------------ tests

    def test_creates_every_row(self):
        job = self.upload(self.fill(self.template(), [
            (self.cook.employee_id, dt.date(2026, 7, 3), 100),
            (self.clerk.employee_id, '2026-07-04', 150.5),
        ]))
        self.assertEqual(job.status, BulkJobStatus.VALIDATED, job.status_message)
        self.assertEqual((job.valid_rows, job.invalid_rows), (2, 0))

        job = self.commit(job)

        self.assertEqual(job.status, BulkJobStatus.COMPLETED, job.status_message)
        self.assertEqual(
            MessFoodingDebited.objects.get(employee=self.clerk).amount, Decimal('150.50'),
        )

    def test_existing_entry_is_updated_not_duplicated(self):
        self.debit(self.header, self.cook, '100', day=3)
        workbook = self.template()
        sheet = workbook.worksheets[0]
        amount_col = next(
            col for col in range(1, sheet.max_column + 1)
            if str(sheet.cell(HEADER_ROW, col).value).startswith('Amount')
        )
        sheet.cell(DATA_START_ROW, amount_col, 250)

        job = self.commit(self.upload(workbook))

        self.assertEqual(job.status, BulkJobStatus.COMPLETED, job.status_message)
        rows = MessFoodingDebited.objects.filter(employee=self.cook)
        self.assertEqual(rows.count(), 1)
        self.assertEqual(rows.get().amount, Decimal('250'))

    def test_bad_rows_are_flagged_and_strict_mode_saves_nothing(self):
        job = self.upload(self.fill(self.template(), [
            (self.cook.employee_id, dt.date(2026, 7, 3), 100),
            ('NOPE', dt.date(2026, 7, 3), 100),
            (self.clerk.employee_id, '03/07/2026', 100),
            (self.clerk.employee_id, dt.date(2026, 7, 4), -5),
            (self.clerk.employee_id, dt.date(2026, 8, 4), 5),
        ]))

        self.assertEqual((job.valid_rows, job.invalid_rows), (1, 4))
        errors = self.errors(job)
        self.assertIn('"NOPE" was not found', errors)
        self.assertIn('not within the pay period', errors)

        self.commit(job, strict=True)
        self.assertFalse(MessFoodingDebited.objects.exists())

    def test_skip_invalid_imports_only_the_valid_rows(self):
        job = self.upload(self.fill(self.template(), [
            (self.cook.employee_id, dt.date(2026, 7, 3), 100),
            ('NOPE', dt.date(2026, 7, 3), 100),
        ]))

        job = self.commit(job)

        self.assertEqual(job.status, BulkJobStatus.PARTIAL, job.status_message)
        self.assertEqual(MessFoodingDebited.objects.count(), 1)

    def test_rows_that_together_exceed_the_budget_are_flagged(self):
        job = self.upload(self.fill(self.template(), [
            (self.cook.employee_id, dt.date(2026, 7, 3), 600),
            (self.clerk.employee_id, dt.date(2026, 7, 3), 600),
            (self.clerk.employee_id, dt.date(2026, 7, 4), 300),
        ]))

        # The second row would take the total past 1000; the third still fits after it.
        self.assertEqual((job.valid_rows, job.invalid_rows), (2, 1))
        self.assertIn('Exceeds the total disbursed', self.errors(job))

        self.commit(job)
        self.assertEqual(
            sum(entry.amount for entry in MessFoodingDebited.objects.all()), Decimal('900'),
        )

    def test_the_same_employee_and_date_twice_in_a_file_is_flagged(self):
        job = self.upload(self.fill(self.template(), [
            (self.cook.employee_id, dt.date(2026, 7, 3), 10),
            (self.cook.employee_id, dt.date(2026, 7, 3), 20),
        ]))

        self.assertEqual(job.invalid_rows, 1)
        self.assertIn('Duplicate', self.errors(job))

    def test_an_employee_of_another_company_is_rejected(self):
        job = self.upload(self.fill(self.template(), [
            (self.outsider.employee_id, dt.date(2026, 7, 3), 10),
        ]))

        self.assertEqual(job.invalid_rows, 1)
        self.assertIn('not found in this company', self.errors(job))

    def test_a_header_outside_the_callers_scope_is_not_found(self):
        workbook = self.fill(self.template(), [(self.cook.employee_id, dt.date(2026, 7, 3), 10)])

        job = self.upload(workbook, user=self.alice, header=self.annex_header)

        self.assertEqual(job.status, BulkJobStatus.FAILED)
        self.assertIn('not found or access denied', job.status_message)

    def test_the_downloaded_template_uploads_back_unchanged(self):
        self.debit(self.header, self.cook, '100', day=3)

        job = self.commit(self.upload(self.template()))

        self.assertEqual(job.status, BulkJobStatus.COMPLETED, job.status_message)
        self.assertEqual(MessFoodingDebited.objects.filter(mess_fooding_header=self.header).count(), 1)

    def test_old_routes_are_gone(self):
        client = self.api(self.root)
        self.assertEqual(client.post(f'{DEBITED}bulk-upload/').status_code, 404)
        self.assertEqual(client.get(f'{DEBITED}bulk-download-template/').status_code, 404)


class ExcelExportTest(MessFoodingTestBase):

    def download(self, **params):
        query = {
            'company_id': self.alpha.pk, 'pay_period_id': self.period.pk,
            'mess_fooding_header_id': self.header.pk, **params,
        }
        return self.api(self.root).get(f'{DEBITED}export-excel/', query)

    def test_export_carries_totals_and_existing_entries(self):
        self.credit(self.header, '1000')
        self.debit(self.header, self.cook, '300', day=3)

        response = self.download()

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response['Content-Type'], XLSX)
        ws = openpyxl.load_workbook(io.BytesIO(response.content)).active
        self.assertEqual(ws.cell(_ROW_CREDITED, _COL_AMOUNT).value, 1000.0)
        self.assertTrue(str(ws.cell(_ROW_DEBITED, _COL_AMOUNT).value).startswith('=SUM('))
        self.assertTrue(str(ws.cell(_ROW_NET_BALANCE, _COL_AMOUNT).value).startswith('='))
        self.assertEqual(ws.cell(_ROW_DATA_START, _COL_EMP).value, self.cook.employee_id)
        self.assertEqual(ws.cell(_ROW_DATA_START, _COL_AMOUNT).value, 300.0)

    def test_missing_parameters_are_rejected(self):
        response = self.download(mess_fooding_header_id='')

        self.assertEqual(response.status_code, 400)
        self.assertIn('Mess Fooding Header ID is required', str(response.data['error']))

    def test_a_header_outside_the_callers_scope_is_not_found(self):
        response = self.api(self.alice).get(f'{DEBITED}export-excel/', {
            'company_id': self.alpha.pk, 'pay_period_id': self.period.pk,
            'mess_fooding_header_id': self.annex_header.pk,
        })

        self.assertEqual(response.status_code, 404)


class PdfExportTest(MessFoodingTestBase):

    def export(self, user=None, **params):
        return self.api(user or self.root).get(f'{HEADERS}export-pdf/', params)

    def context_for(self, user, pay_period_pk, header_pk=None):
        request = RequestFactory().get('/')
        request.user = user
        return MessFoodingHeaderUtil(request).export_context(pay_period_pk, header_pk)

    def test_requires_a_pay_period(self):
        self.assertEqual(self.export().status_code, 400)

    def test_exports_a_pdf(self):
        self.credit(self.header, '1000')
        self.debit(self.header, self.cook, '300')

        response = self.export(pay_period_id=self.period.pk, mess_fooding_header_id=self.header.pk)

        self.assertEqual(response.status_code, 200, getattr(response, 'data', None))
        self.assertEqual(response['Content-Type'], 'application/pdf')
        self.assertTrue(response.content.startswith(b'%PDF'))

    def test_context_totals(self):
        self.credit(self.header, '1000', day=1)
        self.credit(self.header, '500', day=2)
        self.debit(self.header, self.cook, '300')
        self.debit(self.header, self.clerk, '200')

        context = self.context_for(self.root, self.period.pk, self.header.pk)

        self.assertEqual(list(context['table_data']), ['Alpha HQ'])
        self.assertEqual(context['grand_total_credited'], Decimal('1500'))
        self.assertEqual(context['grand_total_debited'], Decimal('500'))
        self.assertEqual(context['summary'], {'Alpha HQ': {'total_debited': Decimal('500')}})

    def test_a_period_with_no_headers_is_a_404_not_a_crash(self):
        empty = self.pay_period(self.alpha, 'September 2026', dt.date(2026, 9, 1), dt.date(2026, 9, 30))

        response = self.export(pay_period_id=empty.pk)

        self.assertEqual(response.status_code, 404, getattr(response, 'data', None))

    def test_an_employee_without_a_working_location_does_not_crash_the_export(self):
        self.credit(self.header, '1000')
        self.cook.employee_working_location = None
        self.cook.save(update_fields=['employee_working_location'])
        self.debit(self.header, self.cook, '300')

        context = self.context_for(self.root, self.period.pk, self.header.pk)

        self.assertEqual(context['table_data']['Alpha HQ']['debited_entries'][0]['location'], 'N/A')

    def test_export_is_limited_to_the_callers_locations(self):
        """Alice is granted Alpha HQ only; the Annex header in the same period is not hers."""
        self.credit(self.header, '1000')
        self.credit(self.annex_header, '1000')

        context = self.context_for(self.alice, self.period.pk)

        self.assertEqual(list(context['table_data']), ['Alpha HQ'])

    def test_a_named_header_outside_the_callers_scope_is_refused(self):
        self.credit(self.annex_header, '1000')

        response = self.export(user=self.alice, pay_period_id=self.period.pk,
                               mess_fooding_header_id=self.annex_header.pk)

        self.assertGreaterEqual(response.status_code, 400)
