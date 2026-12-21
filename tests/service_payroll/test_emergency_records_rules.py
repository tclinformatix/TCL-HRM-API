"""
Emergency records next to salary advances, above the predicted maximum, and in bulk.

* **Alongside an advance.** A not-yet-disbursed advance for the same period no longer blocks a
  record: the record takes it over, approves it on the spot and sets its amount.
* **Blocked only when the salary is paid** - disbursed in full (or another record open for
  it). An advance for the period already paid out is a warning: the rest of the limit can
  still be asked for. The headroom and settled-period blocks are warnings too.
* **Approved by the final signatory.** The approval an emergency makes is put in the name of
  the last layer of the salary advance chain (the managing director); the trail names who
  raised it. Without ERP's answer it falls back to the person raising it.
* **No approval workflow** for the advance a record raises (see test_emergency_advance_payout).
* **Above the cap**, confirmed: the advance is raised and disbursed regardless of the caps,
  recovered whole from the next salary with the shortfall carried forward. On the payroll
  route the salary is paid in full and the rest becomes an approved advance recovered from
  the next period; the record resolves once both are paid.
* **Bulk**: several employees and periods at once, previewed, then all or nothing.
* **Notifications** to the people who pay, once per create.

Fixture (_EmergencyFixture): June 2026 run APPROVED, ADV001 owed 48,500, ADV002 owed 92,500;
October 2026 has no run, basic salary 50,000.
"""
from decimal import Decimal
from io import StringIO
from unittest import mock

from django.core.management import call_command
from rest_framework import status

from service_payroll.models import (
    EmergencyAdvancePayout as Record, EmergencyAdvancePayoutEvent as Event, PayPeriod,
    PayrollRecord, SalaryAdvance,
)
from service_payroll.utils.utils_emergency_advance_payout import rules
from service_payroll.utils.utils_payroll.utils_payroll import PayrollUtils
from service_payroll.utils.utils_salary_advance.utils_salary_advance_signatory_handler import (
    SalaryAdvanceSignatoryHandler,
)

from .test_advance_partial_disbursement import CLIENT, _single_answer
from employee.models import EmployeeBasicInformation
from signatory_bridge.client import ERPSignatoryError

from .test_emergency_advance_payout import BASE, _EmergencyFixture

NOTIFY = 'service_payroll.utils.utils_emergency_advance_payout.rules.notify_disbursers'
DELETE_APPROVALS = 'signatory_bridge.client.ERPSignatoryClient.delete_approvals'


class _Fixture(_EmergencyFixture):

    def _advance(self, status_value, period=None, amount='10000.00', employee=None):
        return SalaryAdvance.objects.create(
            employee=employee or self.ho_employee, advance_amount=Decimal(amount),
            advance_date=self.period.start_date, recovery_start_period=period or self.october,
            recovery_installments=1, installment_amount=Decimal(amount),
            remaining_balance=Decimal(amount), status=status_value)

    def _create(self, employee, period, **extra):
        with mock.patch(NOTIFY):
            return super()._create(employee, period, **extra)

    def _disburse_advance(self, advance, **extra):
        body = {'company_id': self.company.pk, 'payment_method': 'CASH', **extra}
        with mock.patch(f'{CLIENT}.post_advance_disbursement', side_effect=_single_answer):
            return self.client.post(f'/api/service_payroll/salary-advances/{advance.pk}/disburse/',
                                    body, format='json')

    def _cap(self, employee, period):
        return Decimal(str(self._state(employee, period).data['cap']))


