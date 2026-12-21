"""
Earned pay: Gross Pay = monthly salary - the unpaid days (+ benefits); only penalties are deducted.

The run that prompted this ("All Site August 2026") paid *full salary minus unworked
days*, which only equals rate x paid days when rate x divisor == salary - never in a
31-day month against a 30-day divisor, and never once the rate is rounded. The five
employees reported from that run are the unit fixtures below, with the figures the
business expects. The engine tests then pin that every way into a record - the run
calculation, recalculating one employee, saving the sheet, the bulk upload - prices it
the same way.
"""

from datetime import date
from decimal import Decimal

from django.test import SimpleTestCase

from attendance.models import AttendanceStatus
from service_payroll.models import (
    AttendancePayrollRule, PayrollLineItem, PayrollRecord,
)
from service_payroll.utils.utils_payroll import attendance_rules, summary
from service_payroll.utils.utils_payroll.utils_payroll import PayrollUtils

from .test_payroll_calculation import PayrollEngineTestCase


def _rules(late_threshold=3, half_day_pay=50, unrecorded_pay=100):
    """The company's rules as the August run had them: late = 1 day per 3, at 100%."""
    def per_occurrence(status, pay):
        return AttendancePayrollRule(status=status, mode=attendance_rules.MODE_PER_OCCURRENCE,
                                     pay_percentage=Decimal(pay), occurrence_threshold=1,
                                     penalty_days=Decimal('1'), penalty_percentage=Decimal('100'))
    rules = {
        AttendanceStatus.ABSENT: per_occurrence(AttendanceStatus.ABSENT, 0),
        AttendanceStatus.HALF_DAY: per_occurrence(AttendanceStatus.HALF_DAY, half_day_pay),
        attendance_rules.STATUS_ON_LEAVE_UNPAID: per_occurrence(attendance_rules.STATUS_ON_LEAVE_UNPAID, 0),
        attendance_rules.STATUS_UNRECORDED: per_occurrence(attendance_rules.STATUS_UNRECORDED, unrecorded_pay),
        AttendanceStatus.LATE: AttendancePayrollRule(
            status=AttendanceStatus.LATE, mode=attendance_rules.MODE_THRESHOLD,
            pay_percentage=Decimal('100'), occurrence_threshold=late_threshold,
            penalty_days=Decimal('1'), penalty_percentage=Decimal('100')),
    }
    for status in (AttendanceStatus.PRESENT, AttendanceStatus.ON_LEAVE,
                   AttendanceStatus.HOLIDAY, AttendanceStatus.EXCHANGED_LEAVE):
        rules[status] = per_occurrence(status, 100)
    return rules


PERIOD = type('Period', (), {'start_date': date(2026, 8, 1), 'end_date': date(2026, 8, 31)})()


def _earned(salary, present=0, late=0, absent=0, leave=0, half=0, unrecorded=0,
            unpaid_days=0, **rule_options):
    # Unrounded, as the engine: each amount is rounded once, not the rate first.
    rate = Decimal(salary) / 30
    working = {'days_present': present, 'days_late': late, 'days_absent': absent,
               'days_on_leave': leave, 'days_half_day': half, 'days_unrecorded': unrecorded}
    return attendance_rules.earned_pay(Decimal(salary), rate, working, _rules(**rule_options),
                                       PERIOD, unpaid_days=unpaid_days)


def _total(items):
    return sum((item['amount'] for item in items), Decimal('0'))


def _unpaid(result, description):
    return sum((item['amount'] for item in result['unpaid_items']
                if item['description'] == description), Decimal('0'))


