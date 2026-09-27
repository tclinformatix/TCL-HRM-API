"""
Paying a salary in parts.

``mark_as_paid`` used to pay a record's whole net salary or nothing. It now takes
``amounts`` — ``{employee_id: amount}`` — and pays that part, recording each part in
``PayrollRecordPayment`` and in ``PayrollRecord.amount_paid``. These cases pin:

* **what a part-payment changes, and what it must not.** ``is_paid`` flips, overtime and
  bonus are marked paid, the mirror record is updated and the run can turn PAID only when
  the *last* part is paid;
* **the voucher carries the part, not the whole.** ERP posts whatever ``net_salary`` HRM
  sends, so the row must carry the amount being paid now;
* **the batch key.** A full payment keeps the key it always had; a part-payment's key
  makes a retry after rollback idempotent while a second identical part-payment is new;
* **never more than is owed**, including across two separate calls;
* **bank advices**: lines carry the outstanding amount, a payment against one pays
  exactly what it says, and a letter overtaken by a part-payment is refused.

ERP is stubbed at ``ERPAccountingClient.post_disbursement`` so everything else in the
disbursement path — the instruction, the payload, the method split, the reference rows —
runs for real.
"""

from decimal import Decimal
from types import SimpleNamespace
from unittest import mock

from rest_framework import status

from service_payroll.models import (
    BankAdvice, ERPVoucherReference, PayrollRecord, PayrollRecordPayment,
    PayrollRecordSystemGenerated, PayrollRun,
)
from service_payroll.utils._utils_erp_accounting.utils_payroll_accounting import (
    build_batch_seq, build_disbursement_payload,
)
from service_payroll.utils.utils_payroll.utils_payroll_disbursement import (
    PayrollDisbursementUtils,
)

from .test_bank_advice import _AdviceFixture

POST = ('service_payroll.utils._utils_erp_accounting.utils_erp_accounting_client.'
        'ERPAccountingClient.post_disbursement')
PAY_DATE = '2026-07-05'


def _erp_answer(payload):
    total = sum(Decimal(row['net_salary']) for row in payload['employees'])
    return {'voucher_no': f"BPV-{payload['batch_seq']}",
            'journal_entry_id': f"je-{payload['batch_seq']}",
            'status': 'SUBMITTED', 'amount': str(total)}


class _PartialFixture(_AdviceFixture):
    """ADV001 is owed 48,500 and ADV002 92,500; ADV003 38,900; ADV004 nothing."""

    def _pay(self, employee_ids, amounts=None, *, advice=None, payment_date=PAY_DATE,
             method='BANK', url=None):
        body = {'payment_date': payment_date, 'employee_ids': employee_ids,
                'disbursement': {'method': method}}
        if amounts is not None:
            body['amounts'] = amounts
        if advice is not None:
            body['disbursement']['bank_advice_id'] = advice.pk
        with mock.patch(POST, side_effect=_erp_answer) as post:
            response = self.client.post(
                url or f'/api/service_payroll/payroll-runs/{self.run.pk}/mark-paid/',
                body, format='json')
        return response, post

    def _record(self, employee):
        return PayrollRecord.objects.get(payroll_run=self.run, employee=employee)

    @staticmethod
    def _rows(post):
        return [row for call in post.call_args_list for row in call.args[0]['employees']]


