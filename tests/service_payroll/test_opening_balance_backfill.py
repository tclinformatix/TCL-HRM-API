"""
Bringing legacy employee debt onto the ledger, and the accrual's advance-recovery source.

Both are about the same defect from two ends. A loan or advance paid out before this
integration existed has no disbursement voucher, so its receivable was never debited — while
payroll credits that receivable every month as it recovers the debt. The control account walks
negative and the employee's sub-ledger says the company owes them money it is collecting.

The cases below pin the three things that make the fix either right or silently wrong:

* **who is a candidate.** Picking up a loan that *was* posted through the integration would
  double the receivable, which is worse than the imbalance being fixed.
* **for how much.** The balance at the cut-off, not the amount originally handed over — the
  cash left in a period the ledger does not cover, and so did whatever was recovered before
  the cut-off.
* **exactly once.** A backfill gets re-run after someone fixes an employee's cost centre, so
  the second run must post nothing.
"""

from datetime import date, timedelta
from decimal import Decimal

from django.core.exceptions import ValidationError as DjangoValidationError
from django.test import TestCase

from business_company.models import Company
from employee.models import EmployeeBasicInformation
from service_payroll.models import (
    AdvanceDisbursement, AdvanceRecovery, ERPVoucherReference, EmployeeLoan, LoanDisbursement,
    LoanRepayment, LoanType, PayPeriod, PayrollRecord, PayrollRun, SalaryAdvance,
)
from service_payroll.utils._utils_erp_accounting.utils_opening_balance import (
    OpeningBalanceBackfill, OpeningBalanceResult, advance_outstanding_at, legacy_advances,
    legacy_loans, loan_outstanding_at, summarise,
)
from service_payroll.utils._utils_erp_accounting.utils_payroll_accounting import (
    build_accrual_payload,
)


class _FakeERPClient:
    """
    Records what would have been posted, and can be told to refuse.

    The real client is an HTTP call; these tests are about which rows are selected and for how
    much, which is decided entirely before it is made.

    Speaks the **batch** protocol, which is what the backfill uses: one request carrying every
    candidate of a kind, and one voucher back for the lot. ``loan_calls`` therefore holds batch
    payloads, each with an ``items`` list, not one payload per loan.
    """

    def __init__(self, refuse_for=()):
        self.loan_calls = []
        self.advance_calls = []
        self.refuse_for = set(refuse_for)
        self._serial = 0

    def _respond(self, payload, calls, kind, id_key):
        calls.append(payload)
        items = payload.get('items') or []
        # Keyed by kind as well as id: loan 1 and advance 1 are both '1'. A batch is one
        # voucher, so one bad member refuses the whole request — which is what the real
        # endpoint does, because an entry is either written or it is not.
        if any((kind, item[id_key]) in self.refuse_for for item in items):
            from service_payroll.utils._utils_erp_accounting.utils_erp_accounting_client import (
                ERPAccountingError,
            )
            raise ERPAccountingError('No cost center is assigned to this employee.')
        self._serial += 1
        return {
            'success': True,
            'voucher_no': f'JV-OB-{self._serial:04d}',
            'journal_entry_id': f'entry-{self._serial}',
            'status': 'SUBMITTED',
            'items': [
                {
                    'id': item[id_key],
                    'employee_id': item['employee_id'],
                    'amount': item['amount'],
                    'outcome': 'POSTED',
                    'detail': '',
                }
                for item in items
            ],
        }

    def post_loan_opening_balance_batch(self, payload):
        return self._respond(payload, self.loan_calls, 'loan', 'loan_id')

    def post_advance_opening_balance_batch(self, payload):
        return self._respond(payload, self.advance_calls, 'advance', 'advance_id')


