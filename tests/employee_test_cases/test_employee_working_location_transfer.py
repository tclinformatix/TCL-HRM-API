"""
Working location transfer requests on the ERP signatory engine.

Pins the self-service and HR flows (draft -> submit -> ERP chain), the handler's
reaction to ERP's decisions (schedule, apply, revert), and that HR never sees an
employee's private draft. ERP itself is mocked: only the calls HRM makes to it,
and what HRM does with its callbacks, are under test here.
"""
import datetime as dt
from unittest import mock

from django.utils import timezone
from django_celery_beat.models import PeriodicTask
from rest_framework.test import APIClient

from employee.models import EmployeeWorkingLocationTransferRequest
from employee.tasks import apply_employee_working_location_transfer
from employee.utils.utils_employee_working_location_transfer.utils_signatory_handler import (
    EmployeeWorkingLocationTransferSignatoryHandler,
)

from ..dashboard_test_cases.test_workspace_foundation import WorkspaceTestBase

REQUESTS = '/api/employee/employee/employee-working-location-transfer-requests/'
MANAGEMENT = '/api/employee/employee/employee-working-location-transfer-management/'
ERP_CLIENT = (
    'employee.utils.utils_employee_working_location_transfer.'
    'utils_employee_working_location_transfer_request.ERPSignatoryClient'
)
REQUEST_FEATURE = 'employee-working-location-transfer-request'


class WorkingLocationTransferTestBase(WorkspaceTestBase):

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

        self.future = timezone.localdate() + dt.timedelta(days=10)

    def client_for(self, user):
        client = APIClient()
        client.force_authenticate(user)
        return client

    def draft_payload(self, **overrides):
        payload = {
            'transferred_location': self.alpha_annex.pk,
            'reason': 'Closer to the project site',
            'transfer_date': str(self.future),
        }
        payload.update(overrides)
        return payload

    def create_own(self, **overrides):
        response = self.client_for(self.subject_user).post(f'{REQUESTS}create/', self.draft_payload(**overrides), format='json')
        self.assertEqual(response.status_code, 200, response.data)
        return EmployeeWorkingLocationTransferRequest.objects.get(pk=response.data['id'])


class SelfServiceFlowTest(WorkingLocationTransferTestBase):

    def test_create_is_a_draft_owned_by_the_employee(self):
        transfer = self.create_own()

        self.assertEqual(transfer.status, 'Draft')
        self.assertEqual(transfer.employee, self.subject)
        self.assertEqual(transfer.initiated_by, self.subject)
        self.assertEqual(transfer.current_location, self.alpha_hq)

    def test_cannot_transfer_to_the_current_location(self):
        response = self.client_for(self.subject_user).post(
            f'{REQUESTS}create/', self.draft_payload(transferred_location=self.alpha_hq.pk), format='json',
        )
        self.assertEqual(response.status_code, 400)

    def test_cannot_transfer_to_another_companys_location(self):
        response = self.client_for(self.subject_user).post(
            f'{REQUESTS}create/', self.draft_payload(transferred_location=self.beta_hq.pk), format='json',
        )
        self.assertEqual(response.status_code, 400)

    def test_only_one_open_request_at_a_time(self):
        self.create_own()
        response = self.client_for(self.subject_user).post(f'{REQUESTS}create/', self.draft_payload(), format='json')
        self.assertEqual(response.status_code, 400)

    def test_submit_opens_the_erp_chain_as_the_employee(self):
        transfer = self.create_own()

        with mock.patch(ERP_CLIENT) as client:
            response = self.client_for(self.subject_user).post(f'{REQUESTS}{transfer.pk}/submit/')

        self.assertEqual(response.status_code, 200, response.data)
        transfer.refresh_from_db()
        self.assertEqual(transfer.status, 'Pending')
        kwargs = client.return_value.create_approvals.call_args.kwargs
        self.assertIs(kwargs['replace_stale'], True)
        self.assertEqual(kwargs['task_type'], 'employee_working_location_transfer')
        self.assertEqual(kwargs['hrm_object_id'], transfer.pk)
        self.assertEqual(kwargs['submitter_employee_id'], self.subject.employee_id)
        self.assertEqual(kwargs['payload']['transferred_location'], self.alpha_annex.name)

    def test_a_submitted_request_cannot_be_edited_or_cancelled(self):
        transfer = self.create_own()
        with mock.patch(ERP_CLIENT):
            self.client_for(self.subject_user).post(f'{REQUESTS}{transfer.pk}/submit/')

        client = self.client_for(self.subject_user)
        self.assertEqual(client.patch(f'{REQUESTS}{transfer.pk}/update/', {'reason': 'x'}, format='json').status_code, 400)
        self.assertEqual(client.patch(f'{REQUESTS}{transfer.pk}/cancel/').status_code, 400)

    def test_another_employee_cannot_read_it(self):
        transfer = self.create_own()
        other = self.employee(self.alpha, self.alpha_hq)
        other_user = self.user(other.employee_id, other)
        self.grant(other_user, (REQUEST_FEATURE, 'view'))

        response = self.client_for(other_user).get(f'{REQUESTS}{transfer.pk}/details/')
        self.assertEqual(response.status_code, 400)


