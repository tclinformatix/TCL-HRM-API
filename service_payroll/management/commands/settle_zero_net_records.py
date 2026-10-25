"""Mark paid the records whose whole salary went to deductions (net salary zero).

    python manage.py settle_zero_net_records --run 783            # list them
    python manage.py settle_zero_net_records --all-approved --commit

New runs settle these automatically when their accrual posts; this catches runs approved
before that existed. Held records are skipped. No ERP voucher is raised.
"""

from django.core.management.base import BaseCommand, CommandError

from service_payroll.models import PayrollRun
from service_payroll.utils.utils_payroll.utils_payroll_disbursement import PayrollDisbursementUtils


class Command(BaseCommand):
    help = 'Settle zero-net payroll records as paid by deduction (dry run unless --commit).'

    def add_arguments(self, parser):
        parser.add_argument('--run', type=int, action='append', default=[])
        parser.add_argument('--all-approved', action='store_true')
        parser.add_argument('--commit', action='store_true')

    def handle(self, *args, **options):
        runs = PayrollRun.objects.select_related('pay_period').order_by('pk')
        if options['run']:
            runs = runs.filter(pk__in=options['run'])
        elif options['all_approved']:
            runs = runs.filter(status='APPROVED')
        else:
            raise CommandError('Name runs with --run, or pass --all-approved.')
        for run in runs:
            settled = PayrollDisbursementUtils.settle_zero_net_records(run, dry_run=not options['commit'])
            run.refresh_from_db(fields=['status'])
            verb = 'settled' if options['commit'] else 'would settle'
            self.stdout.write(f'run {run.pk}: {verb} {len(settled)} record(s) -> run {run.status}'
                              + (f": {', '.join(map(str, settled))}" if settled else ''))