class PartialPaymentTests(_PartialFixture):

    def test_a_part_payment_is_recorded_but_does_not_finish_the_record(self):
        response, post = self._pay(['ADV001'], {'ADV001': '20000'})

        self.assertEqual(response.status_code, status.HTTP_200_OK, response.data)
        self.assertEqual(response.data['part_paid'], ['ADV001'])
        self.assertEqual(response.data['paid'], [])

        record = self._record(self.ho_employee)
        self.assertEqual(record.amount_paid, Decimal('20000.00'))
        self.assertFalse(record.is_paid)
        self.assertEqual(record.outstanding, Decimal('28500.00'))
        self.assertEqual(record.payment_status, PayrollRecord.PAYMENT_PARTIAL)

        payment = PayrollRecordPayment.objects.get(payroll_run=self.run)
        self.assertEqual(payment.amount, Decimal('20000.00'))
        self.assertFalse(payment.is_final)
        self.assertEqual(payment.status, PayrollRecordPayment.STATUS_POSTED)
        self.assertEqual(payment.payment_method, 'BANK')
        self.assertEqual(payment.batch_seq, record.disbursement_batch_seq)

        self.run.refresh_from_db()
        self.assertEqual(self.run.status, 'APPROVED')

    def test_the_voucher_row_carries_the_part_not_the_whole(self):
        _, post = self._pay(['ADV001'], {'ADV001': '20000'})
        rows = self._rows(post)
        self.assertEqual([(r['employee_id'], r['net_salary']) for r in rows],
                         [('ADV001', '20000.00')])

    def test_paying_the_remainder_finishes_the_record(self):
        self._pay(['ADV001'], {'ADV001': '20000'})
        response, post = self._pay(['ADV001'])

        self.assertEqual(response.status_code, status.HTTP_200_OK, response.data)
        self.assertEqual(response.data['paid'], ['ADV001'])
        self.assertEqual(self._rows(post)[0]['net_salary'], '28500.00')

        record = self._record(self.ho_employee)
        self.assertTrue(record.is_paid)
        self.assertEqual(record.amount_paid, Decimal('48500.00'))
        self.assertEqual(record.outstanding, Decimal('0.00'))
        payments = list(PayrollRecordPayment.objects.filter(payroll_run=self.run)
                        .order_by('created_at'))
        self.assertEqual([p.amount for p in payments],
                         [Decimal('20000.00'), Decimal('28500.00')])
        self.assertEqual([p.is_final for p in payments], [False, True])

    def test_each_part_gets_its_own_voucher_reference(self):
        self._pay(['ADV001'], {'ADV001': '20000'})
        self._pay(['ADV001'])
        self.assertEqual(
            ERPVoucherReference.objects.filter(
                source_type=ERPVoucherReference.SOURCE_PAYROLL_DISB,
                source_id__startswith=f'{self.run.pk}:').count(),
            2,
        )

    def test_the_mirror_record_waits_for_the_last_part(self):
        PayrollRecordSystemGenerated.objects.create(
            payroll_run=self.run, employee=self.ho_employee, base_salary=Decimal('48500'))
        mirror = lambda: PayrollRecordSystemGenerated.objects.get(  # noqa: E731
            payroll_run=self.run, employee=self.ho_employee)

        self._pay(['ADV001'], {'ADV001': '1000'})
        self.assertFalse(mirror().is_paid)
        self._pay(['ADV001'])
        self.assertTrue(mirror().is_paid)

    def test_the_run_turns_paid_only_when_every_record_is_paid_in_full(self):
        codes = ['ADV001', 'ADV002', 'ADV003', 'ADV004']
        self._pay(codes, {'ADV002': '100'})
        self.run.refresh_from_db()
        self.assertEqual(self.run.status, 'APPROVED')

        self._pay(['ADV002'])
        self.run.refresh_from_db()
        self.assertEqual(self.run.status, 'PAID')

    def test_a_full_payment_through_the_new_path_is_unchanged(self):
        """No amounts, nobody part-paid: the old key, the whole net salary, one row each."""
        response, post = self._pay(['ADV001', 'ADV002'])
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        payload = post.call_args.args[0]
        self.assertEqual(payload['batch_seq'], build_batch_seq(PAY_DATE, ['ADV001', 'ADV002']))
        self.assertEqual({r['net_salary'] for r in payload['employees']},
                         {'48500.00', '92500.00'})
        self.assertTrue(all(p.is_final for p in PayrollRecordPayment.objects.all()))
        self.assertEqual(self._record(self.site_employee).amount_paid, Decimal('92500.00'))

    def test_the_disbursement_page_endpoint_pays_the_same_way(self):
        response, post = self._pay(
            ['ADV001'], {'ADV001': '500'},
            url=f'/api/service_payroll/payroll/disbursement/{self.run.pk}/disburse/')
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.data)
        self.assertIn('paid in part', response.data['message'])
        self.assertEqual(response.data['run_status'], 'APPROVED')
        self.assertEqual(self._record(self.ho_employee).amount_paid, Decimal('500.00'))


class AmountValidationTests(_PartialFixture):

    def _refused(self, amounts, fragment):
        response, post = self._pay(['ADV001'], amounts)
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST, response.data)
        self.assertIn(fragment, str(response.data['error']))
        post.assert_not_called()
        self.assertFalse(PayrollRecordPayment.objects.exists())
        self.assertEqual(self._record(self.ho_employee).amount_paid, Decimal('0.00'))

    def test_more_than_is_owed_is_refused(self):
        self._refused({'ADV001': '48500.01'}, 'cannot be paid')

    def test_zero_is_refused(self):
        self._refused({'ADV001': '0'}, 'more than zero')

    def test_a_negative_amount_is_refused(self):
        self._refused({'ADV001': '-5'}, 'more than zero')

    def test_fractions_of_a_cent_are_refused(self):
        self._refused({'ADV001': '10.005'}, 'two decimal places')

    def test_nonsense_is_refused(self):
        self._refused({'ADV001': 'ten'}, 'not a valid amount')

    def test_an_amount_for_someone_outside_the_batch_is_refused(self):
        self._refused({'ADV001': '10', 'ADV002': '10'}, 'not in this')

    def test_two_parts_cannot_together_pay_more_than_is_owed(self):
        self._pay(['ADV001'], {'ADV001': '40000'})
        response, post = self._pay(['ADV001'], {'ADV001': '10000'})
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn('owed 8500.00', response.data['error'])
        post.assert_not_called()


