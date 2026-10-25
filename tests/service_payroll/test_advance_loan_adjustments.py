"""
Loan installments HR skips or reduces so a salary advance fits the salary it is repaid from.

The fixture salary is 30,000 and the loan installment 5,000, so the projected net for the
recovery period is 25,000 until an adjustment changes the loan line.
"""
from decimal import Decimal
from types import SimpleNamespace

from service_payroll.models import SalaryAdvanceLoanAdjustment
from service_payroll.reports.base import recovery
from service_payroll.serializers import SalaryAdvanceSerializer
from service_payroll.utils.utils_salary_advance.utils_advance_headroom import (
    AdvanceHeadroom, headroom_for,
)
from service_payroll.utils.utils_salary_advance.utils_salary_advance_signatory_handler import (
    SalaryAdvanceSignatoryHandler,
)

from .test_advance_headroom import CAPPED, HeadroomTestCase


class LoanAdjustmentTestCase(HeadroomTestCase):

    def setUp(self):
        super().setUp()
        self.loan = self._loan(self.employee_a, amount='60000.00', installment='5000.00')

    def adjust(self, advance, amount, loan=None):
        return SalaryAdvanceLoanAdjustment.objects.create(
            advance=advance, loan=loan or self.loan, amount=Decimal(amount),
            scheduled_amount=Decimal('5000.00'),
        )

    def evaluate(self, **kwargs):
        return AdvanceHeadroom(self.employee_a, self.future, use_cache=False, **kwargs).evaluate()

    def loan_lines(self):
        run = self._payroll_run(self.future, [self.location_a], [self.employee_a])
        record = self._calculate(run, self.employee_a)
        return list(record.line_items.filter(line_item_type__startswith='MONTHLY-LOAN-')
                    .values_list('description', 'amount'))


class ProjectionTests(LoanAdjustmentTestCase):

    def test_the_loan_installment_comes_off_the_projected_net(self):
        self.assertEqual(self.evaluate()['headroom']['projected_net'], Decimal('25000.00'))

    def test_a_skipped_installment_leaves_the_whole_salary(self):
        headroom = self.evaluate(loan_adjustments={self.loan.pk: Decimal('0')})['headroom']
        self.assertEqual(headroom['projected_net'], Decimal('30000.00'))
        self.assertEqual(headroom['max_requestable'], Decimal('30000'))

    def test_a_reduced_installment_replaces_the_scheduled_one(self):
        headroom = self.evaluate(loan_adjustments={self.loan.pk: Decimal('2000')})['headroom']
        self.assertEqual(headroom['projected_net'], Decimal('28000.00'))

    def test_the_loans_are_listed_with_their_installment_and_adjustment(self):
        loans = self.evaluate(loan_adjustments={self.loan.pk: Decimal('0')})['headroom']['loans']
        self.assertEqual(len(loans), 1)
        self.assertEqual(loans[0]['id'], self.loan.pk)
        self.assertEqual(loans[0]['scheduled_amount'], Decimal('5000.00'))
        self.assertEqual(loans[0]['adjusted_amount'], Decimal('0'))

    def test_a_saved_draft_is_projected_with_its_own_adjustments(self):
        draft = self.advance('28000.00', status='DRAFT')
        self.adjust(draft, '0')
        headroom = self.evaluate(exclude_pk=draft.pk)['headroom']
        self.assertEqual(headroom['projected_net'], Decimal('30000.00'))

    def test_the_employee_endpoint_sees_saved_adjustments_but_cannot_send_any(self):
        draft = self.advance('28000.00', status='DRAFT')
        self.adjust(draft, '0')
        evaluation = headroom_for(self.employee_a, self.future.pk, draft.pk)
        self.assertEqual(evaluation['headroom']['projected_net'], Decimal('30000.00'))


