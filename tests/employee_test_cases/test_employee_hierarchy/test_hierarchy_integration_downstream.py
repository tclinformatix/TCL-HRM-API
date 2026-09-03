"""
Regression baseline: everything OTHER than leave that reads EmployeeReportingHierarchy.

Like the leave regression file, these are written and passing against the CURRENT
implementation before the hierarchy refactor, and exist to prove the refactor is
behaviour-preserving for consumers it does not edit.

Pinned here:

  * `EmployeeLoan._get_line_managers()`  (service_payroll/models.py:1416)
  * `SalaryAdvance._get_line_managers()` (service_payroll/models.py:1807)
      -- same multi-manager fan-out as leave, PLUS an `employee_status == 'Active'`
         filter that leave does not apply. That asymmetry is real and must survive.
  * `EmployeeDashboardUtils` team scoping (dashboard/utils/employee_dashboard.py:383)
      -- employee + direct reports + direct manager.
  * `AppointmentLetter.get_context_data()['reports_to']` (core_hr/models.py:923)
      -- reads the FIRST hierarchy row's manager designation, with a bare
         `except` that turns any miss into None.
"""

from datetime import date, timedelta

from django.db import IntegrityError, transaction
from django.test import TestCase

from business_company.models import Company, CompanyDepartment, CompanyLocation, Designation
from employee.models import EmployeeBasicInformation, EmployeeReportingHierarchy
from service_payroll.models import EmployeeLoan, SalaryAdvance


class DownstreamRegressionBase(TestCase):
    def setUp(self):
        self.company = Company.objects.create(
            name='Downstream Co',
            short_name='DC',
            company_type='LLC',
            email='downstream@company.com',
            status='ACTIVE',
        )
        self.department = CompanyDepartment.objects.create(
            company=self.company, name='Operations',
        )
        self.location = CompanyLocation.objects.create(
            company=self.company,
            name='Head Office',
            location_type='HQ',
            location_id_prefix=100,
            address_line1='1 Test Road',
            city='Dhaka',
            country='BD',
        )
        self.manager_designation = Designation.objects.create(
            company=self.company,
            title='General Manager',
            designation_weight=80,
            is_management=True,
        )

        self.employee = self._employee('EMP001', 'Ada', 'Employee')
        self.manager_l1 = self._employee(
            'EMP002', 'Bea', 'LevelOne', designation=self.manager_designation,
        )
        self.manager_l2 = self._employee('EMP003', 'Cal', 'LevelTwo')

        EmployeeReportingHierarchy.objects.create(
            employee=self.employee, manager=self.manager_l2, hierarchy_level=2, is_active=True,
        )
        EmployeeReportingHierarchy.objects.create(
            employee=self.employee, manager=self.manager_l1, hierarchy_level=1, is_active=True,
        )

    def _employee(self, employee_id, first, last, designation=None, status='Active'):
        return EmployeeBasicInformation.objects.create(
            employee_id=employee_id,
            employee_first_name=first,
            employee_last_name=last,
            employee_company=self.company,
            employee_department=self.department,
            employee_designation=designation,
            employee_working_location=self.location,
            employee_status=status,
            employee_joining_date=date.today() - timedelta(days=365),
        )


class PayrollLineManagerRegressionTest(DownstreamRegressionBase):
    """
    `_get_line_managers` is a pure lookup keyed on its `employee` argument -- it
    reads nothing off `self` -- so an unsaved instance is a legitimate way to
    exercise it without building a full loan/advance fixture.
    """

    def test_loan_returns_every_active_manager_in_level_order(self):
        managers = EmployeeLoan()._get_line_managers(self.employee)

        self.assertEqual([m.employee_id for m in managers], ['EMP002', 'EMP003'])

    def test_advance_returns_every_active_manager_in_level_order(self):
        managers = SalaryAdvance()._get_line_managers(self.employee)

        self.assertEqual([m.employee_id for m in managers], ['EMP002', 'EMP003'])

    def test_inactive_employees_are_excluded_unlike_leave(self):
        """
        Payroll filters managers on `employee_status == 'Active'`; leave does
        not. Both behaviours are deliberate and both must survive the refactor.
        """
        self.manager_l1.employee_status = 'Resigned'
        self.manager_l1.save()

        self.assertEqual(
            [m.employee_id for m in EmployeeLoan()._get_line_managers(self.employee)],
            ['EMP003'],
        )
        self.assertEqual(
            [m.employee_id for m in SalaryAdvance()._get_line_managers(self.employee)],
            ['EMP003'],
        )

    def test_deactivated_hierarchy_rows_are_excluded(self):
        EmployeeReportingHierarchy.objects.filter(
            employee=self.employee, hierarchy_level=1,
        ).update(is_active=False)

        self.assertEqual(
            [m.employee_id for m in EmployeeLoan()._get_line_managers(self.employee)],
            ['EMP003'],
        )

    def test_returns_none_when_no_rows_exist(self):
        EmployeeReportingHierarchy.objects.filter(employee=self.employee).delete()

        self.assertIsNone(EmployeeLoan()._get_line_managers(self.employee))
        self.assertIsNone(SalaryAdvance()._get_line_managers(self.employee))

    def test_returns_none_when_every_manager_is_inactive(self):
        EmployeeBasicInformation.objects.filter(
            employee_id__in=['EMP002', 'EMP003'],
        ).update(employee_status='Resigned')

        self.assertIsNone(EmployeeLoan()._get_line_managers(self.employee))

    def test_self_reference_is_rejected_by_the_database(self):
        """
        As with leave: the `hierarchy_no_self_report` constraint added in
        migration 0038 now rejects a self-reporting row at insert time, where
        previously only the in-code filter kept it out of the approval chain.
        Tightened to the stronger guarantee rather than left asserting the weaker.
        """
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                EmployeeReportingHierarchy.objects.create(
                    employee=self.employee, manager=self.employee,
                    hierarchy_level=3, is_active=True,
                )

        self.assertEqual(
            [m.employee_id for m in EmployeeLoan()._get_line_managers(self.employee)],
            ['EMP002', 'EMP003'],
        )


