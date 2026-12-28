"""A loan or advance stays with its employee: colleagues cannot touch it, HR can act on it
without it becoming HR's."""
from datetime import date
from decimal import Decimal
from unittest import mock

from employee.models import EmployeeBasicInformation
from service_payroll.models import EmployeeLoan, SalaryAdvance
from service_payroll.utils._utils_loan import utils_loan_creation_workflow as loan_workflow
from service_payroll.utils.utils_salary_advance import utils_salary_advance_creation_workflow as advance_workflow

from .test_loan_viewsets import BaseLoanAPITestCase
from .test_salary_advance_viewsets import BaseSalaryAdvanceTestCase


class OwnershipRules:
    """The signed-in user is ``self.employee``; ``self.owner`` is a colleague."""

    def edit(self, base, draft, **body):
        return getattr(self.client, self.edit_method)(
            f'{base}{draft.pk}/update/', {'remarks': 'Edited', **body}, format='json')

    def submit(self, base, draft):
        with mock.patch.object(self.workflow, 'ERPSignatoryClient') as erp:
            return self.client.post(f'{base}{draft.pk}/submit/'), erp.return_value.create_approvals

    def assert_owner(self, draft, owner):
        draft.refresh_from_db()
        self.assertEqual(draft.employee, owner)

    def test_a_colleagues_draft_is_refused_in_self_service(self):
        draft = self.draft(self.owner)

        edited = self.edit(self.own_url, draft)
        submitted, create_approvals = self.submit(self.own_url, draft)
        deleted = self.client.delete(f'{self.own_url}{draft.pk}/delete/')

        for response in (edited, submitted, deleted):
            self.assertIn(response.status_code, (400, 404))
            self.assertIn('Permission Denied', str(response.data))
        create_approvals.assert_not_called()
        self.assert_owner(draft, self.owner)
        self.assertEqual((draft.status, draft.remarks), ('DRAFT', ''))

    def test_an_employee_can_edit_submit_and_delete_their_own(self):
        draft = self.draft(self.employee)
        self.assertEqual(self.edit(self.own_url, draft).status_code, 200)
        self.assertEqual(self.client.delete(f'{self.own_url}{draft.pk}/delete/').status_code, 204)

        draft = self.draft(self.employee)
        self.assertEqual(self.submit(self.own_url, draft)[0].status_code, 201)
        self.assert_owner(draft, self.employee)
        self.assertEqual(draft.status, 'PENDING')

    def test_hr_edits_and_submits_for_the_employee_who_stays_the_owner(self):
        draft = self.draft(self.owner)

        # The edit form does not send the employee.
        self.assertEqual(self.edit(self.hr_url, draft).status_code, 200)
        self.assert_owner(draft, self.owner)
        self.assertEqual(draft.remarks, 'Edited')
        self.assertEqual(draft.updated_by, self.employee)

        response, create_approvals = self.submit(self.hr_url, draft)
        self.assertEqual(response.status_code, 201, response.data)
        self.assert_owner(draft, self.owner)
        self.assertEqual(
            create_approvals.call_args.kwargs['submitter_employee_id'], self.owner.employee_id)

    def test_naming_another_employee_in_an_edit_does_not_move_it(self):
        draft = self.draft(self.owner)

        self.assertEqual(self.edit(self.hr_url, draft, employee=self.employee.employee_id).status_code, 200)
        self.assert_owner(draft, self.owner)

    def test_hr_can_delete_an_employees_draft(self):
        draft = self.draft(self.owner)

        self.assertEqual(self.client.delete(f'{self.hr_url}{draft.pk}/delete/').status_code, 204)


class LoanOwnershipTest(OwnershipRules, BaseLoanAPITestCase):
    own_url, hr_url = '/api/service_payroll/loan/employee/', '/api/service_payroll/loan/'
    edit_method, workflow = 'patch', loan_workflow

    def setUp(self):
        super().setUp()
        self.owner = EmployeeBasicInformation.objects.create(
            employee_id='TC002', employee_first_name='Loan', employee_last_name='Owner',
            employee_company=self.company, employee_working_location=self.location,
            employee_status='Active', employee_joining_date=date(2024, 1, 1),
        )

    def draft(self, employee):
        return EmployeeLoan.objects.create(
            employee=employee, loan_type=self.loan_type, loan_amount=Decimal('10000.00'),
            interest_rate=Decimal('10.00'), loan_date=date.today(), repayment_start_date=date.today(),
            total_installments=10, installment_amount=Decimal('1000.00'),
            remaining_balance=Decimal('10000.00'),
        )


class AdvanceOwnershipTest(OwnershipRules, BaseSalaryAdvanceTestCase):
    own_url = '/api/service_payroll/salary-advances/employee/'
    hr_url = '/api/service_payroll/salary-advances/'
    edit_method, workflow = 'put', advance_workflow

    def setUp(self):
        super().setUp()
        self.owner = self.approver
        self._give_salary(self.owner)

    def draft(self, employee):
        return SalaryAdvance.objects.create(
            employee=employee, advance_amount=Decimal('5000.00'), advance_date=date.today(),
            recovery_start_period=self.next_period, recovery_installments=1,
        )
