from django.core.management.base import BaseCommand

from sync_provider import instance_pairing
from sync_provider.models import IntegrationIdentity


class Command(BaseCommand):
    help = "Show or reset which ERP database this one is paired with."

    def add_arguments(self, parser):
        parser.add_argument('--reset', action='store_true',
                            help='Forget the paired ERP instance; the next call pairs afresh.')

    def handle(self, *args, **options):
        identity = IntegrationIdentity.current()
        self.stdout.write(f"own instance : {identity.instance_id}")
        self.stdout.write(f"paired with  : {identity.paired_peer_id or '(nobody yet)'}"
                          + (f" since {identity.paired_at:%Y-%m-%d %H:%M}" if identity.paired_at else ''))
        if options['reset']:
            previous = instance_pairing.reset_pairing()
            self.stdout.write(self.style.WARNING(
                f"Pairing with {previous or '(nobody)'} cleared. The next ERP call pairs afresh."))
