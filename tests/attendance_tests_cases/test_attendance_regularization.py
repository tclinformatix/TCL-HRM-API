"""
The attendance-regularization endpoints, employee side and reviewer side.

Both of the files this replaces were written in May 2025 against
``/attendance-regularization-requests/`` with ``request-regularization``,
``approve-regularization``, ``pending-requests`` and ``request-history`` actions.
That viewset was replaced in August 2026 (commit 7a822c0b, "feat: attendance
completed without test") by two viewsets modelling a different workflow, and the
route prefix stopped resolving - which is why all forty of their tests 404'd or
errored in ``setUp``. ``test_attendance_regularization_viewset.py`` covered the same
dead endpoints with the same scenarios and is folded in here rather than resurrected
twice; its ``Designation(department=...)`` fixture also named a field that model has
never had.

The workflow now has two halves, one class each:

* **Employee** (``my-regularization-request``) - ``create`` a *draft*, ``update`` or
  ``delete`` it while it is still a draft, then ``submit`` it, which moves it to
  *pending* and registers the approval chain with the ERP.
* **Reviewer** (``employee-regularization``) - list the requests this user is a
  signatory for, and ``update`` a *pending* one with the approved times.

Two consequences for these tests, both load-bearing:

1. Every "who am I" lookup on both sides is ``request.user.username`` matched against
   ``EmployeeBasicInformation.employee_id``. The test user is therefore named after
   the employee, not "admin" - with any other username these endpoints raise
   "Current user does not have employee instance" before reaching their own logic.
2. Submitting and reviewing call out to the ERP signatory service over HTTP.
   ``ERPSignatoryClient`` is patched so the tests exercise HRM's behaviour rather
   than the network. The detail serializer already swallows ERP errors into ``None``,
   so its two signatory fields need no help.
"""

import datetime as dt
from decimal import Decimal
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone
from rest_framework import status
from rest_framework.test import APIClient

from attendance.models import (
    AttendanceRecord,
    AttendanceRegularizationRequest,
    AttendanceSettings,
    AttendanceStatus,
    WorkShift,
)
from business_company.models import Company, CompanyDepartment, CompanyLocation
from employee.models import EmployeeBasicInformation, EmployeeWorkSchedule

# Patch where the name is *used*, not where it is defined: both utils bind
# `ERPSignatoryClient` at import time, so patching `signatory_bridge.client` leaves
# them holding the real class and the tests talk to the live ERP.
MY_SIGNATORY_CLIENT = (
    'attendance.utils.utils_regularization.my_regularization.ERPSignatoryClient'
)
HR_SIGNATORY_CLIENT = (
    'attendance.utils.utils_regularization.utils_employee_regularization.ERPSignatoryClient'
)