class AdoptionTests(_Fixture):

    def test_a_pending_advance_no_longer_blocks_and_is_offered_for_adoption(self):
        advance = self._advance('PENDING')
        state = self._state(self.ho_employee, self.october).data
        self.assertIsNone(state['blocked_reason'])
        self.assertEqual(state['route'], 'ADVANCE')
        self.assertEqual(state['adopt_advance']['id'], advance.pk)
        # The amount starts from what the employee applied for, and says so.
        self.assertEqual(Decimal(str(state['suggested_amount'])), Decimal('10000.00'))
        self.assertEqual(state['suggested_from'], 'ADVANCE')

    def test_without_an_application_the_suggestion_is_the_predicted_maximum(self):
        state = self._state(self.ho_employee, self.october).data
        self.assertIsNone(state['suggested_from'])
        self.assertEqual(Decimal(str(state['suggested_amount'])), Decimal(str(state['cap'])))

    def test_creating_takes_it_over_and_approves_it_without_the_workflow(self):
        advance = self._advance('PENDING')
        with mock.patch(DELETE_APPROVALS) as withdraw:
            record = self._record(self.ho_employee, self.october, amount='12000')
        withdraw.assert_called_once_with('salary_advance', advance.pk)
        advance.refresh_from_db()
        record.refresh_from_db()
        self.assertEqual(record.salary_advance, advance)
        self.assertEqual((advance.status, advance.advance_amount), ('APPROVED', Decimal('12000.00')))
        self.assertEqual(record.status, Record.STATUS_IN_PROGRESS)
        events = self._events(record)
        self.assertIn(Event.ADVANCE_ADOPTED, events)
        self.assertIn(Event.APPROVAL_SKIPPED, events)

    def test_a_draft_is_approved_with_nothing_sent_to_erp(self):
        advance = self._advance('DRAFT')
        with mock.patch(DELETE_APPROVALS) as withdraw:
            self._record(self.ho_employee, self.october, amount='10000')
        withdraw.assert_not_called()
        advance.refresh_from_db()
        self.assertEqual(advance.status, 'APPROVED')

    def test_an_approved_advance_is_linked_as_it_is(self):
        advance = self._advance('APPROVED')
        record = self._record(self.ho_employee, self.october, amount='10000')
        self.assertEqual(record.salary_advance, advance)
        self.assertNotIn(Event.APPROVAL_SKIPPED, self._events(record))

    def test_withdrawing_from_erp_failing_still_approves_and_says_so(self):
        advance = self._advance('PENDING')
        with mock.patch(DELETE_APPROVALS, side_effect=RuntimeError('layer signed')):
            record = self._record(self.ho_employee, self.october, amount='10000')
        advance.refresh_from_db()
        self.assertEqual(advance.status, 'APPROVED')
        skipped = Event.objects.get(record=record, event=Event.APPROVAL_SKIPPED)
        self.assertIn('could not be withdrawn', skipped.message)

    def test_cannot_record_less_than_already_paid_out(self):
        advance = self._advance('PARTIALLY_DISBURSED')
        SalaryAdvance.objects.filter(pk=advance.pk).update(disbursed_amount=Decimal('6000'))
        response = self._create(self.ho_employee, self.october, amount='5000')
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST, response.data)
        self.assertIn('already paid out', response.data['error'])

    def test_another_employees_advance_is_not_adopted(self):
        self._advance('PENDING', employee=self.site_employee)
        self.assertIsNone(self._state(self.ho_employee, self.october).data['adopt_advance'])

    def test_an_advance_owned_by_an_open_record_is_not_adopted_twice(self):
        advance = self._advance('APPROVED')
        record = self._record(self.ho_employee, self.october, amount='10000')
        self.assertEqual(rules.adoptable_advance(self.ho_employee, self.october), None)
        self.assertEqual(rules.adoptable_advance(self.ho_employee, self.october,
                                                 exclude_record_id=record.pk), advance)


class BlockRuleTests(_Fixture):

    def test_a_paid_salary_blocks(self):
        self._pay(['ADV001'])
        self.assertIn('already been paid', self._state(self.ho_employee, self.period).data['blocked_reason'])

    def test_a_disbursed_advance_for_the_period_only_warns(self):
        """The rest of the limit is still there to ask for (an employee with 1,989 left)."""
        advance = self._advance('DISBURSED')
        with mock.patch(
            'service_payroll.utils.utils_salary_advance.utils_advance_headroom.headroom_for',
            return_value={'headroom': {'max_requestable': '1989.00'}, 'reason': None},
        ):
            data = self._state(self.ho_employee, self.october).data
        self.assertIsNone(data['blocked_reason'])
        self.assertEqual(data['route'], 'ADVANCE')
        self.assertIsNone(data['adopt_advance'])
        self.assertEqual(Decimal(str(data['cap'])), Decimal('1989.00'))
        self.assertEqual(Decimal(str(data['suggested_amount'])), Decimal('1989.00'))
        self.assertTrue(any(f'#{advance.pk}' in w and 'already disbursed' in w
                            for w in data['warnings']), data['warnings'])

    def test_the_headroom_counts_the_disbursed_advance(self):
        before = self._cap(self.ho_employee, self.october)
        self._advance('DISBURSED', amount='5000.00')
        self.assertEqual(self._cap(self.ho_employee, self.october), before - Decimal('5000.00'))

    def test_the_rest_is_raised_as_a_further_advance(self):
        disbursed = self._advance('DISBURSED', amount='5000.00')
        record = self._record(self.ho_employee, self.october, amount='1000')
        self.assertIsNone(record.salary_advance)

        response, _ = self._start_advance(record)

        self.assertEqual(response.status_code, status.HTTP_201_CREATED, response.data)
        record.refresh_from_db()
        further = record.salary_advance
        self.assertNotEqual(further.pk, disbursed.pk)
        self.assertEqual((further.status, further.advance_amount, further.recovery_start_period_id),
                         ('APPROVED', Decimal('1000.00'), self.october.pk))
        disbursed.refresh_from_db()
        self.assertEqual(disbursed.status, 'DISBURSED')

    def test_an_open_record_still_blocks(self):
        record = self._record(self.ho_employee, self.october, amount='1000')
        data = self._state(self.ho_employee, self.october).data
        self.assertEqual(data['existing_record_id'], record.pk)

    def test_a_used_up_limit_still_allows_recording(self):
        with mock.patch(
            'service_payroll.utils.utils_salary_advance.utils_advance_headroom.headroom_for',
            return_value={'headroom': {'max_requestable': '0'}, 'reason': None},
        ):
            data = self._state(self.ho_employee, self.october).data
        self.assertIsNone(data['blocked_reason'])
        self.assertEqual(data['route'], 'ADVANCE')
        self.assertTrue(any('already used' in w for w in data['warnings']))

    def test_an_unknown_limit_still_allows_recording(self):
        with mock.patch(
            'service_payroll.utils.utils_salary_advance.utils_advance_headroom.headroom_for',
            return_value={'headroom': None, 'reason': 'No salary structure.'},
        ):
            data = self._state(self.ho_employee, self.october).data
        self.assertIsNone(data['blocked_reason'])
        self.assertIsNone(data['cap'])
        self.assertTrue(any('No salary structure' in w for w in data['warnings']))


