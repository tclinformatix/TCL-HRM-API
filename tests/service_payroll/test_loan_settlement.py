"""
Settling a loan outside payroll: the request, the money, and everything it has to agree with.

What matters here is that one debt is never collected twice and never forgotten. It lives in
four places (the balance, the installment schedule, the arrears payroll carried forward, and
whatever payroll has already calculated), so most cases move money and then ask all four.
"""

import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta
from decimal import Decimal
from io import BytesIO, StringIO
from unittest import mock

from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.management import call_command
from django.db import IntegrityError, connections, transaction
from django.test import TransactionTestCase, override_settings
from rest_framework.exceptions import ValidationError
from rest_framework.test import APIClient

from business_company.models import Company, CompanyLocation
from employee.models import EmployeeBasicInformation
from service_payroll.models import (
    ERPVoucherReference, EmployeeLoan, LoanDisbursement, LoanInstallmentSchedule, LoanRepayment,
    LoanSettings, LoanSettlement, LoanSettlementReceipt, LoanType, OutstandingDeductions,
    PayrollLineItem, PayrollRecord, PayrollSyncIssue,
)
from service_payroll.utils._utils_loan.settlement import arrears, conflicts, receipts
from service_payroll.utils._utils_loan.settlement.signatory_handler import (
    LoanSettlementSignatoryHandler,
)
from service_payroll.utils._utils_loan.utils_loan_schedule import (
    create_schedule_for_loan, scheduled_deduction,
)
from service_payroll.utils.utils_payroll.calculation import waterfall
from service_payroll.utils.utils_payroll.utils_payroll_approval import PayrollApprovalUtil
from service_payroll.utils.utils_payroll.utils_payroll_reversal_workflow import (
    PayrollReversalUtils,
)
from tests.service_payroll.test_payroll_calculation import PayrollEngineTestCase

User = get_user_model()

URL = '/api/service_payroll/loan-settlements/'
MY_URL = '/api/service_payroll/loan/employee/settlements/'
REPAYMENTS = '/api/service_payroll/loan-repayments/'
MODULE = 'service_payroll.utils._utils_loan.settlement'

PDF = b'%PDF-1.4 proof'


def D(value):
    return Decimal(str(value)).quantize(Decimal('0.01'))


class SettlementTestCase(PayrollEngineTestCase):

    def setUp(self):
        super().setUp()
        self.finance = User.objects.create_superuser(
            username='EMP-B', password='x', email='finance@test.com')
        self.client = APIClient()
        self.client.force_authenticate(self.finance)

        self.erp = mock.Mock()
        self.erp.post_loan_settlement.side_effect = self._posted
        self.erp.reverse_voucher.return_value = {
            'outcome': 'reversed', 'reversal_voucher_no': 'RV-1', 'needs_attention': []}
        self.signatory = mock.Mock()
        for target, client in ((f'{MODULE}.receipts.ERPAccountingClient', self.erp),
                               (f'{MODULE}.backfill.ERPAccountingClient', self.erp),
                               (f'{MODULE}.workflow.ERPSignatoryClient', self.signatory)):
            patcher = mock.patch(target, return_value=client)
            patcher.start()
            self.addCleanup(patcher.stop)

    @staticmethod
    def _posted(payload):
        return {'journal_entry_id': f"JE-{payload['loan_settlement_receipt_id']}",
                'voucher_no': f"JV-{payload['loan_settlement_receipt_id']}",
                'amount': str(D(payload['principal_amount']) + D(payload['interest_amount'])),
                'status': 'SUBMITTED', 'bank_transaction_id': 'BT-1'}

    def _login(self, username):
        user, _ = User.objects.get_or_create(username=username, defaults={'email': f'{username}@t.co'})
        client = APIClient()
        client.force_authenticate(user)
        return client

    # ── the requests a screen makes ─────────────────────────────────────────
    def _ok(self, response, code=200):
        self.assertEqual(response.status_code, code, getattr(response, 'data', response))
        return response.data

    def _refused(self, response, *words):
        self.assertEqual(response.status_code, 400, getattr(response, 'data', response))
        for word in words:
            self.assertIn(word, response.data['error'])

    def _create(self, loan, client=None, url=URL, **data):
        return (client or self.client).post(f'{url}create/', {
            'loan': loan.pk, 'settlement_date': '2025-01-10', **data}, format='json')

    def _approved(self, loan, **data):
        pk = self._ok(self._create(loan, **data), 201)['id']
        self._ok(self.client.post(f'{URL}{pk}/submit/'))
        with self.captureOnCommitCallbacks(execute=True):
            LoanSettlementSignatoryHandler().on_approved(pk, {})
        settlement = LoanSettlement.objects.get(pk=pk)
        self.assertEqual(settlement.status, 'APPROVED')
        return settlement

    def _receive(self, settlement, amount=None, on='2025-01-10', **data):
        return self.client.post(f'{URL}{settlement.pk}/receive/', {
            'amount': amount, 'receipt_date': on, 'payment_method': 'BANK',
            'erp_bank_account_id': '7', **data}, format='json')

    def _void(self, receipt, reason='Bounced'):
        return self.client.post(
            f'{URL}{receipt.settlement_id}/receipts/{receipt.pk}/void/', {'reason': reason},
            format='json')

    # ── what a loan looks like now ──────────────────────────────────────────
    def _loan_state(self, loan):
        loan.refresh_from_db()
        return {
            'status': loan.status, 'balance': loan.remaining_balance, 'paid': loan.total_paid,
            'installment': loan.installment_amount, 'interest': loan.interest_outstanding,
            'payable': loan.total_payable,
            'rows': list(
                LoanInstallmentSchedule.objects.filter(loan=loan).order_by('installment_no')
                .values_list('installment_no', 'due_date', 'principal_component',
                             'interest_component', 'total_amount', 'paid_amount', 'is_paid')),
            'arrears': [(row.pk, row.outstanding, row.outstanding_sources, row.total_outstanding)
                        for row in OutstandingDeductions.objects.order_by('pk')],
        }

    def _interest_loan(self, method=None, amount='12000.00', months=12, rate='12',
                       interest_method='FLAT'):
        """Installments of 1,000 + 120 interest, the first due on 31 January 2025."""
        LoanSettings.objects.update_or_create(company=self.company, defaults={
            'enable_interest': True,
            **({'settlement_interest_method': method} if method else {})})
        loan = self._loan(self.employee_a, amount=amount)
        loan.loan_type.interest_method = interest_method
        loan.loan_type.save()
        loan.interest_rate = Decimal(rate)
        loan.total_installments = months
        loan.loan_date = date(2025, 1, 1)
        loan.repayment_start_date = date(2025, 1, 31)
        loan.save()
        create_schedule_for_loan(loan, start_date=loan.repayment_start_date)
        loan.refresh_from_db()
        return loan


