from django.test import TestCase
from django.contrib.auth import get_user_model
from rest_framework.test import APITestCase
from rest_framework import status
from decimal import Decimal
from django.utils import timezone
from datetime import date, timedelta

from audit.models import CRUDLog
from business_company.models import Company
from service_payroll.models import TaxBracket
from service_payroll.serializers import TaxBracketSerializer
from service_payroll.tax_utils import TaxCalculationService

User = get_user_model()


class TaxBracketModelTestCase(TestCase):
    """Test cases for TaxBracket model"""
    
    def setUp(self):
        self.company = Company.objects.create(
            name='Test Company',
            short_name='TC',
            company_type='LLC',
            email='test@company.com',
            status='ACTIVE'
        )
    
    def test_tax_bracket_creation(self):
        """Test creating a tax bracket"""
        tax_bracket = TaxBracket.objects.create(
            company=self.company,
            bracket_name='Low Income',
            min_amount=Decimal('0.00'),
            max_amount=Decimal('50000.00'),
            tax_rate=Decimal('10.00'),
            effective_from=date.today()
        )
        
        self.assertEqual(tax_bracket.company, self.company)
        self.assertEqual(tax_bracket.bracket_name, 'Low Income')
        self.assertEqual(tax_bracket.min_amount, Decimal('0.00'))
        self.assertEqual(tax_bracket.max_amount, Decimal('50000.00'))
        self.assertEqual(tax_bracket.tax_rate, Decimal('10.00'))
        self.assertTrue(tax_bracket.is_active)
    
    def test_tax_bracket_validation(self):
        """Test tax bracket validation"""
        # Test invalid amount range
        with self.assertRaises(Exception):
            tax_bracket = TaxBracket(
                company=self.company,
                bracket_name='Invalid',
                min_amount=Decimal('100.00'),
                max_amount=Decimal('50.00'),  # Max less than min
                tax_rate=Decimal('10.00'),
                effective_from=date.today()
            )
            tax_bracket.clean()
        
        # Test invalid date range
        with self.assertRaises(Exception):
            tax_bracket = TaxBracket(
                company=self.company,
                bracket_name='Invalid Date',
                min_amount=Decimal('0.00'),
                max_amount=Decimal('50000.00'),
                tax_rate=Decimal('10.00'),
                effective_from=date.today(),
                effective_to=date.today() - timedelta(days=1)  # End before start
            )
            tax_bracket.clean()
    
    def test_tax_bracket_str_representation(self):
        """Test string representation"""
        tax_bracket = TaxBracket.objects.create(
            company=self.company,
            bracket_name='Test Bracket',
            min_amount=Decimal('0.00'),
            max_amount=Decimal('50000.00'),
            tax_rate=Decimal('10.00'),
            effective_from=date.today()
        )
        
        expected = f"{self.company.name} - Test Bracket"
        self.assertEqual(str(tax_bracket), expected)


