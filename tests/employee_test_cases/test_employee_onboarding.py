"""
Employee onboarding requests: nothing reaches the employee tables until the signatories
approve, and everything that happens on the way is in the audit log.
"""
import io
import json
import shutil
import tempfile
from datetime import date
from decimal import Decimal
from unittest import mock

from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import override_settings
from PIL import Image
from rest_framework.test import APITestCase

from attendance.models import WorkShift
from audit.models import CRUDLog
from bulk_operations.constants import BulkJobKind, BulkJobStatus
from bulk_operations.jobs import commit_job
from bulk_operations.models import BulkUploadJob, BulkUploadJobRow
from business_company.models import (
    Company, CompanyDepartment, CompanyLocation, Designation, EmployeeIDCreationSettings,
)
from employee.models import (
    EmployeeBankInformation, EmployeeBasicInformation, EmployeeEmergencyContactInformation,
    EmployeeOnboardingRequest, EmployeePersonalInformation, EmployeeStatusChangeAudit,
    EmployeeWorkSchedule,
)
from employee.utils.utils_employee_onboarding.utils_signatory_handler import ApplyFailed, handler
from service_leave_management.models import EmployeeLeaveBalance
from service_payroll.models import EmployeeSalaryStructure, SalaryStructure
from signatory_bridge.client import ERPSignatoryError
from sync_provider.models import SyncOutbox

User = get_user_model()
CLIENT = 'signatory_bridge.client.ERPSignatoryClient'
BASE = '/api/employee/employee'
REQUESTS = f'{BASE}/employee-onboarding-requests'


def chain(*rows):
    """A signatory-details payload with one row per layer."""
    return {'success': True, 'data': {
        str(index): [{
            'pk': row.get('pk', index),
            'sequence_no': index,
            'status': row.get('status', 'Pending'),
            'can_approve': row.get('can', False),
            'can_reject': row.get('can', False),
            'sequence_approver_informtion': {
                'id': row['approver'], 'full_name': row['approver'], 'comments': row.get('comment', '')},
            'action_by_information': (
                {'id': row.get('by', row['approver']), 'full_name': f"Name {row.get('by', row['approver'])}"}
                if row.get('status') else {}),
            'action_at': '01-01-2026 10:00:00 AM' if row.get('status') else None,
        }] for index, row in enumerate(rows, start=1)
    }}


def _photo():
    buffer = io.BytesIO()
    Image.new('RGB', (600, 600), 'navy').save(buffer, 'PNG')
    return buffer.getvalue()


PHOTO = _photo()


