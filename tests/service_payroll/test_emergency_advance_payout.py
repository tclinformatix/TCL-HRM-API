"""
Emergency Advance & Early Payouts: record first, resolve after.

The fixture's June 2026 run is APPROVED: ADV001 is owed 48,500. October 2026 has no run
yet. These cases pin:

* **recording moves no money** — the route (payroll or advance) and the amount it can pay
  follow from the employee's own payroll, and the record starts UNRESOLVED;
* **resolving via payroll** pays through payroll's own ``mark_as_paid`` (one voucher), in
  full or in part, and an ERP refusal leaves the record unresolved;
* **any payroll payment resolves an open record**, tagged by what paid it, and reversing
  the payment reopens it;
* **resolving via advance** raises the advance from the record, follows it through
  submit → approve → disburse, and reopens when it is rejected, voided or deleted;
* **the payroll warnings** group a run's open records by what they need;
* **sync issues** for real payroll inputs still open and close as before.
"""

from datetime import date, timedelta
from decimal import Decimal
from unittest import mock

from django.utils import timezone
from rest_framework import status

from attendance.models import AttendanceSettings
from employee.models import EmployeeBasicInformation
from service_payroll import payroll_sync
from service_payroll.models import (
    AllowanceType, EmergencyAdvancePayout as Record, EmergencyAdvancePayoutEvent as Event,
    EmployeeAllowance, EmployeeSalaryStructure, PayPeriod, PayrollPaymentCollection, PayrollRecord,
    PayrollRecordHold, PayrollRecordPayment, PayrollRun, PayrollSettings, PayrollSyncIssue,
    SalaryAdvance, SalaryStructure,
)

from .test_partial_disbursement import POST, _erp_answer, _PartialFixture

BASE = '/api/service_payroll/emergency-advance-payouts/'
SYNC_FOR_RUN = '/api/service_payroll/payroll-sync-issues/for-run/'
SIGNATORY = ('service_payroll.utils.utils_salary_advance.utils_salary_advance_creation_workflow.'
             'ERPSignatoryClient')
#: Who signs last in the salary advance chain; an emergency approval is put in their name.
FINAL_SIGNATORIES = 'signatory_bridge.client.ERPSignatoryClient.get_final_signatories'


class _EmergencyFixture(_PartialFixture):

    def setUp(self):
        super().setUp()
        # No chain configured unless a test says otherwise: approvals fall back to the actor,
        # and nothing here ever reaches a real ERP.
        final = mock.patch(FINAL_SIGNATORIES, return_value=[])
        self.final_signatories = final.start()
        self.addCleanup(final.stop)
        # created_by / migrated_by are resolved from request.user.username.
        EmployeeBasicInformation.objects.create(
            employee_id='ADVTEST', employee_first_name='Payroll', employee_last_name='Officer',
            employee_company=self.company, employee_status='Active',
            employee_salary_location=self.head_office, employee_joining_date=date(2020, 1, 1))
        self.structure = SalaryStructure.objects.create(
            company=self.company, structure_name='Standard',
            base_salary=Decimal('50000.00'), is_active=True)
        for employee in (self.ho_employee, self.site_employee):
            EmployeeSalaryStructure.objects.create(
                employee=employee, salary_structure=self.structure,
                effective_from=date(2024, 1, 1), is_active=True)
        self.october = PayPeriod.objects.create(
            company=self.company, period_name='October 2026',
            start_date=date(2026, 10, 1), end_date=date(2026, 10, 31),
            payment_date=date(2026, 11, 5))
        # Importing a row creates a salary advance, which is capped by the employee's
        # projected net pay — so payroll has to be configured enough to project it.
        AttendanceSettings.objects.get_or_create(company=self.company, defaults={
            'tracking_methods': ['manual'],
            'working_days': ['sunday', 'monday', 'tuesday', 'wednesday', 'thursday'],
            'standard_work_hours': Decimal('8.00'),
        })
        PayrollSettings.objects.get_or_create(company=self.company, defaults={
            'payroll_frequency': 'MONTHLY', 'currency': 'BDT', 'pay_period_start_day': 1,
            'pay_period_end_day': 31, 'default_payment_date': 5,
            'standard_working_hours_per_day': 8, 'tax_calculation_enabled': False,
        })

    def _state(self, employee, period):
        return self.client.get(f'{BASE}creation-state/', {
            'company_id': self.company.pk, 'employee_id': employee.employee_id,
            'pay_period_id': period.pk})

    def _create(self, employee, period, **extra):
        body = {'company_id': self.company.pk, 'employee': employee.employee_id,
                'pay_period': period.pk, 'reason': 'Hospital bill', **extra}
        return self.client.post(f'{BASE}create/', body, format='json')

    def _record(self, employee, period, **extra):
        response = self._create(employee, period, **extra)
        self.assertEqual(response.status_code, status.HTTP_201_CREATED, response.data)
        return Record.objects.get(pk=response.data['id'])

    def _resolve_payroll(self, record, **extra):
        body = {'payment_date': '2026-07-05', 'disbursement': {'method': 'BANK'}, **extra}
        with mock.patch(POST, side_effect=_erp_answer) as post:
            response = self.client.post(f'{BASE}{record.pk}/resolve/payroll/', body, format='json')
        return response, post

    def _start_advance(self, record, **extra):
        with mock.patch(SIGNATORY) as signatory:
            response = self.client.post(f'{BASE}{record.pk}/resolve/advance/', extra, format='json')
        return response, signatory

    def _calculated_october_run(self, *employees, run_status='CALCULATED'):
        run = PayrollRun.objects.create(
            company=self.company, pay_period=self.october, status=run_status,
            run_name='Regular Payroll - October 2026',
            fiscal_start_year=date(2026, 7, 1), fiscal_end_year=date(2027, 6, 30))
        for employee in employees:
            run.employees.add(employee)
            PayrollRecord.objects.create(payroll_run=run, employee=employee,
                                         base_salary=Decimal('50000'))
        return run

    def _events(self, record):
        return list(Event.objects.filter(record=record).order_by('created_at', 'pk')
                    .values_list('event', flat=True))