class OverCapTests(_Fixture):

    def test_above_the_cap_needs_confirmation(self):
        cap = self._cap(self.ho_employee, self.october)
        response = self._create(self.ho_employee, self.october, amount=str(cap + 1000))
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST, response.data)
        self.assertEqual(response.data['code'], 'over_cap')
        self.assertFalse(Record.objects.exists())

    def test_confirmed_it_is_recorded_and_flagged(self):
        cap = self._cap(self.ho_employee, self.october)
        record = self._record(self.ho_employee, self.october, amount=str(cap + 1000),
                              acknowledge_over_cap=True)
        self.assertTrue(record.over_cap_acknowledged)
        self.assertEqual(record.suggested_amount, cap)

    def test_its_advance_is_raised_and_disbursed_past_the_caps(self):
        cap = self._cap(self.ho_employee, self.october)
        record = self._record(self.ho_employee, self.october, amount=str(cap + 15000),
                              acknowledge_over_cap=True)
        response, _ = self._start_advance(record)
        self.assertEqual(response.status_code, status.HTTP_201_CREATED, response.data)
        record.refresh_from_db()
        advance = record.salary_advance
        self.assertEqual(advance.advance_amount, cap + 15000)

        disbursed = self._disburse_advance(advance)
        self.assertEqual(disbursed.status_code, status.HTTP_201_CREATED, disbursed.data)
        advance.refresh_from_db()
        record.refresh_from_db()
        self.assertEqual(advance.status, 'DISBURSED')
        self.assertEqual(record.status, Record.STATUS_RESOLVED)

    def test_an_unconfirmed_advance_of_the_same_size_is_still_refused(self):
        cap = self._cap(self.ho_employee, self.october)
        advance = self._advance('APPROVED', amount=str(cap + 15000))
        response = self._disburse_advance(advance)
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST, response.data)

    def test_payroll_recovers_the_whole_advance_and_carries_the_rest_forward(self):
        advance = self._advance('DISBURSED', amount='80000')
        deduction = PayrollUtils._calculate_advance_deductions(
            employee=self.ho_employee, pay_period=self.october)['advance_deductions']
        self.assertEqual(deduction, Decimal('80000.00'))

        from service_payroll.utils.utils_payroll.calculation.waterfall import (
            WaterfallState, apply_stage,
        )
        state = WaterfallState(net_salary=Decimal('50000'))
        apply_stage([{'description': 'Advance', 'amount': '80000', 'advance': advance}], state)
        self.assertEqual(state.net_salary, Decimal('0'))
        self.assertEqual(state.total_deductions, Decimal('50000'))
        self.assertEqual(sum(state.outstanding.values()), Decimal('30000'))

    def test_editing_above_the_cap_needs_confirmation_too(self):
        cap = self._cap(self.ho_employee, self.october)
        record = self._record(self.ho_employee, self.october, amount='1000')
        response = self.client.patch(f'{BASE}{record.pk}/update/', {'amount': str(cap + 1)}, format='json')
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST, response.data)
        response = self.client.patch(f'{BASE}{record.pk}/update/',
                                     {'amount': str(cap + 1), 'acknowledge_over_cap': True}, format='json')
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.data)
        record.refresh_from_db()
        self.assertTrue(record.over_cap_acknowledged)


