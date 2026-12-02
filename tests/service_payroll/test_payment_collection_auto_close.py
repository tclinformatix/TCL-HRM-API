"""
Early payout requests closed by a salary paid somewhere else.

The fixture's June 2026 run is APPROVED and ADV001 is owed 48,500. When that salary is paid
in full outside the request (Payroll Disbursement, an emergency record, zero-net settlement),
an open request closes: APPROVED -> PAID, DRAFT/PENDING -> CANCELLED. A payroll reversal
puts it back. A part payment leaves it open, and the request's own mark-as-paid is not an
"auto close".
"""

from decimal import Decimal
from unittest import mock

from rest_framework import status

from service_payroll.models import (
    EmergencyAdvancePayout as Record, PayrollPaymentCollection, PayrollRecord,
)
from service_payroll.utils.utils_emergency_advance_payout.resolution import refresh
from service_payroll.utils.utils_payroll.utils_payroll_disbursement import PayrollDisbursementUtils

from .test_emergency_advance_payout import _EmergencyFixture
from .test_partial_disbursement import POST, _erp_answer

PUSH = 'signatory_bridge.status_sync.push_hrm_task'
COLLECTION = '/api/service_payroll/payroll-payment-collection/'


class PaymentCollectionAutoCloseTests(_EmergencyFixture):

    def _request(self, request_status):
        return PayrollPaymentCollection.objects.create(
            payroll_run=self.run, employee=self.ho_employee, status=request_status,
            amount=Decimal('48500'))

    def _pushed(self, push):
        return [call.kwargs.get('status') for call in push.call_args_list]

    def test_an_approved_request_is_paid_when_payroll_pays_the_salary(self):
        request = self._request('APPROVED')
        with mock.patch(PUSH) as push:
            response, _ = self._pay(['ADV001'])
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.data)
        request.refresh_from_db()
        self.assertEqual((request.status, request.auto_closed_from), ('PAID', 'APPROVED'))
        self.assertIsNotNone(request.auto_closed_at)
        self.assertIn('paid', self._pushed(push))

    def test_pending_and_draft_requests_are_cancelled(self):
        for request_status in ('PENDING', 'DRAFT'):
            with self.subTest(request_status):
                PayrollPaymentCollection.objects.all().delete()
                PayrollRecord.objects.filter(payroll_run=self.run).update(
                    is_paid=False, amount_paid=0)
                self.run.status = 'APPROVED'
                self.run.save()
                request = self._request(request_status)
                with mock.patch(PUSH) as push:
                    self._pay(['ADV001'])
                request.refresh_from_db()
                self.assertEqual((request.status, request.auto_closed_from),
                                 ('CANCELLED', request_status))
                if request_status == 'PENDING':
                    self.assertIn('cancelled', self._pushed(push))

    def test_a_part_payment_leaves_the_request_open(self):
        request = self._request('APPROVED')
        self._pay(['ADV001'], amounts={'ADV001': '1000.00'})
        request.refresh_from_db()
        self.assertEqual((request.status, request.auto_closed_from), ('APPROVED', None))

    def test_paying_through_the_request_itself_is_not_an_auto_close(self):
        request = self._request('APPROVED')
        with mock.patch(POST, side_effect=_erp_answer):
            response = self.client.post(
                f'{COLLECTION}{request.pk}/mark-as-paid/',
                {'payment_date': '2026-07-05', 'disbursement': {'method': 'BANK'}},
                format='json')
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.data)
        request.refresh_from_db()
        self.assertEqual((request.status, request.auto_closed_from), ('PAID', None))

        # Its own payment reversed: approved and unpaid again, payable once more.
        with mock.patch(PUSH) as push:
            PayrollDisbursementUtils.reverse_payments(self.run)
        request.refresh_from_db()
        self.assertEqual((request.status, request.auto_closed_from), ('APPROVED', None))
        self.assertIn('approved', self._pushed(push))

    def test_a_reversal_restores_what_payroll_closed(self):
        request = self._request('PENDING')
        self._pay(['ADV001'])
        request.refresh_from_db()
        self.assertEqual(request.status, 'CANCELLED')

        with mock.patch(PUSH) as push:
            PayrollDisbursementUtils.reverse_payments(self.run)
        request.refresh_from_db()
        self.assertEqual((request.status, request.auto_closed_from, request.auto_closed_at),
                         ('PENDING', None, None))
        self.assertIn('pending', self._pushed(push))

    def test_an_emergency_record_keeps_payroll_as_its_source(self):
        record = self._record(self.ho_employee, self.period, amount='10000')
        self._request('APPROVED')
        self._pay(['ADV001'])
        record.refresh_from_db()
        self.assertEqual(record.resolution_source, Record.SOURCE_PAYROLL_EXTERNAL)

        # A later refresh must not re-attribute it to the auto-closed request.
        refresh(record)
        record.refresh_from_db()
        self.assertEqual(record.resolution_source, Record.SOURCE_PAYROLL_EXTERNAL)

    def test_zero_net_settlement_closes_an_open_request(self):
        request = self._request('PENDING')
        PayrollRecord.objects.filter(payroll_run=self.run, employee=self.ho_employee).update(
            net_salary=0)
        PayrollDisbursementUtils.settle_zero_net_records(self.run)
        request.refresh_from_db()
        self.assertEqual((request.status, request.auto_closed_from), ('CANCELLED', 'PENDING'))


