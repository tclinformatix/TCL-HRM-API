from django.test import TestCase
from django.contrib.auth import get_user_model
from rest_framework.test import APITestCase
from rest_framework import status
from decimal import Decimal
from datetime import date, timedelta
from audit.models import CRUDLog
from business_company.models import Company, CompanyLocation
from employee.models import EmployeeBasicInformation
from service_payroll.models import LoanType, EmployeeLoan, LoanRepayment, PayPeriod

User = get_user_model()


class BaseLoanAPITestCase(APITestCase):
    """Base test case with common setup for loan tests"""

    def setUp(self):
        # Create test user and authenticate
        # Superuser, because every endpoint under test is wrapped in @require_permission
        # and this fixture grants no permissions — without it each of these cases asserted
        # against a 403 it never looked at. require_permission short-circuits on is_superuser.
        # The username has to be an employee_id: created_by/updated_by are written straight
        # from request.user.username into an FK keyed by employee_id.
        self.user = User.objects.create_superuser(
            username='TC001',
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

        self.location = CompanyLocation.objects.create(
            company=self.company,
            name='Head Office',
            short_name='HO',
            location_id_prefix='H',
            address_line1='1 Main Road',
            city='Dhaka',
            country='BD',
        )

        # Create test employee. The location matters: LoanRepaymentViewSet.get_queryset
        # filters on employee_working_location, so an employee without one is invisible to
        # every repayment endpoint.
        self.employee = EmployeeBasicInformation.objects.create(
            employee_id='TC001',
            employee_first_name='Test',
            employee_last_name='Employee',
            employee_company=self.company,
            employee_working_location=self.location,
            employee_status='Active',
            employee_joining_date=date.today() - timedelta(days=365)
        )

        # Create test loan type
        self.loan_type = LoanType.objects.create(
            company=self.company,
            loan_name='Personal Loan',
            loan_code='PL001',
            max_loan_amount=Decimal('50000.00'),
            interest_rate=Decimal('10.00'),
            max_repayment_period_months=24,
            repayment_type='MONTHLY',
            is_active=True,
            description='Personal loan for employees'
        )

        # Create test pay period
        self.pay_period = PayPeriod.objects.create(
            company=self.company,
            period_name='January 2025',
            start_date=date(2025, 1, 1),
            end_date=date(2025, 1, 31),
            payment_date=date(2025, 2, 1),
            status='OPEN'
        )

        # Clear any existing audit logs from setup
        CRUDLog.objects.all().delete()


class EmployeeLoanViewSetTestCase(BaseLoanAPITestCase):
    """The loan endpoints, as they are actually routed.

    Loans live under `/api/service_payroll/loan/`, not `/employee-loans/`, and the shape is
    the same as salary advances:

    * `fetch/` is one paginated listing requiring `company_id`, filtering on `status`,
      `employee_id`, `loan_type_id`, dates and a search term — which is what
      `fetch-by-employee/` and `fetch-by-status/` were reaching for;
    * `<pk>/detail/` replaces `fetch-loan/` and `fetch-loan-detail/`;
    * there is no `approve/`, `reject/` or `activate/`. A loan is submitted into the ERP
      signatory chain and the status arrives back over its callback, which is why those
      three cases could only ever have been testing an API nobody built.
    """

    LIST_URL = '/api/service_payroll/loan/fetch/'

    def setUp(self):
        super().setUp()
        self.employee_loan = EmployeeLoan.objects.create(
            employee=self.employee,
            loan_type=self.loan_type,
            loan_amount=Decimal('20000.00'),
            interest_rate=Decimal('10.00'),
            loan_date=date.today(),
            repayment_start_date=date.today() + timedelta(days=30),
            total_installments=24,
            installment_amount=Decimal('916.67'),
            remaining_balance=Decimal('20000.00'),
            status='PENDING'
        )
        # Clear audit logs again after creating loan
        CRUDLog.objects.all().delete()

    def test_fetch_requires_a_company(self):
        response = self.client.get(self.LIST_URL)

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn('Company ID is required', str(response.data))

    def test_fetch_all_employee_loans(self):
        response = self.client.get(f'{self.LIST_URL}?company_id={self.company.id}')

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        results = response.data['results']
        self.assertEqual(len(results), 1)
        self.assertEqual(Decimal(results[0]['loan_amount']), Decimal('20000.00'))

    def test_fetch_filters_by_employee(self):
        response = self.client.get(
            f'{self.LIST_URL}?company_id={self.company.id}'
            f'&employee_id={self.employee.employee_id}')

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(len(response.data['results']), 1)

    def test_fetch_filters_by_status(self):
        response = self.client.get(
            f'{self.LIST_URL}?company_id={self.company.id}&status=PENDING')

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        results = response.data['results']
        self.assertEqual(len(results), 1)
        self.assertEqual(results[0]['status'], 'PENDING')

    def test_fetch_filters_out_a_status_that_is_not_present(self):
        response = self.client.get(
            f'{self.LIST_URL}?company_id={self.company.id}&status=COMPLETED')

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data['results'], [])

    def test_fetch_single_employee_loan(self):
        url = f'/api/service_payroll/loan/{self.employee_loan.id}/detail/'
        response = self.client.get(url)

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(Decimal(response.data['loan_amount']), Decimal('20000.00'))

    def test_the_installment_schedule_is_its_own_endpoint(self):
        url = f'/api/service_payroll/loan/{self.employee_loan.id}/installment-schedule/'
        response = self.client.get(url)

        self.assertEqual(response.status_code, status.HTTP_200_OK)

    def test_create_employee_loan(self):
        # An employee may hold only one live application at a time, and setUp already
        # created a PENDING one.
        self.employee_loan.delete()

        url = '/api/service_payroll/loan/create/'
        data = {
            'employee': self.employee.employee_id,
            'loan_type': self.loan_type.id,
            'loan_amount': '15000.00',
            'interest_rate': '8.00',
            'loan_date': date.today().isoformat(),
            'repayment_start_date': (date.today() + timedelta(days=30)).isoformat(),
            'total_installments': 18,
            'reason': 'Home repair',
            'remarks': 'New loan application'
        }

        response = self.client.post(url, data, format='json')

        self.assertEqual(response.status_code,
                         status.HTTP_201_CREATED, msg=response.data)
        loan = EmployeeLoan.objects.get(loan_amount=Decimal('15000.00'))
        # DRAFT, not PENDING — a loan becomes PENDING when it is submitted into the
        # signatory chain, which is a separate deliberate step.
        self.assertEqual(loan.status, 'DRAFT')

    def test_delete_loan_with_repayments_is_refused(self):
        """A loan money has already come back against cannot simply vanish."""
        LoanRepayment.objects.create(
            loan=self.employee_loan,
            pay_period=self.pay_period,
            repayment_date=date.today(),
            amount_paid=Decimal('1000.00'),
            principal_amount=Decimal('900.00'),
            interest_amount=Decimal('100.00')
        )

        url = f'/api/service_payroll/loan/{self.employee_loan.id}/delete/'
        response = self.client.delete(url)

        self.assertIn(response.status_code,
                      (status.HTTP_400_BAD_REQUEST, status.HTTP_409_CONFLICT))
        self.assertTrue(EmployeeLoan.objects.filter(id=self.employee_loan.id).exists())

    def test_company_statistics(self):
        """`summary/` was never a route; the endpoint is `company-statistics/`."""
        url = (f'/api/service_payroll/loan/company-statistics/'
               f'?company_id={self.company.id}')
        response = self.client.get(url)

        self.assertEqual(response.status_code, status.HTTP_200_OK)


