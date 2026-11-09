"""
Carried-forward deductions HR leaves out of an advance's limit check.

The fixture salary is 30,000 with nothing else due, so the projected net for the recovery
period is 30,000 less whatever arrears it collects. Skipping changes that projection and
nothing a real payroll run does.
"""
from datetime import date
from decimal import Decimal
from types import SimpleNamespace

from service_payroll.models import (
    OutstandingDeductions, OutstandingDeductionsSystemGenerated, PayPeriod, PayrollRecord,
    PayrollRecordSystemGenerated,
)
from service_payroll.serializers import SalaryAdvanceSerializer
from service_payroll.utils.utils_salary_advance.utils_advance_headroom import (
    AdvanceHeadroom, headroom_for,
)

from .test_advance_headroom import HeadroomTestCase

ADVANCE_KEY = 'Outstanding Advance Recovery'
TAX_KEY = 'Outstanding Monthly Tax Deduction From Salary'
MESS_KEY = 'Outstanding Mess Fooding'
ARREARS_PREFIX = 'MONTHLY-OUTSTANDING-'


class OutstandingSkipTestCase(HeadroomTestCase):

    def setUp(self):
        super().setUp()
        self.jan = self._period('January 2031', 1)
        self.feb = self._period('February 2031', 2)

    def _period(self, name, month):
        return PayPeriod.objects.create(
            company=self.company, period_name=name, start_date=date(2031, month, 1),
            end_date=date(2031, month, 28), payment_date=date(2031, month, 28), status='OPEN',
        )

    def raise_arrears(self, period, outstanding_map, sources=None):
        """Arrears raised by an earlier run, on both copies, as the engine writes them."""
        run = self._payroll_run(period, [self.location_a], [self.employee_a], period.period_name)
        total = sum(Decimal(str(amount)) for amount in outstanding_map.values())
        rows = []
        for model, record_model in ((OutstandingDeductions, PayrollRecord),
                                    (OutstandingDeductionsSystemGenerated,
                                     PayrollRecordSystemGenerated)):
            record = record_model.objects.create(payroll_run=run, employee=self.employee_a)
            rows.append(model.objects.create(
                employee=self.employee_a, payroll_run=run, payroll_record=record,
                total_outstanding=total, outstanding=dict(outstanding_map),
                outstanding_sources=dict(sources or {}),
            ))
        return rows[0]

    def save_skips(self, advance, *items):
        advance.skipped_outstandings = [
            {'run': row.payroll_run_id, 'key': key, 'source': source}
            for row, key, source in items
        ]
        advance.save(update_fields=['skipped_outstandings'])

    def evaluate(self, **kwargs):
        return AdvanceHeadroom(self.employee_a, self.future, use_cache=False, **kwargs).evaluate()

    def calculate(self):
        run = self._payroll_run(self.future, [self.location_a], [self.employee_a])
        record = self._calculate(run, self.employee_a)
        lines = record.line_items.filter(line_item_type__startswith=ARREARS_PREFIX)
        return record, sorted(lines.values_list('amount', flat=True))

    def two_advances_in_one_period(self):
        """One category, one row, two debts."""
        first = self.advance('3000.00', status='DISBURSED', period=self.feb)
        second = self.advance('2000.00', status='DISBURSED', period=self.feb)
        row = self.raise_arrears(self.feb, {ADVANCE_KEY: 5000.0}, {ADVANCE_KEY: [
            {'source_type': 'ADVANCE', 'source_id': first.pk, 'amount': 3000.0},
            {'source_type': 'ADVANCE', 'source_id': second.pk, 'amount': 2000.0},
        ]})
        return row, f'ADVANCE:{first.pk}', f'ADVANCE:{second.pk}'