class TaxCalculationServiceTestCase(TestCase):
    """Test cases for TaxCalculationService"""
    
    def setUp(self):
        self.company = Company.objects.create(
            name='Test Company',
            short_name='TC',
            company_type='LLC',
            email='test@company.com',
            status='ACTIVE'
        )
        
        # Create tax brackets
        TaxBracket.objects.create(
            company=self.company,
            bracket_name='Low Income',
            min_amount=Decimal('0.00'),
            max_amount=Decimal('50000.00'),
            tax_rate=Decimal('10.00'),
            effective_from=date.today(),
            is_active=True
        )
        
        TaxBracket.objects.create(
            company=self.company,
            bracket_name='Middle Income',
            min_amount=Decimal('50000.01'),
            max_amount=Decimal('100000.00'),
            tax_rate=Decimal('20.00'),
            effective_from=date.today(),
            is_active=True
        )
        
        TaxBracket.objects.create(
            company=self.company,
            bracket_name='High Income',
            min_amount=Decimal('100000.01'),
            max_amount=None,  # No upper limit
            tax_rate=Decimal('30.00'),
            effective_from=date.today(),
            is_active=True
        )
    
    def test_get_applicable_tax_brackets(self):
        """Test getting applicable tax brackets"""
        brackets = TaxCalculationService.get_applicable_tax_brackets(self.company)
        self.assertEqual(brackets.count(), 3)
        
        # Check ordering
        bracket_list = list(brackets)
        self.assertEqual(bracket_list[0].bracket_name, 'Low Income')
        self.assertEqual(bracket_list[1].bracket_name, 'Middle Income')
        self.assertEqual(bracket_list[2].bracket_name, 'High Income')
    
    def test_progressive_tax_calculation_low_income(self):
        """Test tax calculation for low income bracket"""
        result = TaxCalculationService.calculate_progressive_tax(
            Decimal('30000.00'), self.company
        )
        
        expected_tax = Decimal('30000.00') * Decimal('0.10')  # 10% of 30,000
        self.assertEqual(result['total_tax'], expected_tax)
        self.assertEqual(result['effective_rate'], Decimal('10.00'))
        self.assertEqual(len(result['bracket_breakdown']), 1)
    
    def test_progressive_tax_calculation_middle_income(self):
        """Test tax calculation spanning multiple brackets"""
        result = TaxCalculationService.calculate_progressive_tax(
            Decimal('75000.00'), self.company
        )
        
        # Expected calculation:
        # First 50,000 at 10% = 5,000
        # Next 25,000 at 20% = 5,000
        # Total tax = 10,000
        expected_tax = Decimal('5000.00') + Decimal('5000.00')
        self.assertEqual(result['total_tax'], expected_tax)
        
        # Effective rate should be 10,000 / 75,000 * 100 = 13.33%
        expected_rate = Decimal('13.33')
        self.assertEqual(result['effective_rate'], expected_rate)
        self.assertEqual(len(result['bracket_breakdown']), 2)
    
    def test_progressive_tax_calculation_high_income(self):
        """Test tax calculation for high income spanning all brackets"""
        result = TaxCalculationService.calculate_progressive_tax(
            Decimal('150000.00'), self.company
        )
        
        # Expected calculation:
        # First 50,000 at 10% = 5,000
        # Next 50,000 at 20% = 10,000
        # Next 50,000 at 30% = 15,000
        # Total tax = 30,000
        expected_tax = Decimal('5000.00') + Decimal('10000.00') + Decimal('15000.00')
        self.assertEqual(result['total_tax'], expected_tax)
        self.assertEqual(len(result['bracket_breakdown']), 3)
    
    def test_tax_calculation_zero_amount(self):
        """Test tax calculation for zero amount"""
        result = TaxCalculationService.calculate_progressive_tax(
            Decimal('0.00'), self.company
        )
        
        self.assertEqual(result['total_tax'], Decimal('0.00'))
        self.assertEqual(result['effective_rate'], Decimal('0.00'))
        self.assertEqual(len(result['bracket_breakdown']), 0)
    
    def test_validate_tax_bracket_structure_valid(self):
        """Test validation of valid tax bracket structure"""
        result = TaxCalculationService.validate_tax_bracket_structure(self.company)
        
        self.assertTrue(result['is_valid'])
        self.assertEqual(len(result['errors']), 0)
    
    def test_validate_tax_bracket_structure_overlap(self):
        """Test validation with overlapping brackets"""
        # Create overlapping bracket
        TaxBracket.objects.create(
            company=self.company,
            bracket_name='Overlapping',
            min_amount=Decimal('45000.00'),  # Overlaps with first bracket
            max_amount=Decimal('55000.00'),
            tax_rate=Decimal('15.00'),
            effective_from=date.today(),
            is_active=True
        )
        
        result = TaxCalculationService.validate_tax_bracket_structure(self.company)
        
        self.assertFalse(result['is_valid'])
        self.assertGreater(len(result['errors']), 0)


