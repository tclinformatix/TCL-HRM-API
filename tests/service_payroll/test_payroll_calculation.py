"""
Regression tests for the payroll calculation engine.

Every case here pins a defect that shipped and cost real money, and none of them was covered
before. They deliberately drive the engine directly rather than through the viewsets: the
bugs are in the arithmetic and in what it writes to rows other runs own, and a request/response
test would not have caught any of them.

The existing ``test_payroll_system.py`` fixture sets ``employee_status='ACTIVE'`` while
``EmployeeBasicInformation.EMPLOYMENT_STATUS_CHOICE_LIST`` spells it ``'Active'``, so its
employees fail every eligibility filter. This module builds its own fixture with the value
the model actually declares.
"""

from datetime import date
from decimal import Decimal

from types import SimpleNamespace

from django.test import TestCase

from attendance.models import AttendanceSettings
from business_company.models import Company, CompanyDepartment, CompanyLocation
from employee.models import EmployeeBasicInformation, EmployeeInvestments, EmployeePersonalInformation
from mess_fooding.models import (
    MessFooding, MessFoodingDebited, MessFoodingHeader,
)
from service_payroll.models import (
    AdvanceRecovery, DeductionType, EmployeeLoan, EmployeeSalaryStructure, LoanRepayment,
    LoanType, OutstandingDeductions, OutstandingDeductionsSystemGenerated, PayPeriod,
    PayrollLineItem, PayrollRecord, PayrollRecordSystemGenerated, PayrollRun, PayrollSettings,
    SalaryAdvance, SalaryStructure, TaxBracket,
)
from service_payroll.reports.base import recovery
from system_manager.utils.private_user_data import PrivateUserData
from service_payroll.utils.utils_payroll.calculation import outstanding as outstanding_recovery
from service_payroll.utils.utils_payroll.calculation import waterfall
from service_payroll.utils.utils_payroll.deductions import mess_fooding, ordering
from service_payroll.utils.utils_payroll.utils_payroll import PayrollUtils


class PayrollEngineTestCase(TestCase):
    """Fixture: one company, two locations, two salaried employees, three pay periods."""

    def setUp(self):
        self.company = Company.objects.create(
            name='Engine Test Co', short_name='ETC', company_type='LLC',
            email='engine@test.com', status='ACTIVE',
        )
        self.location_a = CompanyLocation.objects.create(
            company=self.company, name='Site A', short_name='SA',
            location_id_prefix='A', address_line1='1 A Road', city='Dhaka', country='BD',
        )
        self.location_b = CompanyLocation.objects.create(
            company=self.company, name='Site B', short_name='SB',
            location_id_prefix='B', address_line1='2 B Road', city='Dhaka', country='BD',
        )
        self.department = CompanyDepartment.objects.create(
            company=self.company, name='Operations',
        )
        # _calculate_working_data reads company.attendance_settings unguarded, so payroll
        # cannot be calculated at all for a company without it.
        AttendanceSettings.objects.create(
            company=self.company, tracking_methods=['manual'],
            working_days=['sunday', 'monday', 'tuesday', 'wednesday', 'thursday'],
            standard_work_hours=Decimal('8.00'),
        )

        self.settings = PayrollSettings.objects.create(
            company=self.company, payroll_frequency='MONTHLY', currency='BDT',
            pay_period_start_day=1, pay_period_end_day=31, default_payment_date=5,
            standard_working_hours_per_day=8, overtime_multiplier=Decimal('1.5'),
            tax_calculation_enabled=False, fiscal_start=date(2024, 7, 1),
            fiscal_end=date(2025, 6, 30),
        )

        self.period_dec = self._pay_period('December 2024', date(2024, 12, 1),
                                           date(2024, 12, 31), date(2025, 1, 5))
        self.period_jan = self._pay_period('January 2025', date(2025, 1, 1),
                                           date(2025, 1, 31), date(2025, 2, 5))
        self.period_feb = self._pay_period('February 2025', date(2025, 2, 1),
                                           date(2025, 2, 28), date(2025, 3, 5))

        self.structure = SalaryStructure.objects.create(
            company=self.company, structure_name='Standard',
            base_salary=Decimal('30000.00'), is_active=True,
        )

        self.employee_a = self._employee('EMP-A', self.location_a)
        self.employee_b = self._employee('EMP-B', self.location_b)

    # ── fixture helpers ─────────────────────────────────────────────────────
    def _pay_period(self, name, start, end, payment):
        return PayPeriod.objects.create(
            company=self.company, period_name=name, start_date=start,
            end_date=end, payment_date=payment, status='OPEN',
        )

    def _employee(self, employee_id, location, structure=None):
        employee = EmployeeBasicInformation.objects.create(
            employee_id=employee_id, employee_first_name=employee_id,
            employee_last_name='Tester', employee_company=self.company,
            employee_department=self.department, employee_working_location=location,
            # 'Active', not 'ACTIVE' — see the module docstring.
            employee_status='Active', employee_joining_date=date(2024, 1, 1),
        )
        EmployeeSalaryStructure.objects.create(
            employee=employee, salary_structure=structure or self.structure,
            effective_from=date(2024, 1, 1), is_active=True,
        )
        return employee

    def _payroll_run(self, pay_period, locations, employees, name='Run'):
        run = PayrollRun.objects.create(
            company=self.company, pay_period=pay_period, run_name=name, status='DRAFT',
        )
        run.location.set(locations)
        run.employees.set(employees)
        return run

    def _calculate(self, run, employee):
        return PayrollUtils._calculate_employee_payroll(
            self.settings, run, employee,
            include_overtime=False, include_bonuses=False,
            include_loans=True, include_advances=True,
        )

    def _loan(self, employee, amount='12000.00', installment='1000.00', status='DISBURSED'):
        loan_type, _ = LoanType.objects.get_or_create(
            company=self.company, loan_code='PL',
            defaults={'loan_name': 'Personal Loan', 'allow_multiple': True},
        )
        return EmployeeLoan.objects.create(
            employee=employee, loan_type=loan_type, loan_amount=Decimal(amount),
            interest_rate=Decimal('0'), loan_date=date(2024, 6, 1),
            repayment_start_date=date(2024, 7, 1), total_installments=12,
            installment_amount=Decimal(installment), remaining_balance=Decimal(amount),
            status=status,
        )

    def _advance(self, employee, amount='6000.00', status='DISBURSED'):
        return SalaryAdvance.objects.create(
            employee=employee, advance_amount=Decimal(amount),
            advance_date=date(2024, 12, 1), recovery_start_period=self.period_dec,
            recovery_installments=6, installment_amount=Decimal('1000.00'),
            remaining_balance=Decimal(amount), status=status,
        )


class InvestmentRebateTests(PayrollEngineTestCase):
    """Any investment declaration at all used to stop the employee's payroll with a TypeError."""

    def setUp(self):
        super().setUp()
        EmployeePersonalInformation.objects.create(
            employee_id=self.employee_a, employee_gender='male', employee_fathers_name='F',
            employee_mothers_name='M', employee_date_of_birth=date(1990, 1, 1))
        TaxBracket.objects.create(
            company=self.company, bracket_name='All', gender='male', min_amount=0, max_amount=None,
            tax_rate=10, effective_from=date(2020, 7, 1))
        self.run = self._payroll_run(self.period_jan, [self.location_a], [self.employee_a])

    def rebated(self, start=date(2024, 7, 1)):
        tax = PayrollUtils._calculate_tax(
            Decimal('1200000'), self.company, self.employee_a, Decimal('100000'), self.run, True,
            start, date(2025, 6, 30), 12, True, False)
        return 'INVESTMENT REBATE' in [row['line_item_type'] for row in tax['line_items']]

    def declare(self, fiscal_year, status='Approved'):
        EmployeeInvestments.objects.create(
            employee=self.employee_a, fiscal_year=fiscal_year, investment_type='Bonds',
            investment_amount=Decimal('50000'), investment_date=date(2024, 8, 1), declaration_status=status)

    def test_no_declaration_no_rebate(self):
        self.assertFalse(self.rebated())

    def test_approved_this_year_gets_the_rebate(self):
        self.declare('2024')
        self.assertTrue(self.rebated())

    def test_another_year_does_not(self):
        self.declare('2023')
        self.declare('2025')
        self.assertFalse(self.rebated())

    def test_not_approved_does_not(self):
        for status in ('Draft', 'Pending', 'Rejected', 'Cancelled'):
            self.declare('2024', status)
        self.assertFalse(self.rebated())

    def test_somebody_who_joined_in_the_second_half_of_the_year(self):
        self.declare('2024')
        self.assertTrue(self.rebated(start=date(2025, 1, 1)))

    def test_a_badly_written_year_does_not_stop_payroll(self):
        self.declare('2024-2025')
        self.assertFalse(self.rebated())


class HourlyRateTests(PayrollEngineTestCase):
    """1.3 — an HOURLY_RATE structure used to raise KeyError before producing anything."""

    def test_hourly_rate_employee_calculates_without_raising(self):
        hourly = SalaryStructure.objects.create(
            company=self.company, structure_name='Hourly',
            hourly_rate=Decimal('200.00'), is_active=True,
        )
        employee = self._employee('EMP-H', self.location_a, structure=hourly)
        run = self._payroll_run(self.period_jan, [self.location_a], [employee])

        record = self._calculate(run, employee)

        self.assertIsNotNone(record)
        self.assertEqual(record.employee_id, employee.pk)


class RunScopedResetTests(PayrollEngineTestCase):
    """1.1 — the reset used to be scoped by pay period, so it ate other runs' history."""

    def _repayment(self, loan, record, pay_period, amount='1000.00'):
        return LoanRepayment.objects.create(
            loan=loan, pay_period=pay_period, payroll_record=record,
            repayment_date=pay_period.payment_date, amount_paid=Decimal(amount),
            principal_amount=Decimal(amount), interest_amount=Decimal('0.00'),
        )

    def test_recalculating_one_run_leaves_another_runs_repayments_alone(self):
        loan_a = self._loan(self.employee_a)
        loan_b = self._loan(self.employee_b)

        run_a = self._payroll_run(self.period_jan, [self.location_a], [self.employee_a], 'A')
        run_b = self._payroll_run(self.period_jan, [self.location_b], [self.employee_b], 'B')
        record_a = self._calculate(run_a, self.employee_a)
        record_b = self._calculate(run_b, self.employee_b)

        repayment_a = self._repayment(loan_a, record_a, self.period_jan)
        self._repayment(loan_b, record_b, self.period_jan)

        PayrollUtils._reverse_run_recoveries(run_b)

        self.assertTrue(
            LoanRepayment.objects.filter(pk=repayment_a.pk).exists(),
            "Recalculating run B deleted run A's repayment — the two share a pay period.",
        )
        self.assertEqual(LoanRepayment.objects.filter(loan=loan_b).count(), 0)

    def test_recalculating_leaves_manual_repayments_alone(self):
        """A repayment entered by hand has no payroll_record and is not payroll's to delete."""
        loan = self._loan(self.employee_a)
        manual = LoanRepayment.objects.create(
            loan=loan, pay_period=self.period_jan, payroll_record=None,
            repayment_date=date(2025, 1, 20), amount_paid=Decimal('500.00'),
            principal_amount=Decimal('500.00'), interest_amount=Decimal('0.00'),
        )
        run = self._payroll_run(self.period_jan, [self.location_a], [self.employee_a])

        PayrollUtils._reverse_run_recoveries(run)

        self.assertTrue(LoanRepayment.objects.filter(pk=manual.pk).exists())

    def test_reversal_reopens_a_completed_loan_to_a_recoverable_status(self):
        """Reopening to APPROVED put the loan outside RECOVERABLE_STATUSES for good."""
        loan = self._loan(self.employee_a, amount='1000.00', installment='1000.00')
        run = self._payroll_run(self.period_jan, [self.location_a], [self.employee_a])
        record = self._calculate(run, self.employee_a)

        self._repayment(loan, record, self.period_jan, amount='1000.00')
        loan.remaining_balance = Decimal('0.00')
        loan.total_paid = Decimal('1000.00')
        loan.status = 'COMPLETED'
        loan.save()

        PayrollUtils._reverse_run_recoveries(run)

        loan.refresh_from_db()
        self.assertIn(loan.status, EmployeeLoan.RECOVERABLE_STATUSES)
        self.assertEqual(loan.remaining_balance, Decimal('1000.00'))

    def test_reversal_refuses_on_an_approved_run(self):
        run = self._payroll_run(self.period_jan, [self.location_a], [self.employee_a])
        run.status = 'APPROVED'
        run.save()

        with self.assertRaises(Exception):
            PayrollUtils._reverse_run_recoveries(run)

    def test_advance_recovery_reversal_is_run_scoped(self):
        advance_a = self._advance(self.employee_a)
        advance_b = self._advance(self.employee_b)

        run_a = self._payroll_run(self.period_jan, [self.location_a], [self.employee_a], 'A')
        run_b = self._payroll_run(self.period_jan, [self.location_b], [self.employee_b], 'B')
        record_a = self._calculate(run_a, self.employee_a)
        record_b = self._calculate(run_b, self.employee_b)

        recovery_a = AdvanceRecovery.objects.create(
            advance=advance_a, pay_period=self.period_jan, payroll_record=record_a,
            recovery_date=date(2025, 2, 5), amount_recovered=Decimal('1000.00'),
        )
        AdvanceRecovery.objects.create(
            advance=advance_b, pay_period=self.period_jan, payroll_record=record_b,
            recovery_date=date(2025, 2, 5), amount_recovered=Decimal('1000.00'),
        )

        PayrollUtils._reverse_run_recoveries(run_b)

        self.assertTrue(AdvanceRecovery.objects.filter(pk=recovery_a.pk).exists())
        self.assertEqual(AdvanceRecovery.objects.filter(advance=advance_b).count(), 0)