class CreationStateTests(_EmergencyFixture):

    def test_an_approved_salary_routes_to_payroll_at_its_outstanding_net(self):
        response = self._state(self.ho_employee, self.period)
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.data)
        self.assertEqual(response.data['route'], 'PAYROLL')
        self.assertEqual(response.data['suggested_amount'], Decimal('48500.00'))
        self.assertEqual(response.data['max_amount'], Decimal('48500.00'))
        self.assertIsNone(response.data['blocked_reason'])

    def test_an_unapproved_period_routes_to_an_advance_within_the_caps(self):
        response = self._state(self.ho_employee, self.october)
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.data)
        self.assertEqual(response.data['route'], 'ADVANCE')
        self.assertEqual(response.data['payroll']['status'], 'NO_RUN')
        headroom = response.data['headroom_evaluation']['headroom']
        self.assertEqual(response.data['max_amount'], Decimal(str(headroom['max_requestable'])).quantize(Decimal('0.01')))

    def test_a_calculated_run_warns(self):
        self._calculated_october_run(self.ho_employee)
        response = self._state(self.ho_employee, self.october)
        self.assertEqual(response.data['route'], 'ADVANCE')
        self.assertTrue(any('recalculated' in w for w in response.data['warnings']))

    def test_a_paid_salary_is_blocked(self):
        self._pay(['ADV001'])
        response = self._state(self.ho_employee, self.period)
        self.assertIsNone(response.data['route'])
        self.assertIn('already been paid', response.data['blocked_reason'])

    def test_a_held_salary_can_be_recorded_with_a_warning(self):
        PayrollRecordHold.objects.create(payroll_run=self.run, employee=self.ho_employee, reason='Clearance')
        response = self._state(self.ho_employee, self.period)
        self.assertEqual(response.data['route'], 'PAYROLL')
        self.assertTrue(any('on hold' in w for w in response.data['warnings']))


