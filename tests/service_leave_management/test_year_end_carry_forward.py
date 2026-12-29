"""Year-end carry forward.

carry = (available - pending in the closing year) x max_carry_forward_percentage,
rounded to the nearest whole day (and, for earned leave, held to
max_earned_leave_balance). The 31 December task
carries regular leave; a leave crossing New Year can count the carry it is about
to receive; and a request decided after year end re-syncs the carry.
"""
import datetime as dt
from unittest import mock

from django.core.exceptions import ValidationError
from django.test import TestCase
from django.utils import timezone

from business_company.models import Company, CompanyDepartment, CompanyLocation
from employee.models import EmployeeBasicInformation
from service_leave_management.models import (
    CompanyLeavePolicy,
    EmployeeLeaveBalance,
    LeaveRequest,
)
from service_leave_management.tasks import carry_forward_leave_balances

YEAR = 2026


def on(day):
    return mock.patch(
        'django.utils.timezone.now',
        return_value=timezone.make_aware(dt.datetime.combine(day, dt.time(23, 59))),
    )


class CarryForwardTestBase(TestCase):

    def setUp(self):
        self.company = Company.objects.create(
            name='Carry Co', short_name='CFC', company_type='LLC',
            email='cf@company.com', status='ACTIVE',
        )
        department = CompanyDepartment.objects.create(company=self.company, name='Engineering')
        location = CompanyLocation.objects.create(
            company=self.company, name='HQ', location_type='HQ', location_id_prefix=100,
            address_line1='1 Test St', city='Dhaka', country='BD',
        )
        self.employee = EmployeeBasicInformation.objects.create(
            employee_id='CF001', employee_first_name='Carry', employee_last_name='Forward',
            employee_company=self.company, employee_department=department,
            employee_working_location=location, employee_status='Active',
            employee_joining_date=dt.date(YEAR - 3, 1, 1),
        )
        # include_holidays=True charges every calendar day, keeping these tests
        # about the carry rather than about the holiday calendar.
        self.policy = CompanyLeavePolicy.objects.create(
            company=self.company, leave_type='Annual Leave', leave_days_per_year=20,
            max_carry_forward_percentage=100, is_paid=True, include_holidays=True,
        )

    def _balance(self, year, used=0, carry=0):
        balance, _ = EmployeeLeaveBalance.objects.update_or_create(
            employee=self.employee, leave_policy=self.policy, year=year,
            defaults={'total_used_days': used, 'carry_forward_balance': carry},
        )
        return balance

    def balance(self, year, policy=None):
        return EmployeeLeaveBalance.objects.filter(
            employee=self.employee, leave_policy=policy or self.policy, year=year,
        ).first()

    def pending(self, start, end, days, policy=None, status='Pending'):
        """A request row as it sits in the database, without the approval flow."""
        request = LeaveRequest(
            employee=self.employee, leave_policy=policy or self.policy,
            leave_start_date=start, leave_end_date=end, leave_days=days, status=status,
        )
        request.save(skip_custom_logic=True)
        return request

    def run_task(self, day=dt.date(YEAR, 12, 31), year=None):
        with on(day):
            return carry_forward_leave_balances(year)


