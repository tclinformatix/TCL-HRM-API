"""
Paying a payroll batch *against* a bank advice.

A bank advice is a letter naming the exact people a bank was instructed to credit.
The batch that pays it must describe the same people, or the two records of one
payment disagree — and the disagreement is invisible, because both halves look
internally consistent. These cases pin the three ways they could drift apart:

* **the batch names somebody the letter does not.** The bank was never told to pay
  them under this reference, so the advice would be marked settled for a payment it
  does not cover;
* **the same letter is paid twice.** An advice carries one
  ``disbursement_batch_seq`` and the disbursement register keys its letter column on
  ``(run, batch_seq)``, so a second batch overwrites the first and the first batch's
  rows silently lose the letter they were paid under;
* **a refusal that arrives too late to be free.** The ERP voucher is posted over HTTP
  to another service and is not covered by HRM's transaction. Every refusal here is
  remedied by changing who is in the batch, which changes ``build_batch_seq`` — so a
  check that ran after the post would leave an orphaned voucher behind on every
  correction. ``test_membership_is_checked_before_the_voucher_is_posted`` is the case
  that holds that ordering in place, and is the reason the validation half is a
  separate function from the settle half.

The fixture is ``_AdviceFixture`` from ``test_bank_advice``: a two-location APPROVED
run whose employees include one with no account number and one with no net pay.
"""

from decimal import Decimal
from unittest import mock

from rest_framework import status

from service_payroll.models import BankAdvice, PayrollRecord, PayrollRun
from service_payroll.utils.utils_payroll.utils_payroll import PayrollUtils

from .test_bank_advice import _AdviceFixture


class _SettlementFixture(_AdviceFixture):
    """An issued advice over the two employees who can actually be paid."""

    def setUp(self):
        super().setUp()
        self.advice = self._generate(
            employee_ids=[self.ho_employee.employee_id,
                          self.site_employee.employee_id],
            location_ids=None)
        self.advice.status = BankAdvice.STATUS_ISSUED
        self.advice.save(update_fields=['status'])

    def _mark_paid(self, employee_ids, *, advice=..., payment_date='2026-07-05'):
        """POST mark-paid with the ERP voucher stubbed, returning (response, post_mock).

        ``advice`` defaults to this fixture's advice; pass ``None`` for a batch that
        references no letter at all.
        """
        advice_id = self.advice.pk if advice is ... else (
            advice.pk if advice is not None else None)
        body = {'payment_date': payment_date, 'employee_ids': employee_ids,
                'disbursement': {'method': 'BANK', 'bank_advice_id': advice_id}}
        with mock.patch.object(PayrollUtils, '_post_disbursement_to_erp') as post:
            response = self.client.post(
                f'/api/service_payroll/payroll-runs/{self.run.pk}/mark-paid/',
                body, format='json')
        return response, post

    def _is_paid(self, employee):
        return PayrollRecord.objects.get(
            payroll_run=self.run, employee=employee).is_paid


