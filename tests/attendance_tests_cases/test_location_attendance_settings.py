"""
The punch-window settings: the company default on AttendanceSettings, and a location's
override of it. Both decide which day owns each punch, so saving either has to requeue
the attendance it changes.
"""

import datetime as dt
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse
from rest_framework import status
from rest_framework.test import APIClient

from attendance.models import AttendanceRecomputeQueue, AttendanceSettings, LocationAttendanceSettings
from business_company.models import Company, CompanyLocation
from employee.models import EmployeeBasicInformation


class PunchWindowSettingsTestBase(TestCase):

    def setUp(self):
        self.company = Company.objects.create(name='Window Co', employee_id_prefix='WC')
        self.other_company = Company.objects.create(name='Other Co', employee_id_prefix='OC')
        self.site = CompanyLocation.objects.create(company=self.company, name='Site')
        self.office = CompanyLocation.objects.create(company=self.company, name='Office')
        self.foreign = CompanyLocation.objects.create(company=self.other_company, name='Elsewhere')
        self.settings = AttendanceSettings.objects.create(
            company=self.company,
            tracking_methods=['biometric'],
            working_days=['sunday', 'monday'],
            standard_work_hours=Decimal('8.00'),
        )
        self.site_worker = EmployeeBasicInformation.objects.create(
            employee_id='WC001', employee_first_name='Site', employee_last_name='Worker',
            employee_company=self.company, employee_working_location=self.site,
            employee_joining_date=dt.date(2025, 1, 1),
        )
        self.office_worker = EmployeeBasicInformation.objects.create(
            employee_id='WC002', employee_first_name='Office', employee_last_name='Worker',
            employee_company=self.company, employee_working_location=self.office,
            employee_joining_date=dt.date(2025, 1, 1),
        )

        self.user = get_user_model().objects.create_superuser('window_admin', 'a@example.com', 'pw')
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)

    def queued_employees(self):
        return set(AttendanceRecomputeQueue.objects.values_list('employee_id', flat=True))


class CompanyPunchWindowTest(PunchWindowSettingsTestBase):

    def update(self, **fields):
        payload = {
            'company': self.company.id,
            'tracking_methods': ['biometric'],
            'working_days': ['sunday', 'monday'],
            'standard_work_hours': '8.00',
            **fields,
        }
        url = reverse('attendance-settings-update-attendance-settings', kwargs={'pk': self.settings.pk})
        return self.client.patch(url, payload, format='json')

    def test_new_settings_accept_punches_at_any_time(self):
        self.assertIsNone(self.settings.punch_before_shift_minutes)
        self.assertIsNone(self.settings.punch_after_shift_minutes)
        self.assertEqual(self.settings.day_start_time, dt.time(0, 0))

    def test_the_window_is_returned_and_can_be_changed(self):
        with self.captureOnCommitCallbacks(execute=True):
            response = self.update(punch_before_shift_minutes=60, punch_after_shift_minutes=None,
                                   day_start_time='06:00')

        self.assertEqual(response.status_code, status.HTTP_200_OK, response.data)
        self.assertEqual(response.data['punch_before_shift_minutes'], 60)
        self.assertIsNone(response.data['punch_after_shift_minutes'])
        self.assertEqual(response.data['day_start_time'], '06:00:00')

    def test_a_limit_longer_than_a_day_is_refused(self):
        response = self.update(punch_before_shift_minutes=1441)

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    def test_changing_the_window_requeues_the_whole_company(self):
        with self.captureOnCommitCallbacks(execute=True):
            self.update(punch_after_shift_minutes=120)

        self.assertEqual(self.queued_employees(), {self.site_worker.pk, self.office_worker.pk})


class LocationPunchWindowTest(PunchWindowSettingsTestBase):

    def create(self, location, **fields):
        payload = {'company': self.company.id, 'location': location.id, **fields}
        return self.client.post(
            reverse('attendance-location-settings-create-location-settings'), payload, format='json',
        )

    def test_the_list_shows_every_location_with_its_override_or_none(self):
        LocationAttendanceSettings.objects.create(
            company=self.company, location=self.site, punch_before_shift_minutes=30,
        )

        response = self.client.get(
            reverse('attendance-location-settings-list-location-settings'), {'company_id': self.company.id},
        )

        self.assertEqual(response.status_code, status.HTTP_200_OK, response.data)
        by_location = {row['location']: row['override'] for row in response.data}
        self.assertEqual(set(by_location), {self.site.pk, self.office.pk})
        self.assertEqual(by_location[self.site.pk]['punch_before_shift_minutes'], 30)
        self.assertIsNone(by_location[self.office.pk])

    def test_an_override_is_created_and_requeues_only_that_location(self):
        with self.captureOnCommitCallbacks(execute=True):
            response = self.create(self.site, punch_before_shift_minutes=60, day_start_time='05:00')

        self.assertEqual(response.status_code, status.HTTP_201_CREATED, response.data)
        self.assertEqual(self.queued_employees(), {self.site_worker.pk})

    def test_a_location_can_have_only_one_override(self):
        self.create(self.site, punch_before_shift_minutes=60)

        response = self.create(self.site, punch_before_shift_minutes=30)

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    def test_a_location_of_another_company_is_refused(self):
        response = self.create(self.foreign, punch_before_shift_minutes=60)

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertFalse(LocationAttendanceSettings.objects.exists())

    def test_an_override_is_updated_and_deleted(self):
        override = LocationAttendanceSettings.objects.create(
            company=self.company, location=self.site, punch_before_shift_minutes=60,
        )

        response = self.client.patch(
            reverse('attendance-location-settings-update-location-settings', kwargs={'pk': override.pk}),
            {'punch_before_shift_minutes': None}, format='json',
        )
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.data)
        override.refresh_from_db()
        self.assertIsNone(override.punch_before_shift_minutes)

        with self.captureOnCommitCallbacks(execute=True):
            response = self.client.delete(
                reverse('attendance-location-settings-delete-location-settings', kwargs={'pk': override.pk}),
            )
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.data)
        self.assertFalse(LocationAttendanceSettings.objects.exists())
        self.assertEqual(self.queued_employees(), {self.site_worker.pk})
