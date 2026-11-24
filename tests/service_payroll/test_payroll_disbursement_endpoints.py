"""
The Payroll Disbursement page's API, the payment reversal, and the ledger backfill.

* **The queue shows only work that is left** — approved runs with somebody unpaid.
* **Reading and paying accept either feature.** ``payroll-disbursement`` is the page's own
  grant; ``payroll-run-management`` is where paying lived before, and an existing grant
  must keep working.
* **Reversing a run's payments un-pays part-paid records too**, and marks the ledger rows
  reversed rather than deleting them; reversing only the vouchers does the same.
* **The backfill** writes one payment per record already paid, so totals read the same
  before and after, and recovers the bank advice where it can.
"""

import importlib
from datetime import date, timedelta
from decimal import Decimal
from unittest import mock

from django.apps import apps
from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.utils import timezone
from rest_framework import status

from service_payroll.models import (
    BankAdvice, BankAdviceLine, PayrollRecord, PayrollRecordPayment, PayrollRun,
)
from service_payroll.utils.utils_payroll.utils_payroll_reversal_workflow import (
    PayrollReversalUtils,
)

from .test_partial_disbursement import _PartialFixture

BASE = '/api/service_payroll/payroll/disbursement'


class DisbursementQueueTests(_PartialFixture):

    def _runs(self, **params):
        query = '&'.join(f'{k}={v}' for k, v in {'company_id': self.company.pk, **params}.items())
        response = self.client.get(f'{BASE}/runs/?{query}')
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.data)
        return response.data

    def _ids(self, data):
        rows = data.get('results', data) if isinstance(data, dict) else data
        return [row['id'] for row in rows]

    def test_an_approved_run_with_people_to_pay_is_queued(self):
        self.run.location.add(self.head_office, self.site)
        self.assertEqual(self._ids(self._runs()), [self.run.pk])

    def test_a_run_not_yet_approved_is_not_queued(self):
        self.run.location.add(self.head_office)
        self.run.status = 'CALCULATED'
        self.run.save(update_fields=['status'])
        self.assertEqual(self._ids(self._runs()), [])

    def test_a_paid_run_leaves_the_queue(self):
        self.run.location.add(self.head_office)
        self._pay([])
        self.assertEqual(PayrollRun.objects.get(pk=self.run.pk).status, 'PAID')
        self.assertEqual(self._ids(self._runs()), [])

    def test_the_queue_row_reports_progress(self):
        self.run.location.add(self.head_office)
        self._pay(['ADV001'], {'ADV001': '8500'})
        row = next(r for r in self._runs().get('results', []) if r['id'] == self.run.pk)
        self.assertEqual(row['partial_count'], 1)
        self.assertEqual(row['paid_total'], '8500.00')
        self.assertEqual(row['net_total'], '179900.00')
        self.assertEqual(row['outstanding_total'], '171400.00')
        self.assertEqual(row['record_count'], 4)

    def test_the_summary_totals_the_queue(self):
        self.run.location.add(self.head_office)
        self._pay(['ADV001'], {'ADV001': '8500'})
        self.client.post(f'{BASE}/{self.run.pk}/hold/',
                         {'employee_ids': ['ADV002'], 'reason': 'Investigation',
                          'category': 'INVESTIGATION'}, format='json')
        response = self.client.get(f'{BASE}/summary/?company_id={self.company.pk}')
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.data)
        data = response.data
        self.assertEqual(data['run_count'], 1)
        self.assertEqual(data['held_count'], 1)
        self.assertEqual(data['held_amount'], '92500.00')
        self.assertEqual(data['outstanding_total'], '171400.00')
        self.assertEqual(data['ready_total'], '78900.00')
        self.assertEqual(data['partial_count'], 1)
        self.assertEqual(data['awaiting_posting_count'], 1)

    def test_a_company_is_required(self):
        response = self.client.get(f'{BASE}/runs/')
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)