class OnboardingTestCase(APITestCase):

    def setUp(self):
        self.media = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.media, ignore_errors=True)
        settings = override_settings(MEDIA_ROOT=self.media)
        settings.enable()
        self.addCleanup(settings.disable)

        self.company = Company.objects.create(name='Onboard Co', short_name='OC', employee_id_prefix='ONB')
        self.location = CompanyLocation.objects.create(
            company=self.company, name='HQ', location_type='HQ', location_id_prefix=1,
            address_line1='1 St', city='Dhaka', country='BD')
        self.department = CompanyDepartment.objects.create(
            company=self.company, name='IT', location=self.location)
        self.designation = Designation.objects.create(company=self.company, title='Engineer')
        self.structure = SalaryStructure.objects.create(
            company=self.company, structure_name='Grade A', base_salary=Decimal('50000'))
        self.shift = WorkShift.objects.create(name='Day', start_time='09:00', end_time='18:00', break_duration_minutes=60, grace_period_minutes=10)

        self.hr = self.employee('HR1', 'Hannah')
        self.boss = self.employee('MD1', 'Mina')
        self.user = User.objects.create_superuser(
            username='HR1', password='x', email='hr@example.com', employee_profile=self.hr)
        self.boss_user = User.objects.create_superuser(
            username='MD1', password='x', email='md@example.com', employee_profile=self.boss)
        self.client.force_authenticate(self.user)

        self.create_approvals = self.patch('create_approvals', return_value={'success': True})
        self.reset_approvals = self.patch('reset_approvals', return_value={'success': True})
        self.details = self.patch('get_signatory_details', return_value={'success': True, 'data': {}})
        for target in ('create_notification', 'send_to_user'):
            patcher = mock.patch(
                f'notification.utils.service.notification_service.{target}')
            patcher.start()
            self.addCleanup(patcher.stop)
        CRUDLog.objects.all().delete()
        SyncOutbox.objects.all().delete()

    def patch(self, method, **kwargs):
        patcher = mock.patch(f'{CLIENT}.{method}', **kwargs)
        self.addCleanup(patcher.stop)
        return patcher.start()

    def employee(self, code, first_name, **extra):
        return EmployeeBasicInformation.objects.create(
            employee_id=code, employee_first_name=first_name, employee_last_name='Test',
            employee_company=self.company, employee_working_location=self.location,
            employee_department=self.department, employee_designation=self.designation,
            employee_status='Active', employee_hiring_date=date(2020, 1, 1),
            employee_joining_date=date(2020, 1, 1), **extra)

    def form(self, **overrides):
        data = {
            'employee_id': 'ONB100',
            'employee_first_name': 'Nadia', 'employee_last_name': 'Khan',
            'employee_company': self.company.pk, 'employee_working_location': self.location.pk,
            'employee_appointment_location': self.location.pk,
            'employee_department': self.department.pk, 'employee_designation': self.designation.pk,
            'employee_status': 'Active',
            'employee_hiring_date': '2026-01-01', 'employee_joining_date': '2026-01-05',
            'employee_photo': SimpleUploadedFile('face.png', PHOTO, 'image/png'),
            'employee_gender': 'female', 'employee_fathers_name': 'Rahim', 'employee_mothers_name': 'Karima', 'employee_date_of_birth': '1995-05-05',
            'employee_personal_contact_no': '01700000001',
            'employee_personal_email': 'nadia@example.com',
            'employee_present_address': 'Dhaka', 'employee_permanent_address': 'Dhaka',
            'emergency_contacts': json.dumps([
                {'employee_emergency_contact_name': 'Rahim', 'employee_emergency_contact_relationship': 'Father',
                 'employee_emergency_contact_no': '01800000001'},
                {'employee_emergency_contact_name': 'Karima', 'employee_emergency_contact_relationship': 'Mother',
                 'employee_emergency_contact_no': '01800000002'},
            ]),
            'employee_highest_achieved_degree': 'Bachelor',
            'employee_highest_achieving_institution_name': 'BUET',
            'employee_bachelor_certificate': SimpleUploadedFile('degree.pdf', b'%PDF degree', 'application/pdf'),
            'employee_nationality': 'Bangladeshi', 'employee_national_id': '1234567890',
            'bank_name': 'City Bank', 'branch_name': 'Gulshan', 'account_holder_name': 'Nadia Khan',
            'account_number': '123456789', 'account_type': 'Salary',
            'bank_document': SimpleUploadedFile('cheque.pdf', b'%PDF cheque', 'application/pdf'),
            'asthma_history': 'false', 'police_case_history': 'false',
            'salary_structure': self.structure.pk, 'effective_from': '2026-01-05',
            'custom_base_salary': '60000', 'salary_remarks': 'Negotiated',
            'salary_document': SimpleUploadedFile('offer.pdf', b'%PDF offer', 'application/pdf'),
            'workshift': self.shift.pk, 'employee_workshift': self.shift.pk,
            'schedule_effective_from': '2026-01-10', 'schedule_is_current': 'true',
        }
        data.update(overrides)
        return data

    def submit_new(self, **overrides):
        response = self.client.post(f'{BASE}/create-employee/', self.form(**overrides), format='multipart')
        self.assertEqual(response.status_code, 200, response.data)
        return EmployeeOnboardingRequest.objects.get(pk=response.data['onboarding_request_id'])

    def approve(self, request_obj, by='MD1'):
        handler.on_approved(str(request_obj.pk), {'actor': by})
        request_obj.refresh_from_db()

    def reject(self, request_obj, comment='No'):
        self.details.return_value = chain({'approver': 'MD1', 'status': 'Rejected', 'comment': comment})
        handler.on_rejected(str(request_obj.pk), {})
        self.details.return_value = {'success': True, 'data': {}}
        request_obj.refresh_from_db()

    def logs(self, request_obj, **filters):
        return CRUDLog.objects.filter(
            model_name='EmployeeOnboardingRequest', record_id=str(request_obj.pk), **filters)

    def stored_files(self):
        import os
        return sorted(
            os.path.relpath(os.path.join(root, name), self.media)
            for root, _dirs, names in os.walk(self.media) for name in names)


