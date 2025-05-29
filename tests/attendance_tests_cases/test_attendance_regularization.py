# test_attendance_regularization.py
from django.test import TestCase
from django.urls import reverse
from rest_framework.test import APIClient
from rest_framework import status
from django.utils import timezone
from datetime import datetime, date, timedelta
from attendance.models import AttendanceRecord, AttendanceRegularizationRequest
from employee.models import EmployeeBasicInformation, EmployeeWorkSchedule
from business_company.models import Company
import json

class AttendanceRegularizationRecordViewSetTest(TestCase):
    def setUp(self):
        self.client = APIClient()
        
        # Create test company
        self.company = Company.objects.create(
            name="Test Company",
            id=1
        )
        
        # Create test employee
        self.employee = EmployeeBasicInformation.objects.create(
            employee_id="EMP001",
            employee_first_name="John",
            employee_last_name="Doe",
            employee_company=self.company
        )
        
        # Create timezone-aware datetimes
        now = timezone.now()
        check_in_time = now.replace(hour=9, minute=0, second=0, microsecond=0)
        check_out_time = now.replace(hour=17, minute=0, second=0, microsecond=0)
        
        # Create test attendance record
        self.attendance_record = AttendanceRecord.objects.create(
            employee=self.employee,
            date=date.today(),
            check_in_time=check_in_time,
            check_out_time=check_out_time,
            is_regularized=False
        )
        
        # Base URL
        self.base_url = '/api/service_attendance/attendance-regularization-requests/'

    def get_timezone_aware_datetime(self, hour, minute):
        """Helper method to create timezone-aware datetime"""
        naive_dt = datetime.combine(date.today(), datetime.min.time().replace(hour=hour, minute=minute))
        return timezone.make_aware(naive_dt)

    def test_create_regularization_request_success(self):
        """Test creating a regularization request successfully"""
        url = self.base_url + 'request-regularization/'
        check_in = self.get_timezone_aware_datetime(8, 30)
        check_out = self.get_timezone_aware_datetime(17, 30)
        
        data = {
            "attendance_record_id": str(self.attendance_record.id),
            "employee_id": "EMP001",
            "date": date.today().strftime('%Y-%m-%d'),
            "requested_check_in_time": check_in.strftime('%Y-%m-%d %H:%M:%S'),
            "requested_check_out_time": check_out.strftime('%Y-%m-%d %H:%M:%S'),
            "reason": "Traffic delay"
        }
        
        response = self.client.post(url, data, format='json')
        
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        self.assertIn('regularization_request', response.data)
        self.assertEqual(response.data['regularization_request']['status'], 'pending')

    def test_create_regularization_request_missing_fields(self):
        """Test creating regularization request with missing required fields"""
        url = self.base_url + 'request-regularization/'
        data = {
            "employee_id": "EMP001",
            # Missing attendance_record_id
            "date": date.today().strftime('%Y-%m-%d'),
        }
        
        response = self.client.post(url, data, format='json')
        
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn('attendance_record_id is required', response.data['detail'])

    def test_get_pending_requests_success(self):
        """Test getting pending regularization requests"""
        # Create a pending request first
        check_in = self.get_timezone_aware_datetime(8, 30)
        check_out = self.get_timezone_aware_datetime(17, 30)
        
        regularization_request = AttendanceRegularizationRequest.objects.create(
            attendance_record=self.attendance_record,
            employee=self.employee,
            date=date.today(),
            requested_check_in_time=check_in,
            requested_check_out_time=check_out,
            reason="Traffic delay",
            status='pending'
        )
        
        url = self.base_url + 'pending-requests/'
        response = self.client.get(url, {'company_id': str(self.company.id)})
        
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertIn('pending_requests', response.data)
        self.assertEqual(response.data['total_pending_requests'], 1)
        self.assertEqual(response.data['pending_requests'][0]['status'], 'pending')

    def test_get_pending_requests_without_company_id(self):
        """Test getting pending requests without required company_id"""
        url = self.base_url + 'pending-requests/'
        response = self.client.get(url)
        
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn('company_id is required', response.data['detail'])

    def test_get_pending_requests_excludes_approved(self):
        """Test that pending requests endpoint only returns pending status"""
        # Create pending request
        check_in = self.get_timezone_aware_datetime(8, 30)
        check_out = self.get_timezone_aware_datetime(17, 30)
        
        pending_request = AttendanceRegularizationRequest.objects.create(
            attendance_record=self.attendance_record,
            employee=self.employee,
            date=date.today(),
            requested_check_in_time=check_in,
            requested_check_out_time=check_out,
            reason="Traffic delay",
            status='pending'
        )
        
        # Create another attendance record for approved request
        now = timezone.now()
        approved_attendance = AttendanceRecord.objects.create(
            employee=self.employee,
            date=date.today() - timedelta(days=1),
            check_in_time=now.replace(hour=9, minute=0, second=0, microsecond=0),
            check_out_time=now.replace(hour=17, minute=0, second=0, microsecond=0),
            is_regularized=True
        )
        
        # Create approved request
        approved_request = AttendanceRegularizationRequest.objects.create(
            attendance_record=approved_attendance,
            employee=self.employee,
            date=date.today() - timedelta(days=1),
            requested_check_in_time=check_in,
            requested_check_out_time=check_out,
            reason="Approved request",
            status='approved'
        )
        
        url = self.base_url + 'pending-requests/'
        response = self.client.get(url, {'company_id': str(self.company.id)})
        
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data['total_pending_requests'], 1)
        # Ensure only pending request is returned
        for request in response.data['pending_requests']:
            self.assertEqual(request['status'], 'pending')

    def test_approve_regularization_request(self):
        """Test approving a regularization request"""
        # Create pending request
        check_in = self.get_timezone_aware_datetime(8, 30)
        check_out = self.get_timezone_aware_datetime(17, 30)
        
        regularization_request = AttendanceRegularizationRequest.objects.create(
            attendance_record=self.attendance_record,
            employee=self.employee,
            date=date.today(),
            requested_check_in_time=check_in,
            requested_check_out_time=check_out,
            reason="Traffic delay",
            status='pending'
        )
        
        url = self.base_url + f'{regularization_request.id}/approve-regularization/'
        data = {
            "action": "approved",
            "reviewer_comments": "Approved due to valid reason"
        }
        
        response = self.client.put(url, data, format='json')
        
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data['action_taken'], 'approved')
        
        # Verify request status changed
        regularization_request.refresh_from_db()
        self.assertEqual(regularization_request.status, 'approved')
        
        # Verify attendance record was updated
        self.attendance_record.refresh_from_db()
        self.assertTrue(self.attendance_record.is_regularized)

    def test_reject_regularization_request(self):
        """Test rejecting a regularization request"""
        check_in = self.get_timezone_aware_datetime(8, 30)
        check_out = self.get_timezone_aware_datetime(17, 30)
        
        regularization_request = AttendanceRegularizationRequest.objects.create(
            attendance_record=self.attendance_record,
            employee=self.employee,
            date=date.today(),
            requested_check_in_time=check_in,
            requested_check_out_time=check_out,
            reason="Traffic delay",
            status='pending'
        )
        
        url = self.base_url + f'{regularization_request.id}/approve-regularization/'
        data = {
            "action": "rejected",
            "reviewer_comments": "Insufficient reason provided"
        }
        
        response = self.client.put(url, data, format='json')
        
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data['action_taken'], 'rejected')
        
        # Verify request status changed
        regularization_request.refresh_from_db()
        self.assertEqual(regularization_request.status, 'rejected')
        
        # Verify attendance record was NOT updated
        self.attendance_record.refresh_from_db()
        self.assertFalse(self.attendance_record.is_regularized)

    def test_update_pending_regularization_request(self):
        """Test updating a pending regularization request"""
        check_in = self.get_timezone_aware_datetime(8, 30)
        check_out = self.get_timezone_aware_datetime(17, 30)
        
        regularization_request = AttendanceRegularizationRequest.objects.create(
            attendance_record=self.attendance_record,
            employee=self.employee,
            date=date.today(),
            requested_check_in_time=check_in,
            requested_check_out_time=check_out,
            reason="Traffic delay",
            status='pending'
        )
        
        url = self.base_url + f'{regularization_request.id}/update-request/'
        new_check_in = self.get_timezone_aware_datetime(8, 0)
        new_check_out = self.get_timezone_aware_datetime(18, 0)
        
        data = {
            "requested_check_in_time": new_check_in.strftime('%Y-%m-%d %H:%M:%S'),
            "requested_check_out_time": new_check_out.strftime('%Y-%m-%d %H:%M:%S'),
            "reason": "Updated: Heavy traffic"
        }
        
        response = self.client.put(url, data, format='json')
        
        # Debug output if test fails
        if response.status_code != status.HTTP_200_OK:
            print(f"Response status: {response.status_code}")
            print(f"Response data: {response.data}")
        
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertIn('requested_check_in_time', response.data['updated_fields'])
        self.assertIn('requested_check_out_time', response.data['updated_fields'])
        self.assertIn('reason', response.data['updated_fields'])

    def test_update_non_pending_request_fails(self):
        """Test that updating non-pending request fails"""
        check_in = self.get_timezone_aware_datetime(8, 30)
        check_out = self.get_timezone_aware_datetime(17, 30)
        
        regularization_request = AttendanceRegularizationRequest.objects.create(
            attendance_record=self.attendance_record,
            employee=self.employee,
            date=date.today(),
            requested_check_in_time=check_in,
            requested_check_out_time=check_out,
            reason="Traffic delay",
            status='approved'  # Already approved
        )
        
        url = self.base_url + f'{regularization_request.id}/update-request/'
        data = {
            "reason": "Try to update approved request"
        }
        
        response = self.client.put(url, data, format='json')
        
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn("Only 'pending' requests can be updated", response.data['detail'])

    def test_get_request_history(self):
        """Test getting regularization request history"""
        # Create requests with different statuses
        check_in = self.get_timezone_aware_datetime(8, 30)
        check_out = self.get_timezone_aware_datetime(17, 30)
        
        pending_request = AttendanceRegularizationRequest.objects.create(
            attendance_record=self.attendance_record,
            employee=self.employee,
            date=date.today(),
            requested_check_in_time=check_in,
            requested_check_out_time=check_out,
            reason="Pending request",
            status='pending'
        )
        
        # Create another attendance record for approved request
        now = timezone.now()
        approved_attendance = AttendanceRecord.objects.create(
            employee=self.employee,
            date=date.today() - timedelta(days=1),
            check_in_time=now.replace(hour=9, minute=0, second=0, microsecond=0),
            check_out_time=now.replace(hour=17, minute=0, second=0, microsecond=0),
            is_regularized=True
        )
        
        approved_request = AttendanceRegularizationRequest.objects.create(
            attendance_record=approved_attendance,
            employee=self.employee,
            date=date.today() - timedelta(days=1),
            requested_check_in_time=check_in,
            requested_check_out_time=check_out,
            reason="Approved request",
            status='approved'
        )
        
        url = self.base_url + 'request-history/'
        response = self.client.get(url)
        
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data['total_requests'], 2)
        self.assertIn('request_history', response.data)

    def test_get_request_history_with_status_filter(self):
        """Test getting request history filtered by status"""
        # Create requests with different statuses (same as above)
        check_in = self.get_timezone_aware_datetime(8, 30)
        check_out = self.get_timezone_aware_datetime(17, 30)
        
        pending_request = AttendanceRegularizationRequest.objects.create(
            attendance_record=self.attendance_record,
            employee=self.employee,
            date=date.today(),
            requested_check_in_time=check_in,
            requested_check_out_time=check_out,
            reason="Pending request",
            status='pending'
        )
        
        url = self.base_url + 'request-history/'
        response = self.client.get(url, {'status': 'pending'})
        
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data['total_requests'], 1)
        self.assertEqual(response.data['request_history'][0]['status'], 'pending')

    def test_approve_invalid_action(self):
        """Test approving with invalid action"""
        check_in = self.get_timezone_aware_datetime(8, 30)
        check_out = self.get_timezone_aware_datetime(17, 30)
        
        regularization_request = AttendanceRegularizationRequest.objects.create(
            attendance_record=self.attendance_record,
            employee=self.employee,
            date=date.today(),
            requested_check_in_time=check_in,
            requested_check_out_time=check_out,
            reason="Traffic delay",
            status='pending'
        )
        
        url = self.base_url + f'{regularization_request.id}/approve-regularization/'
        data = {
            "action": "invalid_action",
            "reviewer_comments": "Test"
        }
        
        response = self.client.put(url, data, format='json')
        
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn("Action must be either 'approved' or 'rejected'", response.data['detail'])

    def test_approve_nonexistent_request(self):
        """Test approving non-existent regularization request"""
        url = self.base_url + '99999/approve-regularization/'
        data = {
            "action": "approved",
            "reviewer_comments": "Test"
        }
        
        response = self.client.put(url, data, format='json')
        
        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)
        self.assertIn("Regularization request not found", response.data['detail'])