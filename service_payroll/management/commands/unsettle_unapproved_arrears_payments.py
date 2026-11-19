"""Put arrears back that an unapproved run took off an earlier month's row.

Calculation used to draw an ``OutstandingDeductions`` row down in place, so July's row read
401 owed while the August and September runs that "collected" the rest were still only
CALCULATED. Calculation now records those payments as pending and approval settles them
(``calculation.outstanding.settle_consumption``). This command brings rows written before
that change into line: every history entry stamped by a run that is not yet APPROVED or
PAID has its amount put back on the stored balance and is flagged pending.

    # look first — this writes nothing
    python manage.py unsettle_unapproved_arrears_payments

    # the real thing
    python manage.py unsettle_unapproved_arrears_payments --apply

What a run will collect does not change: a calculation takes other live runs' pending
payments off before it collects, so the unapproved runs need no recalculation. When each one
is approved its payments settle into the row as normal.

Entries from CANCELLED or deleted runs are reported and left alone — cancelling a run
reverses its entries, so one still there predates that and needs a person to look at it.
"""

from decimal import Decimal

from django.core.management.base import BaseCommand
from django.db import transaction

from service_payroll.models import (
    OutstandingDeductions, OutstandingDeductionsSystemGenerated, PayrollRun,
)
from service_payroll.utils.utils_payroll.calculation import outstanding as outstanding_recovery

ZERO = Decimal('0.00')

#: Statuses whose collections are real. Anything earlier is still a proposal.
SETTLED_STATUSES = ('APPROVED', 'PAID')


class Command(BaseCommand):
    help = "Flag arrears payments made by not-yet-approved runs as pending, restoring the balance."

    def add_arguments(self, parser):
        parser.add_argument('--apply', action='store_true',
                            help='Write the changes. Without it nothing is saved.')
        parser.add_argument('--employee', help='Limit to one employee id, e.g. TCL10114.')

    def handle(self, *args, **options):
        apply = options['apply']
        statuses = dict(PayrollRun.objects.values_list('pk', 'status'))
        changed = 0

        with transaction.atomic():
            for model in (OutstandingDeductions, OutstandingDeductionsSystemGenerated):
                rows = model.objects.exclude(payment_history=[]).exclude(payment_history=None)
                if options['employee']:
                    rows = rows.filter(employee_id=options['employee'])
                for row in rows.order_by('pk'):
                    if self._unsettle(model, row, statuses):
                        changed += 1
                        if apply:
                            row.save()

            if not apply:
                transaction.set_rollback(True)

        verb = 'Updated' if apply else 'Would update'
        self.stdout.write(self.style.SUCCESS(f'{verb} {changed} row(s).'))
        if not apply and changed:
            self.stdout.write('Re-run with --apply to write these changes.')

    def _unsettle(self, model, row, statuses):
        outstanding = row.outstanding or {}
        sources = row.outstanding_sources or {}
        restored = ZERO
        history = []

        for entry in row.payment_history or []:
            if not isinstance(entry, dict) or outstanding_recovery._is_pending(entry):
                history.append(entry)
                continue
            run_id = entry.get('payroll_run_id')
            status = statuses.get(run_id)
            if status in SETTLED_STATUSES:
                history.append(entry)
                continue
            if status is None or status == 'CANCELLED':
                self.stdout.write(self.style.WARNING(
                    f'{model.__name__} #{row.pk} ({row.employee_id}): entry from run '
                    f'{run_id} ({status or "deleted"}) left as it is — check by hand.'
                ))
                history.append(entry)
                continue

            key, amount = outstanding_recovery._entry_payment(entry)
            if key is not None:
                outstanding[key] = float(outstanding_recovery._as_decimal(outstanding.get(key, 0)) + amount)
                outstanding_recovery._restore_allocations(sources, key, entry.get('allocations_paid'))
            restored += amount
            history.append({**entry, outstanding_recovery.PENDING: True})
            self.stdout.write(
                f'{model.__name__} #{row.pk} ({row.employee_id}): {key} +{amount} '
                f'back from run {run_id} ({status}), now pending'
            )

        if restored <= ZERO and history == (row.payment_history or []):
            return False
        row.outstanding = outstanding
        row.outstanding_sources = sources
        row.total_outstanding = row.total_outstanding + restored
        row.payment_history = history
        return True
