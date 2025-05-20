from django.test import TestCase
from django.urls import reverse
from rest_framework import status
from rest_framework.test import APIClient
from datetime import date, timedelta, time
import django.utils.timezone

from .models import EmployeeWorkSchedule, EmployeeBasicInformation
from attendance.models import WorkShift


class EmployeeWorkScheduleViewSetTests(TestCase):
    def setUp(self):
        # Create test client
        self.client = APIClient()
        
        # Create test data - employee
        self.employee = EmployeeBasicInformation.objects.create(
            employee_id="TCL10097",
            employee_first_name="John",
            employee_middle_name="",
            employee_last_name="Doe"
        )
        
        # Create test data - workshift with required fields
        self.workshift = WorkShift.objects.create(
            name="Evening",
            start_time=time(16, 0),  # 4:00 PM
            end_time=time(0, 0),    # 12:00 AM
            break_duration_minutes=30,
            # Add any other required fields here
            flexible_hours=False,
            grace_period_minutes=15,
            is_night_shift=True
        )
        
        # Create test data - work schedule
        today = date.today()
        self.work_schedule = EmployeeWorkSchedule.objects.create(
            employee=self.employee,
            workshift=self.workshift,
            effective_from=today - timedelta(days=5),
            effective_to=today + timedelta(days=25),
            is_current=True
        )
    
    def test_get_current_schedule(self):
        """Test retrieving current schedule for an employee."""
        url = reverse('employee-current-schedule', kwargs={'employee_code': self.employee.employee_id})
        response = self.client.get(url)
        
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data['employee'], self.employee.employee_id)
        self.assertEqual(response.data['workshift'], self.workshift.id)
    
    def test_create_employee_schedule(self):
        """Test creating a schedule for an employee."""
        url = reverse('employee-schedule-create-by-employee', kwargs={'employee_code': self.employee.employee_id})
        
        today = date.today()
        data = {
            'workshift': self.workshift.id,
            'effective_from': today + timedelta(days=30),  # Future date (after current schedule)
            'effective_to': today + timedelta(days=60),
            'is_current': False
        }
        
        response = self.client.post(url, data, format='json')
        
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        self.assertEqual(response.data['employee'], self.employee.employee_id)
        self.assertEqual(response.data['workshift'], self.workshift.id)
        
        # Verify a new schedule was created
        self.assertEqual(EmployeeWorkSchedule.objects.count(), 2)
    
    def test_update_employee_schedule(self):
        """Test updating a schedule for an employee."""
        url = reverse('employee-schedule-update-by-employee', kwargs={'employee_code': self.employee.employee_id})
        
        data = {
            'workshift': self.workshift.id,
            'effective_to': date.today() + timedelta(days=45)  # Extend end date
        }
        
        response = self.client.patch(url, data, format='json')
        
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data['effective_to'], str(date.today() + timedelta(days=45)))
        
        # Verify the schedule was updated
        updated_schedule = EmployeeWorkSchedule.objects.get(id=self.work_schedule.id)
        self.assertEqual(str(updated_schedule.effective_to), str(date.today() + timedelta(days=45)))
    
    def test_delete_employee_schedule(self):
        """Test deleting a schedule for an employee."""
        url = reverse('employee-schedule-delete-by-employee', kwargs={'employee_code': self.employee.employee_id})
        
        response = self.client.delete(url)
        
        self.assertEqual(response.status_code, status.HTTP_204_NO_CONTENT)
        
        # Verify the schedule was deleted
        self.assertEqual(EmployeeWorkSchedule.objects.count(), 0)
    
    def test_get_nonexistent_employee_schedule(self):
        """Test retrieving schedule for nonexistent employee."""
        url = reverse('employee-current-schedule', kwargs={'employee_code': 'NONEXISTENT'})
        response = self.client.get(url)
        
        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)
    
    def test_create_overlapping_schedule(self):
        """Test creating an overlapping schedule for an employee."""
        url = reverse('employee-schedule-create-by-employee', kwargs={'employee_code': self.employee.employee_id})
        
        today = date.today()
        data = {
            'workshift': self.workshift.id,
            'effective_from': today,  # Overlaps with existing schedule
            'effective_to': today + timedelta(days=10),
            'is_current': True
        }
        
        response = self.client.post(url, data, format='json')
        
        # Should fail validation due to overlap
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        
        # Verify no new schedule was created
        self.assertEqual(EmployeeWorkSchedule.objects.count(), 1)