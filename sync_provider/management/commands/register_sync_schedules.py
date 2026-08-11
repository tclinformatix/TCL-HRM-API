from django.core.management.base import BaseCommand

from sync_provider.scheduling import register_outbox_schedules


class Command(BaseCommand):
    help = 'Register (or update) the sync outbox drain/cleanup tasks in celery beat.'

    def handle(self, *args, **options):
        names = register_outbox_schedules()
        self.stdout.write(self.style.SUCCESS(
            f"Registered {len(names)} outbox schedule(s): {', '.join(names)}"))
        self.stdout.write(
            "Ensure `celery -A tcl_hrm_api beat` is running for these to fire.")
