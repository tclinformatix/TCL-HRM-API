"""
Keeping HRM's payroll and ERP's ledger in step:

- instance pairing (an HRM database posts into one ERP database only),
- voucher reconciliation with HRM as the source of truth,
- zero-net records settled as paid by deduction,
- the run-scoped cost-centre check that blocks finalizing.
"""

from datetime import date
from decimal import Decimal
from unittest import mock

from django.core.exceptions import ValidationError
from django.test import TestCase

from service_payroll.models import (
    ERPVoucherReference, PayrollRecord, PayrollRecordHold, PayrollRecordPayment,
)
from service_payroll.utils._utils_erp_accounting import utils_erp_accounting_client as client_module
from service_payroll.utils._utils_erp_accounting import utils_voucher_reconcile as reconcile
from service_payroll.utils._utils_erp_accounting.utils_erp_accounting_client import (
    ERPAccountingClient, ERPAccountingError,
)
from service_payroll.utils._utils_erp_accounting.utils_payroll_accounting import (
    check_run_cost_center_coverage,
)
from service_payroll.utils._utils_erp_accounting.utils_payroll_reversal import (
    reverse_payroll_run_vouchers,
)
from service_payroll.utils._utils_erp_accounting.utils_voucher_reference import refresh_statuses
from service_payroll.utils.utils_payroll.utils_payroll_disbursement import PayrollDisbursementUtils
from sync_provider import instance_pairing
from sync_provider.models import IntegrationIdentity

from .test_payroll_calculation import PayrollEngineTestCase


class InstancePairingTests(TestCase):

    def test_first_peer_pairs_and_any_other_is_refused(self):
        self.assertIsNone(instance_pairing.check_peer(None))
        self.assertFalse(instance_pairing.is_paired())
        instance_pairing.check_peer('erp-1')
        instance_pairing.check_peer('erp-1')
        self.assertEqual(IntegrationIdentity.current().paired_peer_id, 'erp-1')
        with self.assertRaises(instance_pairing.InstanceMismatch):
            instance_pairing.check_peer('erp-2')
        self.assertEqual(instance_pairing.reset_pairing(), 'erp-1')
        instance_pairing.check_peer('erp-2')
        self.assertEqual(IntegrationIdentity.current().paired_peer_id, 'erp-2')

    def _response(self, peer):
        response = mock.Mock(ok=True, status_code=200, headers={instance_pairing.HEADER: peer})
        response.json.return_value = {'success': True}
        return response

    def test_the_client_sends_its_id_and_refuses_an_unpaired_erp(self):
        with mock.patch.object(client_module.requests, 'get', return_value=self._response('erp-1')) as get:
            ERPAccountingClient().run_vouchers(1, 2)
        sent = get.call_args.kwargs['headers'][instance_pairing.HEADER]
        self.assertEqual(sent, str(IntegrationIdentity.current().instance_id))
        with mock.patch.object(client_module.requests, 'get', return_value=self._response('erp-OTHER')):
            with self.assertRaises(ERPAccountingError) as raised:
                ERPAccountingClient().run_vouchers(1, 2)
        self.assertTrue(raised.exception.is_instance_mismatch)


class ErpIntegrityTestCase(PayrollEngineTestCase):

    def setUp(self):
        super().setUp()
        self.run = self._payroll_run(self.period_jan, [self.location_a, self.location_b],
                                     [self.employee_a, self.employee_b], 'January')
        self.record_a = self._calculate(self.run, self.employee_a)
        self.record_b = self._calculate(self.run, self.employee_b)
        self.run.status = 'APPROVED'
        self.run.save(update_fields=['status'])

    def _zero(self, record):
        PayrollRecord.objects.filter(pk=record.pk).update(net_salary=0)
        record.refresh_from_db()

    def _reference(self, source_type, source_id, journal_entry_id, **extra):
        return ERPVoucherReference.objects.create(
            source_type=source_type, source_id=str(source_id), company=self.company,
            journal_entry_id=journal_entry_id, voucher_no=extra.pop('voucher_no', 'V'),
            status=extra.pop('status', ERPVoucherReference.STATUS_SUBMITTED), **extra)

    def _pay(self, record, batch_seq, amount, method='CASH'):
        return PayrollRecordPayment.objects.create(
            payroll_run=self.run, employee=record.employee, payroll_record=record,
            amount=Decimal(amount), payment_date=date(2025, 2, 5), payment_method=method,
            batch_seq=batch_seq)