class OutstandingRecoveryTests(PayrollEngineTestCase):
    """1.2 — recalculating used to collect the same carried-forward arrears again."""

    def _arrears(self, employee, amount='4000.00'):
        """An arrears row raised by an earlier run, as the engine would have written it."""
        earlier_run = self._payroll_run(
            self.period_dec, [self.location_a], [employee], 'December',
        )
        record = PayrollRecord.objects.create(payroll_run=earlier_run, employee=employee)
        return OutstandingDeductions.objects.create(
            employee=employee, payroll_run=earlier_run, payroll_record=record,
            total_outstanding=Decimal(amount),
            outstanding={'Outstanding Mess Fooding': float(amount)},
        )

    def test_arrears_are_collected_once(self):
        arrears = self._arrears(self.employee_a)
        run = self._payroll_run(self.period_jan, [self.location_a], [self.employee_a])

        result = outstanding_recovery.consume(
            OutstandingDeductions, self.employee_a, run,
            Decimal('10000.00'), Decimal('0.00'), 'MONTHLY-OUTSTANDING-TEST',
        )
        outstanding_recovery.settle_consumption(run)

        arrears.refresh_from_db()
        self.assertEqual(arrears.total_outstanding, Decimal('0.00'))
        self.assertEqual(result['total_deductions'], Decimal('4000.00'))
        self.assertEqual(result['net_salary'], Decimal('6000.00'))

    def test_recalculation_does_not_collect_the_same_arrears_twice(self):
        arrears = self._arrears(self.employee_a)
        run = self._payroll_run(self.period_jan, [self.location_a], [self.employee_a])

        first = outstanding_recovery.consume(
            OutstandingDeductions, self.employee_a, run,
            Decimal('10000.00'), Decimal('0.00'), 'MONTHLY-OUTSTANDING-TEST',
        )
        # What calculate_payroll_run now does before recalculating.
        outstanding_recovery.reverse_consumption(run)
        second = outstanding_recovery.consume(
            OutstandingDeductions, self.employee_a, run,
            Decimal('10000.00'), Decimal('0.00'), 'MONTHLY-OUTSTANDING-TEST',
        )

        self.assertEqual(first['total_deductions'], second['total_deductions'])
        arrears.refresh_from_db()
        self.assertEqual(len(arrears.payment_history), 1)
        outstanding_recovery.settle_consumption(run)
        arrears.refresh_from_db()
        self.assertEqual(arrears.total_outstanding, Decimal('0.00'))
        self.assertEqual(
            arrears.outstanding['Outstanding Mess Fooding'], 0.0,
            'The second pass should have collected the same 4000, not another 4000.',
        )

    def test_reversal_restores_a_part_paid_arrear(self):
        arrears = self._arrears(self.employee_a)
        run = self._payroll_run(self.period_jan, [self.location_a], [self.employee_a])

        outstanding_recovery.consume(
            OutstandingDeductions, self.employee_a, run,
            Decimal('1500.00'), Decimal('0.00'), 'MONTHLY-OUTSTANDING-TEST',
        )
        outstanding_recovery.settle_consumption(run)
        arrears.refresh_from_db()
        self.assertEqual(arrears.total_outstanding, Decimal('2500.00'))

        outstanding_recovery.reverse_consumption(run)

        arrears.refresh_from_db()
        self.assertEqual(arrears.total_outstanding, Decimal('4000.00'))
        self.assertEqual(arrears.outstanding['Outstanding Mess Fooding'], 4000.0)
        self.assertEqual(arrears.payment_history, [])

    def test_legacy_string_history_still_reverses(self):
        """Rows raised before the structured history existed must still give the money back."""
        arrears = self._arrears(self.employee_a)
        run = self._payroll_run(self.period_jan, [self.location_a], [self.employee_a])

        arrears.outstanding = {'Outstanding Mess Fooding': 1000.0}
        arrears.total_outstanding = Decimal('1000.00')
        arrears.payment_history = [{
            'payroll_run_id': run.pk,
            'Outstanding Mess Fooding': 'old amount: 4000.0, new amount: 1000.0',
            'amount_paid': 3000.0,
            'remaining_amount': 1000.0,
        }]
        arrears.save()

        outstanding_recovery.reverse_consumption(run)

        arrears.refresh_from_db()
        self.assertEqual(arrears.total_outstanding, Decimal('4000.00'))
        self.assertEqual(arrears.outstanding['Outstanding Mess Fooding'], 4000.0)

    def test_reversal_leaves_another_runs_collection_alone(self):
        arrears = self._arrears(self.employee_a)
        run_one = self._payroll_run(self.period_jan, [self.location_a],
                                    [self.employee_a], 'Jan')
        run_two = self._payroll_run(self.period_feb, [self.location_a],
                                    [self.employee_a], 'Feb')

        outstanding_recovery.consume(
            OutstandingDeductions, self.employee_a, run_one,
            Decimal('1000.00'), Decimal('0.00'), 'MONTHLY-OUTSTANDING-TEST',
        )
        outstanding_recovery.reverse_consumption(run_two)
        outstanding_recovery.settle_consumption(run_one)

        arrears.refresh_from_db()
        self.assertEqual(arrears.total_outstanding, Decimal('3000.00'))


class PendingArrearsTests(PayrollEngineTestCase):
    """An unapproved run's collection must not move the earlier month's stored balance.

    July's row read 401 owed while the August and September runs that had "collected" the
    rest were still only CALCULATED. The stored figures are what the debt is; a calculation
    only proposes, and approval (``settle_consumption``) is what draws them down.
    """

    _arrears = OutstandingRecoveryTests._arrears

    def _consume(self, run, net_salary):
        return outstanding_recovery.consume(
            OutstandingDeductions, self.employee_a, run,
            Decimal(net_salary), Decimal('0.00'), 'MONTHLY-OUTSTANDING-TEST',
        )

    def test_calculation_leaves_the_stored_balance_alone(self):
        arrears = self._arrears(self.employee_a)
        run = self._payroll_run(self.period_jan, [self.location_a], [self.employee_a])

        result = self._consume(run, '1500.00')

        self.assertEqual(result['total_deductions'], Decimal('1500.00'))
        arrears.refresh_from_db()
        self.assertEqual(arrears.total_outstanding, Decimal('4000.00'))
        self.assertEqual(arrears.outstanding['Outstanding Mess Fooding'], 4000.0)
        self.assertEqual(len(arrears.payment_history), 1)
        self.assertTrue(arrears.payment_history[0]['pending'])

    def test_a_second_unapproved_run_does_not_collect_the_same_arrear(self):
        arrears = self._arrears(self.employee_a)
        january = self._payroll_run(self.period_jan, [self.location_a], [self.employee_a], 'Jan')
        february = self._payroll_run(self.period_feb, [self.location_a], [self.employee_a], 'Feb')

        self._consume(january, '1500.00')
        owed = outstanding_recovery.arrears_owed(
            OutstandingDeductions, self.employee_a, self.company, self.period_feb,
        )
        result = self._consume(february, '10000.00')

        self.assertEqual(owed, {'Outstanding Mess Fooding': 2500.0})
        self.assertEqual(result['total_deductions'], Decimal('2500.00'))
        arrears.refresh_from_db()
        self.assertEqual(arrears.total_outstanding, Decimal('4000.00'))

    def test_approval_settles_once(self):
        arrears = self._arrears(self.employee_a)
        run = self._payroll_run(self.period_jan, [self.location_a], [self.employee_a])
        self._consume(run, '1500.00')

        outstanding_recovery.settle_consumption(run)
        outstanding_recovery.settle_consumption(run)

        arrears.refresh_from_db()
        self.assertEqual(arrears.total_outstanding, Decimal('2500.00'))
        self.assertEqual(arrears.outstanding['Outstanding Mess Fooding'], 2500.0)
        self.assertNotIn('pending', arrears.payment_history[0])

    def test_recalculating_an_unapproved_run_drops_its_proposal(self):
        arrears = self._arrears(self.employee_a)
        run = self._payroll_run(self.period_jan, [self.location_a], [self.employee_a])
        self._consume(run, '1500.00')

        restored = outstanding_recovery.reverse_consumption(run)

        self.assertEqual(restored, 0)
        arrears.refresh_from_db()
        self.assertEqual(arrears.total_outstanding, Decimal('4000.00'))
        self.assertEqual(arrears.payment_history, [])

    def test_a_later_months_proposal_does_not_hide_the_debt_from_an_earlier_month(self):
        """September was calculated first; recalculating August must still see all of July."""
        self._arrears(self.employee_a)
        january = self._payroll_run(self.period_jan, [self.location_a], [self.employee_a], 'Jan')
        february = self._payroll_run(self.period_feb, [self.location_a], [self.employee_a], 'Feb')
        self._consume(february, '1500.00')

        owed = outstanding_recovery.arrears_owed(
            OutstandingDeductions, self.employee_a, self.company, self.period_jan,
        )
        result = self._consume(january, '10000.00')

        self.assertEqual(owed, {'Outstanding Mess Fooding': 4000.0})
        self.assertEqual(result['total_deductions'], Decimal('4000.00'))

    def test_carried_tax_is_collected_before_carried_advance(self):
        """jsonb sorts keys by length, which used to put the advance first by accident."""
        arrears = self._arrears(self.employee_a)
        arrears.outstanding = {'Outstanding Advance Recovery': 9333.0,
                               'Outstanding Monthly Tax Deduction From Salary': 400.0}
        arrears.outstanding_families = {'Outstanding Advance Recovery': 'ADVANCE',
                                        'Outstanding Monthly Tax Deduction From Salary': 'TAX'}
        arrears.total_outstanding = Decimal('9733.00')
        arrears.save()
        run = self._payroll_run(self.period_jan, [self.location_a], [self.employee_a])

        self._consume(run, '400.00')

        arrears.refresh_from_db()
        [entry] = arrears.payment_history
        self.assertEqual(entry['key'], 'Outstanding Monthly Tax Deduction From Salary')
        self.assertEqual(entry['amount_paid'], 400.0)

    def test_a_cancelled_runs_proposal_is_ignored(self):
        self._arrears(self.employee_a)
        january = self._payroll_run(self.period_jan, [self.location_a], [self.employee_a], 'Jan')
        february = self._payroll_run(self.period_feb, [self.location_a], [self.employee_a], 'Feb')
        self._consume(january, '1500.00')
        january.status = 'CANCELLED'
        january.save(update_fields=['status'])

        owed = outstanding_recovery.arrears_owed(
            OutstandingDeductions, self.employee_a, self.company, self.period_feb,
        )

        self.assertEqual(owed, {'Outstanding Mess Fooding': 4000.0})

    def test_unapproving_puts_the_collection_back_to_pending(self):
        """A rejection sends the run back to CALCULATED with its records intact."""
        arrears = self._arrears(self.employee_a)
        run = self._payroll_run(self.period_jan, [self.location_a], [self.employee_a])
        self._consume(run, '1500.00')
        outstanding_recovery.settle_consumption(run)

        outstanding_recovery.reverse_consumption(run, back_to_pending=True)

        arrears.refresh_from_db()
        self.assertEqual(arrears.total_outstanding, Decimal('4000.00'))
        self.assertTrue(arrears.payment_history[0]['pending'])
        outstanding_recovery.settle_consumption(run)
        arrears.refresh_from_db()
        self.assertEqual(arrears.total_outstanding, Decimal('2500.00'))

    def test_repair_command_unsettles_an_unapproved_runs_legacy_payment(self):
        from io import StringIO
        from django.core.management import call_command

        arrears = self._arrears(self.employee_a)
        run = self._payroll_run(self.period_jan, [self.location_a], [self.employee_a])
        run.status = 'CALCULATED'
        run.save(update_fields=['status'])
        # As the old code left it: drawn down in place, no pending flag.
        arrears.outstanding = {'Outstanding Mess Fooding': 2500.0}
        arrears.total_outstanding = Decimal('2500.00')
        arrears.payment_history = [{
            'payroll_run_id': run.pk, 'key': 'Outstanding Mess Fooding',
            'amount_paid': 1500.0, 'old_amount': 4000.0, 'new_amount': 2500.0,
        }]
        arrears.save()

        call_command('unsettle_unapproved_arrears_payments', stdout=StringIO())
        arrears.refresh_from_db()
        self.assertEqual(arrears.total_outstanding, Decimal('2500.00'), 'dry run wrote')

        call_command('unsettle_unapproved_arrears_payments', '--apply', stdout=StringIO())
        arrears.refresh_from_db()
        self.assertEqual(arrears.total_outstanding, Decimal('4000.00'))
        self.assertTrue(arrears.payment_history[0]['pending'])


class MessFoodingTests(PayrollEngineTestCase):
    """1.5 — the deduction vanished whenever the header status moved underneath payroll."""

    def _mess_charge(self, employee, location, pay_period, amount='2500.00',
                     status='FINALIZED'):
        mess, _ = MessFooding.objects.get_or_create(company=self.company, location=location)
        header, _ = MessFoodingHeader.objects.get_or_create(
            mess_fooding=mess, pay_period=pay_period, defaults={'status': status},
        )
        header.status = status
        header.save()
        MessFoodingDebited.objects.create(
            mess_fooding_header=header, employee=employee,
            date=pay_period.end_date, amount=Decimal(amount),
        )
        return header

    def test_finalized_charge_is_deducted(self):
        self._mess_charge(self.employee_a, self.location_a, self.period_jan)
        run = self._payroll_run(self.period_jan, [self.location_a], [self.employee_a])

        amount = mess_fooding.amount_for_period(self.employee_a, self.period_jan, run)

        self.assertEqual(amount, Decimal('2500.00'))

    def test_collected_charge_is_still_deducted_on_a_recalculation(self):
        """Approval flips the header to COLLECTED; re-running must reproduce the charge."""
        self._mess_charge(self.employee_a, self.location_a, self.period_jan,
                          status='COLLECTED')
        run = self._payroll_run(self.period_jan, [self.location_a], [self.employee_a])

        amount = mess_fooding.amount_for_period(self.employee_a, self.period_jan, run)

        self.assertEqual(amount, Decimal('2500.00'))

    def test_draft_charge_is_not_deducted_but_is_reported(self):
        self._mess_charge(self.employee_a, self.location_a, self.period_jan, status='DRAFT')
        run = self._payroll_run(self.period_jan, [self.location_a], [self.employee_a])

        self.assertEqual(
            mess_fooding.amount_for_period(self.employee_a, self.period_jan, run),
            Decimal('0.00'),
        )
        warning = mess_fooding.unready_header_warning(run)
        self.assertIsNotNone(warning)
        self.assertIn('Site A', warning)

    def test_charge_from_another_site_is_deducted_too(self):
        """A Head Office employee who also ate at Ashulia owes both sheets.

        The run covers Head Office only. Limiting the charge to the run's locations dropped
        the Ashulia sheet here, and the Ashulia run never holds this employee — so nobody
        ever collected it.
        """
        self._mess_charge(self.employee_a, self.location_a, self.period_jan, '2500.00')
        self._mess_charge(self.employee_a, self.location_b, self.period_jan, '1200.00')
        run = self._payroll_run(self.period_jan, [self.location_a], [self.employee_a])

        amount = mess_fooding.amount_for_period(self.employee_a, self.period_jan, run)

        self.assertEqual(amount, Decimal('3700.00'))

    def test_charge_from_another_company_is_not_swept_in(self):
        other_company = Company.objects.create(
            name='Other Co', short_name='OC', company_type='LLC',
            email='other@test.com', status='ACTIVE',
        )
        other_location = CompanyLocation.objects.create(
            company=other_company, name='Other Site', short_name='OS',
            location_id_prefix='O', address_line1='9 O Road', city='Dhaka', country='BD',
        )
        mess = MessFooding.objects.create(company=other_company, location=other_location)
        header = MessFoodingHeader.objects.create(
            mess_fooding=mess, pay_period=self.period_jan, status='FINALIZED',
        )
        MessFoodingDebited.objects.create(
            mess_fooding_header=header, employee=self.employee_a,
            date=self.period_jan.end_date, amount=Decimal('9999.00'),
        )
        self._mess_charge(self.employee_a, self.location_a, self.period_jan, '2500.00')
        run = self._payroll_run(self.period_jan, [self.location_a], [self.employee_a])

        amount = mess_fooding.amount_for_period(self.employee_a, self.period_jan, run)

        self.assertEqual(amount, Decimal('2500.00'))

    def test_unready_sheet_at_another_site_is_reported(self):
        """The cross-site charge must not go missing silently either."""
        self._mess_charge(self.employee_a, self.location_b, self.period_jan, status='SUBMITTED')
        run = self._payroll_run(self.period_jan, [self.location_a], [self.employee_a])

        warning = mess_fooding.unready_header_warning(run)

        self.assertIsNotNone(warning)
        self.assertIn('Site B', warning)

    def test_a_sheet_shared_by_two_runs_is_collected_and_reversed_per_run(self):
        """Site B's sheet charges a Site A employee (run A) and a Site B employee (run B).

        Approving run A must not stop run B collecting the same sheet, and reversing run A
        must not un-collect what run B took.
        """
        from mess_fooding.models import MessFoodingPayrollCollection
        from service_payroll.utils.utils_payroll.utils_payroll_approval import (
            PayrollApprovalUtil,
        )
        from service_payroll.utils.utils_payroll.utils_payroll_reversal_workflow import (
            PayrollReversalUtils,
        )

        header_b = self._mess_charge(self.employee_a, self.location_b, self.period_jan, '1200.00')
        self._mess_charge(self.employee_b, self.location_b, self.period_jan, '800.00')
        run_a = self._payroll_run(self.period_jan, [self.location_a], [self.employee_a],
                                  name='Run A')
        run_b = self._payroll_run(self.period_jan, [self.location_b], [self.employee_b],
                                  name='Run B')
        self._calculate(run_a, self.employee_a)
        self._calculate(run_b, self.employee_b)

        PayrollApprovalUtil()._process_financial_updates(run_a)
        header_b.refresh_from_db()
        self.assertEqual(header_b.status, 'COLLECTED')

        PayrollApprovalUtil()._process_financial_updates(run_b)
        self.assertEqual(
            set(MessFoodingPayrollCollection.objects
                .filter(mess_fooding_header=header_b)
                .values_list('payroll_run_id', flat=True)),
            {run_a.pk, run_b.pk},
        )

        PayrollReversalUtils()._reverse_mess_fooding(run_a)
        header_b.refresh_from_db()
        self.assertEqual(header_b.status, 'COLLECTED')
        self.assertFalse(
            MessFoodingPayrollCollection.objects.filter(payroll_run=run_a).exists()
        )

        PayrollReversalUtils()._reverse_mess_fooding(run_b)
        header_b.refresh_from_db()
        self.assertEqual(header_b.status, 'FINALIZED')

    def test_deduction_name_matching_tolerates_case_and_spacing(self):
        for name in ('Mess Fooding', 'mess fooding', '  MESS FOODING  '):
            self.assertTrue(mess_fooding.is_mess_fooding_deduction(name), name)
        for name in ('Mess', 'Fooding Mess', '', None):
            self.assertFalse(mess_fooding.is_mess_fooding_deduction(name), name)

    def test_charge_replaces_the_configured_deduction_rather_than_adding_to_it(self):
        configured = DeductionType.objects.create(
            company=self.company, deduction_name='Mess Fooding', deduction_code='MESS',
            category='OTHER', calculation_type='FIXED',
            default_amount=Decimal('1500.00'), is_active=True,
        )
        self.structure.deductions.add(configured)
        self._mess_charge(self.employee_a, self.location_a, self.period_jan, '2500.00')
        run = self._payroll_run(self.period_jan, [self.location_a], [self.employee_a])

        result = PayrollUtils._calculate_deductions(
            employee=self.employee_a, annual_salary=Decimal('360000.00'),
            monthly_salary=Decimal('30000.00'), company=self.company,
            pay_period=self.period_jan, fiscal_year_start=date(2024, 7, 1),
            fiscal_year_end=date(2025, 6, 30), months_in_fiscal_year=12,
            annual=False, payroll_run=run,
        )

        descriptions = [item['description'] for item in result['line_items']]
        self.assertEqual(descriptions.count('Mess Fooding'), 1)
        self.assertEqual(result['total_deductions'], Decimal('2500.00'))