class ListingTests(OutstandingSkipTestCase):

    def test_every_debt_is_listed_by_period_and_by_source(self):
        row, first, second = self.two_advances_in_one_period()
        earlier = self.raise_arrears(self.jan, {TAX_KEY: 700.0, ADVANCE_KEY: 400.0})

        items = self.evaluate()['headroom']['outstandings']

        found = {(item['run'], item['key'], item['source']): Decimal(str(item['amount']))
                 for item in items}
        self.assertEqual(found, {
            (row.payroll_run_id, ADVANCE_KEY, first): Decimal('3000.0'),
            (row.payroll_run_id, ADVANCE_KEY, second): Decimal('2000.0'),
            (earlier.payroll_run_id, TAX_KEY, ''): Decimal('700.0'),
            (earlier.payroll_run_id, ADVANCE_KEY, ''): Decimal('400.0'),
        })
        self.assertEqual({item['period_name'] for item in items},
                         {'January 2031', 'February 2031'})
        self.assertFalse(any(item['skipped'] for item in items))

    def test_a_partly_collected_key_lists_only_what_is_left(self):
        self.raise_arrears(self.feb, {ADVANCE_KEY: 1500.0}, {ADVANCE_KEY: [
            {'source_type': 'ADVANCE', 'source_id': 1, 'amount': 0.0},
            {'source_type': 'ADVANCE', 'source_id': 2, 'amount': 1000.0},
        ]})
        amounts = {item['source']: Decimal(str(item['amount']))
                   for item in self.evaluate()['headroom']['outstandings']}
        self.assertEqual(amounts, {'ADVANCE:2': Decimal('1000.0'), '': Decimal('500.0')})


class LimitTests(OutstandingSkipTestCase):

    def test_arrears_come_off_the_limit(self):
        self.two_advances_in_one_period()
        self.assertEqual(self.evaluate()['headroom']['max_requestable'], Decimal('25000'))

    def test_skipping_one_of_two_debts_in_a_category_raises_it_by_that_debt(self):
        row, first, _ = self.two_advances_in_one_period()
        headroom = self.evaluate(
            outstanding_skips={(row.payroll_run_id, ADVANCE_KEY, first)})['headroom']
        self.assertEqual(headroom['max_requestable'], Decimal('28000'))
        self.assertEqual({item['source'] for item in headroom['outstandings'] if item['skipped']},
                         {first})

    def test_the_same_category_from_two_periods_is_skipped_separately(self):
        jan = self.raise_arrears(self.jan, {ADVANCE_KEY: 1000.0})
        self.raise_arrears(self.feb, {ADVANCE_KEY: 4000.0})
        headroom = self.evaluate(
            outstanding_skips={(jan.payroll_run_id, ADVANCE_KEY, '')})['headroom']
        self.assertEqual(headroom['max_requestable'], Decimal('26000'))

    def test_a_category_with_no_source_can_be_skipped(self):
        row = self.raise_arrears(self.feb, {TAX_KEY: 700.0, MESS_KEY: 300.0})
        headroom = self.evaluate(outstanding_skips={(row.payroll_run_id, TAX_KEY, '')})['headroom']
        self.assertEqual(headroom['max_requestable'], Decimal('29700'))


class PayrollIsUnchangedTests(OutstandingSkipTestCase):

    def test_a_real_run_still_collects_what_an_advance_skipped(self):
        row, first, _ = self.two_advances_in_one_period()
        self.save_skips(self.advance('1000.00', status='APPROVED'), (row, ADVANCE_KEY, first))
        record, lines = self.calculate()
        self.assertEqual(sum(lines), Decimal('5000.00'))
        self.assertEqual(record.net_salary, Decimal('25000'))

    def test_an_advance_over_the_collected_salary_ends_up_outstanding(self):
        self.raise_arrears(self.feb, {TAX_KEY: 700.0})
        self.advance('30000.00', status='DISBURSED')

        record, lines = self.calculate()

        self.assertEqual(lines, [Decimal('700.00')])
        self.assertEqual(record.net_salary, Decimal('0'))
        self.assertEqual(sum(record.outstanding_deductions_for_current_month.values()), 700.0)


