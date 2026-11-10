"""
Tests for the configurable attendance -> payroll rules.

The behaviour these replace was hardcoded: absence cost a full day, lateness read four
columns off ``PayrollSettings``, and every other status - half day included - was
structurally free, because ``days_present`` is a remainder and anything without an
explicit deduction fell into it.

Two things are under test, and they matter for different reasons:

* **Nothing moved.** The seeded rule set has to reproduce the old numbers exactly, or
  this change silently repriced every existing company. ``test_working_data.py`` is
  the other half of that guarantee; it passes unmodified.
* **The new rules do what they say.** Half day at 50%, a threshold penalty, unpaid
  leave, the scope precedence, and the cap.
"""

from datetime import date, timedelta
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse
from rest_framework import status
from rest_framework.test import APITestCase

from attendance.models import AttendanceRecord, AttendanceSettings, AttendanceStatus
from business_company.models import Company, CompanyDepartment, CompanyLocation, Holiday
from employee.models import EmployeeBasicInformation
from service_leave_management.models import CompanyLeavePolicy, LeaveRequest
from service_payroll.models import (
    AttendancePayrollRule, EmployeeSalaryStructure, PayPeriod, PayrollRun,
    PayrollSettings, SalaryStructure,
)
from service_payroll.utils.utils_payroll import attendance_rules
from service_payroll.utils.utils_payroll.utils_payroll import PayrollUtils
from service_payroll.utils.utils_workhours import get_employee_salary_for_the_month


class AttendanceRuleTestCase(TestCase):
    """One company on a 30-day divisor, so the daily wage is a round 1000."""

    def setUp(self):
        self.company = Company.objects.create(
            name='Rules Co', short_name='RC', company_type='LLC',
            email='rules@test.com', status='ACTIVE',
        )
        self.location = CompanyLocation.objects.create(
            company=self.company, name='Head Office', short_name='HO',
            location_id_prefix='H', address_line1='1 Road', city='Dhaka', country='BD',
        )
        self.other_location = CompanyLocation.objects.create(
            company=self.company, name='Factory', short_name='FA',
            location_id_prefix='F', address_line1='2 Road', city='Gazipur', country='BD',
        )
        self.department = CompanyDepartment.objects.create(
            company=self.company, name='Operations')
        self.other_department = CompanyDepartment.objects.create(
            company=self.company, name='Finance')

        AttendanceSettings.objects.create(
            company=self.company, tracking_methods=['manual'],
            working_days=['sunday', 'monday', 'tuesday', 'wednesday', 'thursday'],
            standard_work_hours=Decimal('8.00'),
        )
        Holiday.objects.create(
            company=self.company, name='Weekly Holidays', is_recurring_weekly=True,
            non_working_days='friday,saturday',
        )

        # Creating this seeds the company's baseline rule set - see
        # `signals.payroll_settings_saved`.
        self.settings = PayrollSettings.objects.create(
            company=self.company, payroll_frequency='MONTHLY', currency='BDT',
            pay_period_start_day=1, pay_period_end_day=31, default_payment_date=5,
            standard_working_hours_per_day=8, overtime_multiplier=Decimal('1.5'),
            tax_calculation_enabled=False, fiscal_start=date(2024, 7, 1),
            fiscal_end=date(2025, 6, 30),
        )

        self.period = PayPeriod.objects.create(
            company=self.company, period_name='January 2025', start_date=date(2025, 1, 1),
            end_date=date(2025, 1, 31), payment_date=date(2025, 2, 5), status='OPEN',
        )
        self.run = PayrollRun.objects.create(
            company=self.company, pay_period=self.period, run_name='Run', status='DRAFT',
        )
        self.structure = SalaryStructure.objects.create(
            company=self.company, structure_name='Standard',
            base_salary=Decimal('30000.00'), is_active=True,
        )
        self.employee = self._employee('EMP-1')

    # -- fixtures ---------------------------------------------------------

    def _employee(self, employee_id, location=None, department=None):
        employee = EmployeeBasicInformation.objects.create(
            employee_id=employee_id, employee_first_name=employee_id,
            employee_last_name='Tester', employee_company=self.company,
            employee_department=department or self.department,
            employee_working_location=location or self.location,
            employee_status='Active', employee_joining_date=date(2024, 1, 1),
        )
        EmployeeSalaryStructure.objects.create(
            employee=employee, salary_structure=self.structure,
            effective_from=date(2024, 1, 1), is_active=True,
        )
        return employee

    def _rule(self, status, **kwargs):
        defaults = {
            'company': self.company,
            'status': status,
            'mode': AttendancePayrollRule.MODE_PER_OCCURRENCE,
            'effective_from': date(2000, 1, 1),
        }
        defaults.update(kwargs)
        return AttendancePayrollRule.objects.create(**defaults)

    def _set_company_rule(self, status, **kwargs):
        """Replace the seeded company-wide rule for a status."""
        AttendancePayrollRule.objects.filter(
            company=self.company, status=status,
            location__isnull=True, department__isnull=True).delete()
        return self._rule(status, **kwargs)

    def _record(self, day, status, employee=None):
        return AttendanceRecord.objects.create(
            employee=employee or self.employee, date=date(2025, 1, day), status=status,
            check_in_method='manual', check_out_method='manual',
            check_in_location='', check_out_location='',
        )

    def _line_items(self, working_data, allow_late_penalty=True, employee=None):
        return get_employee_salary_for_the_month(
            employee or self.employee, working_data, allow_late_penalty, self.run,
        )['line_items']

    def _by_description(self, result):
        return {item['description']: item['amount'] for item in result['line_items']}