class ReceivingMoneyTests(SettlementTestCase):

    def test_a_loan_is_settled_in_two_payments(self):
        loan = self._loan(self.employee_a, amount='60000.00', installment='5000.00')
        settlement = self._approved(loan, settlement_type='FULL')
        self.assertEqual(self._loan_state(loan)['balance'], D(60000), 'Approval moved money.')

        data = self._ok(self._receive(settlement, '20000'))
        self.assertEqual(data['status'], 'PARTIALLY_RECEIVED')
        state = self._loan_state(loan)
        self.assertEqual((state['balance'], state['paid'], state['status']),
                         (D(40000), D(20000), 'DISBURSED'))

        # No amount: whatever is left.
        data = self._ok(self._receive(settlement))
        self.assertEqual(data['status'], 'COMPLETED')
        state = self._loan_state(loan)
        self.assertEqual((state['balance'], state['status']), (D(0), 'COMPLETED'))

        amounts = [call.args[0]['principal_amount'] for call in
                   self.erp.post_loan_settlement.call_args_list]
        self.assertEqual(amounts, ['20000.00', '40000.00'])
        self.assertEqual(ERPVoucherReference.objects.filter(
            source_type='EMP_LOAN_SETTLE',
            status__in=ERPVoucherReference.LIVE_STATUSES).count(), 2)
        self.assertEqual(set(loan.repayments.values_list('source', flat=True)), {'SETTLEMENT'})

        # And payroll takes nothing more.
        run = self._payroll_run(self.period_jan, [self.location_a], [self.employee_a])
        self._calculate(run, self.employee_a)
        self.assertFalse(PayrollLineItem.objects.filter(loan=loan).exists())

    def test_nothing_is_kept_when_erp_refuses(self):
        loan = self._loan(self.employee_a)
        settlement = self._approved(loan)
        before = self._loan_state(loan)
        self.erp.post_loan_settlement.side_effect = ValidationError('Period is closed')

        self._refused(self._receive(settlement), 'Period is closed')

        self.assertEqual(self._loan_state(loan), before)
        settlement.refresh_from_db()
        self.assertEqual((settlement.status, settlement.amount_received), ('APPROVED', D(0)))
        self.assertFalse(LoanSettlementReceipt.objects.exists())
        self.assertFalse(LoanRepayment.objects.exists())

    def test_no_money_before_approval_or_after_completion(self):
        loan = self._loan(self.employee_a)
        pk = self._ok(self._create(loan), 201)['id']
        settlement = LoanSettlement.objects.get(pk=pk)
        self._refused(self._receive(settlement), 'draft')
        self._ok(self.client.post(f'{URL}{pk}/submit/'))
        self._refused(self._receive(settlement), 'pending approval')
        LoanSettlementSignatoryHandler().on_approved(pk, {})
        self._ok(self._receive(settlement))
        self._refused(self._receive(settlement, '1'), 'completed')
        self.assertEqual(self.erp.post_loan_settlement.call_count, 1)

    def test_what_is_entered_is_checked(self):
        settlement = self._approved(self._loan(self.employee_a))
        self._refused(self._receive(settlement, '12000.01'), 'Only 12000.00')
        self._refused(self._receive(settlement, '-5'), 'more than zero')
        self._refused(self._receive(settlement, 'NaN'))
        self._refused(self._receive(settlement, 'abc'), 'not a valid number')
        self._refused(self._receive(
            settlement, on=str(date.today() + timedelta(days=2))), 'future')
        self._refused(self._receive(settlement, on='2020-01-01'), 'before the loan')
        self._refused(self._receive(settlement, payment_method='GIFT'), 'how the payment arrived')
        self._refused(self._receive(settlement, erp_bank_account_id=''), 'bank account')
        self._refused(self._receive(settlement, payment_method='CASH'), 'cash account')
        self._refused(self._receive(settlement, payment_method='CHEQUE'), 'cheque number')
        self.erp.post_loan_settlement.assert_not_called()

    def test_the_same_transfer_is_not_recorded_twice(self):
        settlement = self._approved(self._loan(self.employee_a))
        self._ok(self._receive(settlement, '3000', expected_received='0.00'))
        self._refused(self._receive(settlement, '3000', expected_received='0.00'),
                      'Another payment was recorded')

    def test_a_part_payment_stops_at_what_was_asked(self):
        loan = self._loan(self.employee_a)
        settlement = self._approved(loan, settlement_type='PARTIAL', amount='5000')
        self._refused(self._receive(settlement, '5001'), 'Only 5000.00')
        self.assertEqual(self._ok(self._receive(settlement, '5000'))['status'], 'COMPLETED')
        self.assertEqual(self._loan_state(loan)['balance'], D(7000))

    def test_payroll_deductions_since_approval_lower_what_can_be_received(self):
        loan = self._loan(self.employee_a)
        settlement = self._approved(loan)
        EmployeeLoan.objects.filter(pk=loan.pk).update(
            remaining_balance=D(11000), total_paid=D(1000))
        self._refused(self._receive(settlement, '12000'), 'Only 11000.00')
        self._ok(self._receive(settlement, '11000'))
        self.assertEqual(self._loan_state(loan)['status'], 'COMPLETED')

    def test_paying_less_each_month_without_a_schedule(self):
        loan = self._loan(self.employee_a)     # 12 payments of 1,000
        settlement = self._approved(
            loan, settlement_type='PARTIAL', amount='5000', reschedule_option='PAY_LESS')
        self._ok(self._receive(settlement))
        self.assertEqual(self._loan_state(loan)['installment'], D(584))   # 7,000 / 12, whole taka
        self._ok(self._void(settlement.receipts.get()))
        self.assertEqual(self._loan_state(loan)['installment'], D(1000))

    def test_finishing_sooner_keeps_the_installment(self):
        loan = self._loan(self.employee_a)
        self._ok(self._receive(self._approved(loan, settlement_type='PARTIAL', amount='5000')))
        self.assertEqual(self._loan_state(loan)['installment'], D(1000))


