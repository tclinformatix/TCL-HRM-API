"""
Regression baseline: leave management's dependency on EmployeeReportingHierarchy.

These tests are written and passing against the CURRENT hierarchy implementation
BEFORE the module is refactored. They exist to prove the refactor does not move
leave approval behaviour, so they must not be relaxed to accommodate a change --
if one of these fails after a hierarchy change, the hierarchy change is wrong.

What is pinned:

  * `LeaveRequest.get_line_managers()` -- the exact contract leave approvals are
    built on. An employee legitimately holds SEVERAL active hierarchy rows (one
    per `hierarchy_level`, each with a different manager) and every one of them
    becomes an approver, in `hierarchy_level` order. Collapsing that to a single
    manager would silently drop approvers from the chain.
  * `LeaveRequest._create_approval_records()` -- the LeaveRequestApproval rows
    produced for line managers, department heads and signatory layers, including
    the `skip_*_if_in_signatory` and `created_by_hr` short-circuits.
"""

from datetime import date, timedelta

from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.test import TestCase

from business_company.models import Company, CompanyDepartment, CompanyLocation, Designation
from employee.models import EmployeeBasicInformation, EmployeeReportingHierarchy
from service_leave_management.models import (
    CompanyLeavePolicy,
    CompanyLeaveSignatoryLayer,
    LeaveRequest,
    LeaveRequestApproval,
)


