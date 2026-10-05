"""
Department and designation delete guards: a record with employees assigned
cannot be deleted (the FK on the employee is CASCADE, so deleting would
silently remove the employees too).
"""
from django.contrib.auth import get_user_model
from rest_framework import status
from rest_framework.test import APITestCase

from business_company.models import (
    Company,
    CompanyDepartment,
    CompanyLocation,
    DepartmentType,
    Designation,
)
from employee.models import EmployeeBasicInformation

User = get_user_model()


class DepartmentDesignationDeleteGuardTest(APITestCase):
    def setUp(self):
        self.client.force_authenticate(
            user=User.objects.create_superuser(
                username='delete_guard_admin', password='testpassword123', email='dg@test.com'
            )
        )
        self.company = Company.objects.create(name='Guard Co', short_name='GC', status='ACTIVE')
        self.location = CompanyLocation.objects.create(
            company=self.company, name='HQ', location_type='HQ', location_id_prefix=1,
            address_line1='1 St', city='Dhaka', country='BD',
        )
        dept_type = DepartmentType.objects.create(company=self.company, department_type='Operations')
        self.department = CompanyDepartment.objects.create(
            company=self.company, name='Engineering',
            location=self.location, department_id_prefix='10',
        )
        self.department.department_type.set([dept_type])
        self.designation = Designation.objects.create(company=self.company, title='Engineer')

    def employee(self, **kwargs):
        return EmployeeBasicInformation.objects.create(
            employee_id='EMP001', employee_first_name='Test', employee_last_name='Person',
            employee_company=self.company, employee_working_location=self.location,
            employee_status='Active', **kwargs,
        )

    def delete_department(self):
        return self.client.delete(f'/api/business_company/company-department/{self.department.pk}/delete/')

    def delete_designation(self):
        return self.client.delete(f'/api/business_company/company-designation/{self.designation.pk}/delete/')

    def test_department_with_employee_is_blocked(self):
        self.employee(employee_department=self.department)
        response = self.delete_department()
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn('employees are assigned', str(response.data))
        self.assertTrue(CompanyDepartment.objects.filter(pk=self.department.pk).exists())
        self.assertTrue(EmployeeBasicInformation.objects.filter(pk='EMP001').exists())

    def test_empty_department_is_deleted(self):
        self.assertEqual(self.delete_department().status_code, status.HTTP_200_OK)
        self.assertFalse(CompanyDepartment.objects.filter(pk=self.department.pk).exists())

    def test_designation_with_employee_is_blocked(self):
        self.employee(employee_designation=self.designation)
        response = self.delete_designation()
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn('employees are assigned', str(response.data))
        self.assertTrue(Designation.objects.filter(pk=self.designation.pk).exists())
        self.assertTrue(EmployeeBasicInformation.objects.filter(pk='EMP001').exists())

    def test_empty_designation_is_deleted(self):
        self.assertIn(self.delete_designation().status_code, (status.HTTP_200_OK, status.HTTP_204_NO_CONTENT))
        self.assertFalse(Designation.objects.filter(pk=self.designation.pk).exists())
