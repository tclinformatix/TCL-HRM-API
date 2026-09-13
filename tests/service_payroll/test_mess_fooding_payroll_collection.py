"""
Tests for the mess fooding collection record — what payroll withheld, per cost centre.

The mess fooding module used to learn exactly one thing from payroll: the header flipped to
COLLECTED. That says nothing about how much was taken, from how many people, or on which
voucher, so the pages the canteen actually reads could not answer any of it — the money left
the salaries and reappeared in the ledger with no trace in between.

Three things are pinned here, because each was a decision rather than an accident:

* **Grouped by header, which is grouped by cost centre.** A header belongs to a company *and
  a location*, and ERP derives the voucher's cost centre from that same location. So the row
  is the cost-centre split, expressed in HRM's own terms.
* **The amount is what payroll withheld, not what the sheet charged.** The two differ
  whenever a salary could not cover the deduction, and it is the withheld figure the accrual
  voucher credits. Both are stored; the difference is the shortfall.
* **A reversal takes the row with it.** The header goes back to FINALIZED and the voucher is
  reversed, so a row still claiming the money was collected would be the last thing in the
  system saying so.
"""

from datetime import date
from decimal import Decimal

from django.test import TestCase

from attendance.models import AttendanceSettings
from business_company.models import Company, CompanyDepartment, CompanyLocation
from employee.models import EmployeeBasicInformation
from mess_fooding.models import (
    MessFooding, MessFoodingDebited, MessFoodingHeader, MessFoodingPayrollCollection,
)
from mess_fooding.util.mess_fooding_payroll_collection_util import (
    clear_collections, collections_for_headers, mess_fooding_splits_for_run,
    record_collections,
)
from service_payroll.models import (
    ERPVoucherReference, EmployeeSalaryStructure, PayPeriod, PayrollRecord, PayrollRun,
    PayrollSettings, SalaryStructure,
)


