"""
The net pay projection is the payroll engine run on a throwaway record, with forecast
assumptions applied inside the same rolled-back transaction.

Two properties matter more than any single figure:

* with no assumptions it equals what a real run calculates, and
* it leaves nothing behind — not in payroll, not in attendance, not in leave.

The fixture salary is 30,000 on a fixed 30-day divisor, so one unpaid day is 1,000. Pay is
earned pay - 1,000 x paid days, capped at the salary - and January has 31 days, so the
first unpaid day costs nothing in net: 30 paid days already earn the full 30,000. Each test
therefore checks ``unpaid_total`` too, which is what says a day went unpaid.
"""
from datetime import date
from decimal import Decimal

from attendance.models import AttendanceRecord
from mess_fooding.models import MessFooding, MessFoodingDebited, MessFoodingHeader
from service_leave_management.models import CompanyLeavePolicy, EmployeeLeaveBalance, LeaveRequest
from service_payroll.models import (
    OutstandingDeductions, OutstandingDeductionsSystemGenerated, PayrollLineItem,
    PayrollLineItemSystemGenerated, PayrollRecord, PayrollRecordSystemGenerated, PayrollRun,
    SalaryAdvance, TaxDetails,
)
from service_payroll.utils.utils_payroll import net_pay_projection as projection
from service_payroll.utils.utils_payroll.net_pay_projection import (
    NetPayProjection, ProjectionOptions,
)

from .test_payroll_calculation import PayrollEngineTestCase

#: After January 2025: nothing in the period is in the future.
AFTER_JAN = date(2025, 2, 20)
#: Mid January 2025 (a Wednesday).
MID_JAN = date(2025, 1, 15)

ALL_ON = ProjectionOptions(use_cache=False)
ALL_OFF = ProjectionOptions.none()

# Working days in the fixture are Sunday–Thursday.
SUN_5, MON_6, TUE_7, WED_8 = date(2025, 1, 5), date(2025, 1, 6), date(2025, 1, 7), date(2025, 1, 8)


def _snapshot():
    """Every row the projection might write or change, as comparable values."""
    return {
        'runs': PayrollRun.objects.count(),
        'records': PayrollRecord.objects.count(),
        'records_sg': PayrollRecordSystemGenerated.objects.count(),
        'line_items': PayrollLineItem.objects.count(),
        'line_items_sg': PayrollLineItemSystemGenerated.objects.count(),
        'tax_details': TaxDetails.objects.count(),
        'outstanding': list(OutstandingDeductions.objects.order_by('pk').values()),
        'outstanding_sg': list(OutstandingDeductionsSystemGenerated.objects.order_by('pk').values()),
        'attendance': list(AttendanceRecord.objects.order_by('pk').values('pk', 'date', 'status')),
        'leave': list(LeaveRequest.objects.order_by('pk').values('pk', 'status')),
        'advances': list(SalaryAdvance.objects.order_by('pk').values(
            'pk', 'remaining_balance', 'total_recovered', 'status')),
    }


class ProjectionTestCase(PayrollEngineTestCase):

    def project(self, employee=None, period=None, options=ALL_ON, today=AFTER_JAN):
        return NetPayProjection(employee or self.employee_a, period or self.period_jan,
                                options, today=today).run()

    def absent(self, *days, employee=None):
        for day in days:
            AttendanceRecord.objects.create(employee=employee or self.employee_a, date=day,
                                            status='absent')

    def policy(self, name='Casual', is_paid=True, days=10):
        return CompanyLeavePolicy.objects.create(company=self.company, leave_type=name,
                                                 is_paid=is_paid, leave_days_per_year=days)

    def pending(self, policy, start, end, employee=None):
        LeaveRequest.objects.bulk_create([LeaveRequest(
            employee=employee or self.employee_a, leave_policy=policy, leave_start_date=start,
            leave_end_date=end, leave_days=(end - start).days + 1, status='Pending',
        )])

    def codes(self, result):
        return {a['code']: a for a in result['assumptions']}