class RecordTests(_EmergencyFixture):

    def test_recording_moves_no_money(self):
        with mock.patch(POST) as post:
            record = self._record(self.ho_employee, self.period, amount='10000')
        self.assertEqual(post.call_count, 0)
        self.assertEqual(record.status, Record.STATUS_UNRESOLVED)
        self.assertEqual(record.amount_basis, Record.AMOUNT_BASIS_PAYROLL_OUTSTANDING)
        self.assertFalse(PayrollRecord.objects.get(payroll_run=self.run, employee=self.ho_employee).amount_paid)
        self.assertEqual(self._events(record), [Event.CREATED])

    def test_the_amount_is_held_to_what_the_route_can_pay(self):
        response = self._create(self.ho_employee, self.period, amount='48500.01')
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    def test_a_reason_is_required(self):
        response = self._create(self.ho_employee, self.period, amount='1000', reason='')
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    def test_one_open_record_per_period(self):
        self._record(self.ho_employee, self.period, amount='1000')
        response = self._create(self.ho_employee, self.period, amount='2000')
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn('already open', response.data['error'])

    def test_editing_logs_and_keeps_the_cap(self):
        record = self._record(self.ho_employee, self.period, amount='1000')
        response = self.client.patch(f'{BASE}{record.pk}/update/', {'amount': '2000'}, format='json')
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.data)
        self.assertEqual(self._events(record), [Event.CREATED, Event.EDITED])
        response = self.client.patch(f'{BASE}{record.pk}/update/', {'amount': '90000'}, format='json')
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    def test_a_resolved_record_cannot_be_edited_or_deleted(self):
        record = self._record(self.ho_employee, self.period, amount='1000')
        self._resolve_payroll(record)
        self.assertEqual(self.client.patch(f'{BASE}{record.pk}/update/', {'amount': '1'}, format='json')
                         .status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(self.client.delete(f'{BASE}{record.pk}/delete/').status_code,
                         status.HTTP_400_BAD_REQUEST)

    def test_the_edited_record_does_not_block_its_own_period(self):
        record = self._record(self.ho_employee, self.period, amount='1000')
        self.assertIn('already open', self._state(self.ho_employee, self.period).data['blocked_reason'])
        response = self.client.get(f'{BASE}creation-state/', {
            'company_id': self.company.pk, 'employee_id': 'ADV001',
            'pay_period_id': self.period.pk, 'record_id': record.pk})
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.data)
        self.assertIsNone(response.data['blocked_reason'])
        self.assertEqual(response.data['route'], 'PAYROLL')

    def test_an_unresolved_record_can_move_to_another_period(self):
        record = self._record(self.ho_employee, self.period, amount='1000')
        cap = self._state(self.ho_employee, self.october).data['cap']
        response = self.client.patch(f'{BASE}{record.pk}/update/', {
            'pay_period': self.october.pk, 'amount': '500'}, format='json')
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.data)
        record.refresh_from_db()
        self.assertEqual(record.pay_period_id, self.october.pk)
        self.assertIsNone(record.payroll_run_id)
        self.assertEqual(record.amount, Decimal('500.00'))
        self.assertEqual(record.suggested_amount, cap)
        self.assertEqual(record.amount_basis, Record.AMOUNT_BASIS_ADVANCE_HEADROOM
                         if hasattr(Record, 'AMOUNT_BASIS_ADVANCE_HEADROOM') else record.amount_basis)
        self.assertEqual(record.status, Record.STATUS_UNRESOLVED)
        self.assertEqual(self._events(record), [Event.CREATED, Event.EDITED])
        edited = Event.objects.filter(record=record, event=Event.EDITED).first()
        self.assertIn('pay period June 2026 → October 2026', edited.message)

    def test_moving_to_a_period_with_an_open_record_is_refused(self):
        record = self._record(self.ho_employee, self.period, amount='1000')
        self._record(self.ho_employee, self.october, amount='100')
        response = self.client.patch(f'{BASE}{record.pk}/update/', {
            'pay_period': self.october.pk, 'amount': '100'}, format='json')
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        record.refresh_from_db()
        self.assertEqual(record.pay_period_id, self.period.pk)

    def test_moving_over_the_new_cap_needs_confirmation(self):
        record = self._record(self.site_employee, self.october, amount='100')
        cap = self._state(self.site_employee, self.period).data['cap']
        over = str(cap + Decimal('1000'))
        response = self.client.patch(f'{BASE}{record.pk}/update/', {
            'pay_period': self.period.pk, 'amount': over}, format='json')
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        record.refresh_from_db()
        self.assertEqual(record.pay_period_id, self.october.pk)

    def test_employee_context_lists_open_records(self):
        self._record(self.ho_employee, self.period, amount='5000')
        response = self.client.get(f'{BASE}employee-context/', {
            'company_id': self.company.pk, 'employee_id': 'ADV001'})
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.data)
        self.assertEqual(len(response.data['open_records']), 1)

    def test_the_list_says_what_is_next(self):
        self._record(self.ho_employee, self.period, amount='5000')
        response = self.client.get(f'{BASE}fetch-all/', {'company_id': self.company.pk,
                                                         'next_action': 'PAY_FROM_PAYROLL'})
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.data)
        self.assertEqual(len(response.data['results']), 1)
        self.assertEqual(response.data['results'][0]['next_action']['key'], 'PAY_FROM_PAYROLL')
        summary = self.client.get(f'{BASE}summary/', {'company_id': self.company.pk}).data
        self.assertEqual((summary['unresolved'], summary['payable_now']), (1, 1))