class BatchKeyTests(_PartialFixture):

    def test_a_retry_after_rollback_reaches_the_same_voucher(self):
        """ERP committed, HRM failed afterwards: the retry must send the same key."""
        with mock.patch.object(PayrollDisbursementUtils, 'record_payment',
                               side_effect=RuntimeError('database went away')):
            failed, first = self._pay(['ADV001'], {'ADV001': '20000'})
        self.assertEqual(failed.status_code, status.HTTP_500_INTERNAL_SERVER_ERROR)
        self.assertEqual(self._record(self.ho_employee).amount_paid, Decimal('0.00'))

        retried, second = self._pay(['ADV001'], {'ADV001': '20000'})
        self.assertEqual(retried.status_code, status.HTTP_200_OK)
        self.assertEqual(first.call_args.args[0]['batch_seq'],
                         second.call_args.args[0]['batch_seq'])

    def test_a_second_identical_part_on_the_same_day_is_a_new_batch(self):
        _, first = self._pay(['ADV001'], {'ADV001': '1000'})
        _, second = self._pay(['ADV001'], {'ADV001': '1000'})
        self.assertNotEqual(first.call_args.args[0]['batch_seq'],
                            second.call_args.args[0]['batch_seq'])

    def test_a_part_payment_does_not_use_the_full_payment_key(self):
        _, post = self._pay(['ADV001'], {'ADV001': '1000'})
        self.assertNotEqual(post.call_args.args[0]['batch_seq'],
                            build_batch_seq(PAY_DATE, ['ADV001']))

    def test_paying_the_rest_of_a_part_paid_record_is_not_a_full_payment_key(self):
        self._pay(['ADV001'], {'ADV001': '1000'})
        _, post = self._pay(['ADV001'])
        self.assertNotEqual(post.call_args.args[0]['batch_seq'],
                            build_batch_seq(PAY_DATE, ['ADV001']))

    def test_batch_seq_for_returns_none_for_a_plain_full_payment(self):
        record = self._record(self.ho_employee)
        self.assertIsNone(PayrollDisbursementUtils.batch_seq_for(
            PAY_DATE, [record], {'ADV001': record.outstanding}))


class PayloadAmountTests(_PartialFixture):
    """``build_disbursement_payload`` with and without amounts."""

    def _instruction(self):
        return SimpleNamespace(
            for_employee=lambda employee: ('BANK', None, None),
            is_exception=lambda employee: False,
            erp_bank_account_id=None, erp_cash_account_id=None,
            as_payload=lambda: {},
        )

    def test_without_amounts_every_row_is_the_net_salary(self):
        records = [self._record(self.ho_employee), self._record(self.site_employee)]
        payload = build_disbursement_payload(self.run, records, self._instruction(), PAY_DATE)
        self.assertEqual([r['net_salary'] for r in payload['employees']],
                         ['48500.00', '92500.00'])
        self.assertEqual(payload['batch_seq'], build_batch_seq(PAY_DATE, ['ADV001', 'ADV002']))

    def test_amounts_and_an_explicit_key_are_honoured(self):
        records = [self._record(self.ho_employee), self._record(self.site_employee)]
        payload = build_disbursement_payload(
            self.run, records, self._instruction(), PAY_DATE,
            amounts={'ADV001': Decimal('100')}, batch_seq='partial-key')
        self.assertEqual([r['net_salary'] for r in payload['employees']],
                         ['100.00', '92500.00'])
        self.assertEqual(payload['batch_seq'], 'partial-key')


