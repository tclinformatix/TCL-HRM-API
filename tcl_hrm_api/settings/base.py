import os
import re
import json
import sys
from pathlib import Path
from dotenv import load_dotenv
from datetime import timedelta
from celery.schedules import crontab
from microservice_auth.config import get_default_settings

# Load environment variables. Under `runserver` the autoreloader's parent loads
# .env once and reloaded children inherit it, so without override an edited .env
# was ignored until a full restart. The reloaded child (RUN_MAIN) re-reads it;
# authentication/apps.py also restarts runserver when .env changes.
load_dotenv(override=os.environ.get('RUN_MAIN') == 'true')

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
if not SECRET_KEY:
    # Never fall back to a built-in key: anyone who knows it can forge sessions
    # (and, in HRM, login tokens).
    from django.core.exceptions import ImproperlyConfigured
    raise ImproperlyConfigured('SECRET_KEY is not set. Put a long random value in the .env file.')

# Key that signs login tokens. Separate from SECRET_KEY so either can be rotated
# on its own (rotating this one signs everybody out); falls back to SECRET_KEY.
JWT_SIGNING_KEY = os.environ.get('JWT_SIGNING_KEY') or SECRET_KEY
    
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
    # The AI assistant's read-only view of `dashboard.core`'s providers. Owns
    # no models; installed so Django resolves its app label the same way as
    # everything else that appears in a stack trace or a test label.
    'ai_access',
]

# Service Authentication
SERVICE_AUTH_SECRET = os.environ.get('SERVICE_AUTH_SECRET')
_raw_services=_as_list(os.getenv('ALLOWED_SERVICES'))
ALLOWED_SERVICES = [h for h in _raw_services if h]


def _env_bool(name, default):
    value = os.environ.get(name)
    if value is None or value.strip() == '':
        return default
    return value.strip().lower() in ('1', 'true', 'yes', 'on')


# Accept service calls that carry only the old v1 signature (no nonce). Turn off
# once HRM and ERP both run the v2 signer (authentication/utils/service_signing.py).
SERVICE_AUTH_ACCEPT_LEGACY = _env_bool('SERVICE_AUTH_ACCEPT_LEGACY', True)

# --- Login session security (authentication/session_security.py) -------------
# The refresh token lives in an HttpOnly cookie scoped to /api/auth/, out of
# reach of page scripts. It needs HTTPS (Secure) and the frontend on the same
# site as this API (SameSite=Lax); set AUTH_REFRESH_COOKIE_SAMESITE=None for a
# cross-site deployment (that also requires Secure).
AUTH_REFRESH_COOKIE_NAME = 'hrm_refresh'
AUTH_REFRESH_COOKIE_PATH = '/api/auth/'
AUTH_REFRESH_COOKIE_DOMAIN = os.environ.get('AUTH_REFRESH_COOKIE_DOMAIN') or None
AUTH_REFRESH_COOKIE_SAMESITE = os.environ.get('AUTH_REFRESH_COOKIE_SAMESITE', 'Lax')
# Environment files override the default below (True in prod).
AUTH_REFRESH_COOKIE_SECURE = _env_bool('AUTH_REFRESH_COOKIE_SECURE', True)
# Transition flags for the frontend that still keeps the refresh token in
# storage. Turn both off once the cookie-based frontend is deployed.
AUTH_RETURN_REFRESH_IN_BODY = _env_bool('AUTH_RETURN_REFRESH_IN_BODY', True)
AUTH_ACCEPT_REFRESH_IN_BODY = _env_bool('AUTH_ACCEPT_REFRESH_IN_BODY', True)
# Origins allowed to use the refresh cookie; empty means CORS_ALLOWED_ORIGINS.
AUTH_TRUSTED_ORIGINS = _as_list(os.getenv('AUTH_TRUSTED_ORIGINS'))
# Paths a password-change-only token may call.
PASSWORD_CHANGE_ALLOWED_PATHS = (
    '/api/auth/change-password/',
    '/api/auth/logout/',
)
# Reverse proxies in front of this app that append to X-Forwarded-For (nginx = 1;
# 0 when clients connect directly). Used to find the real client IP.
TRUSTED_PROXY_COUNT = int(os.environ.get('TRUSTED_PROXY_COUNT') or 1)
# Off under `manage.py test`: the test cache is a shared Redis database, so
# counters would carry across tests. The security tests switch it back on.
AUTH_RATE_LIMITS_ENABLED = _env_bool('AUTH_RATE_LIMITS_ENABLED', sys.argv[1:2] != ['test'])
# Overrides for authentication.session_security.auth_limit, e.g.
# {'login_ip': (60, 60)}.
AUTH_RATE_LIMITS = {}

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
    # Lets payroll_sync record who changed a payroll input after calculation.
    'service_payroll.payroll_sync.tracking.CurrentRequestMiddleware',
    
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
        # simplejwt plus blocked-user, logged-out-session and revoked-token checks.
        'authentication.session_security.HRMJWTAuthentication',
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

# Uploads of browser-executable or program files are refused before they are
# stored (utils/upload_guard.py); the defaults then handle everything else.
FILE_UPLOAD_HANDLERS = [
    'utils.upload_guard.BlockedFileTypeUploadHandler',
    'django.core.files.uploadhandler.MemoryFileUploadHandler',
    'django.core.files.uploadhandler.TemporaryFileUploadHandler',
]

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
# Salary advances created from this moment on are repaid from a single pay period and are
# re-checked against the basic-salary / projected-net-pay caps at approval and disbursement.
# Advances raised before it run their course under the old rules. ISO datetime, Asia/Dhaka.
def _aware_datetime(raw):
    from datetime import datetime
    from zoneinfo import ZoneInfo
    value = datetime.fromisoformat(raw)
    return value if value.tzinfo else value.replace(tzinfo=ZoneInfo(TIME_ZONE))


SALARY_ADVANCE_CAPS_EFFECTIVE_FROM = _aware_datetime(
    os.getenv('SALARY_ADVANCE_CAPS_EFFECTIVE_FROM', '2026-10-15T00:00:00')
)