class PayrollExcessTests(_Fixture):
    """ADV001 is owed 48,500 of an approved June salary; the record is for 60,000."""

    def _excess_record(self):
        return self._record(self.ho_employee, self.period, amount='60000', acknowledge_over_cap=True)

    def test_the_state_names_where_the_excess_is_recovered(self):
        data = self._state(self.ho_employee, self.period).data
        self.assertEqual(data['route'], 'PAYROLL')
        self.assertEqual(data['excess_recovery_period']['id'], self.october.pk)

    def test_the_next_step_says_the_excess_goes_out_as_an_advance(self):
        record = self._excess_record()
        hint = self.client.get(f'{BASE}{record.pk}/fetch/').data['resolution']['next_action']['hint']
        self.assertIn('11,500.00 above the salary', hint)
        self.assertIn('October 2026', hint)

    def test_paying_it_pays_the_salary_and_raises_the_rest_as_an_advance(self):
        record = self._excess_record()

        response, post = self._resolve_payroll(record, amount='60000')

        self.assertEqual(response.status_code, status.HTTP_200_OK, response.data)
        payroll = PayrollRecord.objects.get(payroll_run=self.run, employee=self.ho_employee)
        self.assertTrue(payroll.is_paid)
        record.refresh_from_db()
        excess = record.excess_advance
        self.assertEqual((excess.status, excess.advance_amount, excess.recovery_start_period_id),
                         ('APPROVED', Decimal('11500.00'), self.october.pk))
        self.assertEqual(record.status, Record.STATUS_IN_PROGRESS)
        self.assertEqual(response.data['resolution']['next_action']['key'], 'DISBURSE_ADVANCE')
        self.assertIn(Event.EXCESS_ADVANCE, self._events(record))
        # One payroll voucher for the salary only.
        rows = [row for call in post.call_args_list for row in call.args[0]['employees']]
        self.assertEqual([r['net_salary'] for r in rows], ['48500.00'])

    def test_paying_the_salary_in_full_from_the_screen_raises_the_confirmed_rest(self):
        # The disbursement modal sends only the salary owed; the record's confirmed amount
        # decides the excess.
        record = self._excess_record()

        response, _post = self._resolve_payroll(record, amounts={'ADV001': '48500.00'})

        self.assertEqual(response.status_code, status.HTTP_200_OK, response.data)
        record.refresh_from_db()
        self.assertEqual(record.excess_advance.advance_amount, Decimal('11500.00'))
        self.assertEqual(record.status, Record.STATUS_IN_PROGRESS)

    def test_paying_part_of_the_salary_raises_no_excess(self):
        record = self._excess_record()

        response, _post = self._resolve_payroll(record, amounts={'ADV001': '20000.00'})

        self.assertEqual(response.status_code, status.HTTP_200_OK, response.data)
        record.refresh_from_db()
        self.assertIsNone(record.excess_advance)

    def test_disbursing_the_excess_resolves_the_record(self):
        record = self._excess_record()
        self._resolve_payroll(record, amount='60000')
        record.refresh_from_db()

        response = self._disburse_advance(record.excess_advance)

        self.assertEqual(response.status_code, status.HTTP_201_CREATED, response.data)
        record.refresh_from_db()
        self.assertEqual(record.status, Record.STATUS_RESOLVED)
        self.assertEqual(record.resolution_route, Record.ROUTE_PAYROLL)
        # The resolved record shows both legs: the salary payment and the advance for the rest.
        detail = self.client.get(f'{BASE}{record.pk}/fetch/').data
        self.assertEqual(detail['resolution']['advance']['id'], record.excess_advance_id)

    def test_without_confirmation_more_than_the_salary_is_refused(self):
        record = self._record(self.ho_employee, self.period, amount='10000')
        response, post = self._resolve_payroll(record, amount='60000')
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST, response.data)
        post.assert_not_called()

    def test_an_erp_refusal_leaves_no_excess_advance(self):
        from service_payroll.utils._utils_erp_accounting.utils_erp_accounting_client import (
            ERPAccountingError,
        )
        from .test_partial_disbursement import POST
        record = self._excess_record()
        with mock.patch(POST, side_effect=ERPAccountingError('ERP down')):
            response = self.client.post(f'{BASE}{record.pk}/resolve/payroll/', {
                'payment_date': '2026-07-05', 'amount': '60000',
                'disbursement': {'method': 'BANK'}}, format='json')
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST, response.data)
        record.refresh_from_db()
        self.assertIsNone(record.excess_advance_id)
        self.assertFalse(SalaryAdvance.objects.filter(employee=self.ho_employee).exists())

    def test_the_list_says_the_excess_is_next(self):
        record = self._excess_record()
        self._resolve_payroll(record, amount='60000')
        rows = self.client.get(f'{BASE}fetch-all/', {'company_id': self.company.pk}).data['results']
        row = next(r for r in rows if r['id'] == record.pk)
        self.assertEqual(row['next_action']['key'], 'DISBURSE_ADVANCE')
        self.assertEqual(row['excess_advance_status'], 'APPROVED')