class InterestTests(SettlementTestCase):

    def _quote(self, loan, on, **params):
        return self._ok(self.client.get(
            f'{URL}quote/', {'loan_id': loan.pk, 'date': on, **params}))

    def test_accrued_is_the_loan_calculator_figure(self):
        loan = self._interest_loan()
        # 12,000 at 1% a month for 15 of 30 days.
        quote = self._quote(loan, '2025-01-16')
        self.assertEqual((quote['interest_due'], quote['payoff']), ('60.00', '12060.00'))

    def test_all_scheduled(self):
        quote = self._quote(self._interest_loan('SCHEDULED'), '2025-01-16')
        self.assertEqual((quote['interest_due'], quote['payoff']), ('1440.00', '13440.00'))

    def test_none_still_owes_what_is_already_due(self):
        loan = self._interest_loan('NONE')
        self.assertEqual(self._quote(loan, '2025-01-16')['interest_due'], '0.00')
        # Installments of 31 January and 28 February are due and unpaid.
        self.assertEqual(self._quote(loan, '2025-03-01')['interest_due'], '240.00')

    def test_an_approved_settlement_is_quoted_on_its_own_terms(self):
        settlement = self._approved(self._interest_loan('NONE'), settlement_date='2025-01-16')
        LoanSettings.objects.update(settlement_interest_method='SCHEDULED')
        quote = self._ok(self.client.get(
            f'{URL}quote/', {'settlement_id': settlement.pk, 'date': '2025-01-16'}))
        self.assertEqual(quote['receivable'], '12000.00')
        self._refused(self.client.get(f'{URL}quote/', {'settlement_id': 'x'}), 'not found')

    def test_a_waiver_needs_a_reason_and_clears_all_interest(self):
        loan = self._interest_loan('SCHEDULED')
        self._refused(self._create(loan, waive_interest=True), 'reason')
        settlement = self._approved(loan, waive_interest=True, waiver_reason='Hardship',
                                    settlement_date='2025-03-01')
        self.assertEqual(settlement.amount, D(12000))
        self._ok(self._receive(settlement, on='2025-03-01'))
        receipt = settlement.receipts.get()
        self.assertEqual((receipt.principal_amount, receipt.interest_amount), (D(12000), D(0)))
        state = self._loan_state(loan)
        self.assertEqual((state['status'], state['interest']), ('COMPLETED', D(0)))

    def test_every_method_closes_the_loan_and_a_void_puts_it_all_back(self):
        for method, interest in (('ACCRUED', '240.00'), ('SCHEDULED', '1440.00'), ('NONE', '240.00')):
            with self.subTest(method), transaction.atomic():
                loan = self._interest_loan(method)
                before = self._loan_state(loan)
                settlement = self._approved(loan, settlement_date='2025-03-01')
                self._ok(self._receive(settlement, on='2025-03-01'))
                receipt = settlement.receipts.get()
                self.assertEqual(receipt.interest_amount, Decimal(interest))
                state = self._loan_state(loan)
                self.assertEqual((state['status'], state['balance'], state['interest']),
                                 ('COMPLETED', D(0), D(0)))
                self.assertFalse(LoanInstallmentSchedule.objects.filter(
                    loan=loan, is_paid=False).exists())

                self._ok(self._void(receipt))
                self.assertEqual(self._loan_state(loan), before)
                transaction.set_rollback(True)

    def test_a_part_payment_finishes_sooner(self):
        loan = self._interest_loan()
        before = self._loan_state(loan)
        # January is overdue: 120 interest and 1,000 principal go there, 5,000 is ahead.
        settlement = self._approved(loan, settlement_type='PARTIAL', amount='6120',
                                    settlement_date='2025-02-01')
        self._ok(self._receive(settlement, on='2025-02-01'))
        receipt = settlement.receipts.get()
        self.assertEqual((receipt.principal_amount, receipt.interest_amount), (D(6000), D(120)))
        rows = list(LoanInstallmentSchedule.objects.filter(loan=loan, is_paid=False)
                    .order_by('installment_no'))
        self.assertEqual(sum(row.principal_component for row in rows), D(6000))
        self.assertLess(len(rows), 11)
        self.assertLessEqual(max(row.total_amount for row in rows), D(1120))
        self.assertEqual(rows[0].due_date, before['rows'][1][1])

        deduction = scheduled_deduction(EmployeeLoan.objects.get(pk=loan.pk))
        self.assertEqual(deduction['total'], rows[0].total_amount)

        self._ok(self._void(receipt))
        self.assertEqual(self._loan_state(loan), before)

    def test_a_part_payment_lowers_the_installment(self):
        loan = self._interest_loan()
        settlement = self._approved(loan, settlement_type='PARTIAL', amount='6120',
                                    settlement_date='2025-02-01', reschedule_option='PAY_LESS')
        self._ok(self._receive(settlement, on='2025-02-01'))
        rows = LoanInstallmentSchedule.objects.filter(loan=loan, is_paid=False)
        self.assertEqual(rows.count(), 11)
        self.assertEqual(sum(row.principal_component for row in rows), D(6000))
        self.assertLess(self._loan_state(loan)['installment'], D(1000))

    def test_a_reducing_balance_loan_replans_with_its_own_method(self):
        loan = self._interest_loan(interest_method='REDUCING_BALANCE')
        settlement = self._approved(loan, settlement_type='PARTIAL', amount='6000',
                                    settlement_date='2025-01-10')
        self._ok(self._receive(settlement, on='2025-01-10'))
        rows = list(LoanInstallmentSchedule.objects.filter(loan=loan, is_paid=False)
                    .order_by('installment_no'))
        self.assertEqual(sum(row.principal_component for row in rows), D(6000))
        self.assertEqual(rows[0].interest_component, D(60))
        self.assertGreater(rows[0].interest_component, rows[-1].interest_component)

    def test_several_payments_on_a_full_settlement_never_charge_interest_twice(self):
        for method in ('ACCRUED', 'SCHEDULED', 'NONE'):
            with self.subTest(method), transaction.atomic():
                loan = self._interest_loan(method)
                settlement = self._approved(loan, settlement_date='2025-03-01')
                asked = settlement.amount
                for amount in ('3000', '4000', None):
                    self._ok(self._receive(settlement, amount, on='2025-03-01'))
                settlement.refresh_from_db()
                self.assertEqual(settlement.amount_received, asked)
                self.assertEqual(settlement.principal_received, D(12000))
                self.assertEqual(self._loan_state(loan)['status'], 'COMPLETED')
                for receipt in LoanSettlementReceipt.objects.order_by('-pk'):
                    self._ok(self._void(receipt))
                self.assertEqual(self._loan_state(loan)['balance'], D(12000))
                transaction.set_rollback(True)

    def test_the_method_is_the_one_in_force_when_it_was_sent(self):
        loan = self._interest_loan('SCHEDULED')
        settlement = self._approved(loan, settlement_date='2025-01-10')
        LoanSettings.objects.update(settlement_interest_method='NONE')
        self._ok(self._receive(settlement))
        self.assertEqual(settlement.receipts.get().interest_amount, D(1440))

    def test_interest_off_means_all_principal(self):
        loan = self._loan(self.employee_a)
        EmployeeLoan.objects.filter(pk=loan.pk).update(interest_rate=D(12))
        self.assertEqual(self._quote(loan, '2025-01-16')['payoff'], '12000.00')


