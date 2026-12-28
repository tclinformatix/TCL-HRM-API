"""
Salary appraisal on the ERP signatory engine.

Pins the increment request flows (draft -> submit -> ERP chain), the handler's reaction
to ERP's decisions (apply now, schedule, reject), HR's direct and auto-created
appraisals, and the company settings. ERP itself is mocked: only the calls HRM makes to
it, and what HRM does with its callbacks, are under test here.
"""
import datetime as dt
from decimal import Decimal
from unittest import mock

from django.utils import timezone
from django_celery_beat.models import PeriodicTask
from rest_framework.test import APIClient

from business_company.models import Designation
from employee.models import EmployeeReportingHierarchy
from salary_appraisal.models import (
    CompanySalaryAppraisalSettings,
    SalaryAppraisal,
    SalaryChangeHistory,
    SalaryIncrementRequest,
)
from salary_appraisal.serializers.common import current_salary_assignment
from salary_appraisal.tasks import apply_company_salary_increment_policy, apply_salary_increment
from salary_appraisal.utils.utils_signatory_handler import TASK_TYPE
from service_payroll.models import EmployeeSalaryStructure, PayrollSettings, SalaryStructure
from signatory_bridge.registry import get_task_handler

from ..dashboard_test_cases.test_workspace_foundation import WorkspaceTestBase

BASE = '/api/salary_appraisal/'
REQUESTS = f'{BASE}salary-appraisal/'
MANAGEMENT = f'{BASE}salary-increment-management/'
HR_APPRAISALS = f'{BASE}hr-salary-appraisal/'
AUTO_APPRAISALS = f'{BASE}company-salary-appraisal/'
SETTINGS = f'{BASE}company-salary-appraisal-settings/'
ERP_CLIENT = 'salary_appraisal.utils.utils_salary_increment_request.ERPSignatoryClient'
REQUEST_FEATURE = 'employee-salary-increment-request'


class SalaryAppraisalTestBase(WorkspaceTestBase):

    def setUp(self):
        super().setUp()
        bulk = mock.patch('signatory_bridge.client.fetch_signatory_bulk', return_value={})
        bulk.start()
        self.addCleanup(bulk.stop)

        self.today = timezone.localdate()
        PayrollSettings.objects.create(
            company=self.alpha, fiscal_start=dt.date(self.today.year, 1, 1),
            fiscal_end=dt.date(self.today.year, 12, 31),
        )
        self.settings = CompanySalaryAppraisalSettings.objects.create(company=self.alpha, policy=0)
        self.structure = SalaryStructure.objects.create(
            company=self.alpha, structure_name='Standard', base_salary=Decimal('10000.00'), is_active=True,
        )
        self.senior_structure = SalaryStructure.objects.create(
            company=self.alpha, structure_name='Senior', base_salary=Decimal('20000.00'), is_active=True,
        )
        self.lead_designation = Designation.objects.create(company=self.alpha, title='Lead', designation_weight=50)
        self.beta_designation = Designation.objects.create(company=self.beta, title='Beta Lead', designation_weight=50)

        self.subject = self.employee(self.alpha, self.alpha_hq)
        self.assign_salary(self.subject)
        self.subject_user = self.user(self.subject.employee_id, self.subject)
        self.grant(self.subject_user, *[(REQUEST_FEATURE, a) for a in ('view', 'create', 'update', 'delete', 'cancel', 'submit')])

        self.manager = self.employee(self.alpha, self.alpha_hq)
        EmployeeReportingHierarchy.objects.create(employee=self.subject, manager=self.manager, hierarchy_level=1)

        self.hr = self.employee(self.alpha, self.alpha_hq)
        self.hr_user = self.user(self.hr.employee_id, superuser=True)

    def assign_salary(self, employee):
        return EmployeeSalaryStructure.objects.create(
            employee=employee, salary_structure=self.structure,
            effective_from=self.today - dt.timedelta(days=30), is_active=True,
        )

    def client_for(self, user):
        client = APIClient()
        client.force_authenticate(user)
        return client

    def draft_payload(self, **overrides):
        payload = {
            'increment_percentage': '10',
            'final_designation': self.lead_designation.id,
            'final_salary_structure': self.senior_structure.id,
            'effective_from': str(self.today + dt.timedelta(days=10)),
            'remarks': 'Annual review',
        }
        payload.update(overrides)
        return payload

    def create_own(self, **overrides):
        response = self.client_for(self.subject_user).post(f'{REQUESTS}create/', self.draft_payload(**overrides), format='json')
        self.assertEqual(response.status_code, 201, response.data)
        return SalaryIncrementRequest.objects.get(pk=response.data['id'])

    def submit(self, salary_increment_request, user=None, base=REQUESTS):
        with mock.patch(ERP_CLIENT) as client:
            response = self.client_for(user or self.subject_user).post(f'{base}{salary_increment_request.pk}/submit/')
        self.assertEqual(response.status_code, 200, response.data)
        salary_increment_request.refresh_from_db()
        return client


