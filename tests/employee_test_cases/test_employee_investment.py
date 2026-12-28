"""
Employee investment declarations on the ERP signatory engine.

Pins the self-service and HR flows (draft -> submit -> ERP chain), the handler's
reaction to ERP's decisions, and that HR sees every declaration, drafts included.
ERP itself is mocked: only the calls HRM makes to it, and what HRM does with its
callbacks, are under test here.
"""
import datetime as dt
from unittest import mock

from django.utils import timezone
from rest_framework.test import APIClient

from employee.models import EmployeeInvestments
from employee.utils.utils_employee_investment.utils_signatory_handler import (
    EmployeeInvestmentSignatoryHandler,
)
from signatory_bridge.registry import get_task_handler

from ..dashboard_test_cases.test_workspace_foundation import WorkspaceTestBase

REQUESTS = '/api/employee/employee/employee-investment-requests/'
MANAGEMENT = '/api/employee/employee/employee-investment-management/'
REQUEST_ERP_CLIENT = 'employee.utils.utils_employee_investment.employee_investment_requests.ERPSignatoryClient'
MANAGEMENT_ERP_CLIENT = 'employee.utils.utils_employee_investment.employee_investment_management.ERPSignatoryClient'
REQUEST_FEATURE = 'employee-investment-request'


class EmployeeInvestmentTestBase(WorkspaceTestBase):

    def setUp(self):
        super().setUp()
        bulk = mock.patch('signatory_bridge.client.fetch_signatory_bulk', return_value={})
        bulk.start()
        self.addCleanup(bulk.stop)

        self.subject = self.employee(self.alpha, self.alpha_hq)
        self.subject_user = self.user(self.subject.employee_id, self.subject)
        self.grant(self.subject_user, *[(REQUEST_FEATURE, a) for a in ('view', 'create', 'update', 'cancel', 'submit')])

        self.hr = self.employee(self.alpha, self.alpha_hq)
        self.hr_user = self.user(self.hr.employee_id, superuser=True)

        self.today = timezone.localdate()

    def client_for(self, user):
        client = APIClient()
        client.force_authenticate(user)
        return client

    def draft_payload(self, **overrides):
        payload = {
            'fiscal_year': str(self.today.year),
            'investment_type': 'Stocks',
            'investment_amount': '1500.00',
            'investment_date': str(self.today),
        }
        payload.update(overrides)
        return payload

    def create_own(self, **overrides):
        response = self.client_for(self.subject_user).post(f'{REQUESTS}create/', self.draft_payload(**overrides), format='json')
        self.assertEqual(response.status_code, 200, response.data)
        return EmployeeInvestments.objects.get(pk=response.data['id'])


class SelfServiceFlowTest(EmployeeInvestmentTestBase):

    def test_create_is_a_draft_owned_by_the_employee(self):
        investment = self.create_own()

        self.assertEqual(investment.declaration_status, 'Draft')
        self.assertEqual(investment.employee, self.subject)
        self.assertFalse(investment.created_by_hr)

    def test_validation(self):
        client = self.client_for(self.subject_user)
        future = str(self.today + dt.timedelta(days=2))
        for payload in (
            self.draft_payload(investment_amount='0'),
            self.draft_payload(investment_date=future),
            self.draft_payload(fiscal_year='20x5'),
            self.draft_payload(fiscal_year=str(self.today.year + 3)),
            self.draft_payload(maturity_date=str(self.today - dt.timedelta(days=1))),
        ):
            self.assertEqual(client.post(f'{REQUESTS}create/', payload, format='json').status_code, 400, payload)

    def test_duplicate_declaration_is_refused_unless_the_first_was_cancelled(self):
        investment = self.create_own()
        client = self.client_for(self.subject_user)
        self.assertEqual(client.post(f'{REQUESTS}create/', self.draft_payload(), format='json').status_code, 400)

        self.assertEqual(client.patch(f'{REQUESTS}{investment.pk}/cancel/').status_code, 200)
        self.create_own()

    def test_list_flags(self):
        self.create_own()
        row = self.client_for(self.subject_user).get(f'{REQUESTS}fetch/').data['results'][0]
        self.assertTrue(row['can_edit'])
        self.assertTrue(row['can_cancel'])
        self.assertNotIn('can_delete', row)

    def test_submit_opens_the_erp_chain(self):
        investment = self.create_own()

        with mock.patch(REQUEST_ERP_CLIENT) as client:
            response = self.client_for(self.subject_user).post(f'{REQUESTS}{investment.pk}/submit/')

        self.assertEqual(response.status_code, 200, response.data)
        investment.refresh_from_db()
        self.assertEqual(investment.declaration_status, 'Pending')
        kwargs = client.return_value.create_approvals.call_args.kwargs
        self.assertIs(kwargs['replace_stale'], True)
        self.assertEqual(kwargs['task_type'], 'employee_investment')
        self.assertEqual(kwargs['hrm_object_id'], investment.pk)
        self.assertEqual(kwargs['submitter_employee_id'], self.subject.employee_id)

    def test_a_submitted_declaration_cannot_be_edited_or_cancelled(self):
        investment = self.create_own()
        with mock.patch(REQUEST_ERP_CLIENT):
            self.client_for(self.subject_user).post(f'{REQUESTS}{investment.pk}/submit/')

        client = self.client_for(self.subject_user)
        self.assertEqual(client.patch(f'{REQUESTS}{investment.pk}/update/', {'investment_amount': '10'}, format='json').status_code, 400)
        self.assertEqual(client.patch(f'{REQUESTS}{investment.pk}/cancel/').status_code, 400)

    def test_another_employee_cannot_read_it(self):
        investment = self.create_own()
        other = self.employee(self.alpha, self.alpha_hq)
        other_user = self.user(other.employee_id, other)
        self.grant(other_user, (REQUEST_FEATURE, 'view'))

        response = self.client_for(other_user).get(f'{REQUESTS}{investment.pk}/details/')
        self.assertEqual(response.status_code, 400)