class PayrollTests(LoanAdjustmentTestCase):

    def test_an_approved_advance_skips_the_installment_in_payroll(self):
        self.adjust(self.advance('20000.00', status='APPROVED'), '0')
        self.assertEqual(self.loan_lines(), [])

    def test_a_reduced_installment_is_deducted_and_named(self):
        advance = self.advance('20000.00', status='DISBURSED')
        self.adjust(advance, '1500')
        [(description, amount)] = self.loan_lines()
        self.assertEqual(amount, Decimal('1500.00'))
        self.assertIn(f'salary advance #{advance.pk}', description)

    def test_pending_and_rejected_advances_change_nothing(self):
        self.adjust(self.advance('20000.00', status='PENDING'), '0')
        self.adjust(self.advance('20000.00', status='REJECTED'), '0')
        [(_, amount)] = self.loan_lines()
        self.assertEqual(amount, Decimal('5000.00'))

    def test_an_advance_for_another_period_changes_nothing(self):
        self.adjust(self.advance('20000.00', status='APPROVED', period=self.later), '0')
        [(_, amount)] = self.loan_lines()
        self.assertEqual(amount, Decimal('5000.00'))

    def test_the_lower_of_two_adjustments_wins(self):
        self.adjust(self.advance('1000.00', status='APPROVED'), '3000')
        self.adjust(self.advance('1000.00', status='APPROVED'), '1000')
        [(_, amount)] = self.loan_lines()
        self.assertEqual(amount, Decimal('1000.00'))

    def test_a_skip_is_attributed_to_the_loan_not_counted_as_missed(self):
        self.adjust(self.advance('20000.00', status='APPROVED'), '0')
        pending = self.advance('1000.00', status='PENDING')
        other = self._loan(self.employee_a, amount='10000.00', installment='1000.00')
        self.adjust(pending, '0', loan=other)

        skips = recovery.skipped_employee_ids_by_period(self.company)[self.future.pk]

        self.assertIn(recovery.loan_skip_key(self.loan.pk), skips)
        self.assertNotIn(recovery.loan_skip_key(other.pk), skips)
        self.assertNotIn(self.employee_a.pk, skips)


class SerializerTests(LoanAdjustmentTestCase):

    def serializer(self, allow, instance=None, **data):
        payload = {
            'employee': self.employee_a.employee_id,
            'advance_amount': '28000.00',
            'advance_date': '2026-01-01',
            'recovery_start_period': self.future.pk,
            'recovery_installments': 1,
            'reason': 'Medical',
            **data,
        }
        request = SimpleNamespace(data=payload, user=SimpleNamespace(
            username=self.employee_a.employee_id, is_authenticated=True))
        context = {'request': request}
        if allow:
            context['allow_loan_adjustments'] = True
        return SalaryAdvanceSerializer(instance=instance, data=payload, partial=instance is not None,
                                       context=context)

    def test_hr_may_skip_a_loan_to_fit_the_advance(self):
        serializer = self.serializer(True, loan_adjustments=[{'loan': self.loan.pk, 'amount': '0'}])
        self.assertTrue(serializer.is_valid(), serializer.errors)
        advance = serializer.save()
        row = advance.loan_adjustments.get()
        self.assertEqual(row.amount, Decimal('0.00'))
        self.assertEqual(row.scheduled_amount, Decimal('5000.00'))

    def test_without_the_skip_the_same_advance_is_refused(self):
        serializer = self.serializer(True)
        self.assertFalse(serializer.is_valid())
        self.assertIn('advance_amount', serializer.errors)

    def test_an_employee_cannot_adjust_loans(self):
        serializer = self.serializer(False, loan_adjustments=[{'loan': self.loan.pk, 'amount': '0'}])
        self.assertFalse(serializer.is_valid())
        self.assertIn('loan_adjustments', serializer.errors)

    def test_only_the_employees_own_loans_can_be_adjusted(self):
        theirs = self._loan(self.employee_b)
        serializer = self.serializer(True, loan_adjustments=[{'loan': theirs.pk, 'amount': '0'}])
        self.assertFalse(serializer.is_valid())
        self.assertIn('loan_adjustments', serializer.errors)

    def test_an_edit_without_the_field_keeps_what_hr_saved(self):
        draft = self.advance('28000.00', status='DRAFT')
        self.adjust(draft, '0')
        serializer = self.serializer(False, instance=draft, remarks='edited')
        self.assertTrue(serializer.is_valid(), serializer.errors)
        serializer.save()
        self.assertEqual(draft.loan_adjustments.count(), 1)

    def test_an_empty_list_clears_them(self):
        draft = self.advance('20000.00', status='DRAFT')
        self.adjust(draft, '0')
        serializer = self.serializer(True, instance=draft, advance_amount='20000.00',
                                     loan_adjustments=[])
        self.assertTrue(serializer.is_valid(), serializer.errors)
        serializer.save()
        self.assertEqual(draft.loan_adjustments.count(), 0)

    def test_the_adjustments_are_read_back(self):
        draft = self.advance('28000.00', status='DRAFT')
        self.adjust(draft, '0')
        data = SalaryAdvanceSerializer(draft, context={'request': None}).data
        self.assertEqual(data['loan_adjustments'][0]['loan'], self.loan.pk)


@CAPPED
class ApprovalTests(LoanAdjustmentTestCase):

    def test_approval_rechecks_with_the_saved_adjustment(self):
        advance = self.advance('28000.00', status='PENDING')
        self.assertIsNotNone(SalaryAdvanceSignatoryHandler._headroom_refusal(advance))
        self.adjust(advance, '0')
        self.assertIsNone(SalaryAdvanceSignatoryHandler._headroom_refusal(advance))
