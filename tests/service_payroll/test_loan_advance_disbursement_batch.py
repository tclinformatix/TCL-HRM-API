"""
Loan and advance disbursement batches, and voiding a member of one.

Three things are pinned here:

* **The batch endpoints are routed.** ``disburse_batch`` existed on both viewsets and the
  list pages called it, but neither URL was wired, so every bulk payout 404'd.
* **Each member records the voucher that actually pays it.** ERP now posts one voucher per
  payment method for a mixed batch, and names the covering voucher on each item; HRM's
  reference rows must follow the item, not the batch's first voucher.
* **A batch voucher is voided whole.** Voiding one member used to ask ERP for a voucher
  keyed by that member's id, which a batch voucher never is. It is now addressed by journal
  entry, and refused while it still pays anyone else unless ``void_siblings`` is sent.
"""

from datetime import date, timedelta
from decimal import Decimal
from unittest import mock

from django.urls import resolve

from service_payroll.models import (
    ERPVoucherReference, EmployeeLoan, LoanDisbursement,
)
from service_payroll.utils._utils_erp_accounting.utils_voucher_reference import (
    record_posted_batch,
)

from .test_loan_viewsets import BaseLoanAPITestCase

CLIENT = ('service_payroll.utils._utils_erp_accounting.utils_erp_accounting_client.'
          'ERPAccountingClient')


class BatchRoutesTests(BaseLoanAPITestCase):

    def test_the_loan_batch_route_resolves_to_disburse_batch(self):
        match = resolve('/api/service_payroll/loan/disburse-batch/')
        self.assertEqual(match.url_name, 'loan-disburse-batch')
        self.assertIn('post', match.func.actions)
        self.assertEqual(match.func.actions['post'], 'disburse_batch')

    def test_the_advance_batch_route_resolves_to_disburse_batch(self):
        match = resolve('/api/service_payroll/salary-advances/disburse-batch/')
        self.assertEqual(match.url_name, 'salary-advance-disburse-batch')
        self.assertEqual(match.func.actions['post'], 'disburse_batch')

    def test_the_cheque_page_routes_resolve(self):
        for module in ('loan', 'salary-advances'):
            match = resolve(f'/api/service_payroll/{module}/erp-cheque-leaves/')
            self.assertEqual(match.func.actions['get'], 'erp_cheque_leaves')


class RecordPostedBatchTests(BaseLoanAPITestCase):

    RESPONSE = {
        'voucher_no': 'BPV-1', 'journal_entry_id': 'je-bank', 'status': 'SUBMITTED',
        'amount': '1400.00',
        'items': [
            {'id': 'd1', 'amount': '1000.00', 'outcome': 'POSTED',
             'voucher_no': 'BPV-1', 'journal_entry_id': 'je-bank',
             'voucher_status': 'SUBMITTED'},
            {'id': 'd2', 'amount': '400.00', 'outcome': 'POSTED',
             'voucher_no': 'CPV-1', 'journal_entry_id': 'je-cash',
             'voucher_status': 'POSTED'},
            {'id': 'd3', 'amount': '50.00', 'outcome': 'SKIPPED'},
        ],
    }

    def _row(self, source_id):
        return ERPVoucherReference.objects.get(
            source_type=ERPVoucherReference.SOURCE_EMP_LOAN_DISB, source_id=source_id)

    def test_each_member_is_stamped_with_its_own_voucher(self):
        outcome = record_posted_batch(
            source_type=ERPVoucherReference.SOURCE_EMP_LOAN_DISB,
            response=self.RESPONSE, company=self.company,
        )
        self.assertEqual(outcome, {'posted': ['d1', 'd2'], 'skipped': ['d3']})

        bank, cash = self._row('d1'), self._row('d2')
        self.assertEqual((bank.voucher_no, bank.journal_entry_id), ('BPV-1', 'je-bank'))
        self.assertEqual((cash.voucher_no, cash.journal_entry_id), ('CPV-1', 'je-cash'))
        self.assertEqual(cash.status, ERPVoucherReference.STATUS_POSTED)
        self.assertEqual(bank.status, ERPVoucherReference.STATUS_SUBMITTED)
        self.assertEqual(cash.amount, Decimal('400.00'))

    def test_an_older_erp_without_item_voucher_fields_still_stamps_the_batch_voucher(self):
        response = {
            'voucher_no': 'JV-9', 'journal_entry_id': 'je-9', 'status': 'SUBMITTED',
            'items': [{'id': 'old-1', 'amount': '10.00', 'outcome': 'POSTED'}],
        }
        record_posted_batch(
            source_type=ERPVoucherReference.SOURCE_EMP_LOAN_DISB,
            response=response, company=self.company,
        )
        row = self._row('old-1')
        self.assertEqual((row.voucher_no, row.journal_entry_id), ('JV-9', 'je-9'))