class YearEndTaskTest(CarryForwardTestBase):

    def test_available_less_pending_is_carried(self):
        """20 entitled, 10 approved, 2 pending -> 8 carried."""
        self._balance(YEAR, used=10)
        self.pending(dt.date(YEAR, 12, 28), dt.date(YEAR, 12, 29), 2)

        self.run_task()

        next_year = self.balance(YEAR + 1)
        self.assertEqual(next_year.carry_forward_balance, 8)
        self.assertEqual(next_year.get_available_balance(), 28)

    def test_the_percentage_of_unused_days_is_carried(self):
        """10 unused (20 - 10 approved, 2 pending -> 8), 50% -> 4."""
        self.policy.max_carry_forward_percentage = 50
        self.policy.save()
        self._balance(YEAR, used=10)
        self.pending(dt.date(YEAR, 12, 28), dt.date(YEAR, 12, 29), 2)

        self.run_task()

        self.assertEqual(self.balance(YEAR + 1).carry_forward_balance, 4)

    def test_a_half_day_rounds_up_and_less_rounds_down(self):
        self.policy.max_carry_forward_percentage = 50
        self.policy.save()
        balance = self._balance(YEAR, used=13)          # 7 unused -> 3.5 -> 4
        self.assertEqual(balance.carry_forward_amount(), 4)

        self.policy.max_carry_forward_percentage = 20
        self.policy.save()
        balance.refresh_from_db()                       # 7 unused -> 1.4 -> 1
        self.assertEqual(balance.carry_forward_amount(), 1)

    def test_a_policy_without_carry_forward_opens_next_year_at_its_entitlement(self):
        self.policy.max_carry_forward_percentage = 0
        self.policy.save()
        self._balance(YEAR, used=2)

        self.assertEqual(self.run_task()['opened'], 1)

        next_year = self.balance(YEAR + 1)
        self.assertEqual((next_year.carry_forward_balance, next_year.total_used_days), (0, 0))
        self.assertEqual((next_year.leave_balance, next_year.get_available_balance()), (20, 20))

    def test_an_existing_next_year_row_is_not_reset_without_carry_forward(self):
        self.policy.max_carry_forward_percentage = 0
        self.policy.save()
        self._balance(YEAR + 1, used=3)

        self.assertEqual(self.run_task()['opened'], 0)

        next_year = self.balance(YEAR + 1)
        self.assertEqual((next_year.total_used_days, next_year.leave_balance), (3, 17))

    def test_someone_joining_next_year_gets_a_row_but_no_carry(self):
        self.employee.employee_joining_date = dt.date(YEAR + 1, 1, 1)
        self.employee.save()

        self.run_task()

        self.assertEqual(self.balance(YEAR + 1).carry_forward_balance, 0)
        self.assertEqual(self.balance(YEAR + 1).leave_balance, 20)

    def test_an_inactive_policy_is_not_opened(self):
        self.policy.is_active = False
        self.policy.save()

        self.run_task()

        self.assertIsNone(self.balance(YEAR + 1))

    def test_special_leave_never_carries(self):
        self.policy.is_special_leave = True
        self.policy.max_carry_forward_percentage = 50
        self.policy.save()
        self.policy.refresh_from_db()

        self.assertEqual(self.policy.max_carry_forward_percentage, 0)
        self.run_task()
        next_year = self.balance(YEAR + 1)
        self.assertEqual((next_year.carry_forward_balance, next_year.leave_balance), (0, 20))

    def test_an_untouched_year_carries_its_full_entitlement(self):
        self.run_task()

        self.assertEqual(self.balance(YEAR).total_used_days, 0)
        self.assertEqual(self.balance(YEAR + 1).carry_forward_balance, 20)

    def test_leave_already_booked_in_next_year_is_kept(self):
        """The row next year already has (a January leave approved in December)
        receives the carry; what it has used stays used."""
        self._balance(YEAR, used=14)
        self._balance(YEAR + 1, used=3)

        self.run_task()

        next_year = self.balance(YEAR + 1)
        self.assertEqual((next_year.total_used_days, next_year.carry_forward_balance), (3, 6))
        self.assertEqual(next_year.get_available_balance(), 23)

    def test_running_twice_carries_once(self):
        self._balance(YEAR, used=14)

        self.run_task()
        self.run_task()

        self.assertEqual(self.balance(YEAR + 1).carry_forward_balance, 6)

    def test_inactive_employees_are_skipped(self):
        self.employee.employee_status = 'Inactive'
        self.employee.save()
        self._balance(YEAR, used=14)

        self.run_task()

        self.assertIsNone(self.balance(YEAR + 1))

    def test_the_closing_year_is_picked_from_the_date(self):
        self._balance(YEAR, used=14)

        result = self.run_task(day=dt.date(YEAR, 12, 31))
        self.assertEqual(result['year'], YEAR)

        # The 1 January catch-up carries the year that just closed.
        result = self.run_task(day=dt.date(YEAR + 1, 1, 1))
        self.assertEqual(result['year'], YEAR)
        self.assertEqual(self.balance(YEAR + 1).carry_forward_balance, 6)


class ClosedYearResyncTest(CarryForwardTestBase):

    def test_a_december_request_rejected_in_january_raises_the_carry(self):
        self._balance(YEAR, used=15)
        request = self.pending(dt.date(YEAR, 12, 29), dt.date(YEAR, 12, 30), 2)
        self.run_task()
        self.assertEqual(self.balance(YEAR + 1).carry_forward_balance, 3)

        with on(dt.date(YEAR + 1, 1, 5)), self.captureOnCommitCallbacks(execute=True):
            request.status = 'Rejected'
            request.save()

        self.assertEqual(self.balance(YEAR + 1).carry_forward_balance, 5)

    def test_a_decision_inside_the_open_year_does_not_resync(self):
        self._balance(YEAR, used=15)
        request = self.pending(dt.date(YEAR, 12, 29), dt.date(YEAR, 12, 30), 2)

        with on(dt.date(YEAR, 12, 20)), self.captureOnCommitCallbacks(execute=True):
            request.status = 'Rejected'
            request.save()

        self.assertIsNone(self.balance(YEAR + 1))


