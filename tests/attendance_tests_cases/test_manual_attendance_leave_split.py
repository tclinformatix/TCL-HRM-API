"""Flipping one day of a multi-day approved leave to 'present' must not inflate usage.

Deleting a LeaveRequest does not touch EmployeeLeaveBalance on its own -- there is
no custom delete() and no post_delete receiver -- so the split path used to release
only the worked day from total_used_days and then re-charge the surviving days
through the newly created split requests. A 3-day leave against a 10-day policy that
had used all 10 days came back as 11 used / -1 available.

The correct arithmetic releases the whole original request first, then charges the
split parts: 10 - 3 + 2 = 9.
"""
from datetime import date, timedelta
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import patch

from django.test import TestCase

from attendance.models import AttendanceRecord, AttendanceSettings
from attendance.utils.utils_manual_attendance.utils_manual_attendance import (
    ManualAttendanceUtils,
)
from business_company.models import Company, CompanyDepartment, CompanyLocation
from employee.models import EmployeeBasicInformation
from service_leave_management.models import (
    CompanyLeavePolicy,
    EmployeeLeaveBalance,
    LeaveRequest,
)
from system_manager.utils.private_user_data import PrivateUserData


class ManualAttendanceLeaveSplitTest(TestCase):
    LEAVE_YEAR = 2026

    def setUp(self):
        self.company = Company.objects.create(
            name='Split Co', short_name='SPC', company_type='LLC',
            email='split@company.com', status='ACTIVE',
        )
        self.department = CompanyDepartment.objects.create(
            company=self.company, name='Engineering',
        )
        self.location = CompanyLocation.objects.create(
            company=self.company, name='HQ', location_type='HQ',
            location_id_prefix=100, address_line1='1 Test St',
            city='Dhaka', country='BD',
        )
        self.employee = EmployeeBasicInformation.objects.create(
            employee_id='SP001', employee_first_name='Split',
            employee_last_name='Test', employee_company=self.company,
            employee_department=self.department,
            employee_working_location=self.location,
            employee_status='Active',
            employee_joining_date=date(2024, 1, 1),
        )
        AttendanceSettings.objects.create(
            company=self.company,
            tracking_methods=['biometric'],
            working_days=['sunday', 'monday', 'tuesday', 'wednesday', 'thursday'],
            standard_work_hours=Decimal('8.00'),
            time_zone='Asia/Dhaka',
        )

        # include_holidays=True charges every calendar day, keeping the test about
        # the balance arithmetic rather than about the holiday calendar.
        self.policy = CompanyLeavePolicy.objects.create(
            company=self.company, leave_type='Casual Leave',
            leave_days_per_year=10, max_carry_forward_percentage=0,
            is_paid=True, include_holidays=True,
        )

        # The employee took 21-23 and that consumed the last 3 of the 10 days.
        self.leave_start = date(self.LEAVE_YEAR, 4, 21)
        self.leave_end = date(self.LEAVE_YEAR, 4, 23)
        # skip_custom_logic: the approval side effects (signatory records, email,
        # attendance sync) are not what is under test, and the balance below is
        # seeded to the post-approval figure directly.
        self.leave_request = LeaveRequest(
            employee=self.employee, leave_policy=self.policy,
            leave_start_date=self.leave_start, leave_end_date=self.leave_end,
            leave_days=3, status='Approved', balance_already_updated=True,
        )
        self.leave_request.save(skip_custom_logic=True)
        self.balance = EmployeeLeaveBalance.objects.create(
            employee=self.employee, leave_policy=self.policy,
            year=self.LEAVE_YEAR, total_used_days=10,
        )

        for offset in range(3):
            AttendanceRecord.objects.create(
                employee=self.employee,
                date=self.leave_start + timedelta(days=offset),
                status='on_leave',
            )

    def _flip_to_present(self, target_date):
        request = SimpleNamespace(
            data={
                'employee_id': self.employee.employee_id,
                'date': target_date.isoformat(),
                'status': 'present',
                'old_leave_id': str(self.policy.pk),
            },
            user=None,
            query_params={},
        )
        # The permission plumbing needs a real authenticated user; this test is about
        # the balance arithmetic, so it is stubbed out.
        with patch.object(
            PrivateUserData, '_get_user_company_and_location',
            return_value=([self.company.pk], [self.location.pk]),
        ), patch.object(
            PrivateUserData, 'can_action', return_value=True,
        ), patch.object(ManualAttendanceUtils, 'log_action', return_value=None):
            return ManualAttendanceUtils(request).update_attendance_record()

    def _reload_balance(self):
        return EmployeeLeaveBalance.objects.get(pk=self.balance.pk)

    def test_working_the_first_leave_day_releases_exactly_that_day(self):
        """21 -> present leaves 22-23 charged: 10 - 3 + 2 = 9 used, 1 available."""
        self._flip_to_present(self.leave_start)

        balance = self._reload_balance()
        self.assertEqual(balance.total_used_days, 9)
        self.assertEqual(balance.get_available_balance(), 1)

    def test_split_keeps_only_the_remaining_period_as_leave(self):
        self._flip_to_present(self.leave_start)

        requests = list(
            LeaveRequest.objects.filter(
                employee=self.employee, leave_policy=self.policy,
            ).order_by('leave_start_date')
        )
        self.assertEqual(len(requests), 1)
        self.assertEqual(requests[0].leave_start_date, date(self.LEAVE_YEAR, 4, 22))
        self.assertEqual(requests[0].leave_end_date, self.leave_end)
        self.assertEqual(requests[0].leave_days, 2)

    def test_working_a_middle_day_charges_both_split_periods_once(self):
        """22 -> present keeps 21 and 23: 10 - 3 + 1 + 1 = 9 used."""
        self._flip_to_present(date(self.LEAVE_YEAR, 4, 22))

        balance = self._reload_balance()
        self.assertEqual(balance.total_used_days, 9)

        requests = list(
            LeaveRequest.objects.filter(
                employee=self.employee, leave_policy=self.policy,
            ).order_by('leave_start_date')
        )
        self.assertEqual(
            [(r.leave_start_date, r.leave_end_date, r.leave_days) for r in requests],
            [
                (self.leave_start, self.leave_start, 1),
                (self.leave_end, self.leave_end, 1),
            ],
        )

    def test_working_every_day_of_the_leave_returns_the_whole_balance(self):
        """Three edits must land back on the 7 days used before the leave."""
        for offset in range(3):
            self._flip_to_present(self.leave_start + timedelta(days=offset))

        balance = self._reload_balance()
        self.assertEqual(balance.total_used_days, 7)
        self.assertEqual(balance.get_available_balance(), 3)
        self.assertFalse(
            LeaveRequest.objects.filter(
                employee=self.employee, leave_policy=self.policy,
            ).exists()
        )

    def test_balance_of_the_leave_year_is_credited_not_the_current_year(self):
        """The old code always reached for timezone.now().year."""
        self._flip_to_present(self.leave_start)

        self.assertEqual(
            EmployeeLeaveBalance.objects.filter(
                employee=self.employee, leave_policy=self.policy,
            ).count(),
            1,
        )
        self.assertEqual(self._reload_balance().year, self.LEAVE_YEAR)
