"""Filing leave for somebody else is limited to employees the caller can see.

`leave-management/create/` is how HR applies leave on an employee's behalf --
from the screen, and from Nexora AI when somebody says "apply leave for Rahim".
The sibling endpoints (`leave-policy-breakdown`, `leave-request-preview`) check
that the target employee is inside the caller's own companies and locations.
The create did not, so the create permission alone was enough to file leave
for anyone in any company.
"""
from datetime import date, timedelta
from types import SimpleNamespace
from unittest import mock

from django.test import TestCase
from rest_framework.exceptions import ValidationError

from business_company.models import Company, CompanyDepartment, CompanyLocation
from employee.models import EmployeeBasicInformation
from service_leave_management.models import CompanyLeavePolicy, LeaveRequest
from service_leave_management.utils.leave_management import LeaveManagement
from system_manager.utils.private_user_data import PrivateUserData

SCOPE = 'system_manager.utils.private_user_data.PrivateUserData._get_user_company_and_location'


class OnBehalfScopeTests(TestCase):

    def setUp(self):
        self.company = Company.objects.create(
            name='Scope Co', short_name='SCP', company_type='LLC',
            email='scope@company.com', status='ACTIVE',
        )
        department = CompanyDepartment.objects.create(
            company=self.company, name='Engineering',
        )

        def location(name, prefix):
            return CompanyLocation.objects.create(
                company=self.company, name=name, location_type='HQ',
                location_id_prefix=prefix, address_line1='1 Test St',
                city='Dhaka', country='BD',
            )

        self.mine = location('My Site', 100)
        self.theirs = location('Another Site', 200)
        self.employee = EmployeeBasicInformation.objects.create(
            employee_id='SCP002', employee_first_name='Bo',
            employee_last_name='Person', employee_company=self.company,
            employee_department=department,
            employee_working_location=self.theirs, employee_status='Active',
            employee_joining_date=date.today() - timedelta(days=900),
        )
        self.policy = CompanyLeavePolicy.objects.create(
            company=self.company, leave_type='Annual Leave',
            leave_days_per_year=20, max_carry_forward_percentage=50, is_paid=True,
        )

    def _management(self, company_ids, location_ids):
        day = date.today() + timedelta(days=10)
        request = SimpleNamespace(
            data={'employee': 'SCP002', 'leave_policy': self.policy.id,
                  'leave_start_date': str(day), 'leave_end_date': str(day)},
            user=SimpleNamespace(username='SCP001', is_authenticated=True),
            FILES=SimpleNamespace(getlist=lambda name: []),
        )
        patcher = mock.patch(SCOPE, return_value=(company_ids, location_ids))
        patcher.start()
        self.addCleanup(patcher.stop)
        return LeaveManagement(request)

    def test_an_employee_at_a_location_the_caller_cannot_see_is_refused(self):
        management = self._management([self.company.id], [self.mine.id])
        with self.assertRaises(ValidationError) as caught:
            management.create_request()
        self.assertIn('do not have access to this employee', str(caught.exception))
        self.assertFalse(LeaveRequest.objects.filter(employee=self.employee).exists())

    def test_an_employee_in_another_company_is_refused(self):
        management = self._management([self.company.id + 999], [self.theirs.id])
        with self.assertRaises(ValidationError):
            management.create_request()
        self.assertFalse(LeaveRequest.objects.filter(employee=self.employee).exists())

    def test_the_check_runs_with_the_employees_own_company_and_location(self):
        management = self._management([self.company.id], [self.theirs.id])
        with mock.patch.object(PrivateUserData, 'can_action',
                               side_effect=ValidationError('stop')) as check:
            with self.assertRaises(ValidationError):
                management.create_request()
        args = check.call_args.args
        self.assertEqual(args[1], self.company.pk)
        self.assertEqual(args[2], self.theirs.pk)
