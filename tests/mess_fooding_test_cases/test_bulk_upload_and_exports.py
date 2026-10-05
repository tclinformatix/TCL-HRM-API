"""
Excel template download, bulk upload of collections, and the PDF adjustment export.

Bulk upload is all-or-nothing: every row is validated before anything is saved, and an
existing (employee, date) under the header is updated rather than duplicated. The template is
meant to round-trip -- download it, fill it in, upload it back.
"""
import datetime as dt
import io
from decimal import Decimal

import openpyxl
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import RequestFactory

from mess_fooding.models import MessFoodingDebited
from mess_fooding.util.mess_fooding_debited_excel_util import (
    _COL_AMOUNT, _COL_DATE, _COL_EMP, _ROW_CREDITED, _ROW_DATA_START, _ROW_DEBITED, _ROW_NET_BALANCE,
)
from mess_fooding.util.mess_fooding_header_util import MessFoodingHeaderUtil

from .base import DEBITED, HEADERS, MessFoodingTestBase

XLSX = 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'


def workbook_file(rows, name='upload.xlsx'):
    wb = openpyxl.Workbook()
    ws = wb.active
    for offset, (employee_id, date, amount) in enumerate(rows):
        row = _ROW_DATA_START + offset
        ws.cell(row, _COL_EMP, employee_id)
        ws.cell(row, _COL_DATE, date)
        ws.cell(row, _COL_AMOUNT, amount)
    buffer = io.BytesIO()
    wb.save(buffer)
    return SimpleUploadedFile(name, buffer.getvalue(), content_type=XLSX)


class BulkUploadTest(MessFoodingTestBase):

    def setUp(self):
        super().setUp()
        self.credit(self.header, '1000')

    def upload(self, file, user=None, **overrides):
        payload = {
            'company_id': self.alpha.pk, 'pay_period_id': self.period.pk,
            'mess_fooding_header_id': self.header.pk, 'file': file, **overrides,
        }
        return self.api(user or self.root).post(f'{DEBITED}bulk-upload/', payload, format='multipart')

    def test_creates_every_row(self):
        response = self.upload(workbook_file([
            (self.cook.employee_id, dt.date(2026, 7, 3), 100),
            (self.clerk.employee_id, '2026-07-04', 150.5),
        ]))

        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual((response.data['created'], response.data['updated']), (2, 0))
        self.assertEqual(
            MessFoodingDebited.objects.get(employee=self.clerk).amount, Decimal('150.50'),
        )

    def test_existing_entry_is_updated_not_duplicated(self):
        self.debit(self.header, self.cook, '100', day=3)

        response = self.upload(workbook_file([(self.cook.employee_id, dt.date(2026, 7, 3), 250)]))

        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual((response.data['created'], response.data['updated']), (0, 1))
        rows = MessFoodingDebited.objects.filter(employee=self.cook)
        self.assertEqual(rows.count(), 1)
        self.assertEqual(rows.get().amount, Decimal('250'))

    def test_any_bad_row_saves_nothing(self):
        response = self.upload(workbook_file([
            (self.cook.employee_id, dt.date(2026, 7, 3), 100),
            ('NOPE', dt.date(2026, 7, 3), 100),
            (self.clerk.employee_id, '03/07/2026', 100),
            (self.clerk.employee_id, dt.date(2026, 7, 4), -5),
        ]))

        self.assertEqual(response.status_code, 400)
        error = str(response.data['error'])
        self.assertIn("Employee 'NOPE' not found", error)
        self.assertIn('Expected YYYY-MM-DD', error)
        self.assertIn("Invalid amount", error)
        self.assertFalse(MessFoodingDebited.objects.exists())

    def test_rows_that_together_exceed_the_budget_save_nothing(self):
        response = self.upload(workbook_file([
            (self.cook.employee_id, dt.date(2026, 7, 3), 600),
            (self.clerk.employee_id, dt.date(2026, 7, 3), 600),
        ]))

        self.assertEqual(response.status_code, 400)
        self.assertIn('exceed', str(response.data['error']))
        self.assertFalse(MessFoodingDebited.objects.exists())

    def test_an_employee_of_another_company_is_rejected(self):
        response = self.upload(workbook_file([(self.outsider.employee_id, dt.date(2026, 7, 3), 10)]))

        self.assertEqual(response.status_code, 400)
        self.assertIn('not found in this company', str(response.data['error']))

    def test_empty_file_and_missing_parameters(self):
        self.assertIn('No data rows', str(self.upload(workbook_file([])).data['error']))

        response = self.api(self.root).post(f'{DEBITED}bulk-upload/', {}, format='multipart')
        self.assertEqual(response.status_code, 400)
        self.assertIn('file is required', str(response.data['error']))

    def test_a_header_outside_the_callers_scope_is_not_found(self):
        response = self.upload(
            workbook_file([(self.cook.employee_id, dt.date(2026, 7, 3), 10)]),
            user=self.alice, mess_fooding_header_id=self.annex_header.pk,
        )

        self.assertEqual(response.status_code, 400)
        self.assertIn('not found or access denied', str(response.data['error']))

    def test_the_downloaded_template_uploads_back_unchanged(self):
        """
        Download a template for a header that already has entries, then upload it as-is.

        The template writes empty strings into two spare rows after the existing records;
        those must be treated as blank rows, not as rows missing an employee, date and amount.
        """
        self.debit(self.header, self.cook, '100', day=3)

        template = self.api(self.root).get(f'{DEBITED}bulk-download-template/', {
            'company_id': self.alpha.pk, 'pay_period_id': self.period.pk,
            'mess_fooding_header_id': self.header.pk,
        })
        self.assertEqual(template.status_code, 200)

        response = self.upload(SimpleUploadedFile('t.xlsx', template.content, content_type=XLSX))

        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(MessFoodingDebited.objects.filter(mess_fooding_header=self.header).count(), 1)


class TemplateTest(MessFoodingTestBase):

    def download(self, **params):
        query = {
            'company_id': self.alpha.pk, 'pay_period_id': self.period.pk,
            'mess_fooding_header_id': self.header.pk, **params,
        }
        return self.api(self.root).get(f'{DEBITED}bulk-download-template/', query)

    def test_template_carries_totals_and_existing_entries(self):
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

    def test_budget_validation_checks_the_net_balance_cell(self):
        """It used to reference a cell nothing wrote, so Excel never refused an entry."""
        ws = openpyxl.load_workbook(io.BytesIO(self.download().content)).active

        formula = ws.data_validations.dataValidation[0].formula1
        self.assertIn(f'$D${_ROW_NET_BALANCE}>=0', formula)

    def test_missing_parameters_are_rejected(self):
        response = self.download(mess_fooding_header_id='')

        self.assertGreaterEqual(response.status_code, 400)
        self.assertIn('Mess Fooding Header ID is required', str(response.data['error']))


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
