"""
Earned leave accrual (service_leave_management.tasks.process_monthly_earned_leave_accrual)
and the periodic task that runs it.

The policy grants `leave_earned_for_number_of_days` days for every `number_of_days`
days the employee was present or late this year. Each run recomputes this year's
balance from scratch -- carry forward + earned - used, capped at
`max_earned_leave_balance` -- and the run on 31 December carries the result into
next year. Saving an active earned leave policy schedules the run for the company.
"""
import datetime as dt
from unittest import mock

from django.utils import timezone
from django_celery_beat.models import PeriodicTask

from attendance.models import AttendanceRecord
from service_leave_management.models import CompanyLeavePolicy, EmployeeLeaveBalance, EncashmentRequest
from service_leave_management.tasks import process_monthly_earned_leave_accrual

from ..dashboard_test_cases.test_workspace_foundation import WorkspaceTestBase

YEAR = 2026


def at(day):
    return mock.patch(
        'django.utils.timezone.now',
        return_value=timezone.make_aware(dt.datetime.combine(day, dt.time(23, 59))),
    )


class EarnedLeaveAccrualTest(WorkspaceTestBase):

    def setUp(self):
        super().setUp()
        self.policy = CompanyLeavePolicy.objects.create(
            company=self.alpha, leave_type='Earned Leave', include_earned_leave=True,
            employee_eligibilty=6, number_of_days=18, leave_earned_for_number_of_days=1,
            max_earned_leave_balance=40,
        )
        self.subject = self.employee(self.alpha, self.alpha_hq)
        self.subject.employee_joining_date = dt.date(YEAR - 2, 1, 1)
        self.subject.save()

    def attend(self, days, status='present', start=dt.date(YEAR, 1, 1), employee=None):
        AttendanceRecord.objects.bulk_create([
            AttendanceRecord(employee=employee or self.subject, date=start + dt.timedelta(days=i), status=status)
            for i in range(days)
        ])

    def run_on(self, day):
        with at(day):
            return process_monthly_earned_leave_accrual(self.alpha.pk)

    def balance(self, year=YEAR, employee=None):
        return EmployeeLeaveBalance.objects.filter(
            employee=employee or self.subject, leave_policy=self.policy, year=year,
        ).first()

    # ---------------------------------------------------------------- earning
    def test_one_day_is_earned_for_every_eighteen_days_present(self):
        self.attend(37)

        result = self.run_on(dt.date(YEAR, 3, 31))

        self.assertTrue(result['success'], result)
        self.assertEqual(self.balance().get_available_balance(), 2)

    def test_late_days_count_and_absences_and_leave_do_not(self):
        self.attend(10, 'late')
        self.attend(8, 'present', start=dt.date(YEAR, 2, 1))
        self.attend(30, 'absent', start=dt.date(YEAR, 3, 1))
        self.attend(10, 'on_leave', start=dt.date(YEAR, 4, 1))

        self.run_on(dt.date(YEAR, 4, 30))

        self.assertEqual(self.balance().get_available_balance(), 1)

    def test_only_this_years_attendance_counts(self):
        self.attend(36, start=dt.date(YEAR - 1, 11, 1))

        self.run_on(dt.date(YEAR, 1, 31))

        self.assertEqual(self.balance().get_available_balance(), 0)

    def test_days_already_used_come_off_the_earned_total(self):
        self.attend(72)
        EmployeeLeaveBalance.objects.create(employee=self.subject, leave_policy=self.policy, year=YEAR, total_used_days=3)

        self.run_on(dt.date(YEAR, 4, 30))

        balance = self.balance()
        self.assertEqual((balance.total_used_days, balance.get_available_balance()), (3, 1))

    def test_rerunning_the_same_day_is_idempotent(self):
        self.attend(36)

        self.run_on(dt.date(YEAR, 3, 31))
        self.run_on(dt.date(YEAR, 3, 31))

        self.assertEqual(self.balance().get_available_balance(), 2)

    def test_balance_is_capped_at_the_policy_maximum(self):
        self.policy.max_earned_leave_balance = 3
        self.policy.save()
        self.attend(18 * 5)

        self.run_on(dt.date(YEAR, 6, 30))

        self.assertEqual(self.balance().get_available_balance(), 3)

    def test_inactive_and_future_joiners_earn_nothing(self):
        inactive = self.employee(self.alpha, self.alpha_hq, status='Inactive')
        future = self.employee(self.alpha, self.alpha_hq)
        future.employee_joining_date = dt.date(YEAR, 12, 1)
        future.save()
        self.attend(36, employee=inactive)

        self.run_on(dt.date(YEAR, 3, 31))

        self.assertIsNone(self.balance(employee=inactive))
        self.assertIsNone(self.balance(employee=future))

    def test_attendance_before_joining_does_not_count(self):
        self.subject.employee_joining_date = dt.date(YEAR, 2, 1)
        self.subject.save()
        self.attend(31)                                 # January, before joining
        self.attend(18, start=dt.date(YEAR, 2, 1))

        self.run_on(dt.date(YEAR, 3, 31))

        self.assertEqual(self.balance().get_available_balance(), 1)

    def test_other_companies_are_not_touched(self):
        outsider = self.employee(self.beta, self.beta_hq)
        self.attend(36, employee=outsider)

        self.run_on(dt.date(YEAR, 3, 31))

        self.assertFalse(EmployeeLeaveBalance.objects.filter(employee=outsider).exists())

    def test_company_without_an_active_policy_is_a_no_op(self):
        self.policy.is_active = False
        self.policy.save()
        self.attend(36)

        result = self.run_on(dt.date(YEAR, 3, 31))

        self.assertEqual(result['processed'], 0)
        self.assertIsNone(self.balance())

    def test_usage_between_runs_comes_off_immediately(self):
        self.attend(54)
        self.run_on(dt.date(YEAR, 3, 31))

        balance = self.balance()
        balance.total_used_days += 2
        balance.save()

        self.assertEqual(self.balance().get_available_balance(), 1)
        self.run_on(dt.date(YEAR, 3, 31))
        self.assertEqual(self.balance().get_available_balance(), 1)

    def test_approved_encashment_stays_deducted_after_the_next_run(self):
        self.attend(18 * 10)
        self.run_on(dt.date(YEAR, 6, 30))
        balance = self.balance()
        EncashmentRequest.objects.create(employee=self.subject, number_of_days_requested=4, status='Approved')
        balance.leave_balance -= 4                      # what the ERP approval handler does
        balance.save(update_fields=['leave_balance'])

        self.run_on(dt.date(YEAR, 6, 30))

        self.assertEqual(self.balance().get_available_balance(), 6)

    # ---------------------------------------------------------------- year end
    def test_year_end_run_carries_the_balance_into_next_year(self):
        self.attend(18 * 6)

        self.run_on(dt.date(YEAR, 12, 31))

        next_year = self.balance(YEAR + 1)
        self.assertEqual((next_year.carry_forward_balance, next_year.get_available_balance()), (6, 6))

    def test_the_carried_balance_survives_the_first_run_of_the_new_year(self):
        self.attend(18 * 6)
        self.run_on(dt.date(YEAR, 12, 31))
        self.attend(18, start=dt.date(YEAR + 1, 1, 1))

        self.run_on(dt.date(YEAR + 1, 1, 31))

        next_year = self.balance(YEAR + 1)
        self.assertEqual(next_year.carry_forward_balance, 6)
        self.assertEqual(next_year.get_available_balance(), 7)

    def test_carry_forward_respects_the_cap(self):
        self.policy.max_earned_leave_balance = 4
        self.policy.save()
        self.attend(18 * 6)

        self.run_on(dt.date(YEAR, 12, 31))

        self.assertEqual(self.balance(YEAR + 1).carry_forward_balance, 4)


