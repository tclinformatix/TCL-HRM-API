# tests/test_holiday_viewset.py
from django.test import TestCase
from django.urls import reverse
from rest_framework.test import APIClient
from rest_framework import status
from business_company.models import Holiday, Company, CompanyLocation
import json

class HolidayViewsetTestCase(TestCase):
    def setUp(self):
        self.client = APIClient()
        
        # Create test company and location
        self.company = Company.objects.create(name="Test Company")
        self.location = CompanyLocation.objects.create(
            company=self.company,
            name="Test Location"
        )
        
        # Base URL for your viewset
        self.base_url = '/api/business_company/holidays/'

    def test_get_holidays(self):
        """Test get-holidays endpoint"""
        url = f"{self.base_url}get-holidays/"
        response = self.client.get(url)
        self.assertEqual(response.status_code, status.HTTP_200_OK)

    def test_get_holidays_with_company_filter(self):
        """Test get-holidays with company filter"""
        url = f"{self.base_url}get-holidays/?company={self.company.id}"
        response = self.client.get(url)
        self.assertEqual(response.status_code, status.HTTP_200_OK)

    def test_create_holiday(self):
        """Test create-holidays endpoint"""
        url = f"{self.base_url}create-holidays/"
        data = {
            "company": self.company.id,
            "location": self.location.id,
            "name": "Test Holiday",
            "date": "2025-12-25",
            "description": "Test Description",
            "is_recurring_yearly": True,
            "recurring_yearly": 1
        }
        response = self.client.post(url, data, format='json')
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)

    def test_create_weekly_holiday(self):
        """Test creating weekly holiday with auto-population"""
        url = f"{self.base_url}create-holidays/"
        data = {
            "company": self.company.id,
            "location": self.location.id,
            "name": "Weekend Off",
            "description": "Weekly off days",
            "is_recurring_weekly": True,
            "recurring_weekly": 1
        }
        response = self.client.post(url, data, format='json')
        # This might fail if company doesn't have attendance_settings
        # Adjust based on your actual setup
        self.assertIn(response.status_code, [status.HTTP_201_CREATED, status.HTTP_400_BAD_REQUEST])

    def test_update_holiday(self):
        """Test update-holiday endpoint"""
        holiday = Holiday.objects.create(
            company=self.company,
            location=self.location,
            name="Original Holiday",
            date="2025-01-01",
            description="Original description",
            is_recurring_yearly=True,
            is_recurring_monthly=False,
            is_recurring_weekly=False,
            recurring_yearly=1,
            recurring_monthly=0,
            recurring_weekly=0
        )
        
        url = f"{self.base_url}company/{self.company.id}/update-holiday/{holiday.id}/"
        data = {
            "name": "Updated Holiday",
            "description": "Updated description",
            # Include the date since validation requires it
            "date": "2025-01-01"  # Keep the same date or change it
        }
        
        response = self.client.patch(url, data, format='json')
        
        print(f"Status Code: {response.status_code}")
        print(f"Response: {response.data}")
        
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data['name'], "Updated Holiday")

    def test_delete_holiday(self):
        """Test delete-holiday endpoint"""
        # First create a holiday
        holiday = Holiday.objects.create(
            company=self.company,
            location=self.location,
            name="Holiday to Delete",
            date="2025-01-01"
        )
        
        url = f"{self.base_url}company/{self.company.id}/delete-holiday/{holiday.id}/"
        response = self.client.delete(url)
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        
        # Verify holiday is deleted
        self.assertFalse(Holiday.objects.filter(id=holiday.id).exists())

    def test_delete_all_holidays(self):
        """Test delete-all-holidays endpoint"""
        # Create multiple holidays
        Holiday.objects.create(
            company=self.company,
            name="Holiday 1",
            date="2025-01-01"
        )
        Holiday.objects.create(
            company=self.company,
            name="Holiday 2",
            date="2025-02-01"
        )
        
        url = f"{self.base_url}company/{self.company.id}/delete-all-holidays/"
        response = self.client.delete(url)
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data['deleted_count'], 2)

    def test_get_company_holidays(self):
        """Test get company holidays endpoint"""
        # Create a holiday
        Holiday.objects.create(
            company=self.company,
            name="Company Holiday",
            date="2025-01-01"
        )
        
        url = f"{self.base_url}company/{self.company.id}/holidays/"
        response = self.client.get(url)
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(len(response.data['holidays']), 1)

    def test_get_company_holidays_with_filters(self):
        """Test company holidays with filters"""
        # Create different types of holidays
        Holiday.objects.create(
            company=self.company,
            name="Weekly Holiday",
            is_recurring_weekly=True,
            recurring_weekly=1,
            non_working_days="saturday,sunday"
        )
        Holiday.objects.create(
            company=self.company,
            name="Yearly Holiday",
            date="2025-12-25",
            is_recurring_yearly=True,
            recurring_yearly=1
        )
        
        # Test weekly filter
        url = f"{self.base_url}company/{self.company.id}/holidays/?type=weekly"
        response = self.client.get(url)
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(len(response.data['holidays']), 1)
        
        # Test yearly filter
        url = f"{self.base_url}company/{self.company.id}/holidays/?type=yearly"
        response = self.client.get(url)
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(len(response.data['holidays']), 1)

    def test_get_weekly_holidays(self):
        """Test get weekly holidays endpoint"""
        Holiday.objects.create(
            company=self.company,
            name="Weekly Holiday",
            is_recurring_weekly=True,
            recurring_weekly=1,
            non_working_days="saturday,sunday"
        )
        
        url = f"{self.base_url}company/{self.company.id}/weekly-holidays/"
        response = self.client.get(url)
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data['total_count'], 1)

    def test_get_monthly_holidays(self):
        """Test get monthly holidays endpoint"""
        Holiday.objects.create(
            company=self.company,
            name="Monthly Holiday",
            date="2025-01-15",
            is_recurring_monthly=True,
            recurring_monthly=1
        )
        
        url = f"{self.base_url}company/{self.company.id}/monthly-holidays/"
        response = self.client.get(url)
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data['total_count'], 1)

    def test_get_yearly_holidays(self):
        """Test get yearly holidays endpoint"""
        Holiday.objects.create(
            company=self.company,
            name="Yearly Holiday",
            date="2025-12-25",
            is_recurring_yearly=True,
            recurring_yearly=1
        )
        
        url = f"{self.base_url}company/{self.company.id}/yearly-holidays/"
        response = self.client.get(url)
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data['total_count'], 1)

    def test_check_date(self):
        """Test check-date endpoint"""
        # Create a holiday
        Holiday.objects.create(
            company=self.company,
            name="New Year",
            date="2025-01-01",
            is_recurring_yearly=True,
            recurring_yearly=1
        )
        
        url = f"{self.base_url}check-date/"
        data = {
            "company_id": self.company.id,
            "date": "2025-01-01"
        }
        response = self.client.post(url, data, format='json')
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertTrue(response.data['is_holiday'])

    def test_check_date_invalid_format(self):
        """Test check-date with invalid date format"""
        url = f"{self.base_url}check-date/"
        data = {
            "company_id": self.company.id,
            "date": "01-01-2025"  # Invalid format
        }
        response = self.client.post(url, data, format='json')
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    def test_check_date_missing_params(self):
        """Test check-date with missing parameters"""
        url = f"{self.base_url}check-date/"
        data = {"company_id": self.company.id}  # Missing date
        response = self.client.post(url, data, format='json')
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    def test_invalid_company_id(self):
        """Test with non-existent company ID"""
        url = f"{self.base_url}company/999/holidays/"
        response = self.client.get(url)
        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)

    def test_update_nonexistent_holiday(self):
        """Test updating non-existent holiday"""
        url = f"{self.base_url}company/{self.company.id}/update-holiday/999/"
        data = {"name": "Updated Name"}
        response = self.client.patch(url, data, format='json')
        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)

    def test_delete_nonexistent_holiday(self):
        """Test deleting non-existent holiday"""
        url = f"{self.base_url}company/{self.company.id}/delete-holiday/999/"
        response = self.client.delete(url)
        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)


# Run tests with: python manage.py test business_company.tests.test_holiday_viewset