class BulkCreateTests(_Fixture):

    def _bulk(self, rows, preview=False, **extra):
        body = {'company_id': self.company.pk, 'rows': rows, 'reason': 'Flood relief', **extra}
        url = f'{BASE}bulk-create/' + ('?preview=true' if preview else '')
        with mock.patch(NOTIFY) as notify, self.captureOnCommitCallbacks(execute=True):
            response = self.client.post(url, body, format='json')
        return response, notify

    def test_preview_reports_each_row_and_saves_nothing(self):
        response, notify = self._bulk([
            {'employee': 'ADV001', 'pay_period': self.period.pk, 'amount': '1000'},
            {'employee': 'ADV001', 'pay_period': self.october.pk},
        ], preview=True)
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.data)
        rows = response.data['rows']
        self.assertEqual([r['route'] for r in rows], ['PAYROLL', 'ADVANCE'])
        self.assertTrue(response.data['ok'])
        self.assertFalse(Record.objects.exists())
        notify.assert_not_called()

    def test_preview_flags_a_blocked_row(self):
        self._pay(['ADV002'])
        response, _ = self._bulk([
            {'employee': 'ADV001', 'pay_period': self.period.pk, 'amount': '1000'},
            {'employee': 'ADV002', 'pay_period': self.period.pk, 'amount': '1000'},
        ], preview=True)
        self.assertFalse(response.data['ok'])
        self.assertIn('already been paid', response.data['rows'][1]['blocked_reason'])

    def test_several_employees_and_periods_are_recorded_together(self):
        response, notify = self._bulk([
            {'employee': 'ADV001', 'pay_period': self.period.pk, 'amount': '1000'},
            {'employee': 'ADV001', 'pay_period': self.october.pk, 'amount': '2000'},
            {'employee': 'ADV002', 'pay_period': self.period.pk, 'amount': '3000', 'reason': 'Own reason'},
        ])
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.data)
        self.assertEqual(response.data['count'], 3)
        self.assertEqual(response.data['total'], '6000.00')
        records = Record.objects.order_by('pk')
        self.assertEqual([r.reason for r in records], ['Flood relief', 'Flood relief', 'Own reason'])
        notify.assert_called_once()
        self.assertEqual(len(notify.call_args.args[0]), 3)

    def test_one_bad_row_records_none(self):
        self._pay(['ADV002'])
        response, notify = self._bulk([
            {'employee': 'ADV001', 'pay_period': self.period.pk, 'amount': '1000'},
            {'employee': 'ADV002', 'pay_period': self.period.pk, 'amount': '1000'},
        ])
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST, response.data)
        self.assertEqual([r['index'] for r in response.data['rows']], [1])
        self.assertFalse(Record.objects.exists())
        notify.assert_not_called()

    def test_an_over_cap_row_needs_its_own_confirmation(self):
        cap = self._cap(self.ho_employee, self.october)
        response, _ = self._bulk([{'employee': 'ADV001', 'pay_period': self.october.pk,
                                   'amount': str(cap + 1)}])
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        response, _ = self._bulk([{'employee': 'ADV001', 'pay_period': self.october.pk,
                                   'amount': str(cap + 1), 'acknowledge_over_cap': True}])
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.data)

    def test_repeated_rows_and_empty_lists_are_refused(self):
        response, _ = self._bulk([
            {'employee': 'ADV001', 'pay_period': self.period.pk},
            {'employee': 'ADV001', 'pay_period': self.period.pk},
        ])
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        response, _ = self._bulk([])
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)


class NotificationTests(_Fixture):

    def test_a_create_notifies_after_commit(self):
        with mock.patch(NOTIFY) as notify, self.captureOnCommitCallbacks(execute=True):
            response = self.client.post(f'{BASE}create/', {
                'company_id': self.company.pk, 'employee': 'ADV001', 'pay_period': self.period.pk,
                'amount': '1000', 'reason': 'Hospital'}, format='json')
        self.assertEqual(response.status_code, status.HTTP_201_CREATED, response.data)
        notify.assert_called_once()
        self.assertEqual(notify.call_args.args[0][0].pk, response.data['id'])

    def test_recipients_are_the_disbursers_of_the_company_minus_the_actor(self):
        record = self._record(self.ho_employee, self.period, amount='1000')
        payer = mock.Mock(username='PAYER')
        creator = mock.Mock(username='ADVTEST')
        with mock.patch('manage_permissions.utils.util_manage_permission.ManagePermission.'
                        'get_users_with_permission', return_value=[payer, creator]) as lookup, \
                mock.patch('notification.utils.service.notification_service.send_to_multiple_users') as send, \
                mock.patch('notification.utils.service.notification_service.create_notification') as create:
            users = rules.notify_disbursers([record], actor=record.created_by)
        self.assertEqual(users, [payer])
        self.assertEqual(lookup.call_args.kwargs['company_id'], self.company.pk)
        send.assert_called_once()
        self.assertIn('Emergency payout recorded', create.call_args.kwargs['title'])

    def test_a_notification_failure_never_breaks_the_create(self):
        record = self._record(self.ho_employee, self.period, amount='1000')
        with mock.patch('notification.utils.service.notification_service.create_notification',
                        side_effect=RuntimeError('push down')):
            self.assertIsNone(rules.notify_disbursers([record]))


