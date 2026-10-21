"""Attribute live advance and loan arrears that were raised without naming their balance.

A carried advance or loan installment is the same debt as the balance still sitting on that
advance or loan. Since ``outstanding_sources`` exists every shortfall says which one; rows
raised before it do not, and an unattributed arrear cannot be credited to anything when it
is collected: approval has no advance to settle and the accrual can only post it to the
other-deductions catch-all instead of the employee advance / loan receivable.

This assigns each such arrear to the employee's open advances (or loans of the matching
type), oldest first, each taking up to what it still owes:

    python manage.py attribute_legacy_arrears_sources            # show the assignment
    python manage.py attribute_legacy_arrears_sources --commit   # write it

Only ``outstanding_sources`` (and ``outstanding_families``) is written; no amount moves.
An arrear no open balance can absorb is reported and left alone.
"""

from decimal import Decimal

from django.core.management.base import BaseCommand
from django.db import transaction

from service_payroll.models import (
    EmployeeLoan, OutstandingDeductions, OutstandingDeductionsSystemGenerated, SalaryAdvance,
)
from service_payroll.utils.utils_payroll.calculation import families, waterfall

ZERO = Decimal('0.00')

#: An arrear is owed on a balance that is still open, whatever stage its paperwork reached:
#: advances paid out before disbursement was tracked sit in APPROVED or PAID and were still
#: recovered by payroll. Only finished or abandoned balances are excluded.
CLOSED_STATUSES = ('DRAFT', 'PENDING', 'RECOVERED', 'COMPLETED', 'CLOSED', 'REJECTED', 'CANCELLED')


def _d(value):
    return Decimal(str(value or 0))


class Command(BaseCommand):
    help = 'Attribute live advance/loan arrears raised before arrears named their balance.'

    def add_arguments(self, parser):
        parser.add_argument('--commit', action='store_true', help='Write the attribution.')

    def handle(self, *args, **options):
        commit = options['commit']
        written = unplaced = 0

        with transaction.atomic():
            for model in (OutstandingDeductions, OutstandingDeductionsSystemGenerated):
                rows = (model.objects.select_related('payroll_run', 'employee')
                        .filter(total_outstanding__gt=0)
                        .order_by('payroll_run__pay_period__start_date', 'pk'))
                for row in rows:
                    classifier = families.Classifier(company=row.payroll_run.company)
                    sources = dict(row.outstanding_sources or {})
                    recorded = dict(row.outstanding_families or {})
                    changed = False
                    for key, amount in (row.outstanding or {}).items():
                        amount = _d(amount)
                        if amount <= ZERO:
                            continue
                        attributed = sum((_d(a.get('amount')) for a in sources.get(key) or []), ZERO)
                        missing = amount - attributed
                        if missing <= ZERO:
                            continue
                        family = classifier.for_arrears_key(key, recorded, sources)
                        if family not in (families.ADVANCE, families.LOAN):
                            continue

                        allocations = self._allocate(row, key, family, missing)
                        placed = sum((_d(a['amount']) for a in allocations), ZERO)
                        label = f'{model.__name__} #{row.pk} {row.employee.employee_id} {key!r}'
                        if allocations:
                            sources.setdefault(key, []).extend(allocations)
                            recorded.setdefault(key, family)
                            changed = True
                            written += 1
                            self.stdout.write(f'{label}: {missing} -> {allocations}')
                        if placed < missing:
                            unplaced += 1
                            self.stdout.write(self.style.WARNING(
                                f'{label}: {missing - placed} has no open {family.lower()} to '
                                f'absorb it; left unattributed.'))
                    if changed and commit:
                        row.outstanding_sources = sources
                        row.outstanding_families = recorded
                        row.save(update_fields=['outstanding_sources', 'outstanding_families'])
            if not commit:
                transaction.set_rollback(True)

        self.stdout.write(self.style.SUCCESS(
            f'{"Attributed" if commit else "Would attribute"} {written} arrear(s); '
            f'{unplaced} could not be fully placed.'
            + ('' if commit else ' Run with --commit to apply.')))

    @staticmethod
    def _allocate(row, key, family, amount):
        if family == families.ADVANCE:
            candidates = (SalaryAdvance.objects
                          .filter(employee=row.employee, remaining_balance__gt=0)
                          .exclude(status__in=CLOSED_STATUSES)
                          .order_by('advance_date', 'pk'))
            source_type = waterfall.SOURCE_ADVANCE
        else:
            loan_name = families.description_of(key).split(' (adjusted for salary advance #')[0]
            candidates = (EmployeeLoan.objects
                          .filter(employee=row.employee, remaining_balance__gt=0,
                                  loan_type__loan_name=loan_name)
                          .exclude(status__in=CLOSED_STATUSES)
                          .order_by('loan_date', 'pk'))
            source_type = waterfall.SOURCE_LOAN

        allocations = []
        left = amount
        for source in candidates:
            if left <= ZERO:
                break
            take = min(left, _d(source.remaining_balance))
            if take <= ZERO:
                continue
            allocations.append({'source_type': source_type, 'source_id': source.pk,
                                'amount': float(take)})
            left -= take
        return allocations
