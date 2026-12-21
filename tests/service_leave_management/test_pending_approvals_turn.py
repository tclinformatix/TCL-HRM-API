"""Whose turn it is, on the approvals queue.

The queue endpoint answers "are you named as an approver on this?". Every
caller reads it as "may you decide this?", and the two differ constantly: HRM
creates a department-head approval row the moment a request is filed, but
`approve_leave` refuses to act on one until the line manager has gone first.

The gap was invisible from the endpoint. A caller could only find out by
submitting and reading the 400 -- which, for Nexora AI, meant a confirmation
card whose button failed after the user had already decided. `can_act_now`
closes it by reporting the same `_can_user_act_now()` the write path enforces,
so the queue and the action agree before anybody clicks.
"""
from datetime import date, timedelta

from django.contrib.auth import get_user_model
from rest_framework.test import APITestCase

from business_company.models import Company, CompanyDepartment, CompanyLocation
from employee.models import EmployeeBasicInformation
from service_leave_management.models import (
    CompanyLeavePolicy,
    CompanyLeaveSignatoryLayer,
    LeaveRequest,
    LeaveRequestApproval,
)

User = get_user_model()

QUEUE = '/api/service_leave_management/leave-management/pending-approvals/'


class PendingApprovalsTurnTests(APITestCase):
    """One person who is both line manager and department head.

    Not a contrived shape -- it is what a small company looks like, and it is
    the case that produced the duplicate rows in the first place.
    """

    def setUp(self):
        self.company = Company.objects.create(
            name='Turn Co', short_name='TRN', company_type='LLC',
            email='turn@company.com', status='ACTIVE',
        )
        self.department = CompanyDepartment.objects.create(
            company=self.company, name='Engineering',
        )
        self.location = CompanyLocation.objects.create(
            company=self.company, name='HQ', location_type='HQ',
            location_id_prefix=100, address_line1='1 Test St',
            city='Dhaka', country='BD',
        )

        def employee(emp_id, first):
            return EmployeeBasicInformation.objects.create(
                employee_id=emp_id, employee_first_name=first,
                employee_last_name='Person', employee_company=self.company,
                employee_department=self.department,
                employee_working_location=self.location,
                employee_status='Active',
                employee_joining_date=date.today() - timedelta(days=900),
            )

        self.approver = employee('TRN001', 'Ada')
        self.subject = employee('TRN002', 'Bo')
        # Somebody else entirely. A policy refuses to build approval records
        # without a signatory layer, and this one must not name the approver
        # or it would add a third row to the queue under test.
        self.signatory = employee('TRN003', 'Cy')

        # The username is what `pending_approvals` resolves the employee by.
        self.user = User.objects.create_user(
            username='TRN001', password='x', email='ada@turn.com',
            is_superuser=True,
        )

        self.policy = CompanyLeavePolicy.objects.create(
            company=self.company, leave_type='Annual Leave',
            leave_days_per_year=20, max_carry_forward_percentage=50,
            is_paid=True, include_holidays=True,
            is_line_manager_first_signatory=True,
            is_department_lead_first_signatory=True,
        )

        layer = CompanyLeaveSignatoryLayer.objects.create(
            company_leave_policy=self.policy, signatory_layer=1,
            signatory_department=self.department,
            signatory_location=self.location,
        )
        layer.signatories.add(self.signatory)

        self.request_row = LeaveRequest.objects.create(
            employee=self.subject, leave_policy=self.policy,
            leave_start_date=date.today() + timedelta(days=10),
            leave_end_date=date.today() + timedelta(days=11),
            leave_reason='Break', status='Pending',
        )
        # Whatever the model built on save is not what these tests are about.
        LeaveRequestApproval.objects.filter(
            leave_request=self.request_row).delete()

        self.line_row = LeaveRequestApproval.objects.create(
            leave_request=self.request_row, line_manager=self.approver,
            status='Pending',
        )
        self.dept_row = LeaveRequestApproval.objects.create(
            leave_request=self.request_row, department_lead=self.approver,
            status='Pending',
        )
        self.client.force_authenticate(user=self.user)

    def _rows(self):
        response = self.client.get(QUEUE)
        self.assertEqual(response.status_code, 200, response.data)
        return {row['id']: row for row in response.data}

    def test_every_row_says_whether_it_can_be_acted_on(self):
        for row in self._rows().values():
            self.assertIn('can_act_now', row)

    def test_the_department_head_row_waits_for_the_line_manager(self):
        """Both rows are returned -- work coming your way is worth seeing --
        but only one of them is a decision on offer."""
        rows = self._rows()
        self.assertIs(rows[self.line_row.id]['can_act_now'], True)
        self.assertIs(rows[self.dept_row.id]['can_act_now'], False)

    def test_it_reports_what_the_write_path_enforces(self):
        """The invariant, rather than a second opinion about it. If these ever
        disagree the queue is lying, whichever one is right."""
        for approval_id, row in self._rows().items():
            approval = LeaveRequestApproval.objects.get(id=approval_id)
            self.assertEqual(
                row['can_act_now'], approval._can_user_act_now(),
                f'approval {approval_id} disagrees with _can_user_act_now()',
            )

    def test_the_turn_moves_on_once_the_line_manager_has_gone(self):
        self.line_row.status = 'Approved'
        self.line_row.save()

        rows = self._rows()
        if self.dept_row.id in rows:
            # Still pending: the cascade did not settle it, so it is now this
            # approver's turn and the queue must say so.
            self.assertIs(rows[self.dept_row.id]['can_act_now'], True)
