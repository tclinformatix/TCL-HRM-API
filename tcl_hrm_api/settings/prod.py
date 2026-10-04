from tcl_hrm_api.settings.base import *
from tcl_hrm_api.settings.base import _as_list, _env_bool

# Production refuses Django's placeholder keys and short keys: a known or
# guessable key lets anyone forge sessions and login tokens.
from django.core.exceptions import ImproperlyConfigured
for _key_name in ('SECRET_KEY', 'JWT_SIGNING_KEY'):
    _key = globals()[_key_name]
    if _key.startswith('django-insecure') or len(_key) < 50:
        raise ImproperlyConfigured(
            f'{_key_name} is a placeholder or shorter than 50 characters. Generate one with: '
            'python -c "import secrets; print(secrets.token_urlsafe(64))"'
        )

# Debug mode
DEBUG = False

# Allowed hosts for the development environment
_raw_hosts=_as_list(os.getenv("PROD_ALLOWED_HOSTS"))
ALLOWED_HOSTS = [h for h in _raw_hosts if h]

# CORS Allowed origins for development
_raw_cors=_as_list(os.getenv('PROD_CORS_ALLOWED_ORIGINS'))
CORS_ALLOWED_ORIGINS = [h for h in _raw_cors if h]
# Only the listed origins may call with credentials. Allow-all is kept as a
# fallback for a deployment that has not set the list yet; set it.
CORS_ALLOW_ALL_ORIGINS = not CORS_ALLOWED_ORIGINS

# JSON only: the browsable API is a development aid.
REST_FRAMEWORK = {
    **REST_FRAMEWORK,
    'DEFAULT_RENDERER_CLASSES': ('rest_framework.renderers.JSONRenderer',),
}

# --- Transport / cookie / header hardening -----------------------------------
# Set behind a TLS-terminating proxy (nginx) that sends X-Forwarded-Proto.
SECURE_PROXY_SSL_HEADER = ('HTTP_X_FORWARDED_PROTO', 'https')
SESSION_COOKIE_SECURE = _env_bool('SESSION_COOKIE_SECURE', True)
CSRF_COOKIE_SECURE = _env_bool('CSRF_COOKIE_SECURE', True)
SESSION_COOKIE_HTTPONLY = True
SECURE_CONTENT_TYPE_NOSNIFF = True
SECURE_REFERRER_POLICY = 'strict-origin-when-cross-origin'
X_FRAME_OPTIONS = 'DENY'
# HSTS pins browsers to HTTPS; enable (e.g. 31536000) only once every host
# serving this API is on HTTPS.
SECURE_HSTS_SECONDS = int(os.environ.get('SECURE_HSTS_SECONDS') or 0)
SECURE_HSTS_INCLUDE_SUBDOMAINS = bool(SECURE_HSTS_SECONDS)
_raw_csrf_origins = _as_list(os.getenv('PROD_CSRF_TRUSTED_ORIGINS'))
if _raw_csrf_origins:
    CSRF_TRUSTED_ORIGINS = [h for h in _raw_csrf_origins if h]

# The refresh cookie is Secure unless explicitly turned off (plain-HTTP host).
AUTH_REFRESH_COOKIE_SECURE = _env_bool('AUTH_REFRESH_COOKIE_SECURE', True)

# Database configuration for development
DATABASES = {
        'default': {
            'ENGINE': 'django.db.backends.postgresql',
            'NAME': os.environ.get('PROD_DATABASE_NAME'),
            'USER': os.environ.get('PROD_DATABASE_USER'),
            'PASSWORD': os.environ.get('PROD_DATABASE_PASSWORD'),
            'HOST': os.environ.get('PROD_DATABASE_HOST'),
            'PORT': os.environ.get('PROD_DATABASE_PORT'),
            # HRM is served over ASGI, where Django's persistent connections are not
            # reused safely, so CONN_MAX_AGE stays 0 and pooling comes from PgBouncer
            # (TCL ERP API/docs/ops/pgbouncer_runbook.md).
            # Required behind PgBouncer in transaction mode, harmless without it.
            'DISABLE_SERVER_SIDE_CURSORS': True,
            'OPTIONS': {
                'connect_timeout': 5,
            },
        }
    }