class DisburseBatchEndpointTests(BaseLoanAPITestCase):

    URL = '/api/service_payroll/loan/disburse-batch/'

    def setUp(self):
        super().setUp()
        self.loans = [self._approved_loan(Decimal('1000.00')),
                      self._approved_loan(Decimal('400.00'))]

    def _approved_loan(self, amount):
        return EmployeeLoan.objects.create(
            employee=self.employee, loan_type=self.loan_type, loan_amount=amount,
            interest_rate=Decimal('0'), loan_date=date.today(),
            repayment_start_date=date.today() + timedelta(days=30),
            total_installments=4, installment_amount=amount / 4,
            remaining_balance=amount, status='APPROVED',
        )

    def test_a_mixed_batch_records_each_loan_against_its_method_voucher(self):
        def fake_post(client, payload):
            ids = [item['loan_disbursement_id'] for item in payload['items']]
            return {
                'voucher_no': 'BPV-7', 'journal_entry_id': 'je-b', 'status': 'SUBMITTED',
                'amount': '1400.00',
                'vouchers': [{'voucher_no': 'BPV-7'}, {'voucher_no': 'CPV-7'}],
                'items': [
                    {'id': ids[0], 'amount': '1000.00', 'outcome': 'POSTED',
                     'voucher_no': 'BPV-7', 'journal_entry_id': 'je-b',
                     'voucher_status': 'SUBMITTED'},
                    {'id': ids[1], 'amount': '400.00', 'outcome': 'POSTED',
                     'voucher_no': 'CPV-7', 'journal_entry_id': 'je-c',
                     'voucher_status': 'SUBMITTED'},
                ],
            }

        with mock.patch(f'{CLIENT}.post_loan_disbursement_batch',
                        autospec=True, side_effect=fake_post) as post:
            response = self.client.post(self.URL, {
                'payment_method': 'BANK', 'disbursement_date': str(date.today()),
                'items': [
                    {'id': self.loans[0].pk},
                    {'id': self.loans[1].pk, 'payment_method': 'CASH'},
                ],
            }, format='json')

        self.assertEqual(response.status_code, 201, response.data)
        self.assertEqual(post.call_count, 1, 'HRM sends the batch once; ERP splits it')
        self.assertEqual(len(response.data['vouchers']), 2)
        self.assertIn('2 vouchers', response.data['message'])

        by_loan = {
            d.loan_id: ERPVoucherReference.objects.get(
                source_type=ERPVoucherReference.SOURCE_EMP_LOAN_DISB, source_id=str(d.pk))
            for d in LoanDisbursement.objects.all()
        }
        self.assertEqual(by_loan[self.loans[0].pk].voucher_no, 'BPV-7')
        self.assertEqual(by_loan[self.loans[1].pk].voucher_no, 'CPV-7')
        for loan in self.loans:
            loan.refresh_from_db()
            self.assertEqual(loan.status, 'DISBURSED')

    def test_each_loan_gets_its_chosen_cheque_page(self):
        def fake_post(client, payload):
            return {'voucher_no': 'CQ-1', 'journal_entry_id': 'je-q', 'status': 'SUBMITTED',
                    'items': [{'id': item['loan_disbursement_id'], 'outcome': 'POSTED',
                               'amount': item['amount']} for item in payload['items']]}

        with mock.patch(f'{CLIENT}.post_loan_disbursement_batch',
                        autospec=True, side_effect=fake_post) as post:
            response = self.client.post(self.URL, {
                'payment_method': 'CHEQUE', 'cheque': {'cheque_book_id': 'BOOK'},
                'items': [{'id': loan.pk, 'cheque': {'cheque_leaf_id': page}}
                          for loan, page in zip(self.loans, ('17', '18'))],
            }, format='json')
        self.assertEqual(response.status_code, 201, response.data)
        self.assertEqual([item['cheque']['cheque_leaf_id']
                          for item in post.call_args.args[1]['items']], ['17', '18'])

    def test_an_erp_refusal_rolls_back_every_disbursement(self):
        from service_payroll.utils._utils_erp_accounting.utils_erp_accounting_client import (
            ERPAccountingError,
        )
        with mock.patch(f'{CLIENT}.post_loan_disbursement_batch',
                        side_effect=ERPAccountingError('no cash account')):
            response = self.client.post(self.URL, {
                'items': [{'id': loan.pk} for loan in self.loans],
            }, format='json')
        self.assertEqual(response.status_code, 400)
        self.assertFalse(LoanDisbursement.objects.exists())
        self.assertEqual(
            set(EmployeeLoan.objects.values_list('status', flat=True)), {'APPROVED'})