class NewEmployeeTests(OnboardingTestCase):

    def test_submitting_creates_no_employee_or_side_effects(self):
        request_obj = self.submit_new()

        self.assertEqual((request_obj.status, request_obj.request_type), ('Pending', 'New'))
        self.assertFalse(EmployeeBasicInformation.objects.filter(pk='ONB100').exists())
        self.assertFalse(User.objects.filter(username='ONB100').exists())
        self.assertFalse(EmployeeLeaveBalance.objects.exists())
        self.assertFalse(SyncOutbox.objects.exists())
        self.assertFalse(CRUDLog.objects.exclude(model_name='EmployeeOnboardingRequest').exists())
        # Only the request's own documents were written.
        self.assertTrue(all(f.startswith('employee_onboarding/') for f in self.stored_files()))
        self.assertEqual(len(self.stored_files()), 4)
        kwargs = self.create_approvals.call_args.kwargs
        self.assertEqual(kwargs['task_type'], 'employee_onboarding')
        self.assertEqual(kwargs['submitter_employee_id'], 'HR1')
        self.assertEqual(kwargs['payload']['employee_name'], 'Nadia Khan')

    def test_approval_creates_everything_once(self):
        request_obj = self.submit_new()
        self.approve(request_obj)

        self.assertEqual(request_obj.status, 'Approved')
        employee = EmployeeBasicInformation.objects.get(pk='ONB100')
        self.assertEqual(request_obj.employee_id, 'ONB100')
        self.assertEqual(employee.employee_status, 'Active')
        self.assertTrue(employee.employee_photo)
        self.assertTrue(User.objects.filter(username='ONB100').exists())
        # Dropped by the old endpoint: the second contact, the remarks, the schedule dates.
        self.assertEqual(EmployeeEmergencyContactInformation.objects.filter(employee_id=employee).count(), 2)
        salary = EmployeeSalaryStructure.objects.get(employee=employee)
        self.assertEqual((salary.remarks, salary.is_active), ('Negotiated', True))
        schedule = EmployeeWorkSchedule.objects.get(employee=employee)
        self.assertEqual((schedule.effective_from, schedule.is_current), (date(2026, 1, 10), True))
        with salary.salary_document.open('rb') as handle:
            self.assertEqual(handle.read(), b'%PDF offer')
        bank = EmployeeBankInformation.objects.get(employee_id=employee)
        with bank.bank_document.open('rb') as handle:
            self.assertEqual(handle.read(), b'%PDF cheque')
        for path in ('bank-information', 'salary-structure'):
            detail = self.client.get(f'{BASE}/{path}/ONB100/detail/').data
            self.assertTrue(detail['bank_document_url' if 'bank' in path else 'salary_document_url'])

        before = CRUDLog.objects.count(), self.stored_files()
        self.approve(request_obj)
        self.assertEqual((CRUDLog.objects.count(), self.stored_files()), before)

    def test_detail_shows_everything_submitted(self):
        request_obj = self.submit_new()
        data = self.client.get(f'{REQUESTS}/{request_obj.pk}/details/').data
        by_section = {}
        for change in data['changes']:
            by_section.setdefault(change['section'], {}).update(
                {f['name']: f for f in change['fields']})
        self.assertEqual(by_section['basic_information']['employee_department']['new'], 'IT')
        self.assertEqual(by_section['salary_structure']['salary_structure']['new'], 'Grade A')
        document = by_section['bank_information']['bank_document']
        self.assertEqual(document['new_name'], 'cheque.pdf')
        self.assertTrue(document['new_url'])
        self.assertEqual(len([c for c in data['changes'] if c['section'] == 'emergency_contact']), 2)

    def test_skipped_steps_are_not_listed(self):
        # The form still posts the defaults of the steps that were left empty.
        form = self.form()
        for name in ('bank_name', 'branch_name', 'account_holder_name', 'account_number', 'bank_document'):
            form.pop(name)
        response = self.client.post(f'{BASE}/create-employee/', form, format='multipart')
        self.assertEqual(response.status_code, 200, response.data)

        request_obj = EmployeeOnboardingRequest.objects.get(pk=response.data['onboarding_request_id'])
        detail = self.client.get(f'{REQUESTS}/{request_obj.pk}/details/').data
        sections = {change['section'] for change in detail['changes']}
        self.assertFalse(sections & {
            'bank_information', 'medical_history', 'police_case_information', 'work_experience'})
        self.assertIn('salary_structure', sections)

        self.approve(request_obj)
        self.assertEqual(request_obj.status, 'Approved')

    def test_salary_structures_page_shows_the_document(self):
        self.approve(self.submit_new())
        assignment = EmployeeSalaryStructure.objects.get(employee_id='ONB100')
        from service_payroll.views.employee_related.employee_salary_structure import (
            EmployeeSalaryStructureViewSet)
        from rest_framework.test import APIRequestFactory, force_authenticate
        http = APIRequestFactory().get('/')
        force_authenticate(http, self.user)
        response = EmployeeSalaryStructureViewSet.as_view({'get': 'fetch_details'})(http, pk=assignment.pk)
        self.assertEqual(response.status_code, 200, response.data)
        self.assertTrue(response.data['salary_document_url'].startswith('http'))

    def test_invalid_form_names_the_section_and_stores_nothing(self):
        response = self.client.post(
            f'{BASE}/create-employee/', self.form(account_number='12'), format='multipart')
        self.assertEqual(response.status_code, 400)
        # The form opens the step the message starts with.
        self.assertTrue(response.data['error'].startswith('Bank Information: '), response.data)
        self.assertFalse(EmployeeOnboardingRequest.objects.exists())
        self.assertEqual(self.stored_files(), [])

    def test_document_type_is_checked(self):
        response = self.client.post(f'{BASE}/create-employee/', self.form(
            salary_document=SimpleUploadedFile('notes.txt', b'hello')), format='multipart')
        self.assertEqual(response.status_code, 400)
        self.assertIn('Invalid file type', response.data['error'])

    def test_erp_refusal_removes_the_request_but_keeps_its_audit(self):
        self.create_approvals.side_effect = ERPSignatoryError('No active signatory engine configured')
        response = self.client.post(f'{BASE}/create-employee/', self.form(), format='multipart')
        self.assertEqual(response.status_code, 400)
        self.assertIn('No active signatory engine', response.data['error'])
        self.assertFalse(EmployeeOnboardingRequest.objects.exists())
        self.assertEqual(self.stored_files(), [])
        self.assertTrue(CRUDLog.objects.filter(
            model_name='EmployeeOnboardingRequest', operation__contains='Could not be sent').exists())

    def test_pending_and_rejected_ids_are_not_reused(self):
        settings = EmployeeIDCreationSettings.objects.create(
            company=self.company, id_format='{company_prefix}{id_number}', id_length=3,
            use_location_prefix=False)
        request_obj = self.submit_new()
        self.assertEqual(settings.generate_employee_id(), 'ONB101')
        response = self.client.post(f'{BASE}/create-employee/', self.form(), format='multipart')
        self.assertIn(f'#{request_obj.pk}', response.data['error'])
        self.reject(request_obj)
        self.assertEqual(settings.generate_employee_id(), 'ONB101')

    def test_reject_edit_resubmit_approve(self):
        request_obj = self.submit_new()
        self.reject(request_obj, 'Wrong salary')
        self.assertEqual(
            (request_obj.status, request_obj.decision_comment, request_obj.decided_by_name),
            ('Rejected', 'Wrong salary', 'Name MD1'))
        self.assertFalse(EmployeeBasicInformation.objects.filter(pk='ONB100').exists())

        detail = self.client.get(f'{REQUESTS}/{request_obj.pk}/details/').data
        self.assertTrue(detail['can_resubmit'])
        self.assertEqual(detail['form']['salary_remarks'], 'Negotiated')
        self.assertEqual(detail['form']['schedule_effective_from'], '2026-01-10')
        self.assertEqual(len(detail['form']['emergency_contacts']), 2)

        form = self.form(custom_base_salary='55000', emergency_contacts=json.dumps([
            {'employee_emergency_contact_name': 'Rahim', 'employee_emergency_contact_relationship': 'Father',
             'employee_emergency_contact_no': '01800000001'}]))
        photo = next(d['id'] for d in detail['documents'] if d['field_name'] == 'employee_photo')
        for name in ('employee_photo', 'employee_bachelor_certificate', 'bank_document', 'salary_document'):
            form.pop(name)
        form['removed_documents'] = json.dumps([photo])
        with self.captureOnCommitCallbacks(execute=True):
            response = self.client.patch(
                f'{REQUESTS}/{request_obj.pk}/resubmit/', form, format='multipart')
        self.assertEqual(response.status_code, 200, response.data)
        request_obj.refresh_from_db()
        self.assertEqual(request_obj.status, 'Pending')
        self.reset_approvals.assert_called_once_with('employee_onboarding', request_obj.pk)
        self.assertEqual(len(self.stored_files()), 3)
        entry = self.logs(request_obj, operation__contains='resubmitted').get()
        self.assertIn('55000', [c['new_value'] for c in entry.changes])

        self.approve(request_obj)
        salary = EmployeeSalaryStructure.objects.get(employee_id='ONB100')
        self.assertEqual(salary.custom_base_salary, Decimal('55000'))
        with salary.salary_document.open('rb') as handle:
            self.assertEqual(handle.read(), b'%PDF offer')
        self.assertFalse(EmployeeBasicInformation.objects.get(pk='ONB100').employee_photo)

    def test_failed_resubmission_leaves_the_rejected_request_as_it_was(self):
        request_obj = self.submit_new()
        self.reject(request_obj)
        self.reset_approvals.side_effect = ERPSignatoryError('ERP down')
        response = self.client.patch(
            f'{REQUESTS}/{request_obj.pk}/resubmit/', self.form(custom_base_salary='1'), format='multipart')
        self.assertEqual(response.status_code, 400)
        before = request_obj.operations
        request_obj.refresh_from_db()
        self.assertEqual((request_obj.status, request_obj.operations), ('Rejected', before))
        self.assertEqual(request_obj.documents.count(), 4)

    def test_approval_is_refused_when_it_can_no_longer_be_applied(self):
        request_obj = self.submit_new()
        self.assertIsNone(handler.approval_refusal(request_obj.pk))
        EmployeeBankInformation.objects.create(
            employee_id=self.boss, bank_name='City Bank', branch_name='G', account_holder_name='M',
            account_number='123456789')
        self.assertIn('Bank Information', handler.approval_refusal(request_obj.pk))

        with self.assertRaises(ApplyFailed):
            handler.on_approved(request_obj.pk, {'actor': 'MD1'})
        with self.assertRaises(ApplyFailed):
            handler.on_approved(request_obj.pk, {'actor': 'MD1'})
        request_obj.refresh_from_db()
        self.assertEqual(request_obj.status, 'Pending')
        self.assertFalse(EmployeeBasicInformation.objects.filter(pk='ONB100').exists())
        self.assertTrue(all(f.startswith('employee_onboarding/') for f in self.stored_files()))
        self.assertEqual(self.logs(request_obj, operation__contains='could not be applied').count(), 1)

        EmployeeBankInformation.objects.all().delete()
        response = self.client.post(f'{REQUESTS}/{request_obj.pk}/resend/')
        self.assertEqual(response.status_code, 200, response.data)
        self.assertTrue(EmployeeBasicInformation.objects.filter(pk='ONB100').exists())

    def test_applied_request_cannot_be_rejected(self):
        request_obj = self.submit_new()
        self.assertIsNone(handler.rejection_refusal(request_obj.pk))
        self.approve(request_obj)
        self.assertIn('already been applied', handler.rejection_refusal(request_obj.pk))
        handler.on_rejected(request_obj.pk, {})
        request_obj.refresh_from_db()
        self.assertEqual(request_obj.status, 'Approved')