class DeductionOrderTests(PayrollEngineTestCase):
    """1.6 — jsonb loses key order, so the sequence comes from the line items instead."""

    def test_family_order_is_the_order_the_waterfall_applies(self):
        # The client's serial: TDS before Mess Fooding and the other regular deductions.
        self.assertEqual(
            ordering.DEDUCTION_FAMILY_ORDER,
            ('attendance_deductions', 'tax_deductions', 'regular_deductions',
             'loan_deductions', 'advance_deductions', 'outstanding_deductions'),
        )

    def test_line_item_types_map_to_the_right_family(self):
        cases = {
            'MONTHLY-ATTENDANCE-DEDUCTION-January-2025': 'attendance_deductions',
            'MONTHLY-DEDUCTION-January-2025': 'regular_deductions',
            'MONTHLY-TAX-January-2025': 'tax_deductions',
            'MONTHLY-LOAN-January-2025': 'loan_deductions',
            'MONTHLY-ADVANCE-January-2025': 'advance_deductions',
            'MONTHLY-OUTSTANDING-DEDUCTIONS-FROM-PREVIOUS-PAYROLLS-FOR-January-2025':
                'outstanding_deductions',
            'MONTHLY-ALLOWANCE-January-2025': None,
            'MONTHLY-BONUS-January-2025': None,
        }
        for line_item_type, expected in cases.items():
            self.assertEqual(
                ordering.family_for_line_item_type(line_item_type), expected,
                line_item_type,
            )

    def test_order_survives_the_database_round_trip(self):
        """The point of the whole module: jsonb would have re-sorted these."""
        first = DeductionType.objects.create(
            company=self.company, deduction_name='Zzz Welfare Fund', deduction_code='ZWF',
            category='OTHER', calculation_type='FIXED',
            default_amount=Decimal('300.00'), is_active=True,
        )
        second = DeductionType.objects.create(
            company=self.company, deduction_name='Aaa Provident Fund', deduction_code='APF',
            category='OTHER', calculation_type='FIXED',
            default_amount=Decimal('500.00'), is_active=True,
        )
        self.structure.deductions.add(first, second)

        run = self._payroll_run(self.period_jan, [self.location_a], [self.employee_a])
        record = self._calculate(run, self.employee_a)

        emitted = [item.description for item in record.line_items.order_by('id')
                   if item.line_item_type.startswith('MONTHLY-DEDUCTION-')]
        resolved = ordering.deduction_column_order(run)['regular_deductions']

        self.assertEqual(resolved, emitted)
        self.assertEqual(
            ordering.record_deduction_order(record)['regular_deductions'], emitted,
        )

    def test_unknown_keys_sort_last_and_are_never_dropped(self):
        ordered = ordering.order_within_family(
            ['Surprise', 'Tax', 'Mess'], ['Mess', 'Tax'],
        )
        self.assertEqual(ordered, ['Mess', 'Tax', 'Surprise'])


class WaterfallTests(TestCase):
    """The deduction rule itself, now that all nine hand-written copies are one function.

    Pure arithmetic — no fixture needed. This is what decides who goes short when the salary
    cannot cover everything, so it is worth stating explicitly rather than inferring from an
    end-to-end run.
    """

    @staticmethod
    def _items(*pairs):
        return [{'description': name, 'amount': Decimal(amount)} for name, amount in pairs]

    def test_everything_fits(self):
        state = waterfall.WaterfallState(net_salary=Decimal('1000'))
        surviving = waterfall.apply_stage(self._items(('A', '300'), ('B', '200')), state)

        self.assertEqual(len(surviving), 2)
        self.assertEqual(state.net_salary, Decimal('500'))
        self.assertEqual(state.total_deductions, Decimal('500'))
        self.assertEqual(state.outstanding, {})
        self.assertFalse(state.carry_forward)

    def test_the_item_that_does_not_fit_is_part_paid(self):
        state = waterfall.WaterfallState(net_salary=Decimal('500'))
        surviving = waterfall.apply_stage(self._items(('A', '300'), ('B', '400')), state)

        self.assertEqual(state.net_salary, Decimal('0'))
        self.assertEqual(state.total_deductions, Decimal('500'))
        # B took the remaining 200; the other 200 is carried.
        self.assertEqual(surviving[1]['amount'], Decimal('200'))
        self.assertEqual(state.outstanding, {'Outstanding B': 200.0})
        self.assertEqual(state.total_outstanding, Decimal('200'))
        self.assertTrue(state.carry_forward)
        self.assertIsNotNone(surviving[1]['explanation'])

    def test_items_after_the_shortfall_are_carried_whole_and_dropped(self):
        state = waterfall.WaterfallState(net_salary=Decimal('500'))
        surviving = waterfall.apply_stage(
            self._items(('A', '400'), ('B', '300'), ('C', '250')), state,
        )

        # A paid in full, B part-paid, C never happened — so C is not a line item.
        self.assertEqual([item['description'] for item in surviving], ['A', 'B'])
        self.assertEqual(state.outstanding,
                         {'Outstanding B': 200.0, 'Outstanding C': 250.0})
        self.assertEqual(state.total_outstanding, Decimal('450'))

    def test_carry_forward_latches_across_stages(self):
        state = waterfall.WaterfallState(net_salary=Decimal('100'))
        waterfall.apply_stage(self._items(('A', '400')), state)
        self.assertTrue(state.carry_forward)

        # A later stage collects nothing even though it is called with the same state.
        surviving = waterfall.apply_stage(self._items(('B', '50')), state)

        self.assertEqual(surviving, [])
        self.assertEqual(state.outstanding['Outstanding B'], 50.0)

    def test_a_repeated_description_accumulates_rather_than_overwrites(self):
        """The hand-written stages assigned, losing the first of two identical keys."""
        state = waterfall.WaterfallState(net_salary=Decimal('0'))
        waterfall.apply_stage(self._items(('Mess Fooding', '300'),
                                          ('Mess Fooding', '200')), state)

        self.assertEqual(state.outstanding, {'Outstanding Mess Fooding': 500.0})
        self.assertEqual(state.total_outstanding, Decimal('500'))

    def test_an_exact_fit_does_not_set_carry_forward(self):
        state = waterfall.WaterfallState(net_salary=Decimal('300'))
        surviving = waterfall.apply_stage(self._items(('A', '300')), state)

        self.assertEqual(len(surviving), 1)
        self.assertEqual(state.net_salary, Decimal('0'))
        self.assertFalse(state.carry_forward)
        self.assertEqual(state.outstanding, {})


class AdvanceRecoveryStatusTests(PayrollEngineTestCase):
    """1.7 — an approved-but-undisbursed advance is money the employee never received."""

    def test_undisbursed_advance_is_not_recovered(self):
        self._advance(self.employee_a, status='APPROVED')
        run = self._payroll_run(self.period_jan, [self.location_a], [self.employee_a])

        result = PayrollUtils._calculate_advance_deductions(
            employee=self.employee_a, pay_period=self.period_jan,
        )

        self.assertEqual(result['advance_deductions'], Decimal('0.00'))
        self.assertEqual(result['line_items'], [])

    def test_disbursed_advance_is_recovered(self):
        self._advance(self.employee_a, status='DISBURSED')

        result = PayrollUtils._calculate_advance_deductions(
            employee=self.employee_a, pay_period=self.period_jan,
        )

        self.assertEqual(result['advance_deductions'], Decimal('1000.00'))


class AddEmployeesToRunTests(PayrollEngineTestCase):
    """4.1 — adding somebody after calculation, without rebuilding the whole run."""

    def _utils(self, data=None):
        """PayrollUtils bound to a request carrying `data`, with permission checks stubbed."""
        from unittest.mock import patch

        request = type('Request', (), {})()
        request.data = data or {}
        request.query_params = {}
        request.user = type(
            'User', (),
            {'username': 'tester', 'is_superuser': True, 'is_authenticated': True},
        )()

        utils = PayrollUtils(request)
        # can_action reads the caller's company scope from the auth layer, which this
        # engine-level test does not stand up.
        self._patch = patch.object(PrivateUserData, 'can_action', return_value=True)
        self._patch.start()
        self.addCleanup(self._patch.stop)
        return utils

    def _calculated_run(self, employees, locations=None):
        run = self._payroll_run(
            self.period_jan, locations or [self.location_a], employees,
        )
        for employee in employees:
            self._calculate(run, employee)
        run.status = 'CALCULATED'
        run.include_loans = True
        run.include_advances = True
        run.save()
        return run

    def test_a_named_employee_is_added_and_calculated(self):
        run = self._calculated_run([self.employee_a])
        newcomer = self._employee('EMP-C', self.location_a)

        utils = self._utils({'employee_ids': [newcomer.pk]})
        run, added, errors = utils.add_employees_to_run(run.pk)

        self.assertEqual(errors, [])
        self.assertEqual([record.employee_id for record in added], [newcomer.pk])
        self.assertTrue(
            PayrollRecord.objects.filter(payroll_run=run, employee=newcomer).exists(),
        )
        self.assertIn(newcomer, run.employees.all())

    def test_an_employee_removed_from_the_run_can_be_added_back(self):
        """The old delete removed only the live record and left its mirror behind, which
        then failed the (payroll_run, employee) unique key when the employee came back."""
        run = self._calculated_run(
            [self.employee_a, self.employee_b], [self.location_a, self.location_b],
        )
        PayrollRecord.objects.filter(payroll_run=run, employee=self.employee_b).delete()
        run.employees.remove(self.employee_b)
        self.assertTrue(PayrollRecordSystemGenerated.objects.filter(
            payroll_run=run, employee=self.employee_b).exists())

        utils = self._utils({'employee_ids': [self.employee_b.pk]})
        run, added, errors = utils.add_employees_to_run(run.pk)

        self.assertEqual(errors, [])
        self.assertEqual([record.employee_id for record in added], [self.employee_b.pk])
        self.assertEqual(PayrollRecordSystemGenerated.objects.filter(
            payroll_run=run, employee=self.employee_b).count(), 1)

    def test_the_existing_records_are_left_alone(self):
        """The whole point: a late addition must not rebuild the rest of the run."""
        run = self._calculated_run([self.employee_a])
        original = PayrollRecord.objects.get(payroll_run=run, employee=self.employee_a)
        original.remarks = 'edited by hand on the sheet'
        original.save(skip_recalculate=True)
        newcomer = self._employee('EMP-C', self.location_a)

        utils = self._utils({'employee_ids': [newcomer.pk]})
        utils.add_employees_to_run(run.pk)

        original.refresh_from_db()
        self.assertEqual(original.remarks, 'edited by hand on the sheet')
        self.assertEqual(original.pk, PayrollRecord.objects.get(
            payroll_run=run, employee=self.employee_a).pk)

    def test_a_whole_location_can_be_added(self):
        run = self._calculated_run([self.employee_a])
        self._employee('EMP-C', self.location_b)
        self._employee('EMP-D', self.location_b)

        utils = self._utils({'location_ids': [self.location_b.pk]})
        run, added, errors = utils.add_employees_to_run(run.pk)

        self.assertEqual(
            sorted(record.employee_id for record in added), ['EMP-B', 'EMP-C', 'EMP-D'],
        )

    def test_run_totals_are_updated(self):
        run = self._calculated_run([self.employee_a])
        before = run.total_net_pay
        self._employee('EMP-C', self.location_a)

        utils = self._utils({'location_ids': [self.location_a.pk]})
        run, added, _ = utils.add_employees_to_run(run.pk)

        run.refresh_from_db()
        self.assertGreater(run.total_net_pay, before)
        self.assertEqual(run.total_employees,
                         PayrollRecord.objects.filter(payroll_run=run).count())

    def test_someone_already_in_the_pay_period_is_not_offered(self):
        """A second run in the same period must not double-pay somebody."""
        run_a = self._calculated_run([self.employee_a])
        run_b = self._payroll_run(self.period_jan, [self.location_a], [], 'B')

        utils = self._utils({'employee_ids': [self.employee_a.pk]})
        with self.assertRaises(Exception):
            utils.add_employees_to_run(run_b.pk)

        self.assertEqual(
            PayrollRecord.objects.filter(
                payroll_run__pay_period=self.period_jan, employee=self.employee_a,
            ).count(),
            1,
        )

    def test_an_approved_run_refuses_additions(self):
        run = self._calculated_run([self.employee_a])
        run.status = 'APPROVED'
        run.save()
        self._employee('EMP-C', self.location_a)

        utils = self._utils({'location_ids': [self.location_a.pk]})
        with self.assertRaises(Exception):
            utils.add_employees_to_run(run.pk)

    def test_an_employee_without_a_salary_structure_is_not_offered(self):
        run = self._calculated_run([self.employee_a])
        EmployeeBasicInformation.objects.create(
            employee_id='EMP-NOSTRUCT', employee_first_name='No',
            employee_last_name='Structure', employee_company=self.company,
            employee_department=self.department,
            employee_working_location=self.location_a,
            employee_status='Active', employee_joining_date=date(2024, 1, 1),
        )

        utils = self._utils({'employee_ids': ['EMP-NOSTRUCT']})
        with self.assertRaises(Exception):
            utils.add_employees_to_run(run.pk)

    def test_the_run_settings_are_reused_not_the_defaults(self):
        """A latecomer is paid by the rules the run was calculated with."""
        run = self._calculated_run([self.employee_a])
        run.include_loans = False
        run.save()
        newcomer = self._employee('EMP-C', self.location_a)
        self._loan(newcomer)

        utils = self._utils({'employee_ids': [newcomer.pk]})
        run, added, _ = utils.add_employees_to_run(run.pk)

        # include_loans was off for this run, so no loan was deducted from the newcomer.
        self.assertEqual(added[0].loan_deductions, {})