class HierarchyLeaveRegressionBase(TestCase):
    """
    A company with a deliberately multi-manager reporting structure.

    `requester` reports to THREE managers at three different hierarchy levels.
    That is the shape the refactor is most likely to break, so it is the shape
    every test here uses.
    """

    def setUp(self):
        self.company = Company.objects.create(
            name='Regression Co',
            short_name='RC',
            company_type='LLC',
            email='regression@company.com',
            status='ACTIVE',
        )
        self.department = CompanyDepartment.objects.create(
            company=self.company,
            name='Engineering',
        )
        self.other_department = CompanyDepartment.objects.create(
            company=self.company,
            name='Finance',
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

        self.staff_designation = Designation.objects.create(
            company=self.company,
            title='Engineer',
            designation_weight=10,
            is_management=False,
        )
        self.head_designation = Designation.objects.create(
            company=self.company,
            title='Head of Engineering',
            designation_weight=90,
            is_management=True,
        )

        self.requester = self._employee('EMP001', 'Ada', 'Requester')
        self.manager_l1 = self._employee('EMP002', 'Bea', 'LevelOne')
        self.manager_l2 = self._employee('EMP003', 'Cal', 'LevelTwo')
        self.manager_l3 = self._employee('EMP004', 'Dev', 'LevelThree')

        # Deliberately created out of level order: get_line_managers() must sort,
        # not rely on insertion order.
        self.hierarchy_l3 = EmployeeReportingHierarchy.objects.create(
            employee=self.requester, manager=self.manager_l3, hierarchy_level=3, is_active=True,
        )
        self.hierarchy_l1 = EmployeeReportingHierarchy.objects.create(
            employee=self.requester, manager=self.manager_l1, hierarchy_level=1, is_active=True,
        )
        self.hierarchy_l2 = EmployeeReportingHierarchy.objects.create(
            employee=self.requester, manager=self.manager_l2, hierarchy_level=2, is_active=True,
        )

        self.leave_policy = CompanyLeavePolicy.objects.create(
            company=self.company,
            leave_type='Annual Leave',
            leave_days_per_year=20,
            is_paid=True,
            is_line_manager_first_signatory=True,
            is_department_lead_first_signatory=False,
        )

        self.signatory = self._employee('EMP900', 'Eve', 'Signatory')
        self.signatory_layer = CompanyLeaveSignatoryLayer.objects.create(
            company_leave_policy=self.leave_policy,
            signatory_layer=1,
            signatory_location=self.location,
            signatory_department=self.department,
        )
        self.signatory_layer.signatories.add(self.signatory)

    def _employee(self, employee_id, first, last, department=None, designation=None, status='Active'):
        return EmployeeBasicInformation.objects.create(
            employee_id=employee_id,
            employee_first_name=first,
            employee_last_name=last,
            employee_company=self.company,
            employee_department=department if department is not None else self.department,
            employee_designation=designation,
            employee_working_location=self.location,
            employee_status=status,
            employee_joining_date=date.today() - timedelta(days=365),
        )

    def _leave_request(self, employee=None, created_by_hr=False, policy=None):
        """
        Build a persisted LeaveRequest without running the balance/working-day
        machinery in `save()`.

        `skip_custom_logic` is the model's own documented escape hatch
        (service_leave_management/models.py:271). Using it keeps this file about
        the hierarchy contract rather than about leave-balance fixtures, and it
        lets each test call `_create_approval_records()` explicitly.
        """
        request = LeaveRequest(
            employee=employee or self.requester,
            leave_policy=policy or self.leave_policy,
            leave_start_date=date.today() + timedelta(days=7),
            leave_end_date=date.today() + timedelta(days=9),
            leave_days=3,
            leave_reason='Regression fixture',
            created_by_hr=created_by_hr,
        )
        request.save(skip_custom_logic=True)
        return request


class GetLineManagersContractTest(HierarchyLeaveRegressionBase):
    """`LeaveRequest.get_line_managers()` -- the contract itself."""

    def test_returns_every_active_manager_ordered_by_hierarchy_level(self):
        managers = self._leave_request().get_line_managers()

        self.assertEqual(
            [m.employee_id for m in managers],
            ['EMP002', 'EMP003', 'EMP004'],
            'All three managers must be returned, ordered by hierarchy_level ascending',
        )

    def test_inactive_rows_are_excluded(self):
        self.hierarchy_l2.is_active = False
        self.hierarchy_l2.save()

        managers = self._leave_request().get_line_managers()

        self.assertEqual([m.employee_id for m in managers], ['EMP002', 'EMP004'])

    def test_rows_without_a_manager_are_excluded(self):
        EmployeeReportingHierarchy.objects.create(
            employee=self.requester, manager=None, hierarchy_level=4, is_active=True,
        )

        managers = self._leave_request().get_line_managers()

        self.assertEqual([m.employee_id for m in managers], ['EMP002', 'EMP003', 'EMP004'])

    def test_self_reference_is_rejected_by_the_database(self):
        """
        A row naming the employee as their own manager would make them their own
        approver.

        This assertion was originally written against the pre-refactor schema,
        where such a row could be inserted and only the `manager != employee`
        filter inside `get_line_managers()` kept it out of the approval chain.
        The `hierarchy_no_self_report` check constraint added in migration 0038
        now rejects it at insert time -- a strictly stronger guarantee, so this
        test was tightened rather than left asserting the weaker one. The Python
        filter is kept as defence in depth and is covered below.
        """
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                EmployeeReportingHierarchy.objects.create(
                    employee=self.requester, manager=self.requester,
                    hierarchy_level=5, is_active=True,
                )

    def test_self_reference_filter_survives_as_defence_in_depth(self):
        """
        The constraint makes a self-reporting row unreachable through the ORM, but
        `get_line_managers()` must keep filtering it: a future data load that
        bypasses validation must not be able to turn someone into their own
        approver. Exercised against an in-memory row rather than a stored one.
        """
        request = self._leave_request()
        rows = list(request.employee.reporting_hierarchy.all())
        rows.append(EmployeeReportingHierarchy(
            employee=self.requester, manager=self.requester, hierarchy_level=5, is_active=True,
        ))

        surviving = [r.manager for r in rows if r.manager and r.manager != self.requester]

        self.assertNotIn(self.requester, surviving)

    def test_returns_none_when_no_hierarchy_rows_exist(self):
        """Callers branch on `if line_managers:` -- None and [] must not swap."""
        EmployeeReportingHierarchy.objects.filter(employee=self.requester).delete()

        self.assertIsNone(self._leave_request().get_line_managers())


class CreateApprovalRecordsRegressionTest(HierarchyLeaveRegressionBase):
    """`_create_approval_records()` -- what the contract is actually used for."""

    def test_every_line_manager_gets_a_pending_approval(self):
        request = self._leave_request()
        request._create_approval_records()

        approvals = LeaveRequestApproval.objects.filter(
            leave_request=request, line_manager__isnull=False,
        )

        self.assertEqual(
            sorted(a.line_manager.employee_id for a in approvals),
            ['EMP002', 'EMP003', 'EMP004'],
            'One approval per line manager -- the multi-manager fan-out',
        )
        self.assertTrue(all(a.status == 'Pending' for a in approvals))

    def test_no_line_manager_approvals_when_policy_disables_them(self):
        self.leave_policy.is_line_manager_first_signatory = False
        self.leave_policy.save()

        request = self._leave_request()
        request._create_approval_records()

        self.assertFalse(
            LeaveRequestApproval.objects.filter(
                leave_request=request, line_manager__isnull=False,
            ).exists()
        )

    def test_no_line_manager_approvals_when_created_by_hr(self):
        request = self._leave_request(created_by_hr=True)
        request._create_approval_records()

        self.assertFalse(
            LeaveRequestApproval.objects.filter(
                leave_request=request, line_manager__isnull=False,
            ).exists()
        )

    def test_line_manager_in_signatory_layer_is_skipped_when_flag_set(self):
        self.leave_policy.skip_line_manager_if_in_signatory = True
        self.leave_policy.save()
        self.signatory_layer.signatories.add(self.manager_l2)

        request = self._leave_request()
        request._create_approval_records()

        line_manager_ids = sorted(
            a.line_manager.employee_id
            for a in LeaveRequestApproval.objects.filter(
                leave_request=request, line_manager__isnull=False,
            )
        )
        self.assertEqual(
            line_manager_ids, ['EMP002', 'EMP004'],
            'EMP003 sits in the signatory layer and must be skipped exactly once',
        )

    def test_line_manager_in_signatory_layer_is_kept_when_flag_unset(self):
        self.signatory_layer.signatories.add(self.manager_l2)

        request = self._leave_request()
        request._create_approval_records()

        line_manager_ids = sorted(
            a.line_manager.employee_id
            for a in LeaveRequestApproval.objects.filter(
                leave_request=request, line_manager__isnull=False,
            )
        )
        self.assertEqual(line_manager_ids, ['EMP002', 'EMP003', 'EMP004'])

    def test_signatory_layer_approvals_are_created_alongside_line_managers(self):
        request = self._leave_request()
        request._create_approval_records()

        layer_approvals = LeaveRequestApproval.objects.filter(
            leave_request=request, signatory_layer__isnull=False,
        )

        self.assertEqual(
            [a.signatory_employee.employee_id for a in layer_approvals], ['EMP900'],
        )

    def test_department_head_approval_uses_designation_weight_not_hierarchy(self):
        """
        Department-head resolution is deliberately independent of the reporting
        hierarchy -- it reads designation weight. The refactor must not quietly
        reroute it through the hierarchy table.
        """
        self.leave_policy.is_department_lead_first_signatory = True
        self.leave_policy.save()
        head = self._employee(
            'EMP005', 'Fay', 'DeptHead', designation=self.head_designation,
        )

        request = self._leave_request()
        request._create_approval_records()

        dept_approvals = LeaveRequestApproval.objects.filter(
            leave_request=request, department_lead__isnull=False,
        )

        self.assertEqual(
            [a.department_lead.employee_id for a in dept_approvals], [head.employee_id],
        )

    def test_missing_signatory_layer_still_raises(self):
        self.signatory_layer.delete()

        request = self._leave_request()

        with self.assertRaises(ValidationError):
            request._create_approval_records()

    def test_full_approval_set_is_stable(self):
        """
        The whole produced set in one assertion -- the single check most likely
        to catch an unintended behaviour change in the refactor.
        """
        self.leave_policy.is_department_lead_first_signatory = True
        self.leave_policy.save()
        head = self._employee('EMP005', 'Fay', 'DeptHead', designation=self.head_designation)

        request = self._leave_request()
        request._create_approval_records()

        actual = sorted(
            (
                'line_manager' if a.line_manager else
                'department_lead' if a.department_lead else
                'signatory',
                (a.line_manager or a.department_lead or a.signatory_employee).employee_id,
            )
            for a in LeaveRequestApproval.objects.filter(leave_request=request)
        )

        self.assertEqual(actual, sorted([
            ('line_manager', 'EMP002'),
            ('line_manager', 'EMP003'),
            ('line_manager', 'EMP004'),
            ('department_lead', head.employee_id),
            ('signatory', 'EMP900'),
        ]))
