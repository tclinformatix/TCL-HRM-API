from django.apps import AppConfig
from django.conf import settings
from django.utils.autoreload import autoreload_started


def _watch_dotenv(sender, **kwargs):
    # runserver only reloads on .py changes; ALLOWED_SERVICES and the service
    # secrets live in .env, so editing them must restart the server too.
    sender.extra_files.add(settings.BASE_DIR / '.env')


class AuthenticationConfig(AppConfig):
    default_auto_field = 'django.db.models.BigAutoField'
    name = 'authentication'

    def ready(self):
        from . import signals  # noqa: F401
        autoreload_started.connect(_watch_dotenv)