class ArrearsTests(SettlementTestCase):

    def _owes(self, loan, amount='4000.00', other='1500.00'):
        """A December shortfall: part of it this loan's, part another loan's."""
        run = self._payroll_run(self.period_dec, [self.location_a], [self.employee_a], 'December')
        record = PayrollRecord.objects.create(payroll_run=run, employee=self.employee_a)
        self.key = 'Outstanding Loan Repayment'
        return OutstandingDeductions.objects.create(
            employee=self.employee_a, payroll_run=run, payroll_record=record,
            total_outstanding=D(amount) + D(other),
            outstanding={self.key: float(D(amount) + D(other))},
            outstanding_sources={self.key: [
                {'source_type': waterfall.SOURCE_LOAN, 'source_id': loan.pk, 'amount': float(amount)},
                {'source_type': waterfall.SOURCE_LOAN, 'source_id': 999999, 'amount': float(other)},
            ]})

    def test_a_payment_comes_off_the_arrears_of_that_loan_only(self):
        loan = self._loan(self.employee_a)
        row = self._owes(loan)
        before = self._loan_state(loan)
        settlement = self._approved(loan, settlement_type='PARTIAL', amount='3000')
        self._ok(self._receive(settlement))

        row.refresh_from_db()
        self.assertEqual(row.total_outstanding, D(2500))
        self.assertEqual(row.outstanding[self.key], 2500.0)
        self.assertEqual([item['amount'] for item in row.outstanding_sources[self.key]],
                         [1000.0, 1500.0])
        self.assertEqual(arrears.owed(loan), D(1000))

        self._ok(self._void(settlement.receipts.get()))
        self.assertEqual(self._loan_state(loan), before)
        row.refresh_from_db()
        self.assertEqual(row.payment_history or [], [])

    def test_settling_in_full_clears_them_all(self):
        loan = self._loan(self.employee_a)
        row = self._owes(loan)
        self._ok(self._receive(self._approved(loan)))
        row.refresh_from_db()
        self.assertEqual(row.total_outstanding, D(1500))
        self.assertEqual(arrears.owed(loan), D(0))


class PayrollInterplayTests(SettlementTestCase):

    def _run_with(self, loan, status='CALCULATED'):
        run = self._payroll_run(self.period_jan, [self.location_a], [loan.employee], 'January')
        self._calculate(run, loan.employee)
        run.status = status
        run.save()
        return run

    def test_a_calculated_run_is_flagged_and_cannot_be_finalized(self):
        loan = self._loan(self.employee_a)
        settlement = self._approved(loan)
        run = self._run_with(loan)
        with self.captureOnCommitCallbacks(execute=True):
            self._ok(self._receive(settlement))

        issue = PayrollSyncIssue.objects.get(payroll_run=run, source=conflicts.SYNC_SOURCE)
        # Dismissing the warning does not make the figures right.
        issue.dismissal, issue.dismissed_at = 'DISMISSED', issue.last_detected_at
        issue.save()
        with self.assertRaisesMessage(ValidationError, 'Recalculate payroll'):
            conflicts.assert_run_is_current(run)

    def test_a_run_that_knows_of_the_payment_is_fine(self):
        loan = self._loan(self.employee_a)
        self._ok(self._receive(self._approved(loan, settlement_type='PARTIAL', amount='5000')))
        conflicts.assert_run_is_current(self._run_with(loan))

    def test_a_finalized_run_blocks_money_it_would_take_again(self):
        loan = self._loan(self.employee_a)
        settlement = self._approved(loan)
        self._run_with(loan, 'FINALIZED')
        self._refused(self._receive(settlement), 'January', 'awaiting approval')
        self.assertEqual(self._loan_state(loan)['balance'], D(12000))
        self.erp.post_loan_settlement.assert_not_called()
        # Leaving that installment for the run is fine.
        self._ok(self._receive(settlement, '11000'))

    def test_payroll_clearing_the_loan_closes_the_request_and_its_reversal_reopens_it(self):
        loan = self._loan(self.employee_a, amount='1000.00')
        settlement = self._approved(loan)
        run = self._run_with(loan)
        PayrollApprovalUtil()._process_financial_updates(run)
        settlement.refresh_from_db()
        self.assertEqual(self._loan_state(loan)['status'], 'COMPLETED')
        self.assertEqual((settlement.status, settlement.auto_closed_from), ('CANCELLED', 'APPROVED'))
        self.assertIn('payroll', settlement.close_reason)

        PayrollReversalUtils()._reverse_loan_repayments(run)
        settlement.refresh_from_db()
        self.assertEqual(self._loan_state(loan)['balance'], D(1000))
        self.assertEqual((settlement.status, settlement.close_reason), ('APPROVED', ''))

    def test_approval_saves_interest_and_reversal_reopens_the_installment(self):
        loan = self._interest_loan()
        before = self._loan_state(loan)
        run = self._run_with(loan)
        PayrollApprovalUtil()._process_financial_updates(run)
        state = self._loan_state(loan)
        self.assertEqual((state['balance'], state['interest']), (D(11000), D(1320)))
        self.assertEqual(loan.repayments.get().source, 'PAYROLL')
        self.assertTrue(state['rows'][0][-1])

        PayrollReversalUtils()._reverse_loan_repayments(run)
        after = self._loan_state(loan)
        self.assertEqual({**after, 'status': before['status']}, before)

    def test_voiding_after_payroll_has_moved_on_keeps_the_schedule_whole(self):
        loan = self._interest_loan()
        settlement = self._approved(loan, settlement_type='PARTIAL', amount='5000')
        self._ok(self._receive(settlement))
        PayrollApprovalUtil()._process_financial_updates(self._run_with(loan))
        collected = loan.repayments.get(source='PAYROLL')

        self._ok(self._void(settlement.receipts.get()))
        loan.refresh_from_db()
        self.assertEqual(loan.remaining_balance, D(12000) - collected.principal_amount)
        rows = LoanInstallmentSchedule.objects.filter(loan=loan, is_paid=False)
        self.assertEqual(sum(row.principal_component for row in rows), loan.remaining_balance)
        numbers = list(LoanInstallmentSchedule.objects.filter(loan=loan)
                       .values_list('installment_no', flat=True))
        self.assertEqual(len(numbers), len(set(numbers)))

    def test_payroll_is_unchanged_for_a_loan_nobody_settles(self):
        loan = self._loan(self.employee_a)
        run = self._run_with(loan)
        self.assertEqual(PayrollLineItem.objects.filter(
            loan=loan, line_item_type__startswith='MONTHLY').get().amount, D(1000))
        PayrollApprovalUtil()._process_financial_updates(run)
        self.assertEqual(self._loan_state(loan)['balance'], D(11000))


