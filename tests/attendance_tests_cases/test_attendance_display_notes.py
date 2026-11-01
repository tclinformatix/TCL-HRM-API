"""
display_notes must name the employee who acted - "Full Name (EmployeeID)" - and never
fall back to a made-up "Admin (Super User)" when the actor is an employee.
"""

from datetime import date

from django.test import TestCase

from attendance.models import AttendanceRecord, AttendanceRegularizationRequest, AttendanceStatus
from attendance.utils.utils_attendance_record.utils_attendance_record import AttendanceRecordUtil
from attendance.utils.utils_regularization.utils_regularization_signatory import (
    AttendanceRegularizationSignatoryHandler,
)
from authentication.models import HRMUser
from business_company.models import Company
from employee.models import EmployeeBasicInformation


class AttendanceDisplayNotesTest(TestCase):

    def setUp(self):
        self.company = Company.objects.create(name='Test Company')
        self.employee = EmployeeBasicInformation.objects.create(
            employee_id='TCL10124', employee_first_name='Rahim', employee_last_name='Uddin',
            employee_company=self.company,
        )
        self.hr = EmployeeBasicInformation.objects.create(
            employee_id='TCL10001', employee_first_name='Karim', employee_last_name='Hasan',
            employee_company=self.company,
        )
        self.hr_user = HRMUser.objects.create_user('TCL10001', employee_profile=self.hr)
        self.record = AttendanceRecord.objects.create(
            employee=self.employee, date=date(2026, 7, 1), status=AttendanceStatus.PRESENT,
        )

    def _notes(self):
        self.record.refresh_from_db()
        return AttendanceRecordUtil.get_display_notes(self.record)

    def test_manual_created_by_employee(self):
        self.record.manually_attendance_notes = 'Forgot card'
        self.record.created_by = self.hr_user
        self.record.save()
        self.assertIn('Manually created by Karim Hasan (TCL10001): Forgot card', self._notes())

    def test_manual_only_updated_by_falls_back(self):
        self.record.manually_attendance_notes = 'Device down'
        self.record.updated_by = self.hr_user
        self.record.save()
        self.assertIn('Manually updated by Karim Hasan (TCL10001): Device down', self._notes())

    def test_user_without_profile_resolved_by_username(self):
        user = HRMUser.objects.create_user('TCL10124')
        self.record.manually_attendance_notes = 'x'
        self.record.created_by = user
        self.record.save()
        self.assertIn('Rahim Uddin (TCL10124)', self._notes())

    def test_superuser_without_employee(self):
        admin = HRMUser.objects.create_superuser('root')
        self.record.manually_attendance_notes = 'x'
        self.record.created_by = admin
        self.record.save()
        self.assertIn('Manually created by root (Super User): x', self._notes())

    def _regularization(self, reviewed_by=None):
        self.record.is_regularized = True
        self.record.save()
        return AttendanceRegularizationRequest.objects.create(
            attendance_record=self.record, employee=self.employee, date=self.record.date,
            reason='late', status='approved', reviewed_by=reviewed_by,
        )

    def test_regularized_by_employee(self):
        self._regularization(reviewed_by=self.hr_user)
        self.assertIn('Regularized by Karim Hasan (TCL10001): Approved', self._notes())

    def test_regularized_without_reviewer_never_says_admin(self):
        self._regularization()
        notes = self._notes()
        self.assertIn('Regularized: Approved', notes)
        self.assertNotIn('Admin', notes)

    def test_signatory_rejection_records_actor(self):
        regularization = self._regularization()
        regularization.status = 'pending'
        regularization.save()
        AttendanceRegularizationSignatoryHandler().on_rejected(regularization.pk, {'actor': 'TCL10001'})
        regularization.refresh_from_db()
        self.assertEqual(regularization.status, 'rejected')
        self.assertEqual(regularization.reviewed_by, self.hr_user)

    def test_actor_user_unknown_actor(self):
        handler = AttendanceRegularizationSignatoryHandler()
        self.assertIsNone(handler.actor_user({'actor': 'NOPE'}))
        self.assertIsNone(handler.actor_user({}))
