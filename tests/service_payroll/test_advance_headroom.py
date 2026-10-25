"""
Salary advances: repaid from one period, capped by basic salary and projected net pay.

The fixture salary is 30,000. The recovery period is in the future, so every working day of
it is assumed worked and the projected net is the full salary unless a test deducts from it.
"""
from datetime import date
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import patch

from django.test import override_settings

from mess_fooding.models import MessFooding, MessFoodingDebited, MessFoodingHeader
from service_payroll.models import PayPeriod, SalaryAdvance
from service_payroll.serializers import SalaryAdvanceSerializer
from service_payroll.utils._utils_erp_accounting.utils_disbursement import (
    AdvanceDisbursementUtilsBase,
)
from service_payroll.utils.utils_payroll import net_pay_projection as projection
from service_payroll.utils.utils_payroll.utils_payroll import PayrollUtils
from service_payroll.utils.utils_salary_advance.utils_advance_headroom import (
    BINDING_BASIC, BINDING_NET, AdvanceHeadroom, is_capped_advance,
)
from service_payroll.utils.utils_salary_advance.utils_salary_advance_signatory_handler import (
    SalaryAdvanceSignatoryHandler,
)

from .test_payroll_calculation import PayrollEngineTestCase

#: Every single-installment advance is in scope, whenever it was created.
CAPPED = override_settings(SALARY_ADVANCE_CAPS_EFFECTIVE_FROM=None)


class HeadroomTestCase(PayrollEngineTestCase):

    def setUp(self):
        super().setUp()
        self.future = PayPeriod.objects.create(
            company=self.company, period_name='March 2031', start_date=date(2031, 3, 1),
            end_date=date(2031, 3, 31), payment_date=date(2031, 4, 5), status='OPEN',
        )
        self.later = PayPeriod.objects.create(
            company=self.company, period_name='April 2031', start_date=date(2031, 4, 1),
            end_date=date(2031, 4, 30), payment_date=date(2031, 5, 5), status='OPEN',
        )

    def advance(self, amount, status='PENDING', period=None, installments=1):
        amount = Decimal(amount)
        return SalaryAdvance.objects.create(
            employee=self.employee_a, advance_amount=amount, advance_date=date(2026, 1, 1),
            recovery_start_period=period or self.future, recovery_installments=installments,
            remaining_balance=amount, status=status,
        )

    def headroom(self, exclude=None):
        return AdvanceHeadroom(self.employee_a, self.future, exclude_pk=exclude,
                               use_cache=False).evaluate()['headroom']

    def draft_mess(self, amount):
        mess = MessFooding.objects.create(company=self.company, location=self.location_a)
        header = MessFoodingHeader.objects.create(mess_fooding=mess, pay_period=self.future,
                                                  status='DRAFT')
        MessFoodingDebited.objects.create(mess_fooding_header=header, employee=self.employee_a,
                                          date=self.future.start_date, amount=Decimal(amount))