class TaxBracketAPITestCase(APITestCase):
    """Test cases for TaxBracket API endpoints"""
    
    def setUp(self):
        # Create test user and authenticate
        self.user = User.objects.create_user(
            username='testuser',
            password='testpass123',
            email='test@example.com'
        )
        self.client.force_authenticate(user=self.user)
        
        # Create test company
        self.company = Company.objects.create(
            name='Test Company',
            short_name='TC',
            company_type='LLC',
            email='test@company.com',
            status='ACTIVE'
        )
        
        # Create test tax bracket
        self.tax_bracket = TaxBracket.objects.create(
            company=self.company,
            bracket_name='Test Bracket',
            min_amount=Decimal('0.00'),
            max_amount=Decimal('50000.00'),
            tax_rate=Decimal('10.00'),
            effective_from=date.today()
        )
        
        # Clear any existing audit logs from setup
        CRUDLog.objects.all().delete()
    
    def test_fetch_all_tax_brackets(self):
        """Test fetching all tax brackets"""
        url = '/api/service_payroll/tax-brackets/fetch-all/'
        response = self.client.get(url)
        
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data['count'], 1)
        self.assertEqual(len(response.data['results']), 1)
        
        # Check audit log
        log = CRUDLog.objects.last()
        self.assertEqual(log.action, 'READ')
        self.assertEqual(log.model_name, 'TaxBracket')
        self.assertEqual(log.user, self.user)
    
    def test_fetch_single_tax_bracket(self):
        """Test fetching a single tax bracket"""
        url = f'/api/service_payroll/tax-brackets/{self.tax_bracket.id}/fetch-tax-bracket/'
        response = self.client.get(url)
        
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data['bracket_name'], 'Test Bracket')
        
        # Check audit log
        log = CRUDLog.objects.last()
        self.assertEqual(log.action, 'READ')
        self.assertEqual(log.record_id, str(self.tax_bracket.id))
    
    def test_create_tax_bracket(self):
        """Test creating a new tax bracket"""
        url = '/api/service_payroll/tax-brackets/create/'
        data = {
            'company': self.company.id,
            'bracket_name': 'New Bracket',
            'min_amount': '50000.01',
            'max_amount': '100000.00',
            'tax_rate': '20.00',
            'effective_from': date.today().isoformat()
        }
        
        response = self.client.post(url, data, format='json')
        
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        self.assertEqual(response.data['bracket_name'], 'New Bracket')
        
        # Verify in database
        self.assertTrue(TaxBracket.objects.filter(bracket_name='New Bracket').exists())
        
        # Check audit log
        log = CRUDLog.objects.last()
        self.assertEqual(log.action, 'CREATE')
        self.assertEqual(log.model_name, 'TaxBracket')
    
    def test_create_tax_bracket_invalid_data(self):
        """Test creating tax bracket with invalid data"""
        url = '/api/service_payroll/tax-brackets/create/'
        data = {
            'company': self.company.id,
            'bracket_name': 'Invalid Bracket',
            'min_amount': '100.00',
            'max_amount': '50.00',  # Max less than min
            'tax_rate': '10.00',
            'effective_from': date.today().isoformat()
        }
        
        response = self.client.post(url, data, format='json')
        
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
    
    def test_update_tax_bracket(self):
        """Test updating a tax bracket"""
        url = f'/api/service_payroll/tax-brackets/{self.tax_bracket.id}/update/'
        data = {
            'company': self.company.id,
            'bracket_name': 'Updated Bracket',
            'min_amount': '0.00',
            'max_amount': '60000.00',
            'tax_rate': '12.00',
            'effective_from': date.today().isoformat()
        }
        
        response = self.client.put(url, data, format='json')
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data['bracket_name'], 'Updated Bracket')
        self.assertEqual(response.data['tax_rate'], '12.00')
        
        # Verify in database
        self.tax_bracket.refresh_from_db()
        self.assertEqual(self.tax_bracket.bracket_name, 'Updated Bracket')
        
        # Check audit log
        log = CRUDLog.objects.last()
        self.assertEqual(log.action, 'UPDATE')
        self.assertIn('bracket_name', log.changes)
        self.assertIn('tax_rate', log.changes)
    
    def test_delete_tax_bracket(self):
        """Test deleting a tax bracket"""
        tax_bracket_id = self.tax_bracket.id
        url = f'/api/service_payroll/tax-brackets/{tax_bracket_id}/delete/'
        
        response = self.client.delete(url)
        
        self.assertEqual(response.status_code, status.HTTP_204_NO_CONTENT)
        
        # Verify deletion
        self.assertFalse(TaxBracket.objects.filter(id=tax_bracket_id).exists())
        
        # Check audit log
        log = CRUDLog.objects.last()
        self.assertEqual(log.action, 'DELETE')
        self.assertEqual(log.record_id, str(tax_bracket_id))
    
    def test_toggle_active_status(self):
        """Test toggling active status"""
        url = f'/api/service_payroll/tax-brackets/{self.tax_bracket.id}/toggle-status/'
        
        # Initially active
        self.assertTrue(self.tax_bracket.is_active)
        
        response = self.client.patch(url)
        
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertFalse(response.data['is_active'])
        
        # Verify in database
        self.tax_bracket.refresh_from_db()
        self.assertFalse(self.tax_bracket.is_active)
    
    def test_fetch_company_tax_brackets(self):
        """Test fetching tax brackets for a specific company"""
        url = f'/api/service_payroll/tax-brackets/company-tax-brackets/?company_id={self.company.id}'
        response = self.client.get(url)
        
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data['count'], 1)
        self.assertEqual(response.data['company']['id'], self.company.id)
    
    def test_bulk_create_tax_brackets(self):
        """Test bulk creating tax brackets"""
        url = '/api/service_payroll/tax-brackets/bulk-create/'
        data = {
            'tax_brackets': [
                {
                    'company': self.company.id,
                    'bracket_name': 'Bulk 1',
                    'min_amount': '100000.01',
                    'max_amount': '200000.00',
                    'tax_rate': '25.00',
                    'effective_from': date.today().isoformat()
                },
                {
                    'company': self.company.id,
                    'bracket_name': 'Bulk 2',
                    'min_amount': '200000.01',
                    'tax_rate': '35.00',
                    'effective_from': date.today().isoformat()
                }
            ]
        }
        
        response = self.client.post(url, data, format='json')
        
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        self.assertEqual(response.data['created_count'], 2)
        
        # Verify in database
        self.assertEqual(TaxBracket.objects.filter(company=self.company).count(), 3)  # Including the setup one
    
    def test_unauthenticated_access(self):
        """Test unauthenticated access to endpoints"""
        self.client.logout()
        
        url = '/api/service_payroll/tax-brackets/fetch-all/'
        response = self.client.get(url)
        
        self.assertEqual(response.status_code, status.HTTP_401_UNAUTHORIZED)


