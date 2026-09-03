"""
The workshift endpoints.

Red since May 2025, and again not because the product was broken. The old file used
an unauthenticated client against ``permission_classes = [IsAuthenticated]`` (hence
the 401s), hard-coded URLs that had since been shortened - ``create-workshift`` ->
``create``, ``{pk}/detail`` -> ``{pk}/details``, ``{pk}/update-workshift`` ->
``{pk}/update`` - and tested two endpoints, ``update-time-settings`` and
``grace-period``, that this viewset has never had.

Two of its expectations were wrong on their own terms and are not resurrected:

* *"End time must be after start time."* A night shift starting 16:00 and ending
  00:00 is the normal case, and the model has ``is_night_shift`` precisely for it.
  The rule would have rejected valid data; there is a test below asserting the
  opposite.
* ``test_create_workshift`` printed the response, returned early on any 400, and
  then asserted only that a row it had created itself with the ORM existed. It could
  not fail while the endpoint was broken, which is the one thing it was for.

URLs go through ``reverse()`` so a future rename fails at the name instead of
quietly 404ing into a status-code assertion.
"""

from datetime import time

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse
from rest_framework import status
from rest_framework.test import APIClient

from attendance.models import WorkShift
from business_company.models import Company, CompanyDepartment, CompanyLocation