class _BackfillFixture(TestCase):
    """A company with one legacy loan, one properly posted loan, and one legacy advance."""

    def setUp(self):
        self.company = Company.objects.create(
            name='Opening Balance Co', short_name='OBC', company_type='LLC',
            email='opening@test.com', status='ACTIVE',
        )
        self.loan_type = LoanType.objects.create(
            company=self.company, loan_name='Staff Loan', loan_code='SL-OB',
            max_loan_amount=Decimal('500000.00'), interest_rate=Decimal('0.00'),
            max_repayment_period_months=24,
        )
        self.today = date.today()

        self.legacy_employee = self._employee('OB001')
        self.posted_employee = self._employee('OB002')
        self.advance_employee = self._employee('OB003')

        # A loan from before the module existed: no disbursement row at all.
        self.legacy_loan = self._loan(self.legacy_employee, '100000.00', '60000.00')

        # A loan disbursed through the integration. Its receivable was raised by that
        # disbursement's own voucher, so it must never be picked up here.
        self.posted_loan = self._loan(self.posted_employee, '80000.00', '80000.00')
        LoanDisbursement.objects.create(
            loan=self.posted_loan, disbursed_amount=Decimal('80000.00'),
            disbursement_date=self.today - timedelta(days=30),
            payment_method='BANK', erp_bank_account_id='bank-1',
            status=LoanDisbursement.STATUS_POSTED, is_legacy_backfill=False,
        )

        self.legacy_advance = self._advance(self.advance_employee, '30000.00', '18000.00')

    def _employee(self, employee_id):
        return EmployeeBasicInformation.objects.create(
            employee_id=employee_id,
            employee_first_name='Opening',
            employee_last_name=employee_id,
            employee_company=self.company,
            employee_status='Active',
            employee_joining_date=self.today - timedelta(days=800),
        )

    def _loan(self, employee, amount, remaining, status='ACTIVE'):
        return EmployeeLoan.objects.create(
            employee=employee, loan_type=self.loan_type,
            loan_amount=Decimal(amount), interest_rate=Decimal('0.00'),
            loan_date=self.today - timedelta(days=400),
            total_installments=10, installment_amount=Decimal(amount) / 10,
            total_paid=Decimal(amount) - Decimal(remaining),
            remaining_balance=Decimal(remaining),
            total_payable=Decimal(amount),
            status=status,
        )

    def _advance(self, employee, amount, remaining, status='DISBURSED'):
        period = PayPeriod.objects.create(
            company=self.company,
            period_name=f'OB Period {employee.employee_id}',
            start_date=self.today.replace(day=1),
            end_date=self.today.replace(day=28),
            payment_date=self.today.replace(day=28),
        )
        return SalaryAdvance.objects.create(
            employee=employee, advance_amount=Decimal(amount),
            advance_date=self.today - timedelta(days=200),
            recovery_start_period=period, recovery_installments=3,
            installment_amount=Decimal(amount) / 3,
            total_recovered=Decimal(amount) - Decimal(remaining),
            remaining_balance=Decimal(remaining),
            status=status,
        )


