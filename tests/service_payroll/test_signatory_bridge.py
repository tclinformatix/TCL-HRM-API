"""
The HRM half of the ERP signatory bridge: what happens when ERP reports a decision.

Every case pins a way the two services could disagree about money. The handlers used to
guard one exact status, so a decision arriving late — for a run already PAID, a loan already
DISBURSED — re-ran approval or relabelled the record without undoing anything. ERP's copy of
each record's status was never updated after submission, so ERP could not refuse those
decisions itself. And nothing retried or reconciled a callback HRM missed.

Handlers are fetched from the registry rather than imported, which also pins that
``apps.ready`` registered them.
"""

import uuid
from datetime import date
from io import StringIO
from unittest import mock

import requests
from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import TestCase
from django.utils import timezone

from business_company.models import Company
from service_payroll.models import ERPVoucherReference, PayrollPaymentCollection
from signatory_bridge.client import ERPSignatoryClient, ERPSignatoryError
from signatory_bridge.registry import get_task_handler
from sync_provider.models import SyncOutbox
from tests.service_payroll import test_payroll_calculation as engine

LOAN_MODULE = 'service_payroll.utils._utils_loan.utils_loan_signatory_handler'
ADVANCE_MODULE = 'service_payroll.utils.utils_salary_advance.utils_salary_advance_signatory_handler'
PAYROLL_MODULE = 'service_payroll.utils.utils_payroll.utils_payroll_signatory_handler'
COLLECTION_MODULE = (
    'service_payroll.utils.utils_payroll_payment_collection'
    '.utils_payroll_payment_collection_signatory_handler'
)


def _hrm_task_rows():
    return SyncOutbox.objects.filter(entity_type='hrm_task')


class LoanHandlerTests(engine.PayrollEngineTestCase):

    def setUp(self):
        super().setUp()
        self.handler = get_task_handler('employee_loan')
        patcher = mock.patch(f'{LOAN_MODULE}.notification_service')
        self.notifications = patcher.start()
        self.addCleanup(patcher.stop)

    def _actor(self):
        return {'actor': self.employee_b.employee_id}

    def test_approving_a_pending_loan_records_the_approver(self):
        loan = self._loan(self.employee_a, status='PENDING')

        self.handler.on_approved(loan.pk, self._actor())

        loan.refresh_from_db()
        self.assertEqual(loan.status, 'APPROVED')
        self.assertEqual(loan.approved_by, self.employee_b)
        self.assertIsNotNone(loan.approved_at)

    def test_an_actor_hrm_does_not_know_still_approves(self):
        """`.get()` raised here after the status was already written."""
        loan = self._loan(self.employee_a, status='PENDING')

        self.handler.on_approved(loan.pk, {'actor': 'ERP-ONLY-USER'})

        loan.refresh_from_db()
        self.assertEqual(loan.status, 'APPROVED')
        self.assertIsNone(loan.approved_by)

    def test_a_late_approval_does_not_regress_a_disbursed_loan(self):
        loan = self._loan(self.employee_a, status='DISBURSED')

        self.handler.on_approved(loan.pk, self._actor())

        loan.refresh_from_db()
        self.assertEqual(loan.status, 'DISBURSED')

    def test_a_late_rejection_does_not_touch_a_loan_being_recovered(self):
        for status in ('DISBURSED', 'ACTIVE', 'COMPLETED'):
            loan = self._loan(self.employee_a, status=status)

            self.handler.on_rejected(loan.pk, self._actor())

            loan.refresh_from_db()
            self.assertEqual(loan.status, status)

    def test_rejecting_an_approved_loan_clears_the_approval(self):
        loan = self._loan(self.employee_a, status='PENDING')
        self.handler.on_approved(loan.pk, self._actor())

        self.handler.on_rejected(loan.pk, self._actor())

        loan.refresh_from_db()
        self.assertEqual(loan.status, 'REJECTED')
        self.assertIsNone(loan.approved_at)
        self.assertIsNone(loan.approved_by)

    def test_a_repeated_approval_changes_nothing(self):
        loan = self._loan(self.employee_a, status='PENDING')
        self.handler.on_approved(loan.pk, self._actor())
        loan.refresh_from_db()
        first_approved_at = loan.approved_at

        self.handler.on_approved(loan.pk, {'actor': self.employee_a.employee_id})

        loan.refresh_from_db()
        self.assertEqual(loan.approved_at, first_approved_at)
        self.assertEqual(loan.approved_by, self.employee_b)

    def test_a_failing_notification_does_not_fail_the_decision(self):
        """A 500 back to ERP here would record a failed delivery for an applied decision."""
        self.notifications.create_notification.side_effect = RuntimeError('push service down')
        loan = self._loan(self.employee_a, status='PENDING')

        self.handler.on_approved(loan.pk, self._actor())

        loan.refresh_from_db()
        self.assertEqual(loan.status, 'APPROVED')