class EarnedLeaveScheduleTest(WorkspaceTestBase):

    TASK = 'service_leave_management.tasks.process_monthly_earned_leave_accrual'

    def earned_policy(self, **fields):
        return CompanyLeavePolicy.objects.create(
            company=self.alpha, leave_type='Earned Leave', include_earned_leave=True,
            employee_eligibilty=6, number_of_days=18, leave_earned_for_number_of_days=1, **fields,
        )

    def scheduled(self):
        return PeriodicTask.objects.filter(name=f'earned_leave_company_{self.alpha.pk}').first()

    def test_saving_an_active_earned_policy_schedules_the_accrual(self):
        self.earned_policy()

        task = self.scheduled()
        self.assertIsNotNone(task)
        self.assertEqual(task.task, self.TASK)
        self.assertTrue(task.enabled)
        self.assertEqual(task.args, f'["{self.alpha.pk}"]')

    def test_the_schedule_is_one_celery_beat_can_run(self):
        self.earned_policy()

        # DatabaseScheduler builds this exact object for every row; a value celery
        # cannot parse means beat never fires the task.
        schedule = self.scheduled().crontab.schedule
        self.assertTrue(schedule.remaining_estimate(timezone.now()).total_seconds() >= 0)

    def test_deactivating_the_policy_removes_the_schedule(self):
        policy = self.earned_policy()
        policy.is_active = False
        policy.save()

        self.assertIsNone(self.scheduled())

    def test_deleting_the_policy_removes_the_schedule(self):
        self.earned_policy().delete()

        self.assertIsNone(self.scheduled())

    def test_regular_policies_are_not_scheduled(self):
        CompanyLeavePolicy.objects.create(company=self.alpha, leave_type='Casual Leave', leave_days_per_year=10)

        self.assertIsNone(self.scheduled())

    def test_migration_schedules_policies_saved_before_the_fix(self):
        import importlib
        from django.apps import apps

        self.earned_policy()
        PeriodicTask.objects.all().delete()  # as left by the old, unparseable schedule

        importlib.import_module(
            'service_leave_management.migrations.0034_schedule_earned_leave_accrual'
        ).schedule_earned_leave_accrual(apps, None)

        task = self.scheduled()
        self.assertEqual((task.task, task.enabled), (self.TASK, True))
        self.assertEqual(task.crontab.day_of_month, '*')
        task.crontab.schedule  # parses