class ReportingStatusTests(PayrollEngineTestCase):
    """2.1 — the reporting constants drifted from the models and blanked every forecast."""

    def test_reporting_statuses_match_the_models(self):
        self.assertEqual(
            recovery.LOAN_OPEN_STATUSES, tuple(EmployeeLoan.RECOVERABLE_STATUSES),
        )
        self.assertEqual(
            recovery.ADVANCE_OPEN_STATUSES, tuple(SalaryAdvance.PAID_STATUSES),
        )
        # The specific regression: DISBURSED is what disbursement writes, and it was absent
        # from all four constants, so nothing payroll actually recovers from was reportable.
        for constant in (recovery.LOAN_OPEN_STATUSES, recovery.LOAN_DISBURSED_STATUSES,
                         recovery.ADVANCE_OPEN_STATUSES, recovery.ADVANCE_DISBURSED_STATUSES):
            self.assertIn('DISBURSED', constant)

    def test_open_helpers_find_a_disbursed_record(self):
        loan = self._loan(self.employee_a, status='DISBURSED')
        advance = self._advance(self.employee_a, status='DISBURSED')

        self.assertIn(loan, recovery.open_loans(EmployeeLoan.objects.all()))
        self.assertIn(advance, recovery.open_advances(SalaryAdvance.objects.all()))

    def test_forward_schedule_covers_a_disbursed_loan(self):
        loan = self._loan(self.employee_a, amount='3000.00', installment='1000.00')
        periods = [self.period_jan, self.period_feb]

        schedule = recovery.loan_forward_schedule([loan], periods)

        self.assertEqual(sum(slot['total'] for slot in schedule), Decimal('2000.00'))
        self.assertEqual(schedule[0]['rows'][0]['record'], loan)


class FuturePeriodTests(PayrollEngineTestCase):
    """2.2 — the 'forward' schedule window pointed at the oldest unprocessed periods."""

    def test_window_starts_at_the_anchor_not_at_the_oldest_open_period(self):
        # December is stale and open; the window must not begin there.
        self.period_dec.payroll_processed_date = date(2025, 1, 2)
        self.period_dec.save()

        periods = recovery.future_periods(self.company, as_of=date(2024, 12, 15))

        self.assertNotIn(self.period_dec, periods)
        self.assertIn(self.period_jan, periods)

    def test_finalized_periods_are_excluded(self):
        self.period_jan.status = 'FINALIZED'
        self.period_jan.save()

        periods = recovery.future_periods(self.company, as_of=date(2024, 12, 1))

        self.assertNotIn(self.period_jan, periods)
        self.assertIn(self.period_feb, periods)

    def test_closed_periods_are_excluded(self):
        self.period_jan.status = 'CLOSED'
        self.period_jan.save()

        periods = recovery.future_periods(self.company, as_of=date(2024, 12, 1))

        self.assertNotIn(self.period_jan, periods)

    def test_window_is_capped_and_ordered(self):
        periods = recovery.future_periods(self.company, count=2, as_of=date(2024, 11, 1))

        self.assertEqual(periods, [self.period_dec, self.period_jan])


class AdminCalculationTests(PayrollEngineTestCase):
    """4.5 — a record added through the Django admin must calculate itself.

    Before this, an admin-added record was saved exactly as typed: base_salary whatever was
    entered, every deduction blob empty, no line items, and no PayrollRecordSystemGenerated
    sibling — which every export pairs and mark_as_paid looks up.
    """

    def setUp(self):
        super().setUp()
        # Both sites: employee_b, the latecomer these tests add, is paid at location_b, and an
        # employee is only calculated into a run that covers their payroll location.
        self.run = self._payroll_run(
            self.period_jan, [self.location_a, self.location_b], [self.employee_a],
            name='Admin Run',
        )
        # calculate_employees_on_run reads these off the run, so they have to be set on it
        # rather than passed — that is the whole point of the method.
        self.run.include_loans = True
        self.run.include_advances = True
        self.run.save()
        PayrollUtils._calculate_employee_payroll(
            self.settings, self.run, self.employee_a,
            include_overtime=False, include_bonuses=False,
            include_loans=True, include_advances=True,
        )
        PayrollUtils.recalculate_run_totals(self.run)

    def test_calculating_a_latecomer_produces_a_full_record(self):
        # With a loan to recover, so the record has something to itemise — the engine
        # writes line items for the components, not for the bare base salary.
        self._loan(self.employee_b)
        self.run.employees.add(self.employee_b)

        records, errors = PayrollUtils.calculate_employees_on_run(self.run, [self.employee_b])

        self.assertEqual(errors, [])
        self.assertEqual(len(records), 1)
        record = records[0]
        self.assertEqual(record.base_salary, Decimal('30000.00'))
        self.assertEqual(record.net_salary, Decimal('29000.00'))
        self.assertEqual(
            sum(Decimal(str(v)) for v in record.loan_deductions.values()),
            Decimal('1000.00'),
        )
        # Line items are what deduction_column_order recovers the serial order from, so an
        # admin-added record without them would have no place in the sheet's columns.
        self.assertTrue(
            record.line_items.filter(line_item_type__startswith='MONTHLY-LOAN-').exists()
        )

    def test_the_system_generated_sibling_is_written_too(self):
        """Without it the record cannot be exported and cannot be marked paid."""
        self.run.employees.add(self.employee_b)

        PayrollUtils.calculate_employees_on_run(self.run, [self.employee_b])

        self.assertTrue(
            PayrollRecordSystemGenerated.objects
            .filter(payroll_run=self.run, employee=self.employee_b).exists()
        )

    def test_the_run_settings_are_used_not_the_defaults(self):
        """A latecomer is paid by the rules the rest of the run was paid by."""
        loan = self._loan(self.employee_b)
        self.run.include_loans = False
        self.run.save()
        self.run.employees.add(self.employee_b)

        records, _ = PayrollUtils.calculate_employees_on_run(self.run, [self.employee_b])

        self.assertEqual(records[0].loan_deductions, {})
        loan.refresh_from_db()
        self.assertEqual(loan.remaining_balance, Decimal('12000.00'))

    def test_an_employee_without_a_salary_structure_is_reported_not_raised(self):
        """One bad employee must not abort the batch and lose the others' reasons."""
        stray = EmployeeBasicInformation.objects.create(
            employee_id='EMP-NO-STRUCT', employee_first_name='No', employee_last_name='Struct',
            employee_company=self.company, employee_department=self.department,
            employee_working_location=self.location_a, employee_status='Active',
            employee_joining_date=date(2024, 1, 1),
        )

        records, errors = PayrollUtils.calculate_employees_on_run(
            self.run, [stray, self.employee_b],
        )

        self.assertEqual(len(records), 1)
        self.assertEqual(records[0].employee, self.employee_b)
        self.assertEqual(len(errors), 1)
        self.assertIn('EMP-NO-STRUCT', errors[0])

    def test_the_run_totals_follow_the_new_record(self):
        self.run.employees.add(self.employee_b)
        PayrollUtils.calculate_employees_on_run(self.run, [self.employee_b])

        PayrollUtils.recalculate_run_totals(self.run)

        self.run.refresh_from_db()
        self.assertEqual(self.run.total_employees, 2)
        self.assertEqual(
            self.run.total_net_pay,
            sum(record.net_salary for record in self.run.payroll_records.all()),
        )

    def test_calculating_nobody_is_a_no_op(self):
        records, errors = PayrollUtils.calculate_employees_on_run(self.run, [])

        self.assertEqual((records, errors), ([], []))


class AdminHookWiringTests(PayrollEngineTestCase):
    """The admin hooks themselves — that they call the engine, and refuse when locked.

    Deliberately exercised through the ModelAdmin methods Django calls, because the bug
    being fixed was that nothing called the engine at all.
    """

    def setUp(self):
        super().setUp()
        from django.contrib import admin as django_admin
        from service_payroll.admin import PayrollRecordAdmin, PayrollRunAdmin

        # Both sites: employee_b, the latecomer these tests add, is paid at location_b, and an
        # employee is only calculated into a run that covers their payroll location.
        self.run = self._payroll_run(
            self.period_jan, [self.location_a, self.location_b], [self.employee_a],
            name='Admin Run',
        )
        self.run.include_loans = True
        self.run.save()

        self.run_admin = PayrollRunAdmin(PayrollRun, django_admin.site)
        self.record_admin = PayrollRecordAdmin(PayrollRecord, django_admin.site)
        # message_user needs the messages middleware; the hooks are what is under test.
        self.messages = []
        for site_admin in (self.run_admin, self.record_admin):
            site_admin.message_user = (
                lambda request, message, level=None, *a, **kw: self.messages.append(message)
            )

    def _form_for(self, instance):
        # ModelAdmin.save_related calls form.save_m2m(); the M2M is already set here.
        return SimpleNamespace(instance=instance, save_m2m=lambda: None)

    def test_adding_an_employee_to_the_run_calculates_them(self):
        self.run.employees.add(self.employee_b)

        self.run_admin.save_related(None, self._form_for(self.run), [], change=True)

        self.assertTrue(
            PayrollRecord.objects.filter(payroll_run=self.run, employee=self.employee_b).exists()
        )

    def test_employees_already_calculated_are_not_calculated_twice(self):
        self.run.employees.add(self.employee_b)
        self.run_admin.save_related(None, self._form_for(self.run), [], change=True)
        first = PayrollRecord.objects.get(payroll_run=self.run, employee=self.employee_b)

        self.run_admin.save_related(None, self._form_for(self.run), [], change=True)

        self.assertEqual(
            PayrollRecord.objects.filter(payroll_run=self.run, employee=self.employee_b).count(), 1
        )
        self.assertEqual(
            PayrollRecord.objects.get(payroll_run=self.run, employee=self.employee_b).pk, first.pk
        )

    def test_an_approved_run_is_refused_not_recalculated(self):
        """The ERP accrual voucher points at these numbers."""
        self.run.status = 'APPROVED'
        self.run.save()
        self.run.employees.add(self.employee_b)

        self.run_admin.save_related(None, self._form_for(self.run), [], change=True)

        self.assertFalse(
            PayrollRecord.objects.filter(payroll_run=self.run, employee=self.employee_b).exists()
        )
        self.assertTrue(any('APPROVED' in message for message in self.messages))

    def test_a_record_added_through_the_record_admin_is_calculated(self):
        record = PayrollRecord(
            payroll_run=self.run, employee=self.employee_b, base_salary=Decimal('0.00'),
        )

        self.record_admin.save_model(None, record, form=None, change=False)

        calculated = PayrollRecord.objects.get(payroll_run=self.run, employee=self.employee_b)
        # Saved as typed it would have been 0.00 with no sibling and no line items.
        self.assertEqual(calculated.base_salary, Decimal('30000.00'))
        self.assertTrue(
            PayrollRecordSystemGenerated.objects
            .filter(payroll_run=self.run, employee=self.employee_b).exists()
        )

    def test_editing_an_existing_record_keeps_the_manual_correction(self):
        """Editing is how an operator makes a deliberate change; do not overwrite it."""
        record = PayrollRecord.objects.create(
            payroll_run=self.run, employee=self.employee_b,
            base_salary=Decimal('12345.00'), remarks='hand-corrected',
        )

        self.record_admin.save_model(None, record, form=None, change=True)

        record.refresh_from_db()
        self.assertEqual(record.base_salary, Decimal('12345.00'))
        self.assertEqual(record.remarks, 'hand-corrected')


class EmployeeLocationColumnTests(PayrollEngineTestCase):
    """4.3 — the sheet's Employee Location column, used for filtering and bulk disbursement."""

    def _serialized(self, employee):
        from service_payroll.serializers import PayrollRecordSerializer
        run = self._payroll_run(self.period_jan, [self.location_a], [employee])
        record = self._calculate(run, employee)
        return PayrollRecordSerializer(record).data

    def test_the_short_name_is_reported(self):
        self.assertEqual(self._serialized(self.employee_a)['employee_location_short'], 'SA')

    def test_the_salary_location_wins_over_the_working_location(self):
        """Payroll pays against the salary location, so the column must name that one."""
        self.employee_a.employee_salary_location = self.location_b
        self.employee_a.save()

        self.assertEqual(self._serialized(self.employee_a)['employee_location_short'], 'SB')

    def test_a_location_without_a_short_name_falls_back_to_its_name(self):
        self.location_a.short_name = None
        self.location_a.save()

        self.assertEqual(
            self._serialized(self.employee_a)['employee_location_short'], 'Site A',
        )

    def test_an_employee_with_no_location_is_blank_not_an_error(self):
        self.employee_a.employee_working_location = None
        self.employee_a.save()

        self.assertEqual(self._serialized(self.employee_a)['employee_location_short'], '')


class DeductionOrderExportTests(PayrollEngineTestCase):
    """4.2 — the exported sheet must use the engine's column order, not alphabetical.

    The template this produces is re-uploaded through bulk_update_from_excel, so an
    operator reconciles it against the on-screen sheet by eye. Alphabetical order made the
    two disagree column for column.
    """

    def test_order_within_family_follows_the_engine_not_the_alphabet(self):
        engine_order = ['Mess Fooding', 'Advance Salary', 'Personal Loan']
        columns = ['Personal Loan', 'Advance Salary', 'Mess Fooding']

        self.assertEqual(
            ordering.order_within_family(columns, engine_order),
            ['Mess Fooding', 'Advance Salary', 'Personal Loan'],
        )

    def test_unknown_columns_sort_last_and_are_never_dropped(self):
        """A column typed in by hand still has to appear somewhere stable."""
        ordered = ordering.order_within_family(
            ['Zebra Levy', 'Personal Loan', 'Apple Levy'], ['Personal Loan'],
        )

        self.assertEqual(ordered, ['Personal Loan', 'Apple Levy', 'Zebra Levy'])

    def test_flatten_concatenates_families_in_waterfall_order(self):
        flat = ordering.flatten({
            ordering.LOAN_FAMILY: ['Personal Loan'],
            ordering.ATTENDANCE_FAMILY: ['Absent Deduction'],
            ordering.TAX_FAMILY: ['Monthly Tax'],
        })

        self.assertEqual(flat, ['Absent Deduction', 'Monthly Tax', 'Personal Loan'])

    def test_the_export_order_matches_the_engine_order_for_a_real_run(self):
        self._loan(self.employee_a)
        self._advance(self.employee_a)
        run = self._payroll_run(self.period_jan, [self.location_a], [self.employee_a])
        self._calculate(run, self.employee_a)

        engine_order = ordering.deduction_column_order(run)
        flat = ordering.flatten(engine_order)

        # Loan is recovered before advance — the waterfall's rule, and the reason advance
        # is the family that goes short when the salary cannot cover everything.
        loan_keys = engine_order[ordering.LOAN_FAMILY]
        advance_keys = engine_order[ordering.ADVANCE_FAMILY]
        self.assertTrue(loan_keys and advance_keys)
        self.assertLess(flat.index(loan_keys[0]), flat.index(advance_keys[0]))