class CandidateSelectionTests(_BackfillFixture):

    def test_a_loan_with_no_disbursement_row_is_a_candidate(self):
        """The oldest shape: recovered from payroll, never debited to anything."""
        self.assertIn(self.legacy_loan, list(legacy_loans(self.company, self.today)))

    def test_a_loan_disbursed_through_the_integration_is_not(self):
        """
        Its disbursement voucher already raised the receivable. Bringing it forward again
        would debit the employee twice and leave them owing double.
        """
        self.assertNotIn(self.posted_loan, list(legacy_loans(self.company, self.today)))

    def test_a_migration_backfilled_disbursement_is_still_a_candidate(self):
        """
        ``is_legacy_backfill`` rows record money handed over before the ledger existed and
        deliberately carry no voucher — so the receivable is as missing as if the row were.
        """
        loan = self._loan(self._employee('OB004'), '50000.00', '20000.00')
        LoanDisbursement.objects.create(
            loan=loan, disbursed_amount=Decimal('50000.00'),
            disbursement_date=self.today - timedelta(days=300),
            payment_method='BANK', status=LoanDisbursement.STATUS_POSTED,
            is_legacy_backfill=True,
        )
        self.assertIn(loan, list(legacy_loans(self.company, self.today)))

    def test_a_draft_loan_is_not_a_candidate(self):
        """Nothing has been paid out, so there is nothing to bring forward."""
        draft = self._loan(self._employee('OB005'), '40000.00', '40000.00', status='DRAFT')
        self.assertNotIn(draft, list(legacy_loans(self.company, self.today)))

    def test_another_companys_loan_is_never_a_candidate(self):
        other = Company.objects.create(
            name='Other Co', short_name='OTH', company_type='LLC',
            email='other@test.com', status='ACTIVE',
        )
        self.assertEqual(list(legacy_loans(other, self.today)), [])

    def test_a_legacy_paid_advance_is_a_candidate(self):
        """
        HRM's legacy ``PAID`` status counts as paid out but has no AdvanceDisbursement behind
        it, so no receivable was ever raised — however recently the row was entered.
        """
        advance = self._advance(self._employee('OB006'), '12000.00', '12000.00', status='PAID')
        self.assertIn(advance, list(legacy_advances(self.company, self.today)))

    def test_an_advance_disbursed_through_the_integration_is_not(self):
        advance = self._advance(self._employee('OB007'), '15000.00', '15000.00')
        AdvanceDisbursement.objects.create(
            advance=advance, disbursed_amount=Decimal('15000.00'),
            disbursement_date=self.today - timedelta(days=10),
            payment_method='BANK', erp_bank_account_id='bank-1',
            status=AdvanceDisbursement.STATUS_POSTED, is_legacy_backfill=False,
        )
        self.assertNotIn(advance, list(legacy_advances(self.company, self.today)))


class OutstandingAmountTests(_BackfillFixture):

    def test_with_no_repayment_history_hrms_own_balance_is_used(self):
        """
        The ordinary case for a genuinely old loan: its recovery history lived in whatever
        system came before, and ``remaining_balance`` is what HRM believes is owed.
        """
        self.assertEqual(
            loan_outstanding_at(self.legacy_loan, self.today), Decimal('60000.00'))

    def test_repayments_after_the_cut_off_are_not_deducted(self):
        """
        The cut-off is the date the ledger opened. A recovery posted after it credits the
        receivable through its own accrual voucher — deducting it here as well would bring
        forward too little and leave the account short by exactly that recovery.
        """
        cut_off = self.today - timedelta(days=60)
        LoanRepayment.objects.create(
            loan=self.legacy_loan, repayment_date=cut_off - timedelta(days=30),
            amount_paid=Decimal('10000.00'), principal_amount=Decimal('10000.00'),
        )
        LoanRepayment.objects.create(
            loan=self.legacy_loan, repayment_date=cut_off + timedelta(days=10),
            amount_paid=Decimal('10000.00'), principal_amount=Decimal('10000.00'),
        )
        # 100,000 less only the 10,000 recovered on or before the cut-off.
        self.assertEqual(
            loan_outstanding_at(self.legacy_loan, cut_off), Decimal('90000.00'))

    def test_interest_is_not_brought_forward(self):
        """
        Interest is income earned as it goes, not part of the principal receivable. Including
        it would overstate the asset and understate the income yet to be recognised.
        """
        LoanRepayment.objects.create(
            loan=self.legacy_loan, repayment_date=self.today - timedelta(days=10),
            amount_paid=Decimal('12000.00'), principal_amount=Decimal('10000.00'),
            interest_amount=Decimal('2000.00'),
        )
        self.assertEqual(
            loan_outstanding_at(self.legacy_loan, self.today), Decimal('90000.00'))

    def test_an_over_recovered_loan_never_goes_negative(self):
        """A credit balance is not an opening receivable; it is a data problem, and posting a
        negative debit would only bury it."""
        LoanRepayment.objects.create(
            loan=self.legacy_loan, repayment_date=self.today - timedelta(days=10),
            amount_paid=Decimal('150000.00'), principal_amount=Decimal('150000.00'),
        )
        self.assertEqual(loan_outstanding_at(self.legacy_loan, self.today), Decimal('0.00'))

    def test_advance_outstanding_follows_the_same_rule(self):
        cut_off = self.today - timedelta(days=30)
        AdvanceRecovery.objects.create(
            advance=self.legacy_advance, recovery_date=cut_off - timedelta(days=5),
            amount_recovered=Decimal('5000.00'),
        )
        AdvanceRecovery.objects.create(
            advance=self.legacy_advance, recovery_date=cut_off + timedelta(days=5),
            amount_recovered=Decimal('5000.00'),
        )
        self.assertEqual(
            advance_outstanding_at(self.legacy_advance, cut_off), Decimal('25000.00'))


