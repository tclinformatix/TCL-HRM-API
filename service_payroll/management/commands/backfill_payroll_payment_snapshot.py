"""
Freeze the bank/cash split of payroll runs approved before the snapshot existed.

Runs approved from now on are frozen at approval (run_summary.snapshot_payment_details).
Older APPROVED/PAID runs still read each employee's *current* bank details, so their
statement may already have drifted - a joiner paid in cash in July whose account was added
in August now shows up in July's bank row. This command takes the best evidence there is:

* a record whose every posted payment went out in CASH is frozen as cash, whatever the
  employee's bank details say today - that is the drift this exists to undo. Ledger rows
  the payment-ledger migration back-filled (``is_backfilled``) carry a default method, not
  the one used, so they are not evidence and are ignored;
* every other record is frozen from the employee's bank details as they are now.

Records that already carry a snapshot are left alone unless ``--overwrite``.

    manage.py backfill_payroll_payment_snapshot --dry-run [--company 1] [--run 301]
"""
from collections import defaultdict
from decimal import Decimal

from django.core.management.base import BaseCommand
from django.db import transaction

from service_payroll.models import PayrollRecord, PayrollRecordPayment, PayrollRun
from service_payroll.utils.utils_payroll import run_summary

ZERO = Decimal('0.00')


def cash_paid_record_ids(payroll_run):
    """Records whose posted, really-recorded payments were all made in cash."""
    methods = defaultdict(set)
    rows = (PayrollRecordPayment.objects
            .filter(payroll_run=payroll_run, status=PayrollRecordPayment.STATUS_POSTED,
                    payroll_record__isnull=False)
            .exclude(payment_method=PayrollRecordPayment.METHOD_SETTLED)
            .exclude(is_backfilled=True)
            .values_list('payroll_record_id', 'payment_method'))
    for record_id, method in rows:
        methods[record_id].add((method or '').upper())
    return {rid for rid, seen in methods.items() if seen == {'CASH'}}


def planned_details(payroll_run):
    """``{record pk: (type, bank, account)}`` the backfill would store for the run."""
    cash_ids = cash_paid_record_ids(payroll_run)
    plan = {}
    records = (PayrollRecord.objects.filter(payroll_run=payroll_run)
               .select_related('employee', 'employee__employeebankinformation'))
    for record in records:
        plan[record.pk] = (run_summary.CASH_DETAILS if record.pk in cash_ids
                           else run_summary.payroll_statement_payment_details(record.employee))
    return plan


class Command(BaseCommand):
    help = "Freeze the statement bank/cash split of already-approved payroll runs."

    def add_arguments(self, parser):
        parser.add_argument('--company', type=int)
        parser.add_argument('--run', type=int, action='append', dest='runs')
        parser.add_argument('--dry-run', action='store_true')
        parser.add_argument('--overwrite', action='store_true',
                            help='Replace snapshots that already exist.')

    def handle(self, *args, **opts):
        runs = PayrollRun.objects.filter(status__in=('APPROVED', 'PAID')).select_related(
            'pay_period', 'company').order_by('pay_period__start_date', 'pk')
        if opts['company']:
            runs = runs.filter(company_id=opts['company'])
        if opts['runs']:
            runs = runs.filter(pk__in=opts['runs'])

        dry = opts['dry_run']
        total_written = 0
        for payroll_run in runs:
            records = PayrollRecord.objects.filter(payroll_run=payroll_run)
            if not opts['overwrite'] and not records.filter(approved_payment_type='').exists():
                continue
            plan = planned_details(payroll_run)
            if not opts['overwrite']:
                unsnapped = set(records.filter(approved_payment_type='')
                                .values_list('pk', flat=True))
                plan = {pk: d for pk, d in plan.items() if pk in unsnapped}

            before, after = defaultdict(lambda: ZERO), defaultdict(lambda: ZERO)
            moved = 0
            for record in records.select_related('employee', 'employee__employeebankinformation'):
                if record.pk not in plan:
                    continue
                net = Decimal(str(max(record.net_salary or 0, 0)))
                old = run_summary.record_payment_details(record)
                new = plan[record.pk]
                before[run_summary.payment_key(old[0], old[1])] += net
                after[run_summary.payment_key(new[0], new[1])] += net
                moved += old[0] != new[0]

            label = f"run {payroll_run.pk} ({payroll_run.company.name} · {payroll_run.pay_period})"
            self.stdout.write(f"{label}: {len(plan)} record(s), {moved} change cash/bank")
            for key in sorted(set(before) | set(after)):
                if before[key] != after[key]:
                    self.stdout.write(f"    {key:<30} {before[key]:>14,.2f} -> {after[key]:>14,.2f}")

            if dry:
                continue
            # bulk_update, not save(): no signals, no payroll_sync staleness for a field
            # that only reports read.
            changed = list(records.filter(pk__in=list(plan)))
            for record in changed:
                kind, bank, account = plan[record.pk]
                record.approved_payment_type = kind
                record.approved_bank_name = '' if kind == 'CASH' else (bank or '')[:255]
                record.approved_account_number = '' if kind == 'CASH' else (account or '')[:100]
            with transaction.atomic():
                PayrollRecord.objects.bulk_update(
                    changed, ['approved_payment_type', 'approved_bank_name',
                              'approved_account_number'], batch_size=500)
            total_written += len(plan)

        verb = 'would write' if dry else 'wrote'
        self.stdout.write(self.style.SUCCESS(f"Done - {verb} snapshots for "
                                             f"{'the records above' if dry else total_written}."))