class SeededRulesReproduceTheOldBehaviourTests(AttendanceRuleTestCase):
    """The whole change rests on this: seeding must not move a single payslip."""

    def test_every_status_gets_a_rule(self):
        statuses = set(AttendancePayrollRule.objects
                       .filter(company=self.company)
                       .values_list('status', flat=True))
        self.assertEqual(
            statuses,
            {value for value, _ in AttendancePayrollRule.RULE_STATUS_CHOICES},
        )

    def test_absence_still_costs_a_full_day(self):
        result = self._line_items({'days_absent': 3, 'days_late': 0, 'unpaid_days': 0})

        self.assertEqual(self._by_description(result)['Absent Deduction'], Decimal('3000'))
        self.assertEqual(
            result['total_salary_deduction_due_to_late_and_absent'], Decimal('3000'))

    def test_half_day_is_still_free_until_somebody_configures_it(self):
        """The old code had no half-day branch at all, so a half day paid in full."""
        result = self._line_items({'days_absent': 0, 'days_late': 0, 'unpaid_days': 0,
                                   'days_half_day': 6})

        self.assertEqual(result['line_items'], [])
        self.assertEqual(
            result['total_salary_deduction_due_to_late_and_absent'], Decimal('0.00'))

    def test_late_rule_is_seeded_inactive_when_the_company_had_the_penalty_off(self):
        rule = AttendancePayrollRule.objects.get(
            company=self.company, status=AttendanceStatus.LATE,
            location__isnull=True, department__isnull=True)

        self.assertFalse(rule.is_active)                       # allow_late_penalty defaults False
        self.assertEqual(rule.mode, AttendancePayrollRule.MODE_THRESHOLD)
        self.assertEqual(rule.occurrence_threshold, self.settings.late_days_threshold)
        self.assertEqual(rule.penalty_days, self.settings.late_days_amount)
        self.assertEqual(rule.penalty_percentage, self.settings.late_penalty_percentage)

    def test_late_penalty_matches_the_old_arithmetic(self):
        self.settings.allow_late_penalty = True
        self.settings.late_days_threshold = 3
        self.settings.late_days_amount = Decimal('1.00')
        self.settings.late_penalty_percentage = Decimal('80.00')
        self.settings.save()

        result = self._line_items({'days_absent': 0, 'days_late': 7, 'unpaid_days': 0})

        # 7 // 3 = 2 penalties, each 1000 x 1 x 80% = 800.
        self.assertEqual(self._by_description(result)['Late Deduction'], Decimal('1600'))

    def test_allow_late_penalty_false_still_suppresses_the_late_rule(self):
        """The legacy kill switch both callers pass keeps its meaning."""
        self.settings.allow_late_penalty = True
        self.settings.save()

        result = self._line_items({'days_absent': 0, 'days_late': 9, 'unpaid_days': 0},
                                  allow_late_penalty=False)

        self.assertEqual(result['line_items'], [])


class PerOccurrenceRuleTests(AttendanceRuleTestCase):

    def test_half_day_at_fifty_percent_costs_half_a_day_each(self):
        self._set_company_rule(AttendanceStatus.HALF_DAY, pay_percentage=Decimal('50'))

        result = self._line_items({'days_absent': 0, 'days_late': 0, 'unpaid_days': 0,
                                   'days_half_day': 4})

        # 1000 x 50% x 4 = 2000
        self.assertEqual(self._by_description(result)['Half Day Deduction'], Decimal('2000'))

    def test_a_status_at_full_pay_emits_no_line_item(self):
        """A seeded 100% rule exists to be edited, not to print a zero on the payslip."""
        result = self._line_items({'days_absent': 0, 'days_late': 0, 'unpaid_days': 0,
                                   'days_half_day': 5, 'days_present': 10})

        self.assertEqual(result['line_items'], [])

    def test_an_inactive_rule_deducts_nothing(self):
        self._set_company_rule(AttendanceStatus.HALF_DAY,
                               pay_percentage=Decimal('0'), is_active=False)

        result = self._line_items({'days_absent': 0, 'days_late': 0, 'unpaid_days': 0,
                                   'days_half_day': 4})

        self.assertEqual(result['line_items'], [])


class ThresholdRuleTests(AttendanceRuleTestCase):

    def test_two_half_days_deduct_a_configured_percentage(self):
        """'For every two half days, deduct 50% of a day' — the shape you asked for."""
        self._set_company_rule(
            AttendanceStatus.HALF_DAY,
            mode=AttendancePayrollRule.MODE_THRESHOLD,
            occurrence_threshold=2,
            penalty_days=Decimal('1.00'),
            penalty_percentage=Decimal('50.00'),
        )

        result = self._line_items({'days_absent': 0, 'days_late': 0, 'unpaid_days': 0,
                                   'days_half_day': 5})

        # 5 // 2 = 2 penalties, each 1000 x 1 x 50% = 500.
        self.assertEqual(self._by_description(result)['Half Day Deduction'], Decimal('1000'))

    def test_below_the_threshold_nothing_is_deducted(self):
        self._set_company_rule(
            AttendanceStatus.HALF_DAY,
            mode=AttendancePayrollRule.MODE_THRESHOLD,
            occurrence_threshold=3,
            penalty_days=Decimal('1.00'),
            penalty_percentage=Decimal('100.00'),
        )

        result = self._line_items({'days_absent': 0, 'days_late': 0, 'unpaid_days': 0,
                                   'days_half_day': 2})

        self.assertEqual(result['line_items'], [])


