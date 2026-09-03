"""
The attendance-settings endpoints.

These tests were red from May 2025 until this rewrite, and not because the product
was broken: they described an API that no longer exists. Every one of the eight
errored in ``setUp`` on ``reverse('attendance-settings-get-attendance-settings')``,
a name DRF never generated - it builds action route names from the *method* name
(``fetch_attendance_setting``), not from ``url_path``. Behind that they also expected
a router ``-detail`` route on a viewset that defines no ``retrieve``, ``update-by-company``
and ``delete-by-company`` routes that were replaced by ``{pk}/update`` and
``{pk}/delete``, a ``grace_period_minutes`` field that lives on ``WorkShift`` and never
on ``AttendanceSettings``, and an unauthenticated client against
``permission_classes = [IsAuthenticated]``.

A test that cannot reach the endpoint is not protecting it, so the URLs here are
resolved through ``reverse()`` against the real router: if a route is renamed again,
these fail loudly at the name rather than silently 404ing into an assertion about a
status code.
"""

from decimal import Decimal

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse
from rest_framework import status
from rest_framework.test import APIClient

from attendance.models import AttendanceSettings
from business_company.models import Company, CompanyGroup, Industry


class AttendanceSettingsViewSetTests(TestCase):

    def setUp(self):
        self.company_group = CompanyGroup.objects.create(
            name="Test Group", description="A test company group",
        )
        self.industry = Industry.objects.create(
            name="IT Services", description="Information Technology Services",
        )

        self.company = Company.objects.create(
            name="Test Company",
            legal_name="Test Company Ltd.",
            short_name="TC",
            employee_id_prefix="TCL",
            company_type="LLC",
            company_group=self.company_group,
            email="info@testcompany.com",
            status="ACTIVE",
        )
        self.company.industries.add(self.industry)

        # A second company, so "create" has somewhere to create *to* - the model's
        # company field is a OneToOne, so the first company is already spoken for.
        self.company2 = Company.objects.create(
            name="Second Company",
            legal_name="Second Company Inc.",
            short_name="SC",
            employee_id_prefix="SCL",
            company_type="INC",
            email="info@secondcompany.com",
            status="ACTIVE",
        )

        self.attendance_settings = AttendanceSettings.objects.create(
            company=self.company,
            tracking_methods=['biometric', 'mobile'],
            working_days=['monday', 'tuesday', 'wednesday', 'thursday', 'friday'],
            standard_work_hours=Decimal('8.00'),
            overtime_enabled=True,
            geolocation_required=False,
        )

        # Superuser: `require_permission` short-circuits for one, and
        # `PrivateUserData` hands it every company, so these tests exercise the
        # endpoint's own logic rather than the permission matrix.
        self.user = get_user_model().objects.create_superuser(
            'settings_admin', 'admin@example.com', 'pw',
        )
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)

        self.list_url = reverse('attendance-settings-fetch-attendance-setting')
        self.create_url = reverse('attendance-settings-create-attendance-settings')
        self.update_url = reverse(
            'attendance-settings-update-attendance-settings',
            kwargs={'pk': self.attendance_settings.id},
        )
        self.delete_url = reverse(
            'attendance-settings-delete-attendance-settings',
            kwargs={'pk': self.attendance_settings.id},
        )

    def full_payload(self, company, **overrides):
        """
        A complete settings body.

        ``update_attendance_settings`` builds its serializer without ``partial=True``
        despite the route being a PATCH, so a partial body fails validation on the
        fields it leaves out. Tests send everything.
        """
        payload = {
            'company': company.id,
            'tracking_methods': ['card', 'mobile'],
            'working_days': ['monday', 'tuesday', 'wednesday'],
            'standard_work_hours': '7.50',
            'overtime_enabled': False,
            'geolocation_required': True,
        }
        payload.update(overrides)
        return payload

    # -- read --------------------------------------------------------------

    def test_settings_are_fetched_for_one_company(self):
        response = self.client.get(self.list_url, {'company_id': self.company.id})

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data['standard_work_hours'], '8.00')
        self.assertEqual(response.data['company'], self.company.id)

    def test_fetching_without_a_company_is_rejected(self):
        response = self.client.get(self.list_url)

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    def test_a_company_with_no_settings_says_so_rather_than_returning_nothing(self):
        response = self.client.get(self.list_url, {'company_id': self.company2.id})

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    def test_working_days_come_back_as_labels_in_week_order(self):
        """
        The serializer's `to_representation` maps stored keys to display names and
        orders them Saturday-first, so the response is not symmetric with the input
        it accepts. Anything round-tripping this payload has to convert back.
        """
        response = self.client.get(self.list_url, {'company_id': self.company.id})

        self.assertEqual(
            response.data['working_days'],
            ['Monday', 'Tuesday', 'Wednesday', 'Thursday', 'Friday'],
        )

    def test_unauthenticated_access_is_refused(self):
        response = APIClient().get(self.list_url, {'company_id': self.company.id})

        self.assertEqual(response.status_code, status.HTTP_401_UNAUTHORIZED)

    # -- create ------------------------------------------------------------

    def test_settings_are_created_for_a_company_that_has_none(self):
        response = self.client.post(
            self.create_url, self.full_payload(self.company2), format='json',
        )

        self.assertEqual(response.status_code, status.HTTP_201_CREATED, response.data)
        self.assertEqual(response.data['standard_work_hours'], '7.50')
        self.assertEqual(AttendanceSettings.objects.count(), 2)

        created = AttendanceSettings.objects.get(company=self.company2)
        self.assertEqual(created.standard_work_hours, Decimal('7.50'))
        self.assertEqual(self.company2.attendance_settings, created)

    def test_a_company_cannot_have_two_sets_of_settings(self):
        response = self.client.post(
            self.create_url, self.full_payload(self.company), format='json',
        )

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn('already exists', str(response.data).lower())
        self.assertEqual(AttendanceSettings.objects.count(), 1)

    def test_standard_work_hours_outside_a_working_day_are_refused(self):
        response = self.client.post(
            self.create_url,
            self.full_payload(self.company2, standard_work_hours='25.00'),
            format='json',
        )

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(AttendanceSettings.objects.count(), 1)

    def test_settings_with_no_working_day_are_refused(self):
        response = self.client.post(
            self.create_url,
            self.full_payload(self.company2, working_days=[]),
            format='json',
        )

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(AttendanceSettings.objects.count(), 1)

    # -- update ------------------------------------------------------------

    def test_settings_are_updated_in_place(self):
        response = self.client.patch(
            self.update_url,
            self.full_payload(
                self.company,
                standard_work_hours='9.00',
                working_days=['monday', 'tuesday', 'wednesday', 'thursday'],
            ),
            format='json',
        )

        self.assertEqual(response.status_code, status.HTTP_200_OK, response.data)

        self.attendance_settings.refresh_from_db()
        self.assertEqual(self.attendance_settings.standard_work_hours, Decimal('9.00'))
        self.assertCountEqual(
            self.attendance_settings.working_days,
            ['monday', 'tuesday', 'wednesday', 'thursday'],
        )
        self.assertEqual(self.attendance_settings.company, self.company)

    def test_updating_settings_that_do_not_exist_is_a_404(self):
        url = reverse(
            'attendance-settings-update-attendance-settings', kwargs={'pk': 999999},
        )

        response = self.client.patch(
            url, self.full_payload(self.company), format='json',
        )

        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)

    # -- delete ------------------------------------------------------------

    def test_deleting_settings_leaves_the_company_standing(self):
        response = self.client.delete(self.delete_url)

        # 200 with a body, not 204 - the endpoint reports what it did.
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(AttendanceSettings.objects.count(), 0)
        self.assertTrue(
            Company.objects.filter(id=self.company.id).exists(),
            "Deleting attendance settings must not cascade into the company",
        )

    def test_deleting_settings_that_do_not_exist_is_a_404(self):
        url = reverse(
            'attendance-settings-delete-attendance-settings', kwargs={'pk': 999999},
        )

        response = self.client.delete(url)

        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)