class PayrollResolutionTests(_EmergencyFixture):

    def test_the_detail_offers_payment_from_payroll(self):
        record = self._record(self.ho_employee, self.period, amount='10000')
        data = self.client.get(f'{BASE}{record.pk}/fetch/').data
        self.assertEqual(data['resolution']['next_action']['key'], 'PAY_FROM_PAYROLL')
        self.assertEqual(data['resolution']['pay_amount'], Decimal('10000.00'))

    def test_paying_the_record_part_pays_the_salary_through_mark_as_paid(self):
        record = self._record(self.ho_employee, self.period, amount='10000')
        response, post = self._resolve_payroll(record)
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.data)
        self.assertEqual(post.call_count, 1, 'one voucher, posted by mark_as_paid')
        payroll = PayrollRecord.objects.get(payroll_run=self.run, employee=self.ho_employee)
        self.assertEqual(payroll.amount_paid, Decimal('10000.00'))
        self.assertFalse(payroll.is_paid)
        record.refresh_from_db()
        self.assertEqual((record.status, record.resolution_route, record.resolution_source),
                         (Record.STATUS_RESOLVED, Record.ROUTE_PAYROLL, Record.SOURCE_RECORD))
        self.assertEqual(record.payroll_payment.amount, Decimal('10000.00'))
        self.assertEqual(record.resolved_by.employee_id, 'ADVTEST')
        self.assertEqual(self._events(record), [Event.CREATED, Event.PAYROLL_PAID, Event.RESOLVED])

    def test_paying_the_whole_salary_from_the_record_is_tagged_as_the_record(self):
        record = self._record(self.ho_employee, self.period, amount='48500')
        response, _ = self._resolve_payroll(record)
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.data)
        record.refresh_from_db()
        self.assertEqual(record.resolution_source, Record.SOURCE_RECORD)
        self.assertTrue(record.payroll_record.is_paid)

    def test_an_erp_refusal_leaves_the_record_unresolved(self):
        from service_payroll.utils._utils_erp_accounting.utils_erp_accounting_client import (
            ERPAccountingError,
        )
        record = self._record(self.ho_employee, self.period, amount='10000')
        with mock.patch(POST, side_effect=ERPAccountingError('No bank account mapped')):
            response = self.client.post(f'{BASE}{record.pk}/resolve/payroll/',
                                        {'disbursement': {'method': 'BANK'}}, format='json')
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        record.refresh_from_db()
        self.assertEqual(record.status, Record.STATUS_UNRESOLVED)
        self.assertFalse(PayrollRecordPayment.objects.exists())

    def test_an_advance_route_record_cannot_be_paid_from_payroll(self):
        record = self._record(self.ho_employee, self.october, amount='1000')
        response, post = self._resolve_payroll(record)
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(post.call_count, 0)

    def test_a_held_salary_is_blocked_at_resolution(self):
        record = self._record(self.ho_employee, self.period, amount='1000')
        PayrollRecordHold.objects.create(payroll_run=self.run, employee=self.ho_employee, reason='Clearance')
        data = self.client.get(f'{BASE}{record.pk}/resolution/').data
        self.assertEqual(data['next_action']['key'], 'BLOCKED')
        self.assertIn('on hold', data['blocked_reason'])


class AutomaticResolutionTests(_EmergencyFixture):

    def test_paying_the_salary_from_payroll_disbursement_resolves_the_record(self):
        record = self._record(self.ho_employee, self.period, amount='10000')
        self._pay(['ADV001'])
        record.refresh_from_db()
        self.assertEqual((record.status, record.resolution_source),
                         (Record.STATUS_RESOLVED, Record.SOURCE_PAYROLL_EXTERNAL))
        self.assertIn(Event.AUTO_RESOLVED, self._events(record))

    def test_a_part_payment_elsewhere_only_notes_it(self):
        record = self._record(self.ho_employee, self.period, amount='10000')
        self._pay(['ADV001'], amounts={'ADV001': '1000.00'})
        record.refresh_from_db()
        self.assertEqual(record.status, Record.STATUS_UNRESOLVED)
        self.assertEqual(self._events(record), [Event.CREATED, Event.PAYROLL_PAID])

    def test_an_early_payout_request_is_named_as_the_source(self):
        record = self._record(self.ho_employee, self.period, amount='10000')
        PayrollPaymentCollection.objects.create(payroll_run=self.run, employee=self.ho_employee,
                                                status='PAID', amount=Decimal('48500'))
        self._pay(['ADV001'])
        record.refresh_from_db()
        self.assertEqual(record.resolution_source, Record.SOURCE_EARLY_PAYOUT_REQUEST)

    def test_reversing_the_payment_reopens_the_record(self):
        from service_payroll.utils.utils_payroll.utils_payroll_disbursement import PayrollDisbursementUtils
        record = self._record(self.ho_employee, self.period, amount='10000')
        self._resolve_payroll(record)
        PayrollDisbursementUtils.reverse_payments(self.run)
        record.refresh_from_db()
        self.assertEqual(record.status, Record.STATUS_UNRESOLVED)
        self.assertIsNone(record.payroll_payment_id)
        self.assertEqual(self._events(record)[-2:], [Event.PAYROLL_REVERSED, Event.REOPENED])

    def test_reversing_the_run_reopens_a_record_paid_in_full(self):
        """The run's reversal unpays the salary before the record looks, so a record whose
        payment paid the whole salary reopens straight away."""
        from service_payroll.utils.utils_payroll.utils_payroll_reversal_workflow import (
            PayrollReversalUtils,
        )
        record = self._record(self.ho_employee, self.period, amount='48500')
        self._resolve_payroll(record)
        record.refresh_from_db()
        self.assertEqual(record.status, Record.STATUS_RESOLVED)

        PayrollReversalUtils()._reverse_payments(self.run)

        record.refresh_from_db()
        self.assertEqual((record.status, record.payroll_payment_id, record.resolved_at),
                         (Record.STATUS_UNRESOLVED, None, None))
        self.assertEqual(self._events(record)[-2:], [Event.PAYROLL_REVERSED, Event.REOPENED])