class SalaryAdvanceHandlerTests(engine.PayrollEngineTestCase):

    def setUp(self):
        super().setUp()
        self.handler = get_task_handler('salary_advance')
        patcher = mock.patch(f'{ADVANCE_MODULE}.notification_service')
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_approving_a_pending_advance(self):
        advance = self._advance(self.employee_a, status='PENDING')

        self.handler.on_approved(advance.pk, {'actor': self.employee_b.employee_id})

        advance.refresh_from_db()
        self.assertEqual(advance.status, 'APPROVED')

    def test_decisions_do_not_touch_an_advance_already_paid_out(self):
        for status in ('DISBURSED', 'PAID', 'RECOVERED'):
            advance = self._advance(self.employee_a, status=status)

            self.handler.on_approved(advance.pk, {'actor': self.employee_b.employee_id})
            self.handler.on_rejected(advance.pk, {'actor': self.employee_b.employee_id})

            advance.refresh_from_db()
            self.assertEqual(advance.status, status)


class PayrollRunHandlerTests(engine.PayrollEngineTestCase):

    def setUp(self):
        super().setUp()
        self.handler = get_task_handler('payroll_run')
        patchers = [
            mock.patch(f'{PAYROLL_MODULE}.notification_service'),
            mock.patch(f'{PAYROLL_MODULE}.Permission'),
            mock.patch(f'{PAYROLL_MODULE}.ManagePermission'),
            mock.patch(f'{PAYROLL_MODULE}.post_payroll_accrual'),
        ]
        for patcher in patchers:
            patcher.start()
            self.addCleanup(patcher.stop)
        approval = mock.patch(f'{PAYROLL_MODULE}.PayrollApprovalUtil')
        self.approval_util = approval.start()
        self.addCleanup(approval.stop)

    def _run(self, status):
        run = self._payroll_run(self.period_jan, [self.location_a], [self.employee_a])
        run.status = status
        run.save(update_fields=['status'])
        return run

    def _financial_updates(self):
        return self.approval_util.return_value._process_financial_updates

    def test_approving_a_finalized_run_runs_the_financial_updates_once(self):
        run = self._run('FINALIZED')

        self.handler.on_approved(run.pk, {'actor': self.employee_b.employee_id})
        self.handler.on_approved(run.pk, {'actor': self.employee_b.employee_id})

        run.refresh_from_db()
        self.assertEqual(run.status, 'APPROVED')
        self.assertEqual(self._financial_updates().call_count, 1)

    def test_an_approval_for_a_paid_run_is_refused(self):
        """Run 313: PAID in HRM with its ERP chain still open."""
        run = self._run('PAID')

        with self.assertLogs('signatory_bridge.registry', level='ERROR'):
            self.handler.on_approved(run.pk, {'actor': self.employee_b.employee_id})

        run.refresh_from_db()
        self.assertEqual(run.status, 'PAID')
        self._financial_updates().assert_not_called()

    def test_a_rejection_for_a_paid_run_is_refused(self):
        run = self._run('PAID')

        with mock.patch(
            'service_payroll.utils.utils_payroll.utils_payroll_reversal_workflow'
            '.PayrollReversalUtils.reverse_run',
        ) as reverse_run, self.assertLogs('signatory_bridge.registry', level='ERROR'):
            self.handler.on_rejected(run.pk, {})

        run.refresh_from_db()
        self.assertEqual(run.status, 'PAID')
        reverse_run.assert_not_called()