class RegularizationTestBase(TestCase):
    """Fixtures shared by both halves of the workflow."""

    DAY = dt.date(2026, 7, 6)  # a Monday

    def setUp(self):
        self.company = Company.objects.create(
            name='Regularization Co', employee_id_prefix='RC', status='ACTIVE',
        )
        self.location = CompanyLocation.objects.create(
            company=self.company, name='Main Office',
        )
        self.department = CompanyDepartment.objects.create(
            company=self.company, location=self.location, name='IT Department',
        )
        # The list and detail serializers read `time_zone` off this row without a
        # None-check, so a company with no settings breaks serialization outright.
        AttendanceSettings.objects.create(
            company=self.company,
            tracking_methods=['biometric'],
            working_days=['sunday', 'monday', 'tuesday', 'wednesday', 'thursday'],
            standard_work_hours=Decimal('8.00'),
            time_zone='Asia/Dhaka',
        )

        self.shift = WorkShift.objects.create(
            name='Day', start_time=dt.time(9, 0), end_time=dt.time(17, 0),
            break_duration_minutes=60, grace_period_minutes=15,
        )
        self.shift.company.add(self.company)
        self.shift.location.add(self.location)
        self.shift.department.add(self.department)

        self.employee = EmployeeBasicInformation.objects.create(
            employee_id='RC001',
            employee_first_name='John', employee_last_name='Doe',
            employee_company=self.company,
            employee_working_location=self.location,
            employee_department=self.department,
            employee_status='Active',
            employee_joining_date=self.DAY - dt.timedelta(days=365),
        )
        EmployeeWorkSchedule.objects.create(
            employee=self.employee, workshift=self.shift,
            effective_from=self.DAY - dt.timedelta(days=30), is_current=True,
        )

        self.record = self.attendance_record()

        # The username *is* the employee id: that is the join both viewsets use to
        # decide whose requests these are.
        self.user = get_user_model().objects.create_superuser(
            self.employee.employee_id, 'employee@example.com', 'pw',
        )
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)

    def attendance_record(self, employee=None, day=None, **kwargs):
        return AttendanceRecord.objects.create(
            employee=employee or self.employee,
            date=day or self.DAY,
            check_in_time=kwargs.pop('check_in_time', self.at(9, 30)),
            check_out_time=kwargs.pop('check_out_time', self.at(17, 30)),
            status=kwargs.pop('status', AttendanceStatus.PRESENT),
            check_in_method='biometric', check_out_method='biometric',
            check_in_location='Office', check_out_location='Office',
            workhours=Decimal('7.00'), overtime_hours=Decimal('0.00'),
            **kwargs,
        )

    def at(self, hour, minute=0, day=None):
        return timezone.make_aware(
            dt.datetime.combine(day or self.DAY, dt.time(hour, minute)),
            timezone.get_current_timezone(),
        )

    def iso(self, hour, minute=0, day=None):
        """A naive local timestamp string, the shape the endpoints parse."""
        return dt.datetime.combine(
            day or self.DAY, dt.time(hour, minute),
        ).strftime('%Y-%m-%d %H:%M:%S')

    def draft(self, record=None, **kwargs):
        """A draft request straight in the database, skipping the create endpoint."""
        return AttendanceRegularizationRequest.objects.create(
            attendance_record=record or self.record,
            employee=(record or self.record).employee,
            date=(record or self.record).date,
            current_check_in_time=(record or self.record).check_in_time,
            current_check_out_time=(record or self.record).check_out_time,
            current_status=(record or self.record).status,
            requested_check_in_time=kwargs.pop('requested_check_in_time', self.at(9, 0)),
            requested_check_out_time=kwargs.pop('requested_check_out_time', self.at(18, 0)),
            reason=kwargs.pop('reason', 'Traffic delay'),
            reviewer_comments='',
            status=kwargs.pop('status', 'draft'),
            **kwargs,
        )


class RegularizationReRequestTest(RegularizationTestBase):
    """A rejected day can be requested again (R7): the record may hold several requests."""

    def test_a_record_can_hold_a_new_request_after_a_rejection(self):
        self.draft(status='rejected')
        again = self.draft(status='draft')
        self.assertEqual(self.record.attendance_regularization_request.count(), 2)
        self.assertEqual(
            self.record.attendance_regularization_request.exclude(status='rejected').get(), again
        )


