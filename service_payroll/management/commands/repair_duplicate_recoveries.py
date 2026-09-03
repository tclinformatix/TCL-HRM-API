"""
Remove duplicate loan repayments / advance recoveries and rebuild the balances they corrupted.

``PayrollApprovalUtil._process_financial_updates`` applies *relative* changes: it decrements
``EmployeeLoan.remaining_balance`` / ``SalaryAdvance.remaining_balance``, increments
``total_paid`` / ``total_recovered``, and appends a ``LoanRepayment`` / ``AdvanceRecovery``
row per deduction. Running it twice for one run therefore doubles all of it.

It did run more than once, because rejecting an APPROVED run used to flip the status back to
CALCULATED without reversing anything (see ``PayrollSignatoryHandler.on_rejected``). Each
reject/approve cycle laid down another full set. One run went through four, leaving every
affected advance recorded as four times recovered — closed as RECOVERED while the employee
still owed money — and the monthly accrual refusing to post, because
``utils_payroll_accounting`` treats these rows as authoritative and an employee's credits no
longer matched their earnings.

Both routes are now closed (the reject path reverses; approval skips deductions that already
have a row). This repairs what the old behaviour already wrote.

    # look first — this writes nothing
    python manage.py repair_duplicate_recoveries
    python manage.py repair_duplicate_recoveries --run 300

    # the real thing
    python manage.py repair_duplicate_recoveries --run 300 --apply

**What is kept.** Within one (payroll record, loan) or (payroll record, advance) group the
*earliest row by id* survives and the rest are deleted — they are identical copies of one
real deduction, so which one stays does not matter, only that exactly one does.

**How balances are rebuilt.** Not by subtracting the deleted rows, which would only be right
if the stored balance were otherwise correct. Instead ``total_paid`` / ``total_recovered`` is
recomputed from *every* surviving row for that loan or advance — including manual repayments
that never came from payroll — and the remaining balance is derived from the principal. That
makes the repair idempotent and self-correcting: running it twice changes nothing the second
time.

Manual loan repayments (``payroll_record IS NULL``) are never touched or deduplicated: the
same loan legitimately has many of them.
"""

from collections import defaultdict
from decimal import Decimal

from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django.db.models import Count

from service_payroll.models import (
    AdvanceRecovery, EmployeeLoan, LoanRepayment, PayrollRun, SalaryAdvance,
)

ZERO = Decimal('0.00')