class ManagementFlowTest(WorkingLocationTransferTestBase):

    def test_hr_does_not_see_an_employees_private_draft(self):
        transfer = self.create_own()

        client = self.client_for(self.hr_user)
        listing = client.get(f'{MANAGEMENT}fetch/', {'company_id': self.alpha.pk})
        self.assertEqual(listing.data['count'], 0)
        # The viewsets report every failure, not-found included, as a 400.
        self.assertEqual(client.get(f'{MANAGEMENT}{transfer.pk}/details/').status_code, 400)

    def test_hr_creates_and_submits_on_the_employees_behalf(self):
        client = self.client_for(self.hr_user)
        response = client.post(
            f'{MANAGEMENT}create/', {**self.draft_payload(), 'employee': self.subject.employee_id}, format='json',
        )
        self.assertEqual(response.status_code, 200, response.data)
        transfer = EmployeeWorkingLocationTransferRequest.objects.get(pk=response.data['id'])
        self.assertEqual(transfer.initiated_by, self.hr)

        with mock.patch(ERP_CLIENT) as erp:
            response = client.post(f'{MANAGEMENT}{transfer.pk}/submit/')

        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(
            erp.return_value.create_approvals.call_args.kwargs['submitter_employee_id'], self.hr.employee_id,
        )
        listing = client.get(f'{MANAGEMENT}fetch/', {'company_id': self.alpha.pk})
        self.assertEqual(listing.data['count'], 1)

    def test_hr_can_cancel_a_pending_request(self):
        transfer = self.create_own()
        with mock.patch(ERP_CLIENT):
            self.client_for(self.subject_user).post(f'{REQUESTS}{transfer.pk}/submit/')

        response = self.client_for(self.hr_user).patch(f'{MANAGEMENT}{transfer.pk}/cancel/')

        self.assertEqual(response.status_code, 200, response.data)
        transfer.refresh_from_db()
        self.assertEqual(transfer.status, 'Cancelled')


class SignatoryHandlerTest(WorkingLocationTransferTestBase):

    def pending_transfer(self, transfer_date=None):
        return EmployeeWorkingLocationTransferRequest.objects.create(
            employee=self.subject, initiated_by=self.subject,
            current_location=self.alpha_hq, transferred_location=self.alpha_annex,
            reason='Test', transfer_date=transfer_date or self.future, status='Pending',
        )

    def task_for(self, transfer):
        return PeriodicTask.objects.filter(
            name=EmployeeWorkingLocationTransferSignatoryHandler._transfer_task_name(transfer),
        )

    def test_approval_schedules_a_future_transfer(self):
        transfer = self.pending_transfer()

        EmployeeWorkingLocationTransferSignatoryHandler().on_approved(transfer.pk, {})

        transfer.refresh_from_db()
        self.assertEqual(transfer.status, 'Approved')
        task = self.task_for(transfer).get()
        self.assertEqual(task.task, 'employee.tasks.apply_employee_working_location_transfer')
        self.assertEqual(task.args, f'["{transfer.pk}"]')
        self.subject.refresh_from_db()
        self.assertEqual(self.subject.employee_working_location, self.alpha_hq)

    def test_approval_of_a_due_transfer_applies_it_after_commit(self):
        transfer = self.pending_transfer(transfer_date=timezone.localdate())

        with mock.patch('employee.tasks.apply_employee_working_location_transfer.delay') as delay, \
                self.captureOnCommitCallbacks(execute=True):
            EmployeeWorkingLocationTransferSignatoryHandler().on_approved(transfer.pk, {})

        delay.assert_called_once_with(str(transfer.pk))
        self.assertFalse(self.task_for(transfer).exists())

    def test_the_task_moves_the_employee_once(self):
        transfer = self.pending_transfer()
        EmployeeWorkingLocationTransferSignatoryHandler().on_approved(transfer.pk, {})

        self.assertTrue(apply_employee_working_location_transfer(str(transfer.pk)))
        self.assertFalse(apply_employee_working_location_transfer(str(transfer.pk)))

        self.subject.refresh_from_db()
        transfer.refresh_from_db()
        self.assertEqual(self.subject.employee_working_location, self.alpha_annex)
        self.assertTrue(transfer.transfer_applied)
        self.assertFalse(self.task_for(transfer).exists())

    def test_the_task_does_nothing_for_a_rejected_transfer(self):
        transfer = self.pending_transfer()
        transfer.status = 'Rejected'
        transfer.save()

        self.assertFalse(apply_employee_working_location_transfer(str(transfer.pk)))
        self.subject.refresh_from_db()
        self.assertEqual(self.subject.employee_working_location, self.alpha_hq)

    def test_rejecting_an_applied_transfer_moves_the_employee_back(self):
        transfer = self.pending_transfer()
        handler = EmployeeWorkingLocationTransferSignatoryHandler()
        handler.on_approved(transfer.pk, {})
        apply_employee_working_location_transfer(str(transfer.pk))

        handler.on_rejected(transfer.pk, {})

        transfer.refresh_from_db()
        self.subject.refresh_from_db()
        self.assertEqual(transfer.status, 'Rejected')
        self.assertFalse(transfer.transfer_applied)
        self.assertEqual(self.subject.employee_working_location, self.alpha_hq)

    def test_rejecting_an_unapplied_approval_cancels_the_schedule(self):
        transfer = self.pending_transfer()
        handler = EmployeeWorkingLocationTransferSignatoryHandler()
        handler.on_approved(transfer.pk, {})

        handler.on_rejected(transfer.pk, {})

        self.assertFalse(self.task_for(transfer).exists())

    def test_a_cancelled_request_is_not_approved_late(self):
        transfer = self.pending_transfer()
        transfer.status = 'Cancelled'
        transfer.save()

        EmployeeWorkingLocationTransferSignatoryHandler().on_approved(transfer.pk, {})

        transfer.refresh_from_db()
        self.assertEqual(transfer.status, 'Cancelled')
        self.assertFalse(self.task_for(transfer).exists())