class UpdateTests(OnboardingTestCase):

    def setUp(self):
        super().setUp()
        self.target = self.employee('EMP1', 'Omar')
        self.bank = EmployeeBankInformation.objects.create(
            employee_id=self.target, bank_name='City Bank', branch_name='Gulshan',
            account_holder_name='Omar', account_number='99887766')

    def edit_bank(self, **data):
        return self.client.patch(f'{BASE}/bank-information/EMP1/update/', data, format='json')

    def request_of(self, response):
        self.assertIn(response.status_code, (200, 201), response.data)
        return EmployeeOnboardingRequest.objects.get(pk=response.data['onboarding_request_id'])

    def test_old_value_stays_until_approved(self):
        request_obj = self.request_of(self.edit_bank(
            bank_name='City Bank', branch_name='Banani', account_holder_name='Omar',
            account_number='99887766'))
        self.assertEqual(request_obj.operations[0]['data'], {'branch_name': 'Banani'})
        self.bank.refresh_from_db()
        self.assertEqual(self.bank.branch_name, 'Gulshan')
        field = self.client.get(f'{REQUESTS}/{request_obj.pk}/details/').data['changes'][0]['fields'][0]
        self.assertEqual((field['old'], field['new']), ('Gulshan', 'Banani'))

        self.approve(request_obj)
        self.bank.refresh_from_db()
        self.assertEqual(self.bank.branch_name, 'Banani')
        entry = CRUDLog.objects.get(model_name='EmployeeBankInformation', record_id='EMP1')
        self.assertEqual(entry.user, self.user)
        self.assertEqual(entry.changes['branch_name'], {'old': 'Gulshan', 'new': 'Banani'})
        self.assertEqual(entry.operation, (
            f'Applied from onboarding request #{request_obj.pk}, requested by '
            f'{self.hr.employee_full_name()}, approved by {self.boss.employee_full_name()}'))

    def test_unchanged_edit_is_refused(self):
        response = self.edit_bank(branch_name='Gulshan', bank_address='')
        self.assertEqual(response.status_code, 400)
        self.assertIn('Nothing was changed', response.data['error'])
        self.assertFalse(EmployeeOnboardingRequest.objects.exists())

    def test_second_edit_of_a_pending_section_is_refused(self):
        request_obj = self.request_of(self.edit_bank(branch_name='Banani'))
        response = self.edit_bank(branch_name='Uttara')
        self.assertEqual(response.status_code, 400)
        self.assertIn(f'#{request_obj.pk}', response.data['error'])
        pending = self.client.get(f'{REQUESTS}/pending-for-employee/', {'employee_id': 'EMP1'}).data
        self.assertEqual([s['key'] for p in pending for s in p['sections']], ['bank_information'])

    def test_stale_value_refuses_approval(self):
        request_obj = self.request_of(self.edit_bank(branch_name='Banani'))
        EmployeeBankInformation.objects.filter(pk=self.bank.pk).update(branch_name='Mirpur')
        self.assertIn('Mirpur', handler.approval_refusal(request_obj.pk))
        with self.assertRaises(ApplyFailed):
            handler.on_approved(request_obj.pk, {'actor': 'MD1'})
        self.bank.refresh_from_db()
        self.assertEqual(self.bank.branch_name, 'Mirpur')

    def test_status_change_is_audited_as_the_submitter(self):
        request_obj = self.request_of(self.client.patch(
            f'{BASE}/EMP1/update/',
            {'employee_status': 'Resigned', 'employee_resigned_date': '2026-02-01'}, format='json'))
        self.assertFalse(EmployeeStatusChangeAudit.objects.exists())
        self.approve(request_obj)
        audit = EmployeeStatusChangeAudit.objects.get(employee=self.target)
        self.assertEqual((audit.new_status, audit.changed_by), ('Resigned', self.user))

    def test_photo_replacement_keeps_the_old_file_until_applied(self):
        self.target.employee_photo = SimpleUploadedFile('old.png', PHOTO, 'image/png')
        self.target.save()
        old = self.target.employee_photo.name
        with self.captureOnCommitCallbacks(execute=True):
            request_obj = self.request_of(self.client.patch(
                f'{BASE}/EMP1/update/',
                {'employee_photo': SimpleUploadedFile('new.png', PHOTO, 'image/png')},
                format='multipart'))
        self.assertIn(old, self.stored_files())
        handler.approval_refusal(request_obj.pk)
        self.assertIn(old, self.stored_files())
        with self.captureOnCommitCallbacks(execute=True):
            self.approve(request_obj)
        self.assertNotIn(old, self.stored_files())
        self.target.refresh_from_db()
        self.assertIn(self.target.employee_photo.name, self.stored_files())

    def test_several_sections_in_one_request(self):
        response = self.client.post(f'{REQUESTS}/submit-changes/', {
            'employee_id': 'EMP1',
            'operations': [
                {'section': 'basic_information', 'action': 'update', 'data': {'employee_first_name': 'Umar'}},
                {'section': 'personal_information', 'action': 'create', 'data': {
                    'employee_gender': 'male', 'employee_fathers_name': 'A', 'employee_mothers_name': 'B',
                    'employee_date_of_birth': '1990-01-01'}},
            ],
        }, format='json')
        request_obj = self.request_of(response)
        self.assertEqual(len(request_obj.changes), 2)
        self.approve(request_obj)
        self.target.refresh_from_db()
        self.assertEqual(self.target.employee_first_name, 'Umar')
        self.assertEqual(EmployeePersonalInformation.objects.get(employee_id='EMP1').employee_gender, 'male')

    def test_emergency_contact_delete_waits_for_approval(self):
        contact = EmployeeEmergencyContactInformation.objects.create(
            employee_id=self.target, employee_emergency_contact_name='Rahim',
            employee_emergency_contact_relationship='Father', employee_emergency_contact_no='01800000001')
        request_obj = self.request_of(
            self.client.delete(f'{BASE}/emergency-contact-information/{contact.pk}/delete/'))
        self.assertTrue(EmployeeEmergencyContactInformation.objects.filter(pk=contact.pk).exists())
        self.assertEqual(request_obj.changes[0]['object_label'], 'Rahim')
        self.approve(request_obj)
        self.assertFalse(EmployeeEmergencyContactInformation.objects.filter(pk=contact.pk).exists())

    def test_salary_structures_page_waits_for_approval(self):
        assignment = EmployeeSalaryStructure.objects.create(
            employee=self.target, salary_structure=self.structure, effective_from=date(2024, 1, 1))
        from service_payroll.views.employee_related.employee_salary_structure import (
            EmployeeSalaryStructureViewSet)
        from rest_framework.test import APIRequestFactory, force_authenticate

        def call(method, action, data=None):
            http = getattr(APIRequestFactory(), method)('/', data, format='json')
            force_authenticate(http, self.user)
            return EmployeeSalaryStructureViewSet.as_view({method: action})(http, pk=assignment.pk)

        request_obj = self.request_of(call(
            'patch', 'update_salary_structure', {'custom_base_salary': '70000'}))
        self.assertEqual(request_obj.source, 'salary_structures')
        # The same section from the profile is the same pending change.
        self.assertEqual(self.client.patch(
            f'{BASE}/salary-structure/EMP1/update/', {'custom_base_salary': '1'},
            format='json').status_code, 400)
        assignment.refresh_from_db()
        self.assertIsNone(assignment.custom_base_salary)
        self.approve(request_obj)
        assignment.refresh_from_db()
        self.assertEqual(assignment.custom_base_salary, Decimal('70000'))

        request_obj = self.request_of(call('delete', 'delete_salary_structure'))
        self.assertTrue(EmployeeSalaryStructure.objects.filter(pk=assignment.pk).exists())
        self.approve(request_obj)
        self.assertFalse(EmployeeSalaryStructure.objects.filter(pk=assignment.pk).exists())