class Command(BaseCommand):
    help = ('Delete duplicate payroll-generated loan repayments / advance recoveries and '
            'rebuild the loan and advance balances they corrupted. Dry run unless --apply.')

    def add_arguments(self, parser):
        parser.add_argument('--run', type=int, help='Restrict to one PayrollRun id.')
        parser.add_argument('--company', type=int, help='Restrict to one company.')
        parser.add_argument('--apply', action='store_true',
                            help='Write. Without this the command only reports.')

    def handle(self, *args, **options):
        dry_run = not options['apply']
        if dry_run:
            self.stdout.write(self.style.WARNING(
                'DRY RUN — nothing will be written. Re-run with --apply to repair.'))

        run_filter = {}
        if options['run']:
            if not PayrollRun.objects.filter(pk=options['run']).exists():
                raise CommandError(f"No payroll run {options['run']}.")
            run_filter['payroll_record__payroll_run_id'] = options['run']
        if options['company']:
            run_filter['payroll_record__payroll_run__company_id'] = options['company']

        loan_dupes = self._duplicate_groups(LoanRepayment, 'loan', run_filter)
        advance_dupes = self._duplicate_groups(AdvanceRecovery, 'advance', run_filter)

        self._report('Loan repayments', loan_dupes)
        self._report('Advance recoveries', advance_dupes)

        if not loan_dupes and not advance_dupes:
            self.stdout.write(self.style.SUCCESS('Nothing to repair.'))
            return

        if dry_run:
            self.stdout.write('')
            self.stdout.write(self.style.WARNING('Re-run with --apply to repair.'))
            return

        with transaction.atomic():
            deleted_loans = self._delete_extras(LoanRepayment, loan_dupes)
            deleted_advances = self._delete_extras(AdvanceRecovery, advance_dupes)
            loans_fixed = self._rebuild_loans({g['loan'] for g in loan_dupes})
            advances_fixed = self._rebuild_advances({g['advance'] for g in advance_dupes})

        self.stdout.write('')
        self.stdout.write(self.style.SUCCESS(
            f'Deleted {deleted_loans} duplicate repayment(s) and {deleted_advances} '
            f'duplicate recovery/recoveries; rebuilt {loans_fixed} loan(s) and '
            f'{advances_fixed} advance(s).'
        ))

    # ------------------------------------------------------------------ detection

    def _duplicate_groups(self, model, parent_field, run_filter):
        """Groups of more than one payroll-generated row for the same record + parent.

        ``payroll_record__isnull=False`` matters: a manual repayment carries no payroll
        record, and several of them against one loan are entirely normal.
        """
        return list(
            model.objects
            .filter(payroll_record__isnull=False, **run_filter)
            .values('payroll_record', parent_field)
            .annotate(n=Count('id'))
            .filter(n__gt=1)
            .order_by(parent_field)
        )

    def _report(self, label, groups):
        if not groups:
            self.stdout.write(f'{label}: none duplicated.')
            return
        extra = sum(g['n'] - 1 for g in groups)
        self.stdout.write(self.style.MIGRATE_HEADING(
            f'{label}: {len(groups)} duplicated group(s), {extra} extra row(s) to delete'
        ))
        for g in groups[:20]:
            parent = g.get('loan') or g.get('advance')
            self.stdout.write(
                f"  payroll_record {g['payroll_record']} / parent {parent}: {g['n']} copies"
            )
        if len(groups) > 20:
            self.stdout.write(f'  ... and {len(groups) - 20} more')

    # ------------------------------------------------------------------ repair

    def _delete_extras(self, model, groups):
        """Keep the earliest row of each group by id, delete the rest."""
        parent_field = 'loan' if model is LoanRepayment else 'advance'
        doomed = []
        for g in groups:
            ids = list(
                model.objects
                .filter(payroll_record_id=g['payroll_record'], **{parent_field: g[parent_field]})
                .order_by('id')
                .values_list('id', flat=True)
            )
            doomed.extend(ids[1:])
        if not doomed:
            return 0
        model.objects.filter(id__in=doomed).delete()
        return len(doomed)

    def _rebuild_loans(self, loan_ids):
        """Recompute total_paid / remaining_balance / status from surviving repayments."""
        loan_ids = {i for i in loan_ids if i}
        if not loan_ids:
            return 0

        paid = defaultdict(lambda: ZERO)
        interest = defaultdict(lambda: ZERO)
        for row in LoanRepayment.objects.filter(loan_id__in=loan_ids):
            paid[row.loan_id] += Decimal(row.principal_amount or ZERO)
            interest[row.loan_id] += Decimal(row.interest_amount or ZERO)

        updates = []
        for loan in EmployeeLoan.objects.filter(pk__in=loan_ids):
            principal = Decimal(loan.loan_amount or ZERO)
            loan.total_paid = min(paid[loan.pk], principal)
            loan.remaining_balance = max(ZERO, principal - loan.total_paid)
            loan.interest_outstanding = max(
                ZERO, Decimal(loan.interest_outstanding or ZERO),
            )
            # Only ever *reopen* a loan the duplicates closed early — the same rule
            # `PayrollReversalUtils._reverse_loan_repayments` follows, and for the same
            # reason: ACTIVE, not APPROVED, because the money was paid out and has not come
            # back. Any other status is left alone; a loan may legitimately be DISBURSED
            # rather than ACTIVE while being repaid (see EmployeeLoan.RECOVERABLE_STATUSES),
            # and forcing one to the other here would be inventing a transition.
            if loan.status == 'COMPLETED' and loan.remaining_balance > ZERO:
                loan.status = 'ACTIVE'
            updates.append(loan)

        EmployeeLoan.objects.bulk_update(
            updates, ['total_paid', 'remaining_balance', 'interest_outstanding', 'status'],
        )
        return len(updates)

    def _rebuild_advances(self, advance_ids):
        """Recompute total_recovered / remaining_balance / status from surviving recoveries."""
        advance_ids = {i for i in advance_ids if i}
        if not advance_ids:
            return 0

        recovered = defaultdict(lambda: ZERO)
        for row in AdvanceRecovery.objects.filter(advance_id__in=advance_ids):
            recovered[row.advance_id] += Decimal(row.amount_recovered or ZERO)

        updates = []
        for advance in SalaryAdvance.objects.filter(pk__in=advance_ids):
            principal = Decimal(advance.advance_amount or ZERO)
            advance.total_recovered = min(recovered[advance.pk], principal)
            advance.remaining_balance = max(ZERO, principal - advance.total_recovered)
            # Reopen only, and to DISBURSED — the sole recoverable status a SalaryAdvance
            # has (there is no ACTIVE in its STATUS_CHOICES). Mirrors
            # `PayrollReversalUtils._reverse_advance_recoveries`.
            if advance.status == 'RECOVERED' and advance.remaining_balance > ZERO:
                advance.status = 'DISBURSED'
            updates.append(advance)

        SalaryAdvance.objects.bulk_update(
            updates, ['total_recovered', 'remaining_balance', 'status'],
        )
        return len(updates)
