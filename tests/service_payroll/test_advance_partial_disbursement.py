"""
Paying a salary advance out in parts.

An advance is PARTIALLY_DISBURSED until the whole approved amount has left, and payroll
recovers what has been paid out so far. Each part posts its own voucher, and voids walk the
status back.
"""

from decimal import Decimal
from unittest import mock

from rest_framework import status

from service_payroll.models import (
    AdvanceDisbursement, ERPVoucherReference, PayrollSyncIssue, SalaryAdvance,
)
from service_payroll.utils._utils_erp_accounting.utils_disbursement import (
    AdvanceDisbursementUtilsBase, LoanDisbursementUtilsBase,
)
from service_payroll.utils.utils_payroll.utils_payroll import PayrollUtils
from service_payroll.utils.utils_salary_advance.utils_salary_advance_signatory_handler import (
    SalaryAdvanceSignatoryHandler,
)

from .test_advance_salary_paid_guard import _AdvanceFixture

BASE = '/api/service_payroll/salary-advances/'
CLIENT = ('service_payroll.utils._utils_erp_accounting.utils_erp_accounting_client.'
          'ERPAccountingClient')


def _single_answer(payload):
    pk = payload['advance_disbursement_id']
    return {'voucher_no': f'CPV-{pk}', 'journal_entry_id': f'je-{pk}',
            'status': 'SUBMITTED', 'amount': payload['amount']}


def _batch_answer(payload):
    return {
        'voucher_no': 'CPV-BATCH', 'journal_entry_id': 'je-batch', 'status': 'SUBMITTED',
        'amount': str(sum(Decimal(item['amount']) for item in payload['items'])),
        'items': [
            {'id': item['advance_disbursement_id'], 'amount': item['amount'],
             'outcome': 'POSTED', 'voucher_no': 'CPV-BATCH', 'journal_entry_id': 'je-batch',
             'voucher_status': 'SUBMITTED'}
            for item in payload['items']
        ],
    }


class _PartialAdvanceFixture(_AdvanceFixture):
    """The June run is finalised, not yet approved: paying an advance out in parts happens
    before its period's payroll is approved. Once it is, what is left is converted to a
    salary payment instead (test_advance_conversion)."""

    def setUp(self):
        super().setUp()
        self.run.status = 'FINALIZED'
        self.run.save(update_fields=['status'])

    def _approve_run(self):
        self.run.status = 'APPROVED'
        self.run.save(update_fields=['status'])

    def _disburse(self, advance, amount=None, **extra):
        body = {'company_id': self.company.pk, 'payment_method': 'CASH', **extra}
        if amount is not None:
            body['disbursed_amount'] = amount
        with mock.patch(f'{CLIENT}.post_advance_disbursement', side_effect=_single_answer):
            return self.client.post(f'{BASE}{advance.pk}/disburse/', body, format='json')

    def _disburse_ok(self, advance, amount=None, **extra):
        response = self._disburse(advance, amount, **extra)
        self.assertEqual(response.status_code, status.HTTP_201_CREATED, response.data)
        advance.refresh_from_db()
        return response

    def _batch(self, items):
        with mock.patch(f'{CLIENT}.post_advance_disbursement_batch', side_effect=_batch_answer):
            return self.client.post(
                f'{BASE}disburse-batch/',
                {'company_id': self.company.pk, 'payment_method': 'CASH', 'items': items},
                format='json')

    def _void_response(self, disbursement_id, **body):
        body = {'company_id': self.company.pk, 'reason': 'Wrong amount', **body}
        with mock.patch(f'{CLIENT}.reverse_voucher',
                        return_value={'outcome': 'CANCELLED', 'voucher_no': ''}):
            return self.client.post(
                f'{BASE}{disbursement_id}/void-disbursement/', body, format='json')

    def _void(self, disbursement_id, advance):
        response = self._void_response(disbursement_id)
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.data)
        advance.refresh_from_db()

    @staticmethod
    def _deduction(advance, period):
        return PayrollUtils._calculate_advance_deductions(
            employee=advance.employee, pay_period=period)['advance_deductions']