class VoidBatchMemberTests(BaseLoanAPITestCase):

    def setUp(self):
        super().setUp()
        self.first = self._paid('500.00', 'je-batch')
        self.second = self._paid('300.00', 'je-batch')
        self.alone = self._paid('200.00', 'je-alone')

    def _paid(self, amount, journal_entry_id):
        loan = EmployeeLoan.objects.create(
            employee=self.employee, loan_type=self.loan_type, loan_amount=Decimal(amount),
            interest_rate=Decimal('0'), loan_date=date.today(),
            repayment_start_date=date.today() + timedelta(days=30),
            total_installments=2, installment_amount=Decimal(amount) / 2,
            remaining_balance=Decimal(amount), status='DISBURSED',
        )
        disbursement = LoanDisbursement.objects.create(
            loan=loan, disbursed_amount=Decimal(amount), disbursement_date=date.today(),
            payment_method='CASH', status=LoanDisbursement.STATUS_POSTED,
        )
        ERPVoucherReference.objects.create(
            source_type=ERPVoucherReference.SOURCE_EMP_LOAN_DISB,
            source_id=str(disbursement.pk), company=self.company,
            voucher_no=f'V-{journal_entry_id}', journal_entry_id=journal_entry_id,
            amount=Decimal(amount), status=ERPVoucherReference.STATUS_SUBMITTED,
        )
        return disbursement

    def _void(self, disbursement, **body):
        body.setdefault('reason', 'Paid in error')
        return self.client.post(
            f'/api/service_payroll/loan/{disbursement.pk}/void-disbursement/',
            body, format='json')

    def test_a_shared_voucher_is_not_voided_without_confirmation(self):
        with mock.patch(f'{CLIENT}.reverse_voucher') as reverse:
            response = self._void(self.first)
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.data['code'], 'SHARED_VOUCHER')
        self.assertEqual(
            [row['disbursement_id'] for row in response.data['siblings']], [self.second.pk])
        reverse.assert_not_called()
        self.second.refresh_from_db()
        self.assertEqual(self.second.status, LoanDisbursement.STATUS_POSTED)

    def test_a_void_without_a_reason_is_refused(self):
        with mock.patch(f'{CLIENT}.reverse_voucher') as reverse:
            response = self._void(self.first, reason='  ', void_siblings=True)
        self.assertEqual(response.status_code, 400)
        self.assertIn('reason', response.data['error'])
        reverse.assert_not_called()

    def test_confirming_voids_every_member_by_journal_entry(self):
        with mock.patch(f'{CLIENT}.reverse_voucher',
                        return_value={'outcome': 'CANCELLED'}) as reverse:
            response = self._void(self.first, void_siblings=True)
        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(response.data['voided_with_it'], [str(self.second.pk)])
        kwargs = reverse.call_args.kwargs
        self.assertEqual(kwargs['journal_entry_id'], 'je-batch')
        self.assertIsNone(kwargs['hrm_object_id'])
        self.assertTrue(kwargs['release_key'])

        for disbursement in (self.first, self.second):
            disbursement.refresh_from_db()
            self.assertEqual(disbursement.status, LoanDisbursement.STATUS_VOIDED)
            disbursement.loan.refresh_from_db()
            self.assertEqual(disbursement.loan.status, 'APPROVED')
        self.assertEqual(
            set(ERPVoucherReference.objects.filter(journal_entry_id='je-batch')
                .values_list('status', flat=True)),
            {ERPVoucherReference.STATUS_CANCELLED},
        )
        self.alone.refresh_from_db()
        self.assertEqual(self.alone.status, LoanDisbursement.STATUS_POSTED)

    def test_a_voucher_of_its_own_is_voided_directly(self):
        with mock.patch(f'{CLIENT}.reverse_voucher',
                        return_value={'outcome': 'CANCELLED'}) as reverse:
            response = self._void(self.alone)
        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(response.data['voided_with_it'], [])
        self.assertEqual(reverse.call_args.kwargs['journal_entry_id'], 'je-alone')

    def test_a_disbursement_with_no_reference_falls_back_to_its_own_id(self):
        ERPVoucherReference.objects.filter(source_id=str(self.alone.pk)).delete()
        with mock.patch(f'{CLIENT}.reverse_voucher',
                        return_value={'outcome': 'CANCELLED'}) as reverse:
            response = self._void(self.alone)
        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(reverse.call_args.kwargs['hrm_object_id'], self.alone.pk)
        self.assertIsNone(reverse.call_args.kwargs['journal_entry_id'])

    def test_a_recovered_sibling_blocks_the_whole_void(self):
        sibling_loan = self.second.loan
        sibling_loan.total_paid = Decimal('10.00')
        sibling_loan.save()
        with mock.patch(f'{CLIENT}.reverse_voucher') as reverse:
            response = self._void(self.first, void_siblings=True)
        self.assertEqual(response.status_code, 400)
        self.assertIn('recovered', response.data['error'])
        reverse.assert_not_called()
