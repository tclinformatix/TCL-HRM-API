"""
Bring legacy loans and advances onto the general ledger.

Run once per company, at the point the ERP integration goes live. Every loan or advance that
was paid out before the integration existed carries no disbursement voucher, so its
receivable was never raised — while payroll credits that same receivable every month as it
recovers the debt. Left alone the control account walks negative and the employee subsidiary
ledger claims the company owes money it is collecting. See
``service_payroll/utils/_utils_erp_accounting/utils_opening_balance.py`` for the full
reasoning.

    # look first — this writes nothing
    python manage.py backfill_employee_opening_balances --company=3

    # the real thing, at the date the ledger opened
    python manage.py backfill_employee_opening_balances --company=3 --as-of=2026-07-01 --apply

    # every company, loans only
    python manage.py backfill_employee_opening_balances --all-companies --kind=loan --apply

Idempotent on the loan or advance id: a run that fails halfway, or one repeated after fixing
an employee's cost centre, costs nothing and posts nothing twice.
"""

from datetime import date

from django.core.management.base import BaseCommand, CommandError

from business_company.models import Company
from service_payroll.utils._utils_erp_accounting.utils_opening_balance import (
    OpeningBalanceBackfill, OpeningBalanceResult, summarise,
)


class Command(BaseCommand):
    help = ('Post opening-balance vouchers for loans and advances disbursed before the ERP '
            'integration existed, so payroll recovery credits a receivable that was raised.')

    def add_arguments(self, parser):
        parser.add_argument('--company', type=int,
                            help='Company primary key. Required unless --all-companies.')
        parser.add_argument('--all-companies', action='store_true',
                            help='Every company, in id order.')
        parser.add_argument('--as-of', type=date.fromisoformat, metavar='YYYY-MM-DD',
                            help='The date the ledger opened. Defaults to today. Balances are '
                                 'computed as at this date and the vouchers are dated on it.')
        parser.add_argument('--kind', choices=['loan', 'advance', 'both'], default='both')
        parser.add_argument('--chunk-size', type=int, default=None, metavar='N',
                            help='How many loans (or advances) go on one voucher. Defaults '
                                 'to 500. Lower it if a company is large enough that a '
                                 'batch is timing out; the only cost is more vouchers.')
        parser.add_argument('--apply', action='store_true',
                            help='Write. Without this the command only reports what it would do.')

    def handle(self, *args, **options):
        companies = self._companies(options)
        kind = options['kind']
        dry_run = not options['apply']

        if dry_run:
            self.stdout.write(self.style.WARNING(
                'DRY RUN — nothing will be posted. Re-run with --apply to write.'))

        grand = {'candidates': 0, 'posted': 0, 'skipped': 0, 'failed': 0}
        for company in companies:
            results = self._run_one(
                company, options['as_of'], kind, dry_run, options['chunk_size'],
            )
            totals = summarise(results)
            for key in grand:
                grand[key] += totals[key]

        if len(companies) > 1:
            self.stdout.write('')
            self.stdout.write(self.style.MIGRATE_HEADING('All companies'))
            self.stdout.write(
                f"  {grand['candidates']} candidate(s) · {grand['posted']} posted · "
                f"{grand['skipped']} skipped · {grand['failed']} failed")

        if grand['failed']:
            # Non-zero so a scripted rollout stops rather than reporting success over a
            # partial backfill. The failures are printed above with ERP's own message.
            raise CommandError(
                f"{grand['failed']} opening balance(s) could not be posted. Fix what each "
                f"message names and run again — what did post will not post twice.")

    # ---------------------------------------------------------------- internal

    def _companies(self, options):
        if options['all_companies']:
            companies = list(Company.objects.order_by('pk'))
            if not companies:
                raise CommandError('There are no companies.')
            return companies

        if not options['company']:
            raise CommandError('Pass --company=<id>, or --all-companies.')
        company = Company.objects.filter(pk=options['company']).first()
        if not company:
            raise CommandError(f"No company with id {options['company']}.")
        return [company]

    def _run_one(self, company, as_of, kind, dry_run, chunk_size=None):
        backfill = OpeningBalanceBackfill(
            company, as_of=as_of, dry_run=dry_run, kind=kind, chunk_size=chunk_size)

        self.stdout.write('')
        self.stdout.write(self.style.MIGRATE_HEADING(
            f'{company.name} (id {company.pk}) — as at {backfill.as_of}'))

        results = backfill.run()
        if not results:
            self.stdout.write('  Nothing to bring forward.')
            return results

        for result in results:
            self.stdout.write(self._styled(result))

        totals = summarise(results)
        self.stdout.write(
            f"  {totals['candidates']} candidate(s) · {totals['posted']} posted "
            f"({totals['amount']}) · {totals['skipped']} skipped · {totals['failed']} failed")
        return results

    def _styled(self, result):
        line = (f"  {result.kind:<8} {str(result.id):<8} {result.employee_id:<14} "
                f"{result.amount:>14}  {result.detail}")
        if result.outcome == OpeningBalanceResult.FAILED:
            return self.style.ERROR(line)
        if result.outcome == OpeningBalanceResult.SKIPPED:
            return self.style.WARNING(line)
        return self.style.SUCCESS(line)