class AuditTests(OnboardingTestCase):

    def test_each_step_is_recorded_once(self):
        request_obj = self.submit_new()
        submitted = self.logs(request_obj, action='CREATE').get()
        self.assertEqual(submitted.user, self.user)
        self.assertIn('Add Employee', submitted.operation)
        self.assertIn('Nadia', [c['new_value'] for c in submitted.changes])
        self.assertIn('cheque.pdf', [c['new_value'] for c in submitted.changes])
        self.assertEqual(self.logs(request_obj, operation='Sent to the signatories').count(), 1)

        self.details.return_value = chain(
            {'approver': 'HR1', 'status': 'Approved', 'comment': 'Looks right'}, {'approver': 'MD1'})
        for _ in range(2):
            handler.on_layer_advanced(request_obj.pk, [{'employee_id': 'MD1'}], {})
        layer = self.logs(request_obj, operation__startswith='Layer 1 approved').get()
        self.assertEqual(layer.user, self.user)
        self.assertIn('Looks right', layer.operation)

        self.details.return_value = chain(
            {'approver': 'HR1', 'status': 'Approved', 'comment': 'Looks right'},
            {'approver': 'MD1', 'status': 'Approved'})
        self.approve(request_obj)
        self.assertEqual(self.logs(request_obj, operation__startswith='Layer').count(), 2)
        applied = self.logs(request_obj, operation__contains='applied to employee ONB100').get()
        self.assertEqual(applied.user, self.boss_user)

        history = self.client.get(f'{REQUESTS}/{request_obj.pk}/history/')
        self.assertEqual(history.status_code, 200, history.data)
        self.assertEqual(history.data['total_changes'], 5)


