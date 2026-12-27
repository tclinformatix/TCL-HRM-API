from django.test import TestCase
from django.contrib.auth import get_user_model
from django.utils import timezone
from decimal import Decimal
from datetime import date
from service_payroll.models import OvertimeType, OvertimeRecord, PayPeriod
from business_company.models import Company, CompanyLocation, CompanyDepartment
from employee.models import EmployeeBasicInformation

User = get_user_model()


class OvertimeModelTestCase(TestCase):
    """Test cases for Overtime models"""
    
    def setUp(self):
        self.company = Company.objects.create(
            name='Test Company',
            short_name='TC',
            company_type='LLC'
        )
        
        self.location = CompanyLocation.objects.create(
            company=self.company,
            name='Main Office',
            location_type='HQ',
            location_id_prefix=100,
            address_line1='123 Test St',
            city='Test City',
            country='US'
        )
        
        self.department = CompanyDepartment.objects.create(
            company=self.company,
            location=self.location,
            name='Engineering'
        )
        
        self.employee = EmployeeBasicInformation.objects.create(
            employee_id='TC001',
            employee_first_name='John',
            employee_last_name='Doe',
            employee_company=self.company,
            employee_working_location=self.location,
            employee_department=self.department,
            employee_joining_date=date.today()
        )
        
        self.pay_period = PayPeriod.objects.create(
            company=self.company,
            period_name='January 2025',
            start_date=date(2025, 1, 1),
            end_date=date(2025, 1, 31),
            payment_date=date(2025, 2, 5)
        )
        
        self.overtime_type = OvertimeType.objects.create(
            company=self.company,
            overtime_name='Regular Overtime',
            overtime_code='REG_OT',
            calculation_type='HOURLY',
            rate_multiplier=Decimal('1.50')
        )
    
    def test_overtime_type_str(self):
        """Test OvertimeType string representation"""
        expected = f"{self.company.name} - {self.overtime_type.overtime_name}"
        self.assertEqual(str(self.overtime_type), expected)
    
    def test_overtime_record_str(self):
        """Test OvertimeRecord string representation"""
        record = OvertimeRecord.objects.create(
            employee=self.employee,
            overtime_type=self.overtime_type,
            pay_period=self.pay_period,
            overtime_date=date.today(),
            hours_worked=Decimal('3.0'),
            hourly_rate=Decimal('20.00')
        )
        
        expected = f"{self.employee.employee_id} - {self.overtime_type.overtime_name} - {record.overtime_date}"
        self.assertEqual(str(record), expected)
    
    def test_overtime_record_total_calculation(self):
        """Test automatic total amount calculation"""
        record = OvertimeRecord.objects.create(
            employee=self.employee,
            overtime_type=self.overtime_type,
            pay_period=self.pay_period,
            overtime_date=date.today(),
            hours_worked=Decimal('4.0'),
            hourly_rate=Decimal('25.00')
        )
        
        expected_total = Decimal('4.0') * Decimal('25.00') * Decimal('1.50')
        self.assertEqual(record.total_amount, expected_total)
    
    def test_overtime_type_unique_constraint(self):
        """Test unique constraint on company and overtime_code"""
        with self.assertRaises(Exception):
            OvertimeType.objects.create(
                company=self.company,
                overtime_name='Another Overtime',
                overtime_code='REG_OT',  # Duplicate code
                calculation_type='DAILY',
                rate_multiplier=Decimal('2.00')
            )