class BackfillRunTests(_BackfillFixture):

    def _run(self, **kwargs):
        client = kwargs.pop('client', None) or _FakeERPClient()
        backfill = OpeningBalanceBackfill(
            self.company, as_of=self.today, client=client, **kwargs)
        return client, backfill.run()

    def test_it_posts_one_voucher_per_kind_and_records_a_reference_per_candidate(self):
        client, results = self._run()

        # One request per kind, not one per loan — that is the whole point of batching.
        self.assertEqual(len(client.loan_calls), 1)
        self.assertEqual(len(client.advance_calls), 1)

        items = client.loan_calls[0]['items']
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0]['loan_id'], str(self.legacy_loan.pk))
        self.assertEqual(items[0]['amount'], '60000.00')
        self.assertEqual(client.loan_calls[0]['as_of_date'], self.today.isoformat())

        # A reference row per candidate all the same, so HRM can still answer "has this loan
        # been brought forward?" one loan at a time — and so unique_together keeps being the
        # HRM-side guard against sending the same loan up twice.
        reference = ERPVoucherReference.objects.get(
            source_type=ERPVoucherReference.SOURCE_EMP_LOAN_OPENING,
            source_id=str(self.legacy_loan.pk),
        )
        self.assertEqual(reference.status, 'SUBMITTED')
        self.assertEqual(summarise(results)['posted'], 2)

    def test_every_candidate_of_a_kind_lands_on_the_same_voucher(self):
        """
        The behaviour this module exists for. A company with four hundred legacy loans used to
        get four hundred vouchers, all SUBMITTED into the same approval queue, for what is one
        accounting event.
        """
        second = self._loan(self._employee('OB010'), '80000.00', '80000.00', status='ACTIVE')
        third = self._loan(self._employee('OB011'), '25000.00', '25000.00', status='ACTIVE')

        client, results = self._run()

        self.assertEqual(len(client.loan_calls), 1, 'three loans must be one request')
        item_ids = {item['loan_id'] for item in client.loan_calls[0]['items']}
        self.assertEqual(
            item_ids, {str(self.legacy_loan.pk), str(second.pk), str(third.pk)},
        )

        vouchers = set(
            ERPVoucherReference.objects
            .filter(source_type=ERPVoucherReference.SOURCE_EMP_LOAN_OPENING)
            .values_list('voucher_no', flat=True)
        )
        self.assertEqual(len(vouchers), 1, 'all three must name the same voucher')
        self.assertEqual(summarise(results)['posted'], 4)

    def test_chunk_size_bounds_one_voucher(self):
        """
        A company large enough that one request would time out gets several vouchers — which
        is still a world away from one per employee.
        """
        self._loan(self._employee('OB012'), '80000.00', '80000.00', status='ACTIVE')
        self._loan(self._employee('OB013'), '25000.00', '25000.00', status='ACTIVE')

        client, _ = self._run(chunk_size=2)

        self.assertEqual(len(client.loan_calls), 2)
        self.assertEqual(
            [len(call['items']) for call in client.loan_calls], [2, 1],
        )

    def test_the_voucher_is_left_submitted_not_posted(self):
        """A backfill is a set of ordinary vouchers finance still approves, not a privileged
        write that moves balances behind their back."""
        _, results = self._run()
        for reference in ERPVoucherReference.objects.all():
            self.assertEqual(reference.status, 'SUBMITTED')
        self.assertTrue(all(r.outcome == OpeningBalanceResult.POSTED for r in results))

    def test_running_it_twice_posts_nothing_the_second_time(self):
        self._run()
        client, results = self._run()

        self.assertEqual(client.loan_calls, [])
        self.assertEqual(client.advance_calls, [])
        self.assertEqual(summarise(results)['skipped'], 2)
        self.assertIn('Already brought forward', results[0].detail)

    def test_a_dry_run_writes_nothing(self):
        client, results = self._run(dry_run=True)

        self.assertEqual(client.loan_calls, [])
        self.assertFalse(ERPVoucherReference.objects.exists())
        self.assertEqual(summarise(results)['posted'], 2)

    def test_kind_filters_before_posting_not_after(self):
        """
        The obvious way to honour ``--kind`` — run everything and filter the report — pays out
        the advances anyway and simply does not mention them.
        """
        client, results = self._run(kind='loan')

        self.assertEqual(len(client.loan_calls), 1)
        self.assertEqual(client.advance_calls, [], 'advances must not have been posted at all')
        self.assertTrue(all(r.kind == 'loan' for r in results))

    def test_a_refused_batch_does_not_stop_the_other_kind(self):
        """
        A batch is one voucher, so an employee with no cost centre costs their whole batch —
        an entry is written or it is not. It must not cost the *other* kind's voucher, which
        is a separate entry and separately valid.
        """
        client = _FakeERPClient(refuse_for={('loan', str(self.legacy_loan.pk))})
        _, results = self._run(client=client)

        totals = summarise(results)
        self.assertEqual(totals['failed'], 1)
        self.assertEqual(totals['posted'], 1)
        self.assertEqual(len(client.advance_calls), 1, 'the advance should still be posted')

        failed = next(r for r in results if r.outcome == OpeningBalanceResult.FAILED)
        self.assertIn('cost center', failed.detail)

    def test_a_member_erp_skips_is_reported_as_skipped_not_posted(self):
        """
        ERP drops any member already covered by a voucher that still stands — its own
        double-post guard, independent of HRM's reference rows. HRM must record what came
        back rather than assuming the whole batch landed.
        """
        class _SkippingClient(_FakeERPClient):
            def _respond(self, payload, calls, kind, id_key):
                response = super()._respond(payload, calls, kind, id_key)
                for item in response['items']:
                    item['outcome'] = 'SKIPPED'
                    item['detail'] = 'Already covered by a voucher that still stands.'
                return response

        _, results = self._run(client=_SkippingClient())

        totals = summarise(results)
        self.assertEqual(totals['posted'], 0)
        self.assertEqual(totals['skipped'], 2)
        self.assertFalse(
            ERPVoucherReference.objects.exists(),
            'a skipped member must not be recorded as posted on this voucher',
        )

    def test_a_settled_loan_is_skipped_rather_than_posted_at_zero(self):
        settled = self._loan(self._employee('OB008'), '20000.00', '0.00', status='ACTIVE')
        _, results = self._run()

        result = next(r for r in results if r.id == settled.pk)
        self.assertEqual(result.outcome, OpeningBalanceResult.SKIPPED)
        self.assertIn('Nothing outstanding', result.detail)