class CloseAlreadyPaidMigrationTests(_EmergencyFixture):
    """0145: requests left open by payments made before the live hook existed."""

    def _forwards(self):
        import importlib
        from django.apps import apps
        migration = importlib.import_module(
            'service_payroll.migrations.0145_close_paid_payment_collections')
        with mock.patch('signatory_bridge.push.push_hrm_task') as push:
            migration.forwards(apps, None)
        return push

    def _open_request(self, request_status, employee=None):
        # Created after the salary was paid, so the live hook never saw it - as on old data.
        return PayrollPaymentCollection.objects.create(
            payroll_run=self.run, employee=employee or self.ho_employee, status=request_status,
            amount=Decimal('48500'))

    def test_closes_requests_whose_salary_is_paid_in_full(self):
        self._pay(['ADV001'])
        request = self._open_request('PENDING')
        push = self._forwards()
        request.refresh_from_db()
        self.assertEqual((request.status, request.auto_closed_from), ('CANCELLED', 'PENDING'))
        self.assertIsNotNone(request.auto_closed_at)
        push.assert_called_once()
        self.assertEqual(push.call_args.kwargs['status'], 'cancelled')

    def test_approved_becomes_paid_and_draft_is_not_pushed(self):
        self._pay(['ADV001'])
        request = self._open_request('APPROVED')
        push = self._forwards()
        request.refresh_from_db()
        self.assertEqual((request.status, request.auto_closed_from), ('PAID', 'APPROVED'))
        self.assertEqual(push.call_args.kwargs['status'], 'paid')

        PayrollPaymentCollection.objects.all().delete()
        draft = self._open_request('DRAFT')
        push = self._forwards()
        draft.refresh_from_db()
        self.assertEqual(draft.status, 'CANCELLED')
        push.assert_not_called()

    def test_leaves_unpaid_and_part_paid_salaries_alone(self):
        self._pay(['ADV001'], amounts={'ADV001': '1000.00'})
        request = self._open_request('APPROVED')
        self._forwards()
        request.refresh_from_db()
        self.assertEqual((request.status, request.auto_closed_from), ('APPROVED', None))

    def test_a_reversal_reopens_what_it_closed(self):
        self._pay(['ADV001'])
        request = self._open_request('PENDING')
        self._forwards()
        PayrollDisbursementUtils.reverse_payments(self.run)
        request.refresh_from_db()
        self.assertEqual((request.status, request.auto_closed_from), ('PENDING', None))