class ScopePrecedenceTests(AttendanceRuleTestCase):
    """Most specific wins, per status."""

    def setUp(self):
        super().setUp()
        self._set_company_rule(AttendanceStatus.HALF_DAY, pay_percentage=Decimal('90'))

    def _resolved_half_day(self, employee=None):
        employee = employee or self.employee
        location, department = attendance_rules.scope_for_employee(employee)
        rules = attendance_rules.resolve_rules(
            self.company, location, department, self.period.start_date)
        return rules[AttendanceStatus.HALF_DAY]

    def test_company_wide_applies_when_nothing_narrower_exists(self):
        self.assertEqual(self._resolved_half_day().pay_percentage, Decimal('90.00'))

    def test_location_beats_company(self):
        self._rule(AttendanceStatus.HALF_DAY, location=self.location,
                   pay_percentage=Decimal('70'))
        self.assertEqual(self._resolved_half_day().pay_percentage, Decimal('70.00'))

    def test_department_beats_location(self):
        self._rule(AttendanceStatus.HALF_DAY, location=self.location,
                   pay_percentage=Decimal('70'))
        self._rule(AttendanceStatus.HALF_DAY, department=self.department,
                   pay_percentage=Decimal('60'))
        self.assertEqual(self._resolved_half_day().pay_percentage, Decimal('60.00'))

    def test_location_and_department_together_beat_either_alone(self):
        self._rule(AttendanceStatus.HALF_DAY, location=self.location,
                   pay_percentage=Decimal('70'))
        self._rule(AttendanceStatus.HALF_DAY, department=self.department,
                   pay_percentage=Decimal('60'))
        self._rule(AttendanceStatus.HALF_DAY, location=self.location,
                   department=self.department, pay_percentage=Decimal('50'))
        self.assertEqual(self._resolved_half_day().pay_percentage, Decimal('50.00'))

    def test_a_rule_for_another_scope_is_ignored(self):
        self._rule(AttendanceStatus.HALF_DAY, location=self.other_location,
                   pay_percentage=Decimal('10'))
        self._rule(AttendanceStatus.HALF_DAY, department=self.other_department,
                   pay_percentage=Decimal('20'))
        self.assertEqual(self._resolved_half_day().pay_percentage, Decimal('90.00'))

    def test_overrides_are_per_status_not_wholesale(self):
        """A site overriding half day still inherits the company's absence rule."""
        self._rule(AttendanceStatus.HALF_DAY, location=self.location,
                   pay_percentage=Decimal('50'))

        location, department = attendance_rules.scope_for_employee(self.employee)
        rules = attendance_rules.resolve_rules(
            self.company, location, department, self.period.start_date)

        self.assertIsNone(rules[AttendanceStatus.ABSENT].location_id)
        self.assertEqual(rules[AttendanceStatus.ABSENT].pay_percentage, Decimal('0.00'))

    def test_salary_location_wins_over_working_location(self):
        """The same picker payroll uses everywhere else, so a payslip cannot straddle sites."""
        self.employee.employee_salary_location = self.other_location
        self.employee.save()
        self._rule(AttendanceStatus.HALF_DAY, location=self.other_location,
                   pay_percentage=Decimal('30'))

        self.assertEqual(self._resolved_half_day().pay_percentage, Decimal('30.00'))


class EffectiveDatingTests(AttendanceRuleTestCase):

    def test_a_rule_that_starts_after_the_period_does_not_apply(self):
        self._set_company_rule(AttendanceStatus.HALF_DAY, pay_percentage=Decimal('0'),
                               effective_from=date(2025, 6, 1))

        result = self._line_items({'days_absent': 0, 'days_late': 0, 'unpaid_days': 0,
                                   'days_half_day': 4})

        self.assertEqual(result['line_items'], [])

    def test_a_rule_that_ended_before_the_period_does_not_apply(self):
        self._set_company_rule(AttendanceStatus.HALF_DAY, pay_percentage=Decimal('0'),
                               effective_from=date(2024, 1, 1),
                               effective_to=date(2024, 12, 31))

        result = self._line_items({'days_absent': 0, 'days_late': 0, 'unpaid_days': 0,
                                   'days_half_day': 4})

        self.assertEqual(result['line_items'], [])

    def test_the_later_of_two_overlapping_rules_wins(self):
        self._set_company_rule(AttendanceStatus.HALF_DAY, pay_percentage=Decimal('80'),
                               effective_from=date(2024, 1, 1))
        self._rule(AttendanceStatus.HALF_DAY, pay_percentage=Decimal('40'),
                   effective_from=date(2024, 12, 1))

        result = self._line_items({'days_absent': 0, 'days_late': 0, 'unpaid_days': 0,
                                   'days_half_day': 2})

        # 1000 x 60% x 2 = 1200
        self.assertEqual(self._by_description(result)['Half Day Deduction'], Decimal('1200'))

    def test_rules_resolve_against_the_period_not_today(self):
        """A rule introduced now must not repriced a period that predates it."""
        self._set_company_rule(AttendanceStatus.HALF_DAY, pay_percentage=Decimal('0'),
                               effective_from=date(2030, 1, 1))

        location, department = attendance_rules.scope_for_employee(self.employee)
        resolved = attendance_rules.resolve_rules(
            self.company, location, department, self.period.start_date)

        self.assertNotIn(AttendanceStatus.HALF_DAY, resolved)