class EarnedLeaveScheduleIsolationTest(EarnedLeaveAccrualTest):
    """B10/B11: unrelated policy edits must not stop accrual, and one employee's
    database error must not roll back everybody else."""

    def task(self):
        return PeriodicTask.objects.filter(name=f'earned_leave_company_{self.alpha.pk}')

    def test_editing_another_policy_keeps_the_earned_leave_schedule(self):
        self.assertTrue(self.task().exists())
        casual = CompanyLeavePolicy.objects.create(company=self.alpha, leave_type='Casual Leave', leave_days_per_year=10)
        casual.leave_days_per_year = 12
        casual.save()
        casual.delete()

        self.assertTrue(self.task().exists())

    def test_schedule_goes_when_the_last_earned_policy_is_deactivated(self):
        self.policy.is_active = False
        self.policy.save()

        self.assertFalse(self.task().exists())

    def test_a_database_error_for_one_employee_does_not_lose_the_rest(self):
        from django.db import IntegrityError
        other = self.employee(self.alpha, self.alpha_hq)
        other.employee_joining_date = dt.date(YEAR - 2, 1, 1)
        other.save()
        self.attend(37)
        self.attend(37, employee=other)
        real_get_or_create = EmployeeLeaveBalance.objects.get_or_create

        def flaky(*args, **kwargs):
            if kwargs.get('employee') == self.subject:
                EmployeeLeaveBalance.objects.create(employee=self.subject, leave_policy=self.policy, year=YEAR)
                EmployeeLeaveBalance.objects.create(employee=self.subject, leave_policy=self.policy, year=YEAR)  # IntegrityError
            return real_get_or_create(*args, **kwargs)

        with mock.patch.object(EmployeeLeaveBalance.objects, 'get_or_create', side_effect=flaky):
            try:
                self.run_on(dt.date(YEAR, 3, 31))
            except IntegrityError:
                self.fail('the error escaped the per-employee savepoint')

        self.assertEqual(self.balance(employee=other).get_available_balance(), 2)
