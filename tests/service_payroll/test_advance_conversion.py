"""
Advances against a period whose payroll is already approved, and one open request per period.

**Conversion.** An advance requested before its period's payroll run, but not paid out by the
time the run is approved, can no longer be disbursed and recovered from that run. It is
converted instead: what is left of it is paid through payroll disbursement as part of the
employee's approved salary, and the advance closes (CONVERTED, or DISBURSED for a part that
had already been paid out). Reversing the run's payments puts the advance back.

**Same period.** An employee may hold advances in several periods, but only one request per
period that is not yet paid out - advance, early-payout request or emergency record.

Fixture: the June 2026 run is APPROVED and ADV001 is owed 48,500.
"""
from decimal import Decimal
from unittest import mock

from rest_framework import status

from service_payroll.models import (
    EmergencyAdvancePayout, PayrollPaymentCollection, PayrollRecord, PayrollRecordPayment,
    SalaryAdvance,
)
from service_payroll.serializers import SalaryAdvanceListSerializer, SalaryAdvanceSerializer
from service_payroll.utils.utils_payroll.utils_payroll_disbursement import PayrollDisbursementUtils
from service_payroll.utils.utils_salary_advance.utils_advance_conversion import conversion_state
from service_payroll.utils.utils_salary_advance.utils_advance_same_period import (
    same_period_conflict,
)

from .test_advance_partial_disbursement import _PartialAdvanceFixture
from .test_partial_disbursement import POST, _erp_answer

BASE = '/api/service_payroll/salary-advances/'


class _ConversionFixture(_PartialAdvanceFixture):

    def setUp(self):
        super().setUp()
        self._approve_run()  # the partial fixture finalises it; conversion needs it approved

    def _convert(self, advance, **extra):
        body = {'payment_date': '2026-07-05', 'disbursement': {'method': 'BANK'}, **extra}
        with mock.patch(POST, side_effect=_erp_answer) as post:
            response = self.client.post(f'{BASE}{advance.pk}/convert-to-salary-payment/',
                                        body, format='json')
        return response, post

    def _convert_ok(self, advance, **extra):
        response, post = self._convert(advance, **extra)
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.data)
        advance.refresh_from_db()
        return response, post

    def _payroll_record(self, employee=None):
        return PayrollRecord.objects.get(payroll_run=self.run, employee=employee or self.ho_employee)


