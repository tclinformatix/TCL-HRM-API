"""
Repayment-capacity and concurrency checks in ``LoanEligibilityChecker``.

Both checks used to read ``status='ACTIVE'`` — a status nothing in the codebase
sets. The obligation sum was therefore always zero and the debt-to-income test
passed every applicant no matter what they already owed, and a DISBURSED loan did
not count towards the concurrency ceiling. These tests pin the statuses a loan
actually holds while it is live, so the same drift cannot return silently.
"""

from datetime import date, timedelta
from decimal import Decimal

from django.test import TestCase

from business_company.models import Company
from employee.models import EmployeeBasicInformation
from service_payroll.models import (
    EmployeeLoan,
    EmployeeSalaryStructure,
    LoanType,
    SalaryStructure,
)
from service_payroll.utils.utils_loan import LoanEligibilityChecker


class _EligibilityFixture:
    """
    Shared setup for the two test cases below.

    A plain mixin rather than a TestCase base class: Django collects every
    TestCase subclass, so a shared base would run its own tests again under each
    child's name.
    """

    #: Chosen so that one existing installment already sits at 30% of gross:
    #: under the 40% ceiling on its own, over it as soon as a second loan is
    #: added. That is the boundary the old zero-sum bug hid entirely.
    MONTHLY_GROSS = Decimal('10000.00')
    EXISTING_INSTALLMENT = Decimal('3000.00')

    def setUp(self):
        self.company = Company.objects.create(
            name='Eligibility Test Co',
            short_name='ETC',
            company_type='LLC',
            email='eligibility@company.com',
            status='ACTIVE',
        )

        self.employee = EmployeeBasicInformation.objects.create(
            employee_id='ELG001',
            employee_first_name='Capacity',
            employee_last_name='Applicant',
            employee_company=self.company,
            employee_status='Active',
            # Comfortably past MIN_EMPLOYMENT_DAYS so the duration check never
            # masks the result under test.
            employee_joining_date=date.today() - timedelta(days=1000),
        )

        structure = SalaryStructure.objects.create(
            company=self.company,
            structure_name='Eligibility Standard',
            base_salary=self.MONTHLY_GROSS,
        )
        EmployeeSalaryStructure.objects.create(
            employee=self.employee,
            salary_structure=structure,
            effective_from=date.today() - timedelta(days=900),
            is_active=True,
        )

        self.loan_type = LoanType.objects.create(
            company=self.company,
            loan_name='Personal Loan',
            loan_code='ELG-PL',
            max_loan_amount=Decimal('100000.00'),
            max_loan_calculation_type='FIXED',
            interest_rate=Decimal('0.00'),
            max_repayment_period_months=24,
            repayment_type='MONTHLY',
            is_active=True,
        )

    def _existing_loan(self, status):
        """A loan already on the books, costing EXISTING_INSTALLMENT a month."""
        return EmployeeLoan.objects.create(
            employee=self.employee,
            loan_type=self.loan_type,
            loan_amount=Decimal('36000.00'),
            interest_rate=Decimal('0.00'),
            loan_date=date.today() - timedelta(days=60),
            repayment_start_date=date.today() - timedelta(days=30),
            total_installments=12,
            installment_amount=self.EXISTING_INSTALLMENT,
            remaining_balance=Decimal('30000.00'),
            status=status,
        )

    def _check(self, amount=Decimal('24000.00'), installments=12):
        return LoanEligibilityChecker.check_eligibility(
            employee_id=self.employee.employee_id,
            loan_type_id=self.loan_type.id,
            requested_amount=amount,
            total_installments=installments,
        )

    def _ratio_check(self, result):
        return next(c for c in result['checks'] if c['check'] == 'Debt-to-Income Ratio')

    def _concurrency_check(self, result):
        return next(c for c in result['checks'] if c['check'] == 'Concurrent Loans')