class MyRegularizationRequestTest(RegularizationTestBase):
    """The employee's own draft -> submit path."""

    def create_url(self):
        return reverse('my-regularization-request-create')

    def update_url(self, pk):
        return reverse('my-regularization-request-update', kwargs={'pk': pk})

    def delete_url(self, pk):
        return reverse('my-regularization-request-delete', kwargs={'pk': pk})

    def submit_url(self, pk):
        return reverse('my-regularization-request-submit', kwargs={'pk': pk})

    def body(self, **overrides):
        payload = {
            'attendance_record_id': self.record.id,
            'date': self.DAY.strftime('%Y-%m-%d'),
            'requested_check_in_time': self.iso(9, 0),
            'requested_check_out_time': self.iso(18, 0),
            'reason': 'Traffic delay',
        }
        payload.update(overrides)
        return payload

    # -- create ------------------------------------------------------------

    def test_a_request_is_created_as_a_draft(self):
        """
        Creation does not put the request in front of a reviewer - `submit` does.
        The old suite asserted 'pending' here, from the workflow that no longer
        exists.
        """
        response = self.client.post(self.create_url(), self.body(), format='json')

        self.assertEqual(response.status_code, status.HTTP_201_CREATED, response.data)

        created = AttendanceRegularizationRequest.objects.get()
        self.assertEqual(created.status, 'draft')
        self.assertEqual(created.employee, self.employee)
        self.assertEqual(created.attendance_record, self.record)
        self.assertTrue(response.data['can_submit'])
        self.assertTrue(response.data['can_edit'])

    def test_creation_snapshots_the_record_as_it_stands(self):
        """
        The `current_*` fields are what a rejection restores, so they have to be
        captured at creation rather than read back off a record an approval may
        already have changed.
        """
        self.client.post(self.create_url(), self.body(), format='json')

        created = AttendanceRegularizationRequest.objects.get()
        self.assertEqual(created.current_check_in_time, self.record.check_in_time)
        self.assertEqual(created.current_check_out_time, self.record.check_out_time)
        self.assertEqual(created.current_status, self.record.status)

    def test_a_request_with_no_requested_change_is_refused(self):
        response = self.client.post(
            self.create_url(),
            {'attendance_record_id': self.record.id,
             'date': self.DAY.strftime('%Y-%m-%d'), 'reason': 'No change'},
            format='json',
        )

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertFalse(AttendanceRegularizationRequest.objects.exists())

    def test_the_attendance_record_is_required(self):
        response = self.client.post(
            self.create_url(), self.body(attendance_record_id=None), format='json',
        )

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    def test_an_unparseable_timestamp_is_refused(self):
        response = self.client.post(
            self.create_url(),
            self.body(requested_check_in_time='not-a-datetime'),
            format='json',
        )

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    def test_check_out_before_check_in_is_refused(self):
        response = self.client.post(
            self.create_url(),
            self.body(requested_check_in_time=self.iso(18, 0),
                      requested_check_out_time=self.iso(9, 0)),
            format='json',
        )

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertFalse(AttendanceRegularizationRequest.objects.exists())

    def test_the_date_must_match_the_requested_check_in(self):
        other_day = self.DAY + dt.timedelta(days=1)

        response = self.client.post(
            self.create_url(),
            self.body(requested_check_in_time=self.iso(9, 0, day=other_day)),
            format='json',
        )

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    def test_a_record_can_only_be_regularized_once(self):
        self.draft()

        response = self.client.post(self.create_url(), self.body(), format='json')

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(AttendanceRegularizationRequest.objects.count(), 1)

    def test_an_already_regularized_record_is_refused(self):
        self.record.is_regularized = True
        self.record.save(update_fields=['is_regularized'])

        response = self.client.post(self.create_url(), self.body(), format='json')

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    def test_a_locked_record_is_refused(self):
        """Locking a period is what stops it being edited after the fact."""
        self.record.is_locked = True
        self.record.save(update_fields=['is_locked'])

        response = self.client.post(self.create_url(), self.body(), format='json')

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    def test_a_request_for_someone_elses_record_is_refused(self):
        """
        The endpoint takes the employee from the session, never from the body, so a
        record belonging to somebody else simply is not found.
        """
        colleague = EmployeeBasicInformation.objects.create(
            employee_id='RC002',
            employee_first_name='Jane', employee_last_name='Roe',
            employee_company=self.company,
            employee_working_location=self.location,
            employee_department=self.department,
            employee_status='Active',
            employee_joining_date=self.DAY - dt.timedelta(days=365),
        )
        their_record = self.attendance_record(employee=colleague)

        response = self.client.post(
            self.create_url(), self.body(attendance_record_id=their_record.id),
            format='json',
        )

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    def test_an_unknown_attendance_status_is_refused(self):
        response = self.client.post(
            self.create_url(), self.body(requested_status='teleported'), format='json',
        )

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    def test_requesting_leave_without_naming_the_leave_type_is_refused(self):
        response = self.client.post(
            self.create_url(),
            self.body(requested_status=AttendanceStatus.ON_LEAVE),
            format='json',
        )

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    # -- update ------------------------------------------------------------

    def test_a_draft_is_updated(self):
        request = self.draft()

        response = self.client.patch(
            self.update_url(request.pk),
            {'requested_check_in_time': self.iso(8, 45), 'reason': 'Bus broke down'},
            format='json',
        )

        self.assertEqual(response.status_code, status.HTTP_200_OK, response.data)

        request.refresh_from_db()
        self.assertEqual(request.requested_check_in_time, self.at(8, 45))
        self.assertEqual(request.reason, 'Bus broke down')

    def test_an_update_that_changes_nothing_is_refused(self):
        request = self.draft()

        response = self.client.patch(self.update_url(request.pk), {}, format='json')

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    def test_only_a_draft_can_be_updated(self):
        """Once submitted the request is in front of a reviewer and is frozen."""
        request = self.draft(status='pending')

        response = self.client.patch(
            self.update_url(request.pk), {'reason': 'Changed my mind'}, format='json',
        )

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

        request.refresh_from_db()
        self.assertEqual(request.reason, 'Traffic delay')

    def test_an_update_moving_a_time_off_the_request_date_is_refused(self):
        request = self.draft()
        other_day = self.DAY + dt.timedelta(days=1)

        response = self.client.patch(
            self.update_url(request.pk),
            {'requested_check_in_time': self.iso(9, 0, day=other_day)},
            format='json',
        )

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    def test_an_update_inverting_the_times_is_refused(self):
        request = self.draft()

        response = self.client.patch(
            self.update_url(request.pk),
            {'requested_check_in_time': self.iso(19, 0)},
            format='json',
        )

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

        request.refresh_from_db()
        self.assertEqual(request.requested_check_in_time, self.at(9, 0))

    def test_updating_a_request_that_does_not_exist_is_rejected(self):
        response = self.client.patch(
            self.update_url(999999), {'reason': 'Nothing here'}, format='json',
        )

        self.assertIn(
            response.status_code,
            (status.HTTP_400_BAD_REQUEST, status.HTTP_404_NOT_FOUND),
        )

    # -- delete ------------------------------------------------------------

    def test_a_draft_is_deleted(self):
        request = self.draft()

        response = self.client.delete(self.delete_url(request.pk))

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertFalse(AttendanceRegularizationRequest.objects.exists())

    def test_a_submitted_request_cannot_be_deleted(self):
        request = self.draft(status='pending')

        response = self.client.delete(self.delete_url(request.pk))

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertTrue(
            AttendanceRegularizationRequest.objects.filter(pk=request.pk).exists()
        )

    def test_deleting_a_request_that_does_not_exist_is_a_404(self):
        response = self.client.delete(self.delete_url(999999))

        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)

    # -- submit ------------------------------------------------------------

    @patch(MY_SIGNATORY_CLIENT)
    def test_submitting_moves_the_draft_to_pending_and_registers_approvers(self, client):
        client.return_value.get_signatory_details.return_value = None
        client.return_value.get_signatory_history.return_value = None
        request = self.draft()

        response = self.client.patch(self.submit_url(request.pk))

        self.assertEqual(response.status_code, status.HTTP_200_OK, response.data)

        request.refresh_from_db()
        self.assertEqual(request.status, 'pending')

        client.return_value.create_approvals.assert_called_once()
        kwargs = client.return_value.create_approvals.call_args.kwargs
        self.assertIs(kwargs['replace_stale'], True)
        self.assertEqual(kwargs['task_type'], 'attendance_regularization_request')
        self.assertEqual(kwargs['hrm_object_id'], request.pk)
        self.assertEqual(kwargs['company_id'], self.company.id)
        self.assertEqual(kwargs['submitter_employee_id'], self.employee.employee_id)

    @patch(MY_SIGNATORY_CLIENT)
    def test_a_request_cannot_be_submitted_twice(self, client):
        request = self.draft(status='pending')

        response = self.client.patch(self.submit_url(request.pk))

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        client.return_value.create_approvals.assert_not_called()


