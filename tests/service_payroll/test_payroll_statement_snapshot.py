"""
An approved payroll statement keeps the bank/cash split the approvers signed.

The run statement's Summary (Particulars, Salary Payment) and the main report used to read
every employee's *current* bank details on each download. A joiner paid in cash in July who
got a bank account in August moved July's salary from the cash row to the bank row, and the
re-downloaded July statement no longer matched the one the Managing Director approved.

Approval now freezes each record's classification (run_summary.snapshot_payment_details);
these pin that, that Already Paid / Due stay live, that reversal unfreezes, and the backfill
for runs approved before the snapshot existed.
"""

import io
from datetime import date
from decimal import Decimal
from unittest import mock

from django.core.management import call_command
from django.http import HttpResponse
from rest_framework import status
from rest_framework.test import APITestCase

from employee.models import EmployeeBankInformation, EmployeeBasicInformation
from service_payroll.models import PayrollRecord, PayrollRecordPayment
from service_payroll.utils.utils_payroll import run_summary
from service_payroll.utils.utils_payroll.utils_payroll_signatory_handler import (
    PayrollSignatoryHandler,
)

from tests.service_payroll.test_payroll_run_summary import PayrollRunSummaryTests


class PayrollStatementSnapshotTests(APITestCase):
    # The summary tests' two-location, one-bank/one-cash run, without their tests.
    setUp = PayrollRunSummaryTests.setUp
    _employee = PayrollRunSummaryTests._employee
    _summary = PayrollRunSummaryTests._summary
    _table = staticmethod(PayrollRunSummaryTests._table)
    _row = staticmethod(PayrollRunSummaryTests._row)

    # ── helpers ──────────────────────────────────────────────────────────────
    def _employee_b(self):
        return EmployeeBasicInformation.objects.get(employee_id='EMP-B')

    def _record(self, employee_id):
        return PayrollRecord.objects.get(payroll_run=self.run, employee__employee_id=employee_id)

    def _approve(self):
        with mock.patch(
            'service_payroll.utils.utils_payroll.utils_payroll_signatory_handler.'
            'post_payroll_accrual'
        ):
            PayrollSignatoryHandler().on_approved(str(self.run.pk), {})
        self.run.refresh_from_db()
        self.assertEqual(self.run.status, 'APPROVED')

    def _give_b_a_bank_account(self):
        EmployeeBankInformation.objects.create(
            employee_id=self._employee_b(), bank_name='Dutch Bangla', account_number='999')

    def _tables(self, *titles):
        summary = self._summary()
        return {t: self._table(summary, t)['rows'] for t in titles}

    def _main_report_records(self):
        """``employee_records`` the main report PDF is rendered from."""
        captured = {}

        def fake_pdf(request, data, filename_base):
            captured['data'] = data
            return HttpResponse(b'%PDF', content_type='application/pdf')

        with mock.patch(
            'service_payroll.utils.utils_payroll.utils_payroll.'
            'PayrollRunExportUtils._export_main_report_pdf', side_effect=fake_pdf,
        ):
            response = self.client.get(
                f'/api/service_payroll/payroll-runs/export-main-report/'
                f'?company={self.company.pk}&payroll_run={self.run.pk}'
                f'&system_generated=false&type=pdf')
        self.assertEqual(response.status_code, status.HTTP_200_OK, getattr(response, 'data', ''))
        return {r['employee_id']: r for r in captured['data']['employee_records']}

    # ── approval freezes ─────────────────────────────────────────────────────
    def test_approval_stamps_every_record(self):
        self._approve()

        a, b = self._record('EMP-A'), self._record('EMP-B')
        self.assertEqual((a.approved_payment_type, a.approved_bank_name, a.approved_account_number),
                         ('BANK', 'City Bank', '123'))
        self.assertEqual((b.approved_payment_type, b.approved_bank_name), ('CASH', ''))

    def test_particulars_and_salary_payment_do_not_move_after_approval(self):
        self._approve()
        before = self._tables('Particulars', 'Salary Payment')

        # August: the cash joiner gets an account, the other changes bank.
        self._give_b_a_bank_account()
        EmployeeBankInformation.objects.filter(
            employee_id__employee_id='EMP-A').update(bank_name='Prime Bank', account_number='777')

        self.assertEqual(self._tables('Particulars', 'Salary Payment'), before)

    def test_an_unapproved_run_still_reads_live_details(self):
        self._give_b_a_bank_account()

        labels = [r['label'] for r in self._tables('Salary Payment')['Salary Payment']]

        self.assertEqual(labels, ['City Bank', 'Dutch Bangla', 'Grand Total'])

    def test_paid_and_due_follow_payments_but_keep_the_frozen_rows(self):
        self._approve()
        self._give_b_a_bank_account()
        PayrollRecord.objects.filter(pk=self._record('EMP-B').pk).update(is_paid=True)

        tables = self._tables('Salary Payment', 'Salary Already Paid', 'Due Salary')

        paid_labels = [r['label'] for r in tables['Salary Already Paid']]
        self.assertEqual(paid_labels, ['City Bank', 'Cash Payment', 'Total Payment'])
        self.assertEqual([r['label'] for r in tables['Due Salary']], ['Total Payment'])
        # Paid + Due is still Salary Payment, row by row.
        grand = next(r for r in tables['Salary Payment'] if r['label'] == 'Grand Total')
        paid_total = next(r for r in tables['Salary Already Paid'] if r['label'] == 'Total Payment')
        self.assertEqual(grand['values'], paid_total['values'])

    def test_main_report_agrees_with_the_frozen_split(self):
        self._approve()
        self._give_b_a_bank_account()

        records = self._main_report_records()

        self.assertEqual(records['EMP-A']['bank_name'], 'City Bank')
        self.assertEqual(records['EMP-B']['bank_name'], 'Not Available')
        self.assertEqual(records['EMP-B']['account_number'], 'Not Available')

    def test_main_report_treats_a_dash_bank_as_cash_like_the_top_sheet(self):
        EmployeeBankInformation.objects.create(
            employee_id=self._employee_b(), bank_name='-', account_number='-')

        records = self._main_report_records()

        self.assertEqual(records['EMP-B']['bank_name'], 'Not Available')

    def test_the_pdf_still_renders_once_approved(self):
        self._approve()
        response = self.client.get(
            f'/api/service_payroll/payroll-runs/export-payroll/'
            f'?company={self.company.pk}&payroll_run={self.run.pk}&type=pdf')
        self.assertEqual(response.status_code, status.HTTP_200_OK)

    # ── reversal ─────────────────────────────────────────────────────────────
    def test_reversal_out_of_approved_clears_the_snapshot(self):
        from service_payroll.utils.utils_payroll.utils_payroll_reversal_workflow import (
            PayrollReversalUtils,
        )
        self._approve()

        with mock.patch(
            'service_payroll.utils.utils_payroll.utils_payroll_reversal_workflow.'
            'reverse_payroll_run_vouchers', return_value=[],
        ):
            PayrollReversalUtils().reverse_run(self.run, set_status='CALCULATED')

        self.assertFalse(PayrollRecord.objects.filter(payroll_run=self.run)
                         .exclude(approved_payment_type='').exists())

    def test_reversal_that_keeps_the_run_approved_keeps_the_snapshot(self):
        from service_payroll.utils.utils_payroll.utils_payroll_reversal_workflow import (
            PayrollReversalUtils,
        )
        self._approve()

        with mock.patch(
            'service_payroll.utils.utils_payroll.utils_payroll_reversal_workflow.'
            'reverse_payroll_run_vouchers', return_value=[],
        ):
            PayrollReversalUtils().reverse_run(self.run, set_status='APPROVED')

        self.assertEqual(self._record('EMP-B').approved_payment_type, 'CASH')

    # ── backfill ─────────────────────────────────────────────────────────────
    def _approved_without_snapshot(self):
        self._approve()
        run_summary.clear_payment_snapshot(self.run)

    def _pay_b_in(self, method, **extra):
        record = self._record('EMP-B')
        PayrollRecordPayment.objects.create(
            payroll_run=self.run, employee=record.employee, payroll_record=record,
            amount=Decimal('1000.00'), payment_date=date(2025, 2, 5), payment_method=method,
            **extra)

    def test_backfill_freezes_a_cash_paid_joiner_as_cash_despite_a_new_account(self):
        self._approved_without_snapshot()
        self._pay_b_in('CASH')
        self._give_b_a_bank_account()

        call_command('backfill_payroll_payment_snapshot', run=[self.run.pk], stdout=io.StringIO())

        b = self._record('EMP-B')
        self.assertEqual(b.approved_payment_type, 'CASH')
        labels = [r['label'] for r in self._tables('Salary Payment')['Salary Payment']]
        self.assertEqual(labels, ['City Bank', 'Cash Payment', 'Grand Total'])

    def test_backfill_uses_current_details_when_payments_are_not_all_cash(self):
        self._approved_without_snapshot()
        self._pay_b_in('CASH')
        self._pay_b_in('BANK')
        self._give_b_a_bank_account()

        call_command('backfill_payroll_payment_snapshot', run=[self.run.pk], stdout=io.StringIO())

        self.assertEqual(self._record('EMP-B').approved_bank_name, 'Dutch Bangla')

    def test_backfill_ignores_ledger_rows_that_were_themselves_backfilled(self):
        # The payment-ledger migration wrote CASH as a default; it says nothing about the
        # method actually used.
        self._approved_without_snapshot()
        self._pay_b_in('CASH', is_backfilled=True)
        self._give_b_a_bank_account()

        call_command('backfill_payroll_payment_snapshot', run=[self.run.pk], stdout=io.StringIO())

        self.assertEqual(self._record('EMP-B').approved_payment_type, 'BANK')

    def test_backfill_dry_run_writes_nothing_and_reports_the_move(self):
        self._approved_without_snapshot()
        self._pay_b_in('CASH')
        self._give_b_a_bank_account()
        out = io.StringIO()

        call_command('backfill_payroll_payment_snapshot', run=[self.run.pk], dry_run=True, stdout=out)

        self.assertEqual(self._record('EMP-B').approved_payment_type, '')
        self.assertIn('1 change cash/bank', out.getvalue())

    def test_backfill_leaves_existing_snapshots_unless_overwrite(self):
        self._approve()
        PayrollRecord.objects.filter(pk=self._record('EMP-A').pk).update(approved_bank_name='Old')

        call_command('backfill_payroll_payment_snapshot', run=[self.run.pk], stdout=io.StringIO())
        self.assertEqual(self._record('EMP-A').approved_bank_name, 'Old')

        call_command('backfill_payroll_payment_snapshot', run=[self.run.pk], overwrite=True,
                     stdout=io.StringIO())
        self.assertEqual(self._record('EMP-A').approved_bank_name, 'City Bank')

    def test_backfill_skips_runs_that_are_not_approved(self):
        self._pay_b_in('CASH')

        call_command('backfill_payroll_payment_snapshot', run=[self.run.pk], stdout=io.StringIO())

        self.assertEqual(self._record('EMP-B').approved_payment_type, '')
