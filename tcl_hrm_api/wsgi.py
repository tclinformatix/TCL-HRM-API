"""
WSGI config for tcl_hrm_api project.

It exposes the WSGI callable as a module-level variable named ``application``.

For more information on this file, see
https://docs.djangoproject.com/en/5.2/howto/deployment/wsgi/
"""

import os

from django.core.wsgi import get_wsgi_application

if os.environ.get('PROJECT_ENVIRONMENT') == 'development':
    os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'tcl_hrm_api.settings')
else:
    os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'tcl_hrm_api.settings.prod')

application = get_wsgi_application()