class LimitRecheckTests(OutstandingSkipTestCase):
    """Submission and approval re-run the limit, so they have to see the saved choice."""

    def refusal(self, advance):
        return AdvanceHeadroom(self.employee_a, self.future, exclude_pk=advance.pk,
                               use_cache=False).refusal(advance.advance_amount)

    def test_the_higher_limit_holds_when_the_advance_is_rechecked(self):
        row = self.raise_arrears(self.feb, {TAX_KEY: 700.0})
        advance = self.advance('30000.00', status='PENDING')
        self.save_skips(advance, (row, TAX_KEY, ''))
        self.assertIsNone(self.refusal(advance))

    def test_without_the_skip_the_same_amount_is_refused(self):
        self.raise_arrears(self.feb, {TAX_KEY: 700.0})
        self.assertIsNotNone(self.refusal(self.advance('30000.00', status='PENDING')))


class SerializerTests(OutstandingSkipTestCase):

    def serializer(self, allow, skips, amount='1000.00'):
        data = {
            'employee': self.employee_a.pk, 'advance_amount': amount,
            'advance_date': '2026-01-01', 'recovery_start_period': self.future.pk,
            'reason': 'Family', 'outstanding_skips': skips,
        }
        return SalaryAdvanceSerializer(
            data=data, context={'allow_loan_adjustments': allow,
                                'request': SimpleNamespace(user=None)},
        )

    def test_hr_can_save_a_skip_and_ask_for_the_higher_amount(self):
        row = self.raise_arrears(self.feb, {TAX_KEY: 700.0})
        serializer = self.serializer(True, [{'run': row.payroll_run_id, 'key': TAX_KEY, 'source': ''}],
                                     amount='30000.00')
        self.assertTrue(serializer.is_valid(), serializer.errors)
        advance = serializer.save()

        expected = [{'run': row.payroll_run_id, 'key': TAX_KEY, 'source': ''}]
        self.assertEqual(advance.skipped_outstandings, expected)
        self.assertEqual(SalaryAdvanceSerializer(advance, context={}).data['outstanding_skips'], expected)

    def test_without_the_skip_the_higher_amount_is_refused(self):
        self.raise_arrears(self.feb, {TAX_KEY: 700.0})
        serializer = self.serializer(True, [], amount='30000.00')
        self.assertFalse(serializer.is_valid())
        self.assertIn('advance_amount', serializer.errors)

    def test_only_hr_can_skip(self):
        serializer = self.serializer(False, [])
        self.assertFalse(serializer.is_valid())
        self.assertIn('outstanding_skips', serializer.errors)

    def test_something_no_longer_owed_is_dropped_without_blocking_the_edit(self):
        row = self.raise_arrears(self.feb, {TAX_KEY: 700.0})
        serializer = self.serializer(True, [
            {'run': row.payroll_run_id, 'key': 'Outstanding Long Gone', 'source': ''},
        ])
        self.assertTrue(serializer.is_valid(), serializer.errors)
        self.assertEqual(serializer.save().skipped_outstandings, [])

    def test_another_employees_arrear_has_no_effect(self):
        run = self._payroll_run(self.feb, [self.location_b], [self.employee_b], 'Other')
        record = PayrollRecord.objects.create(payroll_run=run, employee=self.employee_b)
        OutstandingDeductions.objects.create(
            employee=self.employee_b, payroll_run=run, payroll_record=record,
            total_outstanding=Decimal('700'), outstanding={TAX_KEY: 700.0},
        )
        evaluation = headroom_for(self.employee_a, self.future.pk, outstanding_skips=[
            {'run': run.pk, 'key': TAX_KEY, 'source': ''},
        ])
        self.assertEqual(evaluation['headroom']['max_requestable'], Decimal('30000'))
        self.assertEqual(evaluation['headroom']['outstandings'], [])

    def test_malformed_input_is_refused(self):
        serializer = self.serializer(True, [{'key': TAX_KEY}])
        self.assertFalse(serializer.is_valid())
        self.assertIn('outstanding_skips', serializer.errors)