class EmployeeRegularizationReviewTest(RegularizationTestBase):
    """The reviewer's side: see what is waiting, and rule on it."""

    def fetch_all_url(self):
        return reverse('employee-regularization-fetch-all')

    def details_url(self, pk):
        return reverse('employee-regularization-details', kwargs={'pk': pk})

    def review_url(self, pk):
        return reverse('employee-regularization-update', kwargs={'pk': pk})

    def allow(self, client, can_action=True, task_ids=None):
        """Point the mocked ERP at a decision."""
        client.return_value.can_employee_action.return_value = {
            'can_action': can_action,
            'message': '' if can_action else 'Not your turn.',
        }
        client.return_value.get_employee_task_ids.return_value = task_ids or []
        client.return_value.get_signatory_details.return_value = None
        client.return_value.get_signatory_history.return_value = None

    # -- listing -----------------------------------------------------------

    @patch(HR_SIGNATORY_CLIENT)
    def test_the_list_shows_every_submitted_request_in_the_users_scope(self, client):
        """
        The list is scoped by company and location, not by the ERP's task ids
        (that filter was removed in ce055dd7): every submitted request shows.
        """
        first = self.draft(status='pending')
        other_record = self.attendance_record(day=self.DAY + dt.timedelta(days=1))
        second = self.draft(record=other_record, status='pending')

        self.allow(client)

        response = self.client.get(self.fetch_all_url(), {'company_id': self.company.id})

        self.assertEqual(response.status_code, status.HTTP_200_OK, response.data)
        self.assertEqual(
            {row['id'] for row in response.data['results']}, {first.pk, second.pk}
        )

    @patch(HR_SIGNATORY_CLIENT)
    def test_drafts_never_reach_a_reviewer(self, client):
        draft = self.draft()
        self.allow(client, task_ids=[str(draft.pk)])

        response = self.client.get(self.fetch_all_url(), {'company_id': self.company.id})

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data['results'], [])

    @patch(HR_SIGNATORY_CLIENT)
    def test_the_list_is_filtered_by_status(self, client):
        pending = self.draft(status='pending')
        other_record = self.attendance_record(day=self.DAY + dt.timedelta(days=1))
        approved = self.draft(record=other_record, status='approved')
        self.allow(client, task_ids=[str(pending.pk), str(approved.pk)])

        response = self.client.get(
            self.fetch_all_url(), {'company_id': self.company.id, 'status': 'approved'},
        )

        self.assertEqual([row['id'] for row in response.data['results']], [approved.pk])

    @patch(HR_SIGNATORY_CLIENT)
    def test_the_list_requires_a_company(self, client):
        self.allow(client)

        response = self.client.get(self.fetch_all_url())

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    @patch(HR_SIGNATORY_CLIENT)
    def test_one_request_is_retrieved(self, client):
        request = self.draft(status='pending')
        self.allow(client)

        response = self.client.get(self.details_url(request.pk))

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data['id'], request.pk)
        self.assertEqual(
            response.data['employee_details']['employee_id'], self.employee.employee_id,
        )

    @patch(HR_SIGNATORY_CLIENT)
    def test_retrieving_a_request_that_does_not_exist_is_a_404(self, client):
        self.allow(client)

        response = self.client.get(self.details_url(999999))

        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)

    # -- review ------------------------------------------------------------

    @patch(HR_SIGNATORY_CLIENT)
    def test_a_review_records_the_approved_times_and_the_reviewer(self, client):
        request = self.draft(status='pending')
        self.allow(client)

        response = self.client.patch(
            self.review_url(request.pk),
            {'reviewer_comments': 'Confirmed with the gate log',
             'approved_check_in_time': self.iso(9, 0),
             'approved_check_out_time': self.iso(18, 0)},
            format='json',
        )

        self.assertEqual(response.status_code, status.HTTP_200_OK, response.data)

        request.refresh_from_db()
        self.assertEqual(request.approved_check_in_time, self.at(9, 0))
        self.assertEqual(request.approved_check_out_time, self.at(18, 0))
        self.assertEqual(request.reviewer_comments, 'Confirmed with the gate log')
        self.assertEqual(request.reviewed_by, self.user)

    @patch(HR_SIGNATORY_CLIENT)
    def test_a_review_that_names_no_times_falls_back_to_what_was_requested(self, client):
        request = self.draft(status='pending')
        self.allow(client)

        response = self.client.patch(
            self.review_url(request.pk), {'reviewer_comments': 'Fine'}, format='json',
        )

        self.assertEqual(response.status_code, status.HTTP_200_OK, response.data)

        request.refresh_from_db()
        self.assertEqual(request.approved_check_in_time, request.requested_check_in_time)
        self.assertEqual(request.approved_check_out_time, request.requested_check_out_time)

    @patch(HR_SIGNATORY_CLIENT)
    def test_a_reviewer_out_of_turn_is_refused(self, client):
        """
        Approval order is the ERP's to enforce; HRM asks and obeys. Without this the
        second signatory could rule before the first.
        """
        request = self.draft(status='pending')
        self.allow(client, can_action=False)

        response = self.client.patch(
            self.review_url(request.pk), {'reviewer_comments': 'Approved'}, format='json',
        )

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

        request.refresh_from_db()
        self.assertEqual(request.reviewer_comments, '')

    @patch(HR_SIGNATORY_CLIENT)
    def test_only_a_pending_request_can_be_reviewed(self, client):
        request = self.draft(status='draft')
        self.allow(client)

        response = self.client.patch(
            self.review_url(request.pk), {'reviewer_comments': 'Approved'}, format='json',
        )

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    @patch(HR_SIGNATORY_CLIENT)
    def test_a_locked_record_cannot_be_reviewed(self, client):
        self.record.is_locked = True
        self.record.save(update_fields=['is_locked'])
        request = self.draft(status='pending')
        self.allow(client)

        response = self.client.patch(
            self.review_url(request.pk), {'reviewer_comments': 'Approved'}, format='json',
        )

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    @patch(HR_SIGNATORY_CLIENT)
    def test_an_approved_time_outside_the_request_date_is_refused(self, client):
        request = self.draft(status='pending')
        self.allow(client)
        other_day = self.DAY + dt.timedelta(days=1)

        response = self.client.patch(
            self.review_url(request.pk),
            {'approved_check_in_time': self.iso(9, 0, day=other_day)},
            format='json',
        )

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    @patch(HR_SIGNATORY_CLIENT)
    def test_approved_check_out_before_check_in_is_refused(self, client):
        request = self.draft(status='pending')
        self.allow(client)

        response = self.client.patch(
            self.review_url(request.pk),
            {'approved_check_in_time': self.iso(18, 0),
             'approved_check_out_time': self.iso(9, 0)},
            format='json',
        )

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    @patch(HR_SIGNATORY_CLIENT)
    def test_an_unknown_approved_status_is_refused(self, client):
        request = self.draft(status='pending')
        self.allow(client)

        response = self.client.patch(
            self.review_url(request.pk), {'approved_status': 'teleported'}, format='json',
        )

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    @patch(HR_SIGNATORY_CLIENT)
    def test_reviewing_a_request_that_does_not_exist_is_a_404(self, client):
        self.allow(client)

        response = self.client.patch(
            self.review_url(999999), {'reviewer_comments': 'Approved'}, format='json',
        )

        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)