class DisbursementRunTests(_PartialFixture):

    def test_run_detail(self):
        response = self.client.get(f'{BASE}/{self.run.pk}/')
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.data)
        self.assertTrue(response.data['can_disburse'])
        self.assertEqual(response.data['net_total'], '179900.00')
        self.assertIn('disbursements', response.data['vouchers'])

    def test_an_unknown_run(self):
        response = self.client.get(f'{BASE}/999999/')
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    def test_records_by_state(self):
        self._pay(['ADV001'], {'ADV001': '8500'})
        self._pay(['ADV002'])

        def codes(state):
            response = self.client.get(f'{BASE}/{self.run.pk}/records/?state={state}')
            self.assertEqual(response.status_code, status.HTTP_200_OK, response.data)
            return [row['employee_id'] for row in response.data['results']]

        self.assertEqual(codes('payable'), ['ADV001', 'ADV003', 'ADV004'])
        self.assertEqual(codes('partial'), ['ADV001'])
        self.assertEqual(codes('paid'), ['ADV002'])
        self.assertEqual(codes('all'), ['ADV001', 'ADV002', 'ADV003', 'ADV004'])

        response = self.client.get(f'{BASE}/{self.run.pk}/records/?state=payable')
        adv001 = response.data['results'][0]
        self.assertEqual(adv001['amount_paid'], '8500.00')
        self.assertEqual(adv001['outstanding'], '40000.00')
        self.assertEqual(adv001['payment_status'], 'PARTIAL')

    def test_an_unknown_state_is_refused(self):
        response = self.client.get(f'{BASE}/{self.run.pk}/records/?state=nope')
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    def test_payments_list_the_ledger_with_vouchers(self):
        self._pay(['ADV001'], {'ADV001': '8500'})
        self._pay(['ADV001'])
        response = self.client.get(f'{BASE}/{self.run.pk}/payments/')
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.data)
        self.assertEqual(response.data['count'], 2)
        amounts = sorted(row['amount'] for row in response.data['results'])
        self.assertEqual(amounts, ['40000.00', '8500.00'])
        self.assertTrue(all(row['voucher'] and row['voucher']['voucher_no']
                            for row in response.data['results']))

    def test_a_paid_record_lists_every_voucher_it_was_paid_against(self):
        self._pay(['ADV001'], {'ADV001': '8500'}, url=f'{BASE}/{self.run.pk}/disburse/')
        self._pay(['ADV001'], url=f'{BASE}/{self.run.pk}/disburse/')
        self._pay(['ADV002'], url=f'{BASE}/{self.run.pk}/disburse/')
        response = self.client.get(f'{BASE}/{self.run.pk}/records/?state=paid')
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.data)
        rows = {row['employee_id']: row for row in response.data['results']}
        self.assertEqual(len(rows['ADV001']['vouchers']), 2)
        self.assertEqual(len(rows['ADV002']['vouchers']), 1)
        self.assertTrue(all(v['voucher_no'] for row in rows.values() for v in row['vouchers']))

        unpaid = self.client.get(f'{BASE}/{self.run.pk}/records/?state=payable')
        self.assertTrue(all(row['vouchers'] == [] for row in unpaid.data['results']))

    def test_a_future_payment_date_is_refused(self):
        tomorrow = (timezone.localdate() + timedelta(days=1)).isoformat()
        response, post = self._pay(['ADV001'], payment_date=tomorrow,
                                   url=f'{BASE}/{self.run.pk}/disburse/')
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn('future', str(response.data))
        post.assert_not_called()

    def test_today_is_an_allowed_payment_date(self):
        response, _ = self._pay(['ADV001'], payment_date=timezone.localdate().isoformat(),
                                url=f'{BASE}/{self.run.pk}/disburse/')
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.data)

    def test_disbursing_a_run_that_is_not_approved_is_refused(self):
        self.run.status = 'CALCULATED'
        self.run.save(update_fields=['status'])
        response, post = self._pay(['ADV001'], url=f'{BASE}/{self.run.pk}/disburse/')
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        post.assert_not_called()

    def test_settings_are_readable_with_defaults(self):
        response = self.client.get(f'{BASE}/settings/?company_id={self.company.pk}')
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.data)
        self.assertIn('default_payment_method', response.data)
        self.assertEqual(response.data['company'], self.company.pk)

    def test_hold_categories(self):
        response = self.client.get(f'{BASE}/hold-categories/')
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertIn('CLEARANCE_PENDING', [c['value'] for c in response.data])

    def test_the_hold_register(self):
        self.client.post(f'{BASE}/{self.run.pk}/hold/',
                         {'employee_ids': ['ADV002'], 'reason': 'Investigation'},
                         format='json')
        response = self.client.get(f'{BASE}/holds/?run_id={self.run.pk}&status=ACTIVE')
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.data)
        self.assertEqual([h['employee_id'] for h in response.data], ['ADV002'])
        self.assertEqual(response.data[0]['outstanding'], '92500.00')
        by_company = self.client.get(f'{BASE}/holds/?company_id={self.company.pk}')
        self.assertEqual(len(by_company.data), 1)


