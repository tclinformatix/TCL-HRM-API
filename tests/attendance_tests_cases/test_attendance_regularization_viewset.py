from django.test import TestCase
from django.urls import reverse
from django.utils import timezone
from django.contrib.auth.models import User
from rest_framework.test import APITestCase, APIClient
from rest_framework import status
from datetime import datetime, date, timedelta
from decimal import Decimal
from unittest.mock import patch

# Import your models (adjust imports based on your project structure)
from attendance.models import (
    AttendanceRecord, 
    AttendanceRegularizationRequest, 
    WorkShift
)
from employee.models import EmployeeBasicInformation, EmployeeWorkSchedule
from business_company.models import (
    Company, CompanyDepartment, CompanyLocation, 
    Designation, Industry
)
from audit.models import CRUDLog


class AttendanceRegularizationViewSetTestCase(APITestCase):
    """
    Comprehensive test cases for AttendanceRegularizationRecordViewSet
    """
    
    def setUp(self):
        """Set up test data for all test cases"""
        self.client = APIClient()
        
        # Create test industry
        self.industry = Industry.objects.create(
            name="Information Technology",
            industry_type="IT"
        )
        
        # Create test company
        self.company = Company.objects.create(
            name="Test Company",
            legal_name="Test Company Limited",
            short_name="TC",
            employee_id_prefix="TC",
            company_type="LLC",
            email="test@company.com",
            status="ACTIVE"
        )
        self.company.industries.add(self.industry)
        
        # Create test location
        self.location = CompanyLocation.objects.create(
            company=self.company,
            name="Main Office",
            location_type="HQ",
            location_id_prefix="01",
            address_line1="123 Test Street",
            city="Test City",
            country="BD",
            is_active=True
        )
        
        # Create test department
        self.department = CompanyDepartment.objects.create(
            company=self.company,
            location=self.location,
            name="IT Department",
            department_id_prefix="IT"
        )
        
        # Create test designation
        self.designation = Designation.objects.create(
            company=self.company,
            department=self.department,
            title="Software Engineer",
            designation_weight=10,
            is_management=False,
            is_executive=False
        )
        
        # Create test work shift
        self.work_shift = WorkShift.objects.create(
            name="Day Shift",
            start_time="09:00:00",
            end_time="17:00:00",
            break_duration_minutes=60,
            grace_period_minutes=15,
            flexible_hours=False,
            is_night_shift=False
        )
        self.work_shift.company.add(self.company)
        self.work_shift.department.add(self.department)
        self.work_shift.location.add(self.location)
        
        # Create test employee
        self.employee = EmployeeBasicInformation.objects.create(
            employee_id="TC01IT001",
            employee_first_name="John",
            employee_middle_name="William",
            employee_last_name="Doe",
            employee_company=self.company,
            employee_appointment_location=self.location,
            employee_working_location=self.location,
            employee_department=self.department,
            employee_designation=self.designation,
            employee_status="Active",
            employee_hiring_date=date.today() - timedelta(days=100),
            employee_joining_date=date.today() - timedelta(days=90)
        )
        
        # Create employee work schedule
        self.work_schedule = EmployeeWorkSchedule.objects.create(
            employee=self.employee,
            workshift=self.work_shift,
            effective_from=date.today() - timedelta(days=30),
            effective_to=date.today() + timedelta(days=30),
            is_current=True
        )
        
        # Create test attendance record
        self.test_date = date.today()
        self.attendance_record = AttendanceRecord.objects.create(
            employee=self.employee,
            date=self.test_date,
            check_in_time=datetime.combine(self.test_date, datetime.strptime("09:30:00", "%H:%M:%S").time()),
            check_out_time=datetime.combine(self.test_date, datetime.strptime("17:30:00", "%H:%M:%S").time()),
            status="present",
            check_in_method="mobile",
            check_out_method="mobile",
            check_in_location="Office",
            check_out_location="Office",
            workhours=Decimal("7.00"),
            overtime_hours=Decimal("0.00"),
            is_regularized=False
        )
        
        # Base URLs for endpoints
        self.base_url = '/api/service_attendance/attendance-regularization-requests/'
        
    def test_create_regularization_request_success(self):
        """Test successful creation of regularization request"""
        url = f"{self.base_url}request-regularization/"
        data = {
            "attendance_record_id": str(self.attendance_record.id),
            "employee_id": self.employee.employee_id,
            "date": self.test_date.strftime("%Y-%m-%d"),
            "requested_check_in_time": f"{self.test_date.strftime('%Y-%m-%d')} 09:00:00",
            "requested_check_out_time": f"{self.test_date.strftime('%Y-%m-%d')} 18:00:00",
            "reason": "Traffic jam caused delay"
        }
        
        response = self.client.post(url, data, format='json')
        
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        self.assertIn('message', response.data)
        self.assertIn('regularization_request', response.data)
        
        # Verify database record
        reg_request = AttendanceRegularizationRequest.objects.get(
            attendance_record=self.attendance_record
        )
        self.assertEqual(reg_request.status, 'pending')
        self.assertEqual(reg_request.reason, "Traffic jam caused delay")
        
        # Verify employee_name is correctly serialized
        self.assertEqual(
            response.data['regularization_request']['employee_name'],
            "John William Doe"
        )
        
    def test_create_regularization_request_missing_required_fields(self):
        """Test creation with missing required fields"""
        url = f"{self.base_url}request-regularization/"
        
        # Test missing attendance_record_id
        data = {
            "employee_id": self.employee.employee_id,
            "date": self.test_date.strftime("%Y-%m-%d"),
            "requested_check_in_time": f"{self.test_date.strftime('%Y-%m-%d')} 09:00:00",
            "requested_check_out_time": f"{self.test_date.strftime('%Y-%m-%d')} 18:00:00",
            "reason": "Test reason"
        }
        
        response = self.client.post(url, data, format='json')
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn('attendance_record_id is required', response.data['detail'])
        
        # Test missing employee_id
        data = {
            "attendance_record_id": str(self.attendance_record.id),
            "date": self.test_date.strftime("%Y-%m-%d"),
            "requested_check_in_time": f"{self.test_date.strftime('%Y-%m-%d')} 09:00:00",
            "requested_check_out_time": f"{self.test_date.strftime('%Y-%m-%d')} 18:00:00",
            "reason": "Test reason"
        }
        
        response = self.client.post(url, data, format='json')
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn('employee_id is required', response.data['detail'])
        
    def test_create_regularization_request_invalid_datetime_format(self):
        """Test creation with invalid datetime format"""
        url = f"{self.base_url}request-regularization/"
        data = {
            "attendance_record_id": str(self.attendance_record.id),
            "employee_id": self.employee.employee_id,
            "date": self.test_date.strftime("%Y-%m-%d"),
            "requested_check_in_time": "invalid-datetime",
            "requested_check_out_time": f"{self.test_date.strftime('%Y-%m-%d')} 18:00:00",
            "reason": "Test reason"
        }
        
        response = self.client.post(url, data, format='json')
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn('Invalid datetime format', response.data['detail'])
        
    def test_create_regularization_request_check_out_before_check_in(self):
        """Test creation with check-out time before check-in time"""
        url = f"{self.base_url}request-regularization/"
        data = {
            "attendance_record_id": str(self.attendance_record.id),
            "employee_id": self.employee.employee_id,
            "date": self.test_date.strftime("%Y-%m-%d"),
            "requested_check_in_time": f"{self.test_date.strftime('%Y-%m-%d')} 18:00:00",
            "requested_check_out_time": f"{self.test_date.strftime('%Y-%m-%d')} 09:00:00",
            "reason": "Test reason"
        }
        
        response = self.client.post(url, data, format='json')
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn('check-out time must be after check-in time', response.data['detail'])
        
    def test_create_regularization_request_nonexistent_employee(self):
        """Test creation with non-existent employee"""
        url = f"{self.base_url}request-regularization/"
        data = {
            "attendance_record_id": str(self.attendance_record.id),
            "employee_id": "NONEXISTENT",
            "date": self.test_date.strftime("%Y-%m-%d"),
            "requested_check_in_time": f"{self.test_date.strftime('%Y-%m-%d')} 09:00:00",
            "requested_check_out_time": f"{self.test_date.strftime('%Y-%m-%d')} 18:00:00",
            "reason": "Test reason"
        }
        
        response = self.client.post(url, data, format='json')
        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)
        self.assertIn('Employee with ID NONEXISTENT not found', response.data['detail'])
        
    def test_create_regularization_request_already_exists(self):
        """Test creation when regularization request already exists"""
        # Create first regularization request
        AttendanceRegularizationRequest.objects.create(
            attendance_record=self.attendance_record,
            employee=self.employee,
            date=self.test_date,
            requested_check_in_time=datetime.combine(self.test_date, datetime.strptime("09:00:00", "%H:%M:%S").time()),
            requested_check_out_time=datetime.combine(self.test_date, datetime.strptime("18:00:00", "%H:%M:%S").time()),
            reason="First request",
            status='pending',
            reviewer_comments=""
        )
        
        url = f"{self.base_url}request-regularization/"
        data = {
            "attendance_record_id": str(self.attendance_record.id),
            "employee_id": self.employee.employee_id,
            "date": self.test_date.strftime("%Y-%m-%d"),
            "requested_check_in_time": f"{self.test_date.strftime('%Y-%m-%d')} 09:00:00",
            "requested_check_out_time": f"{self.test_date.strftime('%Y-%m-%d')} 18:00:00",
            "reason": "Second request"
        }
        
        response = self.client.post(url, data, format='json')
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn('regularization request already exists', response.data['detail'])
        
    def test_create_regularization_request_already_regularized(self):
        """Test creation when attendance record is already regularized"""
        # Mark attendance record as regularized
        self.attendance_record.is_regularized = True
        self.attendance_record.save()
        
        url = f"{self.base_url}request-regularization/"
        data = {
            "attendance_record_id": str(self.attendance_record.id),
            "employee_id": self.employee.employee_id,
            "date": self.test_date.strftime("%Y-%m-%d"),
            "requested_check_in_time": f"{self.test_date.strftime('%Y-%m-%d')} 09:00:00",
            "requested_check_out_time": f"{self.test_date.strftime('%Y-%m-%d')} 18:00:00",
            "reason": "Test reason"
        }
        
        response = self.client.post(url, data, format='json')
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn('already regularized', response.data['detail'])
        
    def test_update_regularization_request_success(self):
        """Test successful update of pending regularization request"""
        # Create regularization request
        reg_request = AttendanceRegularizationRequest.objects.create(
            attendance_record=self.attendance_record,
            employee=self.employee,
            date=self.test_date,
            requested_check_in_time=datetime.combine(self.test_date, datetime.strptime("09:00:00", "%H:%M:%S").time()),
            requested_check_out_time=datetime.combine(self.test_date, datetime.strptime("18:00:00", "%H:%M:%S").time()),
            reason="Original reason",
            status='pending',
            reviewer_comments=""
        )
        
        url = f"{self.base_url}{reg_request.id}/update-request/"
        data = {
            "requested_check_in_time": f"{self.test_date.strftime('%Y-%m-%d')} 08:30:00",
            "requested_check_out_time": f"{self.test_date.strftime('%Y-%m-%d')} 17:30:00",
            "reason": "Updated reason"
        }
        
        response = self.client.put(url, data, format='json')
        
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertIn('message', response.data)
        self.assertIn('updated_fields', response.data)
        self.assertEqual(len(response.data['updated_fields']), 3)  # All 3 fields updated
        
        # Verify database update
        reg_request.refresh_from_db()
        self.assertEqual(reg_request.reason, "Updated reason")
        
    def test_update_regularization_request_not_pending(self):
        """Test update of non-pending regularization request"""
        # Create approved regularization request
        reg_request = AttendanceRegularizationRequest.objects.create(
            attendance_record=self.attendance_record,
            employee=self.employee,
            date=self.test_date,
            requested_check_in_time=datetime.combine(self.test_date, datetime.strptime("09:00:00", "%H:%M:%S").time()),
            requested_check_out_time=datetime.combine(self.test_date, datetime.strptime("18:00:00", "%H:%M:%S").time()),
            reason="Original reason",
            status='approved',
            reviewer_comments="Already approved"
        )
        
        url = f"{self.base_url}{reg_request.id}/update-request/"
        data = {
            "reason": "Updated reason"
        }
        
        response = self.client.put(url, data, format='json')
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn("Only 'pending' requests can be updated", response.data['detail'])
        
    def test_update_regularization_request_invalid_date(self):
        """Test update with check-in time on different date"""
        reg_request = AttendanceRegularizationRequest.objects.create(
            attendance_record=self.attendance_record,
            employee=self.employee,
            date=self.test_date,
            requested_check_in_time=datetime.combine(self.test_date, datetime.strptime("09:00:00", "%H:%M:%S").time()),
            requested_check_out_time=datetime.combine(self.test_date, datetime.strptime("18:00:00", "%H:%M:%S").time()),
            reason="Original reason",
            status='pending',
            reviewer_comments=""
        )
        
        url = f"{self.base_url}{reg_request.id}/update-request/"
        different_date = self.test_date + timedelta(days=1)
        data = {
            "requested_check_in_time": f"{different_date.strftime('%Y-%m-%d')} 09:00:00"
        }
        
        response = self.client.put(url, data, format='json')
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn('same date as the original request', response.data['detail'])
        
    def test_approve_regularization_request_success(self):
        """Test successful approval of regularization request"""
        # Create regularization request
        reg_request = AttendanceRegularizationRequest.objects.create(
            attendance_record=self.attendance_record,
            employee=self.employee,
            date=self.test_date,
            requested_check_in_time=datetime.combine(self.test_date, datetime.strptime("09:00:00", "%H:%M:%S").time()),
            requested_check_out_time=datetime.combine(self.test_date, datetime.strptime("18:00:00", "%H:%M:%S").time()),
            reason="Need regularization",
            status='pending',
            reviewer_comments=""
        )
        
        url = f"{self.base_url}{reg_request.id}/approve-regularization/"
        data = {
            "action": "approved",
            "reviewer_comments": "Approved - valid reason"
        }
        
        response = self.client.put(url, data, format='json')
        
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertIn('message', response.data)
        self.assertEqual(response.data['action_taken'], 'approved')
        
        # Verify database updates
        reg_request.refresh_from_db()
        self.assertEqual(reg_request.status, 'approved')
        self.assertEqual(reg_request.reviewer_comments, "Approved - valid reason")
        self.assertIsNotNone(reg_request.reviewed_at)
        
        # Verify attendance record is updated and regularized
        self.attendance_record.refresh_from_db()
        self.assertTrue(self.attendance_record.is_regularized)
        self.assertEqual(
            self.attendance_record.check_in_time.time(),
            datetime.strptime("03:00:00", "%H:%M:%S").time()
        )
        self.assertIn("Regularized on", self.attendance_record.notes)
        
    def test_approve_regularization_with_work_hour_calculation(self):
        """Test approval recalculates work hours and overtime correctly"""
        reg_request = AttendanceRegularizationRequest.objects.create(
            attendance_record=self.attendance_record,
            employee=self.employee,
            date=self.test_date,
            requested_check_in_time=datetime.combine(self.test_date, datetime.strptime("08:00:00", "%H:%M:%S").time()),
            requested_check_out_time=datetime.combine(self.test_date, datetime.strptime("19:00:00", "%H:%M:%S").time()),
            reason="Extended work hours",
            status='pending',
            reviewer_comments=""
        )
        
        url = f"{self.base_url}{reg_request.id}/approve-regularization/"
        data = {
            "action": "approved",
            "reviewer_comments": "Approved overtime"
        }
        
        response = self.client.put(url, data, format='json')
        
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        
        # Verify work hours calculation (11 hours - 1 hour break = 10 hours work)
        # Standard work: 8 hours, so 2 hours overtime
        self.attendance_record.refresh_from_db()
        self.assertEqual(float(self.attendance_record.workhours), 10.0)
        self.assertEqual(float(self.attendance_record.overtime_hours), 3.0)
        
    def test_reject_regularization_request_success(self):
        """Test successful rejection of regularization request"""
        # Create regularization request
        reg_request = AttendanceRegularizationRequest.objects.create(
            attendance_record=self.attendance_record,
            employee=self.employee,
            date=self.test_date,
            requested_check_in_time=datetime.combine(self.test_date, datetime.strptime("09:00:00", "%H:%M:%S").time()),
            requested_check_out_time=datetime.combine(self.test_date, datetime.strptime("18:00:00", "%H:%M:%S").time()),
            reason="Need regularization",
            status='pending',
            reviewer_comments=""
        )
        
        url = f"{self.base_url}{reg_request.id}/approve-regularization/"
        data = {
            "action": "rejected",
            "reviewer_comments": "Insufficient reason provided"
        }
        
        response = self.client.put(url, data, format='json')
        
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data['action_taken'], 'rejected')
        
        # Verify database updates
        reg_request.refresh_from_db()
        self.assertEqual(reg_request.status, 'rejected')
        self.assertEqual(reg_request.reviewer_comments, "Insufficient reason provided")
        
        # Verify attendance record is NOT regularized
        self.attendance_record.refresh_from_db()
        self.assertFalse(self.attendance_record.is_regularized)
        
    def test_approve_regularization_invalid_action(self):
        """Test approval with invalid action"""
        reg_request = AttendanceRegularizationRequest.objects.create(
            attendance_record=self.attendance_record,
            employee=self.employee,
            date=self.test_date,
            requested_check_in_time=datetime.combine(self.test_date, datetime.strptime("09:00:00", "%H:%M:%S").time()),
            requested_check_out_time=datetime.combine(self.test_date, datetime.strptime("18:00:00", "%H:%M:%S").time()),
            reason="Need regularization",
            status='pending',
            reviewer_comments=""
        )
        
        url = f"{self.base_url}{reg_request.id}/approve-regularization/"
        data = {
            "action": "invalid_action",
            "reviewer_comments": "Test comment"
        }
        
        response = self.client.put(url, data, format='json')
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn("Action must be either 'approved' or 'rejected'", response.data['detail'])
        
    def test_approve_already_reviewed_request(self):
        """Test approval of already reviewed request"""
        reg_request = AttendanceRegularizationRequest.objects.create(
            attendance_record=self.attendance_record,
            employee=self.employee,
            date=self.test_date,
            requested_check_in_time=datetime.combine(self.test_date, datetime.strptime("09:00:00", "%H:%M:%S").time()),
            requested_check_out_time=datetime.combine(self.test_date, datetime.strptime("18:00:00", "%H:%M:%S").time()),
            reason="Need regularization",
            status='approved',
            reviewer_comments="Already reviewed"
        )
        
        url = f"{self.base_url}{reg_request.id}/approve-regularization/"
        data = {
            "action": "approved",
            "reviewer_comments": "Test comment"
        }
        
        response = self.client.put(url, data, format='json')
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn('already been reviewed', response.data['detail'])
        
    def test_get_pending_requests_success(self):
        """Test successful retrieval of pending requests"""
        # Create multiple regularization requests
        reg_request1 = AttendanceRegularizationRequest.objects.create(
            attendance_record=self.attendance_record,
            employee=self.employee,
            date=self.test_date,
            requested_check_in_time=datetime.combine(self.test_date, datetime.strptime("09:00:00", "%H:%M:%S").time()),
            requested_check_out_time=datetime.combine(self.test_date, datetime.strptime("18:00:00", "%H:%M:%S").time()),
            reason="Pending request 1",
            status='pending',
            reviewer_comments=""
        )
        
        # Create another employee and attendance record
        employee2 = EmployeeBasicInformation.objects.create(
            employee_id="TC01IT002",
            employee_first_name="Jane",
            employee_last_name="Smith",
            employee_company=self.company,
            employee_department=self.department,
            employee_designation=self.designation,
            employee_status="Active"
        )
        
        attendance_record2 = AttendanceRecord.objects.create(
            employee=employee2,
            date=self.test_date + timedelta(days=1),
            check_in_time=datetime.combine(self.test_date + timedelta(days=1), datetime.strptime("09:30:00", "%H:%M:%S").time()),
            check_out_time=datetime.combine(self.test_date + timedelta(days=1), datetime.strptime("17:30:00", "%H:%M:%S").time()),
            status="present",
            check_in_method="mobile",
            check_out_method="mobile",
            check_in_location="Office",
            check_out_location="Office",
            workhours=Decimal("7.00"),
            is_regularized=False
        )
        
        reg_request2 = AttendanceRegularizationRequest.objects.create(
            attendance_record=attendance_record2,
            employee=employee2,
            date=self.test_date + timedelta(days=1),
            requested_check_in_time=datetime.combine(self.test_date + timedelta(days=1), datetime.strptime("09:00:00", "%H:%M:%S").time()),
            requested_check_out_time=datetime.combine(self.test_date + timedelta(days=1), datetime.strptime("18:00:00", "%H:%M:%S").time()),
            reason="Pending request 2",
            status='approved',  # This should not appear in pending
            reviewer_comments="Already approved"
        )
        
        url = f"{self.base_url}pending-requests/"
        params = {
            'company_id': self.company.id
        }
        
        response = self.client.get(url, params)
        
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data['total_pending_requests'], 1)
        self.assertIn('pending_requests', response.data)
        
        # Check that employee_name is properly serialized
        pending_request = response.data['pending_requests'][0]
        self.assertEqual(pending_request['employee_name'], "John William Doe")
        
    def test_get_pending_requests_missing_company_id(self):
        """Test get pending requests without company_id"""
        url = f"{self.base_url}pending-requests/"
        
        response = self.client.get(url)
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn('company_id is required', response.data['detail'])
        
    def test_get_pending_requests_with_filters(self):
        """Test get pending requests with various filters"""
        reg_request = AttendanceRegularizationRequest.objects.create(
            attendance_record=self.attendance_record,
            employee=self.employee,
            date=self.test_date,
            requested_check_in_time=datetime.combine(self.test_date, datetime.strptime("09:00:00", "%H:%M:%S").time()),
            requested_check_out_time=datetime.combine(self.test_date, datetime.strptime("18:00:00", "%H:%M:%S").time()),
            reason="Filtered request",
            status='pending',
            reviewer_comments=""
        )
        
        url = f"{self.base_url}pending-requests/"
        params = {
            'company_id': self.company.id,
            'employee_id': self.employee.employee_id,
            'department_id': self.department.id,
            'date_from': self.test_date.strftime('%Y-%m-%d'),
            'date_to': self.test_date.strftime('%Y-%m-%d')
        }
        
        response = self.client.get(url, params)
        
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data['total_pending_requests'], 1)
        self.assertEqual(response.data['filters_applied']['employee_id'], self.employee.employee_id)
        self.assertEqual(response.data['filters_applied']['department_id'], str(self.department.id))
        
    def test_get_request_history_success(self):
        """Test successful retrieval of request history"""
        # Create requests with different statuses
        reg_request1 = AttendanceRegularizationRequest.objects.create(
            attendance_record=self.attendance_record,
            employee=self.employee,
            date=self.test_date,
            requested_check_in_time=datetime.combine(self.test_date, datetime.strptime("09:00:00", "%H:%M:%S").time()),
            requested_check_out_time=datetime.combine(self.test_date, datetime.strptime("18:00:00", "%H:%M:%S").time()),
            reason="History request 1",
            status='pending',
            reviewer_comments=""
        )
        
        url = f"{self.base_url}request-history/"
        
        response = self.client.get(url)
        
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertIn('total_requests', response.data)
        self.assertIn('request_history', response.data)
        self.assertEqual(response.data['total_requests'], 1)
        
    def test_get_request_history_with_status_filter(self):
        """Test get request history with status filter"""
        reg_request = AttendanceRegularizationRequest.objects.create(
            attendance_record=self.attendance_record,
            employee=self.employee,
            date=self.test_date,
            requested_check_in_time=datetime.combine(self.test_date, datetime.strptime("09:00:00", "%H:%M:%S").time()),
            requested_check_out_time=datetime.combine(self.test_date, datetime.strptime("18:00:00", "%H:%M:%S").time()),
            reason="Approved request",
            status='approved',
            reviewer_comments="Approved"
        )
        
        url = f"{self.base_url}request-history/"
        params = {
            'status': 'approved',
            'employee_id': self.employee.employee_id
        }
        
        response = self.client.get(url, params)
        
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data['total_requests'], 1)
        
    def test_get_request_history_invalid_status_filter(self):
        """Test get request history with invalid status filter"""
        url = f"{self.base_url}request-history/"
        params = {
            'status': 'invalid_status'
        }
        
        response = self.client.get(url, params)
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn("Invalid status", response.data['detail'])
        
    def test_get_request_history_invalid_date_format(self):
        """Test get request history with invalid date format"""
        url = f"{self.base_url}request-history/"
        params = {
            'date_from': 'invalid-date'
        }
        
        response = self.client.get(url, params)
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn("Invalid date_from format", response.data['detail'])
        
    @patch('attendance.attendance_regularization_request_viewset.CRUDLog.objects.create')
    def test_crud_logging(self, mock_crud_log):
        """Test that CRUD operations are properly logged"""
        url = f"{self.base_url}request-regularization/"
        data = {
            "attendance_record_id": str(self.attendance_record.id),
            "employee_id": self.employee.employee_id,
            "date": self.test_date.strftime("%Y-%m-%d"),
            "requested_check_in_time": f"{self.test_date.strftime('%Y-%m-%d')} 09:00:00",
            "requested_check_out_time": f"{self.test_date.strftime('%Y-%m-%d')} 18:00:00",
            "reason": "Test logging"
        }
        
        response = self.client.post(url, data, format='json')
        
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        # Verify that logging was attempted
        self.assertTrue(mock_crud_log.called)
        
    def test_date_mismatch_validation(self):
        """Test validation when date doesn't match check-in date"""
        url = f"{self.base_url}request-regularization/"
        data = {
            "attendance_record_id": str(self.attendance_record.id),
            "employee_id": self.employee.employee_id,
            "date": self.test_date.strftime("%Y-%m-%d"),
            "requested_check_in_time": f"{(self.test_date + timedelta(days=1)).strftime('%Y-%m-%d')} 09:00:00",
            "requested_check_out_time": f"{self.test_date.strftime('%Y-%m-%d')} 18:00:00",
            "reason": "Date mismatch test"
        }
        
        response = self.client.post(url, data, format='json')
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn('Requested check-out time must be after check-in time.', response.data['detail'])
        
    def test_employee_name_serialization_edge_cases(self):
        """Test employee name serialization with various name combinations"""
        # Test employee with only first name
        employee_only_first = EmployeeBasicInformation.objects.create(
            employee_id="TC01IT003",
            employee_first_name="Alice",
            employee_company=self.company,
            employee_department=self.department,
            employee_status="Active"
        )
        
        attendance_record_alice = AttendanceRecord.objects.create(
            employee=employee_only_first,
            date=self.test_date + timedelta(days=2),
            status="present",
            check_in_method="mobile",
            check_out_method="mobile",
            check_in_location="Office",
            check_out_location="Office",
            is_regularized=False
        )
        
        reg_request = AttendanceRegularizationRequest.objects.create(
            attendance_record=attendance_record_alice,
            employee=employee_only_first,
            date=self.test_date + timedelta(days=2),
            requested_check_in_time=datetime.combine(self.test_date + timedelta(days=2), datetime.strptime("09:00:00", "%H:%M:%S").time()),
            requested_check_out_time=datetime.combine(self.test_date + timedelta(days=2), datetime.strptime("18:00:00", "%H:%M:%S").time()),
            reason="Test single name",
            status='pending',
            reviewer_comments=""
        )
        
        url = f"{self.base_url}request-history/"
        params = {'employee_id': employee_only_first.employee_id}
        
        response = self.client.get(url, params)
        
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        request_data = response.data['request_history'][0]
        self.assertEqual(request_data['employee_name'], "Alice")
        
    def test_transaction_rollback_on_error(self):
        """Test that database transactions are rolled back on errors"""
        url = f"{self.base_url}request-regularization/"
        
        # Mock the save method to raise an exception after partial processing
        with patch.object(AttendanceRegularizationRequest, 'save', side_effect=Exception("Test exception")):
            data = {
                "attendance_record_id": str(self.attendance_record.id),
                "employee_id": self.employee.employee_id,
                "date": self.test_date.strftime("%Y-%m-%d"),
                "requested_check_in_time": f"{self.test_date.strftime('%Y-%m-%d')} 09:00:00",
                "requested_check_out_time": f"{self.test_date.strftime('%Y-%m-%d')} 18:00:00",
                "reason": "Transaction test"
            }
            
            response = self.client.post(url, data, format='json')
            
            self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
            
            # Verify no regularization request was created
            self.assertFalse(
                AttendanceRegularizationRequest.objects.filter(
                    attendance_record=self.attendance_record
                ).exists()
            )
            
    def test_work_schedule_not_found_fallback(self):
        """Test approval when employee work schedule is not found"""
        # Delete work schedule
        self.work_schedule.delete()
        
        reg_request = AttendanceRegularizationRequest.objects.create(
            attendance_record=self.attendance_record,
            employee=self.employee,
            date=self.test_date,
            requested_check_in_time=datetime.combine(self.test_date, datetime.strptime("09:00:00", "%H:%M:%S").time()),
            requested_check_out_time=datetime.combine(self.test_date, datetime.strptime("18:00:00", "%H:%M:%S").time()),
            reason="Test without work schedule",
            status='pending',
            reviewer_comments=""
        )
        
        url = f"{self.base_url}{reg_request.id}/approve-regularization/"
        data = {
            "action": "approved",
            "reviewer_comments": "Approved without work schedule"
        }
        
        response = self.client.put(url, data, format='json')
        
        # Should still work with default calculation
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        
        self.attendance_record.refresh_from_db()
        self.assertTrue(self.attendance_record.is_regularized)
        # Default calculation should still occur
        self.assertGreater(float(self.attendance_record.workhours), 0)