class BankAdviceMembershipGuardTests(_SettlementFixture):

    def test_a_batch_matching_the_advice_settles_it(self):
        response, post = self._mark_paid([self.ho_employee.employee_id,
                                          self.site_employee.employee_id])

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        post.assert_called_once()
        self.advice.refresh_from_db()
        self.assertEqual(self.advice.status, BankAdvice.STATUS_DISBURSED)

    def test_an_employee_not_on_the_advice_refuses_the_whole_batch(self):
        """
        The bank was never told to pay them under this letter.

        Refused rather than silently narrowed to the advice's own people: a disburser
        who believed they had paid forty and had in fact paid thirty-one would have no
        way of telling from the response.
        """
        response, _ = self._mark_paid([self.ho_employee.employee_id,
                                       self.no_account.employee_id])

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn(self.no_account.employee_id, str(response.data))
        self.assertIn(self.advice.reference_no, str(response.data))

    def test_a_refusal_leaves_every_record_unpaid(self):
        """All or nothing — a rejected batch must not half-pay itself."""
        self._mark_paid([self.ho_employee.employee_id,
                         self.no_account.employee_id])

        self.assertFalse(self._is_paid(self.ho_employee))
        self.assertFalse(self._is_paid(self.no_account))

    def test_membership_is_checked_before_the_voucher_is_posted(self):
        """
        A refusal must not leave a voucher behind in ERP.

        HRM's transaction rolls back; the voucher ERP has already committed does not.
        And the remedy for this refusal is to change the employee set, which changes
        `build_batch_seq` — so the corrected retry is a different batch, ERP posts a
        second voucher, and the first is orphaned there with no ERPVoucherReference row
        here to reconcile it against.
        """
        _, post = self._mark_paid([self.ho_employee.employee_id,
                                   self.no_account.employee_id])

        post.assert_not_called()

    def test_paying_a_subset_of_the_advice_is_allowed(self):
        """
        `records_to_pay` excludes anyone already paid, so a retry after a partial
        payment is a subset by construction. Refusing one would make an advice
        unpayable the moment a single person on it was paid by any route.
        """
        response, _ = self._mark_paid([self.ho_employee.employee_id])

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertTrue(self._is_paid(self.ho_employee))

    def test_a_batch_naming_no_advice_is_unaffected(self):
        """Paying without a letter is normal — cash, or a letter written elsewhere."""
        response, post = self._mark_paid(
            [self.no_account.employee_id], advice=None)

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        post.assert_called_once()
        self.assertTrue(self._is_paid(self.no_account))

    def test_an_advice_raised_for_another_run_is_still_refused(self):
        """Regression guard on the check that already existed."""
        other_run = PayrollRun.objects.create(
            company=self.company, pay_period=self.period,
            run_name='Second Payroll - June 2026', status='APPROVED',
            fiscal_start_year=self.run.fiscal_start_year,
            fiscal_end_year=self.run.fiscal_end_year)
        other = self._generate(
            employee_ids=[self.ho_employee.employee_id], location_ids=None)
        BankAdvice.objects.filter(pk=other.pk).update(payroll_run=other_run)
        other.refresh_from_db()

        response, post = self._mark_paid(
            [self.ho_employee.employee_id], advice=other)

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn('different payroll run', str(response.data))
        post.assert_not_called()

    def test_a_cancelled_advice_is_still_refused(self):
        """Regression guard on the check that already existed."""
        self.advice.status = BankAdvice.STATUS_CANCELLED
        self.advice.save(update_fields=['status'])

        response, post = self._mark_paid([self.ho_employee.employee_id])

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        post.assert_not_called()


class BankAdviceReSettlementTests(_SettlementFixture):

    def test_a_partial_batch_leaves_the_advice_issued(self):
        """
        The flip to DISBURSED waits for full coverage.

        Settling on the first batch would make the guard below refuse the second half
        of a payment somebody deliberately split.
        """
        self._mark_paid([self.ho_employee.employee_id])

        self.advice.refresh_from_db()
        self.assertEqual(self.advice.status, BankAdvice.STATUS_ISSUED)

    def test_a_partial_batch_records_no_batch_seq(self):
        """
        The status and the batch seq have to move together.

        ``PayrollReversalWorkflow._reopen_bank_advices`` clears the seq only on advices
        it finds DISBURSED. A part-paid advice sits at ISSUED, so anything stamped on it
        here would survive a reversal and point at a voucher that no longer stands.
        """
        self._mark_paid([self.ho_employee.employee_id])

        self.advice.refresh_from_db()
        self.assertEqual(self.advice.disbursement_batch_seq, '')

    def test_the_batch_completing_the_advice_settles_it(self):
        self._mark_paid([self.ho_employee.employee_id])
        self._mark_paid([self.site_employee.employee_id])

        self.advice.refresh_from_db()
        self.assertEqual(self.advice.status, BankAdvice.STATUS_DISBURSED)

    def test_a_disbursed_advice_cannot_be_referenced_again(self):
        """
        One advice, one batch seq. A second batch against a settled letter would
        overwrite it, and the disbursement register keys on (run, batch_seq) — so the
        first batch's rows would quietly lose the letter they were paid under.
        """
        self._mark_paid([self.ho_employee.employee_id,
                         self.site_employee.employee_id])
        self.advice.refresh_from_db()
        self.assertEqual(self.advice.status, BankAdvice.STATUS_DISBURSED)

        response, post = self._mark_paid([self.no_account.employee_id])

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn('already been disbursed', str(response.data))
        post.assert_not_called()

    def test_a_settled_advice_keeps_the_batch_that_settled_it(self):
        self._mark_paid([self.ho_employee.employee_id,
                         self.site_employee.employee_id])
        self.advice.refresh_from_db()
        settled_under = self.advice.disbursement_batch_seq

        self._mark_paid([self.no_account.employee_id])

        self.advice.refresh_from_db()
        self.assertEqual(self.advice.disbursement_batch_seq, settled_under)


