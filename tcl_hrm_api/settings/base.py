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
    
# Application definition
INSTALLED_APPS = [
    'daphne',
    'django.contrib.admin',
    'django.contrib.auth',
    'django.contrib.contenttypes',
    'django.contrib.sessions',
    'django.contrib.messages',
    'django.contrib.staticfiles',
    'django.contrib.postgres',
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
    'channels',
    'bulk_operations',
    # The analytics workspace. Previously URL-included only, which was fine
    # while it had no models; it now owns `UserDashboardPreference` and a
    # startup check that the widget catalogue matches the provider registry,
    # both of which need the app to be installed.
    'dashboard',
]

# Service Authentication
SERVICE_AUTH_SECRET = os.environ.get('SERVICE_AUTH_SECRET')
_raw_services=_as_list(os.getenv('ALLOWED_SERVICES'))
ALLOWED_SERVICES = [h for h in _raw_services if h]

# Sources `manage.py reconcile_permissions` reads to decide what should be
# grantable. Both are optional: a missing one is reported and falls back to the
# last stored snapshot rather than failing the run.
#
# The menu tree, served by the frontend's existing /api/menu-initialize route.
# Set per environment; without it, reconcile needs --menu-file.
HRM_SITE_URL = os.environ.get('HRM_SITE_URL')

# Sibling services whose decorators declare features of their own — their
# requirements cannot be seen from this process, so they are fetched over HTTP.
# Left empty deliberately: `service_client.service_base_urls()` derives ERP's
# base from the ERP_WEBHOOK_URL that every environment already configures for
# the sync outbox, so this only needs filling in to override that or to add a
# third service.
PERMISSION_REGISTRY_SERVICES = {}

MIDDLEWARE = [
    'django.middleware.security.SecurityMiddleware',
    # Compresses /api/service_permission/ responses only; placed early so it
    # runs after every other middleware has finished writing the body.
    'manage_permissions.middleware.PermissionApiGZipMiddleware',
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

CORS_ALLOW_ALL_ORIGINS = True
# The frontend is a different origin, so a response header it is not listed here
# is invisible to browser JS even though the server sends it. `Link` and
# `Deprecation` are what the retired dashboard endpoints use to name their
# successor (dashboard/views/hr_dashboard_views.py); without these two entries
# the 410's headers are readable by curl and by a server-side consumer, and
# silently null in the browser.
CORS_EXPOSE_HEADERS = ["Content-Disposition", "X-Custom-Header", "Link", "Deprecation"]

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
        'rest_framework_simplejwt.authentication.JWTAuthentication',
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

# Admin forms for payroll runs post one field per selected employee across
# several M2M pickers plus the payroll record inlines, which overruns the
# default limit of 1000.
DATA_UPLOAD_MAX_NUMBER_FIELDS = 20000

# Resized Image Fields
DJANGORESIZED_DEFAULT_SIZE = [1920, 1080]
DJANGORESIZED_DEFAULT_SCALE = 0.5
DJANGORESIZED_DEFAULT_QUALITY = 75
DJANGORESIZED_DEFAULT_KEEP_META = True
DJANGORESIZED_DEFAULT_NORMALIZE_ROTATION = True

# Default primary key field type
DEFAULT_AUTO_FIELD = 'django.db.models.BigAutoField'

# Keeps tests from calling the live ERP server. See tcl_hrm_api/test_runner.py.
TEST_RUNNER = 'tcl_hrm_api.test_runner.OfflineERPRunner'
    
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