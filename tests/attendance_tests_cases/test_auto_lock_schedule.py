"""
Auto-lock on lock days 29-31.

The per-company beat row used to fire on ``day_of_month=lock_day`` literally, so a
lock day of 31 never ran in a 30-day month, and the per-company task did not check the
day at all. The row now fires on days 28-31 and the task applies the clamp.
"""

import datetime as dt
from unittest import mock

from django.test import TestCase
from django_celery_beat.models import PeriodicTask

from attendance.attendance_lock import AttendanceLock
from attendance.celery_beat import setup_auto_lock_schedule
from attendance.models import AttendanceRecord, AttendanceSettings, AttendanceStatus
from business_company.models import Company, CompanyLocation
from employee.models import EmployeeBasicInformation


class AutoLockScheduleTests(TestCase):

    def setUp(self):
        self.company = Company.objects.create(name='Lock Co', employee_id_prefix='LC')
        self.location = CompanyLocation.objects.create(company=self.company, name='HQ')
        self.settings = AttendanceSettings.objects.create(
            company=self.company, tracking_methods=['biometric'],
            working_days=['monday'], standard_work_hours=8,
            auto_lock_enabled=True, lock_day_of_month=31,
        )
        employee = EmployeeBasicInformation.objects.create(
            employee_id='LC001', employee_first_name='T', employee_last_name='1',
            employee_company=self.company, employee_working_location=self.location,
            employee_joining_date=dt.date(2025, 1, 1),
        )
        self.record = AttendanceRecord.objects.create(
            employee=employee, date=dt.date(2026, 5, 10), status=AttendanceStatus.PRESENT,
            check_in_method='manual', check_out_method='manual',
            check_in_location='', check_out_location='',
        )

    def _run_on(self, day):
        with mock.patch('attendance.attendance_lock.timezone.localdate', return_value=day):
            return AttendanceLock.check_and_lock_attendance(company_id=str(self.company.pk))

    def test_cron_covers_the_end_of_every_month(self):
        setup_auto_lock_schedule(self.settings)
        task = PeriodicTask.objects.get(name=f'auto_lock_{self.company.pk}')
        self.assertEqual(task.crontab.day_of_month, '28-31')

    def test_early_lock_day_keeps_its_exact_day(self):
        self.settings.lock_day_of_month = 5
        setup_auto_lock_schedule(self.settings)
        task = PeriodicTask.objects.get(name=f'auto_lock_{self.company.pk}')
        self.assertEqual(task.crontab.day_of_month, '5')

    def test_lock_day_31_locks_on_the_last_day_of_a_30_day_month(self):
        self.assertEqual(self._run_on(dt.date(2026, 6, 30)), 1)
        self.record.refresh_from_db()
        self.assertTrue(self.record.is_locked)  # June locks May

    def test_lock_day_31_does_not_lock_on_the_28th(self):
        self.assertEqual(self._run_on(dt.date(2026, 6, 28)), 0)
        self.record.refresh_from_db()
        self.assertFalse(self.record.is_locked)