class DisbursementPermissionTests(_PartialFixture):
    """Either feature opens reading and paying; neither is required on top of the other."""

    def _as(self, *pairs):
        from manage_permissions.models import Action, Feature, Permission, UserPermission

        cache.clear()
        user = get_user_model().objects.create_user(
            username=f'P{abs(hash(pairs)) % 10**8}', password='pw123456',
            email=f'p{abs(hash(pairs)) % 10**8}@test.com')
        grant = UserPermission.objects.create(user=user)
        for feature_name, action_name in pairs:
            feature, _ = Feature.objects.get_or_create(name=feature_name)
            action, _ = Action.objects.get_or_create(name=action_name)
            permission, _ = Permission.objects.get_or_create(feature=feature, action=action)
            grant.permission.add(permission)
        self.client.force_authenticate(user=user)

    def _status(self, method, url):
        with mock.patch('service_payroll.utils._utils_erp_accounting.'
                        'utils_erp_accounting_client.ERPAccountingClient.post_disbursement'):
            return getattr(self.client, method)(url, {}, format='json').status_code

    def test_the_new_feature_opens_reading(self):
        self._as(('payroll-disbursement', 'view'))
        self.assertNotEqual(self._status('get', f'{BASE}/{self.run.pk}/records/'),
                            status.HTTP_403_FORBIDDEN)

    def test_run_management_still_opens_reading(self):
        self._as(('payroll-run-management', 'view'))
        self.assertNotEqual(self._status('get', f'{BASE}/{self.run.pk}/records/'),
                            status.HTTP_403_FORBIDDEN)

    def test_no_grant_is_forbidden(self):
        self._as(('bank-advice', 'view'))
        self.assertEqual(self._status('get', f'{BASE}/{self.run.pk}/records/'),
                         status.HTTP_403_FORBIDDEN)

    def test_paying_accepts_either_feature(self):
        for feature in ('payroll-disbursement', 'payroll-run-management'):
            self._as((feature, 'mark-as-pay'))
            self.assertNotEqual(
                self._status('post', f'{BASE}/{self.run.pk}/disburse/'),
                status.HTTP_403_FORBIDDEN, feature)
            self.assertNotEqual(
                self._status('post',
                             f'/api/service_payroll/payroll-runs/{self.run.pk}/mark-paid/'),
                status.HTTP_403_FORBIDDEN, feature)

    def test_viewing_alone_cannot_pay(self):
        self._as(('payroll-disbursement', 'view'))
        self.assertEqual(self._status('post', f'{BASE}/{self.run.pk}/disburse/'),
                         status.HTTP_403_FORBIDDEN)

    def test_a_disburser_can_read_bank_advices(self):
        self._as(('payroll-disbursement', 'view'))
        self.assertNotEqual(
            self._status('get', '/api/service_payroll/payroll/bank-advice/'),
            status.HTTP_403_FORBIDDEN)

    def test_a_disburser_cannot_raise_a_bank_advice(self):
        self._as(('payroll-disbursement', 'view'), ('payroll-disbursement', 'mark-as-pay'))
        self.assertEqual(
            self._status('post', '/api/service_payroll/payroll/bank-advice/generate/'),
            status.HTTP_403_FORBIDDEN)


