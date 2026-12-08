"""Pick the settings module for an entry point from PROJECT_ENVIRONMENT.

Every entry point (manage.py, celery.py) needs the same mapping. Keeping it
here stops them drifting: the Celery worker used to default to
``tcl_hrm_api.settings.base``, which defines no DATABASES, STATIC_URL or
CELERY_* settings of its own, so loading the URLconf blew up on an empty
static prefix.
"""
import os

from dotenv import load_dotenv

_SETTINGS_BY_ENVIRONMENT = {
    'development': 'tcl_hrm_api.settings.dev',
    'production': 'tcl_hrm_api.settings.prod',
    'test': 'tcl_hrm_api.settings.test',
    'true_test': 'tcl_hrm_api.settings.true_test',
    'staging': 'tcl_hrm_api.settings.staging',
}

DEFAULT_SETTINGS_MODULE = 'tcl_hrm_api.settings.dev'


def setup_settings_module():
    """Set DJANGO_SETTINGS_MODULE unless it is already exported, and return it."""
    load_dotenv()
    settings_module = _SETTINGS_BY_ENVIRONMENT.get(
        os.environ.get('PROJECT_ENVIRONMENT'), DEFAULT_SETTINGS_MODULE
    )
    os.environ.setdefault('DJANGO_SETTINGS_MODULE', settings_module)
    return os.environ['DJANGO_SETTINGS_MODULE']