class ConversionTests(_ConversionFixture):

    def test_disbursing_is_refused_and_points_to_conversion(self):
        advance = self._advance('APPROVED')
        response = self._disburse(advance, '4000')
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST, response.data)
        self.assertIn('Convert it to a salary payment', response.data['error'])

    def test_state_offers_the_whole_advance(self):
        state = conversion_state(self._advance('APPROVED'))
        self.assertTrue(state['available'])
        self.assertEqual(state['amount'], Decimal('10000.00'))
        self.assertEqual(state['outstanding'], Decimal('48500.00'))
        self.assertEqual(state['run']['period'], 'June 2026')

    def test_converting_pays_it_as_part_of_the_salary(self):
        advance = self._advance('APPROVED')

        response, post = self._convert_ok(advance)

        self.assertEqual(advance.status, 'CONVERTED')
        self.assertEqual(advance.converted_amount, Decimal('10000.00'))
        self.assertEqual(advance.remaining_balance, Decimal('0.00'))
        record = self._payroll_record()
        self.assertEqual(record.amount_paid, Decimal('10000.00'))
        self.assertFalse(record.is_paid)
        # One payroll disbursement voucher, for the advance's amount.
        rows = [row for call in post.call_args_list for row in call.args[0]['employees']]
        self.assertEqual([(r['employee_id'], r['net_salary']) for r in rows], [('ADV001', '10000.00')])
        payment = PayrollRecordPayment.objects.get(payroll_run=self.run)
        self.assertEqual(advance.converted_payment, payment)
        self.assertEqual(response.data['payment_id'], payment.pk)

    def test_a_converted_advance_is_never_recovered(self):
        advance = self._advance('APPROVED')
        self._convert_ok(advance)
        self.assertEqual(self._deduction(advance, self.october), Decimal('0.00'))

    def test_the_rest_of_the_salary_can_still_be_paid(self):
        advance = self._advance('APPROVED')
        self._convert_ok(advance)

        response, _ = self._pay(['ADV001'])

        self.assertEqual(response.status_code, status.HTTP_200_OK, response.data)
        record = self._payroll_record()
        self.assertTrue(record.is_paid)
        self.assertEqual(record.amount_paid, Decimal('48500.00'))

    def test_a_part_disbursed_advance_converts_only_its_remainder(self):
        advance = self._advance('APPROVED')
        self.run.status = 'FINALIZED'
        self.run.save(update_fields=['status'])
        self._disburse_ok(advance, '4000')
        self._approve_run()

        self._convert_ok(advance)

        self.assertEqual(advance.status, 'DISBURSED')
        self.assertEqual(advance.advance_amount, Decimal('4000.00'))
        self.assertEqual(advance.converted_amount, Decimal('6000.00'))
        # What was paid out as an advance is still recovered, from a later period.
        self.assertEqual(self._deduction(advance, self.october), Decimal('4000.00'))
        self.assertEqual(self._payroll_record().amount_paid, Decimal('6000.00'))

    def test_capped_at_what_the_salary_still_owes(self):
        self._pay(['ADV001'], {'ADV001': '45000'})
        advance = self._advance('APPROVED')

        response, _ = self._convert_ok(advance)

        self.assertEqual(response.data['converted_amount'], '3500.00')
        self.assertEqual(response.data['left_on_advance'], '6500.00')
        self.assertTrue(self._payroll_record().is_paid)
        self.assertEqual(advance.status, 'APPROVED')
        self.assertEqual(advance.advance_amount, Decimal('6500.00'))

    def test_refused_before_the_payroll_is_approved(self):
        self.run.status = 'FINALIZED'
        self.run.save(update_fields=['status'])
        advance = self._advance('APPROVED')
        response, post = self._convert(advance)
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST, response.data)
        post.assert_not_called()

    def test_refused_once_the_salary_is_paid(self):
        advance = self._advance('APPROVED')
        self._pay(['ADV001'])
        response, post = self._convert(advance)
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST, response.data)
        post.assert_not_called()

    def test_refused_for_an_advance_not_yet_approved(self):
        advance = self._advance('PENDING')
        response, _ = self._convert(advance)
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    def test_erp_refusal_leaves_everything_as_it_was(self):
        from service_payroll.utils._utils_erp_accounting.utils_erp_accounting_client import (
            ERPAccountingError,
        )
        advance = self._advance('APPROVED')
        with mock.patch(POST, side_effect=ERPAccountingError('ERP down')):
            response = self.client.post(f'{BASE}{advance.pk}/convert-to-salary-payment/',
                                        {'disbursement': {'method': 'BANK'}}, format='json')
        self.assertGreaterEqual(response.status_code, 400)
        advance.refresh_from_db()
        self.assertEqual(advance.status, 'APPROVED')
        self.assertFalse(PayrollRecordPayment.objects.filter(payroll_run=self.run).exists())

    def test_serializers_expose_the_conversion(self):
        advance = self._advance('APPROVED')

        detail = self.client.get(f'{BASE}{advance.pk}/fetch-advance/', {'company_id': self.company.pk})
        self.assertEqual(detail.status_code, status.HTTP_200_OK, detail.data)
        self.assertTrue(detail.data['conversion']['available'])

        # The list endpoint scopes by working location, which this fixture does not set.
        row = SalaryAdvanceListSerializer(advance).data
        self.assertEqual(row['conversion']['amount'], '10000.00')

    def test_closed_advances_carry_no_conversion(self):
        advance = self._advance('DISBURSED')
        self.assertIsNone(SalaryAdvanceListSerializer(advance).data['conversion'])


class ReversalTests(_ConversionFixture):

    def test_reversing_the_payments_puts_the_advance_back(self):
        advance = self._advance('APPROVED')
        self._convert_ok(advance)

        PayrollDisbursementUtils.reverse_payments(self.run)

        advance.refresh_from_db()
        self.assertEqual(advance.status, 'APPROVED')
        self.assertEqual(advance.advance_amount, Decimal('10000.00'))
        self.assertIsNone(advance.converted_payment)
        self.assertEqual(advance.converted_amount, Decimal('0.00'))

    def test_a_part_disbursed_one_returns_to_partially_disbursed(self):
        advance = self._advance('APPROVED')
        self.run.status = 'FINALIZED'
        self.run.save(update_fields=['status'])
        self._disburse_ok(advance, '4000')
        self._approve_run()
        self._convert_ok(advance)

        PayrollDisbursementUtils.reverse_payments(self.run)

        advance.refresh_from_db()
        self.assertEqual(advance.status, 'PARTIALLY_DISBURSED')
        self.assertEqual(advance.advance_amount, Decimal('10000.00'))
        self.assertEqual(advance.remaining_balance, Decimal('4000.00'))

    def test_reconverting_after_reversal_does_not_double_count(self):
        advance = self._advance('APPROVED')
        self._convert_ok(advance)
        PayrollDisbursementUtils.reverse_payments(self.run)
        PayrollRecord.objects.filter(payroll_run=self.run).update(amount_paid=0, is_paid=False)

        self._convert_ok(advance)

        self.assertEqual(advance.status, 'CONVERTED')
        self.assertEqual(advance.converted_amount, Decimal('10000.00'))
        self.assertEqual(PayrollRecordPayment.objects.filter(
            payroll_run=self.run, status=PayrollRecordPayment.STATUS_POSTED).count(), 1)