class PaymentCollectionHandlerTests(engine.PayrollEngineTestCase):

    def setUp(self):
        super().setUp()
        self.handler = get_task_handler('payroll_payment_collection')
        patcher = mock.patch(f'{COLLECTION_MODULE}.notification_service')
        self.notifications = patcher.start()
        self.addCleanup(patcher.stop)
        self.run = self._payroll_run(self.period_jan, [self.location_a], [self.employee_a])

    def _collection(self, status):
        return PayrollPaymentCollection.objects.create(
            payroll_run=self.run, employee=self.employee_a, status=status,
            created_by=self.employee_b,
        )

    def test_approval_notifications_link_somewhere(self):
        """Every link this handler generated was an empty string."""
        collection = self._collection('PENDING')

        self.handler.on_approved(collection.pk, {'actor': self.employee_b.employee_id})

        collection.refresh_from_db()
        self.assertEqual(collection.status, 'APPROVED')
        paths = [call.args[0] for call in self.notifications.generate_link.call_args_list]
        self.assertIn(
            f'salary/my-early-payouts/{collection.pk}?company={self.company.pk}', paths,
        )
        self.assertIn(
            f'salary/employee-early-payouts/{collection.pk}?company={self.company.pk}', paths,
        )
        self.assertNotIn('', paths)

    def test_decisions_do_not_touch_a_paid_collection(self):
        collection = self._collection('PAID')

        self.handler.on_approved(collection.pk, {'actor': self.employee_b.employee_id})
        self.handler.on_rejected(collection.pk, {'actor': self.employee_b.employee_id})

        collection.refresh_from_db()
        self.assertEqual(collection.status, 'PAID')


class StatusSyncTests(engine.PayrollEngineTestCase):
    """HRM tells ERP when a record closes, so ERP's own guard can refuse late decisions."""

    def test_disbursing_a_loan_pushes_its_status_to_erp(self):
        loan = self._loan(self.employee_a, status='APPROVED')

        loan.status = 'DISBURSED'
        loan.save()

        row = _hrm_task_rows().get()
        self.assertEqual(row.entity_id, f'employee_loan:{loan.pk}')
        self.assertEqual(row.payload['status'], 'disbursed')
        self.assertTrue(row.payload['status_only'])
        self.assertEqual(row.payload['company_id'], str(self.company.pk))

    def test_statuses_erp_writes_itself_are_not_pushed(self):
        loan = self._loan(self.employee_a, status='PENDING')

        loan.status = 'APPROVED'
        loan.save(update_fields=['status'])

        self.assertFalse(_hrm_task_rows().exists())

    def test_creating_a_record_pushes_nothing(self):
        self._loan(self.employee_a, status='DISBURSED')

        self.assertFalse(_hrm_task_rows().exists())

    def test_a_save_that_does_not_write_the_status_pushes_nothing(self):
        loan = self._loan(self.employee_a, status='DISBURSED')

        loan.remaining_balance = loan.remaining_balance - 1
        loan.save(update_fields=['remaining_balance'])

        self.assertFalse(_hrm_task_rows().exists())

    def test_reopening_a_closed_record_is_pushed(self):
        """A reversed disbursement must become approvable/rejectable in ERP again."""
        loan = self._loan(self.employee_a, status='DISBURSED')

        loan.status = 'APPROVED'
        loan.save()

        self.assertEqual(_hrm_task_rows().get().payload['status'], 'approved')

    def test_paying_a_run_pushes_paid(self):
        run = self._payroll_run(self.period_jan, [self.location_a], [self.employee_a])
        run.status = 'APPROVED'
        run.save()

        run.status = 'PAID'
        run.save()

        row = _hrm_task_rows().get()
        self.assertEqual(row.entity_id, f'payroll_run:{run.pk}')
        self.assertEqual(row.payload['status'], 'paid')

    def test_backfill_command_queues_only_with_apply(self):
        loan = self._loan(self.employee_a, status='COMPLETED')
        self._loan(self.employee_b, status='PENDING')

        call_command('push_signatory_statuses', '--task-type', 'employee_loan', stdout=StringIO())
        self.assertFalse(_hrm_task_rows().exists())

        call_command('push_signatory_statuses', '--task-type', 'employee_loan', '--apply',
                     stdout=StringIO())
        row = _hrm_task_rows().get()
        self.assertEqual(row.entity_id, f'employee_loan:{loan.pk}')
        self.assertEqual(row.payload['status'], 'completed')

    def _investment(self, declaration_status):
        from employee.models import EmployeeInvestments
        return EmployeeInvestments.objects.create(
            employee=self.employee_a, fiscal_year='2026-2027', investment_type='Bonds',
            investment_amount=1000, investment_date=date(2026, 7, 1),
            declaration_status=declaration_status,
        )

    def test_cancelling_a_pending_investment_pushes_cancelled(self):
        """Investment keeps its status in ``declaration_status``, not ``status``."""
        investment = self._investment('Pending')

        investment.declaration_status = 'Cancelled'
        investment.save(update_fields=['declaration_status'])

        row = _hrm_task_rows().get()
        self.assertEqual(row.entity_id, f'employee_investment:{investment.pk}')
        self.assertEqual(row.payload['status'], 'cancelled')

    def test_backfill_command_reads_a_custom_status_field(self):
        investment = self._investment('Cancelled')
        self._investment('Pending')

        call_command('push_signatory_statuses', '--task-type', 'employee_investment', '--apply',
                     stdout=StringIO())

        row = _hrm_task_rows().get()
        self.assertEqual(row.entity_id, f'employee_investment:{investment.pk}')
        self.assertEqual(row.payload['status'], 'cancelled')


