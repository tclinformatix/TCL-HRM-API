"""
Record history is served only for records inside the caller's grant.

``get_instance_history`` reads the audit log by ``(model_name, record_id)`` alone, and every
entry carries the old and new value of each changed field -- bank details, salaries, medical
history. The ``<pk>/history/`` endpoints used to serve it behind nothing but the feature's
``audit-view`` action, so any holder could read any company's records by walking ids.
``scoped_instance_history`` resolves the record within the caller's companies and locations
first; these tests pin the helper, a representative endpoint from each shape of scope, and a
guard that no view goes back to reading the log unscoped.
"""
import datetime as dt
import pathlib
import re

from django.conf import settings
from django.test import TestCase

from attendance.models import AttendanceRecord, AttendanceRegularizationRequest
from business_company.models import CompanyDepartment
from employee.models import EmployeeEmergencyContactInformation
from service_payroll.models import PayPeriod
from system_manager.utils.audit_history_utils import HistoryNotFound, scoped_instance_history

from ..dashboard_test_cases.test_workspace_foundation import WorkspaceTestBase


class ScopedInstanceHistoryTest(WorkspaceTestBase):
    """Alice holds Alpha / Alpha HQ."""

    def history(self, user, model, record_id, **scope):
        request = self.factory.get('/')
        request.user = user
        return scoped_instance_history(request, model, record_id, model_name='X', **scope)

    def department(self, company, location):
        self._seq += 1
        return CompanyDepartment.objects.create(
            company=company, location=location, name=f'Dept {self._seq}',
            department_id_prefix=f'D{self._seq}',
        )

    def test_a_record_inside_the_grant_is_served(self):
        own = self.department(self.alpha, self.alpha_hq)

        history = self.history(self.alice, CompanyDepartment, own.pk, company='company', location='location')

        self.assertEqual(history['record_id'], str(own.pk))

    def test_another_company_is_not_found(self):
        theirs = self.department(self.beta, self.beta_hq)

        with self.assertRaises(HistoryNotFound):
            self.history(self.alice, CompanyDepartment, theirs.pk, company='company')

    def test_another_location_of_the_same_company_is_not_found(self):
        annex = self.department(self.alpha, self.alpha_annex)

        with self.assertRaises(HistoryNotFound):
            self.history(self.alice, CompanyDepartment, annex.pk, company='company', location='location')

    def test_a_record_with_no_location_belongs_to_the_whole_company(self):
        company_wide = self.department(self.alpha, None)

        self.history(self.alice, CompanyDepartment, company_wide.pk, company='company', location='location')

    def test_any_of_several_company_fields_will_do(self):
        theirs = self.department(self.beta, self.beta_hq)

        with self.assertRaises(HistoryNotFound):
            self.history(self.alice, CompanyDepartment, theirs.pk, company=('company', 'location__company'))

        self.extend_scope(self.alice, companies=[self.beta])
        alice = type(self.alice).objects.get(pk=self.alice.pk)  # drop the per-request cache
        self.history(alice, CompanyDepartment, theirs.pk, company=('company', 'location__company'))

    def test_an_id_of_the_wrong_shape_is_not_found_rather_than_an_error(self):
        with self.assertRaises(HistoryNotFound):
            self.history(self.alice, CompanyDepartment, 'not-a-number', company='company')

    def test_a_deleted_record_is_not_found(self):
        gone = self.department(self.alpha, self.alpha_hq)
        pk = gone.pk
        gone.delete()

        with self.assertRaises(HistoryNotFound):
            self.history(self.alice, CompanyDepartment, pk, company='company')

    def test_owner_scope_serves_only_the_callers_own_records(self):
        other = self.employee(self.alpha, self.alpha_hq)

        self.history(self.alice, 'employee.EmployeeBasicInformation', self.alice_employee.pk, owner='pk')
        with self.assertRaises(HistoryNotFound):
            self.history(self.alice, 'employee.EmployeeBasicInformation', other.pk, owner='pk')

    def test_owner_scope_refuses_a_user_with_no_employee_profile(self):
        root = self.user('root', superuser=True)

        with self.assertRaises(HistoryNotFound):
            self.history(root, 'employee.EmployeeBasicInformation', self.alice_employee.pk, owner='pk')

    def test_superuser_sees_every_company(self):
        root = self.user('root', superuser=True)
        theirs = self.department(self.beta, self.beta_hq)

        self.history(root, CompanyDepartment, theirs.pk, company='company', location='location')