class LinkedEmergencyRecordTests(_ConversionFixture):

    def test_a_linked_emergency_record_resolves_through_payroll(self):
        advance = self._advance('APPROVED')
        record = EmergencyAdvancePayout.objects.create(
            employee=self.ho_employee, pay_period=self.period, amount=Decimal('10000.00'),
            reason='Hospital', salary_advance=advance,
            status=EmergencyAdvancePayout.STATUS_IN_PROGRESS,
            resolution_route=EmergencyAdvancePayout.ROUTE_ADVANCE)

        self._convert_ok(advance)

        record.refresh_from_db()
        self.assertEqual(record.status, EmergencyAdvancePayout.STATUS_RESOLVED)
        self.assertEqual(record.resolution_route, EmergencyAdvancePayout.ROUTE_PAYROLL)
        self.assertEqual(record.payroll_payment, advance.converted_payment)


class SamePeriodRuleTests(_PartialAdvanceFixture):
    """One not-yet-disbursed request per employee per period."""

    def _validate(self, period, employee=None, amount='1000', context=None):
        serializer = SalaryAdvanceSerializer(data={
            'employee': (employee or self.ho_employee).employee_id,
            'advance_amount': amount, 'advance_date': '2026-06-01',
            'recovery_start_period': period.pk, 'recovery_installments': 1,
            'reason': 'Need',
        }, context={'request': mock.Mock(data={}, user=self.user), **(context or {})})
        serializer.is_valid()
        return serializer.errors.get('recovery_start_period')

    def test_each_open_status_blocks_the_same_period(self):
        for status_value in ('DRAFT', 'PENDING', 'APPROVED', 'PARTIALLY_DISBURSED'):
            with self.subTest(status=status_value):
                advance = self._advance(status_value, period=self.october)
                message = same_period_conflict(self.ho_employee, self.october)
                self.assertIn(f'Advance #{advance.pk}', message)
                advance.delete()

    def test_a_disbursed_or_closed_advance_does_not_block(self):
        for status_value in ('DISBURSED', 'RECOVERED', 'REJECTED', 'CANCELLED', 'CONVERTED'):
            with self.subTest(status=status_value):
                advance = self._advance(status_value, period=self.october)
                self.assertIsNone(same_period_conflict(self.ho_employee, self.october))
                advance.delete()

    def test_a_pending_advance_in_another_period_no_longer_blocks(self):
        self._advance('PENDING', period=self.period)
        self.assertIsNone(same_period_conflict(self.ho_employee, self.october))

    def test_another_employee_does_not_block(self):
        self._advance('PENDING', period=self.october, employee=self.site_employee)
        self.assertIsNone(same_period_conflict(self.ho_employee, self.october))

    def test_an_open_early_payout_request_blocks_its_period(self):
        PayrollPaymentCollection.objects.create(
            payroll_run=self.run, employee=self.ho_employee, status='PENDING')
        self.assertIn('early salary payout', same_period_conflict(self.ho_employee, self.period))

    def test_an_open_emergency_record_blocks_but_not_its_own_advance(self):
        record = EmergencyAdvancePayout.objects.create(
            employee=self.ho_employee, pay_period=self.october, amount=Decimal('1000'),
            reason='Need')
        self.assertIn('Emergency record', same_period_conflict(self.ho_employee, self.october))
        self.assertIsNone(same_period_conflict(self.ho_employee, self.october,
                                               exclude_record_pk=record.pk))

    def test_the_serializer_refuses_the_same_period(self):
        self._advance('PENDING', period=self.october)
        self.assertIsNotNone(self._validate(self.october))

    def test_the_serializer_allows_another_period(self):
        self._advance('PENDING', period=self.october)
        error = self._validate(self.period)
        # June may be refused for its own reasons (its payroll is approved), never this one.
        self.assertFalse(error and any('per pay period' in str(e) for e in error))

    def test_editing_an_advance_without_moving_its_period_is_not_blocked_by_itself(self):
        advance = self._advance('DRAFT', period=self.october)
        serializer = SalaryAdvanceSerializer(advance, data={'reason': 'Updated'}, partial=True,
                                             context={'request': mock.Mock(data={}, user=self.user)})
        serializer.is_valid()
        errors = [str(e) for e in serializer.errors.get('recovery_start_period', [])]
        self.assertFalse(any('per pay period' in e for e in errors), errors)