class ReconcileSignatoryStatesTests(engine.PayrollEngineTestCase):
    """Catching up on a decision ERP made while HRM was not listening."""

    COMMAND_MODULE = 'service_payroll.management.commands.reconcile_signatory_states'

    def setUp(self):
        super().setUp()
        patcher = mock.patch(f'{LOAN_MODULE}.notification_service')
        patcher.start()
        self.addCleanup(patcher.stop)

    def _erp_says(self, response):
        patcher = mock.patch(f'{self.COMMAND_MODULE}.ERPSignatoryClient')
        client = patcher.start()
        self.addCleanup(patcher.stop)
        client.return_value.get_signatory_details.return_value = response

    def _reconcile(self, *args):
        call_command('reconcile_signatory_states', '--task-type', 'employee_loan', *args,
                     stdout=StringIO(), stderr=StringIO())

    def test_a_missed_approval_is_applied_only_with_apply(self):
        loan = self._loan(self.employee_a, status='PENDING')
        self._erp_says({'success': True, 'overall_status': 'Approved',
                        'final_actor': self.employee_b.employee_id})

        self._reconcile()
        loan.refresh_from_db()
        self.assertEqual(loan.status, 'PENDING')

        self._reconcile('--apply')
        loan.refresh_from_db()
        self.assertEqual(loan.status, 'APPROVED')
        self.assertEqual(loan.approved_by, self.employee_b)

    def test_a_chain_still_pending_changes_nothing(self):
        loan = self._loan(self.employee_a, status='PENDING')
        self._erp_says({'success': True, 'overall_status': 'Pending', 'final_actor': None})

        self._reconcile('--apply')

        loan.refresh_from_db()
        self.assertEqual(loan.status, 'PENDING')

    def test_an_erp_without_overall_status_is_reported_not_guessed(self):
        self._loan(self.employee_a, status='PENDING')
        self._erp_says({'success': True, 'data': {}})

        with self.assertRaises(CommandError):
            self._reconcile('--apply')