class HistoryEndpointScopeTest(WorkspaceTestBase):
    """One endpoint per shape of scope: company, location, employee code, employee FK, owner."""

    def setUp(self):
        super().setUp()
        self.outsider = self.employee(self.beta, self.beta_hq)
        self.colleague = self.employee(self.alpha, self.alpha_hq)
        self.grant(self.alice, *[
            (feature, 'audit-view')
            for feature in ('company-location', 'employee', 'pay-period', 'attendance-regularization-request')
        ])
        self.client_ = self.api(self.alice)

    def get(self, url):
        return self.client_.get(url)

    def assertServed(self, url):
        response = self.get(url)
        self.assertEqual(response.status_code, 200, response.data)
        self.assertIn('history', response.data)

    def assertNotServed(self, url):
        response = self.get(url)
        self.assertEqual(response.status_code, 404, response.data)
        self.assertNotIn('history', response.data)

    def test_company_location(self):
        base = '/api/business_company/company-location'
        self.assertServed(f'{base}/{self.alpha_hq.pk}/history/')
        self.assertNotServed(f'{base}/{self.beta_hq.pk}/history/')

    def test_pay_period(self):
        def period(company):
            return PayPeriod.objects.create(
                company=company, period_name='July 2026', start_date=dt.date(2026, 7, 1),
                end_date=dt.date(2026, 7, 31), payment_date=dt.date(2026, 8, 5),
            )

        base = '/api/service_payroll/pay-periods'
        self.assertServed(f'{base}/{period(self.alpha).pk}/history/')
        self.assertNotServed(f'{base}/{period(self.beta).pk}/history/')

    def test_employee_sub_records_keyed_on_the_employee_code(self):
        """Bank, medical and the like take the employee's code as their URL pk."""
        for section in ('bank-information', 'medical-history-information', 'personal-information'):
            with self.subTest(section=section):
                base = f'/api/employee/employee/{section}'
                self.assertServed(f'{base}/{self.colleague.employee_id}/history/')
                self.assertNotServed(f'{base}/{self.outsider.employee_id}/history/')

    def test_employee_sub_records_keyed_on_their_own_pk(self):
        def contact(employee):
            return EmployeeEmergencyContactInformation.objects.create(
                employee_id=employee, employee_emergency_contact_name='Next of kin',
                employee_emergency_contact_no='0100',
            )

        base = '/api/employee/employee/emergency-contact-information'
        self.assertServed(f'{base}/{contact(self.colleague).pk}/history/')
        self.assertNotServed(f'{base}/{contact(self.outsider).pk}/history/')

    def test_emergency_contacts_are_found_by_either_key(self):
        """The employee page asks by employee code; the list asks by the contact's own pk."""
        def contact(employee):
            return EmployeeEmergencyContactInformation.objects.create(
                employee_id=employee, employee_emergency_contact_name='Next of kin',
                employee_emergency_contact_no='0100',
            )

        contact(self.colleague)
        contact(self.outsider)
        base = '/api/employee/employee/emergency-contact-information'
        self.assertServed(f'{base}/{self.colleague.employee_id}/history/')
        self.assertNotServed(f'{base}/{self.outsider.employee_id}/history/')

    def test_self_service_serves_only_the_callers_own_requests(self):
        def request_for(employee):
            record = AttendanceRecord.objects.create(
                employee=employee, date=self.DAY, status='Absent', check_in_method='manual',
                check_out_method='manual', check_in_location='-', check_out_location='-',
            )
            return AttendanceRegularizationRequest.objects.create(
                attendance_record=record, employee=employee, date=self.DAY,
                reason='Forgot to check in', reviewer_comments='',
            )

        base = '/api/service_attendance/my-regularization-request'
        self.assertServed(f'{base}/{request_for(self.alice_employee).pk}/history/')
        self.assertNotServed(f'{base}/{request_for(self.colleague).pk}/history/')


class NoUnscopedHistoryTest(TestCase):
    """A new ``<pk>/history/`` endpoint must not go back to reading the log unscoped."""

    # Each reads history only after resolving the record against the caller's grant itself,
    # or serves a model with no company to scope by.
    ALLOWED = {
        'business_company/views/company_group_viewset.py',      # CompanyGroup: global
        'business_company/views/industry_viewset.py',           # Industry: global
        'service_payroll/views/module_settings_viewset.py',     # resolves via _record(pk)
        'service_payroll/views/payroll/attendance_payroll_rule.py',  # resolves via _record(pk)
    }

    def test_views_read_record_history_through_the_scoped_helper(self):
        root = pathlib.Path(settings.BASE_DIR)
        offenders = []
        for path in root.rglob('*.py'):
            relative = path.relative_to(root).as_posix()
            if relative.split('/')[0] in ('venv', 'tests', 'staticfiles') or relative in self.ALLOWED:
                continue
            if relative == 'system_manager/utils/audit_history_utils.py':
                continue
            text = path.read_text(errors='ignore')
            if re.search(r'(?<![\w.])get_instance_history\(', text):
                offenders.append(relative)

        self.assertEqual(offenders, [], 'Use scoped_instance_history (or a scoped lookup) for record history.')