class BulkDecisionTests(OnboardingTestCase):

    def setUp(self):
        super().setUp()
        self.new = self.submit_new()
        target = self.employee('EMP1', 'Omar')
        EmployeeBankInformation.objects.create(
            employee_id=target, bank_name='City Bank', branch_name='Gulshan',
            account_holder_name='Omar', account_number='99887766')
        response = self.client.patch(
            f'{BASE}/bank-information/EMP1/update/', {'branch_name': 'Banani'}, format='json')
        self.update = EmployeeOnboardingRequest.objects.get(pk=response.data['onboarding_request_id'])
        self.client.force_authenticate(self.boss_user)
        self.turns = {self.new.pk: 'MD1', self.update.pk: 'MD1'}

        self.patch('get_signatory_bulk', side_effect=lambda task_type, ids, *args, **kwargs: {
            'success': True, 'results': {
                i: {'details': chain({'pk': int(i), 'approver': self.turns.get(int(i)), 'can': True})}
                for i in ids}})
        self.erp_approve = self.patch(
            'approve', side_effect=lambda pk, by, comments: handler.on_approved(pk, {'actor': by}))
        self.erp_reject = self.patch(
            'reject', side_effect=lambda pk, by, comments: handler.on_rejected(pk, {}))

    def act(self, action, ids, comments=''):
        return self.client.post(f'{REQUESTS}/bulk-approve-reject/', {
            'action': action, 'request_ids': ids, 'comments': comments}, format='json')

    def test_approves_new_and_update_together(self):
        response = self.act('approve', [self.new.pk, self.update.pk, self.new.pk])
        self.assertEqual((response.data['total'], response.data['succeeded']), (2, 2), response.data)
        self.assertTrue(EmployeeBasicInformation.objects.filter(pk='ONB100').exists())
        self.assertEqual(EmployeeBankInformation.objects.get(employee_id='EMP1').branch_name, 'Banani')
        self.assertEqual(CRUDLog.objects.filter(
            model_name='EmployeeOnboardingRequest', record_id='bulk').count(), 1)

    def test_one_failure_does_not_block_the_rest(self):
        EmployeeBankInformation.objects.filter(employee_id='EMP1').update(branch_name='Mirpur')

        def approve(pk, by, comments):
            reason = handler.approval_refusal(pk)
            if reason:
                raise ERPSignatoryError(reason)
            handler.on_approved(pk, {'actor': by})
        self.erp_approve.side_effect = approve
        response = self.act('approve', [self.new.pk, self.update.pk])
        self.assertEqual((response.data['succeeded'], response.data['failed']), (1, 1))
        failed = next(r for r in response.data['results'] if not r['success'])
        self.assertIn('Mirpur', failed['message'])

    def test_requests_awaiting_someone_else_are_refused(self):
        self.turns[self.update.pk] = 'HR1'
        response = self.act('approve', [self.update.pk])
        self.assertEqual(response.data['failed'], 1)
        self.erp_approve.assert_not_called()
        rows = self.client.get(f'{REQUESTS}/fetch/', {'company_id': self.company.pk}).data['results']
        self.assertEqual({r['id']: r['awaiting_me'] for r in rows}, {self.new.pk: True, self.update.pk: False})

    def test_reject_needs_a_comment(self):
        self.assertEqual(self.act('reject', [self.new.pk], '  ').status_code, 400)
        response = self.act('reject', [self.new.pk, self.update.pk], 'Incomplete')
        self.assertEqual(response.data['succeeded'], 2)
        self.new.refresh_from_db()
        self.assertEqual(self.new.status, 'Rejected')

    def test_bulk_decisions_are_marked_in_the_audit(self):
        self.details.side_effect = lambda task_type, pk, **kwargs: chain(
            {'pk': pk, 'approver': 'MD1', 'status': 'Approved'})
        self.act('approve', [self.new.pk])
        self.assertIn('bulk action', self.logs(self.new, operation__startswith='Layer').get().operation)
        self.new.refresh_from_db()
        self.assertNotIn('bulk_by', self.new.signatory_log)


