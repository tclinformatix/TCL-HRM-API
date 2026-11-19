"""
``earned_base_salary`` / ``earned_gross``: what the attendance actually earned.

``gross_salary`` is the entitlement - full contract base plus allowances - and the sheet and
payslip net the attendance deductions off it, so it cannot change. The earned figures take
the *unearned* part of those deductions off up front: every attendance deduction except the
late penalty, which is a fine on a day that was paid rather than pay for a day not earned.

Two guarantees are under test: the earned figures are right on every write path, and adding
them moves nothing that already existed - gross, deductions and net stay exactly as they were.
"""

from decimal import Decimal

from django.test import SimpleTestCase

from service_payroll.models import PayrollRecord, PayrollRecordSystemGenerated
from service_payroll.utils.utils_payroll import attendance_rules, summary
from service_payroll.utils.utils_payroll.utils_payroll import PayrollUtils

from .test_payroll_calculation import PayrollEngineTestCase


class UnearnedAmountTests(SimpleTestCase):

    def test_everything_but_the_late_penalty_is_unearned(self):
        deductions = {
            'Unpaid Days (Not Employed)': '1000',
            'Absent Deduction': 2000,
            'Half Day Deduction': '500.00',
            'Unpaid Leave Deduction': 1000,
            'Unrecorded Deduction': 3000,
            'Late Deduction': 800,
        }
        self.assertEqual(attendance_rules.unearned_amount(deductions), Decimal('7500'))

    def test_empty_and_invalid_values(self):
        self.assertEqual(attendance_rules.unearned_amount(None), Decimal('0'))
        self.assertEqual(attendance_rules.unearned_amount({}), Decimal('0'))
        self.assertEqual(
            attendance_rules.unearned_amount({'Absent Deduction': 'n/a', 'Half Day Deduction': 300}),
            Decimal('300'),
        )


class EarnedGrossRecordTests(PayrollEngineTestCase):

    def setUp(self):
        super().setUp()
        self.run = self._payroll_run(self.period_jan, [self.location_a], [self.employee_a])

    def _record(self, model=PayrollRecord, **overrides):
        fields = dict(
            payroll_run=self.run, employee=self.employee_a,
            base_salary=Decimal('30000.00'),
            allowances={'House Rent': 5000},
            attendance_deductions={'Absent Deduction': 2000, 'Late Deduction': 800},
            regular_deductions={'Mess Fooding': 1200},
        )
        fields.update(overrides)
        return model.objects.create(**fields)

    def test_earned_figures_and_untouched_totals(self):
        record = self._record()
        record.refresh_from_db()

        # The existing figures, exactly as before.
        self.assertEqual(record.gross_salary, Decimal('35000'))
        self.assertEqual(record.total_deductions, Decimal('4000'))
        self.assertEqual(record.net_salary, Decimal('31000'))

        self.assertEqual(record.earned_base_salary, Decimal('28000'))
        self.assertEqual(record.earned_gross, Decimal('33000'))
        # earned gross - late penalty - the deductions after income == net
        self.assertEqual(record.earned_gross - Decimal('800') - Decimal('1200'), record.net_salary)

    def test_full_attendance_earns_the_whole_gross(self):
        record = self._record(attendance_deductions={})
        self.assertEqual(record.earned_gross, record.gross_salary)

    def test_mirror_model_is_derived_too(self):
        record = self._record(model=PayrollRecordSystemGenerated)
        record.refresh_from_db()
        self.assertEqual(record.earned_gross, Decimal('33000'))

    def test_skip_recalculate_keeps_waterfall_figures_and_derives_earned(self):
        """The calculation writes through this path; its net must survive as written."""
        record = PayrollRecord(
            payroll_run=self.run, employee=self.employee_a,
            base_salary=Decimal('30000'), total_allowances=Decimal('5000'),
            gross_salary=Decimal('35000'), total_deductions=Decimal('2000'),
            net_salary=Decimal('33000'),
            attendance_deductions={'Absent Deduction': 2000},
        )
        record.save(skip_recalculate=True)
        record.refresh_from_db()

        self.assertEqual(record.net_salary, Decimal('33000'))
        self.assertEqual(record.earned_gross, Decimal('33000'))

    def test_operator_override_updates_earned_gross_even_with_update_fields(self):
        record = self._record()
        record.attendance_deductions = {'Absent Deduction': 5000, 'Late Deduction': 800}
        record.save(update_fields=['attendance_deductions', 'total_deductions', 'net_salary'])
        record.refresh_from_db()

        self.assertEqual(record.earned_gross, Decimal('30000'))

    def test_run_totals_sum_earned_gross(self):
        self._record()
        self._record(model=PayrollRecordSystemGenerated)

        PayrollUtils._recalculate_payroll_run_totals(self.run)
        self.run.refresh_from_db()

        self.assertEqual(self.run.total_gross_pay, Decimal('35000'))
        self.assertEqual(self.run.total_earned_gross, Decimal('33000'))
        self.assertEqual(self.run.total_earned_gross_system_generated, Decimal('33000'))

    def test_summary_reports_earned_gross_beside_gross(self):
        """What the payroll register and the payroll dashboard read their totals from."""
        self._record()
        totals = summary.summarise(PayrollRecord.objects.filter(payroll_run=self.run))

        self.assertEqual(totals['total_gross_pay'], Decimal('35000'))
        self.assertEqual(totals['total_earned_gross'], Decimal('33000'))


class EarnedGrossCalculationTests(PayrollEngineTestCase):

    def test_calculated_record_carries_earned_gross(self):
        run = self._payroll_run(self.period_jan, [self.location_a], [self.employee_a])
        record = self._calculate(run, self.employee_a)
        record.refresh_from_db()

        unearned = attendance_rules.unearned_amount(record.attendance_deductions)
        self.assertEqual(record.earned_gross, record.gross_salary - unearned)
        mirror = PayrollRecordSystemGenerated.objects.get(payroll_run=run, employee=self.employee_a)
        self.assertEqual(mirror.earned_gross, record.earned_gross)
