import os

os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'tcl_hrm_api.settings')

from django.core.asgi import get_asgi_application

# Must be called before any app-specific imports to initialize the app registry
django_asgi_app = get_asgi_application()

from channels.routing import ProtocolTypeRouter, URLRouter
from channels.security.websocket import AllowedHostsOriginValidator
from notification.urls import websocket_urlpatterns
from notification.middleware import JWTAuthMiddleware

application = ProtocolTypeRouter({
    "http": django_asgi_app,
    "websocket": AllowedHostsOriginValidator(
        JWTAuthMiddleware(URLRouter(websocket_urlpatterns))
    ),
})