class MessFoodingCollectionTestCase(TestCase):
    """One company, two locations with a mess of their own, three employees."""

    def setUp(self):
        self.company = Company.objects.create(
            name='Mess Collection Co', short_name='MCC', company_type='LLC',
            email='mess@test.com', status='ACTIVE',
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
        AttendanceSettings.objects.create(
            company=self.company, tracking_methods=['manual'],
            working_days=['sunday', 'monday', 'tuesday', 'wednesday', 'thursday'],
            standard_work_hours=Decimal('8.00'),
        )
        PayrollSettings.objects.create(
            company=self.company, payroll_frequency='MONTHLY', currency='BDT',
            pay_period_start_day=1, pay_period_end_day=31, default_payment_date=5,
            standard_working_hours_per_day=8, overtime_multiplier=Decimal('1.5'),
            tax_calculation_enabled=False, fiscal_start=date(2024, 7, 1),
            fiscal_end=date(2025, 6, 30),
        )
        self.structure = SalaryStructure.objects.create(
            company=self.company, structure_name='Standard',
            base_salary=Decimal('30000.00'), is_active=True,
        )
        self.period = PayPeriod.objects.create(
            company=self.company, period_name='January 2025', start_date=date(2025, 1, 1),
            end_date=date(2025, 1, 31), payment_date=date(2025, 2, 5), status='OPEN',
        )

        self.emp_a1 = self._employee('A1', self.location_a)
        self.emp_a2 = self._employee('A2', self.location_a)
        self.emp_b1 = self._employee('B1', self.location_b)

        self.header_a = self._header(self.location_a)
        self.header_b = self._header(self.location_b)

    # ------------------------------------------------------------------ setup

    def _employee(self, employee_id, location):
        employee = EmployeeBasicInformation.objects.create(
            employee_id=employee_id, employee_first_name=employee_id,
            employee_last_name='Tester', employee_company=self.company,
            employee_department=self.department, employee_working_location=location,
            employee_status='Active', employee_joining_date=date(2024, 1, 1),
        )
        EmployeeSalaryStructure.objects.create(
            employee=employee, salary_structure=self.structure,
            effective_from=date(2024, 1, 1), is_active=True,
        )
        return employee

    def _header(self, location, status='FINALIZED'):
        mess, _ = MessFooding.objects.get_or_create(company=self.company, location=location)
        header, _ = MessFoodingHeader.objects.get_or_create(
            mess_fooding=mess, pay_period=self.period, defaults={'status': status},
        )
        return header

    def _debit(self, header, employee, amount):
        return MessFoodingDebited.objects.create(
            mess_fooding_header=header, employee=employee,
            date=self.period.end_date, amount=Decimal(amount),
        )

    def _run(self, locations, employees, name='January Run'):
        run = PayrollRun.objects.create(
            company=self.company, pay_period=self.period, run_name=name, status='DRAFT',
        )
        run.location.set(locations)
        run.employees.set(employees)
        return run

    def _record(self, run, employee, mess_amount=None, extra_deductions=None):
        """A payroll record whose regular_deductions say what was actually withheld."""
        deductions = dict(extra_deductions or {})
        if mess_amount is not None:
            deductions['Mess Fooding'] = float(Decimal(mess_amount))
        return PayrollRecord.objects.create(
            payroll_run=run, employee=employee, regular_deductions=deductions,
        )


class RecordCollectionsTests(MessFoodingCollectionTestCase):

    def test_one_row_per_header_carrying_the_collected_total(self):
        self._debit(self.header_a, self.emp_a1, '1200.00')
        self._debit(self.header_a, self.emp_a2, '800.00')
        run = self._run([self.location_a], [self.emp_a1, self.emp_a2])
        self._record(run, self.emp_a1, mess_amount='1200.00')
        self._record(run, self.emp_a2, mess_amount='800.00')

        record_collections(run, [self.header_a.pk])

        row = MessFoodingPayrollCollection.objects.get(
            mess_fooding_header=self.header_a, payroll_run=run,
        )
        self.assertEqual(row.amount, Decimal('2000.00'))
        self.assertEqual(row.debited_amount, Decimal('2000.00'))
        self.assertEqual(row.employee_count, 2)
        self.assertEqual(row.shortfall, Decimal('0.00'))

    def test_two_locations_produce_two_rows(self):
        """The cost-centre split: each site's canteen gets its own figure."""
        self._debit(self.header_a, self.emp_a1, '1200.00')
        self._debit(self.header_b, self.emp_b1, '500.00')
        run = self._run([self.location_a, self.location_b], [self.emp_a1, self.emp_b1])
        self._record(run, self.emp_a1, mess_amount='1200.00')
        self._record(run, self.emp_b1, mess_amount='500.00')

        record_collections(run, [self.header_a.pk, self.header_b.pk])

        rows = {
            row.mess_fooding_header_id: row.amount
            for row in MessFoodingPayrollCollection.objects.filter(payroll_run=run)
        }
        self.assertEqual(rows, {
            self.header_a.pk: Decimal('1200.00'),
            self.header_b.pk: Decimal('500.00'),
        })

    def test_a_short_paid_deduction_is_recorded_as_a_shortfall(self):
        """
        The reason the collected figure is recomputed rather than copied.

        The sheet charged 1,200 but the salary only covered 700, and the accrual voucher
        credits 700. A report showing 1,200 beside that voucher would not tie out.
        """
        self._debit(self.header_a, self.emp_a1, '1200.00')
        run = self._run([self.location_a], [self.emp_a1])
        self._record(run, self.emp_a1, mess_amount='700.00')

        record_collections(run, [self.header_a.pk])

        row = MessFoodingPayrollCollection.objects.get(payroll_run=run)
        self.assertEqual(row.amount, Decimal('700.00'))
        self.assertEqual(row.debited_amount, Decimal('1200.00'))
        self.assertEqual(row.shortfall, Decimal('500.00'))

    def test_a_deduction_that_could_not_be_taken_at_all_records_zero_collected(self):
        self._debit(self.header_a, self.emp_a1, '1200.00')
        run = self._run([self.location_a], [self.emp_a1])
        self._record(run, self.emp_a1)  # no mess fooding key at all

        record_collections(run, [self.header_a.pk])

        row = MessFoodingPayrollCollection.objects.get(payroll_run=run)
        self.assertEqual(row.amount, Decimal('0.00'))
        self.assertEqual(row.debited_amount, Decimal('1200.00'))

    def test_other_deductions_are_not_counted_as_mess_fooding(self):
        self._debit(self.header_a, self.emp_a1, '1200.00')
        run = self._run([self.location_a], [self.emp_a1])
        self._record(run, self.emp_a1, mess_amount='1200.00',
                     extra_deductions={'Welfare Fund': 300.0, 'Provident Fund': 900.0})

        record_collections(run, [self.header_a.pk])

        self.assertEqual(
            MessFoodingPayrollCollection.objects.get(payroll_run=run).amount,
            Decimal('1200.00'),
        )

    def test_the_name_is_matched_the_way_the_payroll_engine_matches_it(self):
        """Case- and whitespace-insensitive, via ``is_mess_fooding_deduction``."""
        self._debit(self.header_a, self.emp_a1, '1200.00')
        run = self._run([self.location_a], [self.emp_a1])
        self._record(run, self.emp_a1)
        record = PayrollRecord.objects.get(payroll_run=run, employee=self.emp_a1)
        record.regular_deductions = {' mess fooding ': 1200.0}
        record.save(update_fields=['regular_deductions'])

        record_collections(run, [self.header_a.pk])

        self.assertEqual(
            MessFoodingPayrollCollection.objects.get(payroll_run=run).amount,
            Decimal('1200.00'),
        )

    def test_employees_outside_the_run_are_not_counted(self):
        """A pay period can hold several runs; each collects only for its own people."""
        self._debit(self.header_a, self.emp_a1, '1200.00')
        self._debit(self.header_a, self.emp_a2, '800.00')
        run = self._run([self.location_a], [self.emp_a1])
        self._record(run, self.emp_a1, mess_amount='1200.00')

        record_collections(run, [self.header_a.pk])

        row = MessFoodingPayrollCollection.objects.get(payroll_run=run)
        self.assertEqual(row.amount, Decimal('1200.00'))
        self.assertEqual(row.debited_amount, Decimal('1200.00'))
        self.assertEqual(row.employee_count, 1)

    def test_an_employee_charged_under_two_headers_has_the_deduction_split(self):
        """
        The over-count this fixed: 880,924 attributed against 832,401 actually withheld.

        Payroll withholds one "Mess Fooding" figure per employee. An employee who transferred
        between two sites the run covers is charged under both headers, and attributing the
        whole deduction to each of them counted it twice — 11 of 213 employees on the run
        this was first measured against. The split is by what each header charged.
        """
        header_b_same_period = self.header_b
        self._debit(self.header_a, self.emp_a1, '900.00')
        self._debit(header_b_same_period, self.emp_a1, '300.00')
        run = self._run([self.location_a, self.location_b], [self.emp_a1])
        self._record(run, self.emp_a1, mess_amount='1200.00')

        record_collections(run, [self.header_a.pk, header_b_same_period.pk])

        rows = {
            row.mess_fooding_header_id: row.amount
            for row in MessFoodingPayrollCollection.objects.filter(payroll_run=run)
        }
        self.assertEqual(rows[self.header_a.pk], Decimal('900.00'))
        self.assertEqual(rows[header_b_same_period.pk], Decimal('300.00'))
        # The invariant: the header totals sum to what payroll actually withheld, which is
        # what the accrual voucher credits.
        self.assertEqual(sum(rows.values()), Decimal('1200.00'))

    def test_a_split_that_does_not_divide_evenly_still_sums_to_what_was_withheld(self):
        """The last header takes the rounding remainder rather than its exact ratio."""
        self._debit(self.header_a, self.emp_a1, '100.00')
        self._debit(self.header_b, self.emp_a1, '100.00')
        run = self._run([self.location_a, self.location_b], [self.emp_a1])
        self._record(run, self.emp_a1, mess_amount='100.01')  # will not halve exactly

        record_collections(run, [self.header_a.pk, self.header_b.pk])

        total = sum(
            row.amount
            for row in MessFoodingPayrollCollection.objects.filter(payroll_run=run)
        )
        self.assertEqual(total, Decimal('100.01'))

    def test_a_short_paid_split_is_proportional_to_what_each_header_charged(self):
        self._debit(self.header_a, self.emp_a1, '900.00')
        self._debit(self.header_b, self.emp_a1, '300.00')
        run = self._run([self.location_a, self.location_b], [self.emp_a1])
        self._record(run, self.emp_a1, mess_amount='600.00')  # half of the 1,200 charged

        record_collections(run, [self.header_a.pk, self.header_b.pk])

        rows = {
            row.mess_fooding_header_id: row.amount
            for row in MessFoodingPayrollCollection.objects.filter(payroll_run=run)
        }
        self.assertEqual(rows[self.header_a.pk], Decimal('450.00'))
        self.assertEqual(rows[self.header_b.pk], Decimal('150.00'))
        self.assertEqual(sum(rows.values()), Decimal('600.00'))

    def test_recording_twice_leaves_one_row(self):
        """An absolute statement about the run, unlike the balance decrements beside it."""
        self._debit(self.header_a, self.emp_a1, '1200.00')
        run = self._run([self.location_a], [self.emp_a1])
        self._record(run, self.emp_a1, mess_amount='1200.00')

        record_collections(run, [self.header_a.pk])
        record_collections(run, [self.header_a.pk])

        rows = MessFoodingPayrollCollection.objects.filter(payroll_run=run)
        self.assertEqual(rows.count(), 1)
        self.assertEqual(rows.first().amount, Decimal('1200.00'))

    def test_no_headers_writes_nothing(self):
        run = self._run([self.location_a], [self.emp_a1])
        self.assertEqual(record_collections(run, []), [])
        self.assertFalse(MessFoodingPayrollCollection.objects.exists())


class ClearCollectionsTests(MessFoodingCollectionTestCase):

    def test_clearing_removes_the_runs_rows(self):
        self._debit(self.header_a, self.emp_a1, '1200.00')
        run = self._run([self.location_a], [self.emp_a1])
        self._record(run, self.emp_a1, mess_amount='1200.00')
        record_collections(run, [self.header_a.pk])

        clear_collections(run, [self.header_a.pk])

        self.assertFalse(MessFoodingPayrollCollection.objects.filter(payroll_run=run).exists())

    def test_clearing_one_run_leaves_another_runs_row_alone(self):
        self._debit(self.header_a, self.emp_a1, '1200.00')
        self._debit(self.header_b, self.emp_b1, '500.00')
        run_a = self._run([self.location_a], [self.emp_a1], name='Run A')
        run_b = self._run([self.location_b], [self.emp_b1], name='Run B')
        self._record(run_a, self.emp_a1, mess_amount='1200.00')
        self._record(run_b, self.emp_b1, mess_amount='500.00')
        record_collections(run_a, [self.header_a.pk])
        record_collections(run_b, [self.header_b.pk])

        clear_collections(run_a)

        self.assertFalse(MessFoodingPayrollCollection.objects.filter(payroll_run=run_a).exists())
        self.assertTrue(MessFoodingPayrollCollection.objects.filter(payroll_run=run_b).exists())


class CollectionsForHeadersTests(MessFoodingCollectionTestCase):

    def _collect(self):
        self._debit(self.header_a, self.emp_a1, '1200.00')
        run = self._run([self.location_a], [self.emp_a1])
        self._record(run, self.emp_a1, mess_amount='1200.00')
        record_collections(run, [self.header_a.pk])
        return run

    def test_a_collection_with_no_voucher_yet_reports_no_voucher(self):
        """Approval writes the row; the accrual posts afterwards, from a Celery task."""
        self._collect()

        result = collections_for_headers([self.header_a.pk])

        entry = result[self.header_a.pk][0]
        self.assertIsNone(entry['voucher_no'])
        self.assertIsNone(entry['voucher_status'])
        self.assertEqual(entry['amount'], '1200.00')

    def test_the_voucher_is_resolved_by_its_natural_key_on_the_run(self):
        run = self._collect()
        ERPVoucherReference.objects.create(
            source_type=ERPVoucherReference.SOURCE_PAYROLL_ACCRUAL,
            source_id=str(run.pk), company=self.company,
            voucher_no='JV-0001', journal_entry_id='abc',
            status=ERPVoucherReference.STATUS_POSTED,
        )

        entry = collections_for_headers([self.header_a.pk])[self.header_a.pk][0]

        self.assertEqual(entry['voucher_no'], 'JV-0001')
        self.assertEqual(entry['voucher_status'], 'POSTED')

    def test_a_reversed_voucher_reports_reversed_without_touching_the_row(self):
        """
        Why there is no voucher FK: status is read live, so the poll is the only writer.
        """
        run = self._collect()
        reference = ERPVoucherReference.objects.create(
            source_type=ERPVoucherReference.SOURCE_PAYROLL_ACCRUAL,
            source_id=str(run.pk), company=self.company,
            voucher_no='JV-0001', status=ERPVoucherReference.STATUS_POSTED,
        )
        reference.status = ERPVoucherReference.STATUS_REVERSED
        reference.save(update_fields=['status'])

        entry = collections_for_headers([self.header_a.pk])[self.header_a.pk][0]

        self.assertEqual(entry['voucher_status'], 'REVERSED')

    def test_headers_with_no_collection_are_absent_rather_than_empty(self):
        self._collect()

        result = collections_for_headers([self.header_a.pk, self.header_b.pk])

        self.assertIn(self.header_a.pk, result)
        self.assertNotIn(self.header_b.pk, result)

    def test_no_headers_returns_an_empty_map(self):
        self.assertEqual(collections_for_headers([]), {})


class MessFoodingSplitsForRunTests(MessFoodingCollectionTestCase):
    """The per-mess split the accrual voucher credits cost centres from.

    The company advances a mess's money against the site running it, and the accounts team's
    own recovery entries credit that same site back, so the advance clears per project.
    Crediting the *eater's* site instead would leave the mess's site permanently in debit —
    and people do eat at a mess that is not their own site.

    Shares its apportionment with ``record_collections`` on purpose: what the mess fooding
    page reports for a header and what the voucher credits for that site have to be the same
    number by construction, not by two calculations happening to agree.
    """

    def test_the_split_names_the_mess_location_not_the_employees(self):
        # Works at Site A, fed by Site B's mess.
        employee = self._employee('E-CROSS', self.location_a)
        header_b = self._header(self.location_b)
        self._debit(header_b, employee, '600')
        run = self._run([self.location_a, self.location_b], [employee])
        self._record(run, employee, mess_amount='600')

        splits = mess_fooding_splits_for_run(run)

        self.assertEqual(len(splits[employee.pk]), 1)
        entry = splits[employee.pk][0]
        self.assertEqual(entry['location_ref'], str(self.location_b.pk))
        self.assertEqual(entry['location_name'], self.location_b.name)
        self.assertEqual(entry['amount'], Decimal('600.00'))

    def test_one_employee_fed_by_two_messes_is_split_between_them(self):
        employee = self._employee('E-TWO', self.location_a)
        header_a = self._header(self.location_a)
        header_b = self._header(self.location_b)
        self._debit(header_a, employee, '300')
        self._debit(header_b, employee, '100')
        run = self._run([self.location_a, self.location_b], [employee])
        self._record(run, employee, mess_amount='400')

        splits = mess_fooding_splits_for_run(run)

        self.assertEqual(
            {e['location_ref']: e['amount'] for e in splits[employee.pk]},
            {str(self.location_a.pk): Decimal('300.00'),
             str(self.location_b.pk): Decimal('100.00')},
        )

    def test_a_short_paid_split_is_proportional_and_sums_to_what_was_withheld(self):
        """Only part of the charge could be withheld, so each mess gets its share of that."""
        employee = self._employee('E-SHORT', self.location_a)
        header_a = self._header(self.location_a)
        header_b = self._header(self.location_b)
        self._debit(header_a, employee, '300')
        self._debit(header_b, employee, '100')
        run = self._run([self.location_a, self.location_b], [employee])
        self._record(run, employee, mess_amount='200')   # half of the 400 charged

        splits = mess_fooding_splits_for_run(run)

        amounts = {e['location_ref']: e['amount'] for e in splits[employee.pk]}
        self.assertEqual(amounts[str(self.location_a.pk)], Decimal('150.00'))
        self.assertEqual(amounts[str(self.location_b.pk)], Decimal('50.00'))
        self.assertEqual(sum(amounts.values()), Decimal('200.00'))

    def test_the_split_totals_match_the_collection_rows_exactly(self):
        """The invariant the mess fooding page and the voucher both depend on."""
        one = self._employee('E-1', self.location_a)
        two = self._employee('E-2', self.location_a)
        header_a = self._header(self.location_a)
        header_b = self._header(self.location_b)
        self._debit(header_a, one, '500')
        self._debit(header_b, one, '250')
        self._debit(header_a, two, '333')
        run = self._run([self.location_a, self.location_b], [one, two])
        self._record(run, one, mess_amount='500')        # short-paid
        self._record(run, two, mess_amount='333')

        rows = record_collections(run, [header_a.pk, header_b.pk])
        by_location = {
            str(row.mess_fooding_header.mess_fooding.location_id): row.amount
            for row in rows
        }

        splits = mess_fooding_splits_for_run(run)
        totals = {}
        for entries in splits.values():
            for entry in entries:
                totals[entry['location_ref']] = (
                    totals.get(entry['location_ref'], Decimal('0')) + entry['amount']
                )

        self.assertEqual(totals, by_location)

    def test_an_employee_with_no_mess_fooding_gets_no_split(self):
        employee = self._employee('E-NONE', self.location_a)
        self._header(self.location_a)
        run = self._run([self.location_a], [employee])
        self._record(run, employee)

        self.assertEqual(mess_fooding_splits_for_run(run), {})

    def test_a_run_whose_period_has_no_chargeable_header_splits_nothing(self):
        employee = self._employee('E-DRAFT', self.location_a)
        header = self._header(self.location_a, status='DRAFT')
        header.status = 'DRAFT'
        header.save(update_fields=['status'])
        self._debit(header, employee, '400')
        run = self._run([self.location_a], [employee])
        self._record(run, employee, mess_amount='400')

        self.assertEqual(mess_fooding_splits_for_run(run), {})