class VoidTests(SettlementTestCase):

    def test_the_last_payment_comes_off_first(self):
        settlement = self._approved(self._loan(self.employee_a))
        self._ok(self._receive(settlement, '2000'))
        self._ok(self._receive(settlement, '3000'))
        first, second = settlement.receipts.order_by('pk')
        self._refused(self._void(first), 'later payment')
        self._refused(self._void(second, reason=' '), 'reason')
        self.assertEqual(self._ok(self._void(second))['status'], 'PARTIALLY_RECEIVED')
        self.assertEqual(self._ok(self._void(first))['status'], 'APPROVED')
        self._refused(self._void(first), 'already been voided')
        self.assertEqual(settlement.loan.repayments.count(), 0)
        self.assertEqual(self.erp.reverse_voucher.call_count, 2)

    def test_a_completed_loan_is_owed_again(self):
        loan = self._loan(self.employee_a)
        settlement = self._approved(loan)
        self._ok(self._receive(settlement))
        self._ok(self._void(settlement.receipts.get()))
        state = self._loan_state(loan)
        self.assertEqual((state['status'], state['balance'], state['paid']),
                         ('DISBURSED', D(12000), D(0)))
        # And can be received again.
        self._ok(self._receive(settlement))

    def test_erp_refusing_leaves_the_payment_standing(self):
        loan = self._loan(self.employee_a)
        settlement = self._approved(loan)
        self._ok(self._receive(settlement))
        self.erp.reverse_voucher.side_effect = ValidationError('Period is closed')
        self._refused(self._void(settlement.receipts.get()), 'Period is closed')
        self.assertEqual(self._loan_state(loan)['status'], 'COMPLETED')
        self.assertEqual(settlement.receipts.get().status, 'RECEIVED')

    def test_voiding_when_another_request_is_open(self):
        loan = self._loan(self.employee_a)
        settlement = self._approved(loan, settlement_type='PARTIAL', amount='2000')
        self._ok(self._receive(settlement))
        self._ok(self._create(loan), 201)
        self.assertEqual(self._ok(self._void(settlement.receipts.get()))['status'], 'CANCELLED')
        self.assertEqual(self._loan_state(loan)['balance'], D(12000))


class RequestTests(SettlementTestCase):

    def test_one_open_request_for_each_loan(self):
        loan = self._loan(self.employee_a)
        pk = self._ok(self._create(loan), 201)['id']
        self._refused(self._create(loan), 'already has an open settlement')
        with self.assertRaises(IntegrityError), transaction.atomic():
            LoanSettlement.objects.create(loan=loan, settlement_date=date(2025, 1, 1))
        self._ok(self.client.delete(f'{URL}{pk}/delete/'))
        self._ok(self._create(loan), 201)

    def test_only_a_loan_that_is_owed(self):
        for state in ('PENDING', 'APPROVED', 'COMPLETED', 'REJECTED'):
            with self.subTest(state):
                loan = self._loan(self.employee_a, status=state)
                if state in EmployeeLoan.RECOVERABLE_STATUSES:
                    continue
                self._refused(self._create(loan), 'still owed')

    def test_money_never_paid_out_cannot_be_settled(self):
        loan = self._loan(self.employee_a)
        LoanDisbursement.objects.create(
            loan=loan, disbursed_amount=D(8000), disbursement_date=date(2024, 6, 1), status='POSTED')
        self._refused(self._create(loan), '4000.00 of this loan')
        self._refused(self._create(loan, settlement_type='PARTIAL', amount='9000'), 'Only 8000.00')
        self._ok(self._create(loan, settlement_type='PARTIAL', amount='8000'), 201)

    def test_paying_everything_is_not_a_part_payment(self):
        loan = self._loan(self.employee_a)
        self._refused(self._create(loan, settlement_type='PARTIAL', amount='12000'), 'Settle in Full')
        self._refused(self._create(loan, settlement_type='PARTIAL'), 'Amount')

    def test_only_a_draft_changes(self):
        loan = self._loan(self.employee_a)
        pk = self._ok(self._create(loan), 201)['id']
        data = self._ok(self.client.patch(f'{URL}{pk}/update/', {
            'settlement_type': 'PARTIAL', 'amount': '900', 'reschedule_option': 'PAY_LESS'},
            format='json'))
        self.assertEqual((D(data['amount']), data['reschedule_option']), (D(900), 'PAY_LESS'))
        self._ok(self.client.post(f'{URL}{pk}/submit/'))
        self._refused(self.client.patch(f'{URL}{pk}/update/', {'amount': '1'}, format='json'))
        self._refused(self.client.delete(f'{URL}{pk}/delete/'))
        self._refused(self.client.post(f'{URL}{pk}/submit/'))

    def test_a_request_that_cannot_reach_erp_stays_a_draft(self):
        pk = self._ok(self._create(self._loan(self.employee_a)), 201)['id']
        self.signatory.create_approvals.side_effect = ValidationError('No signatories')
        self._refused(self.client.post(f'{URL}{pk}/submit/'), 'No signatories')
        self.assertEqual(LoanSettlement.objects.get(pk=pk).status, 'DRAFT')

    def test_cancelling_and_closing_early(self):
        loan = self._loan(self.employee_a)
        settlement = self._approved(loan)
        self._refused(self.client.post(f'{URL}{settlement.pk}/cancel/'), 'reason')
        self._refused(self.client.post(f'{URL}{settlement.pk}/close-short/', {'reason': 'x'}))
        self._ok(self._receive(settlement, '2000'))
        self._refused(self.client.post(f'{URL}{settlement.pk}/cancel/', {'reason': 'x'}))
        data = self._ok(self.client.post(
            f'{URL}{settlement.pk}/close-short/', {'reason': 'Will not pay the rest'}))
        self.assertEqual((data['status'], data['closed_short']), ('COMPLETED', True))
        self.assertEqual(self._loan_state(loan)['balance'], D(10000))

    def test_signatory_decisions(self):
        handler = LoanSettlementSignatoryHandler()
        loan = self._loan(self.employee_a)
        pk = self._ok(self._create(loan), 201)['id']
        self._ok(self.client.post(f'{URL}{pk}/submit/'))
        pushed = self.signatory.create_approvals.call_args.kwargs
        self.assertEqual((pushed['task_type'], pushed['hrm_object_id']), ('loan_settlement', pk))
        self.assertIs(pushed['replace_stale'], True)

        handler.on_rejected(pk, {})
        settlement = LoanSettlement.objects.get(pk=pk)
        self.assertEqual(settlement.status, 'REJECTED')
        handler.on_approved(pk, {})
        handler.on_approved(pk, {})
        settlement.refresh_from_db()
        self.assertEqual(settlement.status, 'APPROVED')

        self._ok(self._receive(settlement, '100'))
        self.assertIn('already been received', handler.rejection_refusal(pk))
        handler.on_rejected(pk, {})
        settlement.refresh_from_db()
        self.assertEqual(settlement.status, 'PARTIALLY_RECEIVED')

    def test_history_and_details(self):
        settlement = self._approved(self._loan(self.employee_a))
        self._ok(self._receive(settlement, '100'))
        data = self._ok(self.client.get(f'{URL}{settlement.pk}/details/'))
        self.assertEqual(len(data['receipts']), 1)
        self._ok(self.client.get(f'{URL}{settlement.pk}/history/'))
        listed = self._ok(self.client.get(f'{URL}fetch-all/', {
            'status': 'APPROVED,PARTIALLY_RECEIVED', 'search': 'EMP-A',
            'company_id': self.company.pk}))
        self.assertEqual(listed['count'], 1)