class LoanRepaymentViewSetTestCase(BaseLoanAPITestCase):
    """Test cases for LoanRepaymentViewSet"""

    def setUp(self):
        super().setUp()
        self.employee_loan = EmployeeLoan.objects.create(
            employee=self.employee,
            loan_type=self.loan_type,
            loan_amount=Decimal('20000.00'),
            interest_rate=Decimal('10.00'),
            loan_date=date.today(),
            repayment_start_date=date.today() + timedelta(days=30),
            total_installments=24,
            installment_amount=Decimal('916.67'),
            remaining_balance=Decimal('20000.00'),
            status='ACTIVE'
        )

        self.repayment = LoanRepayment.objects.create(
            loan=self.employee_loan,
            pay_period=self.pay_period,
            repayment_date=date.today(),
            amount_paid=Decimal('1000.00'),
            principal_amount=Decimal('900.00'),
            interest_amount=Decimal('100.00')
        )

        # Update loan balance after repayment
        self.employee_loan.total_paid = Decimal('1000.00')
        self.employee_loan.remaining_balance = Decimal('19000.00')
        self.employee_loan.save()

        # Clear audit logs
        CRUDLog.objects.all().delete()

    def test_fetch_all_repayments(self):
        """Test fetching all loan repayments"""
        url = '/api/service_payroll/loan-repayments/fetch-all/'
        response = self.client.get(url)

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(len(response.data), 1)
        self.assertEqual(Decimal(response.data[0]['amount_paid']), Decimal('1000.00'))

    def test_fetch_single_repayment(self):
        """Test fetching a single repayment"""
        url = f'/api/service_payroll/loan-repayments/{self.repayment.id}/fetch-repayment/'
        response = self.client.get(url)

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(Decimal(response.data['amount_paid']), Decimal('1000.00'))

    def test_fetch_repayments_by_loan(self):
        """Test fetching repayments by loan"""
        url = f'/api/service_payroll/loan-repayments/fetch-by-loan/?loan_id={self.employee_loan.id}'
        response = self.client.get(url)

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(len(response.data), 1)

    def test_create_repayment(self):
        """Test creating a new repayment"""
        url = '/api/service_payroll/loan-repayments/create/'
        data = {
            'loan': self.employee_loan.id,
            'pay_period': self.pay_period.id,
            'repayment_date': date.today().isoformat(),
            'amount_paid': '1000.00',
            'principal_amount': '900.00',
            'interest_amount': '100.00',
            'remarks': 'Monthly payment'
        }

        response = self.client.post(url, data, format='json')

        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        self.assertEqual(Decimal(response.data['amount_paid']), Decimal('1000.00'))

        # Verify loan balance is updated
        self.employee_loan.refresh_from_db()
        self.assertEqual(self.employee_loan.total_paid, Decimal('2000.00'))
        self.assertEqual(self.employee_loan.remaining_balance, Decimal('18000.00'))

        # Check audit log
        log = CRUDLog.objects.last()
        self.assertEqual(log.action, 'CREATE')
        self.assertEqual(log.model_name, 'LoanRepayment')

    def test_create_repayment_exceeding_balance(self):
        """Test creating repayment that exceeds remaining balance"""
        url = '/api/service_payroll/loan-repayments/create/'
        data = {
            'loan': self.employee_loan.id,
            'repayment_date': date.today().isoformat(),
            'amount_paid': '25000.00',  # Exceeds remaining balance
            'principal_amount': '25000.00',
            'interest_amount': '0.00'
        }

        response = self.client.post(url, data, format='json')

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        # Field errors are flattened into one 'error' string by the view layer.
        self.assertIn('non_field_errors', str(response.data))

    def test_create_repayment_invalid_amounts(self):
        """Test creating repayment with invalid amount breakdown"""
        url = '/api/service_payroll/loan-repayments/create/'
        data = {
            'loan': self.employee_loan.id,
            'repayment_date': date.today().isoformat(),
            'amount_paid': '1000.00',
            'principal_amount': '800.00',  # Total doesn't match amount_paid
            'interest_amount': '100.00'  # 800 + 100 = 900, not 1000
        }

        response = self.client.post(url, data, format='json')

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        # Field errors are flattened into one 'error' string by the view layer.
        self.assertIn('non_field_errors', str(response.data))

    def test_update_repayment(self):
        """Test updating a repayment"""
        url = f'/api/service_payroll/loan-repayments/{self.repayment.id}/update/'
        data = {
            'loan': self.employee_loan.id,
            'pay_period': self.pay_period.id,
            'repayment_date': date.today().isoformat(),
            'amount_paid': '1200.00',  # Increased amount
            'principal_amount': '1080.00',
            'interest_amount': '120.00',
            'remarks': 'Updated payment amount'
        }

        response = self.client.put(url, data, format='json')

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(Decimal(response.data['amount_paid']), Decimal('1200.00'))

        # Verify loan balance is updated correctly
        self.employee_loan.refresh_from_db()
        self.assertEqual(self.employee_loan.total_paid, Decimal('1200.00'))  # 1000 - 1000 + 1200
        self.assertEqual(self.employee_loan.remaining_balance, Decimal('18800.00'))

    def test_delete_repayment(self):
        """Test deleting a repayment"""
        repayment_id = self.repayment.id
        url = f'/api/service_payroll/loan-repayments/{repayment_id}/delete/'

        response = self.client.delete(url)

        self.assertEqual(response.status_code, status.HTTP_204_NO_CONTENT)

        # Verify deletion
        self.assertFalse(LoanRepayment.objects.filter(id=repayment_id).exists())

        # Verify loan balance is updated
        self.employee_loan.refresh_from_db()
        self.assertEqual(self.employee_loan.total_paid, Decimal('0.00'))
        self.assertEqual(self.employee_loan.remaining_balance, Decimal('20000.00'))

        # Check audit log
        log = CRUDLog.objects.last()
        self.assertEqual(log.action, 'DELETE')
        self.assertEqual(log.record_id, str(repayment_id))

    def test_complete_loan_via_repayment(self):
        """Test that loan status changes to COMPLETED when fully paid"""
        # Create a repayment that pays off the remaining balance
        url = '/api/service_payroll/loan-repayments/create/'
        data = {
            'loan': self.employee_loan.id,
            'repayment_date': date.today().isoformat(),
            'amount_paid': '19000.00',  # Remaining balance
            'principal_amount': '19000.00',
            'interest_amount': '0.00'
        }

        response = self.client.post(url, data, format='json')

        self.assertEqual(response.status_code, status.HTTP_201_CREATED)

        # Verify loan is marked as completed
        self.employee_loan.refresh_from_db()
        self.assertEqual(self.employee_loan.status, 'COMPLETED')
        self.assertEqual(self.employee_loan.remaining_balance, Decimal('0.00'))
        self.assertEqual(self.employee_loan.total_paid, Decimal('20000.00'))