class WorkShiftViewSetTests(TestCase):

    def setUp(self):
        self.company = Company.objects.create(
            name="Test Company", email="info@testcompany.com", status="ACTIVE",
        )
        self.location = CompanyLocation.objects.create(
            company=self.company, name="Main Office",
        )
        self.department = CompanyDepartment.objects.create(
            company=self.company, location=self.location, name="IT Department",
        )

        self.workshift = WorkShift.objects.create(
            name="Morning Shift",
            start_time=time(8, 0),
            end_time=time(16, 0),
            break_duration_minutes=30,
            flexible_hours=False,
            grace_period_minutes=15,
            is_night_shift=False,
        )
        self.workshift.company.add(self.company)
        self.workshift.department.add(self.department)
        self.workshift.location.add(self.location)

        # Superuser: `require_permission` short-circuits for one and
        # `PrivateUserData` grants it every company, so these tests exercise the
        # endpoints rather than the permission matrix.
        self.user = get_user_model().objects.create_superuser(
            'shift_admin', 'admin@example.com', 'pw',
        )
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)

        self.list_url = reverse('workshifts-list-workshifts')
        self.create_url = reverse('workshifts-create-workshift')
        self.detail_url = reverse('workshifts-details', kwargs={'pk': self.workshift.id})
        self.update_url = reverse(
            'workshifts-update-workshift', kwargs={'pk': self.workshift.id},
        )
        self.delete_url = reverse(
            'workshifts-delete-workshift', kwargs={'pk': self.workshift.id},
        )

    def payload(self, **overrides):
        """
        A complete workshift body.

        ``update`` builds its serializer without ``partial=True`` even though the
        route is a PATCH, so a partial body fails on the fields it omits. The M2M
        fields are lists of ids: ``can_action_bulk`` iterates whatever ``company``
        holds before the serializer ever sees it.
        """
        body = {
            'company': [self.company.id],
            'department': [self.department.id],
            'location': [self.location.id],
            'name': 'Evening Shift',
            'start_time': '16:00:00',
            'end_time': '23:00:00',
            'break_duration_minutes': 45,
            'flexible_hours': True,
            'grace_period_minutes': 10,
            'is_night_shift': True,
        }
        body.update(overrides)
        return body

    # -- read --------------------------------------------------------------

    def test_workshifts_are_listed(self):
        response = self.client.get(self.list_url)

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(len(response.data), 1)
        self.assertEqual(response.data[0]['name'], 'Morning Shift')

    def test_workshifts_are_filtered_by_company_and_shift_type(self):
        response = self.client.get(
            self.list_url, {'company': self.company.id, 'is_night_shift': 'false'},
        )

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(len(response.data), 1)

        night_only = self.client.get(
            self.list_url, {'company': self.company.id, 'is_night_shift': 'true'},
        )

        self.assertEqual(night_only.data, [])

    def test_a_single_workshift_is_retrieved(self):
        response = self.client.get(self.detail_url)

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data['name'], 'Morning Shift')
        self.assertEqual(response.data['break_duration_minutes'], 30)
        self.assertEqual(response.data['grace_period_minutes'], 15)

    def test_retrieving_a_workshift_that_does_not_exist_is_a_404(self):
        url = reverse('workshifts-details', kwargs={'pk': 999999})

        response = self.client.get(url)

        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)

    def test_unauthenticated_access_is_refused(self):
        response = APIClient().get(self.list_url)

        self.assertEqual(response.status_code, status.HTTP_401_UNAUTHORIZED)

    # -- create ------------------------------------------------------------

    def test_a_workshift_is_created_with_its_relationships(self):
        response = self.client.post(self.create_url, self.payload(), format='json')

        self.assertEqual(response.status_code, status.HTTP_201_CREATED, response.data)
        self.assertEqual(response.data['name'], 'Evening Shift')
        self.assertEqual(response.data['break_duration_minutes'], 45)
        self.assertEqual(WorkShift.objects.count(), 2)

        created = WorkShift.objects.get(name='Evening Shift')
        self.assertEqual(list(created.company.all()), [self.company])
        self.assertEqual(list(created.department.all()), [self.department])
        self.assertEqual(list(created.location.all()), [self.location])

    def test_a_shift_crossing_midnight_is_accepted(self):
        """
        The removed `update-time-settings` test demanded end > start. A night shift
        ending at midnight is exactly what `is_night_shift` exists to express, so
        that rule would reject correct data. This pins the opposite.
        """
        response = self.client.post(
            self.create_url,
            self.payload(name='Night Shift', start_time='22:00:00',
                         end_time='06:00:00', is_night_shift=True),
            format='json',
        )

        self.assertEqual(response.status_code, status.HTTP_201_CREATED, response.data)

        created = WorkShift.objects.get(name='Night Shift')
        self.assertEqual(created.start_time, time(22, 0))
        self.assertEqual(created.end_time, time(6, 0))

    def test_a_grace_period_beyond_the_models_ceiling_is_refused(self):
        """`grace_period_minutes` carries MinValue(0)/MaxValue(120) on the model."""
        response = self.client.post(
            self.create_url, self.payload(grace_period_minutes=200), format='json',
        )

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(WorkShift.objects.count(), 1)

    def test_a_negative_grace_period_is_refused(self):
        response = self.client.post(
            self.create_url, self.payload(grace_period_minutes=-5), format='json',
        )

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(WorkShift.objects.count(), 1)

    def test_a_negative_break_is_refused(self):
        response = self.client.post(
            self.create_url, self.payload(break_duration_minutes=-1), format='json',
        )

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(WorkShift.objects.count(), 1)

    # -- update ------------------------------------------------------------

    def test_a_workshift_is_updated(self):
        response = self.client.patch(
            self.update_url,
            self.payload(name='Updated Morning Shift', break_duration_minutes=45),
            format='json',
        )

        self.assertEqual(response.status_code, status.HTTP_200_OK, response.data)
        self.assertEqual(response.data['name'], 'Updated Morning Shift')

        self.workshift.refresh_from_db()
        self.assertEqual(self.workshift.name, 'Updated Morning Shift')
        self.assertEqual(self.workshift.break_duration_minutes, 45)

    def test_updating_time_settings_through_the_update_route(self):
        """
        What the deleted `update-time-settings` endpoint was for. The times and the
        grace period are ordinary fields on the one update route now.
        """
        response = self.client.patch(
            self.update_url,
            self.payload(
                name='Morning Shift', start_time='09:00:00', end_time='17:00:00',
                break_duration_minutes=60, grace_period_minutes=20,
                is_night_shift=False,
            ),
            format='json',
        )

        self.assertEqual(response.status_code, status.HTTP_200_OK, response.data)

        self.workshift.refresh_from_db()
        self.assertEqual(self.workshift.start_time, time(9, 0))
        self.assertEqual(self.workshift.end_time, time(17, 0))
        self.assertEqual(self.workshift.break_duration_minutes, 60)
        self.assertEqual(self.workshift.grace_period_minutes, 20)

    def test_an_update_cannot_push_the_grace_period_past_the_ceiling(self):
        response = self.client.patch(
            self.update_url, self.payload(grace_period_minutes=200), format='json',
        )

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

        self.workshift.refresh_from_db()
        self.assertEqual(self.workshift.grace_period_minutes, 15)

    def test_updating_a_workshift_that_does_not_exist_is_a_404(self):
        url = reverse('workshifts-update-workshift', kwargs={'pk': 999999})

        response = self.client.patch(url, self.payload(), format='json')

        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)

    # -- delete ------------------------------------------------------------

    def test_a_workshift_is_deleted(self):
        response = self.client.delete(self.delete_url)

        # 200 with a body, not 204 - the endpoint reports what it did.
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(WorkShift.objects.count(), 0)

    def test_deleting_a_workshift_that_does_not_exist_is_a_404(self):
        url = reverse('workshifts-delete-workshift', kwargs={'pk': 999999})

        response = self.client.delete(url)

        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)
