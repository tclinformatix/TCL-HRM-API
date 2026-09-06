"""
Retrying a payroll voucher ERP refused.

The accrual posts from a background task, so nobody is watching when it fails. It retries
automatically five times over roughly eighty minutes and then stops — which covers a
transport blip but not "no GL account is mapped for this deduction", the kind of refusal an
admin fixes the next morning. Before this the run was stuck: a FAILED row, a corrected
configuration, and no way to join them up short of cancelling and re-approving.

The thing these tests exist to pin is that a retry cannot put a second voucher in the
ledger. Three independent guards stop it, and each is checked here:

  1. only a FAILED reference is eligible — POSTED and SUBMITTED are refused with a reason;
  2. the run must still be APPROVED, or accruing would book a liability nobody authorised;
  3. the task re-checks `is_already_posted` before crossing the wire.

ERP's own `external_id` uniqueness is the fourth and final net, and lives in that codebase.
"""

from decimal import Decimal
from unittest import mock

from datetime import date

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse
from rest_framework import status
from rest_framework.test import APITestCase

from audit.models import CRUDLog
from business_company.models import Company
from service_payroll.models import ERPVoucherReference, PayPeriod, PayrollRun
from service_payroll.utils._utils_erp_accounting.utils_voucher_reference import (
    failed_references_for_payroll_run,
    is_already_posted,
    map_erp_status,
    record_failed,
    record_posted,
    refresh_payroll_run_statuses,
    refusal_reason,
    vouchers_for_payroll_run,
)

User = get_user_model()


class VoucherRetryGuardTests(TestCase):
    """The rules that decide whether a voucher may be re-posted at all."""

    RUN_ID = 4242

    def _reference(self, status, source_type=None, source_id=None, attempts=1):
        return ERPVoucherReference.objects.create(
            source_type=source_type or ERPVoucherReference.SOURCE_PAYROLL_ACCRUAL,
            source_id=source_id or str(self.RUN_ID),
            status=status,
            attempts=attempts,
            amount=Decimal('0.00'),
        )

    def test_a_failed_accrual_is_retryable(self):
        reference = self._reference(ERPVoucherReference.STATUS_FAILED)

        self.assertIsNone(refusal_reason(reference))
        self.assertEqual(
            [r.pk for r in failed_references_for_payroll_run(self.RUN_ID)],
            [reference.pk],
        )

    def test_a_posted_voucher_is_refused(self):
        reference = self._reference(ERPVoucherReference.STATUS_POSTED)

        self.assertIn('already posted', refusal_reason(reference))
        self.assertEqual(failed_references_for_payroll_run(self.RUN_ID), [])

    def test_a_submitted_voucher_is_refused(self):
        """SUBMITTED is raised and balanced in ERP, just awaiting a human to post it."""
        reference = self._reference(ERPVoucherReference.STATUS_SUBMITTED)

        self.assertIn('already raised', refusal_reason(reference))
        self.assertEqual(failed_references_for_payroll_run(self.RUN_ID), [])

    def test_a_reversed_voucher_is_refused(self):
        reference = self._reference(ERPVoucherReference.STATUS_REVERSED)

        self.assertIn('reversed', refusal_reason(reference))

    def test_a_cancelled_voucher_is_refused(self):
        reference = self._reference(ERPVoucherReference.STATUS_CANCELLED)

        self.assertIn('cancelled', refusal_reason(reference))

    def test_a_missing_reference_is_refused(self):
        self.assertIn('no voucher record', refusal_reason(None))

    def test_another_runs_failure_is_not_picked_up(self):
        """`source_id` prefix matching must not let run 4 collect run 42's failure."""
        self._reference(ERPVoucherReference.STATUS_FAILED, source_id='4')
        mine = self._reference(ERPVoucherReference.STATUS_FAILED, source_id='42')

        found = failed_references_for_payroll_run('42')

        self.assertEqual([r.pk for r in found], [mine.pk])

    def test_a_failed_disbursement_batch_is_found_by_its_composite_key(self):
        """Disbursements key on "<run>:<batch>", and must still be reported as failures."""
        batch = self._reference(
            ERPVoucherReference.STATUS_FAILED,
            source_type=ERPVoucherReference.SOURCE_PAYROLL_DISB,
            source_id=f'{self.RUN_ID}:1',
        )

        found = failed_references_for_payroll_run(self.RUN_ID)

        self.assertIn(batch.pk, [r.pk for r in found])

    def test_is_already_posted_covers_submitted_as_well_as_posted(self):
        self._reference(ERPVoucherReference.STATUS_SUBMITTED)

        self.assertTrue(is_already_posted(
            ERPVoucherReference.SOURCE_PAYROLL_ACCRUAL, self.RUN_ID,
        ))

    def test_is_already_posted_is_false_for_a_failure(self):
        self._reference(ERPVoucherReference.STATUS_FAILED)

        self.assertFalse(is_already_posted(
            ERPVoucherReference.SOURCE_PAYROLL_ACCRUAL, self.RUN_ID,
        ))

    def test_record_failed_clears_any_stale_voucher_number(self):
        """A row that posted and later failed must not keep pointing at the old voucher."""
        self._reference(ERPVoucherReference.STATUS_POSTED)
        ERPVoucherReference.objects.filter(source_id=str(self.RUN_ID)).update(
            voucher_no='JV-001', journal_entry_id='abc', amount=Decimal('100.00'),
        )

        record_failed(
            source_type=ERPVoucherReference.SOURCE_PAYROLL_ACCRUAL,
            source_id=self.RUN_ID, error='ERP said no', attempts=3,
        )

        reference = ERPVoucherReference.objects.get(source_id=str(self.RUN_ID))
        self.assertEqual(reference.status, ERPVoucherReference.STATUS_FAILED)
        self.assertEqual(reference.voucher_no, '')
        self.assertEqual(reference.journal_entry_id, '')
        self.assertEqual(reference.attempts, 3)