class LoanRepaymentCapacityTests(_EligibilityFixture, TestCase):
    """The obligation total must count every status a live loan can hold."""

    def test_no_existing_loans_leaves_only_the_new_installment(self):
        """The baseline: 2,000 a month against 10,000 gross is 20% and passes."""
        result = self._check()

        self.assertEqual(result['total_monthly_obligations'], Decimal('2000.00'))
        self.assertTrue(self._ratio_check(result)['passed'])
        self.assertTrue(result['eligible'])

    def test_disbursed_loan_counts_towards_repayment_capacity(self):
        """
        The case the bug hid: a DISBURSED loan is being repaid out of salary, so
        its installment belongs in the obligation total. 3,000 existing + 2,000
        new against 10,000 gross is 50%, over the 40% ceiling.
        """
        self._existing_loan('DISBURSED')

        result = self._check()

        self.assertEqual(result['total_monthly_obligations'], Decimal('5000.00'))
        ratio = self._ratio_check(result)
        self.assertFalse(ratio['passed'])
        self.assertIn('exceeds maximum', ratio['message'])
        self.assertFalse(result['eligible'])

    def test_approved_loan_counts_towards_repayment_capacity(self):
        """APPROVED is live too — authorised to be paid, and already committed."""
        self._existing_loan('APPROVED')

        result = self._check()

        self.assertEqual(result['total_monthly_obligations'], Decimal('5000.00'))
        self.assertFalse(self._ratio_check(result)['passed'])

    def test_active_loan_still_counts(self):
        """The status the old filter did read, kept working."""
        self._existing_loan('ACTIVE')

        result = self._check()

        self.assertEqual(result['total_monthly_obligations'], Decimal('5000.00'))
        self.assertFalse(self._ratio_check(result)['passed'])

    def test_completed_loan_is_not_an_obligation(self):
        """A settled loan takes nothing out of next month's salary."""
        self._existing_loan('COMPLETED')

        result = self._check()

        self.assertEqual(result['total_monthly_obligations'], Decimal('2000.00'))
        self.assertTrue(self._ratio_check(result)['passed'])
        self.assertTrue(result['eligible'])

    def test_rejected_and_draft_loans_are_not_obligations(self):
        """Neither has been granted, so neither is being repaid."""
        self._existing_loan('REJECTED')
        self._existing_loan('DRAFT')

        result = self._check()

        self.assertEqual(result['total_monthly_obligations'], Decimal('2000.00'))
        self.assertTrue(result['eligible'])

    def test_employee_with_no_salary_structure_cannot_be_assessed(self):
        """
        Reported as unavailable rather than assumed — a missing salary must not
        read as a passing ratio.
        """
        EmployeeSalaryStructure.objects.filter(employee=self.employee).delete()

        result = self._check()

        ratio = self._ratio_check(result)
        self.assertFalse(ratio['passed'])
        self.assertIn('No active salary structure', ratio['message'])
        self.assertFalse(result['eligible'])


class LoanConcurrencyStatusTests(_EligibilityFixture, TestCase):
    """The concurrency ceiling must count DISBURSED loans as well."""

    def test_disbursed_loans_count_towards_the_concurrency_ceiling(self):
        """
        Three live loans is the ceiling. With DISBURSED excluded — as the old
        literal status list had it — these three counted as zero.
        """
        self._existing_loan('DISBURSED')
        self._existing_loan('DISBURSED')
        self._existing_loan('DISBURSED')

        result = self._check()

        check = self._concurrency_check(result)
        self.assertFalse(check['passed'])
        self.assertEqual(result['details']['active_loans_count'], 3)

    def test_pending_loans_still_count(self):
        """PENDING was already counted and must stay counted."""
        self._existing_loan('PENDING')

        result = self._check()

        self.assertEqual(result['details']['active_loans_count'], 1)
        self.assertTrue(self._concurrency_check(result)['passed'])

    def test_settled_loans_do_not_block_a_new_application(self):
        self._existing_loan('COMPLETED')
        self._existing_loan('COMPLETED')
        self._existing_loan('COMPLETED')

        result = self._check()

        self.assertEqual(result['details']['active_loans_count'], 0)
        self.assertTrue(self._concurrency_check(result)['passed'])