class StatusTransitionTests(_PartialAdvanceFixture):

    def test_the_first_part_leaves_it_partially_disbursed(self):
        advance = self._advance('APPROVED')
        self._disburse_ok(advance, '4000')
        self.assertEqual(advance.status, 'PARTIALLY_DISBURSED')

    def test_the_last_part_makes_it_disbursed(self):
        advance = self._advance('APPROVED')
        self._disburse_ok(advance, '4000', disbursement_date='2026-06-02')
        self._disburse_ok(advance, '6000', disbursement_date='2026-06-20')
        self.assertEqual(advance.status, 'DISBURSED')
        self.assertEqual(
            sorted(str(row.disbursement_date) for row in advance.disbursements.all()),
            ['2026-06-02', '2026-06-20'])

    def test_no_amount_pays_the_whole_balance(self):
        advance = self._advance('APPROVED')
        self._disburse_ok(advance, '4000')
        self._disburse_ok(advance)
        self.assertEqual(advance.status, 'DISBURSED')
        self.assertEqual(advance.disbursements.order_by('pk').last().disbursed_amount,
                         Decimal('6000.00'))

    def test_more_than_the_balance_is_refused(self):
        advance = self._advance('APPROVED')
        self._disburse_ok(advance, '4000')
        response = self._disburse(advance, '6000.01')
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST, response.data)
        self.assertEqual(advance.disbursements.count(), 1)

    def test_a_fully_disbursed_advance_takes_no_more(self):
        advance = self._advance('APPROVED')
        self._disburse_ok(advance)
        response = self._disburse(advance, '1')
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST, response.data)

    def test_the_api_reports_what_is_left(self):
        # The list is scoped by working location, which the shared fixture leaves unset.
        self.ho_employee.employee_working_location = self.head_office
        self.ho_employee.save(update_fields=['employee_working_location'])
        advance = self._advance('APPROVED')
        self._disburse_ok(advance, '4000')

        detail = self.client.get(f'{BASE}{advance.pk}/fetch-advance/',
                                 {'company_id': self.company.pk})
        self.assertEqual(detail.status_code, status.HTTP_200_OK, detail.data)
        self.assertTrue(detail.data['can_mark_as_paid'])
        self.assertEqual(Decimal(str(detail.data['disbursed_total'])), Decimal('4000'))
        self.assertEqual(Decimal(str(detail.data['outstanding_to_disburse'])), Decimal('6000'))
        # Shown as the approved amount less recoveries; payroll's own figure stays at 4,000.
        self.assertEqual(Decimal(detail.data['remaining_balance']), Decimal('10000'))
        self.assertEqual(advance.remaining_balance, Decimal('4000.00'))

        rows = self.client.get(f'{BASE}fetch-all/', {
            'company_id': self.company.pk, 'status': 'PARTIALLY_DISBURSED',
            'page': 1, 'page_size': 10,
        })
        self.assertEqual(rows.status_code, status.HTTP_200_OK, rows.data)
        row = rows.data['results'][0]
        self.assertEqual(row['id'], advance.pk)
        self.assertEqual(Decimal(str(row['outstanding_to_disburse'])), Decimal('6000'))
        self.assertEqual(Decimal(row['remaining_balance']), Decimal('10000'))

    def test_a_partial_advance_cannot_be_rejected(self):
        advance = self._advance('APPROVED')
        self._disburse_ok(advance, '4000')
        SalaryAdvanceSignatoryHandler().on_rejected(advance.pk, {})
        advance.refresh_from_db()
        self.assertEqual(advance.status, 'PARTIALLY_DISBURSED')


class VoucherTests(_PartialAdvanceFixture):

    def _reference(self, disbursement_id):
        return ERPVoucherReference.objects.get(
            source_type=ERPVoucherReference.SOURCE_EMP_ADV_DISB, source_id=disbursement_id)

    def test_each_part_posts_its_own_voucher_for_its_own_amount(self):
        advance = self._advance('APPROVED')
        first = self._disburse_ok(advance, '4000').data['disbursement_id']
        second = self._disburse_ok(advance, '6000').data['disbursement_id']

        self.assertNotEqual(self._reference(first).voucher_no, self._reference(second).voucher_no)
        self.assertEqual(self._reference(first).amount, Decimal('4000.00'))
        self.assertEqual(self._reference(second).amount, Decimal('6000.00'))


