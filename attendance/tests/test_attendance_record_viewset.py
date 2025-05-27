# attendance/tests/test_attendance_record_viewset.py
from django.test import TestCase
from rest_framework.test import APITestCase, APIClient
from rest_framework import status
from authentication.models import HRMUser
from datetime import datetime, date, timedelta
from unittest.mock import patch, Mock
import uuid
from attendance.models import AttendanceRecord, AttendanceSettings, WorkShift
from employee.models import EmployeeBasicInformation, EmployeeWorkSchedule
from business_company.models import Company, CompanyLocation, CompanyDepartment, Holiday
from audit.models import CRUDLog


class AttendanceRecordViewSetTestCase(APITestCase):
    """Test cases for AttendanceRecordViewSet"""
    
    def setUp(self):
        """Set up test data"""
        self.client = APIClient()
        
        # Create test user
        self.user = HRMUser.objects.create_user(
            username='testuser',
            password='testpass123'
        )
        
        # Create test company
        self.company = Company.objects.create(
            name='Test Company',
            short_name='TC',
            employee_id_prefix='TC'
        )
        
        # Create test location
        self.location = CompanyLocation.objects.create(
            company=self.company,
            name='Head Office',
            location_type='HO',
            location_id_prefix=1,
            city='Test City',
            country='US'
        )
        
        # Create test department
        self.department = CompanyDepartment.objects.create(
            company=self.company,
            location=self.location,
            name='IT Department'
        )
        
        # Create work shift
        self.workshift = WorkShift.objects.create(
            name='Regular Shift',
            start_time='09:00:00',
            end_time='18:00:00',
            break_duration_minutes=60,
            grace_period_minutes=15
        )
        self.workshift.company.add(self.company)
        
        # Create test employees
        self.employee1 = EmployeeBasicInformation.objects.create(
            employee_id='TC001',
            employee_first_name='John',
            employee_last_name='Doe',
            employee_company=self.company,
            employee_department=self.department,
            employee_working_location=self.location
        )
        
        self.employee2 = EmployeeBasicInformation.objects.create(
            employee_id='TC002',
            employee_first_name='Jane',
            employee_last_name='Smith',
            employee_company=self.company,
            employee_department=self.department,
            employee_working_location=self.location
        )
        
        # Create work schedule
        self.work_schedule = EmployeeWorkSchedule.objects.create(
            employee=self.employee1,
            workshift=self.workshift,
            effective_from=date.today() - timedelta(days=30),
            effective_to=date.today() + timedelta(days=30),
            is_current=True
        )
        
        # Base URLs
        self.list_by_date_url = '/api/service_attendance/attendance-records/list-by-date/'
        self.manual_attendance_url = '/api/service_attendance/attendance-records/manual-attendance/'
        self.bulk_attendance_url = '/api/service_attendance/attendance-records/bulk-manual-attendance/'
        self.sync_biotime_url = '/api/service_attendance/attendance-records/sync-biotime/'
        self.monthly_report_url = '/api/service_attendance/attendance-records/employee-monthly-report/'
    
    def test_list_by_date_success(self):
        """Test listing attendance records by date"""
        # Create test attendance record
        test_date = date.today()
        AttendanceRecord.objects.create(
            employee=self.employee1,
            date=test_date,
            check_in_time=datetime.combine(test_date, datetime.strptime('09:00:00', '%H:%M:%S').time()),
            check_out_time=datetime.combine(test_date, datetime.strptime('18:00:00', '%H:%M:%S').time()),
            status='present'
        )
        
        response = self.client.get(self.list_by_date_url, {
            'date': test_date.strftime('%Y-%m-%d'),
            'company_id': self.company.id
        })
        
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data['total_records'], 1)
        self.assertEqual(len(response.data['attendance_records']), 1)
        self.assertIn('is_holiday', response.data)
    
    def test_list_by_date_missing_date(self):
        """Test list_by_date without date parameter"""
        response = self.client.get(self.list_by_date_url)
        
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn('Date parameter is required', response.data['detail'])
    
    def test_list_by_date_invalid_date_format(self):
        """Test list_by_date with invalid date format"""
        response = self.client.get(self.list_by_date_url, {
            'date': '2024/01/01'  # Wrong format
        })
        
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn('Invalid date format', response.data['detail'])
    
    def test_list_by_date_with_filters(self):
        """Test list_by_date with various filters"""
        test_date = date.today()
        # Create multiple attendance records
        AttendanceRecord.objects.create(
            employee=self.employee1,
            date=test_date,
            check_in_time=datetime.now(),
            status='present'
        )
        AttendanceRecord.objects.create(
            employee=self.employee2,
            date=test_date,
            check_in_time=datetime.now(),
            status='late'
        )
        
        # Test with employee filter
        response = self.client.get(self.list_by_date_url, {
            'date': test_date.strftime('%Y-%m-%d'),
            'employee_id': 'TC001'
        })
        self.assertEqual(response.data['total_records'], 1)
        
        # Test with status filter
        response = self.client.get(self.list_by_date_url, {
            'date': test_date.strftime('%Y-%m-%d'),
            'status': 'late'
        })
        self.assertEqual(response.data['total_records'], 1)
    
    def test_create_manual_attendance_success(self):
        """Test creating manual attendance successfully"""
        test_date = date.today()
        data = {
            'employee_id': 'TC001',
            'date': test_date.strftime('%Y-%m-%d'),
            'check_in_time': f"{test_date.strftime('%Y-%m-%d')} 09:00:00",
            'check_out_time': f"{test_date.strftime('%Y-%m-%d')} 18:00:00",
            'status': 'present',
            'check_in_location': 'Main Office',
            'check_out_location': 'Main Office',
            'notes': 'Manual entry test'
        }
        
        response = self.client.post(self.manual_attendance_url, data, format='json')
        
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        self.assertIn('Attendance created successfully', response.data['message'])
        self.assertEqual(response.data['attendance_record']['workhours'], '8.00')  # 9 hours - 1 hour break
    
    def test_create_manual_attendance_missing_employee_id(self):
        """Test manual attendance without employee ID"""
        data = {
            'date': date.today().strftime('%Y-%m-%d'),
            'check_in_time': '2024-01-01 09:00:00'
        }
        
        response = self.client.post(self.manual_attendance_url, data, format='json')
        
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn('Employee ID is required', response.data['error'])
    
    def test_create_manual_attendance_invalid_employee(self):
        """Test manual attendance with non-existent employee"""
        test_date = date.today()
        data = {
            'employee_id': 'INVALID001',
            'date': test_date.strftime('%Y-%m-%d'),
            'check_in_time': f"{test_date.strftime('%Y-%m-%d')} 09:00:00",
            'check_in_location': 'Main Office',
            'check_out_location': 'Main Office'
        }
        
        response = self.client.post(self.manual_attendance_url, data, format='json')
        
        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)
        self.assertIn('not found', response.data['detail'])
    
    def test_create_manual_attendance_checkout_before_checkin(self):
        """Test manual attendance with check-out before check-in"""
        test_date = date.today()
        data = {
            'employee_id': 'TC001',
            'date': test_date.strftime('%Y-%m-%d'),
            'check_in_time': f"{test_date.strftime('%Y-%m-%d')} 18:00:00",
            'check_out_time': f"{test_date.strftime('%Y-%m-%d')} 09:00:00",  # Before check-in
            'check_in_location': 'Main Office',
            'check_out_location': 'Main Office'
        }
        
        response = self.client.post(self.manual_attendance_url, data, format='json')
        
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn('Check-out time must be after check-in time', response.data['error'])
    
    def test_create_bulk_manual_attendance_success(self):
        """Test bulk manual attendance creation"""
        test_date = date.today()
        data = {
            'attendance_records': [
                {
                    'employee_id': 'TC001',
                    'date': test_date.strftime('%Y-%m-%d'),
                    'check_in_time': '09:00:00',
                    'check_out_time': '18:00:00',
                    'status': 'present'
                },
                {
                    'employee_id': 'TC002',
                    'date': test_date.strftime('%Y-%m-%d'),
                    'check_in_time': '09:30:00',
                    'check_out_time': '18:30:00',
                    'status': 'late'
                }
            ]
        }
        
        response = self.client.post(self.bulk_attendance_url, data, format='json')
        
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data['summary']['created_count'], 2)
        self.assertEqual(response.data['summary']['error_count'], 0)
    
    def test_create_bulk_manual_attendance_with_errors(self):
        """Test bulk attendance with some invalid records"""
        test_date = date.today()
        data = {
            'attendance_records': [
                {
                    'employee_id': 'TC001',
                    'date': test_date.strftime('%Y-%m-%d'),
                    'check_in_time': '09:00:00',
                    'check_out_time': '18:00:00'
                },
                {
                    'employee_id': 'INVALID001',  # Invalid employee
                    'date': test_date.strftime('%Y-%m-%d'),
                    'check_in_time': '09:00:00'
                }
            ]
        }
        
        response = self.client.post(self.bulk_attendance_url, data, format='json')
        
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data['summary']['created_count'], 1)
        self.assertEqual(response.data['summary']['error_count'], 1)
        self.assertEqual(len(response.data['errors']), 1)
    
    @patch('attendance.biotime_service.BiotimeService.process_attendance_for_date')
    def test_sync_from_biotime_success(self, mock_biotime):
        """Test syncing from BioTime"""
        mock_biotime.return_value = {
            'success': True,
            'processed_count': 5,
            'error_count': 0
        }
        
        data = {
            'date': date.today().strftime('%Y-%m-%d'),
            'company_id': self.company.id
        }
        
        response = self.client.post(self.sync_biotime_url, data, format='json')
        print(response.data)
        
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertTrue(response.data['success'])
        self.assertEqual(response.data['processed_count'], 5)
        mock_biotime.assert_called_once()
    
    @patch('attendance.biotime_service.BiotimeService.process_attendance_for_date')
    def test_sync_from_biotime_missing_date(self, mock_biotime):
        """Test sync without date parameter"""
        data = {'company_id': self.company.id}
        
        response = self.client.post(self.sync_biotime_url, data, format='json')
        
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn('Date parameter is required', response.data['detail'])
        mock_biotime.assert_not_called()
    
    def test_update_attendance_status_success(self):
        """Test updating attendance status"""
        # Create attendance record
        attendance = AttendanceRecord.objects.create(
            employee=self.employee1,
            date=date.today(),
            check_in_time=datetime.now(),
            status='present'
        )
        
        url = f'/api/service_attendance/attendance-records/{attendance.id}/update-status/'
        data = {
            'status': 'late',
            'notes': 'Updated due to late arrival'
        }
        
        response = self.client.patch(url, data, format='json')
        
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data['status'], 'late')
        
        # Verify the record was updated
        attendance.refresh_from_db()
        self.assertEqual(attendance.status, 'late')
        self.assertIn('Updated due to late arrival', attendance.notes)
    
    def test_update_attendance_status_invalid(self):
        """Test updating with invalid status"""
        attendance = AttendanceRecord.objects.create(
            employee=self.employee1,
            date=date.today(),
            check_in_time=datetime.now(),
            status='present'
        )
        
        url = f'/api/service_attendance/attendance-records/{attendance.id}/update-status/'
        data = {'status': 'invalid_status'}
        
        response = self.client.patch(url, data, format='json')
        
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn('Invalid status', response.data['detail'])
    
    def test_employee_monthly_report_success(self):
        """Test employee monthly report generation"""
        # Create attendance records for current month
        today = date.today()
        month_start = date(today.year, today.month, 1)
        
        # Create various attendance records
        for i in range(5):
            AttendanceRecord.objects.create(
                employee=self.employee1,
                date=month_start + timedelta(days=i),
                check_in_time=datetime.now(),
                status='present' if i < 3 else 'late'
            )
        
        response = self.client.get(self.monthly_report_url, {
            'employee_id': 'TC001',
            'month': today.strftime('%Y-%m')
        })
        
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data['summary']['present_days'], 3)
        self.assertEqual(response.data['summary']['late_days'], 2)
        self.assertEqual(len(response.data['attendance_records']), 5)
    
    def test_employee_monthly_report_missing_params(self):
        """Test monthly report without required parameters"""
        response = self.client.get(self.monthly_report_url, {
            'employee_id': 'TC001'
            # Missing month parameter
        })
        
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn('employee_id and month are required', response.data['detail'])
    
    def test_employee_monthly_report_invalid_month_format(self):
        """Test monthly report with invalid month format"""
        response = self.client.get(self.monthly_report_url, {
            'employee_id': 'TC001',
            'month': '2024/01'  # Wrong format
        })
        
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn('Invalid month format', response.data['detail'])
    
    def test_holiday_integration(self):
        """Test holiday detection in list_by_date"""
        # Create a holiday
        holiday_date = date.today()
        Holiday.objects.create(
            company=self.company,
            name='Test Holiday',
            date=holiday_date
        )
        
        response = self.client.get(self.list_by_date_url, {
            'date': holiday_date.strftime('%Y-%m-%d'),
            'company_id': self.company.id
        })
        
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertTrue(response.data['is_holiday'])
        self.assertEqual(response.data['holiday_name'], 'Test Holiday')
    
    def test_crud_log_creation(self):
        """Test that CRUD logs are created for actions"""
        initial_log_count = CRUDLog.objects.count()
        
        # Perform an action that should create a log
        self.client.get(self.list_by_date_url, {
            'date': date.today().strftime('%Y-%m-%d')
        })
        
        # Verify log was created
        self.assertEqual(CRUDLog.objects.count(), initial_log_count + 1)
        
        latest_log = CRUDLog.objects.latest('timestamp')
        self.assertEqual(latest_log.action, 'READ')
        self.assertEqual(latest_log.model_name, 'AttendanceRecord')
    
    def test_overtime_calculation(self):
        """Test overtime hours calculation"""
        test_date = date.today()
        data = {
            'employee_id': 'TC001',
            'date': test_date.strftime('%Y-%m-%d'),
            'check_in_time': f"{test_date.strftime('%Y-%m-%d')} 09:00:00",
            'check_out_time': f"{test_date.strftime('%Y-%m-%d')} 21:00:00",  # 12 hours
            'check_in_location': 'Main Office',
            'check_out_location': 'Main Office'
        }
        
        response = self.client.post(self.manual_attendance_url, data, format='json')
        
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        # 12 hours - 1 hour break = 11 hours worked
        # Standard hours = 8, so overtime = 3 hours
        self.assertEqual(response.data['attendance_record']['workhours'], '11.00')
        self.assertEqual(response.data['attendance_record']['overtime_hours'], '3.00')

