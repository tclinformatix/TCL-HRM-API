from django.test import TestCase
from django.urls import reverse
from rest_framework import status
from rest_framework.test import APIClient
from decimal import Decimal

from attendance.models import AttendanceSettings, Company
from business_company.models import Company,CompanyGroup,Industry

class AttendanceSettingsViewSetTests(TestCase):
    def setUp(self):
        # Create test client
        self.client = APIClient()
        
        # Create test company group
        self.company_group = CompanyGroup.objects.create(
            name="Test Group",
            description="A test company group"
        )
        
        # Create test industry
        self.industry = Industry.objects.create(
            name="IT Services",
            description="Information Technology Services"
        )
        
        # Create test company
        self.company = Company.objects.create(
            name="Test Company",
            legal_name="Test Company Ltd.",
            trading_name="TestCo",
            short_name="TC",
            employee_id_prefix="TCL",
            company_type="LLC",
            registration_number="REG12345",
            tax_id="TAX98765",
            company_group=self.company_group,
            is_parent_company=False,
            email="info@testcompany.com",
            phone="123-456-7890",
            website="https://www.testcompany.com",
            address_line1="123 Test Street",
            city="Test City",
            state_province="Test State",
            postal_code="12345",
            country="US",
            description="A test company",
            founded_date="2010-01-01",
            status="ACTIVE"
        )
        
        # Add industry to company
        self.company.industries.add(self.industry)
        
        # Create another company for testing "already exists" validation
        self.company2 = Company.objects.create(
            name="Second Company",
            legal_name="Second Company Inc.",
            trading_name="SecondCo",
            short_name="SC",
            employee_id_prefix="SCL",
            company_type="INC",
            email="info@secondcompany.com",
            status="ACTIVE"
        )
        
        # Create test attendance settings
        self.attendance_settings = AttendanceSettings.objects.create(
            company=self.company,
            tracking_methods=['biometric', 'mobile'],
            working_days=['monday', 'tuesday', 'wednesday', 'thursday', 'friday'],
            standard_work_hours=Decimal('8.00'),
            grace_period_minutes=15,
            overtime_enabled=True,
            geolocation_required=False
        )
        
        # URL patterns - Corrected to match router with basename='attendance-settings'
        self.list_url = reverse('attendance-settings-get-attendance-settings')
        self.detail_url = reverse('attendance-settings-detail', kwargs={'pk': self.attendance_settings.id})
        self.create_url = reverse('attendance-settings-create-attendance-settings')
        self.update_url = reverse('attendance-settings-update-by-company', kwargs={'company_id': str(self.company.id)})
        self.delete_url = reverse('attendance-settings-delete-by-company', kwargs={'company_id': str(self.company.id)})
    
    def test_get_attendance_settings(self):
        """Test retrieving all attendance settings."""
        response = self.client.get(self.list_url)
        
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(len(response.data), 1)
        self.assertEqual(response.data[0]['standard_work_hours'], '8.00')
    
    def test_get_attendance_settings_by_id(self):
        """Test retrieving a specific attendance settings."""
        # Using the default detail URL that DRF router generates
        response = self.client.get(self.detail_url)
        
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data['standard_work_hours'], '8.00')
        self.assertEqual(response.data['grace_period_minutes'], 15)
    
    def test_create_attendance_settings(self):
        """Test creating new attendance settings."""
        data = {
            'company': self.company2.id,
            'tracking_methods': ['card', 'mobile'],
            'working_days': ['monday', 'tuesday', 'wednesday'],
            'standard_work_hours': '7.50',
            'grace_period_minutes': 10,
            'overtime_enabled': False,
            'geolocation_required': True
        }
        
        response = self.client.post(self.create_url, data, format='json')
        
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        self.assertEqual(response.data['standard_work_hours'], '7.50')
        self.assertEqual(response.data['grace_period_minutes'], 10)
        
        # Verify new settings were created
        self.assertEqual(AttendanceSettings.objects.count(), 2)
        
        # Verify OneToOne relationship works correctly
        new_settings = AttendanceSettings.objects.get(company=self.company2)
        self.assertEqual(new_settings.standard_work_hours, Decimal('7.50'))
        
        # Verify relationship from company side
        self.assertEqual(self.company2.attendance_settings, new_settings)
    
    def test_create_duplicate_settings(self):
        """Test creating settings for a company that already has settings."""
        data = {
            'company': self.company.id,  # Company already has settings
            'tracking_methods': ['manual'],
            'working_days': ['monday', 'friday'],
            'standard_work_hours': '6.00',
            'grace_period_minutes': 5,
            'overtime_enabled': True,
            'geolocation_required': True
        }
        
        response = self.client.post(self.create_url, data, format='json')
        
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn('already exist', response.data['detail'])
        
        # Verify no new settings were created
        self.assertEqual(AttendanceSettings.objects.count(), 1)
    
    def test_update_by_company(self):
        """Test updating settings by company ID."""
        data = {
            'standard_work_hours': '9.00',
            'grace_period_minutes': 20,
            'working_days': ['monday', 'tuesday', 'wednesday', 'thursday']
        }
        
        response = self.client.patch(self.update_url, data, format='json')
        
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data['standard_work_hours'], '9.00')
        self.assertEqual(response.data['grace_period_minutes'], 20)
        
        # Verify settings were updated
        updated_settings = AttendanceSettings.objects.get(id=self.attendance_settings.id)
        self.assertEqual(updated_settings.standard_work_hours, Decimal('9.00'))
        self.assertEqual(updated_settings.grace_period_minutes, 20)
        
        # Check working days without considering order
        self.assertCountEqual(updated_settings.working_days, 
                        ['monday', 'tuesday', 'wednesday', 'thursday'])
        
        # Verify company relationship is maintained
        self.assertEqual(updated_settings.company, self.company)
    
    def test_update_nonexistent_company(self):
        """Test updating settings for a nonexistent company."""
        nonexistent_id = 999  # Assuming this ID doesn't exist
        url = reverse('attendance-settings-update-by-company', kwargs={'company_id': str(nonexistent_id)})
        
        data = {
            'standard_work_hours': '10.00',
            'grace_period_minutes': 30
        }
        
        response = self.client.patch(url, data, format='json')
        
        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)
    
    def test_delete_by_company(self):
        """Test deleting settings by company ID."""
        response = self.client.delete(self.delete_url)
        
        self.assertEqual(response.status_code, status.HTTP_204_NO_CONTENT)
        
        # Verify settings were deleted
        self.assertEqual(AttendanceSettings.objects.count(), 0)
        
        # Check if company still exists after deleting settings
        company_exists = Company.objects.filter(id=self.company.id).exists()
        self.assertTrue(company_exists, "Company should not be deleted when attendance settings are deleted")
    
    def test_delete_nonexistent_company(self):
        """Test deleting settings for a nonexistent company."""
        nonexistent_id = 999  # Assuming this ID doesn't exist
        url = reverse('attendance-settings-delete-by-company', kwargs={'company_id': str(nonexistent_id)})
        
        response = self.client.delete(url)
        
        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)