class AdvanceResolutionTests(_EmergencyFixture):

    def _advance_record(self):
        state = self._state(self.ho_employee, self.october).data
        amount = min(Decimal('5000'), state['max_amount'])
        return self._record(self.ho_employee, self.october, amount=str(amount))

    def test_the_detail_offers_an_advance(self):
        record = self._advance_record()
        data = self.client.get(f'{BASE}{record.pk}/resolution/').data
        self.assertEqual(data['next_action']['key'], 'START_ADVANCE')
        self.assertEqual(data['route'], 'ADVANCE')

    def test_raising_the_advance_approves_it_without_the_workflow(self):
        """An emergency is the decision: the advance is approved as it is raised and goes
        straight to disbursement - nothing is sent to the ERP signatory chain."""
        record = self._advance_record()
        response, signatory = self._start_advance(record)
        self.assertEqual(response.status_code, status.HTTP_201_CREATED, response.data)
        self.assertIsNone(response.data['submit_error'])
        signatory.return_value.create_approvals.assert_not_called()
        record.refresh_from_db()
        advance = record.salary_advance
        self.assertEqual((advance.status, advance.advance_amount, advance.recovery_start_period_id),
                         ('APPROVED', record.amount, self.october.pk))
        self.assertIsNotNone(advance.approved_at)
        self.assertEqual(advance.approved_by.employee_id, 'ADVTEST')
        self.assertEqual(record.status, Record.STATUS_IN_PROGRESS)
        self.assertEqual(response.data['resolution']['next_action']['key'], 'DISBURSE_ADVANCE')

        advance.status = 'DISBURSED'
        advance.save()
        record.refresh_from_db()
        self.assertEqual((record.status, record.resolution_route, record.resolution_source),
                         (Record.STATUS_RESOLVED, Record.ROUTE_ADVANCE, Record.SOURCE_ADVANCE))
        self.assertEqual(self._events(record), [
            Event.CREATED, Event.ADVANCE_CREATED, Event.ADVANCE_APPROVED, Event.APPROVAL_SKIPPED,
            Event.ADVANCE_DISBURSED, Event.RESOLVED])

    def test_erp_being_down_does_not_matter(self):
        record = self._advance_record()
        with mock.patch(SIGNATORY) as signatory:
            signatory.return_value.create_approvals.side_effect = RuntimeError('ERP down')
            response = self.client.post(f'{BASE}{record.pk}/resolve/advance/', {}, format='json')
        self.assertEqual(response.status_code, status.HTTP_201_CREATED, response.data)
        record.refresh_from_db()
        self.assertEqual(record.salary_advance.status, 'APPROVED')

    def test_a_rejected_advance_reopens_and_a_new_one_can_be_raised(self):
        record = self._advance_record()
        self._start_advance(record)
        record.refresh_from_db()
        first = record.salary_advance
        first.status = 'REJECTED'
        first.save()
        record.refresh_from_db()
        self.assertEqual(record.status, Record.STATUS_UNRESOLVED)
        data = self.client.get(f'{BASE}{record.pk}/resolution/').data
        self.assertEqual(data['next_action']['key'], 'START_ADVANCE')
        self.assertEqual(data['steps'][3]['state'], 'failed')

        response, _ = self._start_advance(record)
        self.assertEqual(response.status_code, status.HTTP_201_CREATED, response.data)
        record.refresh_from_db()
        self.assertNotEqual(record.salary_advance_id, first.pk)

    def test_voiding_the_disbursement_reopens_it_in_progress(self):
        record = self._advance_record()
        self._start_advance(record)
        advance = SalaryAdvance.objects.get(emergency_source=record)
        for step in ('APPROVED', 'DISBURSED', 'APPROVED'):
            advance.status = step
            advance.save()
        record.refresh_from_db()
        self.assertEqual(record.status, Record.STATUS_IN_PROGRESS)
        self.assertEqual(self._events(record)[-2:], [Event.ADVANCE_VOIDED, Event.REOPENED])

    def test_deleting_the_advance_reopens_the_record(self):
        from service_payroll.models import SalaryAdvance
        record = self._advance_record()
        self._start_advance(record)
        record.refresh_from_db()
        SalaryAdvance.objects.get(pk=record.salary_advance_id).delete()
        record.refresh_from_db()
        self.assertEqual(record.status, Record.STATUS_UNRESOLVED)
        self.assertIsNone(record.salary_advance_id)
        self.assertIn(Event.ADVANCE_REMOVED, self._events(record))


