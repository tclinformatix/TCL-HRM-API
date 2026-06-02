import os
import re
import json
from pathlib import Path
from dotenv import load_dotenv
from datetime import timedelta
from celery.schedules import crontab
from microservice_auth.config import get_default_settings

# Load environment variables
load_dotenv()

BASE_DIR = Path(__file__).resolve().parent.parent.parent

def _as_list(env_value: str | None):
    """Accept JSON array or comma-separated string; return list[str]."""
    if not env_value:
        return []
    env_value = env_value.strip()
    try:
        data = json.loads(env_value)
        if isinstance(data, list):
            return [str(x).strip() for x in data]
    except json.JSONDecodeError:
        pass
    # fallback: comma-separated
    return [x.strip() for x in env_value.split(",") if x.strip()]


# Secret key for Django backend
SECRET_KEY = os.environ.get('SECRET_KEY')

JWT_COOKIE_DEFAULTS = {
    'ACCESS_TOKEN_NAME': 'access_token',
    'REFRESH_TOKEN_NAME': 'refresh_token',
    'ACCESS_MAX_AGE': 60 * 60 * 24 * 60,
    'REFRESH_MAX_AGE': 60 * 60 * 24 * 90,
    'HTTPONLY': True,
    'PATH': '/',
    'DOMAIN': None,
}

# Application definition
INSTALLED_APPS = [
    'daphne',
    'django.contrib.admin',
    'django.contrib.auth',
    'django.contrib.contenttypes',
    'django.contrib.sessions',
    'django.contrib.messages',
    'django.contrib.staticfiles',
    'rest_framework',
    'rest_framework.authtoken',
    'rest_framework_simplejwt.token_blacklist',
    'django_countries',
    'django_celery_beat',
    'corsheaders',
    
    # Applications
    'business_company',
    'employee',
    'utils',
    'authentication',
    'system_manager',
    'audit',
    'attendance',
    'service_leave_management',
    'service_payroll',
    'notification',
    'manage_permissions',
    'service_recruitment_management',
    'core_hr',
    'salary_appraisal',
    'sync_provider',
    'microservice_auth',
    'mess_fooding',
    'channels'
]

# Service Authentication
SERVICE_AUTH_SECRET = os.environ.get('SERVICE_AUTH_SECRET')
_raw_services=_as_list(os.getenv('ALLOWED_SERVICES'))
ALLOWED_SERVICES = [h for h in _raw_services if h]

MIDDLEWARE = [
    'django.middleware.security.SecurityMiddleware',
    'corsheaders.middleware.CorsMiddleware',
    'django.contrib.sessions.middleware.SessionMiddleware',
    'django.middleware.common.CommonMiddleware',
    'django.middleware.csrf.CsrfViewMiddleware',
    'django.contrib.auth.middleware.AuthenticationMiddleware',
    'authentication.middleware.ActiveEmployeeMiddleware',
    'django.contrib.messages.middleware.MessageMiddleware',
    'django.middleware.clickjacking.XFrameOptionsMiddleware',
    # CRUD Logging Middleware for employee app
    'employee.audit_utils.AuditLogMiddleware',
    # Permissions Middleware
    # 'manage_permissions.check_permissions_middleware.CreateAndCheckPermissionsMiddleware',
    
]

ROOT_URLCONF = 'tcl_hrm_api.urls'

CORS_EXPOSE_HEADERS = ["Content-Disposition", "X-Custom-Header"]
CORS_ALLOWED_ORIGINS = [
    'http://localhost:3000',
    'http://localhost:4000',
]

# CORS Configuration
CORS_ALLOW_CREDENTIALS = True
CORS_ALLOW_METHODS = [
    'DELETE',
    'GET',
    'OPTIONS',
    'PATCH',
    'POST',
    'PUT',
]
CORS_ALLOW_HEADERS = [
    "accept",
    "accept-encoding",
    "authorization",
    "content-type",
    "dnt",
    "origin",
    "user-agent",
    "x-csrftoken",
    "x-requested-with",
    "HTTP_X_API_KEY",
]

# Template Configuration
TEMPLATES = [
    {
        'BACKEND': 'django.template.backends.django.DjangoTemplates',
        'DIRS': [os.path.join(BASE_DIR, 'templates')],
        'APP_DIRS': True,
        'OPTIONS': {
            'context_processors': [
                'django.template.context_processors.request',
                'django.contrib.auth.context_processors.auth',
                'django.contrib.messages.context_processors.messages',
            ],
        },
    },
]
# WSGI Application
WSGI_APPLICATION = 'tcl_hrm_api.wsgi.application'

# ASGI Application (required for Django Channels / WebSocket support)
ASGI_APPLICATION = 'tcl_hrm_api.asgi.application'

# Authentication Model
AUTH_USER_MODEL = 'authentication.HRMUser'

AUTH_PASSWORD_VALIDATORS = [
    {
        'NAME': 'django.contrib.auth.password_validation.UserAttributeSimilarityValidator',
    },
    {
        'NAME': 'django.contrib.auth.password_validation.MinimumLengthValidator',
    },
    {
        'NAME': 'django.contrib.auth.password_validation.CommonPasswordValidator',
    },
    {
        'NAME': 'django.contrib.auth.password_validation.NumericPasswordValidator',
    },
]

# Django REST Framework Configuration
REST_FRAMEWORK = {
    'DEFAULT_AUTHENTICATION_CLASSES': (
        'authentication.utils.cookie_auth.CookieJWTAuthentication',
    ),
    'DEFAULT_PERMISSION_CLASSES': (
        'rest_framework.permissions.IsAuthenticated',
    ),
}

# Internationalization
LANGUAGE_CODE = 'en-us'
TIME_ZONE = 'Asia/Dhaka'
USE_I18N = True
USE_TZ = True
    
# Resized Image Fields
DJANGORESIZED_DEFAULT_SIZE = [1920, 1080]
DJANGORESIZED_DEFAULT_SCALE = 0.5
DJANGORESIZED_DEFAULT_QUALITY = 75
DJANGORESIZED_DEFAULT_KEEP_META = True
DJANGORESIZED_DEFAULT_NORMALIZE_ROTATION = True

# Default primary key field type
DEFAULT_AUTO_FIELD = 'django.db.models.BigAutoField'
    
# Celery Configuration
CELERY_BEAT_SCHEDULER = 'django_celery_beat.schedulers:DatabaseScheduler'

# Firebase Configuration
FIREBASE_CONFIG = {
    "type":  os.environ.get('TYPE'),
    "project_id": os.environ.get('PROJECT_ID'),
    "private_key_id": os.environ.get('PRIVATE_KEY_ID'),
    "private_key": os.environ.get('PRIVATE_KEY', '').replace('\\n', '\n'),
    "client_email": os.environ.get('CLIENT_EMAIL'),
    "client_id": os.environ.get('CLIENT_ID'),
    "auth_uri": os.environ.get('AUTH_URI'),
    "token_uri": os.environ.get('TOKEN_URI'),
    "auth_provider_x509_cert_url": os.environ.get('AUTH_PROVIDER_X509_CERT_URL'),
    "client_x509_cert_url": os.environ.get('CLIENT_X509_CERT_URL', '')
}

SERVICE_NAME = 'hrm'
CSRF_COOKIE_SECURE = True