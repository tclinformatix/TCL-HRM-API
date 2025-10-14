from django.core.management.base import BaseCommand
import secrets

class Command(BaseCommand):
    help="Generate new sync keys for rotation"
    
    def handle(self, *args, **options):
        new_api_key=secrets.token_urlsafe(32)
        new_secret_key=secrets.token_hex(32)
        
        self.stdout.write(
            self.style.SUCCESS('\n🔄 New Keys Generated for Rotation:\n')
        )
        
        self.stdout.write(f"SYNC_API_KEY={new_api_key}")
        self.stdout.write(f"SYNC_SECRET_KEY={new_secret_key}")
        
        self.stdout.write(
            self.style.WARNING(
                '\n⚠️  ROTATION STEPS:'
                '\n1. Update BOTH HRM and ERP .env files with these new keys'
                '\n2. Restart both services simultaneously'
                '\n3. Test connectivity immediately'
                '\n4. Keep old keys as backup for 24 hours'
            )
        )