class UnpaidLeaveTests(AttendanceRuleTestCase):
    """Unpaid leave was paid in full: nothing read ``CompanyLeavePolicy.is_paid``."""

    def setUp(self):
        super().setUp()
        self.paid_policy = CompanyLeavePolicy.objects.create(
            company=self.company, leave_type='Annual', leave_days_per_year=10,
            is_paid=True,
        )
        # A non-zero allowance: LeaveRequest.clean() refuses a request with no balance
        # behind it, and an unpaid-leave policy still caps how much can be taken.
        self.unpaid_policy = CompanyLeavePolicy.objects.create(
            company=self.company, leave_type='Leave Without Pay', leave_days_per_year=15,
            is_paid=False,
        )

    def _leave(self, policy, start_day, end_day):
        """An approved leave request row, inserted without ``LeaveRequest.save()``.

        ``save()`` is the whole leave workflow: it validates the balance, builds the
        approval chain (which needs a configured signatory layer) and emails the
        employee (which needs a designation). None of that is what payroll reads -
        ``_count_unpaid_leave_days`` reads the stored dates and the policy's
        ``is_paid`` - so ``bulk_create`` gives the fixture exactly the row under test
        without dragging the leave module's own fixtures into a payroll test.
        """
        return LeaveRequest.objects.bulk_create([LeaveRequest(
            employee=self.employee, leave_policy=policy,
            leave_start_date=date(2025, 1, start_day),
            leave_end_date=date(2025, 1, end_day),
            leave_days=end_day - start_day + 1, status='Approved',
        )])[0]

    def test_working_data_splits_paid_from_unpaid_leave(self):
        # 6th-8th January 2025 are Mon-Wed, all working days.
        self._leave(self.unpaid_policy, 6, 8)
        for day in (6, 7, 8):
            self._record(day, AttendanceStatus.ON_LEAVE)
        self._leave(self.paid_policy, 13, 14)
        for day in (13, 14):
            self._record(day, AttendanceStatus.ON_LEAVE)

        data = PayrollUtils._calculate_working_data(self.employee, self.period)

        self.assertEqual(data['days_on_leave'], 5)
        self.assertEqual(data['days_on_leave_unpaid'], 3)
        self.assertEqual(data['days_on_leave_paid'], 2)
        # Leave is the only thing recorded here, so nothing is present and every other
        # working day is unrecorded.
        self.assertEqual(data['days_present'], 0)
        self.assertEqual(data['days_unrecorded'], data['total_working_days'] - 5)
        # The identity the payroll record sheet validates a row against.
        self.assertEqual(
            data['days_present'] + data['days_late'] + data['days_half_day']
            + data['days_on_leave'] + data['days_absent'] + data['days_unrecorded'],
            data['total_working_days'])

    def test_paid_leave_is_never_deducted(self):
        self._set_company_rule(
            AttendancePayrollRule.STATUS_ON_LEAVE_UNPAID, pay_percentage=Decimal('0'))

        result = self._line_items({'days_absent': 0, 'days_late': 0, 'unpaid_days': 0,
                                   'days_on_leave': 4, 'days_on_leave_unpaid': 0})

        self.assertEqual(result['line_items'], [])

    def test_unpaid_leave_is_deducted_when_the_rule_is_in_force(self):
        self._set_company_rule(
            AttendancePayrollRule.STATUS_ON_LEAVE_UNPAID, pay_percentage=Decimal('0'))

        result = self._line_items({'days_absent': 0, 'days_late': 0, 'unpaid_days': 0,
                                   'days_on_leave': 5, 'days_on_leave_unpaid': 3})

        self.assertEqual(
            self._by_description(result)['Unpaid Leave Deduction'], Decimal('3000'))

    def test_an_operator_lowering_the_leave_total_lowers_the_unpaid_part(self):
        """An edited count may reduce what the system deducts. It may never raise it."""
        self._set_company_rule(
            AttendancePayrollRule.STATUS_ON_LEAVE_UNPAID, pay_percentage=Decimal('0'))

        result = self._line_items({'days_absent': 0, 'days_late': 0, 'unpaid_days': 0,
                                   'days_on_leave': 1, 'days_on_leave_unpaid': 4})

        self.assertEqual(
            self._by_description(result)['Unpaid Leave Deduction'], Decimal('1000'))


class DoubleCountingTests(AttendanceRuleTestCase):
    """``days_present`` is a remainder and contains the statuses with no counter."""

    def test_exchanged_leave_is_not_counted_in_present_as_well(self):
        counts = attendance_rules.counts_for_rules({
            'days_present': 10, 'days_absent': 0, 'days_late': 0, 'days_half_day': 0,
            'days_on_leave': 0,
            'status_counts': {AttendanceStatus.EXCHANGED_LEAVE: 3,
                              AttendanceStatus.HOLIDAY: 1},
        })

        self.assertEqual(counts[AttendanceStatus.EXCHANGED_LEAVE], 3)
        self.assertEqual(counts[AttendanceStatus.HOLIDAY], 1)
        self.assertEqual(counts[AttendanceStatus.PRESENT], 6)

    def test_a_partial_working_data_dict_is_tolerated(self):
        """Both real callers and the older tests pass incomplete dicts."""
        counts = attendance_rules.counts_for_rules({'days_absent': 2})

        self.assertEqual(counts[AttendanceStatus.ABSENT], 2)
        self.assertEqual(counts[AttendanceStatus.PRESENT], 0)