class AccessTests(SettlementTestCase):

    def setUp(self):
        super().setUp()
        allowed = mock.patch(
            'manage_permissions.manage_permission_decorators.check_user_permission',
            side_effect=lambda user, feature, action, company=None: (feature, action) in self.grants)
        allowed.start()
        self.addCleanup(allowed.stop)
        self.grants = {('my-loans', action) for action in
                       ('view', 'create', 'update', 'delete', 'submit')}

    def _scoped(self, *locations):
        """An HR user whose reach is this company and these locations."""
        patcher = mock.patch(
            'system_manager.utils.private_user_data.PrivateUserData._compute_user_company_and_location',
            side_effect=lambda request, jsonify=False, only_id=False: (
                ([self.company.pk], [row.pk for row in locations]) if only_id
                else ([self.company], list(locations))))
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_an_employee_settles_their_own_loan_and_no_other(self):
        me = self._login('EMP-A')
        mine, theirs = self._loan(self.employee_a), self._loan(self.employee_b)
        # A waiver is not theirs to give themselves.
        data = self._ok(self._create(mine, me, MY_URL, waive_interest=True, waiver_reason='x'), 201)
        pk = data['id']
        self.assertFalse(LoanSettlement.objects.get(pk=pk).waive_interest)
        self._refused(self._create(theirs, me, MY_URL), 'Loan not found')
        self._refused(me.get(f'{MY_URL}quote/', {'loan_id': theirs.pk}), 'Loan not found')
        other = self._ok(self._create(theirs), 201)['id']
        for call in (me.get(f'{MY_URL}{other}/details/'), me.post(f'{MY_URL}{other}/submit/'),
                     me.post(f'{MY_URL}{other}/cancel/'), me.delete(f'{MY_URL}{other}/delete/')):
            self._refused(call, 'not found')
        self.assertEqual(self._ok(me.get(f'{MY_URL}fetch-all/'))['count'], 1)

        self._ok(me.post(f'{MY_URL}{pk}/submit/'))
        self.assertEqual(self._ok(me.post(f'{MY_URL}{pk}/cancel/'))['status'], 'CANCELLED')

    def test_an_employee_cannot_reach_the_money(self):
        me = self._login('EMP-A')
        settlement = self._approved(self._loan(self.employee_a))
        self._refused(me.post(f'{MY_URL}{settlement.pk}/cancel/'), 'cannot be cancelled')
        self.assertEqual(me.post(f'{MY_URL}{settlement.pk}/receive/').status_code, 404)
        self.assertEqual(me.post(f'{URL}{settlement.pk}/receive/', {}).status_code, 403)

    def test_receiving_is_granted_apart_from_raising(self):
        clerk = self._login('EMP-A')
        self.grants = {('loan-repayments', action) for action in ('view', 'create', 'submit', 'update')}
        settlement = self._approved(self._loan(self.employee_a))
        self.assertEqual(clerk.post(f'{URL}{settlement.pk}/receive/', {}).status_code, 403)
        self.assertEqual(clerk.post(f'{URL}{settlement.pk}/receipts/1/void/', {}).status_code, 403)

    def test_hr_is_held_to_their_locations(self):
        hr = self._login('EMP-B')
        hidden = self._loan(self.employee_a)
        shown = self._loan(self.employee_b)
        settlement = self._approved(hidden)
        LoanRepayment.objects.create(loan=hidden, repayment_date=date(2025, 1, 2), amount_paid=D(1),
                                     principal_amount=D(1), interest_amount=D(0))
        self.finance.is_superuser = False
        self.finance.save()
        hr = self._login('EMP-B')
        self._scoped(self.location_b)
        self.grants = {('loan-repayments', action) for action in
                       ('view', 'create', 'receive', 'void', 'submit', 'update', 'export')}
        self._refused(self._create(hidden, hr), 'Loan not found')
        self._refused(hr.get(f'{URL}{settlement.pk}/details/'), 'not found')
        self._refused(hr.post(f'{URL}{settlement.pk}/receive/', {}), 'not found')
        self.assertEqual(self._ok(hr.get(f'{URL}fetch-all/'))['count'], 0)
        self.assertEqual(self._ok(hr.get(f'{REPAYMENTS}browse/'))['count'], 0)
        self.assertEqual([row['id'] for row in
                          self._ok(hr.get(f'{REPAYMENTS}open-loans/'))['results']], [shown.pk])
        other = Company.objects.create(name='Other', short_name='OT', company_type='LLC',
                                       email='o@test.com', status='ACTIVE')
        self.assertEqual(hr.get(f'{REPAYMENTS}browse/', {'company_id': other.pk}).status_code, 400)


