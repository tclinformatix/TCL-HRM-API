"""
Shared fixture for the hierarchy API tests.

Builds two companies so that cross-company scoping can actually be tested -- the
single-company fixture the old suite used could not have caught the leak that
motivated this refactor.
"""

from datetime import date, timedelta

from django.contrib.auth import get_user_model
from rest_framework.test import APITestCase

from audit.models import CRUDLog
from business_company.models import Company, CompanyDepartment, CompanyLocation, Designation
from employee.models import EmployeeBasicInformation, EmployeeReportingHierarchy
from manage_permissions.models import Action, Feature, Permission, UserPermission

User = get_user_model()

FEATURE_NAME = 'employee-hierarchy'
ALL_ACTIONS = ['view', 'create', 'update', 'delete', 'analysis', 'audit-view', 'audit-view-model']


class HierarchyAPITestBase(APITestCase):
    """
    Company A holds the org chart under test. Company B exists only so that a
    request for it can be refused.
    """

    def setUp(self):
        self.company = self._company('Acme Industries', 'ACME', 'acme@example.com')
        self.other_company = self._company('Rival Holdings', 'RIVAL', 'rival@example.com')

        self.department = CompanyDepartment.objects.create(company=self.company, name='Engineering')
        self.other_department = CompanyDepartment.objects.create(company=self.company, name='Finance')
        self.location = self._location(self.company, 'Head Office', 100)
        self.other_location = self._location(self.company, 'Plant', 200)

        self.designation = Designation.objects.create(
            company=self.company, title='Engineer', designation_weight=10,
        )
        self.lead_designation = Designation.objects.create(
            company=self.company, title='Engineering Lead', designation_weight=70, is_management=True,
        )

        # A three-level chain plus a second report, so trees and counts are
        # non-trivial: ceo <- lead <- engineer, and ceo <- analyst.
        self.ceo = self._employee('EMP001', 'Ada', 'Chief', designation=self.lead_designation)
        self.lead = self._employee('EMP002', 'Bea', 'Lead', designation=self.lead_designation)
        self.engineer = self._employee('EMP003', 'Cal', 'Engineer', designation=self.designation)
        self.analyst = self._employee(
            'EMP004', 'Dev', 'Analyst', department=self.other_department, designation=self.designation,
        )

        self.lead_line = self._line(self.lead, self.ceo, level=1, primary=True)
        self.engineer_line = self._line(self.engineer, self.lead, level=1, primary=True)
        self.analyst_line = self._line(self.analyst, self.ceo, level=1, primary=True)

        # The employee of the other company, for scoping assertions.
        self.rival_employee = EmployeeBasicInformation.objects.create(
            employee_id='RIV001',
            employee_first_name='Eve',
            employee_last_name='Rival',
            employee_company=self.other_company,
            employee_status='Active',
            employee_joining_date=date.today() - timedelta(days=100),
        )

        self.user = self._user('hradmin', self.ceo)
        self.client.force_authenticate(user=self.user)
        self.grant(ALL_ACTIONS)

        CRUDLog.objects.all().delete()

    # ------------------------------------------------------------------
    # fixture helpers

    @staticmethod
    def _company(name, short_name, email):
        return Company.objects.create(
            name=name, short_name=short_name, company_type='LLC', email=email, status='ACTIVE',
        )

    @staticmethod
    def _location(company, name, prefix):
        return CompanyLocation.objects.create(
            company=company, name=name, location_type='HQ', location_id_prefix=prefix,
            address_line1='1 Test Road', city='Dhaka', country='BD',
        )

    def _employee(self, employee_id, first, last, department=None, designation=None,
                  status='Active', company=None, location=None):
        return EmployeeBasicInformation.objects.create(
            employee_id=employee_id,
            employee_first_name=first,
            employee_last_name=last,
            employee_company=company or self.company,
            employee_department=department if department is not None else self.department,
            employee_designation=designation,
            employee_working_location=location or self.location,
            employee_status=status,
            employee_joining_date=date.today() - timedelta(days=365),
        )

    @staticmethod
    def _line(employee, manager, level=1, primary=False, active=True):
        return EmployeeReportingHierarchy.objects.create(
            employee=employee, manager=manager, hierarchy_level=level,
            is_primary=primary, is_active=active,
        )

    def _user(self, username, employee_profile):
        user = User.objects.create_user(
            username=username, password='testpass123', email=f'{username}@example.com',
        )
        user.employee_profile = employee_profile
        user.save()
        return user

    # ------------------------------------------------------------------
    # permission helpers

    def grant(self, actions, user=None, companies=None):
        """Grant `employee-hierarchy` x each action to a user."""
        user = user or self.user
        feature, _ = Feature.objects.get_or_create(name=FEATURE_NAME)

        permissions = []
        for action_name in actions:
            action, _ = Action.objects.get_or_create(name=action_name)
            permission, _ = Permission.objects.get_or_create(feature=feature, action=action)
            permissions.append(permission)

        grant = UserPermission.objects.create(user=user, permission_type='GRANT', is_active=True)
        grant.permission.set(permissions)
        if companies:
            grant.companies.set(companies)
        return grant

    def revoke_all(self, user=None):
        UserPermission.objects.filter(user=user or self.user).delete()

    # ------------------------------------------------------------------
    # request helpers

    def url(self, path):
        return f'/api/employee/employee-hierarchy/{path}'

    def scoped(self, path, **params):
        query = '&'.join(f'{key}={value}' for key, value in params.items() if value is not None)
        joiner = '&' if '?' in path else '?'
        base = self.url(path)
        return f'{base}{joiner}company_id={self.company.id}' + (f'&{query}' if query else '')