class BankAdviceCancellationTests(_SettlementFixture):

    def test_an_advice_paid_in_part_cannot_be_cancelled(self):
        """
        A half-paid letter sits at ISSUED until the rest is paid, so a status check
        alone would let somebody withdraw a letter money has already moved under.
        """
        self._mark_paid([self.ho_employee.employee_id])

        response = self.client.post(
            f'/api/service_payroll/payroll/bank-advice/{self.advice.pk}/cancel/',
            {}, format='json')

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.advice.refresh_from_db()
        self.assertEqual(self.advice.status, BankAdvice.STATUS_ISSUED)

    def test_an_unpaid_advice_can_still_be_cancelled(self):
        response = self.client.post(
            f'/api/service_payroll/payroll/bank-advice/{self.advice.pk}/cancel/',
            {}, format='json')

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.advice.refresh_from_db()
        self.assertEqual(self.advice.status, BankAdvice.STATUS_CANCELLED)


class PartPaymentAdviceSettlementTests(_AdviceFixture):
    """
    An advice raised for *part* of a salary.

    Settlement used to wait for every record on the letter to be paid in full, so an
    advice for half a salary would never settle — and the next batch against it would
    pay the same half again. A line is now settled once its own amount has gone out
    under the letter.
    """

    def setUp(self):
        super().setUp()
        self.advice = self._generate(
            location_ids=None,
            employee_ids=[self.ho_employee.employee_id, self.site_employee.employee_id],
            amounts={self.ho_employee.employee_id: '20000.00',
                     self.site_employee.employee_id: '50000.00'})
        self.advice.status = BankAdvice.STATUS_ISSUED
        self.advice.save(update_fields=['status'])
        self.codes = [self.ho_employee.employee_id, self.site_employee.employee_id]

    def _mark_paid(self, employee_ids, **disbursement):
        body = {'payment_date': '2026-07-05', 'employee_ids': employee_ids,
                'disbursement': {'method': 'BANK', 'bank_advice_id': self.advice.pk,
                                 **disbursement}}
        with mock.patch.object(PayrollUtils, '_post_disbursement_to_erp') as post:
            response = self.client.post(
                f'/api/service_payroll/payroll-runs/{self.run.pk}/mark-paid/',
                body, format='json')
        return response, post

    def _record(self, employee):
        return PayrollRecord.objects.get(payroll_run=self.run, employee=employee)

    def test_the_batch_pays_the_advised_part(self):
        response, post = self._mark_paid(self.codes)

        self.assertEqual(response.status_code, status.HTTP_200_OK, response.data)
        amounts = post.call_args.kwargs['amounts']
        self.assertEqual(amounts[self.ho_employee.employee_id], Decimal('20000.00'))
        self.assertEqual(amounts[self.site_employee.employee_id], Decimal('50000.00'))

    def test_a_part_paid_advice_settles_though_the_records_are_still_owed(self):
        self._mark_paid(self.codes)

        self.advice.refresh_from_db()
        self.assertEqual(self.advice.status, BankAdvice.STATUS_DISBURSED)
        self.assertFalse(self._record(self.ho_employee).is_paid)
        self.assertEqual(self._record(self.ho_employee).outstanding, Decimal('28500.00'))

    def test_a_settled_line_is_never_paid_twice(self):
        """Pay one line, then try it again: the second batch is refused, nothing posts."""
        self._mark_paid([self.ho_employee.employee_id])
        self.advice.refresh_from_db()
        self.assertEqual(self.advice.status, BankAdvice.STATUS_ISSUED)

        response, post = self._mark_paid([self.ho_employee.employee_id])

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn('already been paid', str(response.data))
        post.assert_not_called()
        self.assertEqual(self._record(self.ho_employee).outstanding, Decimal('28500.00'))

    def test_a_letter_split_across_two_batches_settles_on_the_second(self):
        self._mark_paid([self.ho_employee.employee_id])
        response, _ = self._mark_paid([self.site_employee.employee_id])

        self.assertEqual(response.status_code, status.HTTP_200_OK, response.data)
        self.advice.refresh_from_db()
        self.assertEqual(self.advice.status, BankAdvice.STATUS_DISBURSED)

    def test_the_detail_reports_what_is_left_on_each_line(self):
        self._mark_paid([self.ho_employee.employee_id])

        response = self.client.get(
            f'/api/service_payroll/payroll/bank-advice/{self.advice.pk}/')

        lines = {row['employee']: row for row in response.data['lines']}
        ho = lines[self.ho_employee.employee_id]
        site = lines[self.site_employee.employee_id]
        self.assertTrue(ho['settled'])
        self.assertEqual(Decimal(ho['amount_paid']), Decimal('20000.00'))
        self.assertEqual(Decimal(ho['remaining']), Decimal('0'))
        self.assertFalse(site['settled'])
        self.assertEqual(Decimal(site['remaining']), Decimal('50000.00'))