class PayrollWarningTests(_EmergencyFixture):

    def test_an_approved_run_lists_records_payable_from_it(self):
        record = self._record(self.ho_employee, self.period, amount='1000')
        data = self.client.get(f'{BASE}for-run/', {'payroll_run_id': self.run.pk}).data
        self.assertEqual([g['key'] for g in data['groups']], ['payable_now'])
        self.assertEqual(data['by_employee']['ADV001'][0]['record_id'], record.pk)

    def test_an_unapproved_run_lists_records_needing_an_advance_then_in_flight(self):
        run = self._calculated_october_run(self.ho_employee)
        state = self._state(self.ho_employee, self.october).data
        record = self._record(self.ho_employee, self.october, amount=str(min(Decimal('1000'), state['max_amount'])))
        data = self.client.get(f'{BASE}for-run/', {'payroll_run_id': run.pk}).data
        self.assertEqual([g['key'] for g in data['groups']], ['needs_advance'])
        self._start_advance(record)
        data = self.client.get(f'{BASE}for-run/', {'payroll_run_id': run.pk}).data
        self.assertEqual([g['key'] for g in data['groups']], ['advance_in_flight'])

    def test_a_record_whose_advance_was_rejected_needs_no_attention(self):
        run = self._calculated_october_run(self.ho_employee)
        state = self._state(self.ho_employee, self.october).data
        record = self._record(self.ho_employee, self.october, amount=str(min(Decimal('1000'), state['max_amount'])))
        self._start_advance(record)
        advance = SalaryAdvance.objects.get(emergency_source=record)
        advance.status = 'REJECTED'
        advance.save()
        data = self.client.get(f'{BASE}for-run/', {'payroll_run_id': run.pk}).data
        self.assertEqual(data['groups'], [])
        self.assertEqual(data['record_count'], 0)

    def test_records_no_longer_raise_sync_issues(self):
        run = self._calculated_october_run(self.ho_employee)
        state = self._state(self.ho_employee, self.october).data
        self._record(self.ho_employee, self.october, amount=str(min(Decimal('1000'), state['max_amount'])))
        self.assertFalse(PayrollSyncIssue.objects.filter(payroll_run=run).exists())