class TaxBracketSerializerTestCase(TestCase):
    """Test cases for TaxBracket serializers"""
    
    def setUp(self):
        self.company = Company.objects.create(
            name='Test Company',
            short_name='TC',
            company_type='LLC',
            email='test@company.com',
            status='ACTIVE'
        )
    
    def test_valid_serializer_data(self):
        """Test serializer with valid data"""
        data = {
            'company': self.company.id,
            'bracket_name': 'Test Bracket',
            'min_amount': '0.00',
            'max_amount': '50000.00',
            'tax_rate': '10.00',
            'effective_from': date.today().isoformat()
        }
        
        serializer = TaxBracketSerializer(data=data)
        self.assertTrue(serializer.is_valid())
    
    def test_invalid_amount_range(self):
        """Test serializer with invalid amount range"""
        data = {
            'company': self.company.id,
            'bracket_name': 'Invalid Bracket',
            'min_amount': '100.00',
            'max_amount': '50.00',  # Max less than min
            'tax_rate': '10.00',
            'effective_from': date.today().isoformat()
        }
        
        serializer = TaxBracketSerializer(data=data)
        self.assertFalse(serializer.is_valid())
        self.assertIn('max_amount', serializer.errors)
    
    def test_invalid_tax_rate(self):
        """Test serializer with invalid tax rate"""
        data = {
            'company': self.company.id,
            'bracket_name': 'Invalid Rate',
            'min_amount': '0.00',
            'max_amount': '50000.00',
            'tax_rate': '150.00',  # Invalid rate > 100%
            'effective_from': date.today().isoformat()
        }
        
        serializer = TaxBracketSerializer(data=data)
        self.assertFalse(serializer.is_valid())
        self.assertIn('tax_rate', serializer.errors)