class ProofTests(SettlementTestCase):

    def setUp(self):
        super().setUp()
        folder = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(folder.cleanup)
        storage = override_settings(MEDIA_ROOT=folder.name, STORAGES={
            'default': {'BACKEND': 'django.core.files.storage.FileSystemStorage'},
            'staticfiles': {'BACKEND': 'django.contrib.staticfiles.storage.StaticFilesStorage'}})
        storage.enable()
        self.addCleanup(storage.disable)

    def _upload(self, pk, name, content):
        return self.client.post(f'{URL}{pk}/attachments/',
                                {'files': SimpleUploadedFile(name, content)}, format='multipart')

    def test_upload_download_delete(self):
        pk = self._ok(self._create(self._loan(self.employee_a)), 201)['id']
        self._refused(self._upload(pk, 'slip.exe', b'MZ'), 'slip.exe')
        self._refused(self._upload(pk, 'slip.docx', b'PK'), 'only PDF')
        self._refused(self._upload(pk, 'slip.pdf', b'<script>'), 'not a valid PDF')
        data = self._ok(self._upload(pk, 'slip.pdf', PDF))
        attachment = data['attachments'][0]
        self.assertNotIn('file', attachment, 'The stored path is not for the browser.')
        response = self.client.get(f"{URL}{pk}/attachments/{attachment['id']}/")
        self.assertEqual(b''.join(response.streaming_content), PDF)
        data = self._ok(self.client.delete(f"{URL}{pk}/attachments/{attachment['id']}/"))
        self.assertEqual(data['attachments'], [])


class BrowsingTests(SettlementTestCase):

    def setUp(self):
        super().setUp()
        self.loan = self._loan(self.employee_a)
        self.other = self._loan(self.employee_b)
        run = self._payroll_run(self.period_dec, [self.location_a], [self.employee_a], 'December')
        self._calculate(run, self.employee_a)
        PayrollApprovalUtil()._process_financial_updates(run)
        self.loan.repayments.update(repayment_date=date(2025, 1, 5))
        self.settlement = self._approved(self.loan, settlement_type='PARTIAL', amount='5000')
        self._ok(self._receive(self.settlement, '3000', reference_no='=1+1'))

    def test_repayments_say_where_they_came_from(self):
        rows = self._ok(self.client.get(f'{REPAYMENTS}browse/'))['results']
        self.assertEqual([(row['source'], row['amount_paid'], row['balance_after']) for row in rows],
                         [('SETTLEMENT', '3000.00', '8000.00'), ('PAYROLL', '1000.00', '11000.00')])
        self.assertEqual(rows[0]['settlement_id'], self.settlement.pk)
        self.assertTrue(rows[0]['voucher'])
        self.assertEqual(rows[1]['pay_period_name'], 'December 2024')
        only = self._ok(self.client.get(f'{REPAYMENTS}browse/', {'source': 'PAYROLL'}))
        self.assertEqual(only['count'], 1)
        paged = self._ok(self.client.get(f'{REPAYMENTS}browse/', {'page': 2, 'page_size': 1}))
        self.assertEqual((paged['count'], len(paged['results'])), (2, 1))
        self._refused(self.client.get(f'{REPAYMENTS}browse/', {'date_from': 'soon'}), 'From date')

    def test_summary_and_open_loans(self):
        data = self._ok(self.client.get(f'{REPAYMENTS}summary/', {'company_id': self.company.pk}))
        self.assertEqual((data['repayments']['count'], D(data['repayments']['amount'])), (2, D(4000)))
        self.assertEqual((data['open_loans']['count'], D(data['open_loans']['outstanding'])),
                         (2, D(20000)))
        self.assertEqual((data['settlements']['awaiting_payment'],
                          D(data['settlements']['awaiting_amount']),
                          data['settlements']['payment_overdue']), (1, D(2000), 1))
        rows = self._ok(self.client.get(f'{REPAYMENTS}open-loans/', {'search': 'EMP-A'}))['results']
        self.assertEqual([(row['id'], row['settlement_status']) for row in rows],
                         [(self.loan.pk, 'PARTIALLY_RECEIVED')])
        self.assertEqual(self._ok(self.client.get(
            f'{REPAYMENTS}open-loans/', {'in_arrears': 'true'}))['count'], 0)

    def test_the_pickers(self):
        url = f'{REPAYMENTS}utils/'
        self.assertEqual([row['id'] for row in self._ok(
            self.client.get(url, {'static': 'true'}))['companies']], [self.company.pk])
        paid = self._loan(self.employee_a, status='COMPLETED')
        params = {'company_id': self.company.pk, 'loan': 'true', 'location': 'true',
                  'department': 'true', 'employee': 'true', 'loan_type': 'true'}
        data = self._ok(self.client.get(url, params))
        loans = {row['id'] for row in data['loans']['results']}
        self.assertEqual(loans, {self.loan.pk, self.other.pk})
        self.assertNotIn(paid.pk, loans)
        for key in ('locations', 'departments', 'employees', 'loan_types'):
            self.assertTrue(data[key]['results'], key)

    def test_the_export_opens_and_carries_no_formula(self):
        from openpyxl import load_workbook
        response = self.client.get(f'{REPAYMENTS}export/')
        self.assertEqual(response.status_code, 200)
        sheet = load_workbook(BytesIO(response.content)).active
        self.assertEqual(sheet.max_row, 3)
        for row in sheet.iter_rows(min_row=2):
            for cell in row:
                self.assertNotEqual(cell.data_type, 'f')

    def test_the_old_ways_to_change_a_repayment_are_gone(self):
        pk = self.loan.repayments.first().pk
        for method, path in (('post', 'create/'), ('put', f'{pk}/update/'), ('delete', f'{pk}/delete/')):
            self.assertEqual(getattr(self.client, method)(f'{REPAYMENTS}{path}').status_code, 404)
        self.assertEqual(self.client.get(f'{REPAYMENTS}fetch-all/').status_code, 200)

    def test_disbursement_names_the_page_that_undoes_it(self):
        from service_payroll.utils._utils_loan.utils_loan_disbursement import LoanDisbursementUtils
        utils = LoanDisbursementUtils.__new__(LoanDisbursementUtils)
        with self.assertRaisesMessage(ValidationError, 'Loan Repayments'):
            utils._refuse_if_recovered(self.loan)

    def test_dashboard_and_statement_still_read(self):
        from dashboard.providers import self_service
        self.assertTrue(hasattr(self_service, 'LoanSettlement'))
        response = self.client.get(f'/api/service_payroll/loan/{self.loan.pk}/detail/')
        self.assertEqual(response.status_code, 200)
        self.loan.refresh_from_db()
        self.assertEqual(self.loan.installments_paid, 1)