class AugustRunFixturesTests(SimpleTestCase):
    """The five reported employees, with the figures the business expects."""

    def test_TCL12018_joined_with_three_paid_days(self):
        result = _earned(20000, present=3, absent=1, unpaid_days=27)
        self.assertEqual(result['earned_base'], Decimal('1333'))        # 20000 - 27 x 666.67 - 667
        self.assertEqual(_total(result['penalty_items']), 0)            # Total Income 1324
        self.assertEqual(_unpaid(result, 'Absent Deduction'), Decimal('667'))

    def test_TCL14012_late_penalty_only(self):
        result = _earned(22000, present=23, late=5, absent=3)
        self.assertEqual(result['earned_base'], Decimal('19800'))       # 22000 - 3 x 733.33
        self.assertEqual(_total(result['penalty_items']), Decimal('733'))
        self.assertEqual(_unpaid(result, 'Absent Deduction'), Decimal('2200'))
        self.assertEqual(result['earned_base'] - _total(result['penalty_items']), Decimal('19067'))

    def test_TCL26001_paid_leave_is_paid(self):
        result = _earned(22000, present=19, late=2, leave=4, absent=6)
        self.assertEqual(result['earned_base'], Decimal('17600'))       # 22000 - 6 x 733.33
        self.assertEqual(_total(result['penalty_items']), 0)
        self.assertEqual(_unpaid(result, 'Absent Deduction'), Decimal('4400'))

    def test_TCL4071_two_late_penalties(self):
        result = _earned(17000, present=22, late=6, absent=3)
        self.assertEqual(result['earned_base'], Decimal('15300'))       # 17000 - 3 x 566.67
        self.assertEqual(_total(result['penalty_items']), Decimal('1133'))  # 2 x 566.67
        self.assertEqual(result['earned_base'] - _total(result['penalty_items']), Decimal('14167'))

    def test_TCL16027(self):
        result = _earned(21000, present=13, late=1, leave=2, absent=15)
        self.assertEqual(result['earned_base'], Decimal('10500'))       # 21000 - 15 x 700
        self.assertEqual(_total(result['penalty_items']), 0)

    def test_TCL4052_the_rate_is_not_rounded_before_it_is_multiplied(self):
        # 11 x 966.67 = 10,633.33 -> 10,633. Rounding the rate first gave 11 x 967 = 10,637.
        result = _earned(29000, present=19, unrecorded=11, unrecorded_pay=0)
        self.assertEqual(_unpaid(result, 'Unrecorded Deduction'), Decimal('10633'))
        self.assertEqual(result['earned_base'], Decimal('18367'))


class EarnedPayBoundsTests(SimpleTestCase):

    def test_a_full_month_pays_exactly_the_salary(self):
        result = _earned(22000, present=30)
        self.assertEqual(result['earned_base'], Decimal('22000'))
        self.assertEqual(result['unpaid_items'], [])

    def test_a_31_day_month_never_pays_more_than_the_salary(self):
        result = _earned(22000, present=31)
        self.assertEqual(result['earned_base'], Decimal('22000'))

    def test_a_long_month_with_an_absence_is_capped_too(self):
        # One absent day costs one daily rate off the monthly salary.
        self.assertEqual(_earned(22000, present=30, absent=1)['earned_base'], Decimal('21267'))

    def test_half_days_earn_their_rule_percentage(self):
        result = _earned(22000, present=28, half=2)
        self.assertEqual(result['earned_base'], Decimal('21267'))       # 22000 - 733
        self.assertEqual(_unpaid(result, 'Half Day Deduction'), Decimal('733'))

    def test_unrecorded_days_follow_their_rule(self):
        self.assertEqual(_earned(22000, present=20, unrecorded=10)['earned_base'], Decimal('22000'))
        unpaid = _earned(22000, present=20, unrecorded=10, unrecorded_pay=0)
        self.assertEqual(unpaid['earned_base'], Decimal('14667'))
        self.assertEqual(_unpaid(unpaid, 'Unrecorded Deduction'), Decimal('7333'))

    def test_leaver_with_one_paid_day_in_a_31_day_month(self):
        # October 2026, employee 16027: 1 present + 30 not employed against a 30-day
        # divisor used up the whole salary. The day worked is still paid.
        result = _earned(21000, present=1, unpaid_days=30)
        self.assertEqual(result['earned_base'], Decimal('700'))         # 21000 / 30 x 1
        self.assertEqual(_unpaid(result, attendance_rules.UNPAID_DAYS_DESCRIPTION), Decimal('21000'))
        self.assertIn('paid days', result['formula'])

    def test_floor_still_takes_late_penalty(self):
        result = _earned(21000, late=1, unpaid_days=30, late_threshold=1)
        self.assertEqual(result['earned_base'], Decimal('700'))
        self.assertEqual(_total(result['penalty_items']), Decimal('700'))

    def test_no_paid_days_pays_nothing(self):
        result = _earned(21000, absent=1, unpaid_days=30)
        self.assertEqual(result['earned_base'], Decimal('0'))

    def test_pay_rates_are_reported_for_the_sheet(self):
        rates = _earned(22000, present=28, half=2)['pay_rates']
        self.assertEqual(rates[str(AttendanceStatus.HALF_DAY)], 50.0)
        self.assertEqual(rates[str(AttendanceStatus.ABSENT)], 0.0)
        self.assertEqual(rates[str(AttendanceStatus.PRESENT)], 100.0)