class SelfServiceFlowTest(SalaryAppraisalTestBase):

    def test_create_is_a_draft_with_every_final_value(self):
        salary_increment_request = self.create_own()
        self.assertEqual(salary_increment_request.status, 'draft')
        self.assertFalse(salary_increment_request.created_by_hr)
        self.assertEqual(salary_increment_request.employee, self.subject)
        self.assertEqual(salary_increment_request.current_salary, Decimal('10000.00'))
        self.assertEqual(salary_increment_request.final_salary, Decimal('11000.00'))
        self.assertEqual(salary_increment_request.final_designation, self.lead_designation)
        self.assertEqual(salary_increment_request.final_salary_structure, self.senior_structure)

    def test_create_ignores_server_owned_fields(self):
        salary_increment_request = self.create_own(status='approved', current_salary='1', final_increment='1')
        self.assertEqual(salary_increment_request.status, 'draft')
        self.assertEqual(salary_increment_request.current_salary, Decimal('10000.00'))
        self.assertEqual(salary_increment_request.final_increment, Decimal('1000.00'))

    def test_the_final_salary_the_employee_enters_is_kept_exactly(self):
        payload = self.draft_payload(final_salary='10333.33')
        payload.pop('increment_percentage')
        client = self.client_for(self.subject_user)
        response = client.post(f'{REQUESTS}create/', payload, format='json')
        self.assertEqual(response.status_code, 201, response.data)
        request = SalaryIncrementRequest.objects.get(pk=response.data['id'])
        self.assertEqual((request.final_salary, request.increment_percentage), (Decimal('10333.33'), Decimal('3.33')))

        response = client.patch(f'{REQUESTS}{request.pk}/update/', {'final_salary': '10777.77'}, format='json')
        self.assertEqual(response.status_code, 200, response.data)
        self.submit(request)
        self.assertEqual(request.final_salary, Decimal('10777.77'))
        response = client.post(f'{REQUESTS}create/', payload, format='json')
        self.assertEqual(response.status_code, 400)

    def test_validation(self):
        client = self.client_for(self.subject_user)
        cases = {
            'zero percentage': self.draft_payload(increment_percentage='0'),
            'final salary below current': self.draft_payload(final_salary='9000'),
            'past effective from': self.draft_payload(effective_from=str(self.today - dt.timedelta(days=1))),
            'end before start': self.draft_payload(effective_to=str(self.today)),
            "other company's designation": self.draft_payload(final_designation=self.beta_designation.id),
        }
        for label, payload in cases.items():
            response = client.post(f'{REQUESTS}create/', payload, format='json')
            self.assertEqual(response.status_code, 400, label)
        self.assertFalse(SalaryIncrementRequest.objects.exists())

    def test_only_one_open_request(self):
        self.create_own()
        response = self.client_for(self.subject_user).post(f'{REQUESTS}create/', self.draft_payload(), format='json')
        self.assertEqual(response.status_code, 400)

    def test_works_without_company_settings(self):
        self.settings.delete()
        salary_increment_request = self.create_own(effective_from=str(self.today))
        self.submit(salary_increment_request)
        with mock.patch('salary_appraisal.tasks.apply_salary_increment.delay'):
            get_task_handler(TASK_TYPE).on_approved(salary_increment_request.pk, {})
        self.assertTrue(apply_salary_increment.run(salary_increment_request.pk)['success'])

    def test_draft_is_editable_and_recalculates(self):
        salary_increment_request = self.create_own()
        response = self.client_for(self.subject_user).patch(
            f'{REQUESTS}{salary_increment_request.pk}/update/', {'increment_percentage': '20'}, format='json',
        )
        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(Decimal(response.data['final_salary']), Decimal('12000.00'))
        self.assertTrue(response.data['can_edit'])

    def test_fetch_and_details_are_own_only(self):
        salary_increment_request = self.create_own()
        client = self.client_for(self.subject_user)
        response = client.get(f'{REQUESTS}fetch/')
        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(response.data['count'], 1)

        stranger = self.employee(self.alpha, self.alpha_hq)
        stranger_user = self.user(stranger.employee_id, stranger)
        self.grant(stranger_user, (REQUEST_FEATURE, 'view'))
        response = self.client_for(stranger_user).get(f'{REQUESTS}{salary_increment_request.pk}/details/')
        self.assertEqual(response.status_code, 400)
        self.assertEqual(self.client_for(stranger_user).get(f'{REQUESTS}fetch/').data['count'], 0)

    def test_submit_opens_the_erp_chain(self):
        salary_increment_request = self.create_own()
        client = self.submit(salary_increment_request)
        self.assertEqual(salary_increment_request.status, 'pending')
        kwargs = client.return_value.create_approvals.call_args.kwargs
        self.assertIs(kwargs['replace_stale'], True)
        self.assertEqual(kwargs['task_type'], TASK_TYPE)
        self.assertEqual(kwargs['hrm_object_id'], salary_increment_request.pk)
        self.assertEqual(kwargs['company_id'], self.alpha.id)
        self.assertEqual(kwargs['submitter_employee_id'], self.subject.employee_id)
        self.assertEqual(kwargs['line_manager_employee_ids'], [self.manager.employee_id])
        self.assertEqual(kwargs['payload']['employee_id'], self.subject.employee_id)
        self.assertEqual(kwargs['payload']['increment_percentage'], '10.00')

    def test_submit_requires_effective_from(self):
        salary_increment_request = self.create_own(effective_from=None)
        with mock.patch(ERP_CLIENT) as client:
            response = self.client_for(self.subject_user).post(f'{REQUESTS}{salary_increment_request.pk}/submit/')
        self.assertEqual(response.status_code, 400)
        client.return_value.create_approvals.assert_not_called()
        salary_increment_request.refresh_from_db()
        self.assertEqual(salary_increment_request.status, 'draft')

    def test_submit_refreshes_the_current_salary(self):
        salary_increment_request = self.create_own()
        EmployeeSalaryStructure.objects.filter(employee=self.subject).update(custom_base_salary=Decimal('15000.00'))
        self.submit(salary_increment_request)
        self.assertEqual(salary_increment_request.current_salary, Decimal('15000.00'))
        self.assertEqual(salary_increment_request.final_salary, Decimal('16500.00'))

    def test_a_submitted_request_cannot_be_edited_cancelled_or_resubmitted(self):
        salary_increment_request = self.create_own()
        self.submit(salary_increment_request)
        client = self.client_for(self.subject_user)
        self.assertEqual(client.patch(f'{REQUESTS}{salary_increment_request.pk}/update/', {'increment_percentage': '5'}, format='json').status_code, 400)
        self.assertEqual(client.patch(f'{REQUESTS}{salary_increment_request.pk}/cancel/').status_code, 400)
        self.assertEqual(client.post(f'{REQUESTS}{salary_increment_request.pk}/submit/').status_code, 400)

    def test_cancel_a_draft_frees_the_employee_to_request_again(self):
        salary_increment_request = self.create_own()
        response = self.client_for(self.subject_user).patch(f'{REQUESTS}{salary_increment_request.pk}/cancel/')
        self.assertEqual(response.status_code, 200, response.data)
        salary_increment_request.refresh_from_db()
        self.assertEqual(salary_increment_request.status, 'cancelled')
        self.create_own()

    def test_only_a_draft_can_be_deleted_and_only_by_its_owner(self):
        request = self.create_own()
        stranger = self.employee(self.alpha, self.alpha_hq)
        stranger_user = self.user(stranger.employee_id, stranger)
        self.grant(stranger_user, (REQUEST_FEATURE, 'delete'))
        url = f'{REQUESTS}{request.pk}/delete/'
        self.assertEqual(self.client_for(stranger_user).delete(url).status_code, 400)

        client = self.client_for(self.subject_user)
        self.assertTrue(client.get(f'{REQUESTS}{request.pk}/details/').data['can_delete'])
        self.assertEqual(client.delete(url).status_code, 200)
        self.assertFalse(SalaryIncrementRequest.objects.exists())

        submitted = self.create_own()
        self.submit(submitted)
        self.assertFalse(client.get(f'{REQUESTS}{submitted.pk}/details/').data['can_delete'])
        self.assertEqual(client.delete(f'{REQUESTS}{submitted.pk}/delete/').status_code, 400)
        self.assertTrue(SalaryIncrementRequest.objects.filter(pk=submitted.pk).exists())

    def test_deleting_needs_the_delete_permission(self):
        request = self.create_own()
        plain = self.user('no-delete')
        self.grant(plain, (REQUEST_FEATURE, 'view'), (REQUEST_FEATURE, 'update'))
        self.assertEqual(self.client_for(plain).delete(f'{REQUESTS}{request.pk}/delete/').status_code, 403)

    def test_current_salary(self):
        self.subject.employee_designation = self.lead_designation
        self.subject.save(update_fields=['employee_designation'])
        response = self.client_for(self.subject_user).get(f'{REQUESTS}current-salary/')
        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(response.data['current_salary'], Decimal('10000.00'))
        self.assertEqual(
            response.data['current_placement']['designation']['id'], self.lead_designation.id
        )