class LoanBusinessLogicTestCase(BaseLoanAPITestCase):
    """Test cases for business logic and edge cases"""

    def test_loan_installment_calculation(self):
        """Test automatic calculation of installment amount"""
        url = '/api/service_payroll/loan/create/'
        data = {
            'employee': self.employee.employee_id,
            'loan_type': self.loan_type.id,
            'loan_amount': '12000.00',
            'interest_rate': '10.00',
            'loan_date': date.today().isoformat(),
            'repayment_start_date': (date.today() + timedelta(days=30)).isoformat(),
            'total_installments': 12,
            'reason': 'Medical expenses',
            'status': 'PENDING'
        }

        response = self.client.post(url, data, format='json')

        self.assertEqual(response.status_code, status.HTTP_201_CREATED)

        # Calculate expected installment: (12000 * 1.1) / 12 = 1100
        expected_installment = Decimal('1100.00')
        self.assertEqual(Decimal(response.data['installment_amount']), expected_installment)

    def test_loan_repayment_date_validation(self):
        """Test validation of repayment start date"""
        url = '/api/service_payroll/loan/create/'
        data = {
            'employee': self.employee.employee_id,
            'loan_type': self.loan_type.id,
            'loan_amount': '10000.00',
            'interest_rate': '10.00',
            'loan_date': date.today().isoformat(),
            'repayment_start_date': (date.today() - timedelta(days=1)).isoformat(),  # Before loan date
            'total_installments': 12,
            'reason': 'Medical expenses',
            'status': 'PENDING'
        }

        response = self.client.post(url, data, format='json')

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        # Field errors are flattened into one 'error' string by the view layer.
        self.assertEqual(response.data['error'], 'Repayment start date cannot be before loan date.')

    def _reason_payload(self, **overrides):
        data = {
            'employee': self.employee.employee_id,
            'loan_type': self.loan_type.id,
            'loan_amount': '10000.00',
            'interest_rate': '10.00',
            'loan_date': date.today().isoformat(),
            'repayment_start_date': (date.today() + timedelta(days=30)).isoformat(),
            'total_installments': 12,
            'reason': 'Medical expenses',
        }
        data.update(overrides)
        return data

    def test_loan_create_requires_reason(self):
        """A loan cannot be created without a reason; whitespace does not count."""
        url = '/api/service_payroll/loan/create/'
        for bad in (None, '', '   '):
            data = self._reason_payload()
            if bad is None:
                data.pop('reason')
            else:
                data['reason'] = bad
            response = self.client.post(url, data, format='json')
            self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST, bad)
            self.assertIn('Reason is required', response.data['error'])

    def test_loan_create_stores_trimmed_reason(self):
        url = '/api/service_payroll/loan/create/'
        response = self.client.post(url, self._reason_payload(reason='  School fees  '), format='json')
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        self.assertEqual(EmployeeLoan.objects.get(pk=response.data['id']).reason, 'School fees')

    def test_loan_update_cannot_blank_reason(self):
        """An edit may not clear the reason, but an edit that omits it is accepted."""
        from service_payroll.serializers import EmployeeLoanSerializer
        loan = EmployeeLoan.objects.create(
            employee=self.employee, loan_type=self.loan_type,
            loan_amount=Decimal('10000.00'), interest_rate=Decimal('10.00'),
            loan_date=date.today(), total_installments=12,
            installment_amount=Decimal('916.67'), remaining_balance=Decimal('10000.00'),
            status='DRAFT', reason='Medical expenses',
        )
        blanked = EmployeeLoanSerializer(instance=loan, data={'reason': '  '}, partial=True)
        self.assertFalse(blanked.is_valid())
        self.assertIn('reason', blanked.errors)

        omitted = EmployeeLoanSerializer(instance=loan, data={'remarks': 'note'}, partial=True)
        self.assertTrue(omitted.is_valid(), omitted.errors)

    def test_unauthenticated_access(self):
        """Test unauthenticated access to endpoints"""
        self.client.logout()

        url = '/api/service_payroll/loan-types/fetch-all/'
        response = self.client.get(url)

        self.assertEqual(response.status_code, status.HTTP_401_UNAUTHORIZED)

    def test_audit_log_creation_for_all_operations(self):
        """Test that audit logs are created for all CRUD operations"""
        # Create
        url = '/api/service_payroll/loan-types/create/'
        data = {
            'company': self.company.id,
            'loan_name': 'Test Audit Loan',
            'max_loan_amount': '30000.00',
            'interest_rate': '8.00',
            'max_repayment_period_months': 24,
            'repayment_type': 'MONTHLY'
        }
        response = self.client.post(url, data, format='json')

        create_log = CRUDLog.objects.filter(action='CREATE').last()
        self.assertIsNotNone(create_log)
        self.assertEqual(create_log.model_name, 'LoanType')
        self.assertEqual(create_log.user, self.user)

        loan_type = LoanType.objects.get(pk=response.data['id'])

        # Read is not audited
        url = f'/api/service_payroll/loan-types/{loan_type.id}/details/'
        self.client.get(url)

        self.assertFalse(CRUDLog.objects.filter(action='READ').exists())

        # Update
        url = f'/api/service_payroll/loan-types/{loan_type.id}/update/'
        self.client.patch(url, {'loan_name': 'Updated Test Audit Loan'}, format='json')

        update_log = CRUDLog.objects.filter(action='UPDATE').last()
        self.assertIsNotNone(update_log)
        self.assertIn('loan_name', update_log.changes)

        # Delete
        url = f'/api/service_payroll/loan-types/{loan_type.id}/delete/'
        self.client.delete(url)

        delete_log = CRUDLog.objects.filter(action='DELETE').last()
        self.assertIsNotNone(delete_log)
        self.assertEqual(delete_log.changes['loan_name'], 'Updated Test Audit Loan')


