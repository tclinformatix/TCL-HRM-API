"""
The installment-schedule endpoints that expose ``LoanInstallmentSchedule``.

The model has been written at disbursement since interest was added, but nothing
read it back out — the amortization split existed in the database and nowhere in
the API. These cover the shared payload and, on the self-service endpoint, the
ownership rule that stops one borrower reading another's schedule.
"""

from datetime import date, timedelta
from decimal import Decimal

from django.contrib.auth import get_user_model
from rest_framework import status
from rest_framework.test import APITestCase

from business_company.models import Company
from employee.models import EmployeeBasicInformation
from service_payroll.models import (
    EmployeeLoan,
    LoanInstallmentSchedule,
    LoanSettings,
    LoanType,
)
from service_payroll.utils._utils_loan.utils_loan_schedule import schedule_payload

User = get_user_model()


class _ScheduleFixture:
    """Shared setup. A mixin, not a base TestCase — see test_loan_eligibility."""

    def setUp(self):
        self.company = Company.objects.create(
            name='Schedule Test Co',
            short_name='STC',
            company_type='LLC',
            email='schedule@company.com',
            status='ACTIVE',
        )
        self.employee = EmployeeBasicInformation.objects.create(
            employee_id='SCH001',
            employee_first_name='Schedule',
            employee_last_name='Borrower',
            employee_company=self.company,
            employee_status='Active',
            employee_joining_date=date.today() - timedelta(days=500),
        )
        self.loan_type = LoanType.objects.create(
            company=self.company,
            loan_name='Interest Loan',
            loan_code='SCH-IL',
            max_loan_amount=Decimal('100000.00'),
            interest_rate=Decimal('12.00'),
            interest_method='FLAT',
            max_repayment_period_months=24,
            repayment_type='MONTHLY',
            is_active=True,
        )
        self.loan = EmployeeLoan.objects.create(
            employee=self.employee,
            loan_type=self.loan_type,
            loan_amount=Decimal('12000.00'),
            interest_rate=Decimal('12.00'),
            loan_date=date.today() - timedelta(days=30),
            repayment_start_date=date.today(),
            total_installments=3,
            installment_amount=Decimal('4480.00'),
            remaining_balance=Decimal('12000.00'),
            status='DISBURSED',
        )

    def _add_schedule(self):
        """Three installments: 4,000 principal + 480 interest each."""
        for number in range(1, 4):
            LoanInstallmentSchedule.objects.create(
                loan=self.loan,
                installment_no=number,
                due_date=date.today() + timedelta(days=30 * number),
                principal_component=Decimal('4000.00'),
                interest_component=Decimal('480.00'),
                total_amount=Decimal('4480.00'),
            )


class LoanSchedulePayloadTests(_ScheduleFixture, APITestCase):
    """``schedule_payload`` is the single shape both endpoints return."""

    def test_payload_is_empty_for_a_loan_with_no_schedule(self):
        """The normal case — interest has never been enabled for this company."""
        payload = schedule_payload(self.loan)

        self.assertEqual(payload['schedule'], [])
        self.assertEqual(payload['installment_count'], 0)
        self.assertFalse(payload['interest_enabled'])
        self.assertEqual(payload['totals']['principal'], Decimal('0.00'))
        self.assertEqual(payload['totals']['interest'], Decimal('0.00'))

    def test_totals_sum_the_schedule(self):
        self._add_schedule()

        payload = schedule_payload(self.loan)

        self.assertEqual(payload['installment_count'], 3)
        self.assertEqual(payload['totals']['principal'], Decimal('12000.00'))
        self.assertEqual(payload['totals']['interest'], Decimal('1440.00'))
        self.assertEqual(payload['totals']['total_payable'], Decimal('13440.00'))
        self.assertEqual(payload['interest_method'], 'FLAT')

    def test_rows_are_ordered_and_carry_the_split(self):
        self._add_schedule()

        rows = schedule_payload(self.loan)['schedule']

        self.assertEqual([r['installment_no'] for r in rows], [1, 2, 3])
        self.assertEqual(Decimal(rows[0]['principal_component']), Decimal('4000.00'))
        self.assertEqual(Decimal(rows[0]['interest_component']), Decimal('480.00'))
        self.assertFalse(rows[0]['is_paid'])

    def test_interest_enabled_reflects_the_company_setting(self):
        """
        A schedule can outlive the flag that created it, so the two are reported
        separately — the UI needs to say the rows are not currently driving
        payroll rather than imply a split that is not being applied.
        """
        self._add_schedule()
        LoanSettings.objects.create(company=self.company, enable_interest=True)

        payload = schedule_payload(self.loan)

        self.assertTrue(payload['interest_enabled'])
        self.assertEqual(payload['installment_count'], 3)


class EmployeeLoanScheduleOwnershipTests(_ScheduleFixture, APITestCase):
    """The self-service endpoint must not hand over someone else's schedule."""

    def setUp(self):
        super().setUp()
        self._add_schedule()

        self.other_employee = EmployeeBasicInformation.objects.create(
            employee_id='SCH002',
            employee_first_name='Other',
            employee_last_name='Borrower',
            employee_company=self.company,
            employee_status='Active',
            employee_joining_date=date.today() - timedelta(days=500),
        )

        self.url = f'/api/service_payroll/loan/employee/{self.loan.id}/installment-schedule/'

    def test_another_employee_is_refused(self):
        """
        The same ownership rule `fetch_loan` applies. Asserted on the response
        rather than on the permission decorator, so a future refactor that drops
        the check fails here.
        """
        user = User.objects.create_superuser(
            username=self.other_employee.employee_id,
            password='testpass123',
            email='other@example.com',
        )
        self.client.force_authenticate(user=user)

        response = self.client.get(self.url)

        self.assertIn(
            response.status_code,
            # 401 is the check under test; 403 means the feature permission
            # stopped them first, which is also a refusal.
            (status.HTTP_401_UNAUTHORIZED, status.HTTP_403_FORBIDDEN),
        )