class RunListTests(_PartialFixture):
    """The payroll run list: disbursement progress per row, and the status strip."""

    def setUp(self):
        super().setUp()
        self.run.location.add(self.head_office)

    def test_an_approved_row_carries_its_disbursement_progress(self):
        self._pay(['ADV001'], {'ADV001': '8500'})
        response = self.client.get(
            f'/api/service_payroll/payroll-runs/fetch/?company_id={self.company.pk}')
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.data)
        row = next(r for r in response.data['results'] if r['id'] == self.run.pk)
        self.assertEqual(row['disbursement']['paid_total'], '8500.00')
        self.assertEqual(row['disbursement']['partial_count'], 1)

    def test_a_run_not_yet_approved_carries_none(self):
        self.run.status = 'CALCULATED'
        self.run.save(update_fields=['status'])
        response = self.client.get(
            f'/api/service_payroll/payroll-runs/fetch/?company_id={self.company.pk}')
        row = next(r for r in response.data['results'] if r['id'] == self.run.pk)
        self.assertIsNone(row['disbursement'])

    def test_the_status_strip_counts_every_stage_whatever_the_status_filter(self):
        PayrollRun.objects.create(
            company=self.company, pay_period=self.period, run_name='Another',
            status='DRAFT', fiscal_start_year=self.run.fiscal_start_year,
            fiscal_end_year=self.run.fiscal_end_year,
        ).location.add(self.head_office)
        response = self.client.get(
            f'/api/service_payroll/payroll-runs/status-summary/'
            f'?company_id={self.company.pk}&status=DRAFT')
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.data)
        self.assertEqual(response.data['statuses']['APPROVED']['count'], 1)
        self.assertEqual(response.data['statuses']['DRAFT']['count'], 1)
        self.assertEqual(response.data['statuses']['PAID']['count'], 0)
        self.assertEqual(response.data['total_count'], 2)

    def test_a_run_over_several_locations_is_summed_once(self):
        """The location filter joins a run once per location; its net must not multiply."""
        self.run.location.add(self.site)
        self.run.total_net_pay = Decimal('1000')
        self.run.save(update_fields=['total_net_pay'])
        response = self.client.get(
            f'/api/service_payroll/payroll-runs/status-summary/?company_id={self.company.pk}')
        self.assertEqual(response.data['statuses']['APPROVED']['count'], 1)
        self.assertEqual(response.data['statuses']['APPROVED']['net'], '1000.00')
        self.assertEqual(response.data['total_net'], '1000.00')

    def test_the_status_strip_needs_a_company(self):
        response = self.client.get('/api/service_payroll/payroll-runs/status-summary/')
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)


class PaymentReversalTests(_PartialFixture):

    def test_reversing_a_run_unpays_part_paid_records_and_keeps_the_ledger(self):
        self._pay(['ADV001'], {'ADV001': '8500'})
        self._pay(['ADV002'])

        count = PayrollReversalUtils()._reverse_payments(self.run)

        self.assertEqual(count, 2)
        for employee in (self.ho_employee, self.site_employee):
            record = self._record(employee)
            self.assertFalse(record.is_paid)
            self.assertEqual(record.amount_paid, Decimal('0.00'))
            self.assertEqual(record.disbursement_batch_seq, '')
        self.assertEqual(
            set(PayrollRecordPayment.objects.values_list('status', flat=True)),
            {PayrollRecordPayment.STATUS_REVERSED})
        self.assertTrue(all(p.reversed_at for p in PayrollRecordPayment.objects.all()))

    def test_reversing_the_vouchers_alone_unpays_the_records_too(self):
        self._pay([])
        self.assertEqual(PayrollRun.objects.get(pk=self.run.pk).status, 'PAID')

        outcomes = [{'source_type': 'PAYROLL_DISB', 'outcome': 'REVERSED'},
                    {'source_type': 'PAYROLL_ACCRUAL', 'outcome': 'REVERSED'}]
        with mock.patch('service_payroll.views.payroll.payroll_run.'
                        'reverse_payroll_run_vouchers', return_value=outcomes):
            response = self.client.post(
                f'/api/service_payroll/payroll-runs/{self.run.pk}/reverse-vouchers/',
                {'reason': 'Posted to the wrong period'}, format='json')

        self.assertEqual(response.status_code, status.HTTP_200_OK, response.data)
        self.assertEqual(PayrollRun.objects.get(pk=self.run.pk).status, 'APPROVED')
        self.assertFalse(PayrollRecord.objects.filter(payroll_run=self.run,
                                                      is_paid=True).exists())
        self.assertFalse(PayrollRecordPayment.objects.filter(
            status=PayrollRecordPayment.STATUS_POSTED).exists())

    def test_reversing_only_an_accrual_leaves_payments_alone(self):
        self._pay(['ADV001'])
        outcomes = [{'source_type': 'PAYROLL_ACCRUAL', 'outcome': 'REVERSED'}]
        with mock.patch('service_payroll.views.payroll.payroll_run.'
                        'reverse_payroll_run_vouchers', return_value=outcomes):
            self.client.post(
                f'/api/service_payroll/payroll-runs/{self.run.pk}/reverse-vouchers/',
                {'reason': 'Accrual to wrong account'}, format='json')
        self.assertTrue(self._record(self.ho_employee).is_paid)