class EngineEqualityTests(ProjectionTestCase):

    def test_without_assumptions_it_equals_a_real_run(self):
        self.absent(MON_6, TUE_7)
        self._loan(self.employee_a)
        self._advance(self.employee_a)

        projected = self.project(options=ALL_OFF)

        run = self._payroll_run(self.period_jan, [self.location_a], [self.employee_a])
        record = PayrollUtilsShim.calculate(self, run)

        self.assertEqual(projected['scenario'], projection.NORMAL)
        self.assertEqual(Decimal(projected['net']), record.net_salary)
        self.assertEqual(Decimal(projected['gross_pay']), record.gross_salary)
        self.assertEqual(Decimal(projected['total_deductions']), record.total_deductions)
        # 29 paid days (29,000) - loan instalment (1,000) - advance instalment (1,000).
        # Absences are not deducted: they were never earned, and are listed as unpaid.
        self.assertEqual(Decimal(projected['net']), Decimal('27000.00'))
        self.assertEqual(Decimal(projected['earned_base']), Decimal('29000.00'))
        self.assertEqual(Decimal(projected['unpaid_total']), Decimal('2000.00'))
        self.assertEqual(Decimal(projected['totals']['attendance']), Decimal('0'))
        self.assertFalse([row for row in projected['earnings']
                          if row['label'] in ('Earned Base Salary', 'Absent Deduction')])

    def test_breakdown_uses_the_payslip_ladder_without_a_payment_block(self):
        result = self.project(options=ALL_OFF)
        keys = [section['key'] for section in result['breakdown']['sections']]
        self.assertIn('net_wage', keys)
        self.assertIsNone(result['breakdown']['payment'])


class PayrollUtilsShim:
    """The engine call the base fixture makes, kept in one place."""

    @staticmethod
    def calculate(case, run):
        return case._calculate(run, case.employee_a)


class RollbackTests(ProjectionTestCase):

    def test_nothing_survives_a_projection_with_every_assumption_applied(self):
        self.absent(MON_6)
        self.pending(self.policy(), MON_6, MON_6)
        self._advance(self.employee_a)
        mess = MessFooding.objects.create(company=self.company, location=self.location_a)
        header = MessFoodingHeader.objects.create(mess_fooding=mess, pay_period=self.period_jan,
                                                  status='DRAFT')
        MessFoodingDebited.objects.create(mess_fooding_header=header, employee=self.employee_a,
                                          date=MON_6, amount=Decimal('1500.00'))
        before = _snapshot()

        result = self.project(today=MID_JAN)

        self.assertEqual(result['scenario'], projection.NORMAL)
        self.assertTrue(result['assumptions'])
        self.assertEqual(_snapshot(), before)


class PendingLeaveTests(ProjectionTestCase):

    def test_absences_covered_by_pending_paid_leave_are_paid(self):
        self.absent(MON_6, TUE_7)
        self.pending(self.policy(days=10), MON_6, TUE_7)

        without_leave = self.project(options=ALL_OFF)
        self.assertEqual(Decimal(without_leave['net']), Decimal('29000.00'))
        self.assertEqual(Decimal(without_leave['unpaid_total']), Decimal('2000.00'))
        result = self.project()
        self.assertEqual(Decimal(result['net']), Decimal('30000.00'))
        self.assertEqual(Decimal(result['unpaid_total']), Decimal('0'))
        self.assertEqual(self.codes(result)['PENDING_LEAVE_PAID']['days'], 2)

    def test_days_beyond_the_balance_are_unpaid(self):
        self.policy('Unpaid', is_paid=False)
        casual = self.policy(days=10)
        EmployeeLeaveBalance.objects.create(employee=self.employee_a, leave_policy=casual,
                                            year=2025, total_used_days=9)
        self.absent(MON_6, TUE_7)
        self.pending(casual, MON_6, TUE_7)

        result = self.project()

        self.assertEqual(Decimal(result['net']), Decimal('30000.00'))
        self.assertEqual(Decimal(result['unpaid_total']), Decimal('1000.00'))
        codes = self.codes(result)
        self.assertEqual(codes['PENDING_LEAVE_PAID']['days'], 1)
        self.assertEqual(codes['PENDING_LEAVE_OVER_BALANCE']['days'], 1)

    def test_over_balance_without_an_unpaid_policy_stays_absent(self):
        casual = self.policy(days=1)
        self.absent(MON_6, TUE_7)
        self.pending(casual, MON_6, TUE_7)

        result = self.project()

        self.assertEqual(Decimal(result['net']), Decimal('30000.00'))
        self.assertEqual(Decimal(result['unpaid_total']), Decimal('1000.00'))
        self.assertIn('PENDING_LEAVE_OVER_BALANCE', self.codes(result))

    def test_pending_unpaid_leave_is_priced_as_unpaid_leave(self):
        self.absent(MON_6)
        self.pending(self.policy('Unpaid', is_paid=False), MON_6, MON_6)

        result = self.project()

        self.assertEqual(Decimal(result['net']), Decimal('30000.00'))
        self.assertEqual(Decimal(result['unpaid_total']), Decimal('1000.00'))
        self.assertEqual(result['day_counts']['on_leave'], 1)
        self.assertIn('PENDING_LEAVE_UNPAID', self.codes(result))

    def test_a_day_actually_worked_is_not_turned_into_leave(self):
        from django.utils import timezone
        AttendanceRecord.objects.create(employee=self.employee_a, date=MON_6, status='present',
                                        check_in_time=timezone.now())
        self.pending(self.policy(), MON_6, MON_6)

        result = self.project()

        self.assertEqual(result['day_counts']['present'], 1)
        self.assertNotIn('PENDING_LEAVE_PAID', self.codes(result))