class CapTests(HeadroomTestCase):

    def test_a_clean_slate_may_advance_the_whole_basic(self):
        headroom = self.headroom()
        self.assertEqual(headroom['basic_cap'], Decimal('30000.00'))
        self.assertEqual(headroom['projected_net'], Decimal('30000.00'))
        self.assertEqual(headroom['max_requestable'], Decimal('30000'))

    def test_open_advances_repaid_from_the_same_period_count_against_basic(self):
        self.advance('10000.00', status='DISBURSED')

        headroom = self.headroom()

        self.assertEqual(headroom['same_period_advances'], Decimal('10000.00'))
        self.assertEqual(headroom['basic_headroom'], Decimal('20000.00'))

    def test_advances_repaid_from_another_period_do_not_count_against_basic(self):
        """They are settled from their own salary; this one is untouched by them."""
        self.advance('10000.00', status='APPROVED', period=self.later)
        self.advance('7000.00', status='DISBURSED', period=self.later)

        headroom = self.headroom()

        self.assertEqual(headroom['same_period_advances'], Decimal('0.00'))
        self.assertEqual(headroom['max_requestable'], Decimal('30000'))

    def test_a_legacy_instalment_advance_counts_one_instalment_against_basic(self):
        self.advance('9000.00', status='APPROVED', installments=3)
        self.assertEqual(self.headroom()['same_period_advances'], Decimal('3000.00'))

    def test_projected_net_binds_when_deductions_eat_into_it(self):
        self.draft_mess('4500.00')

        headroom = self.headroom()

        self.assertEqual(headroom['projected_net'], Decimal('25500.00'))
        self.assertEqual(headroom['max_requestable'], Decimal('25500'))
        self.assertEqual(headroom['binding_constraint'], BINDING_NET)

    def test_advances_the_engine_cannot_see_yet_reserve_the_same_salary(self):
        self.draft_mess('4500.00')
        self.advance('8000.00', status='PENDING')

        headroom = self.headroom()

        self.assertEqual(headroom['pending_same_period_advances'], Decimal('8000.00'))
        self.assertEqual(headroom['net_cap'], Decimal('17500.00'))
        self.assertEqual(headroom['max_requestable'], Decimal('17500'))

    def test_an_edited_draft_does_not_count_against_itself(self):
        draft = self.advance('12000.00', status='PENDING')
        self.assertEqual(self.headroom()['max_requestable'], Decimal('18000'))
        self.assertEqual(self.headroom(exclude=draft.pk)['max_requestable'], Decimal('30000'))

    def test_refusal_names_the_binding_cap(self):
        self.advance('10000.00', status='APPROVED')
        evaluation = AdvanceHeadroom(self.employee_a, self.future, use_cache=False).evaluate()

        self.assertIsNone(AdvanceHeadroom.refusal_message(evaluation, '20000'))
        message = AdvanceHeadroom.refusal_message(evaluation, '20001')
        self.assertIn('basic salary', message)


class SerializerTests(HeadroomTestCase):

    def serializer(self, **data):
        payload = {
            'employee': self.employee_a.employee_id,
            'advance_amount': '5000.00',
            'advance_date': '2026-01-01',
            'recovery_start_period': self.future.pk,
            'recovery_installments': 1,
            'reason': 'Medical',
            **data,
        }
        request = SimpleNamespace(data=payload, user=SimpleNamespace(
            username=self.employee_a.employee_id, is_authenticated=True))
        return SalaryAdvanceSerializer(data=payload, context={'request': request})

    def test_within_both_caps_is_valid(self):
        serializer = self.serializer()
        self.assertTrue(serializer.is_valid(), serializer.errors)
        self.assertEqual(serializer.validated_data['recovery_installments'], 1)

    def test_instalments_are_refused(self):
        serializer = self.serializer(recovery_installments=3)
        self.assertFalse(serializer.is_valid())
        self.assertIn('recovery_installments', serializer.errors)

    def test_more_than_basic_is_refused(self):
        serializer = self.serializer(advance_amount='30001.00')
        self.assertFalse(serializer.is_valid())
        self.assertIn('advance_amount', serializer.errors)

    def test_more_than_projected_net_is_refused(self):
        self.draft_mess('4500.00')
        serializer = self.serializer(advance_amount='26000.00')
        self.assertFalse(serializer.is_valid())
        self.assertIn('projected net salary', str(serializer.errors['advance_amount']))

    def test_no_salary_structure_is_refused_on_the_period(self):
        self.employee_a.salary_assignments.all().delete()
        serializer = self.serializer()
        self.assertFalse(serializer.is_valid())
        self.assertIn('recovery_start_period', serializer.errors)