class ZeroNetSettlementTests(ErpIntegrityTestCase):

    def test_zero_net_records_are_settled_and_the_run_turns_paid(self):
        self._zero(self.record_a)
        settled = PayrollDisbursementUtils.settle_zero_net_records(self.run)
        self.assertEqual(settled, [self.employee_a.employee_id])
        self.record_a.refresh_from_db()
        self.assertTrue(self.record_a.is_paid)
        self.assertEqual(self.record_a.payment_method, PayrollRecordPayment.METHOD_SETTLED)
        payment = PayrollRecordPayment.objects.get(payroll_record=self.record_a)
        self.assertEqual((payment.amount, payment.is_final), (Decimal('0'), True))
        self.run.refresh_from_db()
        self.assertEqual(self.run.status, 'APPROVED')  # B still owes cash

        PayrollRecord.objects.filter(pk=self.record_b.pk).update(is_paid=True)
        self.assertEqual(PayrollDisbursementUtils.refresh_run_paid_status(self.run), 'PAID')

    def test_held_and_unapproved_records_are_left_alone(self):
        self._zero(self.record_a)
        PayrollRecordHold.objects.create(
            payroll_run=self.run, employee=self.employee_a, payroll_record=self.record_a,
            category=PayrollRecordHold.CATEGORY_CHOICES[0][0], reason='Check first')
        self.assertEqual(PayrollDisbursementUtils.settle_zero_net_records(self.run), [])
        self.run.status = 'CALCULATED'
        self.run.save(update_fields=['status'])
        self.assertEqual(PayrollDisbursementUtils.settle_zero_net_records(self.run), [])

    def test_dry_run_writes_nothing(self):
        self._zero(self.record_a)
        self.assertEqual(PayrollDisbursementUtils.settle_zero_net_records(self.run, dry_run=True),
                         [self.employee_a.employee_id])
        self.assertFalse(PayrollRecord.objects.get(pk=self.record_a.pk).is_paid)

    def test_the_accrual_task_settles_after_posting(self):
        from service_payroll.tasks import post_payroll_accrual
        self._zero(self.record_a)
        response = {'voucher_no': 'PAY-1', 'journal_entry_id': 'je-1', 'status': 'SUBMITTED',
                    'amount': '1', 'voucher_date': '2025-01-31'}
        with mock.patch.object(ERPAccountingClient, 'post_accrual', return_value=response), \
                mock.patch('service_payroll.utils._utils_erp_accounting.utils_payroll_accounting.build_accrual_payload',
                           return_value={}):
            post_payroll_accrual(self.run.pk)
        self.record_a.refresh_from_db()
        self.assertTrue(self.record_a.is_paid)
        self.assertEqual(self.record_a.payment_date, date(2025, 1, 31))


