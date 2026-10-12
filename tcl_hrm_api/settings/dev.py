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
            'NAME': os.environ.get('DEV_DATABASE_NAME'),
            'USER': os.environ.get('DEV_DATABASE_USER'),
            'PASSWORD': os.environ.get('DEV_DATABASE_PASSWORD'),
            'HOST': os.environ.get('DEV_DATABASE_HOST'),
            'PORT': os.environ.get('DEV_DATABASE_PORT'),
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

# Non-prod Redis is local: the VPS Redis is reached over a lossy internet link and stalls requests.
# Containers (Kubernetes) point DEV_REDIS_HOST / DEV_REDIS_PASSWORD at the cluster Redis.
_redis_host = os.environ.get('DEV_REDIS_HOST') or '127.0.0.1'
_redis_port = os.environ.get('REDIS_SERVER_PORT', '6379')
_redis_auth = f":{os.environ['DEV_REDIS_PASSWORD']}@" if os.environ.get('DEV_REDIS_PASSWORD') else ''

# Celery Configuration
CELERY_BROKER_URL = f"redis://{_redis_auth}{_redis_host}:{_redis_port}/{os.environ.get('REDIS_DB_DEV')}"
CELERY_RESULT_BACKEND = f"redis://{_redis_auth}{_redis_host}:{_redis_port}/{os.environ.get('REDIS_DB_DEV')}"
CELERY_ACCEPT_CONTENT = ['json']
CELERY_TASK_SERIALIZER = 'json'
CELERY_RESULT_SERIALIZER = 'json'
CELERY_TIMEZONE = 'Asia/Dhaka'
CELERY_TASK_DEFAULT_QUEUE = f"{os.environ.get('PROJECT_ENVIRONMENT')}_hrm_queue"

# Cache Configuration
CACHES = {
        "default": {
            "BACKEND": "django_redis.cache.RedisCache",
            "LOCATION": f"redis://{_redis_auth}{_redis_host}:{_redis_port}/{os.environ.get('REDIS_DB_DEV')}",
            "OPTIONS": {
                "CLIENT_CLASS": "django_redis.client.DefaultClient",
                "SOCKET_CONNECT_TIMEOUT": 2,
                "SOCKET_TIMEOUT": 2,
            }
        }
    }

CHANNEL_LAYERS = {
    "default": {
        "BACKEND": "channels_redis.core.RedisChannelLayer",
        "CONFIG": {
            "hosts": [f"redis://{_redis_auth}{_redis_host}:{_redis_port}/{os.environ.get('CHANNEL_LAYERS_REDIS_DB_DEV')}"],
        },
    },
}

# ERP Webhook URL
ERP_WEBHOOK_URL=os.environ.get('DEV_ERP_WEBHOOK_URL')

# Nexora AI declares a feature of its own (`nexora-ai`), so reconciliation has
# to be able to ask it. Only added when the URL is configured: an entry with no
# URL would be dropped anyway, and naming a service that is not deployed yet
# would report it as an unreachable source on every run.
# Deliberately not set in the test settings -- the suite must not depend on a
# sibling service being up.
_nexora_ai_base = os.environ.get('DEV_NEXORA_AI_BASE_URL')
if _nexora_ai_base:
    PERMISSION_REGISTRY_SERVICES = {
        **PERMISSION_REGISTRY_SERVICES,
        'nexora_ai': _nexora_ai_base,
    }


# Frontend URL
HRM_SITE_URL=os.environ.get(key='HRM_SITE_URL_DEV')