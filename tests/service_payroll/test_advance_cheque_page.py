"""
Choosing which cheque page a salary advance is paid on.

The page is ERP's to validate and write on; HRM lists the free ones and passes the choice
along, for one advance or for each advance of a batch.
"""

from unittest import mock

from rest_framework import status

from service_payroll.models import AdvanceDisbursement

from .test_advance_partial_disbursement import (
    BASE, CLIENT, _batch_answer, _PartialAdvanceFixture, _single_answer,
)


class AdvanceChequePageTests(_PartialAdvanceFixture):

    def _pay_one(self, method='CHEQUE', **cheque):
        with mock.patch(f'{CLIENT}.post_advance_disbursement',
                        side_effect=_single_answer) as post:
            response = self.client.post(
                f"{BASE}{self._advance('APPROVED').pk}/disburse/",
                {'company_id': self.company.pk, 'payment_method': method,
                 'cheque': {'cheque_book_id': 'BOOK', **cheque}}, format='json')
        self.assertEqual(response.status_code, status.HTTP_201_CREATED, response.data)
        return post.call_args.args[0]['cheque']

    def _pay_batch(self, pages, **batch_cheque):
        items = [{'id': self._advance('APPROVED', employee=employee).pk,
                  'cheque': {'cheque_leaf_id': page} if page else {}}
                 for employee, page in zip((self.ho_employee, self.site_employee), pages)]
        with mock.patch(f'{CLIENT}.post_advance_disbursement_batch',
                        side_effect=_batch_answer) as post:
            response = self.client.post(
                f'{BASE}disburse-batch/',
                {'company_id': self.company.pk, 'payment_method': 'CHEQUE',
                 'cheque': {'cheque_book_id': 'BOOK', **batch_cheque}, 'items': items},
                format='json')
        return response, post

    def test_the_chosen_page_reaches_erp(self):
        self.assertEqual(self._pay_one(cheque_leaf_id=17)['cheque_leaf_id'], '17')

    def test_no_choice_sends_no_page(self):
        self.assertNotIn('cheque_leaf_id', self._pay_one())

    def test_a_page_on_a_cash_payment_is_dropped(self):
        self.assertNotIn('cheque_leaf_id', self._pay_one(method='CASH', cheque_leaf_id=17))

    def test_each_advance_of_a_batch_gets_its_own_page(self):
        response, post = self._pay_batch(['17', '18'])
        self.assertEqual(response.status_code, status.HTTP_201_CREATED, response.data)
        self.assertEqual([item['cheque']['cheque_leaf_id']
                          for item in post.call_args.args[0]['items']], ['17', '18'])

    def test_a_batch_wide_page_is_ignored(self):
        response, post = self._pay_batch([None, None], cheque_leaf_id='17')
        self.assertEqual(response.status_code, status.HTTP_201_CREATED, response.data)
        for item in post.call_args.args[0]['items']:
            self.assertNotIn('cheque_leaf_id', item['cheque'])

    def test_one_page_chosen_twice_is_refused(self):
        response, post = self._pay_batch(['17', '17'])
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST, response.data)
        post.assert_not_called()
        self.assertFalse(AdvanceDisbursement.objects.exists())

    def test_the_free_pages_are_listed(self):
        answer = {'leaves': [{'id': 17, 'cheque_page_number': 'CB17', 'numeric_number': 17}]}
        with mock.patch(f'{CLIENT}.cheque_leaves', return_value=answer) as leaves:
            response = self.client.get(f'{BASE}erp-cheque-leaves/', {
                'company_id': self.company.pk, 'cheque_book_id': 'BOOK'})
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.data)
        self.assertEqual(response.data['leaves'], answer['leaves'])
        self.assertEqual(leaves.call_args.args[1], 'BOOK')
