"""
An emergency record and an early payout request for the same salary.

Both ask for one employee's salary from one approved run before the rest, so either may pay
it - and whichever does, the salary goes out once, on one voucher:

* **From the record.** No longer blocked by the open request. Paying the salary in full
  closes the request the usual way (APPROVED -> PAID, DRAFT/PENDING -> CANCELLED) and the
  request names the record that paid it. A part payment leaves the request open for the
  rest; a reversal reopens it and drops the link.
* **From the request.** Its own mark-as-paid resolves the record, which names the request;
  the record can then no longer pay.

Fixture (_EmergencyFixture): June 2026 run APPROVED, ADV001 owed 48,500.
"""

from decimal import Decimal
from unittest import mock

from rest_framework import status

from service_payroll.models import (
    EmergencyAdvancePayout as Record, EmergencyAdvancePayoutEvent as Event,
    PayrollPaymentCollection, PayrollRecordPayment,
)
from service_payroll.utils.utils_payroll.utils_payroll_disbursement import PayrollDisbursementUtils
from service_payroll.utils.utils_payroll.utils_payroll_reversal_workflow import PayrollReversalUtils
from signatory_bridge.client import ERPSignatoryError

from .test_emergency_advance_payout import BASE, _EmergencyFixture
from .test_partial_disbursement import POST, _erp_answer

NOTIFY = 'service_payroll.utils.utils_emergency_advance_payout.rules.notify_disbursers'
PUSH = 'signatory_bridge.status_sync.push_hrm_task'
COLLECTION = '/api/service_payroll/payroll-payment-collection/'