class EarnedPayEngineTests(PayrollEngineTestCase):
    """Every way into a record prices it as rate x paid days."""

    def setUp(self):
        super().setUp()
        self.run = self._payroll_run(self.period_jan, [self.location_a], [self.employee_a])
        self._calculate(self.run, self.employee_a)
        self.run.status = 'CALCULATED'
        self.run.save(update_fields=['status'])

    def _record(self):
        return PayrollRecord.objects.get(payroll_run=self.run, employee=self.employee_a)

    def _edit(self, record, **changes):
        payload = {'id': record.pk, 'base_salary': str(record.base_salary),
                   'allowances': record.allowances or {},
                   'attendance_deductions': record.attendance_deductions or {},
                   'loan_deductions': {}, 'advance_deductions': {}, **changes}
        PayrollUtils.update_payroll_record_calculation(payload)
        return self._record()

    def _expected_earned(self, record):
        # Monthly salary less the absent days (the rule pays absence at 0%).
        return max(Decimal('0'), record.base_salary - record.per_day_rate * record.days_absent)

    def assertReconciles(self, record):
        attendance = sum((Decimal(str(v)) for v in (record.attendance_deductions or {}).values()), Decimal('0'))
        self.assertEqual(record.gross_salary - record.total_deductions, record.net_salary)
        self.assertNotIn('Absent Deduction', record.attendance_deductions or {})
        self.assertEqual(record.earned_gross, record.gross_salary)
        self.assertGreaterEqual(record.gross_salary - attendance, Decimal('0'))

    def test_calculation_prices_earned_pay(self):
        record = self._record()
        self.assertEqual(record.salary_basis, attendance_rules.SALARY_BASIS_EARNED)
        self.assertGreater(record.per_day_rate, 0)
        # No attendance recorded: unrecorded days are paid at 100%, nothing is unpaid, so
        # the full salary.
        self.assertEqual(record.earned_base_salary, record.base_salary)
        self.assertTrue(PayrollLineItem.objects.filter(
            payroll_record=record, description='Earned Base Salary').exists())
        self.assertReconciles(record)

    def test_sheet_save_reprices_from_the_day_counts(self):
        record = self._record()
        record = self._edit(record, days_present=record.total_working_days - 2, days_absent=2)

        self.assertEqual(record.earned_base_salary, self._expected_earned(record))
        self.assertLess(record.gross_salary, record.base_salary)
        self.assertEqual(Decimal(str(record.unpaid_attendance['Absent Deduction'])),
                         record.per_day_rate * 2)
        # Absence was never earned, so it is not deducted: Total Income is the gross.
        self.assertEqual(sum((Decimal(str(v)) for v in record.attendance_deductions.values()),
                             Decimal('0')), Decimal('0'))
        self.assertReconciles(record)

    def test_typed_unrecorded_and_not_employed_amounts_set_the_earned_base(self):
        unrecorded = 'Unrecorded Deduction'
        not_employed = attendance_rules.UNPAID_DAYS_DESCRIPTION
        record = self._record()
        days = {'days_present': record.days_present, 'days_absent': record.days_absent}

        # Saved one at a time, as the sheet's autosave does: the first must survive the second.
        record = self._edit(record, **days, unpaid_attendance={unrecorded: 1500})
        self.assertEqual(record.earned_base_salary, record.base_salary - 1500)
        record = self._edit(record, **days,
                            unpaid_attendance={**record.unpaid_attendance, not_employed: 700})
        self.assertEqual(record.unpaid_attendance, {unrecorded: 1500.0, not_employed: 700.0})
        self.assertEqual(record.earned_base_salary, record.base_salary - 2200)
        self.assertReconciles(record)

        # A day count edit prices them from the days again.
        record = self._edit(record, days_present=record.days_present + 1,
                            days_absent=record.days_absent,
                            unpaid_attendance=record.unpaid_attendance)
        self.assertEqual(record.unpaid_attendance, {})
        self.assertEqual(record.earned_base_salary, record.base_salary)

    def test_a_typed_zero_is_remembered(self):
        record = self._record()
        record = self._edit(record, days_present=record.total_working_days - 2, days_absent=2)
        days = {'days_present': record.days_present, 'days_absent': record.days_absent}
        record = self._edit(record, **days, unpaid_attendance={'Absent Deduction': 0})
        self.assertEqual(record.earned_base_salary, record.base_salary)
        record = self._edit(record, **days, unpaid_attendance=record.unpaid_attendance)
        self.assertEqual(record.earned_base_salary, record.base_salary)

    def test_a_client_gross_is_never_taken_over_the_rule(self):
        record = self._record()
        record = self._edit(record, days_present=record.total_working_days - 2, days_absent=2,
                            gross_salary='99999')
        self.assertEqual(record.gross_salary, self._expected_earned(record))

    def test_an_edited_salary_moves_the_rate(self):
        record = self._record()
        record = self._edit(record, base_salary='31000', days_present=record.total_working_days - 1,
                            days_absent=1)
        # Stored at the column's two decimals; the rate itself is never rounded to the taka.
        self.assertEqual(record.per_day_rate, Decimal('1033.33'))

    def test_recalculating_one_employee_prices_earned_pay(self):
        record = self._edit(self._record(), days_present=1, days_absent=0)
        PayrollUtils.recalculate_employees_on_run(self.run, [self.employee_a])
        record = self._record()
        self.assertEqual(record.salary_basis, attendance_rules.SALARY_BASIS_EARNED)
        self.assertReconciles(record)

    def test_resaving_an_earned_record_keeps_the_earned_gross(self):
        record = self._edit(self._record(), days_present=3, days_absent=2)
        gross = record.gross_salary
        record.remarks = 'resaved'
        record.save()   # full recalculate_totals path
        record.refresh_from_db()
        self.assertEqual(record.gross_salary, gross)

    def test_an_old_full_basis_record_is_untouched(self):
        record = self._record()
        PayrollRecord.objects.filter(pk=record.pk).update(
            salary_basis=attendance_rules.SALARY_BASIS_FULL, gross_salary=Decimal('30000'),
            attendance_deductions={'Absent Deduction': 2000}, unpaid_attendance={})
        record.refresh_from_db()
        record.remarks = 'paid'
        record.save(skip_recalculate=True)
        record.refresh_from_db()
        self.assertEqual(record.gross_salary, Decimal('30000'))
        self.assertEqual(record.earned_gross, Decimal('28000'))

    def test_summary_counts_only_penalties_as_attendance(self):
        record = self._edit(self._record(), days_present=3, days_absent=2)
        totals = summary.summarise(PayrollRecord.objects.filter(pk=record.pk))
        self.assertEqual(totals['total_gross_pay'], record.gross_salary)
        self.assertEqual(totals['total_net_pay'], record.net_salary)