class AdvicePartialTests(_PartialFixture):

    def _issued_advice(self, codes):
        from service_payroll.utils.bank_advice_templates import generation
        advice = generation.generate_advice(
            self.run, company=self.company, bank_name='Trust Bank Ltd',
            employee_ids=codes, location_ids=None)
        advice.status = BankAdvice.STATUS_ISSUED
        advice.save(update_fields=['status'])
        return advice

    def test_an_advice_raised_after_a_part_payment_asks_only_for_the_rest(self):
        self._pay(['ADV001'], {'ADV001': '8500'})
        advice = self._issued_advice(['ADV001'])
        line = advice.lines.get()
        self.assertEqual(line.amount, Decimal('40000.00'))
        self.assertEqual(advice.total_amount, Decimal('40000.00'))

        response, post = self._pay(['ADV001'], advice=advice)
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.data)
        self.assertEqual(self._rows(post)[0]['net_salary'], '40000.00')
        self.assertTrue(self._record(self.ho_employee).is_paid)
        advice.refresh_from_db()
        self.assertEqual(advice.status, BankAdvice.STATUS_DISBURSED)
        self.assertEqual(
            PayrollRecordPayment.objects.filter(bank_advice=advice).count(), 1)

    def test_an_advice_overtaken_by_a_part_payment_is_refused(self):
        advice = self._issued_advice(['ADV001'])
        self._pay(['ADV001'], {'ADV001': '1000'})
        response, post = self._pay(['ADV001'], advice=advice)
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn('Cancel the advice', response.data['error'])
        post.assert_not_called()

    def test_an_amount_that_disagrees_with_the_advice_is_refused(self):
        advice = self._issued_advice(['ADV001'])
        response, post = self._pay(['ADV001'], {'ADV001': '100'}, advice=advice)
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn('pays exactly what the bank was told', response.data['error'])
        post.assert_not_called()

    def test_a_letter_paid_against_cannot_be_cancelled(self):
        advice = self._issued_advice(['ADV001', 'ADV002'])
        self._pay(['ADV001'], advice=advice)
        response = self.client.post(
            f'/api/service_payroll/payroll/bank-advice/{advice.pk}/cancel/')
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    def test_a_letter_overtaken_by_a_payment_elsewhere_can_be_cancelled(self):
        """The case cancelling exists for: it must be raised again for the smaller sum."""
        advice = self._issued_advice(['ADV001'])
        self._pay(['ADV001'], {'ADV001': '1000'})
        response = self.client.post(
            f'/api/service_payroll/payroll/bank-advice/{advice.pk}/cancel/')
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.data)

    def test_the_picker_offers_the_part_paid_employee_at_the_outstanding_amount(self):
        from service_payroll.utils.bank_advice_templates import generation
        self._pay(['ADV001'], {'ADV001': '8500'})
        employees, _, totals = generation.selection_options(self.run)
        row = next(e for e in employees if e['employee_id'] == 'ADV001')
        self.assertIn('PARTIALLY_PAID', row['flags'])
        self.assertTrue(row['eligible'])
        self.assertTrue(row['selectable'], 'an information flag must not deselect them')
        self.assertEqual(row['outstanding'], '40000.00')
        # ADV001's 40,000 plus ADV002's 92,500.
        self.assertEqual(totals['selectable_total'], '132500.00')

    def test_a_fully_paid_employee_is_left_off_a_location_advice(self):
        self._pay(['ADV001'])
        from service_payroll.utils.bank_advice_templates import generation
        advice = generation.generate_advice(
            self.run, company=self.company, bank_name='Trust Bank Ltd',
            location_ids=[self.head_office.pk, self.site.pk])
        self.assertEqual(list(advice.lines.values_list('employee_code', flat=True)),
                         ['ADV002'])


class RunTotalsTests(_PartialFixture):

    def test_the_run_detail_counts_part_payments(self):
        self._pay(['ADV001'], {'ADV001': '8500'})
        self._pay(['ADV002'])
        response = self.client.get(
            f'/api/service_payroll/payroll-runs/{self.run.pk}/detail/')
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        data = response.data
        self.assertEqual(Decimal(str(data['total_paid']['total_paid_amount'])),
                         Decimal('101000.00'))
        self.assertEqual(data['total_paid']['total_paid_count'], 1)
        self.assertEqual(data['total_paid']['partially_paid_count'], 1)
        # 40,000 left of ADV001 and ADV003's 38,900; ADV004 owes nothing.
        self.assertEqual(Decimal(str(data['total_unpaid']['total_unpaid_amount'])),
                         Decimal('78900.00'))


class PayrollRunModelTests(_PartialFixture):

    def test_a_record_marked_paid_without_the_ledger_still_reads_paid_in_full(self):
        record = self._record(self.ho_employee)
        record.is_paid = True
        record.save(update_fields=['is_paid'], skip_recalculate=True)
        self.assertEqual(record.paid_to_date, Decimal('48500'))
        self.assertEqual(record.outstanding, Decimal('0.00'))
        self.assertEqual(record.payment_status, PayrollRecord.PAYMENT_PAID)

    def test_run_status_is_untouched_by_a_refused_batch(self):
        self._pay(['ADV001'], {'ADV001': '999999'})
        self.assertEqual(PayrollRun.objects.get(pk=self.run.pk).status, 'APPROVED')
