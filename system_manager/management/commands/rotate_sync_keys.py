from django.core.management.base import BaseCommand
import secrets


class Command(BaseCommand):
    help = "Generate a new SERVICE_AUTH_SECRET for HRM<->ERP sync key rotation"

    def handle(self, *args, **options):
        # The sync HMAC scheme (both the sync_provider auth and the ERP consumer)
        # reads a single shared secret: settings.SERVICE_AUTH_SECRET. That is the
        # only key that must be rotated — generate one strong value for both sides.
        new_secret = secrets.token_hex(32)

        self.stdout.write(
            self.style.SUCCESS('\n🔄 New shared secret generated for rotation:\n')
        )
        self.stdout.write(f"SERVICE_AUTH_SECRET={new_secret}")

        self.stdout.write(
            self.style.WARNING(
                '\n⚠️  ROTATION STEPS:'
                '\n1. Set SERVICE_AUTH_SECRET to this value in BOTH the HRM and ERP .env files'
                '\n2. Restart both services simultaneously (the secret must match on both sides)'
                '\n3. Test connectivity immediately (trigger a webhook and a pull)'
                '\n4. Keep the old value as a backup for 24 hours'
            )
        )