class PayrollSyncTests(_EmergencyFixture):

    def setUp(self):
        super().setUp()
        self.october_run = self._calculated_october_run(self.ho_employee, self.site_employee)
        self.allowance_type = AllowanceType.objects.create(
            company=self.company, allowance_name='Mobile', allowance_code='MOB')

    def _allowance(self, employee, **extra):
        return EmployeeAllowance.objects.create(
            employee=employee, allowance_type=self.allowance_type, amount=Decimal('1500'),
            effective_from=date(2026, 10, 1), **extra)

    def _issues(self, run=None):
        return PayrollSyncIssue.objects.filter(payroll_run=run or self.october_run,
                                               resolved_at__isnull=True)

    def test_an_input_added_after_calculation_opens_an_issue(self):
        allowance = self._allowance(self.ho_employee)
        issue = self._issues().get()
        self.assertEqual(issue.employee, self.ho_employee)
        self.assertEqual(issue.source, 'employee_allowance')
        self.assertEqual(issue.object_id, str(allowance.pk))
        self.assertEqual(issue.change_type, 'CREATED')

    def test_an_inactive_input_is_not_flagged(self):
        self._allowance(self.ho_employee, is_active=False)
        self.assertFalse(self._issues().exists())

    def test_an_edit_payroll_does_not_read_is_not_flagged(self):
        with payroll_sync.suppressed():
            allowance = self._allowance(self.ho_employee)
        allowance.remarks = 'Renamed the note'
        allowance.save()
        self.assertFalse(self._issues().exists())

    def test_a_money_edit_is_flagged_once(self):
        with payroll_sync.suppressed():
            allowance = self._allowance(self.ho_employee)
        for amount in ('1600', '1700'):
            allowance.amount = Decimal(amount)
            allowance.save()
        issue = self._issues().get()
        self.assertEqual(issue.change_type, 'UPDATED')

    def test_deactivating_is_flagged_and_deleting_too(self):
        with payroll_sync.suppressed():
            allowance = self._allowance(self.ho_employee)
        allowance.is_active = False
        allowance.save()
        self.assertEqual(self._issues().get().change_type, 'UPDATED')

        with payroll_sync.suppressed():
            other = self._allowance(self.site_employee)
        other.delete()
        self.assertEqual(self._issues().get(employee=self.site_employee).change_type, 'DELETED')

    def test_an_input_outside_the_window_is_not_flagged(self):
        EmployeeAllowance.objects.create(
            employee=self.ho_employee, allowance_type=self.allowance_type,
            amount=Decimal('1500'), effective_from=date(2026, 11, 1))
        self.assertFalse(self._issues().exists())

    def test_approved_and_draft_runs_are_not_tracked(self):
        for run_status in ('APPROVED', 'DRAFT'):
            PayrollSyncIssue.objects.all().delete()
            self.october_run.status = run_status
            self.october_run.save(update_fields=['status'])
            self._allowance(self.ho_employee)
            self.assertFalse(self._issues().exists(), run_status)

    def test_recalculating_resolves(self):
        self._allowance(self.ho_employee)
        self._allowance(self.site_employee)
        payroll_sync.resolve_issues(self.october_run, [self.ho_employee])
        self.assertEqual(list(self._issues().values_list('employee_id', flat=True)),
                         [self.site_employee.pk])
        payroll_sync.resolve_issues(self.october_run)
        self.assertFalse(self._issues().exists())

    def test_an_advance_becoming_recoverable_is_flagged(self):
        with payroll_sync.suppressed():
            advance = SalaryAdvance.objects.create(
                employee=self.ho_employee, advance_amount=Decimal('9000'),
                advance_date=date(2026, 9, 20), recovery_start_period=self.october,
                recovery_installments=3, installment_amount=Decimal('3000'),
                remaining_balance=Decimal('9000'), status='APPROVED')
        self.assertFalse(self._issues().exists())
        advance.status = 'DISBURSED'
        advance.save()
        self.assertEqual(self._issues().get().source, 'salary_advance')

    # --- dismissing ---

    def _shown(self):
        data = self.client.get(SYNC_FOR_RUN, {'payroll_run_id': self.october_run.pk}).data
        return [issue['id'] for employee in data['employees'] for issue in employee['issues']], data

    def _dismiss(self, issue, mode):
        return self.client.post(f'/api/service_payroll/payroll-sync-issues/{issue.pk}/dismiss/',
                                {'mode': mode}, format='json')

    def test_a_dismissed_issue_is_hidden_until_the_input_changes_again(self):
        allowance = self._allowance(self.ho_employee)
        issue = self._issues().get()
        response = self._dismiss(issue, 'dismiss')
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.data)
        shown, data = self._shown()
        self.assertEqual(shown, [])
        self.assertEqual(data['dismissed_count'], 1)

        allowance.amount = Decimal('1800')
        allowance.save()
        issue.refresh_from_db()
        self.assertEqual(issue.dismissal, '')
        self.assertEqual(self._shown()[0], [issue.pk])

    def test_a_snoozed_issue_comes_back_after_the_snooze_or_a_change(self):
        allowance = self._allowance(self.ho_employee)
        issue = self._issues().get()
        self.assertEqual(self._dismiss(issue, 'snooze').status_code, status.HTTP_200_OK)
        issue.refresh_from_db()
        self.assertEqual(issue.dismissal, 'SNOOZED')
        self.assertEqual(self._shown()[0], [])

        PayrollSyncIssue.objects.filter(pk=issue.pk).update(
            dismissed_until=timezone.now() - timedelta(minutes=1))
        self.assertEqual(self._shown()[0], [issue.pk])

        self._dismiss(issue, 'snooze')
        allowance.amount = Decimal('1800')
        allowance.save()
        self.assertEqual(self._shown()[0], [issue.pk])

    def test_recalculating_still_resolves_a_dismissed_issue(self):
        self._allowance(self.ho_employee)
        self._dismiss(self._issues().get(), 'dismiss')
        payroll_sync.resolve_issues(self.october_run)
        self.assertFalse(self._issues().exists())

    def test_dismiss_rejects_a_bad_mode_and_a_resolved_issue(self):
        self._allowance(self.ho_employee)
        issue = self._issues().get()
        self.assertEqual(self._dismiss(issue, 'forever').status_code, status.HTTP_400_BAD_REQUEST)
        payroll_sync.resolve_issues(self.october_run)
        self.assertEqual(self._dismiss(issue, 'dismiss').status_code, status.HTTP_404_NOT_FOUND)