class CostCenterCoverageTests(ErpIntegrityTestCase):

    def test_unassigned_employees_block_and_are_named(self):
        answer = {'checked': 2, 'unassigned_employee_count': 1, 'unassigned_employees': [
            {'employee_id': 'EMP-B', 'employee_name': 'Leaver', 'working_location_name': 'Site B',
             'reason': 'NO_COST_CENTER', 'reason_label': 'No cost centre'}]}
        with mock.patch.object(ERPAccountingClient, 'cost_center_coverage', return_value=answer) as call:
            with self.assertRaises(ValidationError) as raised:
                check_run_cost_center_coverage(self.run)
        self.assertIn('EMP-B Leaver @ Site B', str(raised.exception))
        rows = call.call_args.args[1]
        self.assertEqual({r['employee_id'] for r in rows}, {'EMP-A', 'EMP-B'})
        self.assertEqual({r['payroll_location_id'] for r in rows},
                         {str(self.location_a.pk), str(self.location_b.pk)})

    def test_covered_passes_and_unreachable_refuses(self):
        with mock.patch.object(ERPAccountingClient, 'cost_center_coverage',
                               return_value={'unassigned_employees': []}):
            check_run_cost_center_coverage(self.run)
        with mock.patch.object(ERPAccountingClient, 'cost_center_coverage',
                               side_effect=ERPAccountingError('down')):
            with self.assertRaises(ValidationError):
                check_run_cost_center_coverage(self.run)