class AccrualTaskRetrySafetyTests(TestCase):
    """`post_payroll_accrual` re-checks everything before it crosses the wire."""

    def _run(self, status='APPROVED'):
        """A stand-in for the run row the task loads, with only what it reads."""
        return mock.Mock(pk=99, status=status, company=None)

    def test_the_task_does_not_post_when_a_voucher_already_stands(self):
        from service_payroll import tasks

        ERPVoucherReference.objects.create(
            source_type=ERPVoucherReference.SOURCE_PAYROLL_ACCRUAL,
            source_id='99', status=ERPVoucherReference.STATUS_POSTED,
            amount=Decimal('10.00'),
        )

        with mock.patch.object(tasks, 'logger'), \
                mock.patch('service_payroll.models.PayrollRun.objects') as runs, \
                mock.patch(
                    'service_payroll.utils._utils_erp_accounting'
                    '.utils_erp_accounting_client.ERPAccountingClient'
                ) as client:
            runs.select_related.return_value.filter.return_value.first.return_value = \
                self._run()
            tasks.post_payroll_accrual(99)

        client.assert_not_called()

    def test_the_task_does_not_post_for_a_run_that_is_no_longer_approved(self):
        from service_payroll import tasks

        with mock.patch.object(tasks, 'logger'), \
                mock.patch('service_payroll.models.PayrollRun.objects') as runs, \
                mock.patch(
                    'service_payroll.utils._utils_erp_accounting'
                    '.utils_erp_accounting_client.ERPAccountingClient'
                ) as client:
            runs.select_related.return_value.filter.return_value.first.return_value = \
                self._run(status='CALCULATED')
            tasks.post_payroll_accrual(99)

        client.assert_not_called()
        self.assertFalse(
            ERPVoucherReference.objects.filter(source_id='99').exists(),
            'A run that is not approved must not even leave a voucher reference.',
        )