class CapTests(AttendanceRuleTestCase):

    def test_the_combined_deduction_never_exceeds_a_month(self):
        """It used to: absence was clamped and the late penalty was added on top."""
        self.settings.allow_late_penalty = True
        self.settings.save()
        self._set_company_rule(AttendanceStatus.HALF_DAY, pay_percentage=Decimal('0'))

        result = self._line_items({'days_absent': 25, 'days_late': 30, 'unpaid_days': 0,
                                   'days_half_day': 20})

        self.assertEqual(
            result['total_salary_deduction_due_to_late_and_absent'], Decimal('30000'))

    def test_proration_is_settled_before_any_rule(self):
        result = self._line_items({'days_absent': 40, 'days_late': 0, 'unpaid_days': 25})

        by_description = self._by_description(result)
        self.assertEqual(by_description['Unpaid Days (Not Employed)'], Decimal('25000'))
        self.assertEqual(by_description['Absent Deduction'], Decimal('5000'))
        self.assertEqual(
            result['total_salary_deduction_due_to_late_and_absent'], Decimal('30000'))


class LateRuleMirrorTests(AttendanceRuleTestCase):
    """``PayrollSettings.late_*`` and the company-wide late rule must not diverge."""

    def _company_late_rule(self):
        return AttendancePayrollRule.objects.get(
            company=self.company, status=AttendanceStatus.LATE,
            location__isnull=True, department__isnull=True)

    def test_saving_payroll_settings_updates_the_rule(self):
        self.settings.allow_late_penalty = True
        self.settings.late_days_threshold = 5
        self.settings.late_days_amount = Decimal('2.00')
        self.settings.late_penalty_percentage = Decimal('60.00')
        self.settings.save()

        rule = self._company_late_rule()
        self.assertTrue(rule.is_active)
        self.assertEqual(rule.occurrence_threshold, 5)
        self.assertEqual(rule.penalty_days, Decimal('2.00'))
        self.assertEqual(rule.penalty_percentage, Decimal('60.00'))

    def test_the_mirror_does_not_recurse(self):
        """Each side writes the other; without the guard that never terminates."""
        self.settings.allow_late_penalty = True
        self.settings.late_days_threshold = 4
        self.settings.save()

        self.assertEqual(self._company_late_rule().occurrence_threshold, 4)
        self.assertEqual(
            AttendancePayrollRule.objects.filter(
                company=self.company, status=AttendanceStatus.LATE).count(), 1)

    def test_a_scoped_late_rule_is_left_alone(self):
        scoped = self._rule(
            AttendanceStatus.LATE, location=self.location,
            mode=AttendancePayrollRule.MODE_THRESHOLD, occurrence_threshold=2,
            penalty_days=Decimal('1.00'), penalty_percentage=Decimal('100.00'))

        self.settings.allow_late_penalty = True
        self.settings.late_days_threshold = 9
        self.settings.save()

        scoped.refresh_from_db()
        self.assertEqual(scoped.occurrence_threshold, 2)
        self.assertEqual(scoped.penalty_percentage, Decimal('100.00'))


class RuleValidationTests(AttendanceRuleTestCase):

    def test_effective_to_before_effective_from_is_rejected(self):
        from django.core.exceptions import ValidationError

        with self.assertRaises(ValidationError):
            self._rule(AttendanceStatus.HOLIDAY, effective_from=date(2025, 6, 1),
                       effective_to=date(2025, 1, 1))

    def test_a_location_from_another_company_is_rejected(self):
        from django.core.exceptions import ValidationError

        other = Company.objects.create(
            name='Other Co', short_name='OC', company_type='LLC',
            email='other@test.com', status='ACTIVE')
        foreign_location = CompanyLocation.objects.create(
            company=other, name='Elsewhere', short_name='EL', location_id_prefix='E',
            address_line1='9 Road', city='Khulna', country='BD')

        with self.assertRaises(ValidationError):
            self._rule(AttendanceStatus.HOLIDAY, location=foreign_location)


class EndToEndCalculationTests(AttendanceRuleTestCase):
    """Through ``_calculate_working_data`` and real attendance records, not a hand dict."""

    def test_half_day_records_produce_a_half_day_deduction(self):
        self._set_company_rule(AttendanceStatus.HALF_DAY, pay_percentage=Decimal('50'))
        # 6th, 7th, 8th January 2025 are Mon-Wed.
        for day in (6, 7, 8):
            self._record(day, AttendanceStatus.HALF_DAY)

        working_data = PayrollUtils._calculate_working_data(self.employee, self.period)
        self.assertEqual(working_data['days_half_day'], 3)

        result = self._line_items(working_data)

        self.assertEqual(
            self._by_description(result)['Half Day Deduction'], Decimal('1500'))

    def test_the_line_item_type_stays_in_the_attendance_family(self):
        """Column ordering classifies a deduction by its ``line_item_type`` prefix."""
        from service_payroll.utils.utils_payroll.deductions import ordering

        self._set_company_rule(AttendanceStatus.HALF_DAY, pay_percentage=Decimal('50'))
        result = self._line_items({'days_absent': 1, 'days_half_day': 2,
                                   'days_late': 0, 'unpaid_days': 1})

        for item in result['line_items']:
            self.assertEqual(
                ordering.family_for_line_item_type(item['line_item_type']),
                ordering.ATTENDANCE_FAMILY,
                f"{item['line_item_type']} would land outside the attendance family")