class SystemOwnedDeductionTests(PayrollEngineTestCase):
    """The record-edit path must not take statutory amounts from the request.

    ``update_payroll_record_calculation`` re-runs the maths with user-supplied figures, and
    it used to accept *every* figure — including the regular (Mess Fooding and friends) and
    tax deductions. An operator editing the record sheet could therefore lower, or raise,
    their own statutory deductions, and the run would happily persist it.

    Those two families are now always taken from the fresh system calculation. The families
    the operator legitimately owns — loans, advances, attendance — are still honoured, so
    this pins both halves: what the request may change and what it may not.
    """

    def _configured_deduction(self, amount='2000.00'):
        deduction = DeductionType.objects.create(
            company=self.company, deduction_name='Welfare Fund', deduction_code='WELF',
            category='OTHER', calculation_type='FIXED',
            default_amount=Decimal(amount), is_active=True,
        )
        self.structure.deductions.add(deduction)
        return deduction

    def _calculated_record(self):
        run = self._payroll_run(self.period_jan, [self.location_a], [self.employee_a])
        self._calculate(run, self.employee_a)
        return PayrollRecord.objects.get(payroll_run=run, employee=self.employee_a)

    def _edit(self, record, **overrides):
        payload = {
            'id': record.pk,
            'base_salary': str(record.base_salary),
            'allowances': record.allowances or {},
            'attendance_deductions': record.attendance_deductions or {},
            'loan_deductions': record.loan_deductions or {},
            'advance_deductions': record.advance_deductions or {},
        }
        payload.update(overrides)
        PayrollUtils.update_payroll_record_calculation(payload)
        record.refresh_from_db()
        return record

    def test_a_lowered_regular_deduction_in_the_request_is_ignored(self):
        self._configured_deduction('2000.00')
        record = self._calculated_record()
        self.assertEqual(Decimal(str(record.regular_deductions['Welfare Fund'])),
                         Decimal('2000.00'))

        record = self._edit(record, regular_deductions={'Welfare Fund': 1.0})

        self.assertEqual(Decimal(str(record.regular_deductions['Welfare Fund'])),
                         Decimal('2000.00'))

    def test_a_raised_regular_deduction_in_the_request_is_ignored(self):
        self._configured_deduction('2000.00')
        record = self._calculated_record()

        record = self._edit(record, regular_deductions={'Welfare Fund': 25000.0})

        self.assertEqual(Decimal(str(record.regular_deductions['Welfare Fund'])),
                         Decimal('2000.00'))

    def test_a_deduction_the_request_omits_entirely_is_still_taken(self):
        """Dropping the key is the cheapest way to evade a deduction, so it is worth its own case."""
        self._configured_deduction('2000.00')
        record = self._calculated_record()

        record = self._edit(record, regular_deductions={})

        self.assertEqual(Decimal(str(record.regular_deductions['Welfare Fund'])),
                         Decimal('2000.00'))

    def test_loan_recovery_is_still_taken_from_the_request(self):
        """The operator does own this one — a partial recovery is a legitimate edit."""
        self._loan(self.employee_a, installment='1000.00')
        run = self._payroll_run(self.period_jan, [self.location_a], [self.employee_a])
        # The edit path reads include_loans off the *run*, not from its caller's arguments,
        # so a run left at the model default ignores loan_deductions in the request.
        run.include_loans = True
        run.save()
        self._calculate(run, self.employee_a)
        record = PayrollRecord.objects.get(payroll_run=run, employee=self.employee_a)
        description = next(iter(record.loan_deductions))

        record = self._edit(record, loan_deductions={description: 400.0})

        self.assertEqual(Decimal(str(record.loan_deductions[description])),
                         Decimal('400.00'))


class EchoedDeductionTests(PayrollEngineTestCase):
    """A figure the client merely echoed back is not an operator's edit.

    The record sheet posts the *whole row*, so every deduction the record already held
    arrives looking exactly like a deliberate override. Taken at face value it re-bills a
    number nobody chose, and the two families that hurt are the two the waterfall rewrites:

    * ``attendance_deductions`` comes back priced off the *old* day counts and overwrote the
      figures just re-derived from the new ones, so editing days_present moved the day count
      and nothing else — not Total Income, not Net Wages;
    * ``loan_deductions`` comes back holding what the waterfall *part-paid*, not the
      installment, so a loan short-paid once stayed capped at that figure for life.

    The scenario these were reported from: a 20,000 loan and a 15,000 advance, both single
    instalment, against a salary that only 7 days of attendance had earned.
    """

    def _run_with_recoveries(self):
        run = self._payroll_run(self.period_jan, [self.location_a], [self.employee_a])
        run.include_loans = True
        run.include_advances = True
        run.save()
        return run

    def _edit(self, record, **overrides):
        """The payload the sheet actually sends: the whole row, echoed back."""
        payload = {
            'id': record.pk,
            'base_salary': str(record.base_salary),
            'allowances': record.allowances or {},
            'attendance_deductions': record.attendance_deductions or {},
            'loan_deductions': record.loan_deductions or {},
            'advance_deductions': record.advance_deductions or {},
            'outstanding_deductions_for_current_month':
                record.outstanding_deductions_for_current_month or {},
            'days_present': record.days_present,
        }
        payload.update(overrides)
        PayrollUtils.update_payroll_record_calculation(payload)
        record.refresh_from_db()
        return record

    def test_an_echoed_part_paid_loan_is_rebilled_at_the_full_installment(self):
        # An installment far larger than the salary, so the waterfall part-pays it and
        # stores the part-payment where the installment used to be.
        self._loan(self.employee_a, amount='200000.00', installment='200000.00')
        run = self._run_with_recoveries()
        self._calculate(run, self.employee_a)
        record = PayrollRecord.objects.get(payroll_run=run, employee=self.employee_a)
        description = next(iter(record.loan_deductions))
        part_paid = Decimal(str(record.loan_deductions[description]))
        self.assertLess(part_paid, Decimal('200000.00'))

        # Nothing edited but the echo itself.
        record = self._edit(record)

        # The installment is re-derived, so the shortfall carried forward is the full
        # remainder rather than nothing. Before the fix the echoed part-payment became the
        # bill, it fitted exactly, and the carry-forward silently vanished.
        self.assertEqual(
            Decimal(str(record.original_loan_deductions[description])),
            Decimal('200000.00'),
        )
        self.assertGreater(
            Decimal(str(record.outstanding_deductions_for_current_month
                        .get(f'Outstanding {description}', 0))),
            Decimal('0.00'),
        )

    def _mostly_absent(self, record):
        """Price the row off a heavy absence, so there is an attendance deduction to echo."""
        working_days = record.total_working_days
        return self._edit(
            record, days_present=1, days_absent=working_days - 1,
        )

    def test_an_echoed_attendance_deduction_does_not_survive_a_day_count_edit(self):
        run = self._run_with_recoveries()
        self._calculate(run, self.employee_a)
        record = PayrollRecord.objects.get(payroll_run=run, employee=self.employee_a)

        record = self._mostly_absent(record)
        # Earned pay: absence is unpaid, reported for information - not a deduction.
        self.assertNotIn('Absent Deduction', record.attendance_deductions or {})
        absent_unpaid = Decimal(str(record.unpaid_attendance['Absent Deduction']))
        absent_pay = Decimal(str(record.net_salary))

        # The reported edit: move the day counts and change nothing else. The old figures
        # ride along in the payload and must not survive the re-pricing.
        record = self._edit(record, days_present=record.total_working_days, days_absent=0,
                            unpaid_attendance=record.unpaid_attendance)

        self.assertLess(
            Decimal(str((record.unpaid_attendance or {}).get('Absent Deduction', 0))),
            absent_unpaid,
        )
        self.assertGreater(Decimal(str(record.net_salary)), absent_pay)

    def test_a_typed_absent_figure_is_ignored_and_a_late_override_honoured(self):
        """Absence is derived from the day counts; the late penalty is still the operator's."""
        run = self._run_with_recoveries()
        self._calculate(run, self.employee_a)
        record = PayrollRecord.objects.get(payroll_run=run, employee=self.employee_a)
        record = self._mostly_absent(record)
        gross = record.gross_salary

        # The day counts ride along, as the sheet sends them; only the money changes.
        record = self._edit(record, days_present=record.days_present,
                            days_absent=record.days_absent,
                            attendance_deductions={'Absent Deduction': 250.0,
                                                   'Late Deduction': 120.0})

        self.assertNotIn('Absent Deduction', record.attendance_deductions)
        self.assertEqual(Decimal(str(record.attendance_deductions['Late Deduction'])),
                         Decimal('120.00'))
        self.assertEqual(record.gross_salary, gross)

    def test_an_override_on_two_loans_of_one_type_is_split_across_both(self):
        """One column, two loans: the override is the column's total, not each loan's."""
        first = self._loan(self.employee_a, amount='12000.00', installment='1000.00')
        second = self._loan(self.employee_a, amount='12000.00', installment='1000.00')
        run = self._run_with_recoveries()
        self._calculate(run, self.employee_a)
        record = PayrollRecord.objects.get(payroll_run=run, employee=self.employee_a)
        description = next(iter(record.loan_deductions))

        record = self._edit(record, loan_deductions={description: 1500.0})

        # The column totals what the operator asked for...
        self.assertEqual(Decimal(str(record.loan_deductions[description])),
                         Decimal('1500.00'))
        # ...and both loans still carry their own line item, so approval credits each.
        recovered = {
            item.loan_id: item.amount
            for item in PayrollLineItem.objects.filter(
                payroll_record=record, loan__isnull=False,
            )
        }
        self.assertEqual(recovered.keys(), {first.pk, second.pk})
        self.assertEqual(sum(recovered.values()), Decimal('1500.00'))

    def test_an_echoed_advance_recovery_falls_back_to_the_system_figure(self):
        self._advance(self.employee_a, amount='6000.00')
        run = self._run_with_recoveries()
        self._calculate(run, self.employee_a)
        record = PayrollRecord.objects.get(payroll_run=run, employee=self.employee_a)
        system_figure = Decimal(str(record.original_advance_deductions['Advance Recovery']))

        record = self._edit(record)

        self.assertEqual(
            Decimal(str(record.advance_deductions['Advance Recovery'])), system_figure,
        )


class CarriedToNextPeriodTests(PayrollEngineTestCase):
    """What a record hands forward is not only what it billed and could not collect.

    A recovery carried whole out of one month is correctly *not* re-billed the next — the
    loan and advance calculators net it off against `live_arrears_by_source` — so the next
    month's own carry dict is empty even while it still owes the remainder. Read off the
    stored field alone, a row showing 845 collected against 15,000 owed announced that
    nothing at all was carried forward.
    """

    def test_the_unpaid_part_of_a_brought_forward_arrear_is_carried(self):
        record = SimpleNamespace(
            outstanding_deductions_for_current_month={},
            arrears_owed_at_period_start={
                'Outstanding Personal Loan': 6662.0,
                'Outstanding Advance Recovery': 15000.0,
            },
            outstanding_deductions={
                'Paid Outstanding Personal Loan': 6662.0,
                'Paid Outstanding Advance Recovery': 845.0,
            },
        )

        carried = outstanding_recovery.carried_to_next_period(record)

        # The loan cleared; the advance did not, and 14,155 is still owed.
        self.assertNotIn('Outstanding Personal Loan', carried)
        self.assertEqual(carried['Outstanding Advance Recovery'], 14155.0)

    def test_this_months_own_shortfall_is_added_to_it(self):
        record = SimpleNamespace(
            outstanding_deductions_for_current_month={'Outstanding Mess Fooding': 500.0},
            arrears_owed_at_period_start={'Outstanding Mess Fooding': 200.0},
            outstanding_deductions={'Paid Outstanding Mess Fooding': 50.0},
        )

        carried = outstanding_recovery.carried_to_next_period(record)

        self.assertEqual(carried['Outstanding Mess Fooding'], 650.0)

    def test_collecting_more_than_was_owed_never_reads_as_a_credit(self):
        """A run can collect an arrear raised after the snapshot; that is not money owed back."""
        record = SimpleNamespace(
            outstanding_deductions_for_current_month={},
            arrears_owed_at_period_start={'Outstanding Advance Recovery': 1000.0},
            outstanding_deductions={'Paid Outstanding Advance Recovery': 2500.0},
        )

        self.assertEqual(outstanding_recovery.carried_to_next_period(record), {})

    def test_a_record_that_owes_nothing_carries_nothing(self):
        record = SimpleNamespace(
            outstanding_deductions_for_current_month={},
            arrears_owed_at_period_start={},
            outstanding_deductions={},
        )

        self.assertEqual(outstanding_recovery.carried_to_next_period(record), {})


