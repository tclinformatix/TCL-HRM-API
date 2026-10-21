"""Reconcile payroll runs' vouchers with ERP, HRM being the source of truth.

    python manage.py reconcile_payroll_vouchers --run 298 --run 300          # report only
    python manage.py reconcile_payroll_vouchers --all                        # every approved/paid run
    python manage.py reconcile_payroll_vouchers --run 300 --repair           # fix

The report lists, per run, what differs (see ``utils_voucher_reconcile``). ``--repair``
reverses ERP vouchers HRM has nothing behind, corrects or adopts references, marks
references to vouchers ERP never had MISSING, and posts the accrual and any paid batch that
has no voucher standing.
"""

from django.core.management.base import BaseCommand, CommandError

from service_payroll.models import PayrollRun
from service_payroll.utils._utils_erp_accounting.utils_erp_accounting_client import ERPAccountingError
from service_payroll.utils._utils_erp_accounting.utils_voucher_reconcile import repair_run


class Command(BaseCommand):
    help = "Reconcile payroll runs' vouchers between HRM and ERP (dry run unless --repair)."

    def add_arguments(self, parser):
        parser.add_argument('--run', type=int, action='append', default=[], help='Payroll run id (repeatable).')
        parser.add_argument('--all', action='store_true', help='Every APPROVED, PAID or CANCELLED run.')
        parser.add_argument('--repair', action='store_true', help='Apply the fixes.')
        parser.add_argument('--submitted-by', default='', help='Employee id ERP records as the submitter.')

    def handle(self, *args, **options):
        runs = PayrollRun.objects.select_related('company', 'pay_period').order_by('pk')
        if options['run']:
            runs = runs.filter(pk__in=options['run'])
        elif options['all']:
            runs = runs.filter(status__in=('APPROVED', 'PAID', 'CANCELLED'))
        else:
            raise CommandError('Name runs with --run, or pass --all.')

        mode = 'REPAIR' if options['repair'] else 'DRY RUN'
        dirty = 0
        for run in runs:
            try:
                diff = repair_run(run, dry_run=not options['repair'],
                                  submitted_by_employee_id=options['submitted_by'])
            except ERPAccountingError as e:
                self.stdout.write(self.style.ERROR(f'run {run.pk}: ERP error - {e.message}'))
                continue
            if diff.never_linked:
                self.stdout.write(f'run {run.pk} ({run.status}): never linked to ERP '
                                  '(predates payroll posting) - left alone')
                continue
            if diff.clean:
                self.stdout.write(f'run {run.pk} ({run.status}): in step with ERP')
                continue
            dirty += 1
            self.stdout.write(self.style.WARNING(f'run {run.pk} ({run.status}) [{mode}]'))
            for finding in diff.findings:
                row = finding.row()
                self.stdout.write(
                    f"  {row['kind']:<15} {row['source_type']:<19} {row['voucher_no'] or '-':<17} "
                    f"{row['batch_seq'] or '':<18} {row['amount']:>14}  {row['detail']}"
                    + (f"  => {row['outcome']}" if row['outcome'] else ''))
        self.stdout.write(f'{dirty} run(s) with differences.')