class BatchTests(_PartialAdvanceFixture):

    def test_each_item_pays_its_own_amount(self):
        short = self._advance('APPROVED')
        whole = self._advance('APPROVED', employee=self.site_employee)
        response = self._batch([{'id': short.pk, 'disbursed_amount': '2500'},
                                {'id': whole.pk, 'disbursed_amount': '10000'}])

        self.assertEqual(response.status_code, status.HTTP_201_CREATED, response.data)
        short.refresh_from_db()
        whole.refresh_from_db()
        self.assertEqual(short.status, 'PARTIALLY_DISBURSED')
        self.assertEqual(whole.status, 'DISBURSED')
        self.assertEqual(short.disbursements.get().disbursed_amount, Decimal('2500.00'))

    def test_a_batch_can_finish_a_partial_advance_next_to_a_new_one(self):
        partial = self._advance('APPROVED')
        self._disburse_ok(partial, '4000')
        fresh = self._advance('APPROVED', employee=self.site_employee)
        response = self._batch([{'id': partial.pk}, {'id': fresh.pk, 'disbursed_amount': '1000'}])

        self.assertEqual(response.status_code, status.HTTP_201_CREATED, response.data)
        partial.refresh_from_db()
        fresh.refresh_from_db()
        self.assertEqual(partial.status, 'DISBURSED')
        self.assertEqual(fresh.status, 'PARTIALLY_DISBURSED')

    def test_a_batch_over_the_balance_is_refused_whole(self):
        partial = self._advance('APPROVED')
        self._disburse_ok(partial, '4000')
        fresh = self._advance('APPROVED', employee=self.site_employee)
        response = self._batch([{'id': fresh.pk}, {'id': partial.pk, 'disbursed_amount': '7000'}])

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST, response.data)
        self.assertFalse(AdvanceDisbursement.objects.filter(advance=fresh).exists())


class VoidTests(_PartialAdvanceFixture):

    def test_voiding_the_only_part_returns_it_to_approved(self):
        advance = self._advance('APPROVED')
        part = self._disburse_ok(advance, '4000').data['disbursement_id']
        self._void(part, advance)
        self.assertEqual(advance.status, 'APPROVED')

    def test_voiding_one_part_of_a_full_advance_makes_it_partial_again(self):
        advance = self._advance('APPROVED')
        self._disburse_ok(advance, '4000')
        last = self._disburse_ok(advance, '6000').data['disbursement_id']
        self.assertEqual(advance.status, 'DISBURSED')

        self._void(last, advance)
        self.assertEqual(advance.status, 'PARTIALLY_DISBURSED')

    def test_a_voided_part_can_be_paid_again(self):
        advance = self._advance('APPROVED')
        part = self._disburse_ok(advance, '4000').data['disbursement_id']
        self._void(part, advance)
        self._disburse_ok(advance)
        self.assertEqual(advance.status, 'DISBURSED')


class PayrollTests(_PartialAdvanceFixture):
    """Payroll recovers a part-paid advance, but only what has been paid out so far."""

    def test_payroll_recovers_what_has_been_paid_so_far(self):
        advance = self._advance('APPROVED')
        self._disburse_ok(advance, '2000')
        self.assertEqual(advance.remaining_balance, Decimal('2000.00'))
        self.assertEqual(self._deduction(advance, self.period), Decimal('2000.00'))

    def test_each_further_part_adds_to_what_payroll_recovers(self):
        advance = self._advance('APPROVED')
        self._disburse_ok(advance, '2000')
        self._disburse_ok(advance, '3000')
        self.assertEqual(advance.status, 'PARTIALLY_DISBURSED')
        self.assertEqual(self._deduction(advance, self.period), Decimal('5000.00'))

    def test_the_full_amount_once_finished(self):
        advance = self._advance('APPROVED')
        self._disburse_ok(advance, '4000')
        self._disburse_ok(advance, '6000')
        self.assertEqual(self._deduction(advance, self.period), Decimal('10000.00'))

    def test_what_was_already_recovered_is_not_taken_again(self):
        advance = self._advance('APPROVED')
        self._disburse_ok(advance, '2000')
        # As payroll approval records it: the paid part is back, the advance stays open.
        advance.total_recovered = Decimal('2000.00')
        advance.save()
        self.assertEqual(advance.status, 'PARTIALLY_DISBURSED')
        self.assertEqual(advance.remaining_balance, Decimal('0.00'))
        self.assertEqual(self._deduction(advance, self.october), Decimal('0.00'))

        self._disburse_ok(advance, '3000')
        self.assertEqual(advance.remaining_balance, Decimal('3000.00'))
        self.assertEqual(self._deduction(advance, self.october), Decimal('3000.00'))

    def test_voiding_a_part_lowers_what_payroll_recovers(self):
        advance = self._advance('APPROVED')
        self._disburse_ok(advance, '2000')
        second = self._disburse_ok(advance, '3000').data['disbursement_id']
        self._void(second, advance)
        self.assertEqual(advance.disbursed_amount, Decimal('2000.00'))
        self.assertEqual(self._deduction(advance, self.period), Decimal('2000.00'))

    def test_a_part_payment_flags_an_already_calculated_run(self):
        run = self._calculated_october_run(self.ho_employee)
        advance = self._advance('APPROVED', period=self.october)
        self._disburse_ok(advance, '2000')
        PayrollSyncIssue.objects.filter(payroll_run=run).delete()

        with self.captureOnCommitCallbacks(execute=True):
            self._disburse_ok(advance, '3000')

        self.assertTrue(PayrollSyncIssue.objects.filter(
            payroll_run=run, source='salary_advance', object_id=str(advance.pk),
            resolved_at__isnull=True).exists())

    def test_the_balance_can_be_paid_after_the_periods_salary_and_is_recovered_later(self):
        advance = self._advance('APPROVED')
        self._disburse_ok(advance, '4000')
        self._approve_run()
        self._pay(['ADV001'])

        # Paid in full, so there is no salary left to convert it into: the balance is paid
        # out as an advance and recovered from a later period.
        self._disburse_ok(advance, '6000')

        self.assertEqual(advance.status, 'DISBURSED')
        self.assertEqual(self._deduction(advance, self.october), Decimal('10000.00'))

    def test_the_first_payment_is_still_refused_after_the_salary_is_paid(self):
        advance = self._advance('APPROVED')
        self._approve_run()
        self._pay(['ADV001'])
        response = self._disburse(advance, '4000')
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST, response.data)
        self.assertIn('already been disbursed', response.data['error'])


