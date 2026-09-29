from tcl_hrm_api.settings.base import *
from tcl_hrm_api.settings.base import _as_list, _env_bool

# Debug mode
DEBUG = True

# Allowed hosts for the development environment
_raw_hosts=_as_list(os.getenv("DEV_ALLOWED_HOSTS"))
ALLOWED_HOSTS = [h for h in _raw_hosts if h]

# CORS Allowed origins for development
_raw_cors=_as_list(os.getenv('DEV_CORS_ALLOWED_ORIGINS'))
CORS_ALLOWED_ORIGINS = [h for h in _raw_cors if h]
CORS_ALLOW_ALL_ORIGINS = True

# Dev/test hosts are usually plain HTTP, where a Secure cookie is never stored.
AUTH_REFRESH_COOKIE_SECURE = _env_bool('AUTH_REFRESH_COOKIE_SECURE', False)

# Database configuration for development
DATABASES = {
        'default': {
            'ENGINE': 'django.db.backends.postgresql',
            'NAME': os.environ.get('TRUE_TEST_DATABASE_NAME'),
            'USER': os.environ.get('TRUE_TEST_DATABASE_USER'),
            'PASSWORD': os.environ.get('TRUE_TEST_DATABASE_PASSWORD'),
            'HOST': os.environ.get('TRUE_TEST_DATABASE_HOST'),
            'PORT': os.environ.get('TRUE_TEST_DATABASE_PORT'),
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
        'SLIDING_TOKEN_LIFETIME': timedelta(days=30),
        'SLIDING_TOKEN_REFRESH_LIFETIME': timedelta(days=60),
    }

# CSRF Trusted origins for development
_raw_csrf=_as_list(os.getenv('DEV_CSRF_TRUSTED_ORIGINS'))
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
CELERY_BROKER_URL = f"redis://:{os.environ.get('REDIS_SERVER_PASSWORD')}@{os.environ.get('VPS_SERVER_IP')}:{os.environ.get('REDIS_SERVER_PORT')}/{os.environ.get('REDIS_DB_TRUE_TEST')}"
CELERY_RESULT_BACKEND = f"redis://:{os.environ.get('REDIS_SERVER_PASSWORD')}@{os.environ.get('VPS_SERVER_IP')}:{os.environ.get('REDIS_SERVER_PORT')}/{os.environ.get('REDIS_DB_TRUE_TEST')}"
CELERY_ACCEPT_CONTENT = ['json']
CELERY_TASK_SERIALIZER = 'json'
CELERY_RESULT_SERIALIZER = 'json'
CELERY_TIMEZONE = 'Asia/Dhaka'
CELERY_TASK_DEFAULT_QUEUE = f"{os.environ.get('PROJECT_ENVIRONMENT')}_hrm_queue"

# Cache Configuration
CACHES = {
        "default": {
            "BACKEND": "django_redis.cache.RedisCache",
            "LOCATION": f"redis://:{os.environ.get('REDIS_SERVER_PASSWORD')}@{os.environ.get('VPS_SERVER_IP')}:{os.environ.get('REDIS_SERVER_PORT')}/{os.environ.get('REDIS_DB_TRUE_TEST')}",
            "OPTIONS": {
                "CLIENT_CLASS": "django_redis.client.DefaultClient",
            }
        }
    }
# `manage.py test` also runs on these settings, and its tests clear the cache
# and bump the permission version. On the dev server's Redis DB that moved
# `perm:version` every second while a suite ran (every open tab reloaded its
# menu each minute), wiped revoked sessions and rate limits, and let test users'
# permission sets land on the keys of dev users with the same ids.
if len(sys.argv) > 1 and sys.argv[1] == 'test':
    CACHES["default"]["LOCATION"] = (
        f"redis://:{os.environ.get('REDIS_SERVER_PASSWORD')}@{os.environ.get('VPS_SERVER_IP')}:"
        f"{os.environ.get('REDIS_SERVER_PORT')}/{os.environ.get('REDIS_DB_TRUE_TEST_RUNNER', '13')}"
    )
CHANNEL_LAYERS = {
    "default": {
        "BACKEND": "channels_redis.core.RedisChannelLayer",
        "CONFIG": {
            "hosts": [f"redis://:{os.environ.get('REDIS_SERVER_PASSWORD')}@{os.environ.get('VPS_SERVER_IP')}:{os.environ.get('REDIS_SERVER_PORT')}/{os.environ.get('CHANNEL_LAYERS_REDIS_DB_TRUE_TEST')}"],
        },
    },
}


# ERP Webhook URL
ERP_WEBHOOK_URL=os.environ.get('DEV_ERP_WEBHOOK_URL')

# Nexora AI declares a feature of its own (`nexora-ai`), so reconciliation has
# to be able to ask it. Only added when the URL is configured: an entry with no
# URL would be dropped anyway, and naming a service that is not deployed yet
# would report it as an unreachable source on every run.
# `true_test` is the environment the dev server actually runs under, which is
# why this is here; `test.py` is left without it so the unit suite never
# depends on a sibling service being up.
_nexora_ai_base = os.environ.get('DEV_NEXORA_AI_BASE_URL')
if _nexora_ai_base:
    PERMISSION_REGISTRY_SERVICES = {
        **PERMISSION_REGISTRY_SERVICES,
        'nexora_ai': _nexora_ai_base,
    }


# Frontend URL
HRM_SITE_URL=os.environ.get(key='HRM_SITE_URL_TRUE_TEST')