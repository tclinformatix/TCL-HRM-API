"""Staging's seeder: it breaks whenever a model it fills changes, and only staging would show it."""
import os
from unittest.mock import patch

from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import TestCase

from authentication.models import HRMUser
from employee.models import EmployeeBasicInformation
from service_leave_management.models import LeaveRequest
from service_payroll.models import PayrollRun
from system_manager.management import demo_company

SEEDER = 'system_manager.management.commands.seed_demo_company'
PASSWORDS = {'DEMO_PASSWORD': 'Demo-Password-1', 'ADMIN_PASSWORD': 'Admin-Password-1'}


class SeedDemoCompanyTest(TestCase):

    def setUp(self):
        # The seeder adds its people and dates to this module.
        for name in ('EMPLOYEES', 'START', 'END', 'DEMO_PASSWORD'):
            self.addCleanup(setattr, demo_company, name, getattr(demo_company, name))

    def seed(self, **env):
        with patch(f'{SEEDER}.require_staging'), patch.dict(os.environ, {**PASSWORDS, **env}):
            call_command('seed_demo_company', verbosity=0)

    def test_refuses_anything_but_staging(self):
        with patch.dict(os.environ, PASSWORDS), self.assertRaisesMessage(CommandError, 'only runs on staging'):
            call_command('seed_demo_company')
        self.assertFalse(HRMUser.objects.exists())

    def test_refuses_a_short_admin_password(self):
        with self.assertRaisesMessage(CommandError, 'ADMIN_PASSWORD'):
            self.seed(ADMIN_PASSWORD='short')

    def test_seeds_twice_without_duplicates(self):
        self.seed()
        counts = [m.objects.count() for m in (EmployeeBasicInformation, HRMUser, PayrollRun, LeaveRequest)]
        admin = HRMUser.objects.get(username='TCL10001')
        self.assertTrue(admin.is_superuser and admin.is_staff and admin.is_verified and not admin.must_change_password)
        self.assertEqual(admin.employee_profile.employee_id, 'TCL10001')
        self.assertTrue(admin.check_password('Admin-Password-1'))

        self.assertEqual(list(PayrollRun.objects.order_by('pay_period__start_date').values_list('status', flat=True)),
                         ['PAID', 'APPROVED', 'CALCULATED', 'DRAFT'])
        self.assertEqual(set(LeaveRequest.objects.values_list('status', flat=True)),
                         {'Pending', 'Approved', 'Rejected', 'Cancelled'})

        self.seed(ADMIN_PASSWORD='Another-Password-2')

        self.assertEqual([m.objects.count() for m in (EmployeeBasicInformation, HRMUser, PayrollRun, LeaveRequest)], counts)
        admin.refresh_from_db()
        self.assertTrue(admin.check_password('Admin-Password-1'), 'a re-run must keep the password')