class RetryVouchersEndpointTests(APITestCase):
    """`POST /payroll-runs/<id>/retry-vouchers/` — what the Retry button reaches."""

    def setUp(self):
        # Superuser: the action is wrapped in @require_permission, which short-circuits on
        # is_superuser. These cases are about the retry rules, not about who may press it.
        self.user = User.objects.create_superuser(
            username='retryuser', password='pass12345', email='retry@example.com',
        )
        self.client.force_authenticate(user=self.user)

        self.company = Company.objects.create(
            name='Retry Co', short_name='RC', company_type='LLC',
            email='retry@co.com', status='ACTIVE',
        )
        self.pay_period = PayPeriod.objects.create(
            company=self.company, period_name='July 2026',
            start_date=date(2026, 7, 1), end_date=date(2026, 7, 31),
            payment_date=date(2026, 8, 5), status='OPEN',
        )
        self.run = PayrollRun.objects.create(
            company=self.company, pay_period=self.pay_period,
            run_name='Regular Payroll - Jul 2026', status='APPROVED',
        )
        self.url = reverse('payroll-run-retry-vouchers', args=[self.run.pk])

    def _reference(self, status_value, source_type=None, source_id=None, attempts=1):
        return ERPVoucherReference.objects.create(
            company=self.company,
            source_type=source_type or ERPVoucherReference.SOURCE_PAYROLL_ACCRUAL,
            source_id=source_id or str(self.run.pk),
            status=status_value,
            attempts=attempts,
            last_error="No GL account for deduction 'Late Deduction'.",
            amount=Decimal('0.00'),
        )

    def _post(self):
        """Post to the endpoint with the Celery hop stubbed, returning (response, task)."""
        with mock.patch(
            'service_payroll.views.payroll.payroll_run.post_payroll_accrual'
        ) as task:
            response = self.client.post(self.url)
        return response, task

    def test_a_failed_accrual_is_queued_with_its_attempts_carried_over(self):
        self._reference(ERPVoucherReference.STATUS_FAILED, attempts=5)

        response, task = self._post()

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(len(response.data['queued']), 1)
        self.assertEqual(response.data['queued'][0]['attempts_so_far'], 5)
        # The offset is what keeps the recorded count climbing across manual retries
        # instead of restarting at 1 and losing how often ERP has refused this run.
        task.delay.assert_called_once_with(str(self.run.pk), None, 5)

    def test_the_erp_message_comes_back_so_the_user_sees_what_they_are_retrying(self):
        self._reference(ERPVoucherReference.STATUS_FAILED)

        response, _ = self._post()

        self.assertIn('Late Deduction', response.data['queued'][0]['last_error'])

    def test_a_posted_voucher_is_not_re_queued(self):
        self._reference(ERPVoucherReference.STATUS_POSTED)

        response, task = self._post()

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data['queued'], [])
        task.delay.assert_not_called()

    def test_a_submitted_voucher_is_not_re_queued(self):
        self._reference(ERPVoucherReference.STATUS_SUBMITTED)

        response, task = self._post()

        self.assertEqual(response.data['queued'], [])
        task.delay.assert_not_called()

    def test_a_run_that_is_no_longer_approved_is_refused(self):
        """Accruing an un-approved run would book a liability nobody authorised."""
        self._reference(ERPVoucherReference.STATUS_FAILED)
        self.run.status = 'CALCULATED'
        self.run.save(update_fields=['status'])

        response, task = self._post()

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn('CALCULATED', response.data['error'])
        task.delay.assert_not_called()

    def test_a_cancelled_run_is_refused(self):
        self._reference(ERPVoucherReference.STATUS_FAILED)
        self.run.status = 'CANCELLED'
        self.run.save(update_fields=['status'])

        response, task = self._post()

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        task.delay.assert_not_called()

    def test_a_paid_run_may_still_retry_its_accrual(self):
        """A run can be marked paid while its accrual is still FAILED; that is the case
        most in need of a retry, since the disbursement has no liability to settle."""
        self._reference(ERPVoucherReference.STATUS_FAILED)
        self.run.status = 'PAID'
        self.run.save(update_fields=['status'])

        response, task = self._post()

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        task.delay.assert_called_once()

    def test_a_failed_disbursement_is_refused_and_says_where_to_go(self):
        """Re-posting a disbursement without its payment instruction would invent the
        batch it settled, so it is refused rather than queued."""
        self._reference(
            ERPVoucherReference.STATUS_FAILED,
            source_type=ERPVoucherReference.SOURCE_PAYROLL_DISB,
            source_id=f'{self.run.pk}:1',
        )

        response, task = self._post()

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data['queued'], [])
        self.assertEqual(len(response.data['refused']), 1)
        self.assertIn('disbursement screen', response.data['refused'][0]['reason'])
        task.delay.assert_not_called()

    def test_a_run_with_nothing_failed_is_told_so_rather_than_erroring(self):
        response, task = self._post()

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data['queued'], [])
        self.assertIn('no failed voucher', response.data['message'])
        task.delay.assert_not_called()

    def test_pressing_retry_twice_queues_one_posting_per_press_and_no_second_voucher(self):
        """Two presses queue the same idempotent task; neither writes a voucher here, and
        the task's own `is_already_posted` check is what stops the second from posting."""
        self._reference(ERPVoucherReference.STATUS_FAILED)

        first, first_task = self._post()
        second, second_task = self._post()

        self.assertEqual(first.status_code, status.HTTP_200_OK)
        self.assertEqual(second.status_code, status.HTTP_200_OK)
        first_task.delay.assert_called_once()
        second_task.delay.assert_called_once()
        self.assertEqual(
            ERPVoucherReference.objects.filter(source_id=str(self.run.pk)).count(), 1,
        )

    def test_the_retry_is_written_to_the_audit_log(self):
        """A manual re-post of a ledger document has to be attributable."""
        self._reference(ERPVoucherReference.STATUS_FAILED)

        self._post()

        entry = CRUDLog.objects.filter(
            model_name='PayrollRun', record_id=str(self.run.pk),
        ).order_by('-id').first()
        self.assertIsNotNone(entry, 'The retry left no audit trail.')
        self.assertEqual(entry.changes.get('action'), 'RETRY_VOUCHERS')