class SeedingTests(AttendanceRuleTestCase):
    """``default_rule_specs`` / ``ensure_default_rules``, which the migration reuses."""

    def test_only_unpaid_leave_is_date_fenced(self):
        """Everything else starts in the distant past, so historical runs reproduce."""
        fence = date(2025, 4, 1)
        specs = {spec['status']: spec for spec in attendance_rules.default_rule_specs(
            self.settings, unpaid_leave_effective_from=fence)}

        self.assertEqual(
            specs[AttendancePayrollRule.STATUS_ON_LEAVE_UNPAID]['effective_from'], fence)
        for status, spec in specs.items():
            if status == AttendancePayrollRule.STATUS_ON_LEAVE_UNPAID:
                continue
            self.assertEqual(spec['effective_from'],
                             attendance_rules.LEGACY_EFFECTIVE_FROM,
                             f'{status} must cover every historical pay period')

    def test_the_fence_keeps_earlier_periods_free_of_the_new_deduction(self):
        AttendancePayrollRule.objects.filter(
            company=self.company,
            status=AttendancePayrollRule.STATUS_ON_LEAVE_UNPAID).delete()
        self._rule(AttendancePayrollRule.STATUS_ON_LEAVE_UNPAID,
                   pay_percentage=Decimal('0'), effective_from=date(2025, 4, 1))

        # self.period starts 2025-01-01, before the fence.
        result = self._line_items({'days_absent': 0, 'days_late': 0, 'unpaid_days': 0,
                                   'days_on_leave': 4, 'days_on_leave_unpaid': 4})

        self.assertEqual(result['line_items'], [])

    def test_ensure_default_rules_never_overwrites_configuration(self):
        self._set_company_rule(AttendanceStatus.HALF_DAY, pay_percentage=Decimal('25'))

        created = attendance_rules.ensure_default_rules(self.company, self.settings)

        self.assertEqual(created, [])
        rule = AttendancePayrollRule.objects.get(
            company=self.company, status=AttendanceStatus.HALF_DAY,
            location__isnull=True, department__isnull=True)
        self.assertEqual(rule.pay_percentage, Decimal('25.00'))

    def test_ensure_default_rules_fills_only_the_gaps(self):
        AttendancePayrollRule.objects.filter(
            company=self.company, status=AttendanceStatus.HOLIDAY).delete()

        created = attendance_rules.ensure_default_rules(self.company, self.settings)

        self.assertEqual([rule.status for rule in created], [AttendanceStatus.HOLIDAY])