class RejectionReversesApprovalTests(PayrollEngineTestCase):
    """Rejecting an APPROVED run must undo what approval wrote — not just relabel it.

    `_process_financial_updates` applies *relative* changes: balances are decremented and a
    LoanRepayment / AdvanceRecovery row is appended per deduction. `on_rejected` used to set
    the status back to CALCULATED and stop, so the next approval ran all of it a second time.
    Four reject/approve cycles on one live run left every advance recorded as four times
    recovered, advances wrongly closed as RECOVERED, and the monthly accrual refusing to post
    (utils_payroll_accounting treats those rows as authoritative, so the employee's credits
    stopped matching their earnings).
    """

    def _approved_run_with_recoveries(self):
        """A run in the state approval leaves behind: rows written, balances decremented."""
        loan = self._loan(self.employee_a, amount='12000.00', installment='1000.00')
        advance = self._advance(self.employee_a, amount='6000.00')
        run = self._payroll_run(self.period_jan, [self.location_a], [self.employee_a])
        record = self._calculate(run, self.employee_a)

        LoanRepayment.objects.create(
            loan=loan, pay_period=self.period_jan, payroll_record=record,
            repayment_date=self.period_jan.payment_date, amount_paid=Decimal('1000.00'),
            principal_amount=Decimal('1000.00'), interest_amount=Decimal('0.00'),
        )
        AdvanceRecovery.objects.create(
            advance=advance, pay_period=self.period_jan, payroll_record=record,
            recovery_date=self.period_jan.payment_date,
            amount_recovered=Decimal('1000.00'),
        )
        loan.remaining_balance = Decimal('11000.00')
        loan.total_paid = Decimal('1000.00')
        loan.save(update_fields=['remaining_balance', 'total_paid'])
        advance.remaining_balance = Decimal('5000.00')
        advance.total_recovered = Decimal('1000.00')
        advance.save(update_fields=['remaining_balance', 'total_recovered'])

        run.status = 'APPROVED'
        run.save(update_fields=['status'])
        return run, loan, advance

    def _reject(self, run):
        """Drive the real handler, with everything outside the reversal stubbed out.

        The ERP voucher reversal crosses the network, and the notification tail queries the
        permission registry — neither is what these tests are pinning, and both fail in a
        bare test database.
        """
        from unittest import mock
        from service_payroll.utils.utils_payroll.utils_payroll_signatory_handler import (
            PayrollSignatoryHandler,
        )

        handler = PayrollSignatoryHandler()
        module = 'service_payroll.utils.utils_payroll.utils_payroll_signatory_handler'
        with mock.patch(
            'service_payroll.utils.utils_payroll.utils_payroll_reversal_workflow'
            '.reverse_payroll_run_vouchers', return_value=[],
        ), mock.patch(f'{module}.notification_service'), \
                mock.patch(f'{module}.Permission'), \
                mock.patch(f'{module}.ManagePermission'):
            handler.on_rejected(run.pk, {})

    def test_rejecting_an_approved_run_restores_loan_and_advance_balances(self):
        run, loan, advance = self._approved_run_with_recoveries()

        self._reject(run)

        loan.refresh_from_db()
        advance.refresh_from_db()
        self.assertEqual(loan.remaining_balance, Decimal('12000.00'))
        self.assertEqual(loan.total_paid, Decimal('0.00'))
        self.assertEqual(advance.remaining_balance, Decimal('6000.00'))
        self.assertEqual(advance.total_recovered, Decimal('0.00'))

    def test_rejecting_an_approved_run_deletes_its_recovery_rows(self):
        run, loan, advance = self._approved_run_with_recoveries()

        self._reject(run)

        self.assertEqual(LoanRepayment.objects.filter(loan=loan).count(), 0)
        self.assertEqual(AdvanceRecovery.objects.filter(advance=advance).count(), 0)

    def test_rejecting_returns_the_run_to_calculated(self):
        run, _, _ = self._approved_run_with_recoveries()

        self._reject(run)

        run.refresh_from_db()
        self.assertEqual(run.status, 'CALCULATED')

    def test_reject_then_reapprove_recovers_each_deduction_exactly_once(self):
        """The four-cycle corruption, in miniature: reject and approve twice over."""
        from service_payroll.utils.utils_payroll.utils_payroll_approval import (
            PayrollApprovalUtil,
        )

        run, loan, advance = self._approved_run_with_recoveries()

        for _ in range(2):
            self._reject(run)
            run.refresh_from_db()
            run.status = 'APPROVED'
            run.save(update_fields=['status'])
            PayrollApprovalUtil()._process_financial_updates(run)

        self.assertLessEqual(
            AdvanceRecovery.objects.filter(advance=advance).count(), 1,
            'A reject/approve cycle wrote a second recovery row for one deduction.',
        )
        advance.refresh_from_db()
        self.assertLessEqual(
            advance.total_recovered, advance.advance_amount,
            'Advance recorded as recovered beyond the amount advanced.',
        )

    def test_rejecting_gives_back_the_arrears_it_collected(self):
        """The path ERP actually takes, over the ledger that had no balance behind it.

        `on_rejected` is the production entry point, and it reverses through the same
        workflow — so the arrears an earlier period was still owed have to be owed again
        before the run is corrected and recalculated.
        """
        earlier = self._payroll_run(
            self.period_dec, [self.location_a], [self.employee_a], 'December',
        )
        arrears = OutstandingDeductions.objects.create(
            employee=self.employee_a, payroll_run=earlier,
            payroll_record=PayrollRecord.objects.create(
                payroll_run=earlier, employee=self.employee_a),
            total_outstanding=Decimal('4000.00'),
            outstanding={'Outstanding Mess Fooding': 4000.0},
        )
        run, _, _ = self._approved_run_with_recoveries()
        outstanding_recovery.consume(
            OutstandingDeductions, self.employee_a, run,
            Decimal('30000.00'), Decimal('0.00'), 'MONTHLY-OUTSTANDING-TEST',
        )
        outstanding_recovery.settle_consumption(run)
        arrears.refresh_from_db()
        self.assertEqual(arrears.total_outstanding, Decimal('0.00'))

        self._reject(run)

        arrears.refresh_from_db()
        self.assertEqual(arrears.total_outstanding, Decimal('4000.00'))
        self.assertEqual(arrears.outstanding['Outstanding Mess Fooding'], 4000.0)

    def test_a_finalized_run_is_only_relabelled(self):
        """Nothing was written before approval, so rejection must not attempt a reversal."""
        loan = self._loan(self.employee_a)
        run = self._payroll_run(self.period_jan, [self.location_a], [self.employee_a])
        run.status = 'FINALIZED'
        run.save(update_fields=['status'])

        self._reject(run)

        run.refresh_from_db()
        loan.refresh_from_db()
        self.assertEqual(run.status, 'CALCULATED')
        self.assertEqual(loan.remaining_balance, Decimal('12000.00'))


class ReversalRestoresArrearsTests(PayrollEngineTestCase):
    """Reversing a run must give back the arrears it collected off an earlier run's row.

    ``reverse_run`` restored every other ledger approval had touched — loan balances,
    advance balances, overtime, bonuses, mess fooding, payments — but never called
    ``reverse_consumption``. So the ``OutstandingDeductions`` row a previous period raised
    stayed drawn down while the deduction that paid it had been reversed in ERP and the
    balance behind it handed back here.

    For an arrear attributed to an advance or a loan the damage was partly self-correcting:
    the restored ``remaining_balance`` gets re-billed next month. For an arrear with **no**
    source it was not correctable at all — mess fooding and tax arrears *are* their own
    ledger, so the money simply stopped being owed by anyone, with no voucher and no payment
    behind it. Cancellation is terminal, so that loss was permanent.
    """

    def _arrears(self, employee, amount='30000.00', key='Outstanding Mess Fooding',
                 sources=None, mirror=True):
        """An arrears row raised by December, for a January run to collect."""
        earlier = self._payroll_run(
            self.period_dec, [self.location_a], [employee], 'December',
        )
        record = PayrollRecord.objects.create(payroll_run=earlier, employee=employee)
        row = OutstandingDeductions.objects.create(
            employee=employee, payroll_run=earlier, payroll_record=record,
            total_outstanding=Decimal(amount), outstanding={key: float(amount)},
            outstanding_sources=sources or {},
        )
        if mirror:
            OutstandingDeductionsSystemGenerated.objects.create(
                employee=employee, payroll_run=earlier,
                payroll_record=PayrollRecordSystemGenerated.objects.create(
                    payroll_run=earlier, employee=employee),
                total_outstanding=Decimal(amount), outstanding={key: float(amount)},
                outstanding_sources=sources or {},
            )
        return row

    def _collect(self, row, net_salary='30000.00', name='January'):
        """A January run that collects against ``row``, then reaches APPROVED."""
        run = self._payroll_run(
            self.period_jan, [self.location_a], [self.employee_a], name,
        )
        for model in (OutstandingDeductions, OutstandingDeductionsSystemGenerated):
            outstanding_recovery.consume(
                model, self.employee_a, run,
                Decimal(net_salary), Decimal('0.00'), 'MONTHLY-OUTSTANDING-TEST',
            )
        run.status = 'APPROVED'
        run.save(update_fields=['status'])
        outstanding_recovery.settle_consumption(run)
        return run

    def _reverse(self, run, **kwargs):
        """Drive the real reversal with only the ERP call stubbed."""
        from unittest import mock
        from service_payroll.utils.utils_payroll.utils_payroll_reversal_workflow import (
            PayrollReversalUtils,
        )

        with mock.patch(
            'service_payroll.utils.utils_payroll.utils_payroll_reversal_workflow'
            '.reverse_payroll_run_vouchers', return_value=[],
        ):
            return PayrollReversalUtils().reverse_run(run, **kwargs)

    # ------------------------------------------------------------ cancellation

    def test_cancelling_gives_back_an_unattributed_arrear(self):
        """The permanent-loss case: mess fooding arrears have no balance behind them."""
        row = self._arrears(self.employee_a, '30000.00')
        run = self._collect(row)

        row.refresh_from_db()
        self.assertEqual(row.total_outstanding, Decimal('0.00'))

        self._reverse(run)

        row.refresh_from_db()
        self.assertEqual(row.total_outstanding, Decimal('30000.00'))
        self.assertEqual(row.outstanding['Outstanding Mess Fooding'], 30000.0)
        self.assertEqual(row.payment_history, [])

    def test_cancelling_gives_back_the_mirror_row_too(self):
        """The "as calculated" copy consumes its own rows and needs its own reversal."""
        self._arrears(self.employee_a, '30000.00')
        run = self._collect(self._arrears(self.employee_a, '0.01', key='Outstanding Other'))

        self._reverse(run)

        mirror = OutstandingDeductionsSystemGenerated.objects.filter(
            employee=self.employee_a, outstanding__has_key='Outstanding Mess Fooding',
        ).first()
        self.assertIsNotNone(mirror)
        self.assertEqual(mirror.total_outstanding, Decimal('30000.00'))

    def test_the_reversal_reports_what_it_restored(self):
        """A reversal that silently restored nothing looks like one with nothing to restore."""
        row = self._arrears(self.employee_a, '30000.00')
        run = self._collect(row)

        summary = self._reverse(run)

        self.assertEqual(summary['arrears_restored'], 2, summary)

    def test_reversing_twice_does_not_give_the_money_back_twice(self):
        row = self._arrears(self.employee_a, '30000.00')
        run = self._collect(row)

        self._reverse(run)
        second = self._reverse(run, set_status=None)

        row.refresh_from_db()
        self.assertEqual(row.total_outstanding, Decimal('30000.00'))
        self.assertEqual(second['arrears_restored'], 0)

    def test_a_cancelled_runs_own_arrears_are_kept_but_not_collectable(self):
        """Its own rows were written by calculation, not approval, so the inverse of
        approval leaves them — and the period scoping is what makes them harmless."""
        run = self._payroll_run(
            self.period_jan, [self.location_a], [self.employee_a], 'January',
        )
        record = PayrollRecord.objects.create(payroll_run=run, employee=self.employee_a)
        own = OutstandingDeductions.objects.create(
            employee=self.employee_a, payroll_run=run, payroll_record=record,
            total_outstanding=Decimal('7000.00'),
            outstanding={'Outstanding Mess Fooding': 7000.0},
        )
        run.status = 'APPROVED'
        run.save(update_fields=['status'])

        self._reverse(run)

        own.refresh_from_db()
        self.assertEqual(own.total_outstanding, Decimal('7000.00'))
        self.assertEqual(
            list(outstanding_recovery.arrears_rows(
                OutstandingDeductions, self.employee_a, self.company, self.period_feb,
            )),
            [],
            'a cancelled run\'s shortfall must not be collectable',
        )

    # --------------------------------------------------------------- rejection

    def test_rejecting_gives_back_the_arrears_and_re_attributes_them(self):
        """Rejection returns the run to CALCULATED for correction; the arrears it drew down
        have to be back before it is recalculated, attribution included."""
        advance = self._advance(self.employee_a, amount='30000.00')
        row = self._arrears(
            self.employee_a, '30000.00', key='Outstanding Advance Recovery',
            sources={'Outstanding Advance Recovery': [
                {'source_type': waterfall.SOURCE_ADVANCE,
                 'source_id': advance.pk, 'amount': 30000.0},
            ]},
        )
        run = self._collect(row)

        self._reverse(run, set_status='CALCULATED')

        row.refresh_from_db()
        run.refresh_from_db()
        self.assertEqual(run.status, 'CALCULATED')
        self.assertEqual(row.total_outstanding, Decimal('30000.00'))
        self.assertEqual(
            row.outstanding_sources['Outstanding Advance Recovery'],
            [{'source_type': waterfall.SOURCE_ADVANCE,
              'source_id': advance.pk, 'amount': 30000.0}],
        )

    # ----------------------------------------------------- the money, end to end

    def test_after_a_reversal_the_debt_is_owed_once_and_billed_once(self):
        """The point of restoring *both* ledgers.

        Approval had decremented the advance and drawn the arrears down. The reversal hands
        the balance back; if it did not also hand the arrears back, the next run would see an
        advance with a full balance and no arrears against it, and would bill a fresh
        installment for money that was supposed to be collected as arrears. Restore both and
        the netting guard sees the debt exactly once.
        """
        advance = self._advance(self.employee_a, amount='30000.00')
        row = self._arrears(
            self.employee_a, '30000.00', key='Outstanding Advance Recovery',
            sources={'Outstanding Advance Recovery': [
                {'source_type': waterfall.SOURCE_ADVANCE,
                 'source_id': advance.pk, 'amount': 30000.0},
            ]},
        )
        run = self._collect(row)
        advance.remaining_balance = Decimal('0.00')
        advance.total_recovered = Decimal('30000.00')
        advance.status = 'RECOVERED'
        advance.save(update_fields=['remaining_balance', 'total_recovered', 'status'])
        AdvanceRecovery.objects.create(
            advance=advance, pay_period=self.period_jan,
            payroll_record=PayrollRecord.objects.create(
                payroll_run=run, employee=self.employee_a),
            recovery_date=self.period_jan.payment_date,
            amount_recovered=Decimal('30000.00'),
        )

        self._reverse(run)

        advance.refresh_from_db()
        row.refresh_from_db()
        # Both halves of the same debt are back, which is the pre-approval state.
        self.assertEqual(advance.remaining_balance, Decimal('30000.00'))
        self.assertEqual(advance.status, 'DISBURSED')
        self.assertEqual(row.total_outstanding, Decimal('30000.00'))

        # And the guard therefore counts it once, so February bills nothing fresh for it.
        carried = outstanding_recovery.live_arrears_by_source(
            OutstandingDeductions, self.employee_a, self.company, self.period_feb,
        )
        self.assertEqual(
            carried[(waterfall.SOURCE_ADVANCE, advance.pk)], Decimal('30000.00'),
        )
        february = self._payroll_run(
            self.period_feb, [self.location_a], [self.employee_a], 'February',
        )
        record = self._calculate(february, self.employee_a)
        self.assertEqual(
            record.advance_deductions, {},
            'the advance was billed again for arrears that are still owed',
        )


class ApprovalIdempotencyTests(PayrollEngineTestCase):
    """`_process_financial_updates` must not count a deduction that already has its row."""

    def test_running_financial_updates_twice_does_not_double_the_recovery(self):
        from service_payroll.utils.utils_payroll.utils_payroll_approval import (
            PayrollApprovalUtil,
        )

        self._loan(self.employee_a, amount='12000.00', installment='1000.00')
        self._advance(self.employee_a, amount='6000.00')
        run = self._payroll_run(self.period_jan, [self.location_a], [self.employee_a])
        self._calculate(run, self.employee_a)

        util = PayrollApprovalUtil()
        util._process_financial_updates(run)
        first_loans = LoanRepayment.objects.filter(payroll_record__payroll_run=run).count()
        first_advances = AdvanceRecovery.objects.filter(payroll_record__payroll_run=run).count()

        util._process_financial_updates(run)

        self.assertEqual(
            LoanRepayment.objects.filter(payroll_record__payroll_run=run).count(),
            first_loans,
            'Approving twice wrote a second LoanRepayment for the same deduction.',
        )
        self.assertEqual(
            AdvanceRecovery.objects.filter(payroll_record__payroll_run=run).count(),
            first_advances,
            'Approving twice wrote a second AdvanceRecovery for the same deduction.',
        )