class VoucherReconcileTests(ErpIntegrityTestCase):

    def _erp(self, *vouchers):
        return {'success': True, 'vouchers': list(vouchers)}

    def _voucher(self, je, source_type, status='SUBMITTED', batch='', amount='100', no=None,
                 released=False):
        return {'journal_entry_id': je, 'voucher_no': no or je.upper(), 'status': status,
                'source_type': source_type, 'batch_seq': batch, 'amount': amount,
                'reclass_key': '', 'key_released': released}

    def _diff(self, *vouchers):
        with mock.patch.object(ERPAccountingClient, 'run_vouchers', return_value=self._erp(*vouchers)):
            return reconcile.diff_run(self.run)

    def test_a_run_in_step_is_clean(self):
        self._reference('PAYROLL_ACCRUAL', self.run.pk, 'acc', voucher_no='ACC')
        self._pay(self.record_a, 'b1', '100')
        self._reference('PAYROLL_DISB', f'{self.run.pk}:b1', 'd1', voucher_no='D1')
        diff = self._diff(self._voucher('acc', 'PAYROLL_ACCRUAL'),
                          self._voucher('d1', 'PAYROLL_DISB', batch='b1'))
        self.assertTrue(diff.clean, [f.row() for f in diff.findings])

    def test_every_kind_of_drift_is_classified(self):
        # HRM: accrual ref (renumbered in ERP), a phantom batch ref, a paid batch with no voucher.
        self._reference('PAYROLL_ACCRUAL', self.run.pk, 'acc', voucher_no='OLD-NO')
        self._pay(self.record_a, 'phantom', '100')
        self._reference('PAYROLL_DISB', f'{self.run.pk}:phantom', 'nowhere')
        self._pay(self.record_b, 'unposted', '50')
        self._pay(self.record_b, 'adopt', '25')
        diff = self._diff(
            self._voucher('acc', 'PAYROLL_ACCRUAL', no='NEW-NO'),
            self._voucher('alien', 'PAYROLL_DISB', batch='someone-else'),
            self._voucher('adoptme', 'PAYROLL_DISB', batch='adopt-cash'),
            self._voucher('gone', 'PAYROLL_DISB', status='ARCHIVED', batch='old'),
        )
        kinds = sorted((f.kind, f.batch_seq) for f in diff.findings)
        self.assertEqual(kinds, [
            ('ADOPTABLE', 'adopt-cash'),
            ('DISB_NEEDED', 'phantom'),
            ('DISB_NEEDED', 'unposted'),
            ('FOREIGN', 'someone-else'),
            ('MISSING', 'phantom'),
            ('STALE', ''),
        ])

    def test_a_run_never_linked_to_erp_is_left_alone(self):
        diff = self._diff()
        self.assertTrue(diff.never_linked)
        self.assertTrue(diff.clean)

    def test_no_accrual_standing_is_reported(self):
        diff = self._diff(self._voucher('acc', 'PAYROLL_ACCRUAL', status='REVERSED', released=True))
        self.assertEqual([f.kind for f in diff.findings], ['ACCRUAL_NEEDED'])

    def test_repair_reverses_foreign_then_fixes_references_then_posts(self):
        self._reference('PAYROLL_ACCRUAL', self.run.pk, 'acc', voucher_no='OLD-NO')
        self._pay(self.record_a, 'phantom', '100')
        phantom = self._reference('PAYROLL_DISB', f'{self.run.pk}:phantom', 'nowhere')
        erp = self._erp(self._voucher('acc', 'PAYROLL_ACCRUAL', no='NEW-NO'),
                        self._voucher('alien', 'PAYROLL_DISB', batch='someone-else'))
        calls = []
        client = mock.Mock()
        client.run_vouchers.return_value = erp
        client.reverse_voucher.side_effect = lambda **kw: calls.append(('reverse', kw['journal_entry_id'])) or {'outcome': 'CANCELLED'}
        client.post_disbursement.side_effect = lambda payload: calls.append(('post', payload['batch_seq'])) or {
            'voucher_no': 'CPV-9', 'journal_entry_id': 'new-je', 'status': 'SUBMITTED', 'amount': '100'}
        with mock.patch.object(reconcile, 'build_disbursement_payload_from_payments',
                               side_effect=lambda run, batch, by='': {'batch_seq': batch}):
            dry = reconcile.repair_run(self.run, dry_run=True, client=client)
            self.assertEqual(calls, [])
            self.assertTrue(all(f.outcome == 'would fix' for f in dry.findings))
            reconcile.repair_run(self.run, dry_run=False, client=client)

        self.assertEqual(calls, [('reverse', 'alien'), ('post', 'phantom')])
        self.assertEqual(ERPVoucherReference.objects.get(source_type='PAYROLL_ACCRUAL').voucher_no, 'NEW-NO')
        phantom.refresh_from_db()
        # Marked MISSING first, then replaced by the re-posted voucher under the same key.
        self.assertEqual((phantom.status, phantom.journal_entry_id), ('SUBMITTED', 'new-je'))

    def test_the_payload_is_rebuilt_from_the_payments(self):
        self._pay(self.record_a, 'b1', '60')
        self._pay(self.record_b, 'b1', '40')
        payload = reconcile.build_disbursement_payload_from_payments(self.run, 'b1')
        self.assertEqual(payload['batch_seq'], 'b1')
        self.assertEqual(payload['payment_date'], '2025-02-05')
        self.assertEqual({r['employee_id']: r['net_salary'] for r in payload['employees']},
                         {'EMP-A': '60.00', 'EMP-B': '40.00'})
        self._pay(self.record_a, 'chq', '10', method='CHEQUE')
        with self.assertRaises(ERPAccountingError):
            reconcile.build_disbursement_payload_from_payments(self.run, 'chq')

    def test_reversal_refuses_while_references_are_phantom(self):
        self._reference('PAYROLL_ACCRUAL', self.run.pk, 'acc')
        self._reference('PAYROLL_DISB', f'{self.run.pk}:phantom', 'nowhere')
        with mock.patch.object(ERPAccountingClient, 'run_vouchers',
                               return_value=self._erp(self._voucher('acc', 'PAYROLL_ACCRUAL'))), \
                mock.patch.object(ERPAccountingClient, 'reverse_voucher') as reverse:
            with self.assertRaises(ERPAccountingError) as raised:
                reverse_payroll_run_vouchers(self.run)
        reverse.assert_not_called()
        self.assertIn('reconcile_payroll_vouchers', raised.exception.message)

    def test_status_refresh_marks_vanished_vouchers_missing_only_once_paired(self):
        reference = self._reference('PAYROLL_DISB', f'{self.run.pk}:x', 'nowhere')
        with mock.patch.object(ERPAccountingClient, 'voucher_status', return_value={'vouchers': []}):
            self.assertEqual(refresh_statuses([reference], company=self.company), 0)
            instance_pairing.check_peer('erp-1')
            self.assertEqual(refresh_statuses([reference], company=self.company), 1)
        reference.refresh_from_db()
        self.assertEqual(reference.status, ERPVoucherReference.STATUS_MISSING)