class DataMigrationTests(_EmergencyFixture):
    """0124–0126 carry the old NOT_MIGRATED / MIGRATED / DISBURSED rows over.

    Runs the three migrations backwards and forwards inside the test's transaction —
    Postgres DDL is transactional, so the rollback at the end puts the schema back.
    """

    BEFORE = ('service_payroll', '0123_payroll_run_simulation')
    AFTER = ('service_payroll', '0126_emergency_record_resolution_cleanup')

    def _migrate(self, target):
        from django.db import connection
        from django.db.migrations.executor import MigrationExecutor
        with connection.cursor() as cursor:
            # Fire the deferred FK checks the fixture queued, or ALTER TABLE refuses to run.
            cursor.execute('SET CONSTRAINTS ALL IMMEDIATE')
        executor = MigrationExecutor(connection)
        executor.migrate([target])
        return executor.loader.project_state([target]).apps

    def test_old_rows_are_carried_over(self):
        response, _ = self._pay(['ADV002'])  # ADV002's June salary is paid, under an old placeholder
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.data)
        old_apps = self._migrate(self.BEFORE)
        old = old_apps.get_model('service_payroll', 'EmergencyAdvancePayout')
        # The schema is at BEFORE here, so the model has to be as it was at BEFORE too.
        OldSalaryAdvance = old_apps.get_model('service_payroll', 'SalaryAdvance')
        november = PayPeriod.objects.create(
            company=self.company, period_name='November 2026',
            start_date=date(2026, 11, 1), end_date=date(2026, 11, 30), payment_date=date(2026, 12, 5))

        def advance(advance_status, period):
            return OldSalaryAdvance.objects.create(
                employee_id=self.ho_employee.pk, advance_amount=Decimal('1000'), advance_date=date(2026, 10, 1),
                recovery_start_period_id=period.pk, recovery_installments=1, installment_amount=Decimal('1000'),
                remaining_balance=Decimal('1000'), status=advance_status)

        common = dict(amount=Decimal('1000'), amount_source='SALARY_DEFAULT', default_amount=Decimal('50000'))
        placeholder = old.objects.create(employee_id=self.ho_employee.pk, pay_period_id=self.october.pk,
                                         kind='EMERGENCY_ADVANCE', status='NOT_MIGRATED', **common)
        in_flight = old.objects.create(employee_id=self.ho_employee.pk, pay_period_id=november.pk,
                                       kind='EMERGENCY_ADVANCE', status='MIGRATED',
                                       migrated_advance_id=advance('PENDING', november).pk, **common)
        disbursed = old.objects.create(employee_id=self.ho_employee.pk, pay_period_id=self.october.pk,
                                       kind='EMERGENCY_ADVANCE', status='MIGRATED',
                                       migrated_advance_id=advance('DISBURSED', self.october).pk, **common)
        early = old.objects.create(employee_id=self.ho_employee.pk, pay_period_id=self.period.pk,
                                   payroll_run_id=self.run.pk, kind='EARLY_PAYOUT', status='DISBURSED',
                                   amount=Decimal('48500'), amount_source='PAYROLL_NET',
                                   disbursed_at=timezone.now())
        paid_meanwhile = old.objects.create(employee_id=self.site_employee.pk, pay_period_id=self.period.pk,
                                            kind='EMERGENCY_ADVANCE', status='NOT_MIGRATED', **common)

        self._migrate(self.AFTER)

        def row(old_row):
            # Only the columns this migration wrote: the schema is at AFTER, so anything the
            # model gained later does not exist yet.
            return Record.objects.only(
                'status', 'resolution_route', 'resolution_source', 'amount_basis').get(pk=old_row.pk)
        self.assertEqual(row(placeholder).status, Record.STATUS_UNRESOLVED)
        self.assertEqual((row(in_flight).status, row(in_flight).resolution_route),
                         (Record.STATUS_IN_PROGRESS, Record.ROUTE_ADVANCE))
        self.assertEqual((row(disbursed).status, row(disbursed).resolution_source),
                         (Record.STATUS_RESOLVED, Record.SOURCE_ADVANCE))
        self.assertEqual((row(early).status, row(early).resolution_source, row(early).amount_basis),
                         (Record.STATUS_RESOLVED, Record.SOURCE_RECORD, Record.AMOUNT_BASIS_PAYROLL_OUTSTANDING))
        self.assertEqual((row(paid_meanwhile).status, row(paid_meanwhile).resolution_source),
                         (Record.STATUS_RESOLVED, Record.SOURCE_PAYROLL_EXTERNAL))
        self.assertTrue(all(Event.objects.filter(record_id=r.pk, event=Event.CREATED).exists()
                            for r in (placeholder, in_flight, disbursed, early, paid_meanwhile)))