class AdvanceArrearsAreNotReBilledTests(PayrollEngineTestCase):
    """An advance short-paid in one month must not be billed again in the next.

    Two ledgers describe one debt. ``SalaryAdvance.remaining_balance`` only moves at
    approval, and only for an installment actually collected; the shortfall the waterfall
    could not collect goes to an ``OutstandingDeductions`` row instead. Nothing connected
    them, so the shortfall sat in *both*: the next run re-derived a fresh installment from
    the balance and billed money the arrears row was about to collect. The employee was
    charged twice whenever the salary could cover both, and the arrears half was invisible
    because it arrived in the current month's "Advance Recovery" column rather than under
    "Paid Outstanding Advance Recovery".
    """

    def _big_advance(self, employee, amount='50000.00'):
        """One installment, larger than a month's salary - so it cannot be collected."""
        return SalaryAdvance.objects.create(
            employee=employee, advance_amount=Decimal(amount),
            advance_date=date(2024, 12, 1), recovery_start_period=self.period_dec,
            recovery_installments=1, installment_amount=Decimal(amount),
            remaining_balance=Decimal(amount), status='DISBURSED',
        )

    def _approve(self, run):
        from service_payroll.utils.utils_payroll.utils_payroll_approval import (
            PayrollApprovalUtil,
        )
        PayrollApprovalUtil()._process_financial_updates(run)

    def test_a_short_paid_advance_carries_its_shortfall_with_attribution(self):
        advance = self._big_advance(self.employee_a)
        run = self._payroll_run(self.period_jan, [self.location_a], [self.employee_a])

        self._calculate(run, self.employee_a)

        arrears = OutstandingDeductions.objects.get(
            employee=self.employee_a, payroll_run=run,
        )
        # 50,000 billed against a 30,000 salary: 30,000 collected, 20,000 carried.
        self.assertEqual(arrears.outstanding['Outstanding Advance Recovery'], 20000.0)
        self.assertEqual(
            arrears.outstanding_sources['Outstanding Advance Recovery'],
            [{'source_type': waterfall.SOURCE_ADVANCE,
              'source_id': advance.pk, 'amount': 20000.0}],
        )

    def test_the_shortfall_is_not_billed_again_next_month(self):
        advance = self._big_advance(self.employee_a)
        january = self._payroll_run(
            self.period_jan, [self.location_a], [self.employee_a], 'January',
        )
        self._calculate(january, self.employee_a)
        self._approve(january)

        advance.refresh_from_db()
        self.assertEqual(advance.remaining_balance, Decimal('20000.00'))

        february = self._payroll_run(
            self.period_feb, [self.location_a], [self.employee_a], 'February',
        )
        record = self._calculate(february, self.employee_a)

        # The 20,000 still on the balance is the same 20,000 sitting in arrears, so
        # February bills no fresh installment for it...
        self.assertEqual(record.advance_deductions, {})
        # ...and collects it as arrears instead, under its own column.
        self.assertEqual(
            record.outstanding_deductions['Paid Outstanding Advance Recovery'], 20000.0,
        )

    def test_collecting_the_arrear_settles_the_advance(self):
        advance = self._big_advance(self.employee_a)
        january = self._payroll_run(
            self.period_jan, [self.location_a], [self.employee_a], 'January',
        )
        self._calculate(january, self.employee_a)
        self._approve(january)

        february = self._payroll_run(
            self.period_feb, [self.location_a], [self.employee_a], 'February',
        )
        self._calculate(february, self.employee_a)
        self._approve(february)

        advance.refresh_from_db()
        self.assertEqual(advance.remaining_balance, Decimal('0.00'))
        self.assertEqual(advance.total_recovered, Decimal('50000.00'))
        self.assertEqual(advance.status, 'RECOVERED')

    def test_a_current_month_advance_still_bills_alongside_an_arrear(self):
        """The split the sheet is supposed to show: this month's, and last month's."""
        self._big_advance(self.employee_a)
        january = self._payroll_run(
            self.period_jan, [self.location_a], [self.employee_a], 'January',
        )
        self._calculate(january, self.employee_a)
        self._approve(january)

        # A second, smaller advance taken out this month - nothing to do with the arrear.
        SalaryAdvance.objects.create(
            employee=self.employee_a, advance_amount=Decimal('3000.00'),
            advance_date=date(2025, 2, 1), recovery_start_period=self.period_feb,
            recovery_installments=1, installment_amount=Decimal('3000.00'),
            remaining_balance=Decimal('3000.00'), status='DISBURSED',
        )

        february = self._payroll_run(
            self.period_feb, [self.location_a], [self.employee_a], 'February',
        )
        record = self._calculate(february, self.employee_a)

        self.assertEqual(record.advance_deductions['Advance Recovery'], 3000.0)
        self.assertEqual(
            record.outstanding_deductions['Paid Outstanding Advance Recovery'], 20000.0,
        )

    def test_reversing_the_collection_restores_the_attribution(self):
        """Reversal has to give back which advance owes it, not only how much.

        An arrear handed back without its attribution reads as unattributed next time, and
        the advance is billed a fresh installment for it - the double-bill returning by the
        back door.
        """
        advance = self._big_advance(self.employee_a)
        january = self._payroll_run(
            self.period_jan, [self.location_a], [self.employee_a], 'January',
        )
        self._calculate(january, self.employee_a)
        self._approve(january)

        february = self._payroll_run(
            self.period_feb, [self.location_a], [self.employee_a], 'February',
        )
        self._calculate(february, self.employee_a)

        outstanding_recovery.reverse_consumption(february)

        arrears = OutstandingDeductions.objects.get(
            employee=self.employee_a, payroll_run=january,
        )
        self.assertEqual(arrears.outstanding['Outstanding Advance Recovery'], 20000.0)
        self.assertEqual(
            arrears.outstanding_sources['Outstanding Advance Recovery'],
            [{'source_type': waterfall.SOURCE_ADVANCE,
              'source_id': advance.pk, 'amount': 20000.0}],
        )

    def test_live_arrears_ignores_a_key_already_paid_down(self):
        """A settled allocation must stop suppressing the installment.

        Allocations are left at zero rather than deleted so a reversal can find them again,
        so the lookup has to read the key's remaining amount, not the allocation list.
        """
        advance = self._big_advance(self.employee_a)
        january = self._payroll_run(
            self.period_jan, [self.location_a], [self.employee_a], 'January',
        )
        self._calculate(january, self.employee_a)
        self._approve(january)

        february = self._payroll_run(
            self.period_feb, [self.location_a], [self.employee_a], 'February',
        )
        self._calculate(february, self.employee_a)

        carried = outstanding_recovery.live_arrears_by_source(
            OutstandingDeductions, self.employee_a, self.company, self.period_feb,
        )

        self.assertEqual(
            carried.get((waterfall.SOURCE_ADVANCE, advance.pk), Decimal('0.00')),
            Decimal('0.00'),
        )

    def test_two_arrears_sharing_a_key_are_both_reported(self):
        """The 'Paid Outstanding ...' accumulator used to keep only the last of them.

        The guard tested the raw description against a dict keyed 'Paid <description>', so
        it never matched and reset the running total to zero on every repeat. Total
        deductions counted both; the column and the sheet's Adjust total showed one.
        """
        run = self._payroll_run(self.period_jan, [self.location_a], [self.employee_a])
        for amount in ('1000.00', '2500.00'):
            earlier = self._payroll_run(
                self.period_dec, [self.location_a], [self.employee_a], f'Dec {amount}',
            )
            record = PayrollRecord.objects.create(
                payroll_run=earlier, employee=self.employee_a,
            )
            OutstandingDeductions.objects.create(
                employee=self.employee_a, payroll_run=earlier, payroll_record=record,
                total_outstanding=Decimal(amount),
                outstanding={'Outstanding Mess Fooding': float(amount)},
            )

        result = outstanding_recovery.consume(
            OutstandingDeductions, self.employee_a, run,
            Decimal('30000.00'), Decimal('0.00'), 'MONTHLY-OUTSTANDING-TEST',
        )

        collected = {}
        for item in result['line_items']:
            key = f"Paid {item['description']}"
            collected.setdefault(key, Decimal('0.00'))
            collected[key] += item['amount']

        self.assertEqual(collected['Paid Outstanding Mess Fooding'], Decimal('3500.00'))
        self.assertEqual(result['total_deductions'], Decimal('3500.00'))


class ArrearsArePeriodScopedTests(PayrollEngineTestCase):
    """Arrears belong to the period whose salary fell short, and only earlier ones count.

    The lookup filtered on employee, company and a positive balance, and ordered by
    ``created_at``. Nothing said "earlier period". Periods are routinely calculated out of
    order, so TCL10005 ended up carrying 737,000 of loan arrears raised by a *December* run
    that was created before September's was calculated — and September would have collected
    it first, against a salary the employee had not earned yet.
    """

    def _arrears(self, employee, period, amount, name=None, key='Outstanding Mess Fooding',
                 status='DRAFT'):
        run = self._payroll_run(
            period, [self.location_a], [employee], name or period.period_name,
        )
        run.status = status
        run.save()
        record = PayrollRecord.objects.create(payroll_run=run, employee=employee)
        return OutstandingDeductions.objects.create(
            employee=employee, payroll_run=run, payroll_record=record,
            total_outstanding=Decimal(amount), outstanding={key: float(amount)},
        )

    def _consume(self, run, net_salary='30000.00'):
        return outstanding_recovery.consume(
            OutstandingDeductions, self.employee_a, run,
            Decimal(net_salary), Decimal('0.00'), 'MONTHLY-OUTSTANDING-TEST',
        )

    def test_a_later_periods_arrear_is_not_collected(self):
        """The live failure: a February shortfall must not be collected in January."""
        later = self._arrears(self.employee_a, self.period_feb, '5000.00')
        # Created *before* the January row, which is exactly what made the old
        # `order_by('created_at')` collect it first.
        january = self._payroll_run(
            self.period_jan, [self.location_a], [self.employee_a], 'January',
        )

        result = self._consume(january)

        later.refresh_from_db()
        self.assertEqual(later.total_outstanding, Decimal('5000.00'))
        self.assertEqual(result['total_deductions'], Decimal('0.00'))
        self.assertEqual(result['line_items'], [])

    def test_a_later_periods_arrear_does_not_suppress_this_months_installment(self):
        """The mirror image, and the worse half.

        If a later period's arrear were netted off the installment, the employee would be
        billed nothing this month *and* the arrear would not be collected either — the debt
        would simply stop being recovered.
        """
        advance = SalaryAdvance.objects.create(
            employee=self.employee_a, advance_amount=Decimal('8000.00'),
            advance_date=date(2025, 1, 1), recovery_start_period=self.period_jan,
            recovery_installments=1, installment_amount=Decimal('8000.00'),
            remaining_balance=Decimal('8000.00'), status='DISBURSED',
        )
        record = PayrollRecord.objects.create(
            payroll_run=self._payroll_run(
                self.period_feb, [self.location_a], [self.employee_a], 'February',
            ),
            employee=self.employee_a,
        )
        OutstandingDeductions.objects.create(
            employee=self.employee_a, payroll_run=record.payroll_run,
            payroll_record=record, total_outstanding=Decimal('8000.00'),
            outstanding={'Outstanding Advance Recovery': 8000.0},
            outstanding_sources={'Outstanding Advance Recovery': [
                {'source_type': waterfall.SOURCE_ADVANCE,
                 'source_id': advance.pk, 'amount': 8000.0},
            ]},
        )

        carried = outstanding_recovery.live_arrears_by_source(
            OutstandingDeductions, self.employee_a, self.company, self.period_jan,
        )

        self.assertEqual(carried, {})

    def test_arrears_are_paid_oldest_pay_period_first(self):
        """Oldest *debt*, not oldest row — so the order cannot depend on calculation order."""
        december = self._arrears(self.employee_a, self.period_dec, '20000.00', 'Dec')
        # Raised for an earlier period but created second, to prove the ordering key.
        november = self._pay_period('November 2024', date(2024, 11, 1),
                                    date(2024, 11, 30), date(2024, 12, 5))
        november_arrears = self._arrears(self.employee_a, november, '20000.00', 'Nov')

        january = self._payroll_run(
            self.period_jan, [self.location_a], [self.employee_a], 'January',
        )
        # Only enough to settle one of them.
        self._consume(january, '20000.00')
        outstanding_recovery.settle_consumption(january)

        november_arrears.refresh_from_db()
        december.refresh_from_db()
        self.assertEqual(november_arrears.total_outstanding, Decimal('0.00'))
        self.assertEqual(december.total_outstanding, Decimal('20000.00'))

    def test_two_rows_sharing_a_pay_period_are_both_collected(self):
        """One period, two runs — one per working location. Both debts are real."""
        first = self._arrears(self.employee_a, self.period_dec, '1000.00', 'Dec A')
        second = self._arrears(self.employee_a, self.period_dec, '2000.00', 'Dec B',
                               key='Outstanding Advance Recovery')

        january = self._payroll_run(
            self.period_jan, [self.location_a], [self.employee_a], 'January',
        )
        result = self._consume(january)
        outstanding_recovery.settle_consumption(january)

        first.refresh_from_db()
        second.refresh_from_db()
        self.assertEqual(first.total_outstanding, Decimal('0.00'))
        self.assertEqual(second.total_outstanding, Decimal('0.00'))
        self.assertEqual(result['total_deductions'], Decimal('3000.00'))

    def test_a_cancelled_runs_arrear_is_not_collected(self):
        """Cancelling a run does not clear its arrears, and an employee can be put in a
        replacement run for the same period. A shortfall from a run that was thrown away is
        not a debt anybody should be collecting."""
        cancelled = self._arrears(self.employee_a, self.period_dec, '4000.00',
                                  'Dec cancelled', status='CANCELLED')

        january = self._payroll_run(
            self.period_jan, [self.location_a], [self.employee_a], 'January',
        )
        result = self._consume(january)

        cancelled.refresh_from_db()
        self.assertEqual(cancelled.total_outstanding, Decimal('4000.00'))
        self.assertEqual(result['total_deductions'], Decimal('0.00'))

    def test_reversal_still_reaches_a_row_the_scope_now_excludes(self):
        """Load-bearing: `reverse_consumption` must not inherit the period predicate.

        It gives back what a run actually collected, and runs collected from rows the
        predicate now refuses — both before this change shipped and on any row the scope
        later narrows. Scoping it would strand that money on the row with the employee
        credited for nothing.
        """
        later = self._arrears(self.employee_a, self.period_feb, '5000.00')
        january = self._payroll_run(
            self.period_jan, [self.location_a], [self.employee_a], 'January',
        )
        # A payment made under the old, unscoped behaviour.
        later.outstanding = {'Outstanding Mess Fooding': 2000.0}
        later.total_outstanding = Decimal('2000.00')
        later.payment_history = [{
            'payroll_run_id': january.pk, 'key': 'Outstanding Mess Fooding',
            'amount_paid': 3000.0, 'old_amount': 5000.0, 'new_amount': 2000.0,
        }]
        later.save()

        outstanding_recovery.reverse_consumption(january)

        later.refresh_from_db()
        self.assertEqual(later.total_outstanding, Decimal('5000.00'))
        self.assertEqual(later.outstanding['Outstanding Mess Fooding'], 5000.0)


