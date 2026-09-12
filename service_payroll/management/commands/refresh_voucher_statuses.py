"""
Re-read every live ERP voucher's status and persist whatever changed.

HRM records a voucher's status the moment it posts one, and that is the moment it is least
likely to be final: a voucher is raised SUBMITTED and posted later by a finance user in ERP,
with nothing sent back. Only the payroll run's voucher panel re-read them, and only when
somebody opened it — so a loan or advance disbursement voucher that ERP had posted stayed
SUBMITTED in HRM forever.

Safe to run at any time and as often as wanted: it only asks ERP, and
``refresh_statuses`` never raises and only writes rows whose status actually moved.
"""

from django.core.management.base import BaseCommand

from service_payroll.models import ERPVoucherReference
from service_payroll.utils._utils_erp_accounting.utils_voucher_reference import (
    refresh_live_references,
)


class Command(BaseCommand):
    help = "Refresh the status of every SUBMITTED/POSTED ERP voucher reference from ERP."

    def add_arguments(self, parser):
        parser.add_argument(
            '--source-type', action='append', dest='source_types',
            choices=[choice for choice, _ in ERPVoucherReference.SOURCE_TYPE_CHOICES],
            help='Limit to one source type. Repeat for several. Default: all.',
        )
        parser.add_argument('--company', type=int, help='Limit to one HRM company id.')

    def handle(self, *args, **options):
        changed = refresh_live_references(
            source_types=options.get('source_types'),
            company_id=options.get('company'),
        )
        self.stdout.write(self.style.SUCCESS(f"{changed} voucher reference(s) updated."))