@CAPPED
class ApprovalAndDisbursementTests(HeadroomTestCase):

    def test_approval_refuses_an_advance_above_the_caps(self):
        self.draft_mess('4500.00')
        advance = self.advance('26000.00')
        self.assertIn('projected net salary',
                      SalaryAdvanceSignatoryHandler._headroom_refusal(advance))

    def test_approval_allows_an_advance_within_the_caps(self):
        advance = self.advance('20000.00')
        self.assertIsNone(SalaryAdvanceSignatoryHandler._headroom_refusal(advance))

    def test_approval_fails_open_when_the_projection_raises(self):
        advance = self.advance('99999.00')
        with patch.object(AdvanceHeadroom, 'evaluate', side_effect=RuntimeError('boom')):
            self.assertIsNone(SalaryAdvanceSignatoryHandler._headroom_refusal(advance))

    def test_approval_fails_open_when_the_projection_reports_an_error(self):
        advance = self.advance('99999.00')
        broken = {'scenario': projection.ERROR, 'reason': 'try again', 'headroom': None}
        with patch.object(AdvanceHeadroom, 'evaluate', return_value=broken):
            self.assertIsNone(SalaryAdvanceSignatoryHandler._headroom_refusal(advance))

    def test_approval_is_not_blocked_by_a_period_that_has_moved_on(self):
        """Not a cap question: the period closed since submission, or the salary changed."""
        advance = self.advance('1000.00')
        self.employee_a.salary_assignments.all().delete()
        self.assertIsNone(SalaryAdvanceSignatoryHandler._headroom_refusal(advance))

    def test_legacy_instalment_advances_are_not_rechecked(self):
        advance = self.advance('99999.00', installments=3)
        self.assertFalse(is_capped_advance(advance))
        self.assertIsNone(SalaryAdvanceSignatoryHandler._headroom_refusal(advance))

    def test_disbursement_checks_basic_only(self):
        from rest_framework.exceptions import ValidationError

        self.draft_mess('4500.00')
        within_basic = self.advance('28000.00', status='APPROVED')  # above net, within basic
        AdvanceDisbursementUtilsBase.assert_disbursable(None, within_basic)

        self.advance('5000.00', status='DISBURSED')
        with self.assertRaises(ValidationError):
            AdvanceDisbursementUtilsBase.assert_disbursable(None, within_basic)


class CutoverTests(HeadroomTestCase):

    @override_settings(SALARY_ADVANCE_CAPS_EFFECTIVE_FROM=None)
    def test_without_a_cutover_every_single_period_advance_is_capped(self):
        self.assertTrue(is_capped_advance(self.advance('100.00')))

    def test_advances_raised_before_the_cutover_keep_the_old_rules(self):
        from django.utils import timezone
        with override_settings(SALARY_ADVANCE_CAPS_EFFECTIVE_FROM=timezone.now()
                               + timezone.timedelta(days=1)):
            self.assertFalse(is_capped_advance(self.advance('100.00')))


class SinglePeriodRecoveryTests(HeadroomTestCase):
    """The engine's recovery rule: legacy instalments untouched, new advances in one go."""

    def legacy(self):
        return SalaryAdvance.objects.create(
            employee=self.employee_a, advance_amount=Decimal('3000.00'),
            advance_date=date(2024, 12, 1), recovery_start_period=self.period_jan,
            recovery_installments=3, remaining_balance=Decimal('3000.00'), status='DISBURSED',
        )

    def single(self):
        return SalaryAdvance.objects.create(
            employee=self.employee_a, advance_amount=Decimal('3000.00'),
            advance_date=date(2024, 12, 1), recovery_start_period=self.period_jan,
            recovery_installments=1, remaining_balance=Decimal('3000.00'), status='DISBURSED',
        )

    def test_legacy_instalment_advance_recovers_one_instalment_in_a_real_run(self):
        self.legacy()
        run = self._payroll_run(self.period_jan, [self.location_a], [self.employee_a])
        record = self._calculate(run, self.employee_a)
        self.assertEqual(record.advance_deductions, {'Advance Recovery': 1000.0})

    @CAPPED
    def test_single_period_advance_recovers_in_full_in_a_real_run(self):
        self.single()
        run = self._payroll_run(self.period_jan, [self.location_a], [self.employee_a])
        record = self._calculate(run, self.employee_a)
        self.assertEqual(record.advance_deductions, {'Advance Recovery': 3000.0})

    @CAPPED
    def test_bi_weekly_payroll_no_longer_splits_a_single_period_advance(self):
        self.settings.payroll_frequency = 'BI_WEEKLY'
        self.settings.save()
        legacy, single = self.legacy(), self.single()

        self.assertEqual(PayrollUtils._calculate_monthly_advance_deduction(legacy, self.period_jan),
                         Decimal('500'))
        self.assertEqual(PayrollUtils._calculate_monthly_advance_deduction(single, self.period_jan),
                         Decimal('3000'))