class EmergencyEarlyPayoutInteropTests(_EmergencyFixture):

    def setUp(self):
        super().setUp()
        for target in (NOTIFY, PUSH):
            patcher = mock.patch(target)
            patcher.start()
            self.addCleanup(patcher.stop)

    def _request(self, request_status='APPROVED'):
        return PayrollPaymentCollection.objects.create(
            payroll_run=self.run, employee=self.ho_employee, status=request_status,
            amount=Decimal('48500'))

    def _pay_request(self, request):
        with mock.patch(POST, side_effect=_erp_answer) as post:
            response = self.client.post(
                f'{COLLECTION}{request.pk}/mark-as-paid/',
                {'payment_date': '2026-07-05', 'disbursement': {'method': 'BANK'}}, format='json')
        return response, post

    def _payments(self):
        return PayrollRecordPayment.objects.filter(
            payroll_run=self.run, employee=self.ho_employee,
            status=PayrollRecordPayment.STATUS_POSTED)

    def _detail(self, record):
        return self.client.get(f'{BASE}{record.pk}/fetch/').data

    # --- paid from the emergency record -------------------------------------------------

    def test_an_open_request_no_longer_blocks_the_record(self):
        request = self._request('APPROVED')
        state = self._state(self.ho_employee, self.period).data
        self.assertIsNone(state['blocked_reason'])
        self.assertTrue(any(f'#{request.pk}' in w for w in state['warnings']), state['warnings'])

        record = self._record(self.ho_employee, self.period, amount='48500')
        resolution = self.client.get(f'{BASE}{record.pk}/resolution/').data
        self.assertEqual(resolution['next_action']['key'], 'PAY_FROM_PAYROLL')
        self.assertIsNone(resolution['blocked_reason'])
        self.assertIn(f'Early payout request #{request.pk}', resolution['next_action']['hint'])

    def test_paying_from_the_record_pays_an_approved_request_with_one_voucher(self):
        request = self._request('APPROVED')
        record = self._record(self.ho_employee, self.period, amount='48500')

        response, post = self._resolve_payroll(record)

        self.assertEqual(response.status_code, status.HTTP_200_OK, response.data)
        self.assertEqual(post.call_count, 1)
        self.assertEqual(self._payments().count(), 1)
        record.refresh_from_db()
        self.assertEqual((record.status, record.resolution_source),
                         (Record.STATUS_RESOLVED, Record.SOURCE_RECORD))
        request.refresh_from_db()
        self.assertEqual((request.status, request.auto_closed_from, request.closed_by_emergency_record),
                         ('PAID', 'APPROVED', record))
        self.assertEqual(self._detail(record)['early_payout_requests'], [
            {'id': request.pk, 'status': 'PAID', 'status_display': 'Paid',
             'amount': '48500.00', 'closed_by_this_record': True}])

        # The request's own pay is refused: nothing is posted twice.
        again, post = self._pay_request(request)
        self.assertEqual(again.status_code, status.HTTP_400_BAD_REQUEST, again.data)
        post.assert_not_called()

    def test_the_request_screens_name_the_record(self):
        request = self._request('APPROVED')
        record = self._record(self.ho_employee, self.period, amount='48500')
        self._resolve_payroll(record)

        # The signatory strip is read from ERP; without it the page still renders.
        with mock.patch('signatory_bridge.client.ERPSignatoryClient._call',
                        side_effect=ERPSignatoryError('ERP down')):
            detail = self.client.get(f'{COLLECTION}{request.pk}/fetch/')
            listed = self.client.get(f'{COLLECTION}fetch-all/', {'company_id': self.company.pk})
        self.assertEqual(detail.status_code, status.HTTP_200_OK, detail.data)
        self.assertEqual(detail.data['closed_by_emergency_record'], record.pk)
        self.assertEqual(listed.status_code, status.HTTP_200_OK, listed.data)
        row = next(r for r in listed.data['results'] if r['id'] == request.pk)
        self.assertEqual(row['closed_by_emergency_record'], record.pk)

    def test_paying_from_the_record_cancels_a_pending_request(self):
        request = self._request('PENDING')
        record = self._record(self.ho_employee, self.period, amount='48500')

        response, post = self._resolve_payroll(record)

        self.assertEqual(response.status_code, status.HTTP_200_OK, response.data)
        self.assertEqual(post.call_count, 1)
        request.refresh_from_db()
        self.assertEqual((request.status, request.auto_closed_from, request.closed_by_emergency_record),
                         ('CANCELLED', 'PENDING', record))

    def test_a_part_payment_from_the_record_leaves_the_request_open_for_the_rest(self):
        request = self._request('APPROVED')
        record = self._record(self.ho_employee, self.period, amount='10000')

        response, _ = self._resolve_payroll(record)

        self.assertEqual(response.status_code, status.HTTP_200_OK, response.data)
        record.refresh_from_db()
        self.assertEqual(record.status, Record.STATUS_RESOLVED)
        request.refresh_from_db()
        self.assertEqual((request.status, request.auto_closed_from, request.closed_by_emergency_record),
                         ('APPROVED', None, None))

        response, post = self._pay_request(request)
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.data)
        rows = [row for call in post.call_args_list for row in call.args[0]['employees']]
        self.assertEqual([row['net_salary'] for row in rows], ['38500.00'])
        request.refresh_from_db()
        self.assertEqual((request.status, request.auto_closed_from), ('PAID', None))

    def test_a_reversal_reopens_the_request_and_drops_the_link(self):
        request = self._request('APPROVED')
        record = self._record(self.ho_employee, self.period, amount='48500')
        self._resolve_payroll(record)

        PayrollReversalUtils()._reverse_payments(self.run)

        request.refresh_from_db()
        self.assertEqual((request.status, request.auto_closed_from, request.closed_by_emergency_record),
                         ('APPROVED', None, None))
        # Reopened by the reversal itself, not only the next time its page is opened.
        record.refresh_from_db()
        self.assertEqual((record.status, record.payroll_payment_id),
                         (Record.STATUS_UNRESOLVED, None))
        self.assertEqual(self._events(record)[-2:], [Event.PAYROLL_REVERSED, Event.REOPENED])

    def test_payroll_disbursement_closing_a_request_names_no_record(self):
        request = self._request('APPROVED')
        self._record(self.ho_employee, self.period, amount='48500')

        self._pay(['ADV001'])

        request.refresh_from_db()
        self.assertEqual((request.status, request.closed_by_emergency_record), ('PAID', None))

    # --- paid from the early payout request ---------------------------------------------

    def test_paying_the_request_resolves_the_record_with_one_voucher(self):
        request = self._request('APPROVED')
        record = self._record(self.ho_employee, self.period, amount='48500')

        response, post = self._pay_request(request)

        self.assertEqual(response.status_code, status.HTTP_200_OK, response.data)
        self.assertEqual(post.call_count, 1)
        self.assertEqual(self._payments().count(), 1)
        request.refresh_from_db()
        self.assertEqual((request.status, request.auto_closed_from, request.closed_by_emergency_record),
                         ('PAID', None, None))
        record.refresh_from_db()
        self.assertEqual((record.status, record.resolution_source),
                         (Record.STATUS_RESOLVED, Record.SOURCE_EARLY_PAYOUT_REQUEST))
        paid = Event.objects.get(record=record, event=Event.PAYROLL_PAID)
        self.assertIn(f'early payout request #{request.pk}', paid.message)
        self.assertEqual(paid.payload['early_payout_request_id'], str(request.pk))
        detail = self._detail(record)
        self.assertEqual([row['id'] for row in detail['early_payout_requests']], [request.pk])
        self.assertFalse(detail['early_payout_requests'][0]['closed_by_this_record'])

        # The record has nothing left to pay: no second voucher.
        again, post = self._resolve_payroll(record)
        self.assertEqual(again.status_code, status.HTTP_400_BAD_REQUEST, again.data)
        post.assert_not_called()
        self.assertEqual(self._payments().count(), 1)

    # --- the payroll rejected after approval --------------------------------------------

    def _reject_run(self):
        """ERP's signatory chain rejects the approved run: the reversal workflow unwinds it."""
        from service_payroll.utils.utils_payroll.utils_payroll_signatory_handler import (
            PayrollSignatoryHandler,
        )
        from service_payroll.models import ERPVoucherReference

        def reverse_vouchers(*args, **kwargs):
            # What ERP does: every voucher the run raised is reversed.
            ERPVoucherReference.objects.filter(status__in=ERPVoucherReference.LIVE_STATUSES).update(
                status=ERPVoucherReference.STATUS_REVERSED)
            return []

        with mock.patch('service_payroll.utils.utils_payroll.utils_payroll_reversal_workflow.'
                        'reverse_payroll_run_vouchers', side_effect=reverse_vouchers), \
                mock.patch.object(PayrollSignatoryHandler, '_notify_payroll_watchers'):
            PayrollSignatoryHandler().on_rejected(self.run.pk, {})
        self.run.refresh_from_db()
        self.assertEqual(self.run.status, 'CALCULATED')

    def test_rejecting_the_run_reopens_a_request_that_paid_itself_and_the_record(self):
        request = self._request('APPROVED')
        record = self._record(self.ho_employee, self.period, amount='48500')
        self._pay_request(request)

        self._reject_run()

        request.refresh_from_db()
        self.assertEqual((request.status, request.auto_closed_from), ('APPROVED', None))
        record.refresh_from_db()
        self.assertEqual(record.status, Record.STATUS_UNRESOLVED)

    def test_rejecting_the_run_reopens_a_request_the_record_paid(self):
        request = self._request('APPROVED')
        record = self._record(self.ho_employee, self.period, amount='48500')
        self._resolve_payroll(record)

        self._reject_run()

        request.refresh_from_db()
        self.assertEqual((request.status, request.auto_closed_from, request.closed_by_emergency_record),
                         ('APPROVED', None, None))
        record.refresh_from_db()
        self.assertEqual(record.status, Record.STATUS_UNRESOLVED)

    def test_rejecting_the_run_reopens_both_after_a_split_payment(self):
        """Part paid from the record, the rest through the request: both payments go."""
        request = self._request('APPROVED')
        record = self._record(self.ho_employee, self.period, amount='10000')
        self._resolve_payroll(record)
        self._pay_request(request)
        request.refresh_from_db()
        self.assertEqual(request.status, 'PAID')

        self._reject_run()

        request.refresh_from_db()
        self.assertEqual(request.status, 'APPROVED')
        record.refresh_from_db()
        self.assertEqual(record.status, Record.STATUS_UNRESOLVED)

    def test_a_request_for_someone_else_in_the_run_is_left_paid(self):
        """Only requests whose own payment was reversed reopen."""
        from service_payroll.utils.utils_payroll_payment_collection.resolution import (
            on_payments_reversed,
        )
        other = PayrollPaymentCollection.objects.create(
            payroll_run=self.run, employee=self.site_employee, status='PAID',
            amount=Decimal('92500'))
        on_payments_reversed(self.run)
        other.refresh_from_db()
        self.assertEqual(other.status, 'PAID')