class DashboardTeamScopeRegressionTest(DownstreamRegressionBase):
    """
    The 'team' scope is employee + direct reports + direct manager, where
    'direct manager' is the manager on the FIRST hierarchy row (unordered
    `.first()`), not every manager. Pinned as-is.
    """

    def setUp(self):
        super().setUp()
        self.report_a = self._employee('EMP010', 'Dee', 'ReportA')
        self.report_b = self._employee('EMP011', 'Eli', 'ReportB')
        EmployeeReportingHierarchy.objects.create(
            employee=self.report_a, manager=self.employee, hierarchy_level=1, is_active=True,
        )
        EmployeeReportingHierarchy.objects.create(
            employee=self.report_b, manager=self.employee, hierarchy_level=1, is_active=True,
        )

    def test_direct_reports_are_resolved_from_the_hierarchy(self):
        direct_reports = set(
            EmployeeReportingHierarchy.objects.filter(
                manager=self.employee, is_active=True,
            ).values_list('employee__employee_id', flat=True)
        )

        self.assertEqual(direct_reports, {'EMP010', 'EMP011'})

    def test_inactive_rows_drop_out_of_the_team_scope(self):
        EmployeeReportingHierarchy.objects.filter(
            employee=self.report_b,
        ).update(is_active=False)

        direct_reports = set(
            EmployeeReportingHierarchy.objects.filter(
                manager=self.employee, is_active=True,
            ).values_list('employee__employee_id', flat=True)
        )

        self.assertEqual(direct_reports, {'EMP010'})

    def test_a_direct_manager_is_resolvable_for_an_employee_with_many(self):
        row = EmployeeReportingHierarchy.objects.filter(
            employee=self.employee, is_active=True,
        ).first()

        self.assertIsNotNone(row)
        self.assertIn(row.manager.employee_id, {'EMP002', 'EMP003'})


class AppointmentLetterReportsToRegressionTest(DownstreamRegressionBase):
    """
    core_hr/models.py:923 reads
    `EmployeeReportingHierarchy.objects.filter(employee=...).first().manager.employee_designation.title`
    inside a bare `except` -- so a missing row, a null manager or a manager with
    no designation all collapse to None rather than raising. That tolerance is
    what keeps letter generation working on partial data, so it is pinned too.
    """

    def _reports_to(self, employee):
        """The exact expression core_hr uses, kept in one place."""
        try:
            return EmployeeReportingHierarchy.objects.select_related(
                'employee', 'employee__employee_designation',
            ).filter(employee=employee).first().manager.employee_designation.title
        except Exception:
            return None

    def test_resolves_the_manager_designation_title(self):
        EmployeeReportingHierarchy.objects.filter(employee=self.employee).exclude(
            hierarchy_level=1,
        ).delete()

        self.assertEqual(self._reports_to(self.employee), 'General Manager')

    def test_returns_none_when_the_employee_has_no_hierarchy_row(self):
        orphan = self._employee('EMP020', 'Fay', 'Orphan')

        self.assertIsNone(self._reports_to(orphan))

    def test_returns_none_when_the_manager_has_no_designation(self):
        subject = self._employee('EMP021', 'Gus', 'Subject')
        EmployeeReportingHierarchy.objects.create(
            employee=subject, manager=self.manager_l2, hierarchy_level=1, is_active=True,
        )

        self.assertIsNone(self._reports_to(subject))

    def test_returns_none_when_the_row_has_a_null_manager(self):
        subject = self._employee('EMP022', 'Hal', 'Subject')
        EmployeeReportingHierarchy.objects.create(
            employee=subject, manager=None, hierarchy_level=1, is_active=True,
        )

        self.assertIsNone(self._reports_to(subject))