class DisbursementReadinessGateTests(APITestCase):
    """
    `GET /payroll-runs/erp-accounting-status/` — what greys out the Disburse button.

    Paying a run writes a second voucher with its own accounts: it credits the bank or cash
    the money left, which the accrual never touches. A company can therefore be perfectly able
    to accrue and have nothing to pay from, and the button looked identical either way until
    this was read — the failure arrived after the batch had been assembled and submitted.

    The gate closes only on an explicit ``disbursement_ready: false``. That asymmetry is the
    whole design: this endpoint sits behind a cross-service call, and a gate that closed on
    silence would let an ERP outage stop payroll. ERP refusing a genuinely unpayable run is a
    backstop that still works; a frontend that cannot pay a payable one is not.
    """

    def setUp(self):
        self.user = User.objects.create_superuser(
            username='gateuser', password='pass12345', email='gate@example.com',
        )
        self.client.force_authenticate(user=self.user)
        self.company = Company.objects.create(
            name='Gate Co', short_name='GC', company_type='LLC',
            email='gate@co.com', status='ACTIVE',
        )
        self.url = reverse('payroll-run-erp-accounting-status')

    def _get(self, erp_answer=None, erp_error=None):
        module = 'service_payroll.views.payroll.payroll_run.ERPAccountingClient'
        with mock.patch(module) as client:
            if erp_error is not None:
                client.return_value.config_status.side_effect = erp_error
            else:
                client.return_value.config_status.return_value = erp_answer
            return self.client.get(self.url, {'company_id': self.company.pk})

    def test_the_disbursement_answer_reaches_the_client(self):
        response = self._get({
            'configured': True,
            'disbursement_ready': False,
            'disbursement_blockers': ['There is no account to pay from.'],
        })

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertIs(response.data['disbursement_ready'], False)
        self.assertEqual(
            response.data['disbursement_blockers'], ['There is no account to pay from.'],
        )

    def test_a_company_that_can_accrue_but_not_pay_is_reported_as_exactly_that(self):
        """The two answers are separate so this state can be expressed at all — approving
        the run stays available while paying it does not."""
        response = self._get({
            'configured': True, 'disbursement_ready': False,
            'disbursement_blockers': ['No default payroll bank account.'],
        })

        self.assertIs(response.data['configured'], True)
        self.assertIs(response.data['disbursement_ready'], False)

    def test_an_erp_outage_does_not_report_the_company_as_unpayable(self):
        """The gate reads `disbursement_ready === false`. This must not be that."""
        from service_payroll.utils._utils_erp_accounting.utils_erp_accounting_client import (
            ERPAccountingError,
        )

        response = self._get(erp_error=ERPAccountingError('ERP is unreachable'))

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertNotEqual(response.data.get('disbursement_ready'), False)
        self.assertIn('error', response.data)

    def test_an_older_erp_that_omits_the_field_does_not_close_the_gate(self):
        """Answers from before the accrual/disbursement split carry no such key, and an
        absent answer is not a negative one."""
        response = self._get({'configured': True, 'missing': []})

        self.assertNotEqual(response.data.get('disbursement_ready'), False)

    def test_the_company_is_required(self):
        response = self.client.get(self.url)

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)