class HookTests(_PartialAdvanceFixture):

    def test_a_partial_advance_is_recoverable_and_paid_out(self):
        self.assertIn('PARTIALLY_DISBURSED', SalaryAdvance.RECOVERABLE_STATUSES)
        self.assertIn('PARTIALLY_DISBURSED', SalaryAdvance.PAID_STATUSES)

    def test_loans_keep_their_behaviour(self):
        self.assertEqual(LoanDisbursementUtilsBase.disbursable_statuses, ('APPROVED', 'DISBURSED'))
        self.assertEqual(
            LoanDisbursementUtilsBase.status_after_disburse(LoanDisbursementUtilsBase, None),
            'DISBURSED')
        self.assertIn('PARTIALLY_DISBURSED', AdvanceDisbursementUtilsBase.disbursable_statuses)


class BatchVoidTests(_PartialAdvanceFixture):

    def _paid_together(self):
        first = self._advance('APPROVED')
        second = self._advance('APPROVED', employee=self.site_employee)
        response = self._batch([{'id': first.pk, 'disbursed_amount': '4000'},
                                {'id': second.pk}])
        self.assertEqual(response.status_code, status.HTTP_201_CREATED, response.data)
        return first, second

    def test_a_shared_voucher_names_the_others_and_changes_nothing(self):
        first, second = self._paid_together()
        response = self._void_response(first.disbursements.get().pk)

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST, response.data)
        self.assertEqual(response.data['code'], 'SHARED_VOUCHER')
        self.assertEqual(response.data['voucher_no'], 'CPV-BATCH')
        [sibling] = response.data['siblings']
        self.assertEqual(sibling['employee_id'], 'ADV002')
        self.assertEqual(Decimal(sibling['amount']), Decimal('10000.00'))
        first.refresh_from_db()
        self.assertEqual(first.status, 'PARTIALLY_DISBURSED')

    def test_confirming_voids_both_and_each_status_follows_its_own_totals(self):
        first, second = self._paid_together()
        response = self._void_response(first.disbursements.get().pk, void_siblings=True)

        self.assertEqual(response.status_code, status.HTTP_200_OK, response.data)
        first.refresh_from_db()
        second.refresh_from_db()
        self.assertEqual((first.status, second.status), ('APPROVED', 'APPROVED'))

    def test_a_reason_is_required(self):
        advance = self._advance('APPROVED')
        part = self._disburse_ok(advance, '4000').data['disbursement_id']
        response = self._void_response(part, reason='')
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST, response.data)
        self.assertIn('reason', response.data['error'])
        advance.refresh_from_db()
        self.assertEqual(advance.status, 'PARTIALLY_DISBURSED')
