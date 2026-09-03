from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse
from rest_framework import status
from rest_framework.test import APIClient
from datetime import date, timedelta, time

from employee.models import EmployeeWorkSchedule, EmployeeBasicInformation
from attendance.models import WorkShift


class EmployeeWorkScheduleViewSetTests(TestCase):
    def setUp(self):
        # The client was never authenticated, so every case here asserted against a
        # 401 it never inspected. Superuser for the same reason as the payroll and
        # employee-CRUD suites: @require_permission short-circuits on is_superuser,
        # so these test the endpoints rather than the permission matrix.
        self.user = get_user_model().objects.create_superuser(
            username='schedule_admin',
            password='testpass123',
            email='schedule@example.com',
        )
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)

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

    def test_create_overlapping_schedule(self):
        """Test creating an overlapping schedule for an employee."""
        url = reverse('employee-schedule-create', kwargs={'employee_code': self.employee.employee_id})
        
        today = date.today()
        data = {
            'workshift': self.workshift.id,
            'effective_from': str(today),  
            'effective_to': str(today + timedelta(days=10)),
            'is_current': True
        }
        
        response = self.client.post(url, data, format='json')
        

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        

        self.assertEqual(EmployeeWorkSchedule.objects.count(), 1)
        
    def test_update_employee_schedule(self):
        """Test updating a schedule for an employee."""
        url = reverse('employee-schedule-update-by-employee', kwargs={'employee_code': self.employee.employee_id})
            
        data = {
                'workshift': self.workshift.id,
                'effective_to': date.today() + timedelta(days=45)  # Extend end date
            }
            
        # PUT, not PATCH: employee/urls.py maps this route to {'put': ...} only, so a
        # PATCH is a 405. (The handler itself builds its serializer with partial=True,
        # so the verb and the semantics disagree — but the route is the contract.)
        response = self.client.put(url, data, format='json')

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
    
    