class AttendancePayrollRuleAPITests(APITestCase):
    """The HTTP surface, including the preview a reviewer reads before a run."""

    def setUp(self):
        # Superuser because every endpoint is wrapped in @require_permission and this
        # fixture grants none; require_permission short-circuits on is_superuser. Same
        # reasoning as BasePayrollTestCase in test_payroll_settings.
        self.user = get_user_model().objects.create_superuser(
            username='rules-api', password='pass12345', email='rules-api@test.com')
        self.client.force_authenticate(user=self.user)

        self.fixture = AttendanceRuleTestCase()
        self.fixture.setUp()
        self.company = self.fixture.company
        self.employee = self.fixture.employee
        self.period = self.fixture.period

    def test_fetch_returns_the_seeded_rules(self):
        response = self.client.get(
            reverse('attendance-payroll-rules'), {'company_id': self.company.pk})

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        statuses = {row['status'] for row in response.data}
        self.assertIn(AttendanceStatus.HALF_DAY, statuses)
        self.assertIn(AttendancePayrollRule.STATUS_ON_LEAVE_UNPAID, statuses)

    def test_fetch_without_a_company_is_a_400_not_a_500(self):
        response = self.client.get(reverse('attendance-payroll-rules'))
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    def test_creating_a_scoped_half_day_rule(self):
        response = self.client.post(reverse('attendance-payroll-rules-create'), {
            'company': self.company.pk,
            'location': self.fixture.location.pk,
            'status': AttendanceStatus.HALF_DAY,
            'mode': AttendancePayrollRule.MODE_PER_OCCURRENCE,
            'pay_percentage': '50.00',
            'effective_from': '2025-01-01',
        }, format='json')

        self.assertEqual(response.status_code, status.HTTP_201_CREATED, response.data)
        self.assertEqual(response.data['scope_label'], 'Head Office (all departments)')
        self.assertIn('50', response.data['summary'])

    def test_a_duplicate_scope_is_a_message_not_an_integrity_error(self):
        payload = {
            'company': self.company.pk,
            'status': AttendanceStatus.HALF_DAY,
            'mode': AttendancePayrollRule.MODE_PER_OCCURRENCE,
            'pay_percentage': '50.00',
            'effective_from': '2025-01-01',
        }
        self.client.post(reverse('attendance-payroll-rules-create'), payload, format='json')
        response = self.client.post(
            reverse('attendance-payroll-rules-create'), payload, format='json')

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    def test_updating_the_company_late_rule_writes_back_to_payroll_settings(self):
        rule = AttendancePayrollRule.objects.get(
            company=self.company, status=AttendanceStatus.LATE,
            location__isnull=True, department__isnull=True)

        response = self.client.patch(
            reverse('attendance-payroll-rules-update', args=[rule.pk]),
            {'is_active': True, 'occurrence_threshold': 4,
             'penalty_percentage': '55.00'}, format='json')

        self.assertEqual(response.status_code, status.HTTP_200_OK, response.data)
        settings_row = PayrollSettings.objects.get(company=self.company)
        self.assertTrue(settings_row.allow_late_penalty)
        self.assertEqual(settings_row.late_days_threshold, 4)
        self.assertEqual(settings_row.late_penalty_percentage, Decimal('55.00'))

    def test_preview_prices_the_rules_without_writing_anything(self):
        AttendancePayrollRule.objects.filter(
            company=self.company, status=AttendanceStatus.HALF_DAY,
            location__isnull=True, department__isnull=True).delete()
        AttendancePayrollRule.objects.create(
            company=self.company, status=AttendanceStatus.HALF_DAY,
            mode=AttendancePayrollRule.MODE_PER_OCCURRENCE,
            pay_percentage=Decimal('50'), effective_from=date(2000, 1, 1))
        for day in (6, 7):
            self.fixture._record(day, AttendanceStatus.HALF_DAY)

        response = self.client.get(reverse('attendance-payroll-rules-preview'), {
            'employee_id': self.employee.employee_id,
            'pay_period_id': self.period.pk,
        })

        self.assertEqual(response.status_code, status.HTTP_200_OK, response.data)
        self.assertEqual(response.data['daily_wage'], '1000.00')
        descriptions = [item['description'] for item in response.data['line_items']]
        self.assertEqual(descriptions, ['Half Day Deduction'])
        self.assertEqual(response.data['line_items'][0]['amount'], '1000')
        self.assertEqual(response.data['day_counts'][AttendanceStatus.HALF_DAY], 2)

    def test_preview_needs_both_parameters(self):
        response = self.client.get(reverse('attendance-payroll-rules-preview'),
                                   {'employee_id': self.employee.employee_id})
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    def test_utils_lists_the_status_and_mode_choices(self):
        response = self.client.get(reverse('attendance-payroll-rules-utils'),
                                   {'static': 'true'})

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertIn('status_choices', response.data)
        self.assertIn('mode_choices', response.data)

    def test_utils_returns_the_selectors_the_forms_bind_to(self):
        """The exact payload shape the settings page unwraps.

        `add_choices` returns a bare `{value: label}` map; `add_queryset` wraps its rows
        in `{count, next, results}`. The page reads both from this one response, so a
        change to either shape breaks a dropdown silently rather than loudly.
        """
        response = self.client.get(reverse('attendance-payroll-rules-utils'), {
            'company_id': self.company.pk,
            'location': 'true',
            'department': 'true',
            'employee': 'true',
            'pay_period': 'true',
        })

        self.assertEqual(response.status_code, status.HTTP_200_OK, response.data)
        for key in ('locations', 'departments', 'employees', 'payperiods'):
            self.assertIn(key, response.data)
            self.assertIn('results', response.data[key],
                          f'{key} must keep the add_queryset envelope')

        period_names = [row['period_name'] for row in response.data['payperiods']['results']]
        self.assertIn(self.period.period_name, period_names)

    def test_status_choices_cover_every_rule_status(self):
        response = self.client.get(reverse('attendance-payroll-rules-utils'),
                                   {'static': 'true'})

        self.assertEqual(
            set(response.data['status_choices'].keys()),
            {value for value, _ in AttendancePayrollRule.RULE_STATUS_CHOICES},
        )
        self.assertEqual(
            set(response.data['mode_choices'].keys()),
            {AttendancePayrollRule.MODE_PER_OCCURRENCE,
             AttendancePayrollRule.MODE_THRESHOLD},
        )

    def test_preview_response_carries_every_field_the_modal_renders(self):
        response = self.client.get(reverse('attendance-payroll-rules-preview'), {
            'employee_id': self.employee.employee_id,
            'pay_period_id': self.period.pk,
        })

        self.assertEqual(response.status_code, status.HTTP_200_OK, response.data)
        for key in ('employee_id', 'pay_period', 'daily_wage', 'scope',
                    'day_counts', 'rules_in_force', 'line_items', 'total'):
            self.assertIn(key, response.data)
        self.assertIn('location', response.data['scope'])
        self.assertIn('department', response.data['scope'])