class ManagementFlowTest(SalaryAppraisalTestBase):

    def test_current_salary_carries_the_placement_the_form_defaults_to(self):
        self.subject.employee_designation = self.lead_designation
        self.subject.save(update_fields=['employee_designation'])
        response = self.client_for(self.hr_user).get(
            f'{MANAGEMENT}current-salary/?employee_id={self.subject.employee_id}'
        )
        self.assertEqual(response.status_code, 200, response.data)
        assignment = current_salary_assignment(self.subject)
        self.assertEqual(response.data['current_salary'], assignment.salary_amount)
        placement = response.data['current_placement']
        self.assertEqual(placement['salary_structure']['id'], assignment.salary_structure_id)
        for key, field in (
            ('designation', 'employee_designation_id'),
            ('working_location', 'employee_working_location_id'),
            ('department', 'employee_department_id'),
        ):
            self.assertEqual((placement[key] or {}).get('id'), getattr(self.subject, field))

    def test_hr_creates_for_an_employee_and_submits_as_themselves(self):
        client = self.client_for(self.hr_user)
        response = client.post(f'{MANAGEMENT}create/', {**self.draft_payload(), 'employee': self.subject.employee_id}, format='json')
        self.assertEqual(response.status_code, 201, response.data)
        salary_increment_request = SalaryIncrementRequest.objects.get(pk=response.data['id'])
        self.assertTrue(salary_increment_request.created_by_hr)

        erp = self.submit(salary_increment_request, user=self.hr_user, base=MANAGEMENT)
        self.assertEqual(erp.return_value.create_approvals.call_args.kwargs['submitter_employee_id'], self.hr.employee_id)

    def hr_create(self, final_salary='10333.33'):
        payload = {**self.draft_payload(), 'employee': self.subject.employee_id, 'final_salary': final_salary}
        payload.pop('increment_percentage')
        return self.client_for(self.hr_user).post(f'{MANAGEMENT}create/', payload, format='json')

    def test_the_final_salary_hr_enters_is_applied_exactly(self):
        EmployeeSalaryStructure.objects.filter(employee=self.subject).update(custom_base_salary=Decimal('75000.00'))
        response = self.hr_create('80000')
        self.assertEqual(response.status_code, 201, response.data)
        request = SalaryIncrementRequest.objects.get(pk=response.data['id'])
        self.assertEqual(
            (request.final_salary, request.final_increment, request.increment_percentage),
            (Decimal('80000.00'), Decimal('5000.00'), Decimal('6.67')),
        )
        erp = self.submit(request, user=self.hr_user, base=MANAGEMENT)
        payload = erp.return_value.create_approvals.call_args.kwargs['payload']
        self.assertEqual((payload['final_salary'], payload['increment_percentage']), ('80000.00', '6.67'))
        with mock.patch('salary_appraisal.tasks.apply_salary_increment.delay'):
            get_task_handler(TASK_TYPE).on_approved(request.pk, {})
        SalaryIncrementRequest.objects.filter(pk=request.pk).update(effective_from=self.today)
        self.assertTrue(apply_salary_increment.run(request.pk)['success'])
        request.refresh_from_db()
        self.assertEqual(request.final_salary, Decimal('80000.00'))
        self.assertTrue(EmployeeSalaryStructure.objects.filter(
            employee=self.subject, custom_base_salary=Decimal('80000.00')).exists())

    def test_final_salary_edits(self):
        request = SalaryIncrementRequest.objects.get(pk=self.hr_create().data['id'])
        url = f'{MANAGEMENT}{request.pk}/update/'
        client = self.client_for(self.hr_user)
        for payload, expected in (
            ({'remarks': 'x', 'increment_percentage': '3.33'}, '10333.33'),  # unchanged percentage
            ({'final_salary': '10777.77'}, '10777.77'),
            ({'increment_percentage': '20'}, '12000.00'),
        ):
            response = client.patch(url, payload, format='json')
            self.assertEqual(response.status_code, 200, response.data)
            request.refresh_from_db()
            self.assertEqual(request.final_salary, Decimal(expected))

    def test_final_salary_must_be_a_valid_raise(self):
        for final_salary in ('10000', '9000', '200000', None):
            self.assertEqual(self.hr_create(final_salary).status_code, 400, final_salary)

    def test_submit_keeps_the_final_salary_when_the_current_salary_changed(self):
        request = SalaryIncrementRequest.objects.get(pk=self.hr_create('12000').data['id'])
        salaries = EmployeeSalaryStructure.objects.filter(employee=self.subject)
        salaries.update(custom_base_salary=Decimal('12000.00'))
        with mock.patch(ERP_CLIENT):
            response = self.client_for(self.hr_user).post(f'{MANAGEMENT}{request.pk}/submit/')
        self.assertEqual(response.status_code, 400)
        salaries.update(custom_base_salary=Decimal('11000.00'))
        self.submit(request, user=self.hr_user, base=MANAGEMENT)
        self.assertEqual((request.final_salary, request.increment_percentage), (Decimal('12000.00'), Decimal('9.09')))

    def test_hr_sees_every_request_including_drafts(self):
        self.create_own()
        response = self.client_for(self.hr_user).get(f'{MANAGEMENT}fetch/?company_id={self.alpha.id}&status=draft')
        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(response.data['count'], 1)

    def test_hr_can_cancel_a_pending_request(self):
        salary_increment_request = self.create_own()
        self.submit(salary_increment_request)
        response = self.client_for(self.hr_user).patch(f'{MANAGEMENT}{salary_increment_request.pk}/cancel/')
        self.assertEqual(response.status_code, 200, response.data)
        salary_increment_request.refresh_from_db()
        self.assertEqual(salary_increment_request.status, 'cancelled')

    def test_create_requires_an_active_employee(self):
        inactive = self.employee(self.alpha, self.alpha_hq, status='Resigned')
        response = self.client_for(self.hr_user).post(
            f'{MANAGEMENT}create/', {**self.draft_payload(), 'employee': inactive.employee_id}, format='json',
        )
        self.assertEqual(response.status_code, 400)

    def test_utils(self):
        response = self.client_for(self.hr_user).get(
            f'{MANAGEMENT}utils/?static=true&employee=true&designation=true&salary_structure=true&company_id={self.alpha.id}'
        )
        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(response.data['status']['draft'], 'Draft')
        self.assertIn('designations', response.data)