class LoanIntegrationTestCase(BaseLoanAPITestCase):
    """Integration tests for loan workflows"""

    def test_complete_loan_workflow(self):
        """Application → approval → repayments → completion, over the real endpoints.

        There is no `approve/` or `activate/`. A loan is submitted into the ERP signatory
        chain and its status arrives back over that chain's callback, so the steps below
        set the status the way the callback does rather than posting to routes that have
        never existed.
        """
        # 1. Create loan application
        url = '/api/service_payroll/loan/create/'
        loan_data = {
            'employee': self.employee.pk,
            'loan_type': self.loan_type.id,
            'loan_amount': '10000.00',
            'interest_rate': '0.00',
            'loan_date': date.today().isoformat(),
            'repayment_start_date': (date.today() + timedelta(days=30)).isoformat(),
            'total_installments': 10,
            'reason': 'Integration test reason',
            'remarks': 'Integration test loan'
        }

        response = self.client.post(url, loan_data, format='json')
        self.assertEqual(response.status_code, status.HTTP_201_CREATED, msg=response.data)
        loan_id = response.data['id']

        # 2. Approval arrives from the signatory chain, and disbursement makes it
        #    recoverable — DISBURSED is what payroll deducts against.
        loan = EmployeeLoan.objects.get(pk=loan_id)
        loan.status = 'DISBURSED'
        loan.save()

        # 3. Make five repayments
        installment = Decimal('1000.00')
        for index in range(5):
            url = '/api/service_payroll/loan-repayments/create/'
            repayment_data = {
                'loan': loan_id,
                'pay_period': self.pay_period.id,
                'repayment_date': (date.today() + timedelta(days=index * 30)).isoformat(),
                'amount_paid': str(installment),
                'principal_amount': str(installment),
                'interest_amount': '0.00',
            }

            response = self.client.post(url, repayment_data, format='json')
            self.assertEqual(response.status_code, status.HTTP_201_CREATED,
                             msg=response.data)

        # 4. Verify the loan balance moved by exactly what was repaid
        loan.refresh_from_db()
        self.assertEqual(loan.total_paid, Decimal('5000.00'))
        self.assertEqual(loan.remaining_balance, Decimal('5000.00'))
        self.assertEqual(loan.repayments.count(), 5)

        # 5. Pay off the rest, and the loan closes itself
        for index in range(5):
            self.client.post('/api/service_payroll/loan-repayments/create/', {
                'loan': loan_id,
                'pay_period': self.pay_period.id,
                'repayment_date': (date.today() + timedelta(days=(index + 5) * 30)).isoformat(),
                'amount_paid': str(installment),
                'principal_amount': str(installment),
                'interest_amount': '0.00',
            }, format='json')

        loan.refresh_from_db()
        self.assertEqual(loan.remaining_balance, Decimal('0'))
        self.assertEqual(loan.status, 'COMPLETED')
