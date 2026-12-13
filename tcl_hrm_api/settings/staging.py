"""Settings for the staging environment: production's settings on staging's own data.

Staging shares a host with production, so the .env on the staging server uses the same
variable names as production's (PROD_DATABASE_NAME, PROD_ALLOWED_HOSTS, ...) with staging
values. That is one copied file away from running on production's data, and staging can
be wiped and reseeded at any time, so this module refuses to load unless the database and the
Redis indices are staging's own.
"""
from tcl_hrm_api.settings.prod import *
from django.core.exceptions import ImproperlyConfigured

if os.environ.get('PROJECT_ENVIRONMENT') != 'staging':
    raise ImproperlyConfigured("Staging settings need PROJECT_ENVIRONMENT='staging'.")

if not (DATABASES['default']['NAME'] or '').endswith('-STAGING'):
    raise ImproperlyConfigured(
        f"Staging will not run on database {DATABASES['default']['NAME']!r}: "
        "its name must end in -STAGING.")

# Redis indices that belong to staging. Everything below 8 is production's or a
# developer's (see Nexora Agentic AI/nexora_ai/redis_config.py), and one cache.clear()
# on a shared index empties production's cache and Celery queue.
_STAGING_REDIS_DBS = {'8', '9'}


def _redis(name, default):
    db = os.environ.get(name) or default
    if db not in _STAGING_REDIS_DBS:
        raise ImproperlyConfigured(f"{name}={db} is not one of staging's Redis indices {sorted(_STAGING_REDIS_DBS)}.")
    auth = f":{os.environ['REDIS_SERVER_PASSWORD']}@" if os.environ.get('REDIS_SERVER_PASSWORD') else ''
    return f"redis://{auth}{os.environ.get('VPS_SERVER_IP') or '127.0.0.1'}:{os.environ.get('REDIS_SERVER_PORT') or '6379'}/{db}"


_redis_url = _redis('STAGING_REDIS_DB', '8')
CELERY_BROKER_URL = CELERY_RESULT_BACKEND = _redis_url
CACHES = {'default': {**CACHES['default'], 'LOCATION': _redis_url}}
CHANNEL_LAYERS = {
    'default': {
        'BACKEND': 'channels_redis.core.RedisChannelLayer',
        'CONFIG': {'hosts': [_redis('STAGING_CHANNEL_LAYERS_REDIS_DB', '9')]},
    },
}
CELERY_TASK_DEFAULT_QUEUE = 'staging_hrm_queue'

# Anything sent through Django's mail goes nowhere. (Nexora's own mail uses accounts
# stored in the database; staging's has none.)
EMAIL_BACKEND = 'django.core.mail.backends.dummy.EmailBackend'