class SignatoryHandlerTest(SalaryAppraisalTestBase):

    def setUp(self):
        super().setUp()
        self.handler = get_task_handler(TASK_TYPE)

    def pending(self, **overrides):
        salary_increment_request = self.create_own(**overrides)
        self.submit(salary_increment_request)
        return salary_increment_request

    def test_handler_is_registered(self):
        self.assertIsNotNone(self.handler)

    def test_approval_with_a_future_date_is_scheduled(self):
        salary_increment_request = self.pending()
        self.handler.on_approved(salary_increment_request.pk, {})
        salary_increment_request.refresh_from_db()
        self.assertEqual(salary_increment_request.status, 'approved')
        self.assertFalse(salary_increment_request.is_applied)
        task = PeriodicTask.objects.get(name=f'apply_salary_increment_{salary_increment_request.pk}')
        self.assertEqual(task.task, 'salary_appraisal.tasks.apply_salary_increment')
        self.assertTrue(task.one_off)

    def test_approval_effective_today_applies_now(self):
        salary_increment_request = self.pending(effective_from=str(self.today))
        with mock.patch('salary_appraisal.tasks.apply_salary_increment.delay') as delay:
            with self.captureOnCommitCallbacks(execute=True):
                self.handler.on_approved(salary_increment_request.pk, {})
        delay.assert_called_once_with(salary_increment_request.pk)
        self.assertFalse(PeriodicTask.objects.filter(name__startswith='apply_salary_increment_').exists())

    def test_applying_updates_the_employee_and_records_history(self):
        salary_increment_request = self.pending()
        self.handler.on_approved(salary_increment_request.pk, {})
        result = apply_salary_increment.apply(args=[salary_increment_request.pk]).get()
        self.assertTrue(result['success'], result)

        salary_increment_request.refresh_from_db()
        self.subject.refresh_from_db()
        assignment = EmployeeSalaryStructure.objects.get(employee=self.subject)
        self.assertTrue(salary_increment_request.is_applied)
        self.assertEqual(self.subject.employee_designation, self.lead_designation)
        self.assertEqual(assignment.salary_structure, self.senior_structure)
        self.assertEqual(assignment.custom_base_salary, Decimal('11000.00'))
        self.assertTrue(SalaryChangeHistory.objects.filter(employee=self.subject, final_salary=Decimal('11000.00')).exists())
        self.assertFalse(PeriodicTask.objects.filter(name__startswith='apply_salary_increment_').exists())

    def test_the_task_ignores_a_request_that_is_not_approved(self):
        salary_increment_request = self.pending()
        result = apply_salary_increment.apply(args=[salary_increment_request.pk]).get()
        self.assertFalse(result['success'])
        salary_increment_request.refresh_from_db()
        self.assertFalse(salary_increment_request.is_applied)

    def test_rejection(self):
        salary_increment_request = self.pending()
        self.handler.on_rejected(salary_increment_request.pk, {})
        salary_increment_request.refresh_from_db()
        self.assertEqual(salary_increment_request.status, 'rejected')

    def test_rejecting_an_approved_request_drops_its_schedule(self):
        salary_increment_request = self.pending()
        self.handler.on_approved(salary_increment_request.pk, {})
        self.handler.on_rejected(salary_increment_request.pk, {})
        salary_increment_request.refresh_from_db()
        self.assertEqual(salary_increment_request.status, 'rejected')
        self.assertFalse(PeriodicTask.objects.filter(name__startswith='apply_salary_increment_').exists())

    def test_an_applied_increment_is_not_rejected(self):
        salary_increment_request = self.pending()
        self.handler.on_approved(salary_increment_request.pk, {})
        apply_salary_increment.apply(args=[salary_increment_request.pk]).get()
        self.handler.on_rejected(salary_increment_request.pk, {})
        salary_increment_request.refresh_from_db()
        self.assertEqual(salary_increment_request.status, 'approved')

    def test_a_cancelled_request_ignores_a_late_approval(self):
        salary_increment_request = self.pending()
        SalaryIncrementRequest.objects.filter(pk=salary_increment_request.pk).update(status='cancelled')
        self.handler.on_approved(salary_increment_request.pk, {})
        salary_increment_request.refresh_from_db()
        self.assertEqual(salary_increment_request.status, 'cancelled')
        self.assertFalse(PeriodicTask.objects.filter(name__startswith='apply_salary_increment_').exists())

    def test_a_reset_chain_reopens_a_rejected_request(self):
        salary_increment_request = self.pending()
        self.handler.on_rejected(salary_increment_request.pk, {})
        self.handler.on_layer_advanced(salary_increment_request.pk, [{'employee_id': self.manager.employee_id}], {})
        salary_increment_request.refresh_from_db()
        self.assertEqual(salary_increment_request.status, 'pending')

    def test_duplicate_approval_is_harmless(self):
        salary_increment_request = self.pending()
        self.handler.on_approved(salary_increment_request.pk, {})
        self.handler.on_approved(salary_increment_request.pk, {})
        self.assertEqual(PeriodicTask.objects.filter(name__startswith='apply_salary_increment_').count(), 1)


