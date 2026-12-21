"""
Give emergency advances raised before ``rules.push_emergency_chain`` their chain in ERP.

Emergency advances are approved on the spot, so ERP held no signatory chain for them and the
final signatory had nothing to reject. Dry run unless ``--apply``; safe to repeat, because an
advance that already has a chain is left as it is.
"""

from django.core.management.base import BaseCommand
from django.db.models import Q

from service_payroll.models import SalaryAdvance
from service_payroll.utils.utils_emergency_advance_payout.rules import push_emergency_chain
from signatory_bridge.client import ERPSignatoryError

STATUSES = ('APPROVED', 'PARTIALLY_DISBURSED', 'DISBURSED')


class Command(BaseCommand):
    help = 'Record emergency advance approvals in ERP (dry run unless --apply).'

    def add_arguments(self, parser):
        parser.add_argument('--id', dest='advance_id', type=int, help='Only this salary advance.')
        parser.add_argument('--apply', action='store_true', help='Write to ERP.')

    def handle(self, *args, **options):
        advances = (SalaryAdvance.objects.select_related('employee')
                    .filter(Q(emergency_source__isnull=False)
                            | Q(emergency_excess_source__isnull=False), status__in=STATUSES)
                    .order_by('pk'))
        if options['advance_id']:
            advances = advances.filter(pk=options['advance_id'])

        done = failed = 0
        for advance in advances:
            label = f'#{advance.pk} {advance.employee_id} {advance.advance_amount} {advance.status}'
            if not options['apply']:
                self.stdout.write(f'would push {label}')
                continue
            try:
                pushed = push_emergency_chain(advance)
            except ERPSignatoryError as exc:
                failed += 1
                self.stderr.write(f'failed {label}: {exc}')
                continue
            if pushed:
                done += 1
                self.stdout.write(f'ok {label}')
            else:
                failed += 1
                self.stderr.write(f'failed {label}: no final signatory configured in ERP')
        if options['apply']:
            self.stdout.write(f'{done} with a chain in ERP, {failed} failed.')
        else:
            self.stdout.write(f'{advances.count()} found. Dry run: nothing written; use --apply.')