class ArrearsOwedSnapshotTests(PayrollEngineTestCase):
    """What the employee owed when the period opened, recorded on the record itself.

    Nothing on a payroll record said what was simply *owed*. The outstanding columns are
    either what the record raised — the carry *out* of this month — or what it managed to
    pay, and the recovery returns early when there is no salary left to pay with. So an
    employee whose salary was already exhausted showed a 555,555 advance nowhere at all:
    not on the month that billed it, and not on the month that owed it.
    """

    def _arrears(self, employee, period, amount, key='Outstanding Mess Fooding'):
        run = self._payroll_run(
            period, [self.location_a], [employee], period.period_name,
        )
        record = PayrollRecord.objects.create(payroll_run=run, employee=employee)
        for model, mirror_record in (
            (OutstandingDeductions, record),
            (OutstandingDeductionsSystemGenerated,
             PayrollRecordSystemGenerated.objects.create(
                 payroll_run=run, employee=employee)),
        ):
            model.objects.create(
                employee=employee, payroll_run=run, payroll_record=mirror_record,
                total_outstanding=Decimal(amount), outstanding={key: float(amount)},
            )
        return run

    def test_an_exhausted_salary_still_reports_what_is_owed(self):
        """The October reproduction: consume returns early, the debt must still show."""
        self._arrears(self.employee_a, self.period_dec, '555555.00',
                      key='Outstanding Advance Recovery')
        # A deduction that takes the whole salary, so the recovery has nothing to work with
        # and returns before it looks at a single arrears row.
        deduction = DeductionType.objects.create(
            company=self.company, deduction_name='Everything', deduction_code='ALL',
            category='OTHER', calculation_type='FIXED',
            default_amount=Decimal('30000.00'), is_active=True,
        )
        self.structure.deductions.add(deduction)
        january = self._payroll_run(
            self.period_jan, [self.location_a], [self.employee_a], 'January',
        )

        record = self._calculate(january, self.employee_a)

        self.assertEqual(record.net_salary, Decimal('0.00'))
        self.assertEqual(record.outstanding_deductions, {})
        self.assertEqual(
            record.arrears_owed_at_period_start,
            {'Outstanding Advance Recovery': 555555.0},
        )

    def test_the_snapshot_is_the_balance_before_collection(self):
        """Not what survived the run — what was owed when it started."""
        self._arrears(self.employee_a, self.period_dec, '40000.00')
        january = self._payroll_run(
            self.period_jan, [self.location_a], [self.employee_a], 'January',
        )
        january_record = self._calculate(january, self.employee_a)

        # 30,000 of salary against 40,000 owed: 30,000 collected, 10,000 left.
        self.assertEqual(
            january_record.arrears_owed_at_period_start,
            {'Outstanding Mess Fooding': 40000.0},
        )
        self.assertEqual(
            january_record.outstanding_deductions['Paid Outstanding Mess Fooding'],
            30000.0,
        )

        february = self._payroll_run(
            self.period_feb, [self.location_a], [self.employee_a], 'February',
        )
        february_record = self._calculate(february, self.employee_a)

        self.assertEqual(
            february_record.arrears_owed_at_period_start,
            {'Outstanding Mess Fooding': 10000.0},
        )

    def test_the_snapshot_clears_once_the_arrears_are_collected(self):
        self._arrears(self.employee_a, self.period_dec, '4000.00')
        january = self._payroll_run(
            self.period_jan, [self.location_a], [self.employee_a], 'January',
        )
        self._calculate(january, self.employee_a)

        february = self._payroll_run(
            self.period_feb, [self.location_a], [self.employee_a], 'February',
        )
        record = self._calculate(february, self.employee_a)

        self.assertEqual(record.arrears_owed_at_period_start, {})

    def test_a_later_periods_arrear_is_not_reported_as_owed(self):
        """The snapshot shares the collection's scope, or it reports a debt from the future."""
        self._arrears(self.employee_a, self.period_feb, '5000.00')
        january = self._payroll_run(
            self.period_jan, [self.location_a], [self.employee_a], 'January',
        )

        record = self._calculate(january, self.employee_a)

        self.assertEqual(record.arrears_owed_at_period_start, {})

    def test_the_two_totals_each_tie_to_their_own_starting_point(self):
        """The bug the sheet showed: `total_deductions` beside `total_income`.

        There are two totals and they are different numbers. `total_deductions` counts
        attendance and nets off the gross; `total` excludes it because `total_income` has
        already taken it off. The sheet's Total column sits under Total Income, rendered
        `total_deductions`, and so reported 150,000 of deductions on a row whose own
        deduction columns summed to 20,000.
        """
        from service_payroll.serializers import PayrollRecordSerializer

        deduction = DeductionType.objects.create(
            company=self.company, deduction_name='Welfare', deduction_code='WELF',
            category='OTHER', calculation_type='FIXED',
            default_amount=Decimal('5000.00'), is_active=True,
        )
        self.structure.deductions.add(deduction)
        january = self._payroll_run(
            self.period_jan, [self.location_a], [self.employee_a], 'January',
        )
        record = self._calculate(january, self.employee_a)
        data = PayrollRecordSerializer(record).data

        gross = Decimal(str(data['gross_salary']))
        total_income = Decimal(str(data['total_income']))
        total = Decimal(str(data['total']))
        total_deductions = Decimal(str(data['total_deductions']))
        net = Decimal(str(data['net_salary']))

        self.assertEqual(total_income - total, net)
        self.assertEqual(gross - total_deductions, net)
        self.assertEqual(total, Decimal('5000.00'))

    def test_the_snapshot_is_never_folded_into_total_deductions(self):
        """`save()` re-derives the totals unless told not to — and the serializer's `update`
        does exactly that. A balance counted as a deduction would wipe out the net pay."""
        self._arrears(self.employee_a, self.period_dec, '4000.00')
        january = self._payroll_run(
            self.period_jan, [self.location_a], [self.employee_a], 'January',
        )
        record = self._calculate(january, self.employee_a)
        record.arrears_owed_at_period_start = {'Outstanding Advance Recovery': 555555.0}
        total_deductions, net_salary = record.total_deductions, record.net_salary

        record.save()

        record.refresh_from_db()
        self.assertEqual(record.total_deductions, total_deductions)
        self.assertEqual(record.net_salary, net_salary)


class LoanArrearsAreNotReBilledTests(PayrollEngineTestCase):
    """Loans carry the same defect and take the same fix - see the advance tests."""

    def _approve(self, run):
        from service_payroll.utils.utils_payroll.utils_payroll_approval import (
            PayrollApprovalUtil,
        )
        PayrollApprovalUtil()._process_financial_updates(run)

    def _short_paid_january(self, version):
        loan = self._loan(self.employee_a, amount='90000.00', installment='45000.00')
        january = self._payroll_run(
            self.period_jan, [self.location_a], [self.employee_a], 'January',
        )
        january.deduction_policy_version = version
        january.save(update_fields=['deduction_policy_version'])
        self._calculate(january, self.employee_a)
        self._approve(january)
        february = self._payroll_run(
            self.period_feb, [self.location_a], [self.employee_a], 'February',
        )
        february.deduction_policy_version = version
        february.save(update_fields=['deduction_policy_version'])
        return loan, january, february

    def test_v2_collects_the_carried_installment_before_the_current_one(self):
        """Deduction policy v2: a family's arrears are collected just before its current
        amount. February's 30,000 salary pays January's 15,000 loan arrear first and can
        then cover only half of this month's 30,000 installment; the other half is
        carried - the older debt is cleared before the newer one."""
        loan, january, february = self._short_paid_january(2)
        record = self._calculate(february, self.employee_a)

        carried_key = 'Outstanding Personal Loan'
        self.assertEqual(record.outstanding_deductions, {f'Paid {carried_key}': 15000.0})
        self.assertEqual(record.loan_deductions['Personal Loan'], 15000.0)
        self.assertEqual(record.outstanding_deductions_for_current_month[carried_key], 15000.0)

        outstanding_recovery.settle_consumption(february)
        arrears = OutstandingDeductions.objects.get(employee=self.employee_a, payroll_run=january)
        self.assertEqual(arrears.outstanding[carried_key], 0.0)
        # The collected arrear arrives with its loan FK, so approval settles the balance.
        item = record.line_items.get(description=carried_key)
        self.assertEqual(item.loan_id, loan.pk)
        # And the new shortfall is filed as a loan arrear for March to collect in its slot.
        raised = OutstandingDeductions.objects.get(employee=self.employee_a, payroll_run=february)
        self.assertEqual(raised.outstanding_families[carried_key], 'LOAN')

    def test_a_short_paid_loan_installment_is_not_billed_again(self):
        loan = self._loan(self.employee_a, amount='90000.00', installment='45000.00')
        january = self._payroll_run(
            self.period_jan, [self.location_a], [self.employee_a], 'January',
        )
        # The v1 rule (all arrears collected after the current deductions), kept for the
        # runs calculated before v2.
        january.deduction_policy_version = 1
        january.save(update_fields=['deduction_policy_version'])
        self._calculate(january, self.employee_a)

        arrears = OutstandingDeductions.objects.get(
            employee=self.employee_a, payroll_run=january,
        )
        carried_key = 'Outstanding Personal Loan'
        self.assertEqual(arrears.outstanding[carried_key], 15000.0)
        self.assertEqual(
            arrears.outstanding_sources[carried_key],
            [{'source_type': waterfall.SOURCE_LOAN,
              'source_id': loan.pk, 'amount': 15000.0}],
        )

        self._approve(january)
        loan.refresh_from_db()
        # 30,000 of the installment was collected; the balance still carries the rest.
        self.assertEqual(loan.remaining_balance, Decimal('60000.00'))

        february = self._payroll_run(
            self.period_feb, [self.location_a], [self.employee_a], 'February',
        )
        february.deduction_policy_version = 1
        february.save(update_fields=['deduction_policy_version'])
        record = self._calculate(february, self.employee_a)

        # The installment is 45,000 and the balance would support it, but 15,000 of it is
        # already owed as arrears — so February bills 30,000, not 45,000. Billing the full
        # installment is the double-bill: the arrears row holds the other 15,000.
        self.assertEqual(record.loan_deductions['Personal Loan'], 30000.0)

        # That exhausts the salary, so the arrear itself is not collected this month and
        # stays outstanding — the waterfall runs arrears recovery last on purpose.
        arrears.refresh_from_db()
        self.assertEqual(arrears.outstanding[carried_key], 15000.0)
        self.assertEqual(record.outstanding_deductions, {})


class EmployeeSnapshotTests(PayrollEngineTestCase):
    """
    A calculated record freezes where, and as whom, the employee was paid.

    Every payroll surface used to read location, department and designation off the employee,
    so changing someone's salary location rewrote every run they had ever been paid in. The
    record now keeps its own copy, refreshed only by recalculating it.
    """

    def setUp(self):
        super().setUp()
        from business_company.models import Designation
        self.engineer = Designation.objects.create(company=self.company, title='Engineer')
        self.manager = Designation.objects.create(company=self.company, title='Manager')
        self.other_department = CompanyDepartment.objects.create(
            company=self.company, name='Finance')
        self.employee_a.employee_designation = self.engineer
        self.employee_a.save()
        self.run = self._payroll_run(self.period_jan, [self.location_a], [self.employee_a])
        self._calculate(self.run, self.employee_a)

    def _record(self):
        return PayrollRecord.objects.get(payroll_run=self.run, employee=self.employee_a)

    def _move_employee(self):
        self.employee_a.employee_salary_location = self.location_b
        self.employee_a.employee_working_location = self.location_b
        self.employee_a.employee_department = self.other_department
        self.employee_a.employee_designation = self.manager
        self.employee_a.save()

    def test_the_calculation_snapshots_location_department_and_designation(self):
        record = self._record()
        self.assertEqual(record.payroll_location, self.location_a)
        self.assertEqual(record.working_location, self.location_a)
        self.assertEqual(record.department, self.department)
        self.assertEqual(record.designation, self.engineer)

    def test_the_mirror_holds_the_same_snapshot(self):
        mirror = PayrollRecordSystemGenerated.objects.get(
            payroll_run=self.run, employee=self.employee_a)
        self.assertEqual(mirror.payroll_location, self.location_a)
        self.assertEqual(mirror.working_location, self.location_a)
        self.assertEqual(mirror.department, self.department)
        self.assertEqual(mirror.designation, self.engineer)

    def test_changing_the_employee_does_not_rewrite_the_record(self):
        from service_payroll.serializers import PayrollRecordSerializer
        self._move_employee()

        data = PayrollRecordSerializer(self._record()).data
        self.assertEqual(data['employee_payroll_location'], self.location_a.name)
        self.assertEqual(data['employee_payroll_location_id'], self.location_a.pk)
        self.assertEqual(data['employee_department'], self.department.name)
        self.assertEqual(data['employee_designation'], 'Engineer')
        # The sheet's Working Location column, printed as it always has been.
        self.assertEqual(data['employee_working_location'], str(self.location_a))

    def test_the_location_filter_matches_the_snapshot_not_the_employee(self):
        from service_payroll.utils.utils_payroll.payroll_location import record_location_q
        self._move_employee()

        records = PayrollRecord.objects.filter(payroll_run=self.run)
        self.assertTrue(records.filter(record_location_q([self.location_a])).exists())
        self.assertFalse(records.filter(record_location_q([self.location_b])).exists())

    def test_a_report_groups_by_the_snapshot(self):
        from service_payroll.reports.base import payroll_records as pr
        self._move_employee()

        record = self._record()
        self.assertEqual(pr.location_full_name(record), self.location_a.name)
        self.assertEqual(pr.department_of(record), self.department.name)
        self.assertEqual(pr.designation_of(record), 'Engineer')

    def test_recalculating_picks_up_the_new_values(self):
        self._move_employee()
        self.run.location.add(self.location_b)

        records, errors = PayrollUtils.recalculate_employees_on_run(self.run, [self.employee_a])

        self.assertEqual(errors, [])
        record = self._record()
        self.assertEqual(record.payroll_location, self.location_b)
        self.assertEqual(record.working_location, self.location_b)
        self.assertEqual(record.department, self.other_department)
        self.assertEqual(record.designation, self.manager)

    def test_recalculating_into_a_location_the_run_does_not_cover_is_refused(self):
        self._move_employee()

        records, errors = PayrollUtils.recalculate_employees_on_run(self.run, [self.employee_a])

        self.assertEqual(records, [])
        self.assertEqual(len(errors), 1)
        self.assertIn(self.location_b.name, errors[0])
        self.assertIn('does not cover', errors[0])

    def test_a_record_created_outside_the_calculation_still_gets_a_snapshot(self):
        run = self._payroll_run(self.period_feb, [self.location_b], [self.employee_b])
        record = PayrollRecord.objects.create(payroll_run=run, employee=self.employee_b)

        self.assertEqual(record.payroll_location, self.location_b)
        self.assertEqual(record.working_location, self.location_b)
        self.assertEqual(record.department, self.department)

    def test_saving_an_existing_record_never_refreshes_the_snapshot(self):
        self._move_employee()
        record = self._record()
        record.remarks = 'edited on the sheet'
        record.save()

        record.refresh_from_db()
        self.assertEqual(record.payroll_location, self.location_a)
        self.assertEqual(record.working_location, self.location_a)

    def test_searching_the_sheet_matches_the_snapshot_working_location(self):
        from service_payroll.utils.utils_payroll.utils_payroll_search import PayrollSearch
        self._move_employee()
        # Only the working-location snapshot still says Site A: the employee has moved,
        # and the payroll location is pointed elsewhere so it cannot be what matches.
        PayrollRecord.objects.filter(pk=self._record().pk).update(payroll_location=self.location_b)

        records = PayrollRecord.objects.filter(payroll_run=self.run)
        found = PayrollSearch.filter(records, PayrollSearch.record(), self.location_a.name)
        self.assertIn(self._record().pk, [record.pk for record in found])

    def test_the_erp_accrual_charges_the_snapshot_location(self):
        """ERP picks the cost centre from this, not from its synced copy of the employee."""
        from service_payroll.utils._utils_erp_accounting.utils_payroll_accounting import (
            build_accrual_payload,
        )
        self._move_employee()

        row = build_accrual_payload(self.run)['employees'][0]
        self.assertEqual(row['payroll_location_id'], str(self.location_a.pk))

    def _backfill(self):
        from importlib import import_module

        from django.apps import apps
        import_module(
            'service_payroll.migrations.0122_backfill_payroll_record_employee_snapshot'
        ).backfill(apps, None)

    def test_the_backfill_uses_a_single_location_runs_own_location(self):
        """Eligibility only let people paid at that site in, so the run's location is exact."""
        PayrollRecord.objects.update(payroll_location=None, department=None, designation=None)
        self._move_employee()

        self._backfill()

        record = self._record()
        self.assertEqual(record.payroll_location, self.location_a)
        # Nothing recorded these at the time; the employee's current values are the best left.
        self.assertEqual(record.department, self.other_department)
        self.assertEqual(record.designation, self.manager)

    def test_the_backfill_falls_back_to_the_employee_for_a_multi_location_run(self):
        self.run.location.add(self.location_b)
        PayrollRecord.objects.update(payroll_location=None)
        PayrollRecordSystemGenerated.objects.update(payroll_location=None)
        self._move_employee()

        self._backfill()

        self.assertEqual(self._record().payroll_location, self.location_b)
        self.assertEqual(
            PayrollRecordSystemGenerated.objects.get(payroll_run=self.run).payroll_location,
            self.location_b,
        )