# =============================================================================
# Keeping HRM's idea of a voucher's status in step with ERP's
# =============================================================================

class ErpStatusMappingTests(TestCase):
    """
    Translating ERP's ``JournalEntry.STATUS`` vocabulary into ours.

    ERP distinguishes stages of getting a voucher *ready* — DRAFT, RESUBMITTED,
    SUBMITTED — that mean one thing here: raised, but in nobody's balance. The bug
    these pin is that the mapping used to be a membership test against HRM's own
    choices, so DRAFT (the ``JournalEntry`` default) matched nothing and fell through
    to POSTED: the one reading that is both wrong and reassuring.
    """

    def test_erps_pre_posting_states_all_mean_awaiting_posting(self):
        for raw in ('DRAFT', 'RESUBMITTED', 'SUBMITTED', 'draft'):
            self.assertEqual(map_erp_status(raw),
                             ERPVoucherReference.STATUS_SUBMITTED, raw)

    def test_posted_and_reversed_carry_across_unchanged(self):
        self.assertEqual(map_erp_status('POSTED'), ERPVoucherReference.STATUS_POSTED)
        self.assertEqual(map_erp_status('REVERSED'), ERPVoucherReference.STATUS_REVERSED)

    def test_archived_is_our_cancelled(self):
        """Withdrawn before it ever posted — no mirror voucher, no GL effect."""
        self.assertEqual(map_erp_status('ARCHIVED'),
                         ERPVoucherReference.STATUS_CANCELLED)

    def test_an_unknown_status_understates_rather_than_claims_a_posting(self):
        """Both answers are guesses; only one of them invents a GL movement."""
        self.assertEqual(map_erp_status('SOMETHING_NEW'),
                         ERPVoucherReference.STATUS_SUBMITTED)

    def test_a_draft_voucher_is_no_longer_recorded_as_posted(self):
        reference = record_posted(
            source_type=ERPVoucherReference.SOURCE_PAYROLL_ACCRUAL,
            source_id='9001',
            response={'status': 'DRAFT', 'voucher_no': 'JV-2027-000013',
                      'journal_entry_id': 'c0ffee00-0000-4000-8000-000000000001',
                      'amount': '11743000.00'},
        )
        self.assertEqual(reference.status, ERPVoucherReference.STATUS_SUBMITTED)

    def test_an_erp_too_old_to_send_a_status_is_still_treated_as_posted(self):
        """Back-compat: a missing status is not the same as an unrecognised one."""
        reference = record_posted(
            source_type=ERPVoucherReference.SOURCE_PAYROLL_ACCRUAL,
            source_id='9002', response={'voucher_no': 'JV-1'},
        )
        self.assertEqual(reference.status, ERPVoucherReference.STATUS_POSTED)