class HRSalaryAppraisalTest(SalaryAppraisalTestBase):

    def payload(self, **overrides):
        payload = {
            'employee': self.subject.employee_id,
            'appraisal_type': 'increment',
            'change_by': '5',
            'final_designation': self.lead_designation.id,
            'effective_from': str(self.today + dt.timedelta(days=5)),
        }
        payload.update(overrides)
        return payload

    def test_create_snapshots_current_state_and_waits_for_approval(self):
        response = self.client_for(self.hr_user).post(f'{HR_APPRAISALS}create/', self.payload(), format='json')
        self.assertEqual(response.status_code, 201, response.data)
        appraisal = SalaryAppraisal.objects.get(pk=response.data['id'])
        self.assertEqual(appraisal.approval_status, 'draft')
        self.assertIsNone(response.data['workflow_status'])
        self.assertEqual(appraisal.current_salary, Decimal('10000.00'))
        self.assertEqual(appraisal.final_salary, Decimal('10500.00'))
        self.assertEqual(appraisal.current_salary_structure, self.structure)
        self.assertEqual(appraisal.final_salary_structure, self.structure)
        self.assertFalse(PeriodicTask.objects.filter(name=f'apply_salary_appraisal_{appraisal.pk}').exists())

    def test_create_with_final_salary_keeps_it_exactly(self):
        payload = self.payload(final_salary='17391.30')
        del payload['change_by']
        response = self.client_for(self.hr_user).post(f'{HR_APPRAISALS}create/', payload, format='json')
        self.assertEqual(response.status_code, 201, response.data)
        appraisal = SalaryAppraisal.objects.get(pk=response.data['id'])
        self.assertEqual(appraisal.final_salary, Decimal('17391.30'))
        self.assertEqual(appraisal.change_by, Decimal('73.91'))
        self.assertEqual(appraisal.appraisal_type, 'increment')

    def test_final_salary_below_current_is_a_decrement(self):
        response = self.client_for(self.hr_user).post(
            f'{HR_APPRAISALS}create/', self.payload(appraisal_type='increment', final_salary='9000'), format='json',
        )
        self.assertEqual(response.status_code, 201, response.data)
        appraisal = SalaryAppraisal.objects.get(pk=response.data['id'])
        self.assertEqual(appraisal.appraisal_type, 'decrement')
        self.assertEqual(appraisal.change_by, Decimal('10.00'))
        self.assertEqual(appraisal.final_salary, Decimal('9000.00'))

    def test_update_without_salary_fields_keeps_the_exact_final_salary(self):
        client = self.client_for(self.hr_user)
        appraisal_id = client.post(f'{HR_APPRAISALS}create/', self.payload(final_salary='17391.30'), format='json').data['id']
        new_date = self.today + dt.timedelta(days=20)
        response = client.patch(f'{HR_APPRAISALS}{appraisal_id}/update/', {'effective_from': str(new_date)}, format='json')
        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(Decimal(response.data['final_salary']), Decimal('17391.30'))

    def test_exclude_reaches_the_skip_list_only_on_approval(self):
        response = self.client_for(self.hr_user).post(f'{HR_APPRAISALS}create/', self.payload(exclude=True), format='json')
        self.assertEqual(response.status_code, 201, response.data)
        self.assertTrue(response.data['is_skipped_from_policy'])
        self.assertFalse(self.settings.skip_employees.filter(pk=self.subject.pk).exists())
        SalaryAppraisal.objects.update(approval_status='pending')
        get_task_handler('salary_appraisal').on_approved(response.data['id'], {})
        self.assertTrue(self.settings.skip_employees.filter(pk=self.subject.pk).exists())

    def test_validation(self):
        client = self.client_for(self.hr_user)
        for label, payload in {
            'zero change': self.payload(change_by='0'),
            'decrement over 100': self.payload(appraisal_type='decrement', change_by='150'),
            'no change_by or final_salary': {k: v for k, v in self.payload().items() if k != 'change_by'},
            'final salary equals current': self.payload(final_salary='10000'),
            'negative final salary': self.payload(final_salary='-1'),
            "other company's designation": self.payload(final_designation=self.beta_designation.id),
            'no effective from': self.payload(effective_from=None),
        }.items():
            self.assertEqual(client.post(f'{HR_APPRAISALS}create/', payload, format='json').status_code, 400, label)

    def test_a_draft_can_be_updated_and_deleted(self):
        client = self.client_for(self.hr_user)
        appraisal_id = client.post(f'{HR_APPRAISALS}create/', self.payload(), format='json').data['id']
        new_date = self.today + dt.timedelta(days=20)
        response = client.patch(f'{HR_APPRAISALS}{appraisal_id}/update/', {'change_by': '10', 'effective_from': str(new_date)}, format='json')
        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(Decimal(response.data['final_salary']), Decimal('11000.00'))

        self.assertEqual(client.delete(f'{HR_APPRAISALS}{appraisal_id}/delete/').status_code, 200)
        self.assertFalse(SalaryAppraisal.objects.filter(pk=appraisal_id).exists())

    def test_an_applied_appraisal_is_locked(self):
        client = self.client_for(self.hr_user)
        appraisal_id = client.post(f'{HR_APPRAISALS}create/', self.payload(), format='json').data['id']
        SalaryAppraisal.objects.filter(pk=appraisal_id).update(is_applied=True)
        self.assertEqual(client.patch(f'{HR_APPRAISALS}{appraisal_id}/update/', {'change_by': '1'}, format='json').status_code, 400)
        self.assertEqual(client.delete(f'{HR_APPRAISALS}{appraisal_id}/delete/').status_code, 400)

    def test_fetch_lists_only_hr_appraisals(self):
        client = self.client_for(self.hr_user)
        client.post(f'{HR_APPRAISALS}create/', self.payload(), format='json')
        SalaryAppraisal.objects.create(company=self.alpha, employee=self.subject, auto_created=True, current_salary=1)
        response = client.get(f'{HR_APPRAISALS}fetch/?company_id={self.alpha.id}')
        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(response.data['count'], 1)

    def test_action_type_defaults_to_a_salary_change(self):
        response = self.client_for(self.hr_user).post(f'{HR_APPRAISALS}create/', self.payload(), format='json')
        self.assertEqual(response.status_code, 201, response.data)
        self.assertEqual(response.data['action_type'], 'salary_change')
        self.assertEqual(response.data['action_type_display'], 'Salary Change')

    def test_promotion_without_a_salary_change_is_applied_and_reported(self):
        from salary_appraisal.models import SalaryChangeHistory
        from salary_appraisal.tasks import apply_appraisal
        from salary_appraisal.utils.utils_salary_appraisal_report import SalaryAppraisalReportUtils

        payload = self.payload(action_type='promotion', final_salary='10000', effective_from=str(self.today))
        del payload['change_by']
        response = self.client_for(self.hr_user).post(f'{HR_APPRAISALS}create/', payload, format='json')
        self.assertEqual(response.status_code, 201, response.data)
        appraisal = SalaryAppraisal.objects.get(pk=response.data['id'])
        self.assertEqual(appraisal.action_type, 'promotion')
        self.assertEqual(appraisal.appraisal_type, 'no_change')
        self.assertEqual(appraisal.change_by, Decimal('0'))
        self.assertEqual(appraisal.final_salary, Decimal('10000.00'))

        appraisal.approval_status = 'approved'
        if not appraisal.is_applied:
            self.assertTrue(apply_appraisal(appraisal)['success'])
        self.subject.refresh_from_db()
        self.assertEqual(self.subject.employee_designation, self.lead_designation)
        history = SalaryChangeHistory.objects.get(employee=self.subject)
        self.assertEqual(history.change_type, 'promotion')
        self.assertEqual(history.final_salary, Decimal('10000.00'))

        row = SalaryAppraisalReportUtils(request=None)._row(history, for_excel=False)
        self.assertEqual(row['Change Type'], 'Promotion')
        self.assertEqual(row['Salary Change'], 'No change')
        self.assertEqual(row['Final Designation'], 'Lead')
        self.assertEqual(row['Final Location'], 'Unchanged')
        excel_row = SalaryAppraisalReportUtils(request=None)._row(history, for_excel=True)
        self.assertEqual(excel_row['Salary Change Amount'], 0.0)
        self.assertEqual(excel_row['Final Salary Structure'], 'Unchanged')

    def test_demotion_with_a_salary_change(self):
        payload = self.payload(action_type='demotion', final_salary='9000')
        del payload['change_by']
        response = self.client_for(self.hr_user).post(f'{HR_APPRAISALS}create/', payload, format='json')
        self.assertEqual(response.status_code, 201, response.data)
        appraisal = SalaryAppraisal.objects.get(pk=response.data['id'])
        self.assertEqual(appraisal.action_type, 'demotion')
        self.assertEqual(appraisal.appraisal_type, 'decrement')
        self.assertEqual(appraisal.change_by, Decimal('10.00'))

    def test_action_type_validation(self):
        client = self.client_for(self.hr_user)
        current = self.subject.employee_designation_id
        for label, payload in {
            'salary change keeping the salary': self.payload(action_type='salary_change', final_salary='10000'),
            'promotion keeping the designation': self.payload(action_type='promotion', final_salary='12000', final_designation=current),
            'unknown action type': self.payload(action_type='transfer'),
        }.items():
            response = client.post(f'{HR_APPRAISALS}create/', payload, format='json')
            self.assertEqual(response.status_code, 400, label)

    def test_fetch_filters_by_action_type(self):
        client = self.client_for(self.hr_user)
        client.post(f'{HR_APPRAISALS}create/', self.payload(action_type='promotion'), format='json')
        response = client.get(f'{HR_APPRAISALS}fetch/?company_id={self.alpha.id}&action_type=demotion')
        self.assertEqual(response.data['count'], 0)
        response = client.get(f'{HR_APPRAISALS}fetch/?company_id={self.alpha.id}&action_type=promotion')
        self.assertEqual(response.data['count'], 1)
        self.assertEqual(response.data['results'][0]['action_type'], 'promotion')