class DraftAdviceDisbursementTests(_AdviceFixture):
    """A draft attached in the disburse window is issued by the batch that pays it."""

    def setUp(self):
        super().setUp()
        self.advice = self._generate(
            location_ids=None,
            employee_ids=[self.ho_employee.employee_id, self.site_employee.employee_id])
        self.codes = [self.ho_employee.employee_id, self.site_employee.employee_id]

    def _mark_paid(self, **disbursement):
        body = {'payment_date': '2026-07-05', 'employee_ids': self.codes,
                'disbursement': {'method': 'BANK', 'bank_advice_id': self.advice.pk,
                                 **disbursement}}
        with mock.patch.object(PayrollUtils, '_post_disbursement_to_erp') as post:
            response = self.client.post(
                f'/api/service_payroll/payroll-runs/{self.run.pk}/mark-paid/',
                body, format='json')
        return response, post

    def test_a_draft_is_refused_without_the_issue_flag(self):
        response, post = self._mark_paid()

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn('draft', str(response.data).lower())
        self.advice.refresh_from_db()
        self.assertEqual(self.advice.status, BankAdvice.STATUS_DRAFT)

    def test_the_draft_refusal_comes_before_the_voucher_is_posted(self):
        _, post = self._mark_paid()
        post.assert_not_called()

    def test_with_the_flag_the_draft_is_issued_and_settled(self):
        response, post = self._mark_paid(issue_bank_advice=True)

        self.assertEqual(response.status_code, status.HTTP_200_OK, response.data)
        post.assert_called_once()
        self.advice.refresh_from_db()
        self.assertEqual(self.advice.status, BankAdvice.STATUS_DISBURSED)
        self.assertIsNotNone(self.advice.issued_at)

    def test_a_partial_batch_with_the_flag_leaves_it_issued(self):
        self.codes = [self.ho_employee.employee_id]
        response, _ = self._mark_paid(issue_bank_advice=True)

        self.assertEqual(response.status_code, status.HTTP_200_OK, response.data)
        self.advice.refresh_from_db()
        self.assertEqual(self.advice.status, BankAdvice.STATUS_ISSUED)
        self.assertIsNotNone(self.advice.issued_at)