class BackfillTests(SettlementTestCase):

    def _manual(self, loan, amount='1000.00', on=date(2025, 1, 5)):
        loan.total_paid += D(amount)
        loan.remaining_balance -= D(amount)
        loan.save()
        return LoanRepayment.objects.create(
            loan=loan, repayment_date=on, amount_paid=D(amount), principal_amount=D(amount),
            interest_amount=D(0))

    def _voucher(self, source_type, source_id, amount):
        ERPVoucherReference.objects.create(
            company=self.company, source_type=source_type, source_id=str(source_id),
            journal_entry_id='1', voucher_no='JV', amount=D(amount), status='POSTED')

    def _run(self, *args):
        out = StringIO()
        call_command('backfill_loan_settlement_vouchers', f'--company={self.company.pk}', *args,
                     stdout=out)
        return out.getvalue()

    def test_only_what_the_ledger_is_missing(self):
        never, opened, owed = (self._loan(self.employee_a), self._loan(self.employee_a),
                               self._loan(self.employee_b))
        for loan in (never, opened, owed):
            self._manual(loan)
        # One opening balance struck after its repayment, one before.
        self._voucher('EMP_LOAN_OPENING', opened.pk, '11000')
        self._voucher('EMP_LOAN_OPENING', owed.pk, '12000')

        out = self._run()
        self.assertIn('1 ready', out)
        self.assertIn('2 skipped', out)
        self.erp.post_loan_settlement.assert_not_called()

        out = self._run('--bank-account=7', '--apply')
        self.assertIn('1 posted', out)
        owed.refresh_from_db()
        self.assertEqual(owed.remaining_balance, D(11000), 'The balance had already moved.')
        receipt = LoanSettlementReceipt.objects.get()
        self.assertEqual(receipt.settlement.loan_id, owed.pk)
        self._refused(self._void(receipt), 'cannot be voided')

        self.assertNotIn('posted', self._run('--bank-account=7', '--apply'))
        self.assertEqual(self.erp.post_loan_settlement.call_count, 1)


class ConcurrentReceiptTests(TransactionTestCase):
    """Real connections: the lock is the only thing between two clerks and one transfer."""

    def test_two_people_cannot_both_receive_the_last_payment(self):
        company = Company.objects.create(name='Lock Co', short_name='LC', company_type='LLC',
                                         email='lock@test.com', status='ACTIVE')
        employee = EmployeeBasicInformation.objects.create(
            employee_id='LOCK-1', employee_first_name='L', employee_last_name='K',
            employee_company=company, employee_status='Active',
            employee_joining_date=date(2024, 1, 1))
        loan = EmployeeLoan.objects.create(
            employee=employee, loan_amount=D(12000), remaining_balance=D(12000),
            loan_type=LoanType.objects.create(company=company, loan_name='P', loan_code='P'),
            interest_rate=D(0), loan_date=date(2024, 6, 1), repayment_start_date=date(2024, 7, 1),
            total_installments=12, installment_amount=D(1000), status='DISBURSED')
        settlement = LoanSettlement.objects.create(
            loan=loan, amount=D(12000), settlement_date=date(2025, 1, 1), status='APPROVED')

        def slow_post(payload):
            time.sleep(0.5)      # long enough for the other to be waiting on the lock
            return SettlementTestCase._posted(payload)

        def pay(_):
            try:
                receipts.receive(settlement.pk, {
                    'amount': '12000', 'receipt_date': '2025-01-10', 'payment_method': 'CASH',
                    'erp_cash_account_id': '1'}, None)
                return 'received'
            except ValidationError:
                return 'refused'
            finally:
                connections.close_all()

        with mock.patch(f'{MODULE}.receipts.ERPAccountingClient') as erp:
            erp.return_value.post_loan_settlement.side_effect = slow_post
            with ThreadPoolExecutor(2) as pool:
                outcomes = sorted(pool.map(pay, range(2)))
        self.assertEqual(outcomes, ['received', 'refused'])
        loan.refresh_from_db()
        self.assertEqual((loan.remaining_balance, loan.total_paid), (D(0), D(12000)))
        self.assertEqual(LoanSettlementReceipt.objects.count(), 1)


class SubmitCallbackTests(TransactionTestCase):
    """ERP calls back about a submission before it answers it."""

    def test_the_callback_does_not_wait_for_the_submit_that_caused_it(self):
        company = Company.objects.create(name='Callback Co', short_name='CB')
        location = CompanyLocation.objects.create(
            company=company, name='Site', short_name='S', location_id_prefix='S',
            address_line1='1 Road', city='Dhaka', country='BD')
        employee = EmployeeBasicInformation.objects.create(
            employee_id='CB1', employee_first_name='C', employee_last_name='B',
            employee_company=company, employee_working_location=location)
        loan = EmployeeLoan.objects.create(
            employee=employee, loan_amount=D(12000), remaining_balance=D(12000),
            loan_type=LoanType.objects.create(company=company, loan_name='P', loan_code='P'),
            interest_rate=D(0), loan_date=date(2024, 6, 1), repayment_start_date=date(2024, 7, 1),
            total_installments=12, installment_amount=D(1000), status='DISBURSED')
        settlement = LoanSettlement.objects.create(
            loan=loan, amount=D(12000), settlement_date=date(2025, 1, 1), status='DRAFT')
        client = APIClient()
        client.force_authenticate(User.objects.create_superuser(
            username='CB1', password='x', email='cb1@test.com'))

        def callback():
            try:
                with connections['default'].cursor() as cursor:
                    # Fail rather than hang if it needs a lock the submit holds.
                    cursor.execute("SET lock_timeout = '2s'")
                LoanSettlementSignatoryHandler().on_layer_advanced(
                    settlement.pk, [{'employee_id': 'CB2'}], {})
            finally:
                connections.close_all()

        def create_approvals(**kwargs):
            # Another connection, as ERP's request to HRM is, while submit() waits.
            with ThreadPoolExecutor(1) as pool:
                pool.submit(callback).result()

        with mock.patch(f'{MODULE}.workflow.ERPSignatoryClient') as erp, \
                mock.patch(f'{MODULE}.notifications.send') as send:
            erp.return_value.create_approvals.side_effect = create_approvals
            response = client.post(f'{URL}{settlement.pk}/submit/')

        self.assertEqual(response.status_code, 200, response.data)
        send.assert_called_once()
        settlement.refresh_from_db()
        self.assertEqual(settlement.status, 'PENDING')