class AutoSalaryAppraisalTest(SalaryAppraisalTestBase):

    def auto_appraisal(self):
        appraisal = SalaryAppraisal.objects.create(
            company=self.alpha, employee=self.subject, appraisal_type='increment',
            current_salary=Decimal('10000.00'), change_by=Decimal('10'), auto_created=True,
            current_salary_structure=self.structure,
        )
        appraisal.final_salary = appraisal.get_final_salary()
        appraisal.save()
        return appraisal

    def test_yearly_policy_creates_appraisals_except_for_skipped_employees(self):
        self.settings.policy = Decimal('7')
        self.settings.save()
        skipped = self.employee(self.alpha, self.alpha_hq)
        self.assign_salary(skipped)
        self.settings.skip_employees.add(skipped)

        result = apply_company_salary_increment_policy.apply(args=[self.alpha.id, 7]).get()
        self.assertTrue(result['success'], result)
        self.assertTrue(SalaryAppraisal.objects.filter(employee=self.subject, auto_created=True, change_by=7).exists())
        self.assertFalse(SalaryAppraisal.objects.filter(employee=skipped).exists())
        self.assertFalse(self.settings.skip_employees.exists())

    def test_approve_applies_now_with_overrides(self):
        appraisal = self.auto_appraisal()
        response = self.client_for(self.hr_user).patch(
            f'{AUTO_APPRAISALS}{appraisal.pk}/approve/',
            {'change_by': '20', 'final_salary_structure': self.senior_structure.id}, format='json',
        )
        self.assertEqual(response.status_code, 200, response.data)
        appraisal.refresh_from_db()
        self.assertEqual(appraisal.auto_created_approval_status, 'Approved')
        self.assertTrue(appraisal.is_applied)
        assignment = EmployeeSalaryStructure.objects.get(employee=self.subject)
        self.assertEqual(assignment.custom_base_salary, Decimal('12000.00'))
        self.assertEqual(assignment.salary_structure, self.senior_structure)

    def test_reject_and_decided_appraisals_are_final(self):
        appraisal = self.auto_appraisal()
        client = self.client_for(self.hr_user)
        self.assertEqual(client.patch(f'{AUTO_APPRAISALS}{appraisal.pk}/reject/').status_code, 200)
        appraisal.refresh_from_db()
        self.assertEqual(appraisal.auto_created_approval_status, 'Rejected')
        self.assertEqual(client.patch(f'{AUTO_APPRAISALS}{appraisal.pk}/approve/', {}, format='json').status_code, 400)

    def test_details_flags(self):
        appraisal = self.auto_appraisal()
        response = self.client_for(self.hr_user).get(f'{AUTO_APPRAISALS}{appraisal.pk}/details/')
        self.assertEqual(response.status_code, 200, response.data)
        self.assertTrue(response.data['can_approve'])
        self.assertFalse(response.data['can_edit'])


