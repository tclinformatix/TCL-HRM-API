"""
Payroll's rounding rule: whole taka, a fraction of .5 or more rounds up, less rounds down.

The engine already rounded its totals this way. What it did not round were the line items
under them - a percentage allowance, an overtime claim, a fixed amount typed with paisa -
so the sheet showed lines with decimals beside a whole-taka total they did not add up to.
These pin the rule at every place an amount enters a payroll record, and pin the two
deliberate exceptions (the tax slab ceiling and records already stored) as unchanged.
"""

from datetime import date
from decimal import Decimal
from types import SimpleNamespace

from django.test import SimpleTestCase

from service_payroll.models import (
    AllowanceType, DeductionType, OvertimeRecord, OvertimeType, PayrollRecord,
)
from service_payroll.utils.utils_payroll.money import round_amounts, round_taka
from service_payroll.utils.utils_payroll.utils_payroll import PayrollUtils
from service_payroll.utils.utils_salary_structure import PayrollCalculationUtils

from .test_payroll_calculation import PayrollEngineTestCase


class RoundTakaTests(SimpleTestCase):

    def test_half_and_above_rounds_up_below_half_rounds_down(self):
        cases = {
            '0.49': '0', '0.5': '1', '1234.49': '1234', '1234.5': '1235',
            '1234.51': '1235', '2250.075': '2250',
        }
        for value, expected in cases.items():
            with self.subTest(value=value):
                self.assertEqual(round_taka(value), Decimal(expected))

    def test_half_is_not_rounded_to_even(self):
        """Python's round() and a bare quantize() give 2 and 4 here."""
        self.assertEqual(round_taka('2.5'), Decimal('3'))
        self.assertEqual(round_taka('3.5'), Decimal('4'))

    def test_empty_values_are_zero_and_floats_are_read_exactly(self):
        self.assertEqual(round_taka(None), Decimal('0'))
        self.assertEqual(round_taka(''), Decimal('0'))
        self.assertEqual(round_taka(1234.5), Decimal('1235'))

    def test_round_amounts_keeps_what_it_cannot_read(self):
        self.assertEqual(round_amounts({'A': 10.5, 'B': '7.4', 'C': 'n/a'}),
                         {'A': 11.0, 'B': 7.0, 'C': 'n/a'})
        self.assertEqual(round_amounts({}), {})
        self.assertIsNone(round_amounts(None))

    def test_percentage_amounts_are_rounded(self):
        percentage = SimpleNamespace(calculation_type='PERCENTAGE', default_amount=Decimal('7.5'))
        # 7.5% of 30,001 is 2250.075.
        self.assertEqual(
            PayrollCalculationUtils.calculate_structure_type_amount(percentage, Decimal('30001')),
            Decimal('2250'),
        )


class LineItemRoundingTests(PayrollEngineTestCase):

    def _structure_types(self):
        allowance = AllowanceType.objects.create(
            company=self.company, allowance_name='House Rent', allowance_code='HR',
            calculation_type='FIXED', default_amount=Decimal('1234.50'))
        deduction = DeductionType.objects.create(
            company=self.company, deduction_name='Welfare Fund', deduction_code='WELF',
            category='OTHER', calculation_type='FIXED', default_amount=Decimal('1000.49'),
            is_active=True)
        self.structure.allowances.add(allowance)
        self.structure.deductions.add(deduction)

    def test_calculated_line_items_are_whole_taka_and_add_up(self):
        self._structure_types()
        run = self._payroll_run(self.period_jan, [self.location_a], [self.employee_a])
        record = self._calculate(run, self.employee_a)
        record.refresh_from_db()

        self.assertEqual(Decimal(str(record.allowances['House Rent'])), Decimal('1235'))
        self.assertEqual(Decimal(str(record.regular_deductions['Welfare Fund'])), Decimal('1000'))
        self.assertEqual(
            sum(Decimal(str(v)) for v in record.allowances.values()), record.total_allowances)

    def test_overtime_is_paid_to_the_whole_taka(self):
        overtime_type = OvertimeType.objects.create(
            company=self.company, overtime_name='Regular', rate_multiplier=Decimal('1.50'))
        for day, rate in ((10, '100.30'), (11, '100.34')):  # 150.45 and 150.51
            OvertimeRecord.objects.create(
                employee=self.employee_a, overtime_type=overtime_type, pay_period=self.period_jan,
                overtime_date=date(2025, 1, day), hours_worked=Decimal('1'),
                hourly_rate=Decimal(rate), total_amount=Decimal('0'), status='APPROVED')

        result = PayrollUtils._calculate_overtime(
            self.employee_a, self.period_jan, None, None, annual=False, overtime_taxable=True)

        self.assertEqual(sorted(item['amount'] for item in result['line_items']),
                         [Decimal('150'), Decimal('151')])
        self.assertEqual(result['total_overtime'], Decimal('301'))
        # The claim itself keeps its exact amount.
        self.assertEqual(OvertimeRecord.objects.filter(total_amount=Decimal('150.45')).count(), 1)


class TypedAmountRoundingTests(PayrollEngineTestCase):

    def _calculated_record(self):
        run = self._payroll_run(self.period_jan, [self.location_a], [self.employee_a])
        self._calculate(run, self.employee_a)
        return PayrollRecord.objects.get(payroll_run=run, employee=self.employee_a)

    def test_amounts_typed_on_the_sheet_are_rounded_on_save(self):
        record = self._calculated_record()
        PayrollUtils.update_payroll_record_calculation({
            'id': record.pk,
            'base_salary': '30000.60',
            'allowances': {'Mobile': 1234.5, 'Transport': '99.49'},
            'attendance_deductions': record.attendance_deductions or {},
            'loan_deductions': {}, 'advance_deductions': {},
        })
        record.refresh_from_db()

        self.assertEqual(record.base_salary, Decimal('30001'))
        self.assertEqual(Decimal(str(record.allowances['Mobile'])), Decimal('1235'))
        self.assertEqual(Decimal(str(record.allowances['Transport'])), Decimal('99'))
        self.assertEqual(record.gross_salary - record.total_deductions, record.net_salary)

    def test_an_old_fractional_figure_echoed_back_is_still_an_echo(self):
        """Stored before the rule existed; resent unchanged it must not become an override."""
        self.assertEqual(
            PayrollUtils._operator_edits_only({'Absent Deduction': 1234.56},
                                              {'Absent Deduction': '1234.56'}),
            {})
        self.assertEqual(
            PayrollUtils._operator_edits_only({'Absent Deduction': 1235},
                                              {'Absent Deduction': '1234.56'}),
            {})

    def test_saving_an_existing_record_does_not_round_what_it_stores(self):
        """Payment status and holds save approved records; their amounts must not move."""
        record = self._calculated_record()
        PayrollRecord.objects.filter(pk=record.pk).update(allowances={'Legacy': 100.4})
        record.refresh_from_db()

        record.remarks = 'paid by cheque'
        record.save(skip_recalculate=True)
        record.refresh_from_db()

        self.assertEqual(record.allowances, {'Legacy': 100.4})