REPORT = '/api/service_payroll/salary-advances/reports/emergency-payout-register'


class EmergencyReportTests(_Fixture):

    def _preview(self, **params):
        response = self.client.get(f'{REPORT}/preview/', {'company_id': self.company.pk, **params})
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.data)
        return response.data

    @staticmethod
    def _rows(data):
        table = next(s for s in data['sections'] if s.get('header') == 'Emergency Records')
        return table['rows']

    def setUp(self):
        super().setUp()
        self.paid = self._record(self.ho_employee, self.period, amount='10000')
        self._resolve_payroll(self.paid)
        cap = self._cap(self.site_employee, self.october)
        self.over = self._record(self.site_employee, self.october, amount=str(cap + 500),
                                 acknowledge_over_cap=True)

    def test_lists_every_record_with_paid_and_over_cap(self):
        rows = {r['record']: r for r in self._rows(self._preview())}
        self.assertEqual(set(rows), {f'#{self.paid.pk}', f'#{self.over.pk}'})
        self.assertEqual(Decimal(str(rows[f'#{self.paid.pk}']['paid'])), Decimal('10000'))
        self.assertEqual(Decimal(str(rows[f'#{self.over.pk}']['over_cap'])), Decimal('500'))

    def test_filters_by_status_route_period_and_employee(self):
        self.assertEqual(len(self._rows(self._preview(status='RESOLVED'))), 1)
        self.assertEqual(len(self._rows(self._preview(route='PAYROLL'))), 1)
        self.assertEqual(len(self._rows(self._preview(pay_period_id=self.october.pk))), 1)
        self.assertEqual(len(self._rows(self._preview(employee_id='ADV002'))), 1)
        self.assertEqual(len(self._rows(self._preview(search='ADV001'))), 1)

    def test_date_range_reads_the_chosen_basis(self):
        from django.utils import timezone
        today = timezone.localdate().isoformat()
        self.assertEqual(len(self._rows(self._preview(date_from=today, date_to=today))), 2)
        self.assertEqual(len(self._rows(self._preview(date_basis='resolved', date_from=today))), 1)
        self.assertEqual(len(self._rows(self._preview(date_to='2000-01-01'))), 0)

    def test_a_reversed_range_is_refused(self):
        response = self.client.get(f'{REPORT}/preview/', {
            'company_id': self.company.pk, 'date_from': '2026-02-01', 'date_to': '2026-01-01'})
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    def test_pdf_and_excel_render(self):
        pdf = self.client.get(f'{REPORT}/pdf/', {'company_id': self.company.pk})
        self.assertEqual(pdf.status_code, status.HTTP_200_OK)
        self.assertEqual(pdf['Content-Type'], 'application/pdf')
        xlsx = self.client.get(f'{REPORT}/excel/', {'company_id': self.company.pk})
        self.assertEqual(xlsx.status_code, status.HTTP_200_OK)

    def test_it_is_in_the_advance_report_catalogue(self):
        data = self.client.get('/api/service_payroll/salary-advances/reports/catalogue/list/').data
        slugs = [r['slug'] for g in data['groups'] for r in g['reports']]
        self.assertIn('emergency-payout-register', slugs)
        utils = self.client.get('/api/service_payroll/salary-advances/reports/catalogue/utils/').data
        self.assertEqual({o['id'] for o in utils['emergency_routes']}, {'PAYROLL', 'ADVANCE'})


class NeedsAdvanceCountTests(_Fixture):
    """A record for a period with no payroll yet needs an advance; the SQL filter once read the
    missing payroll as NULL and dropped it from the count, the filter and the banners."""

    def test_a_period_without_payroll_counts_as_needing_an_advance(self):
        record = self._record(self.ho_employee, self.october, amount='5000')
        summary = self.client.get(f'{BASE}summary/', {'company_id': self.company.pk}).data
        self.assertEqual(summary['needs_advance'], 1)
        listed = self.client.get(f'{BASE}fetch-all/', {'company_id': self.company.pk,
                                                       'next_action': 'START_ADVANCE'}).data
        self.assertEqual([row['id'] for row in listed['results']], [record.pk])