class DrainSyncOutboxCommandTests(TestCase):
    """Delivering the outbox without a Celery worker."""

    def _row(self, **kwargs):
        defaults = dict(entity_type='hrm_task', entity_id='employee_loan:1', action='updated',
                        payload={'status': 'paid'}, max_attempts=3)
        defaults.update(kwargs)
        return SyncOutbox.objects.create(**defaults)

    @mock.patch('sync_provider.tasks.deliver_envelope', return_value=(True, 202, None))
    def test_delivers_due_rows_and_leaves_the_rest(self, deliver):
        due = self._row()
        not_due = self._row(next_retry_at=timezone.now() + timezone.timedelta(hours=1))
        failed = self._row(status=SyncOutbox.STATUS_FAILED, attempts=3)

        call_command('drain_sync_outbox', stdout=StringIO(), stderr=StringIO())

        for row in (due, not_due, failed):
            row.refresh_from_db()
        self.assertEqual(due.status, SyncOutbox.STATUS_DELIVERED)
        self.assertEqual(not_due.status, SyncOutbox.STATUS_PENDING)
        self.assertEqual(failed.status, SyncOutbox.STATUS_FAILED)
        self.assertEqual(deliver.call_count, 1)

    @mock.patch('sync_provider.tasks.deliver_envelope', return_value=(False, 503, 'ERP down'))
    def test_a_failed_attempt_is_recorded_like_the_task_would(self, _deliver):
        row = self._row()

        call_command('drain_sync_outbox', stdout=StringIO(), stderr=StringIO())

        row.refresh_from_db()
        self.assertEqual(row.status, SyncOutbox.STATUS_PENDING)
        self.assertEqual(row.attempts, 1)
        self.assertEqual(row.last_error, 'ERP down')
        self.assertIsNotNone(row.next_retry_at)

    @mock.patch('sync_provider.tasks.deliver_envelope')
    def test_dry_run_delivers_nothing(self, deliver):
        row = self._row()

        call_command('drain_sync_outbox', '--dry-run', stdout=StringIO())

        row.refresh_from_db()
        self.assertEqual(row.status, SyncOutbox.STATUS_PENDING)
        deliver.assert_not_called()


class RefreshLiveReferencesTests(TestCase):
    """Loan and advance disbursement vouchers were never re-read after posting."""

    MODULE = 'service_payroll.utils._utils_erp_accounting.utils_voucher_reference'

    def _company(self, short_name):
        return Company.objects.create(
            name=f'{short_name} Co', short_name=short_name, company_type='LLC',
            email=f'{short_name.lower()}@test.com', status='ACTIVE',
        )

    def _reference(self, company, source_type, status):
        return ERPVoucherReference.objects.create(
            source_type=source_type, source_id=str(uuid.uuid4())[:8], company=company,
            journal_entry_id=str(uuid.uuid4()), status=status,
        )

    def test_refreshes_every_live_voucher_grouped_by_company(self):
        first, second = self._company('RLA'), self._company('RLB')
        loan = self._reference(first, ERPVoucherReference.SOURCE_EMP_LOAN_DISB,
                               ERPVoucherReference.STATUS_SUBMITTED)
        advance = self._reference(second, ERPVoucherReference.SOURCE_EMP_ADV_DISB,
                                  ERPVoucherReference.STATUS_SUBMITTED)
        self._reference(first, ERPVoucherReference.SOURCE_EMP_LOAN_DISB,
                        ERPVoucherReference.STATUS_REVERSED)

        from service_payroll.utils._utils_erp_accounting.utils_voucher_reference import (
            refresh_live_references,
        )
        with mock.patch(f'{self.MODULE}.refresh_statuses', return_value=1) as refresh:
            changed = refresh_live_references()

        self.assertEqual(changed, 2)
        refreshed = {call.kwargs['company']: [ref.pk for ref in call.args[0]]
                     for call in refresh.call_args_list}
        self.assertEqual(refreshed, {first.pk: [loan.pk], second.pk: [advance.pk]})


class OfflineERPRunnerTests(TestCase):
    """The suite must not depend on whether an ERP server happens to be running."""

    def test_the_signatory_client_cannot_reach_a_live_erp(self):
        with self.assertRaises(ERPSignatoryError):
            ERPSignatoryClient().get_signatory_details('payroll_run', 1)

    def test_deleting_a_bridged_record_still_works(self):
        """ERP's answer for a record with no approval chain, so delete guards pass."""
        self.assertEqual(
            ERPSignatoryClient().delete_approvals('employee_loan', 1),
            {'success': True, 'message': 'Nothing to delete.'},
        )

    def test_outbox_delivery_cannot_reach_a_live_erp(self):
        from sync_provider import delivery
        with self.assertRaises(requests.exceptions.ConnectionError):
            delivery.requests.post('http://127.0.0.1:4000/')