class FutureDaysTests(ProjectionTestCase):

    def test_remaining_working_days_are_assumed_worked(self):
        self.absent(MON_6)
        result = self.project(today=MID_JAN)

        # The past absence is still unpaid; nothing after today is.
        self.assertEqual(Decimal(result['net']), Decimal('30000.00'))
        self.assertEqual(Decimal(result['unpaid_total']), Decimal('1000.00'))
        future = self.codes(result)['FUTURE_DAYS_PRESENT']
        self.assertEqual(future['from'], MID_JAN.isoformat())
        self.assertGreater(future['days'], 0)
        self.assertEqual(result['day_counts']['unrecorded'],
                         self.project(options=ALL_OFF, today=MID_JAN)['day_counts']['unrecorded']
                         - future['days'])

    def test_a_finished_period_assumes_nothing(self):
        self.assertNotIn('FUTURE_DAYS_PRESENT', self.codes(self.project(today=AFTER_JAN)))


class MessFoodingEstimateTests(ProjectionTestCase):

    def charge(self, period, amount, status):
        mess, _ = MessFooding.objects.get_or_create(company=self.company, location=self.location_a)
        header, _ = MessFoodingHeader.objects.get_or_create(mess_fooding=mess, pay_period=period,
                                                            defaults={'status': status})
        MessFoodingDebited.objects.create(mess_fooding_header=header, employee=self.employee_a,
                                          date=period.start_date, amount=Decimal(amount))

    def mess_row(self, result):
        return next(row for row in result['deductions'] if row['label'] == 'Mess Fooding')

    def test_draft_sheet_is_used_and_flagged(self):
        self.charge(self.period_jan, '2500.00', 'DRAFT')

        self.assertEqual(Decimal(self.project(options=ALL_OFF)['net']), Decimal('30000.00'))
        result = self.project()
        self.assertEqual(Decimal(result['net']), Decimal('27500.00'))
        self.assertTrue(self.mess_row(result)['estimated'])
        self.assertIn('MESS_ESTIMATED_DRAFT_SHEET', self.codes(result))

    def test_no_sheet_falls_back_to_the_last_charged_period(self):
        self.charge(self.period_dec, '1800.00', 'FINALIZED')

        result = self.project()

        self.assertEqual(Decimal(result['net']), Decimal('28200.00'))
        self.assertEqual(self.codes(result)['MESS_ESTIMATED_LAST_PERIOD']['source_period'],
                         'December 2024')

    def test_a_finalized_sheet_is_charged_as_is(self):
        self.charge(self.period_jan, '2500.00', 'FINALIZED')

        result = self.project()

        self.assertEqual(Decimal(result['net']), Decimal('27500.00'))
        self.assertFalse(self.mess_row(result)['estimated'])
        self.assertFalse([c for c in self.codes(result) if c.startswith('MESS_')])


class TaxTests(ProjectionTestCase):

    def test_missing_tax_brackets_are_reported_not_fatal(self):
        self.settings.tax_calculation_enabled = True
        self.settings.auto_calculate_tax = True
        self.settings.save()

        result = self.project()

        self.assertEqual(result['scenario'], projection.NORMAL)
        self.assertTrue(result['tax']['unavailable'])
        self.assertIn(projection.TAX_UNAVAILABLE, [w['code'] for w in result['warnings']])