# JWT configuration for development
SIMPLE_JWT = {
        'ACCESS_TOKEN_LIFETIME': timedelta(minutes=30),
        'REFRESH_TOKEN_LIFETIME': timedelta(days=1),
        'ROTATE_REFRESH_TOKENS': True,
        'BLACKLIST_AFTER_ROTATION': True,
        'UPDATE_LAST_LOGIN': True,
        
        'ALGORITHM': 'HS256',
        'SIGNING_KEY': JWT_SIGNING_KEY,
        'VERIFYING_KEY': None,
        'AUDIENCE': None,
        'ISSUER': None,
        
        'AUTH_HEADER_TYPES': ('Bearer',),
        'AUTH_HEADER_NAME': 'HTTP_AUTHORIZATION',
        'USER_ID_FIELD': 'id',
        'USER_ID_CLAIM': 'user_id',
        
        'AUTH_TOKEN_CLASSES': ('rest_framework_simplejwt.tokens.AccessToken',),
        'TOKEN_TYPE_CLAIM': 'token_type',
        
        'JTI_CLAIM': 'jti',
        
        'SLIDING_TOKEN_REFRESH_EXP_CLAIM': 'refresh_exp',
        'SLIDING_TOKEN_LIFETIME': timedelta(days=7),
        'SLIDING_TOKEN_REFRESH_LIFETIME': timedelta(days=14),
    }

# CSRF Trusted origins for development
_raw_csrf=_as_list(os.getenv('PROD_CSRF_TRUSTED_ORIGINS'))
CSRF_TRUSTED_ORIGINS = [h for h in _raw_csrf if h]

# Static files (CSS, JavaScript, Images)
STATIC_URL = 'static/'
STATIC_ROOT = os.path.join(BASE_DIR, 'staticfiles')
STATICFILES_DIRS = [
    os.path.join(BASE_DIR, 'static'),
]

# Media files (Uploaded files)
MEDIA_ROOT = os.path.join(BASE_DIR, 'Media_Files/')
MEDIA_URL = "/media_files/"

# Celery Configuration
CELERY_BROKER_URL = f"redis://:{os.environ.get('REDIS_SERVER_PASSWORD')}@{os.environ.get('VPS_SERVER_IP')}:{os.environ.get('REDIS_SERVER_PORT')}/{os.environ.get('REDIS_DB_PROD')}"
CELERY_RESULT_BACKEND = f"redis://:{os.environ.get('REDIS_SERVER_PASSWORD')}@{os.environ.get('VPS_SERVER_IP')}:{os.environ.get('REDIS_SERVER_PORT')}/{os.environ.get('REDIS_DB_PROD')}"
CELERY_ACCEPT_CONTENT = ['json']
CELERY_TASK_SERIALIZER = 'json'
CELERY_RESULT_SERIALIZER = 'json'
CELERY_TIMEZONE = 'Asia/Dhaka'
CELERY_TASK_DEFAULT_QUEUE = f"{os.environ.get('PROJECT_ENVIRONMENT')}_hrm_queue"

# Cache configuration for production
CACHES = {
        "default": {
            "BACKEND": "django_redis.cache.RedisCache",
            "LOCATION": f"redis://:{os.environ.get('REDIS_SERVER_PASSWORD')}@{os.environ.get('VPS_SERVER_IP')}:{os.environ.get('REDIS_SERVER_PORT')}/{os.environ.get('REDIS_DB_PROD')}",
            "OPTIONS": {
                "CLIENT_CLASS": "django_redis.client.DefaultClient",
            }
        }
    }

CHANNEL_LAYERS = {
    "default": {
        "BACKEND": "channels_redis.core.RedisChannelLayer",
        "CONFIG": {
            "hosts": [f"redis://:{os.environ.get('REDIS_SERVER_PASSWORD')}@{os.environ.get('VPS_SERVER_IP')}:{os.environ.get('REDIS_SERVER_PORT')}/{os.environ.get('CHANNEL_LAYERS_REDIS_DB_PROD')}"],
        },
    },
}

# ERP Webhook URL
ERP_WEBHOOK_URL=f"{os.environ.get('PROD_ERP_WEBHOOK_URL')}"

# Nexora AI declares a feature of its own (`nexora-ai`), so reconciliation has
# to be able to ask it. Only added when the URL is configured: an entry with no
# URL would be dropped anyway, and naming a service that is not deployed yet
# would report it as an unreachable source on every run.
# Deliberately not set in the test settings -- the suite must not depend on a
# sibling service being up.
_nexora_ai_base = os.environ.get('PROD_NEXORA_AI_BASE_URL')
if _nexora_ai_base:
    PERMISSION_REGISTRY_SERVICES = {
        **PERMISSION_REGISTRY_SERVICES,
        'nexora_ai': _nexora_ai_base,
    }


# Frontend URL
HRM_SITE_URL=os.environ.get(key='HRM_SITE_URL_PROD')