class _FinalSignatoryFixture(_Fixture):

    def setUp(self):
        super().setUp()
        self.md = EmployeeBasicInformation.objects.create(
            employee_id='MD001', employee_first_name='Managing', employee_last_name='Director',
            employee_company=self.company, employee_status='Active',
            employee_salary_location=self.head_office)

    def _record_and_raise(self):
        record = self._record(self.ho_employee, self.october, amount='1000')
        response, _ = self._start_advance(record)
        self.assertEqual(response.status_code, status.HTTP_201_CREATED, response.data)
        record.refresh_from_db()
        return record


class FinalSignatoryApprovalTests(_FinalSignatoryFixture):
    """The approval an emergency makes stands on the managing director's authority: it is
    recorded against the last layer of the salary advance chain, not the person raising it."""

    def test_a_raised_advance_is_approved_by_the_final_signatory(self):
        self.final_signatories.return_value = ['MD001']
        record = self._record_and_raise()

        self.assertEqual(record.salary_advance.approved_by, self.md)
        self.final_signatories.assert_called_with('salary_advance', self.company.pk)
        skipped = Event.objects.get(record=record, event=Event.APPROVAL_SKIPPED)
        self.assertEqual(skipped.actor, self.md)
        self.assertIn('Managing Director (final signatory)', skipped.message)
        self.assertIn('raised by Payroll Officer', skipped.message)
        self.assertEqual(skipped.payload['raised_by'], 'ADVTEST')
        detail = self.client.get(f'{BASE}{record.pk}/fetch/').data
        approval = next(e for e in detail['events'] if e['event'] == Event.APPROVAL_SKIPPED)
        self.assertEqual(approval['actor'], 'Managing Director')

    def test_the_first_known_signatory_is_used(self):
        self.final_signatories.return_value = ['NOBODY', 'MD001']
        record = self._record_and_raise()
        self.assertEqual(record.salary_advance.approved_by, self.md)

    def test_an_adopted_advance_is_approved_by_the_final_signatory(self):
        self.final_signatories.return_value = ['MD001']
        advance = self._advance('PENDING')
        with mock.patch(DELETE_APPROVALS):
            self._record(self.ho_employee, self.october, amount='10000')
        advance.refresh_from_db()
        self.assertEqual((advance.status, advance.approved_by), ('APPROVED', self.md))

    def test_erp_failing_falls_back_to_the_actor_and_says_so(self):
        self.final_signatories.side_effect = ERPSignatoryError('ERP down')
        record = self._record_and_raise()

        self.assertEqual(record.salary_advance.approved_by.employee_id, 'ADVTEST')
        skipped = Event.objects.get(record=record, event=Event.APPROVAL_SKIPPED)
        self.assertEqual(skipped.actor.employee_id, 'ADVTEST')
        self.assertIn('final signatory could not be resolved', skipped.message)

    def test_no_chain_or_an_unknown_signatory_falls_back_to_the_actor(self):
        for answer in ([], ['NOBODY']):
            with self.subTest(answer=answer):
                self.final_signatories.return_value = answer
                self.assertIsNone(rules.final_approver(self.company.pk))

    def test_the_excess_advance_is_approved_by_the_final_signatory(self):
        self.final_signatories.return_value = ['MD001']
        record = self._record(self.ho_employee, self.period, amount='60000', acknowledge_over_cap=True)

        response, _ = self._resolve_payroll(record, amount='60000')

        self.assertEqual(response.status_code, status.HTTP_200_OK, response.data)
        record.refresh_from_db()
        self.assertEqual(record.excess_advance.approved_by, self.md)
        excess = Event.objects.get(record=record, event=Event.EXCESS_ADVANCE)
        self.assertIn('Managing Director', excess.message)


IMPORT = 'signatory_bridge.client.ERPSignatoryClient.import_approvals'