class CompanySettingsTest(SalaryAppraisalTestBase):

    def test_one_settings_row_per_company(self):
        response = self.client_for(self.hr_user).post(f'{SETTINGS}create/', {'company': self.alpha.id, 'policy': '5'}, format='json')
        self.assertEqual(response.status_code, 400)

    def test_create_validates_the_schedule_and_skip_list(self):
        client = self.client_for(self.hr_user)
        outsider = self.employee(self.beta, self.beta_hq)
        for label, payload in {
            'bad month': {'company': self.beta.id, 'month': 13},
            'feb 30': {'company': self.beta.id, 'month': 2, 'date': 30},
            'employee of another company': {'company': self.beta.id, 'skip_employees': [self.subject.employee_id]},
        }.items():
            self.assertEqual(client.post(f'{SETTINGS}create/', payload, format='json').status_code, 400, label)
        response = client.post(
            f'{SETTINGS}create/', {'company': self.beta.id, 'policy': '5', 'date': 15, 'month': 6, 'skip_employees': [outsider.employee_id]},
            format='json',
        )
        self.assertEqual(response.status_code, 201, response.data)

    def test_update_and_details(self):
        client = self.client_for(self.hr_user)
        response = client.patch(f'{SETTINGS}{self.settings.pk}/update/', {'policy': '8', 'company': self.beta.id}, format='json')
        self.assertEqual(response.status_code, 200, response.data)
        self.settings.refresh_from_db()
        self.assertEqual(self.settings.policy, Decimal('8'))
        self.assertEqual(self.settings.company, self.alpha)
        self.assertEqual(client.get(f'{SETTINGS}{self.settings.pk}/details/').status_code, 200)

    def test_skip_list_refuses_a_repeated_employee(self):
        client = self.client_for(self.hr_user)
        url = f'{SETTINGS}{self.settings.pk}/update/'
        self.assertEqual(
            client.patch(url, {'skip_employees': [self.subject.employee_id]}, format='json').status_code, 200,
        )
        response = client.patch(
            url, {'skip_employees': [self.subject.employee_id, self.subject.employee_id]}, format='json',
        )
        self.assertEqual(response.status_code, 400)
        self.assertIn(self.subject.employee_id, str(response.data))
        self.assertEqual(self.settings.skip_employees.count(), 1)

    def test_a_policy_schedules_the_yearly_task(self):
        self.client_for(self.hr_user).patch(
            f'{SETTINGS}{self.settings.pk}/update/', {'policy': '5', 'date': 1, 'month': 7}, format='json',
        )
        task = PeriodicTask.objects.get(name=f'salary_appraisal_policy_{self.alpha.id}')
        self.assertEqual(task.task, 'salary_appraisal.tasks.apply_company_salary_increment_policy')

    def test_deleting_settings_keeps_the_requests(self):
        request = self.create_own()
        SalaryIncrementRequest.objects.update(salary_increment_settings=self.settings)  # as older requests are
        response = self.client_for(self.hr_user).delete(f'{SETTINGS}{self.settings.pk}/delete/')
        self.assertEqual(response.status_code, 200, response.data)
        self.assertTrue(SalaryIncrementRequest.objects.filter(pk=request.pk).exists())