class ManagementFlowTest(EmployeeInvestmentTestBase):

    def test_hr_sees_an_employees_draft(self):
        investment = self.create_own()

        client = self.client_for(self.hr_user)
        listing = client.get(f'{MANAGEMENT}fetch/', {'company_id': self.alpha.pk})
        self.assertEqual(listing.data['count'], 1)
        self.assertEqual(client.get(f'{MANAGEMENT}{investment.pk}/details/').status_code, 200)

    def test_hr_creates_and_submits_on_behalf_of_an_employee(self):
        client = self.client_for(self.hr_user)
        response = client.post(
            f'{MANAGEMENT}create/', self.draft_payload(employee=self.subject.employee_id), format='json',
        )
        self.assertEqual(response.status_code, 200, response.data)
        investment = EmployeeInvestments.objects.get(pk=response.data['id'])
        self.assertTrue(investment.created_by_hr)
        self.assertEqual(investment.employee, self.subject)

        with mock.patch(MANAGEMENT_ERP_CLIENT) as erp:
            self.assertEqual(client.post(f'{MANAGEMENT}{investment.pk}/submit/').status_code, 200)
        investment.refresh_from_db()
        self.assertEqual(investment.declaration_status, 'Pending')
        erp.return_value.create_approvals.assert_called_once()

    def test_hr_can_cancel_a_pending_declaration(self):
        investment = self.create_own()
        investment.declaration_status = 'Pending'
        investment.save(update_fields=['declaration_status'])

        response = self.client_for(self.hr_user).patch(f'{MANAGEMENT}{investment.pk}/cancel/')
        self.assertEqual(response.status_code, 200, response.data)
        investment.refresh_from_db()
        self.assertEqual(investment.declaration_status, 'Cancelled')

    def test_other_company_is_refused(self):
        response = self.client_for(self.subject_user).get(f'{MANAGEMENT}fetch/', {'company_id': self.alpha.pk})
        self.assertEqual(response.status_code, 403)


class SignatoryHandlerTest(EmployeeInvestmentTestBase):

    def setUp(self):
        super().setUp()
        self.handler = EmployeeInvestmentSignatoryHandler()
        self.investment = self.create_own()
        self.investment.declaration_status = 'Pending'
        self.investment.save(update_fields=['declaration_status'])

    def status(self):
        self.investment.refresh_from_db()
        return self.investment.declaration_status

    def test_is_registered(self):
        self.assertIsInstance(get_task_handler('employee_investment'), EmployeeInvestmentSignatoryHandler)

    def test_approve_then_reject_then_reopen(self):
        self.handler.on_approved(self.investment.pk, {})
        self.assertEqual(self.status(), 'Approved')
        self.handler.on_rejected(self.investment.pk, {})
        self.assertEqual(self.status(), 'Rejected')
        self.handler.on_layer_advanced(self.investment.pk, [], {})
        self.assertEqual(self.status(), 'Pending')

    def test_a_cancelled_declaration_ignores_erp(self):
        self.investment.declaration_status = 'Cancelled'
        self.investment.save(update_fields=['declaration_status'])

        self.handler.on_approved(self.investment.pk, {})
        self.handler.on_rejected(self.investment.pk, {})
        self.assertEqual(self.status(), 'Cancelled')
