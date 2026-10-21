"""
Correcting a payroll record's salary location after its run was calculated, approved or
accrued — the admin fix for July 2026's wrong salary locations.
"""

from decimal import Decimal
from unittest import mock

from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.urls import reverse

from business_company.models import CompanyLocation
from service_payroll.models import (
    ERPVoucherReference, PayrollRecord, PayrollRecordLocationChange,
    PayrollRecordSystemGenerated,
)
from service_payroll.utils.utils_payroll.payroll_location_change import (
    build_reclass_payload, change_record_payroll_location,
)

from .test_payroll_calculation import PayrollEngineTestCase


class LocationChangeTests(PayrollEngineTestCase):

    def setUp(self):
        super().setUp()
        self.run = self._payroll_run(self.period_jan, [self.location_a, self.location_b],
                                     [self.employee_a], 'July')
        self.record = self._calculate(self.run, self.employee_a)
        self.run.status = 'APPROVED'
        self.run.save(update_fields=['status'])

    def _accrued(self):
        ERPVoucherReference.objects.create(
            source_type=ERPVoucherReference.SOURCE_PAYROLL_ACCRUAL, source_id=str(self.run.pk),
            company=self.company, voucher_no='JV-1', journal_entry_id='11',
            status=ERPVoucherReference.STATUS_SUBMITTED,
        )

    def test_the_record_and_its_mirror_move_and_nothing_else_changes(self):
        before = PayrollRecord.objects.get(pk=self.record.pk)
        change = change_record_payroll_location(self.record, self.location_b, 'Wrong in July')

        record = PayrollRecord.objects.get(pk=self.record.pk)
        mirror = PayrollRecordSystemGenerated.objects.get(payroll_run=self.run, employee=self.employee_a)
        self.assertEqual(record.payroll_location, self.location_b)
        self.assertEqual(mirror.payroll_location, self.location_b)
        self.assertEqual((record.net_salary, record.gross_salary, record.total_deductions),
                         (before.net_salary, before.gross_salary, before.total_deductions))
        self.assertEqual(change.old_location, self.location_a)
        self.assertEqual(change.erp_status, PayrollRecordLocationChange.ERP_NOT_REQUIRED)

    def test_an_accrued_run_queues_a_reclass_after_commit(self):
        self._accrued()
        with mock.patch('service_payroll.tasks.post_payroll_cost_center_reclass.delay') as delay:
            with self.captureOnCommitCallbacks(execute=True):
                change = change_record_payroll_location(self.record, self.location_b, 'Fix')
        self.assertEqual(change.erp_status, PayrollRecordLocationChange.ERP_PENDING)
        delay.assert_called_once_with(change.pk)

    def test_the_reclass_payload_describes_the_record_as_accrued(self):
        self._accrued()
        ERPVoucherReference.objects.create(
            source_type=ERPVoucherReference.SOURCE_PAYROLL_DISB, source_id=f'{self.run.pk}:abc123',
            company=self.company, status=ERPVoucherReference.STATUS_POSTED,
        )
        with mock.patch('service_payroll.tasks.post_payroll_cost_center_reclass.delay'):
            change = change_record_payroll_location(self.record, self.location_b, 'Fix')
        payload = build_reclass_payload(change)
        self.assertEqual(payload['accrual_row']['employee_id'], 'EMP-A')
        self.assertEqual(payload['accrual_row']['payroll_location_id'], str(self.location_a.pk))
        self.assertEqual(payload['new_location_id'], str(self.location_b.pk))
        self.assertEqual(payload['disbursement_batches'], ['abc123'])
        self.assertEqual(payload['change_id'], str(change.pk))

    def test_refusals(self):
        with self.assertRaises(ValidationError):
            change_record_payroll_location(self.record, self.location_a, 'Same place')
        with self.assertRaises(ValidationError):
            change_record_payroll_location(self.record, self.location_b, '   ')
        outside = CompanyLocation.objects.create(
            company=self.company, name='Site C', short_name='SC', location_id_prefix='C',
            address_line1='3 C Road', city='Dhaka', country='BD')
        with self.assertRaises(ValidationError):
            change_record_payroll_location(self.record, outside, 'Not in the run')
        change = change_record_payroll_location(self.record, outside, 'Deliberate', allow_uncovered=True)
        self.assertEqual(change.new_location, outside)

    def test_a_cancelled_run_cannot_be_moved(self):
        self.run.status = 'CANCELLED'
        self.run.save(update_fields=['status'])
        with self.assertRaises(ValidationError):
            change_record_payroll_location(self.record, self.location_b, 'Fix')

    def test_reversing_the_run_reverses_its_reclasses_first(self):
        from service_payroll.utils._utils_erp_accounting import utils_payroll_reversal

        self._accrued()
        ERPVoucherReference.objects.create(
            source_type=ERPVoucherReference.SOURCE_PAYROLL_CC_RECLASS,
            source_id=f'{self.run.pk}:{self.record.pk}:1', company=self.company,
            voucher_no='JV-2', journal_entry_id='22', status=ERPVoucherReference.STATUS_SUBMITTED,
        )
        calls = []

        class FakeClient:
            def reverse_voucher(self, **kwargs):
                calls.append(kwargs)
                return {'outcome': 'CANCELLED', 'voucher_no': None}

        with mock.patch.object(utils_payroll_reversal, 'ERPAccountingClient', FakeClient), \
                mock.patch.object(utils_payroll_reversal, 'vouchers_for_payroll_run',
                                  return_value={'accrual': {'journal_entry_id': '11'}}):
            outcomes = utils_payroll_reversal.reverse_payroll_run_vouchers(self.run)

        self.assertEqual(calls[0]['journal_entry_id'], '22')
        self.assertEqual(outcomes[0]['source_type'], ERPVoucherReference.SOURCE_PAYROLL_CC_RECLASS)
        # Both references are recorded as cancelled, so nothing of the run stands in ERP.
        self.assertFalse(utils_payroll_reversal.has_live_vouchers(self.run))

    def test_the_admin_action_moves_the_selected_records(self):
        admin_user = get_user_model().objects.create_superuser(
            username='payroll-admin', email='a@example.com', password='x-Long-Passw0rd!')
        self.client.force_login(admin_user)
        url = reverse('admin:service_payroll_payrollrecord_changelist')

        confirm = self.client.post(url, {
            'action': 'change_salary_location', '_selected_action': [self.record.pk],
        })
        self.assertEqual(confirm.status_code, 200)
        self.assertContains(confirm, 'Change salary location')

        self.client.post(url, {
            'action': 'change_salary_location', '_selected_action': [self.record.pk],
            'apply': '1', 'new_location': self.location_b.pk, 'reason': 'July fix',
        })
        self.record.refresh_from_db()
        self.assertEqual(self.record.payroll_location, self.location_b)
        self.assertEqual(PayrollRecordLocationChange.objects.filter(payroll_record=self.record).count(), 1)