class EarnedLeaveAcrossNewYearTest(CarryForwardTestBase):
    """Earned leave starts next year at 0, so a December-to-January leave relies
    on the carry it is about to receive."""

    def setUp(self):
        super().setUp()
        self.earned = CompanyLeavePolicy.objects.create(
            company=self.company, leave_type='Earned Leave', include_earned_leave=True,
            employee_eligibilty=0, number_of_days=18, leave_earned_for_number_of_days=1,
            max_earned_leave_balance=40, max_carry_forward_percentage=100, include_holidays=True,
        )
        EmployeeLeaveBalance.objects.create(
            employee=self.employee, leave_policy=self.earned, year=YEAR, leave_balance=6,
        )

    def evaluate(self, start, end):
        request = LeaveRequest(
            employee=self.employee, leave_policy=self.earned,
            leave_start_date=start, leave_end_date=end, leave_days=0, status='Pending',
        )
        with on(dt.date(YEAR, 12, 20)):
            return {row['year']: row for row in request.evaluate_year_balances()}

    def test_january_days_count_the_expected_carry(self):
        # 2 days in December, 2 in January: 6 - 2 = 4 will carry, covering January.
        rows = self.evaluate(dt.date(YEAR, 12, 30), dt.date(YEAR + 1, 1, 2))

        self.assertTrue(rows[YEAR]['fits'])
        self.assertEqual(rows[YEAR + 1]['expected_carry_forward'], 4)
        self.assertTrue(rows[YEAR + 1]['fits'])

    def test_january_days_beyond_the_expected_carry_do_not_fit(self):
        # 2 in December leaves 4 to carry; 5 January days need one more.
        rows = self.evaluate(dt.date(YEAR, 12, 30), dt.date(YEAR + 1, 1, 5))

        self.assertFalse(rows[YEAR + 1]['fits'])
        self.assertEqual(rows[YEAR + 1]['shortfall'], 1)

    def test_the_percentage_holds_the_expectation(self):
        self.earned.max_carry_forward_percentage = 20     # 20% of 6 = 1.2 -> 1
        self.earned.save()

        rows = self.evaluate(dt.date(YEAR + 1, 1, 1), dt.date(YEAR + 1, 1, 2))

        self.assertEqual(rows[YEAR + 1]['expected_carry_forward'], 1)
        self.assertFalse(rows[YEAR + 1]['fits'])

    def test_december_leave_cannot_take_days_promised_to_january(self):
        # 6 carries; a pending 4-day January leave counts on 4 of them.
        EmployeeLeaveBalance.objects.create(
            employee=self.employee, leave_policy=self.earned, year=YEAR + 1, leave_balance=0,
        )
        self.pending(dt.date(YEAR + 1, 1, 3), dt.date(YEAR + 1, 1, 6), 4, policy=self.earned)

        rows = self.evaluate(dt.date(YEAR, 12, 20), dt.date(YEAR, 12, 22))   # 3 days
        self.assertFalse(rows[YEAR]['fits'])
        self.assertEqual((rows[YEAR]['reason'], rows[YEAR]['shortfall']), ('next_year_commitment', 1))
        self.assertIn(str(YEAR + 1), LeaveRequest.balance_shortfall_message(rows[YEAR], False))

        rows = self.evaluate(dt.date(YEAR, 12, 20), dt.date(YEAR, 12, 21))   # 2 days
        self.assertTrue(rows[YEAR]['fits'])

    def test_earned_carry_takes_pending_off_then_applies_the_percentage(self):
        balance = self.balance(YEAR, self.earned)
        self.pending(dt.date(YEAR, 12, 29), dt.date(YEAR, 12, 29), 1, policy=self.earned)
        self.assertEqual(balance.carry_forward_amount(), 5)

        self.earned.max_carry_forward_percentage = 50     # 2.5 -> 3
        self.earned.save()
        balance.refresh_from_db()
        self.assertEqual(balance.carry_forward_amount(), 3)

        self.earned.max_carry_forward_percentage = 0
        self.earned.save()
        balance.refresh_from_db()
        self.assertEqual(balance.carry_forward_amount(), 0)


class PolicyValidationTest(CarryForwardTestBase):

    def test_a_percentage_outside_0_to_100_is_refused(self):
        for value in (-1, 101):
            self.policy.max_carry_forward_percentage = value
            with self.assertRaises(ValidationError):
                self.policy.save()

    def test_earned_leave_carry_is_held_to_the_balance_cap(self):
        policy = CompanyLeavePolicy(
            company=self.company, include_earned_leave=True,
            max_carry_forward_percentage=100, max_earned_leave_balance=40,
        )
        self.assertEqual(policy.carry_forward_days(50), 40)