class EmergencyChainTests(_FinalSignatoryFixture):
    """ERP holds an approved layer for an emergency advance, so the final signatory can reject
    it; the record can then be corrected and raise another."""

    def setUp(self):
        super().setUp()
        self.final_signatories.return_value = ['MD001']
        self.handler = SalaryAdvanceSignatoryHandler()
        notify = mock.patch.object(SalaryAdvanceSignatoryHandler, '_notify_decision')
        notify.start()
        self.addCleanup(notify.stop)

    def _assert_imported(self, imported, advance):
        imported.assert_called_once()
        self.assertEqual(imported.call_args.args, ('salary_advance', advance.pk, self.company.pk))
        self.assertEqual(imported.call_args.kwargs['status'], 'approved')
        layer, = imported.call_args.kwargs['layers']
        self.assertEqual((layer['sequence'], layer['status'], layer['approver_employee_ids']),
                         (1, 'Approved', ['MD001']))
        self.assertNotIn('action_at', layer)
        self.assertNotIn('action_by_employee_id', layer)

    def test_raising_records_the_approval_in_erp(self):
        with mock.patch(IMPORT) as imported, self.captureOnCommitCallbacks(execute=True):
            record = self._record_and_raise()
        self._assert_imported(imported, record.salary_advance)

    def test_adopting_records_the_approval_in_erp(self):
        advance = self._advance('DRAFT')
        with mock.patch(IMPORT) as imported, self.captureOnCommitCallbacks(execute=True):
            self._record(self.ho_employee, self.october, amount='10000')
        self._assert_imported(imported, advance)

    def test_the_excess_advance_records_the_approval_in_erp(self):
        record = self._record(self.ho_employee, self.period, amount='60000', acknowledge_over_cap=True)
        with mock.patch(IMPORT) as imported, \
                mock.patch('django.db.transaction.on_commit', side_effect=lambda fn, **kw: None) as hook:
            response, _ = self._resolve_payroll(record, amount='60000')
            self.assertEqual(response.status_code, status.HTTP_200_OK, response.data)
            for call in hook.call_args_list:
                if 'schedule_emergency_chain' in call.args[0].__qualname__:
                    call.args[0]()
        record.refresh_from_db()
        self._assert_imported(imported, record.excess_advance)

    def test_erp_failing_leaves_the_advance_approved(self):
        with mock.patch(IMPORT, side_effect=ERPSignatoryError('ERP down')), \
                self.captureOnCommitCallbacks(execute=True):
            record = self._record_and_raise()
        self.assertEqual(record.salary_advance.status, 'APPROVED')

    def test_an_existing_chain_is_left_alone(self):
        record = self._record_and_raise()
        with mock.patch(IMPORT, side_effect=ERPSignatoryError('Approvals already exist for this task')):
            self.assertTrue(rules.push_emergency_chain(record.salary_advance))

    def test_a_voided_advance_can_be_rejected_corrected_and_raised_again(self):
        record = self._record_and_raise()
        first = record.salary_advance
        response = self._disburse_advance(first)
        self.assertEqual(response.status_code, status.HTTP_201_CREATED, response.data)
        self.assertIn('Void', self.handler.rejection_refusal(first.pk))
        with mock.patch(f'{CLIENT}.reverse_voucher', return_value={'outcome': 'reversed'}):
            response = self.client.post(
                f'/api/service_payroll/salary-advances/{response.data["disbursement_id"]}'
                '/void-disbursement/', {'reason': 'Wrong amount'}, format='json')
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.data)

        self.assertIsNone(self.handler.rejection_refusal(first.pk))
        self.handler.on_rejected(first.pk, {'actor': 'MD001'})
        record.refresh_from_db()
        self.assertEqual(record.status, Record.STATUS_UNRESOLVED)
        self.assertTrue(self.client.get(f'{BASE}{record.pk}/fetch/').data['can_edit'])
        self.assertIsNone(rules.reapproval_refusal(SalaryAdvance.objects.get(pk=first.pk)))

        response = self.client.patch(f'{BASE}{record.pk}/update/', {'amount': '800'}, format='json')
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.data)
        self.assertIn('edited', self.handler.approval_refusal(first.pk))

        response, _ = self._start_advance(record)
        self.assertEqual(response.status_code, status.HTTP_201_CREATED, response.data)
        record.refresh_from_db()
        second = record.salary_advance
        self.assertNotEqual(second.pk, first.pk)
        self.assertEqual((second.status, second.advance_amount), ('APPROVED', Decimal('800.00')))

        self.assertIn('another advance', self.handler.approval_refusal(first.pk))
        self.handler.on_approved(first.pk, {'actor': 'MD001'})
        first.refresh_from_db()
        self.assertEqual(first.status, 'REJECTED')

        self.assertEqual(self._disburse_advance(second).status_code, status.HTTP_201_CREATED)
        record.refresh_from_db()
        self.assertEqual(record.status, Record.STATUS_RESOLVED)
        # Still refused once nothing is open for the period any more.
        self.assertIn('another advance', self.handler.approval_refusal(first.pk))

    def test_the_backfill_writes_only_with_apply(self):
        record = self._record_and_raise()
        self._advance('APPROVED', employee=self.site_employee)  # no emergency: left out
        with mock.patch(IMPORT) as imported:
            call_command('backfill_emergency_signatories', stdout=StringIO())
            imported.assert_not_called()
            call_command('backfill_emergency_signatories', '--apply', stdout=StringIO())
        self._assert_imported(imported, record.salary_advance)