class VoucherStatusRefreshTests(TestCase):
    """
    Re-reading a voucher's status from ERP on the run page's read path.

    A payroll voucher is raised SUBMITTED and posted by a finance user later, in ERP,
    with nothing sent back. HRM therefore went on reporting "awaiting posting" for
    vouchers that had been in the ledger for weeks, and reloading could not help —
    the stale value was in HRM's own table.
    """

    RUN_ID = 7777
    JE_ID = 'c0ffee00-0000-4000-8000-00000000000a'

    def setUp(self):
        self.company = Company.objects.create(
            name='Voucher Refresh Ltd', short_name='VRL', company_type='LLC',
            email='vr@test.com', status='ACTIVE')
        self.reference = ERPVoucherReference.objects.create(
            source_type=ERPVoucherReference.SOURCE_PAYROLL_ACCRUAL,
            source_id=str(self.RUN_ID), company=self.company,
            journal_entry_id=self.JE_ID, voucher_no='',
            status=ERPVoucherReference.STATUS_SUBMITTED,
            amount=Decimal('11743000.00'))

    def _erp(self, payload=None, side_effect=None):
        patcher = mock.patch(
            'service_payroll.utils._utils_erp_accounting.utils_voucher_reference'
            '.ERPAccountingClient')
        client = patcher.start()
        self.addCleanup(patcher.stop)
        if side_effect is not None:
            client.return_value.voucher_status.side_effect = side_effect
        else:
            client.return_value.voucher_status.return_value = payload
        return client

    def test_a_voucher_posted_in_erp_stops_being_awaiting_posting(self):
        self._erp({'vouchers': [{'journal_entry_id': self.JE_ID,
                                 'status': 'POSTED',
                                 'voucher_no': 'JV-2027-000013'}]})

        self.assertEqual(refresh_payroll_run_statuses(self.RUN_ID,
                                                      company=self.company), 1)

        self.reference.refresh_from_db()
        self.assertEqual(self.reference.status, ERPVoucherReference.STATUS_POSTED)
        # The number arrives with the posting, so it is often blank until now.
        self.assertEqual(self.reference.voucher_no, 'JV-2027-000013')

        summary = vouchers_for_payroll_run(self.RUN_ID)
        self.assertEqual(summary['awaiting_posting_count'], 0)
        self.assertEqual(summary['total_awaiting_posting'], '0.00')
        self.assertEqual(summary['total_posted'], '11743000.00')

    def test_a_voucher_still_awaiting_posting_is_reported_as_such(self):
        self._erp({'vouchers': [{'journal_entry_id': self.JE_ID,
                                 'status': 'SUBMITTED', 'voucher_no': ''}]})
        refresh_payroll_run_statuses(self.RUN_ID, company=self.company)

        summary = vouchers_for_payroll_run(self.RUN_ID)
        self.assertEqual(summary['awaiting_posting_count'], 1)
        self.assertEqual(summary['total_awaiting_posting'], '11743000.00')

    def test_a_reversal_made_in_erp_propagates_back(self):
        self._erp({'vouchers': [{'journal_entry_id': self.JE_ID,
                                 'status': 'REVERSED', 'voucher_no': 'JV-1'}]})
        refresh_payroll_run_statuses(self.RUN_ID, company=self.company)

        self.reference.refresh_from_db()
        self.assertEqual(self.reference.status, ERPVoucherReference.STATUS_REVERSED)

    def test_an_unreachable_erp_leaves_every_status_as_it_was(self):
        """A stale status is worth having; a 500 on the run page is not."""
        self._erp(side_effect=Exception('breaker open'))

        self.assertEqual(refresh_payroll_run_statuses(self.RUN_ID,
                                                      company=self.company), 0)
        self.reference.refresh_from_db()
        self.assertEqual(self.reference.status, ERPVoucherReference.STATUS_SUBMITTED)

    def test_a_voucher_erp_no_longer_has_is_left_alone(self):
        """A row that vanished is a discrepancy for a person, not one to overwrite."""
        self._erp({'vouchers': []})

        self.assertEqual(refresh_payroll_run_statuses(self.RUN_ID,
                                                      company=self.company), 0)
        self.reference.refresh_from_db()
        self.assertEqual(self.reference.status, ERPVoucherReference.STATUS_SUBMITTED)

    def test_settled_vouchers_are_never_asked_about(self):
        """REVERSED, CANCELLED and FAILED are finished — asking costs a call for nothing."""
        for status_value in (ERPVoucherReference.STATUS_REVERSED,
                             ERPVoucherReference.STATUS_CANCELLED,
                             ERPVoucherReference.STATUS_FAILED):
            with self.subTest(status=status_value):
                ERPVoucherReference.objects.filter(pk=self.reference.pk).update(
                    status=status_value)
                client = self._erp({'vouchers': []})

                refresh_payroll_run_statuses(self.RUN_ID, company=self.company)
                client.return_value.voucher_status.assert_not_called()

    def test_a_reference_with_no_journal_entry_id_is_skipped(self):
        ERPVoucherReference.objects.filter(pk=self.reference.pk).update(
            journal_entry_id='')
        client = self._erp({'vouchers': []})

        refresh_payroll_run_statuses(self.RUN_ID, company=self.company)
        client.return_value.voucher_status.assert_not_called()
