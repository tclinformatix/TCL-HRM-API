"""
The async monthly-calendar Excel export.

The endpoint returns 202 immediately and the *file* is produced by
``generate_company_monthly_excel_report``, which writes it to Temporary_Files and
notifies the requester with a ``download-temp`` link. That task swallows every
exception into a log line, so if the render breaks the only user-visible symptom is
that the notification never arrives - the request still returns its cheerful 202.

These tests run the task body for real and assert the notification and the file,
which is the only way that silent-failure mode gets caught.
"""

import datetime as dt
import os
import shutil
import tempfile

from django.test import TestCase, override_settings

from attendance import tasks
from attendance.models import AttendanceRecord, AttendanceSettings, AttendanceStatus
from authentication.models import HRMUser
from business_company.models import Company, CompanyLocation
from employee.models import EmployeeBasicInformation
from notification.models import Notification


class MonthlyExcelExportTaskTest(TestCase):

    def setUp(self):
        self.media_root = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.media_root, ignore_errors=True)

        self.company = Company.objects.create(name='Export Co')
        self.location = CompanyLocation.objects.create(company=self.company, name='HQ')
        AttendanceSettings.objects.create(
            company=self.company,
            tracking_methods=['biometric'],
            working_days=['sunday', 'monday', 'tuesday', 'wednesday', 'thursday'],
            standard_work_hours=8,
        )

        self.employee = EmployeeBasicInformation.objects.create(
            employee_id='EXP001',
            employee_first_name='Export',
            employee_last_name='Employee',
            employee_company=self.company,
            employee_working_location=self.location,
            employee_joining_date=dt.date(2025, 1, 1),
        )
        self.user = HRMUser.objects.create(
            username='EXP001',
            email='exp001@example.com',
            employee_profile=self.employee,
        )

        AttendanceRecord.objects.create(
            employee=self.employee,
            date=dt.date(2026, 8, 3),
            status=AttendanceStatus.PRESENT,
            workhours=8,
            overtime_hours=0,
        )

    def _run(self, date_str='2026-08-01', location_id=None):
        with override_settings(MEDIA_ROOT=self.media_root):
            tasks.generate_company_monthly_excel_report(
                date_str,
                str(self.company.id),
                location_id,
                None,
                self.user.id,
            )

    def test_the_task_produces_a_file_and_a_download_notification(self):
        self._run()

        notification = Notification.objects.filter(
            title='Monthly Attendance Excel Report Ready'
        ).first()
        self.assertIsNotNone(
            notification,
            'the export task failed silently - no notification was created, so the '
            'user who got a 202 never receives their report',
        )
        self.assertIn('download-temp/?token=', notification.link)

        temp_dir = os.path.join(self.media_root, 'Temporary_Files')
        written = os.listdir(temp_dir) if os.path.isdir(temp_dir) else []
        self.assertEqual(len(written), 1, f'expected one rendered workbook, got {written}')
        self.assertTrue(written[0].endswith('.xlsx'))
        self.assertGreater(os.path.getsize(os.path.join(temp_dir, written[0])), 0)

    def test_the_token_in_the_link_matches_the_written_file(self):
        """The link is useless if download-temp cannot find the file by its token."""
        self._run()

        notification = Notification.objects.get(title='Monthly Attendance Excel Report Ready')
        token = notification.link.split('token=')[-1]

        temp_dir = os.path.join(self.media_root, 'Temporary_Files')
        self.assertTrue(
            any(name.startswith(token) for name in os.listdir(temp_dir)),
            'no saved file is named after the token handed to the user',
        )
