"""Record the deduction family of every live arrear raised before families were recorded.

Deduction policy v2 collects an arrear in its own family's slot (TDS, Mess Fooding, Loan,
Advance, ...). Rows raised since then carry ``outstanding_families``; older rows are
classified on the fly from their attribution and description, which is correct but
implicit. This writes that classification down so a reader of the row can see it, and so a
later change to a loan type's name cannot move an old arrear to another slot.

    python manage.py backfill_outstanding_families            # show what would be written
    python manage.py backfill_outstanding_families --commit   # write it

Only ``outstanding_families`` is written. No amount moves.
"""

from collections import Counter

from django.core.management.base import BaseCommand
from django.db import transaction

from service_payroll.models import OutstandingDeductions, OutstandingDeductionsSystemGenerated
from service_payroll.utils.utils_payroll.calculation import families


class Command(BaseCommand):
    help = 'Record the deduction family of every arrear raised before families were recorded.'

    def add_arguments(self, parser):
        parser.add_argument('--commit', action='store_true', help='Write the families.')

    def handle(self, *args, **options):
        commit = options['commit']
        summary = Counter()
        classifiers = {}

        with transaction.atomic():
            for model in (OutstandingDeductions, OutstandingDeductionsSystemGenerated):
                rows = model.objects.select_related('payroll_run').filter(total_outstanding__gt=0)
                for row in rows:
                    company_id = row.payroll_run.company_id
                    classifier = classifiers.setdefault(
                        company_id, families.Classifier(company=row.payroll_run.company))
                    recorded = dict(row.outstanding_families or {})
                    changed = False
                    for key in (row.outstanding or {}):
                        if key in recorded:
                            continue
                        family = classifier.for_arrears_key(key, None, row.outstanding_sources)
                        recorded[key] = family
                        changed = True
                        summary[(model.__name__, key, family)] += 1
                        self.stdout.write(f'{model.__name__} #{row.pk} run {row.payroll_run_id} '
                                          f'{row.employee_id}: {key!r} -> {family}')
                    if changed and commit:
                        row.outstanding_families = recorded
                        row.save(update_fields=['outstanding_families'])
            if not commit:
                transaction.set_rollback(True)

        for (model, key, family), count in sorted(summary.items()):
            self.stdout.write(f'  {model}: {key} -> {family} x{count}')
        self.stdout.write(self.style.SUCCESS(
            f'{"Wrote" if commit else "Would write"} {sum(summary.values())} classification(s).'
            + ('' if commit else ' Run with --commit to apply.')))
