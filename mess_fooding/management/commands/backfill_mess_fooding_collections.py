"""
Write the mess fooding collection rows for payroll runs approved before they existed.

:class:`MessFoodingPayrollCollection` records what a payroll run actually withheld against
a mess fooding header — one row per header, which is one row per location and therefore per
ERP cost centre. Approval writes it now; runs approved before that shipped have none, so the
mess fooding pages show nothing for every past period.

Nothing is reconstructed or guessed. Both inputs are still on the database exactly as they
were when the run was approved:

* what each employee was charged — ``MessFoodingDebited``, per header;
* what payroll actually withheld — ``PayrollRecord.regular_deductions['Mess Fooding']``,
  which is the same dict the accrual payload was built from.

So this produces precisely what approval would have produced, and it calls the same function
approval calls rather than a second implementation of it.

    # look first — this writes nothing
    python manage.py backfill_mess_fooding_collections

    # one company, or one run
    python manage.py backfill_mess_fooding_collections --company=1
    python manage.py backfill_mess_fooding_collections --run=300 --apply

Idempotent: ``record_collections`` rewrites a run's rows rather than adding to them, and by
default a run that already has rows is skipped entirely so a re-run does not touch what
approval wrote. ``--rewrite-existing`` overrides that, for the case where a run was
backfilled and its records have since been corrected.

**Which headers count.** The same query approval and reversal both use: headers this run's
own employees have a debited row under, at this run's own locations, in this run's own pay
period — and still COLLECTED. A period can hold several runs, and that scoping is what keeps
one run's backfill from claiming another's headers. A header put back to FINALIZED by a
reversal is correctly left out: the run no longer collected it.

Only APPROVED and PAID runs are considered. A run that has not been approved has not
collected anything, whatever its headers say.
"""

from decimal import Decimal

from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from mess_fooding.models import MessFoodingHeader, MessFoodingPayrollCollection
from mess_fooding.util.mess_fooding_payroll_collection_util import record_collections
from service_payroll.models import PayrollRun

# A run in any other state never reached the point of withholding anything.
COLLECTING_STATUSES = ('APPROVED', 'PAID')


class Command(BaseCommand):
    help = 'Backfill MessFoodingPayrollCollection rows for runs approved before it existed.'

    def add_arguments(self, parser):
        parser.add_argument('--run', type=int, help='One payroll run id.')
        parser.add_argument('--company', type=int, help='Limit to one company id.')
        parser.add_argument(
            '--apply', action='store_true',
            help='Write the rows. Without it nothing is saved.',
        )
        parser.add_argument(
            '--rewrite-existing', action='store_true',
            help='Also rewrite runs that already have collection rows.',
        )

    def handle(self, *args, **options):
        runs = (
            PayrollRun.objects
            .filter(status__in=COLLECTING_STATUSES)
            .select_related('company', 'pay_period')
            .order_by('pk')
        )
        if options.get('run'):
            runs = runs.filter(pk=options['run'])
        if options.get('company'):
            runs = runs.filter(company_id=options['company'])

        runs = list(runs)
        if not runs:
            raise CommandError('No APPROVED or PAID payroll run matched those filters.')

        apply_changes = options['apply']
        rewrite_existing = options['rewrite_existing']

        self.stdout.write(
            f"{len(runs)} run(s) to examine. "
            f"{'APPLYING' if apply_changes else 'Dry run — nothing will be written'}."
        )

        already = set(
            MessFoodingPayrollCollection.objects
            .values_list('payroll_run_id', flat=True)
            .distinct()
        )

        examined = written = skipped = nothing = 0
        grand_total = Decimal('0.00')

        for run in runs:
            examined += 1

            if run.pk in already and not rewrite_existing:
                skipped += 1
                self.stdout.write(
                    f"  run {run.pk} ({run.run_name}): already has collection rows, skipped"
                )
                continue

            header_ids = set(
                MessFoodingHeader.objects.filter(
                    status='COLLECTED',
                    pay_period=run.pay_period,
                    mess_fooding__company=run.company,
                    mess_fooding__location__in=run.location.all(),
                    mess_fooding_debited__employee__in=run.employees.all(),
                ).values_list('pk', flat=True)
            )
            if not header_ids:
                nothing += 1
                continue

            # The write and its report come from one call, inside a transaction that is
            # rolled back on a dry run — so what is printed is what would be written, not a
            # second calculation that could disagree with it.
            with transaction.atomic():
                rows = record_collections(run, header_ids)
                total = sum((row.amount for row in rows), Decimal('0.00'))
                charged = sum((row.debited_amount for row in rows), Decimal('0.00'))
                shortfall = charged - total

                self.stdout.write(
                    f"  run {run.pk} ({run.run_name}): {len(rows)} header(s), "
                    f"collected {total:,.2f} of {charged:,.2f} charged"
                    + (f", {shortfall:,.2f} short" if shortfall else '')
                )
                grand_total += total
                written += 1

                if not apply_changes:
                    transaction.set_rollback(True)

        self.stdout.write('')
        self.stdout.write(
            f"Examined {examined} run(s): {written} with collections to record "
            f"({grand_total:,.2f} total), {skipped} already recorded, "
            f"{nothing} with no collected header."
        )
        if written and not apply_changes:
            self.stdout.write(self.style.WARNING('Dry run — re-run with --apply to write.'))
        elif written:
            self.stdout.write(self.style.SUCCESS('Written.'))