class AdvanceRecoveryPrecedenceTests(TestCase):
    """
    The accrual credits ``employee_advance`` from ``AdvanceRecovery``, not from the record's
    JSON dict.

    Those rows are what approval wrote, and they are written from the same figure that
    decremented ``SalaryAdvance.total_recovered`` (``utils_payroll_approval``, one loop). Taking
    the credit from them is what guarantees the ledger reduces the receivable by exactly what
    HRM reduced the advance by. Loans have worked this way since the interest split made it
    unavoidable; advances read the pre-approval intent instead, which is a different source for
    no reason.

    The second property below matters as much as the first: if the two sources ever *do*
    disagree, the run is refused naming the employee rather than posting a voucher that
    misstates the receivable. That is the whole point of preferring an authoritative source —
    a divergence becomes visible instead of being averaged away.
    """

    def setUp(self):
        self.company = Company.objects.create(
            name='Advance Precedence Co', short_name='APC', company_type='LLC',
            email='advprec@test.com', status='ACTIVE',
        )
        self.today = date.today()
        self.employee = self._employee('AP001')
        self.period = PayPeriod.objects.create(
            company=self.company, period_name='AP Period',
            start_date=date(self.today.year, 1, 1),
            end_date=date(self.today.year, 1, 31),
            payment_date=date(self.today.year, 1, 31),
        )
        self.run = PayrollRun.objects.create(
            company=self.company, pay_period=self.period, run_name='AP Run',
            status='APPROVED',
        )
        # base_salary, not net_salary: PayrollRecord.save() recalculates the totals from the
        # components, so writing net directly is silently discarded — and net is what the
        # balance check compares the deductions against.
        self.record = PayrollRecord.objects.create(
            payroll_run=self.run, employee=self.employee,
            base_salary=Decimal('50000.00'),
            advance_deductions={'Salary Advance': '8000.00'},
        )
        self.advance = self._advance('8000.00')

    def _employee(self, employee_id):
        return EmployeeBasicInformation.objects.create(
            employee_id=employee_id, employee_first_name='Advance',
            employee_last_name=employee_id, employee_company=self.company,
            employee_status='Active',
            employee_joining_date=self.today - timedelta(days=500),
        )

    def _advance(self, amount):
        return SalaryAdvance.objects.create(
            employee=self.employee, advance_amount=Decimal(amount),
            advance_date=self.today - timedelta(days=60),
            recovery_start_period=self.period, recovery_installments=1,
            installment_amount=Decimal(amount),
            total_recovered=Decimal(amount), remaining_balance=Decimal('0.00'),
            status='RECOVERED',
        )

    def _recovery(self, advance, amount, record=None):
        return AdvanceRecovery.objects.create(
            advance=advance, payroll_record=record or self.record, pay_period=self.period,
            recovery_date=self.period.payment_date, amount_recovered=Decimal(amount),
        )

    def _row(self, employee_id='AP001'):
        payload = build_accrual_payload(self.run)
        return next(r for r in payload['employees'] if r['employee_id'] == employee_id)

    def test_before_approval_writes_them_the_json_figure_is_used(self):
        """The accrual can be built before approval; there is nothing better to go on then."""
        self.assertEqual(self._row()['advance_recovery'], '8000.00')

    def test_recovery_rows_are_summed_across_advances(self):
        """
        Two advances recovered in one run credit one control account together — and the total
        must come from the rows, because that is what each advance's balance was reduced by.
        """
        second = self._advance('0.00')
        self._recovery(self.advance, '5000.00')
        self._recovery(second, '3000.00')
        self.assertEqual(self._row()['advance_recovery'], '8000.00')

    def test_a_disagreement_refuses_the_run_and_names_the_employee(self):
        """
        Rows summing to less than the employee was docked means HRM reduced the advance by
        less than it withheld, and the difference has gone nowhere. Posting the JSON figure
        would hide that; posting the row figure would post an unbalanced voucher. Refusing —
        in HRM's terms, before the network call, naming the person — is the third option and
        the right one.
        """
        self._recovery(self.advance, '5000.00')

        with self.assertRaises(DjangoValidationError) as caught:
            build_accrual_payload(self.run)
        self.assertIn('AP001', str(caught.exception))

    def test_another_records_rows_are_not_counted(self):
        """
        The rows are keyed on the payroll record, so one employee's recovery must never reach
        another's voucher line — which would understate one receivable and overstate the other
        while the voucher still balanced.
        """
        other_employee = self._employee('AP002')
        other_record = PayrollRecord.objects.create(
            payroll_run=self.run, employee=other_employee,
            base_salary=Decimal('40000.00'),
            advance_deductions={'Salary Advance': '2000.00'},
        )
        self._recovery(self.advance, '8000.00')
        self._recovery(self.advance, '2000.00', record=other_record)

        self.assertEqual(self._row('AP001')['advance_recovery'], '8000.00')
        self.assertEqual(self._row('AP002')['advance_recovery'], '2000.00')