class BulkUploadTests(OnboardingTestCase):

    def test_file_with_new_changed_unchanged_and_bad_rows(self):
        self.employee('ONB001', 'Omar', employee_appointment_location=self.location)
        self.employee('ONB002', 'Rina', employee_appointment_location=self.location)
        job = BulkUploadJob.objects.create(
            feature='add-employee', spec_key='employee', kind=BulkJobKind.UPLOAD, upload_format='xlsx',
            company=self.company, original_filename='staff.xlsx', status=BulkJobStatus.VALIDATED,
            created_by=self.hr)
        base = {
            'last_name': 'Test', 'department': 'IT', 'designation': 'Engineer',
            'appointment_location': 'HQ', 'working_location': 'HQ',
            'hiring_date': '2020-01-01', 'joining_date': '2020-01-01'}
        rows = [
            {**base, 'employee_id': 'ONB010', 'first_name': 'Fresh'},
            {**base, 'employee_id': 'ONB001', 'first_name': 'Umar'},
            {**base, 'employee_id': 'ONB002', 'first_name': 'Rina'},
            {**base, 'employee_id': 'XXX', 'first_name': 'Bad'},
        ]
        for number, row in enumerate(rows, start=5):
            BulkUploadJobRow.objects.create(job=job, row_number=number, normalized=row, is_valid=True)
        self.create_approvals.side_effect = [ERPSignatoryError('ERP down'), {'success': True}]
        commit_job(str(job.pk))

        labels = {r.normalized['employee_id']: r for r in BulkUploadJobRow.objects.filter(job=job)}
        self.assertIn('New request', labels['ONB010'].created_object_label)
        self.assertIn('Update request', labels['ONB001'].created_object_label)
        self.assertIn('No changes', labels['ONB002'].created_object_label)
        self.assertEqual(labels['XXX'].commit_state, 'FAILED')

        new = EmployeeOnboardingRequest.objects.get(employee_code='ONB010')
        update = EmployeeOnboardingRequest.objects.get(employee_code='ONB001')
        self.assertEqual(EmployeeOnboardingRequest.objects.count(), 2)
        self.assertEqual((new.routed_at, new.routing_error), (None, 'ERP down'))
        self.assertIsNotNone(update.routed_at)
        self.assertEqual(new.submitted_by, self.user)
        self.assertIn('staff.xlsx', self.logs(new, action='CREATE').get().operation)
        self.assertFalse(EmployeeBasicInformation.objects.filter(pk='ONB010').exists())

        self.create_approvals.side_effect = None
        self.assertEqual(self.client.post(f'{REQUESTS}/{new.pk}/resend/').status_code, 200)
        self.approve(new)
        self.approve(update)
        self.assertEqual(EmployeeBasicInformation.objects.get(pk='ONB010').employee_first_name, 'Fresh')
        self.assertEqual(EmployeeBasicInformation.objects.get(pk='ONB001').employee_first_name, 'Umar')


class PermissionTests(OnboardingTestCase):

    def test_endpoints_need_their_permission(self):
        self.client.force_authenticate(
            User.objects.create_user(username='EMP9', password='x', employee_profile=self.employee('EMP9', 'Plain')))
        request_obj = EmployeeOnboardingRequest.objects.create(
            request_type='New', source='add_employee', employee_code='ONB1', company=self.company)
        for method, path in (
            ('get', f'{REQUESTS}/fetch/'), ('get', f'{REQUESTS}/{request_obj.pk}/details/'),
            ('get', f'{REQUESTS}/{request_obj.pk}/history/'), ('post', f'{REQUESTS}/bulk-approve-reject/'),
            ('patch', f'{REQUESTS}/{request_obj.pk}/resubmit/'), ('post', f'{REQUESTS}/{request_obj.pk}/resend/'),
            ('post', f'{REQUESTS}/submit-changes/'), ('post', f'{BASE}/create-employee/'),
        ):
            self.assertEqual(getattr(self.client, method)(path).status_code, 403, path)
