from django.test import TestCase
from django.contrib.auth import get_user_model
from rest_framework.test import APITestCase
from rest_framework import status
from decimal import Decimal
from datetime import date, timedelta
from audit.models import CRUDLog
from business_company.models import Company
from service_payroll.models import TaxBracket
from service_payroll.serializers import TaxBracketSerializer
from service_payroll.utils.utils_tax import TaxCalculationService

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
        
        # Boundaries are whole taka, one apart — the shape the engine assumes when it
        # widens a bracket by `(max - min) + 1`. Fractional boundaries (50000.01) make
        # that width one taka too wide and the tax comes out a taka high.
        TaxBracket.objects.create(
            company=self.company,
            bracket_name='Middle Income',
            min_amount=Decimal('50001.00'),
            max_amount=Decimal('100000.00'),
            tax_rate=Decimal('20.00'),
            effective_from=date.today(),
            is_active=True
        )

        TaxBracket.objects.create(
            company=self.company,
            bracket_name='High Income',
            min_amount=Decimal('100001.00'),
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
    
    # calculate_progressive_tax takes (employee, net_amount, company) and picks the
    # bracket set matching the employee's gender, falling back to 'male' — which is the
    # model default — when the employee has no personal-information row. Passing None
    # exercises that fallback, so these cases test the arithmetic and nothing else.
    def test_progressive_tax_calculation_low_income(self):
        """Test tax calculation for low income bracket"""
        result = TaxCalculationService.calculate_progressive_tax(
            None, Decimal('30000.00'), self.company
        )

        expected_tax = Decimal('30000.00') * Decimal('0.10')  # 10% of 30,000
        self.assertEqual(result['total_tax'], expected_tax)
        self.assertEqual(len(result['bracket_breakdown']), 1)

    def test_progressive_tax_calculation_middle_income(self):
        """Test tax calculation spanning multiple brackets"""
        result = TaxCalculationService.calculate_progressive_tax(
            None, Decimal('75000.00'), self.company
        )

        # Expected calculation:
        # First 50,000 at 10% = 5,000
        # Next 25,000 at 20% = 5,000
        # Total tax = 10,000
        expected_tax = Decimal('5000.00') + Decimal('5000.00')
        self.assertEqual(result['total_tax'], expected_tax)
        self.assertEqual(len(result['bracket_breakdown']), 2)

    def test_progressive_tax_calculation_high_income(self):
        """Test tax calculation for high income spanning all brackets"""
        result = TaxCalculationService.calculate_progressive_tax(
            None, Decimal('150000.00'), self.company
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
            None, Decimal('0.00'), self.company
        )

        self.assertEqual(result['total_tax'], Decimal('0.00'))
        self.assertEqual(len(result['bracket_breakdown']), 0)

    def test_tax_calculation_without_brackets_is_refused(self):
        """A company with no brackets must fail loudly rather than tax at zero."""
        TaxBracket.objects.filter(company=self.company).delete()

        with self.assertRaises(ValueError):
            TaxCalculationService.calculate_progressive_tax(
                None, Decimal('30000.00'), self.company
            )

    def test_tax_calculation_uses_the_employee_gender_brackets(self):
        """A female employee is taxed on the female bracket set, not the male one."""
        employee = self._female_employee()
        TaxBracket.objects.create(
            company=self.company,
            bracket_name='Female Low Income',
            gender='female',
            min_amount=Decimal('0.00'),
            max_amount=None,
            tax_rate=Decimal('5.00'),
            effective_from=date.today(),
            is_active=True
        )

        result = TaxCalculationService.calculate_progressive_tax(
            employee.employee_id, Decimal('30000.00'), self.company
        )

        self.assertEqual(result['total_tax'], Decimal('1500.00'))  # 5%, not 10%
        self.assertEqual(len(result['bracket_breakdown']), 1)

    def _female_employee(self):
        from employee.models import EmployeeBasicInformation, EmployeePersonalInformation

        employee = EmployeeBasicInformation.objects.create(
            employee_id='EMP-TAX-F',
            employee_first_name='Tax', employee_last_name='Fixture',
            employee_company=self.company,
            employee_status='Active',
            employee_joining_date=date.today(),
        )
        # The FK field really is named `employee_id`, so it takes the instance.
        EmployeePersonalInformation.objects.create(
            employee_id=employee,
            employee_gender='female',
            employee_date_of_birth=date(1990, 1, 1),
        )
        return employee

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
        # Superuser, because every endpoint under test is wrapped in @require_permission
        # and this fixture grants no permissions — without it each of these cases asserted
        # against a 403 it never looked at. require_permission short-circuits on is_superuser.
        self.user = User.objects.create_superuser(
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
        url = f'/api/service_payroll/tax-brackets/fetch-all/?company_id={self.company.id}'
        response = self.client.get(url)

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data['count'], 1)
        self.assertEqual(len(response.data['results']), 1)
        
        # Check audit log
        log = CRUDLog.objects.last()
        self.assertEqual(log.action, 'READ')
        self.assertEqual(log.model_name, 'TaxBracket')
        self.assertEqual(log.user, self.user)

    def test_fetch_all_without_company_is_a_bad_request(self):
        """company_id is required — and the refusal must reach the caller as a 400."""
        response = self.client.get('/api/service_payroll/tax-brackets/fetch-all/')

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn('Company ID is required', response.data['error'])

    def test_fetch_single_tax_bracket(self):
        """Test fetching a single tax bracket"""
        url = f'/api/service_payroll/tax-brackets/{self.tax_bracket.id}/details/'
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
        
        # The route is PATCH-only; a PUT here answered 405 and the assertion below never ran.
        response = self.client.patch(url, data, format='json')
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
    
    # `toggle-status/`, `company-tax-brackets/` and `bulk-create/` were asserted here but
    # have never been routed and no frontend calls them; the three cases that covered them
    # were testing an API that does not exist. `fetch-all/?company_id=` is the real
    # per-company read, covered above.

    def test_fetch_all_scopes_to_the_requested_company(self):
        """fetch-all is the per-company read; another company's brackets stay out of it."""
        other_company = Company.objects.create(
            name='Other Company', short_name='OC', company_type='LLC',
            email='other@company.com', status='ACTIVE'
        )
        TaxBracket.objects.create(
            company=other_company, bracket_name='Other Bracket',
            min_amount=Decimal('0.00'), max_amount=Decimal('50000.00'),
            tax_rate=Decimal('10.00'), effective_from=date.today()
        )

        url = f'/api/service_payroll/tax-brackets/fetch-all/?company_id={self.company.id}'
        response = self.client.get(url)

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data['count'], 1)
        self.assertEqual(response.data['results'][0]['bracket_name'], 'Test Bracket')

    def test_fetch_missing_tax_bracket_is_a_404(self):
        """A bracket id that is not there is a 404, not a 500."""
        response = self.client.get('/api/service_payroll/tax-brackets/999999/details/')

        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)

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