class RealRunTests(ProjectionTestCase):

    def test_employee_already_in_a_calculated_run_is_projected_and_the_run_untouched(self):
        earlier = self._payroll_run(self.period_dec, [self.location_a], [self.employee_a], 'Dec')
        earlier_record = PayrollRecord.objects.create(payroll_run=earlier, employee=self.employee_a)
        OutstandingDeductions.objects.create(
            employee=self.employee_a, payroll_run=earlier, payroll_record=earlier_record,
            total_outstanding=Decimal('4000.00'), outstanding={'Outstanding Mess Fooding': 4000.0},
        )
        run = self._payroll_run(self.period_jan, [self.location_a], [self.employee_a])
        record = self._calculate(run, self.employee_a)
        run.status = 'CALCULATED'
        run.save(update_fields=['status'])
        before = _snapshot()

        result = self.project(options=ALL_OFF)

        self.assertEqual(Decimal(result['net']), record.net_salary)
        self.assertEqual(Decimal(result['net']), Decimal('26000.00'))  # arrears collected
        self.assertIn(projection.IN_CALCULATED_RUN, [w['code'] for w in result['warnings']])
        self.assertEqual(_snapshot(), before)

    def test_approved_payroll_is_an_early_payout(self):
        run = self._payroll_run(self.period_jan, [self.location_a], [self.employee_a])
        self._calculate(run, self.employee_a)
        PayrollRun.objects.filter(pk=run.pk).update(status='APPROVED')

        result = self.project()

        self.assertEqual(result['scenario'], projection.EARLY_PAYOUT)
        self.assertEqual(Decimal(result['net']), Decimal('30000.00'))
        self.assertIn(str(run.pk), result['early_payout_link'])

    def test_paid_salary_is_blocked(self):
        run = self._payroll_run(self.period_jan, [self.location_a], [self.employee_a])
        self._calculate(run, self.employee_a)
        PayrollRun.objects.filter(pk=run.pk).update(status='PAID')

        self.assertEqual(self.project()['scenario'], projection.BLOCKED)

    def test_no_salary_structure(self):
        self.employee_a.salary_assignments.all().delete()
        self.assertEqual(self.project()['scenario'], projection.NO_STRUCTURE)


class PriorPeriodTests(ProjectionTestCase):

    def test_an_advance_due_in_an_unprocessed_earlier_period_is_not_charged_again(self):
        SalaryAdvance.objects.create(
            employee=self.employee_a, advance_amount=Decimal('5000.00'),
            advance_date=date(2024, 12, 1), recovery_start_period=self.period_dec,
            recovery_installments=1, remaining_balance=Decimal('5000.00'), status='DISBURSED',
        )

        # Left to itself the engine bills it in January: December has not been run.
        self.assertEqual(Decimal(self.project(options=ALL_OFF)['net']), Decimal('25000.00'))
        result = self.project()
        self.assertEqual(Decimal(result['net']), Decimal('30000.00'))
        self.assertEqual(self.codes(result)['PRIOR_PERIODS_RECOVERED']['periods'], ['December 2024'])


class RobustnessTests(ProjectionTestCase):

    def test_an_error_is_reported_without_internals(self):
        from unittest.mock import patch
        from service_payroll.utils.utils_payroll.utils_payroll import PayrollUtils

        with patch.object(PayrollUtils, '_calculate_employee_payroll',
                          side_effect=Exception('relation "secret_table" does not exist')):
            result = self.project()

        self.assertEqual(result['scenario'], projection.ERROR)
        self.assertNotIn('secret_table', result['reason'])

    def test_approved_payroll_with_nothing_left_to_pay_is_not_an_early_payout(self):
        run = self._payroll_run(self.period_jan, [self.location_a], [self.employee_a])
        self._calculate(run, self.employee_a)
        PayrollRun.objects.filter(pk=run.pk).update(status='APPROVED')
        PayrollRecord.objects.filter(payroll_run=run).update(amount_paid=Decimal('30000.00'))

        result = self.project()

        self.assertEqual(result['scenario'], projection.BLOCKED)
        self.assertIn('Nothing is left', result['reason'])


class HourlyTests(ProjectionTestCase):

    def test_an_hourly_employee_with_no_shift_is_projected_on_the_standard_day(self):
        from service_payroll.models import SalaryStructure
        hourly = SalaryStructure.objects.create(
            company=self.company, structure_name='Hourly', hourly_rate=Decimal('200.00'),
            is_active=True,
        )
        employee = self._employee('EMP-H', self.location_a, structure=hourly)

        result = self.project(employee=employee, today=MID_JAN)

        self.assertEqual(result['scenario'], projection.HOURLY)
        # The remaining working days are priced at the 8-hour standard day, so the
        # projection is not zero for the days not yet worked.
        self.assertGreater(Decimal(result['net']), Decimal('0'))