class PaymentBackfillTests(_PartialFixture):
    """0118: every record already paid gets its one payment row."""

    def _backfill(self):
        module = importlib.import_module(
            'service_payroll.migrations.0118_backfill_payroll_record_payments')
        module.backfill_record_payments(apps, None)

    def _mark_paid_the_old_way(self, employee, batch, method='BANK', paid_on=None):
        record = self._record(employee)
        record.is_paid = True
        record.payment_date = paid_on
        record.payment_method = method
        record.paid_from_account_id = 'acct-1'
        record.disbursement_batch_seq = batch
        record.save(skip_recalculate=True)
        return record

    def test_each_paid_record_gets_one_payment_and_its_amount(self):
        self._mark_paid_the_old_way(self.ho_employee, 'b1', paid_on=date(2026, 7, 5))
        self._mark_paid_the_old_way(self.site_employee, 'b2', method='CASH')

        self._backfill()

        payments = {p.employee_id: p for p in PayrollRecordPayment.objects.all()}
        self.assertEqual(set(payments), {'ADV001', 'ADV002'})
        adv001 = payments['ADV001']
        self.assertEqual(adv001.amount, Decimal('48500.00'))
        self.assertEqual(adv001.payment_date, date(2026, 7, 5))
        self.assertEqual((adv001.batch_seq, adv001.payment_method), ('b1', 'BANK'))
        self.assertTrue(adv001.is_final and adv001.is_backfilled)
        # No payment date on record: the day it was last touched stands in.
        self.assertIsNotNone(payments['ADV002'].payment_date)
        self.assertEqual(self._record(self.ho_employee).amount_paid, Decimal('48500.00'))
        self.assertEqual(self._record(self.no_account).amount_paid, Decimal('0.00'))

    def test_the_settled_advice_is_recovered(self):
        advice = BankAdvice.objects.create(
            company=self.company, payroll_run=self.run, reference_no='ADV-BF-1',
            advice_date=date(2026, 6, 30), bank_name='Trust Bank Ltd',
            total_amount=Decimal('48500'), status=BankAdvice.STATUS_DISBURSED,
            disbursement_batch_seq='b1')
        BankAdviceLine.objects.create(
            advice=advice, employee=self.ho_employee, serial=1,
            employee_name='x', employee_code='ADV001', account_number='1',
            amount=Decimal('48500'))
        self._mark_paid_the_old_way(self.ho_employee, 'b1')
        self._mark_paid_the_old_way(self.site_employee, 'b1')

        self._backfill()

        by_employee = {p.employee_id: p for p in PayrollRecordPayment.objects.all()}
        self.assertEqual(by_employee['ADV001'].bank_advice_id, advice.pk)
        self.assertIsNone(by_employee['ADV002'].bank_advice_id, 'not on the letter')

    def test_running_it_twice_writes_nothing_new(self):
        self._mark_paid_the_old_way(self.ho_employee, 'b1')
        self._backfill()
        self._backfill()
        self.assertEqual(PayrollRecordPayment.objects.count(), 1)