class ListFilterTests(APITestCase):
    """Every filter the settings page can send, against the list endpoint.

    The table's search box was inert before these existed: `TableView` renders the
    rows it is handed and does no filtering of its own, so a list endpoint that
    accepts no `search` parameter silently ignores whatever is typed.
    """

    def setUp(self):
        self.user = get_user_model().objects.create_superuser(
            username='rules-filter', password='pass12345', email='rules-filter@test.com')
        self.client.force_authenticate(user=self.user)

        self.fixture = AttendanceRuleTestCase()
        self.fixture.setUp()
        self.company = self.fixture.company
        self.location = self.fixture.location
        self.department = self.fixture.department

        # A scoped rule to filter towards, alongside the seeded company-wide set.
        self.scoped = AttendancePayrollRule.objects.create(
            company=self.company,
            location=self.location,
            department=self.department,
            status=AttendanceStatus.HALF_DAY,
            mode=AttendancePayrollRule.MODE_PER_OCCURRENCE,
            pay_percentage=Decimal('50.00'),
            effective_from=date(2025, 1, 1),
        )

    def _get(self, **params):
        params.setdefault('company_id', self.company.pk)
        response = self.client.get(reverse('attendance-payroll-rules'), params)
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.data)
        return response.data

    def test_status_filter(self):
        rows = self._get(status=AttendanceStatus.HALF_DAY)
        self.assertTrue(rows)
        self.assertEqual({r['status'] for r in rows}, {AttendanceStatus.HALF_DAY})

    def test_location_filter(self):
        rows = self._get(location_id=self.location.pk)
        self.assertTrue(rows)
        self.assertEqual({r['location'] for r in rows}, {self.location.pk})

    def test_department_filter(self):
        rows = self._get(department_id=self.department.pk)
        self.assertTrue(rows)
        self.assertEqual({r['department'] for r in rows}, {self.department.pk})

    def test_is_active_filter_both_ways(self):
        self.scoped.is_active = False
        self.scoped.save(update_fields=['is_active'])

        active = self._get(is_active='true')
        self.assertTrue(active)
        self.assertNotIn(self.scoped.pk, [r['id'] for r in active])
        self.assertEqual({r['is_active'] for r in active}, {True})

        # Not the only inactive row: the seeded late rule is inactive whenever the
        # company has allow_late_penalty off, which this fixture does.
        inactive = self._get(is_active='false')
        self.assertIn(self.scoped.pk, [r['id'] for r in inactive])
        self.assertEqual({r['is_active'] for r in inactive}, {False})

    def test_is_active_garbage_is_ignored_not_an_error(self):
        """A junk value must not silently mean 'false' and hide every active rule."""
        rows = self._get(is_active='maybe')
        self.assertEqual(len(rows), AttendancePayrollRule.objects.filter(
            company=self.company).count())

    def test_search_matches_status(self):
        rows = self._get(search='half')
        self.assertTrue(rows)
        self.assertEqual({r['status'] for r in rows}, {AttendanceStatus.HALF_DAY})

    def test_search_matches_the_scope(self):
        rows = self._get(search=self.location.name.split()[0])
        self.assertIn(self.scoped.pk, [r['id'] for r in rows])

    def test_search_matches_the_rule_type(self):
        rows = self._get(search='threshold')
        self.assertTrue(rows)
        self.assertEqual(
            {r['mode'] for r in rows}, {AttendancePayrollRule.MODE_THRESHOLD})

    def test_search_words_narrow_rather_than_widen(self):
        """Two words AND together; the second must not pull in extra rows."""
        one_word = self._get(search='half')
        two_words = self._get(search=f'half {self.location.name.split()[0]}')
        self.assertLessEqual(len(two_words), len(one_word))
        self.assertIn(self.scoped.pk, [r['id'] for r in two_words])

    def test_search_with_no_match_returns_empty_not_everything(self):
        self.assertEqual(self._get(search='zzzznotarule'), [])

    def test_filters_combine(self):
        rows = self._get(status=AttendanceStatus.HALF_DAY,
                         location_id=self.location.pk,
                         department_id=self.department.pk)
        self.assertEqual([r['id'] for r in rows], [self.scoped.pk])

    def test_scope_label_names_the_departments_own_location(self):
        """A department name alone is not an identifier - they are per location."""
        rule = AttendancePayrollRule.objects.create(
            company=self.company,
            department=self.department,
            status=AttendanceStatus.ABSENT,
            mode=AttendancePayrollRule.MODE_PER_OCCURRENCE,
            pay_percentage=Decimal('0.00'),
            effective_from=date(2025, 2, 1),
        )
        row = next(r for r in self._get() if r['id'] == rule.pk)
        self.assertIn(self.department.name, row['scope_label'])
        if self.department.location_id:
            self.assertIn(self.department.location.name, row['scope_label'])
        self.assertNotIn('all locations', row['scope_label'])


class DepartmentPickerTests(APITestCase):
    """`add_department` has to return enough to tell two departments apart."""

    def setUp(self):
        self.user = get_user_model().objects.create_superuser(
            username='rules-picker', password='pass12345', email='rules-picker@test.com')
        self.client.force_authenticate(user=self.user)
        self.fixture = AttendanceRuleTestCase()
        self.fixture.setUp()
        self.company = self.fixture.company

    def test_departments_carry_their_location(self):
        response = self.client.get(reverse('attendance-payroll-rules-utils'), {
            'company_id': self.company.pk, 'department': 'true',
        })
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.data)
        results = response.data['departments']['results']
        self.assertTrue(results)
        for row in results:
            self.assertIn('location__name', row)
            self.assertIn('location__id', row)

    def test_departments_are_searchable_by_location_name(self):
        """Two departments can share a name, so the location has to be searchable.

        This is the real shape of the data: one company here carries seventeen
        departments called "Civil Engineering", one per location. Searching the name
        alone cannot pick one out, so the location has to narrow it.
        """
        same_name = 'Civil Engineering'
        here = CompanyDepartment.objects.create(
            company=self.company, name=same_name, location=self.fixture.location)
        CompanyDepartment.objects.create(
            company=self.company, name=same_name, location=self.fixture.other_location)

        def search(term):
            response = self.client.get(reverse('attendance-payroll-rules-utils'), {
                'company_id': self.company.pk,
                'department': 'true',
                'department_search': term,
            })
            self.assertEqual(response.status_code, status.HTTP_200_OK, response.data)
            return response.data['departments']['results']

        # The name alone is ambiguous - both rows come back.
        by_name = search(same_name)
        self.assertEqual(len([r for r in by_name if r['name'] == same_name]), 2)

        # Adding the location narrows to exactly one, because the words are ANDed.
        narrowed = search(f'civil {self.fixture.location.name}')
        self.assertEqual([r['id'] for r in narrowed], [here.pk])
        self.assertEqual(narrowed[0]['location__name'], self.fixture.location.name)

    def test_a_department_with_no_location_is_still_listed(self):
        """`location__in=[...]` never matches NULL, which hid these from every picker."""
        orphan = CompanyDepartment.objects.create(
            company=self.company, name='Head Office Shared Services')

        response = self.client.get(reverse('attendance-payroll-rules-utils'), {
            'company_id': self.company.pk, 'department': 'true',
        })
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        rows = response.data['departments']['results']
        self.assertIn(orphan.pk, [r['id'] for r in rows])
        self.assertIsNone(next(r for r in rows if r['id'] == orphan.pk)['location__name'])
