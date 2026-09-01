import os

os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'tcl_hrm_api.settings')

from django.core.asgi import get_asgi_application

# Must be called before any app-specific imports to initialize the app registry
django_asgi_app = get_asgi_application()

from channels.routing import ProtocolTypeRouter, URLRouter
from notification.urls import websocket_urlpatterns as notification_websocket_urlpatterns
from attendance.urls import websocket_urlpatterns as attendance_websocket_urlpatterns
from notification.middleware import JWTAuthMiddleware

websocket_urlpatterns = (
    notification_websocket_urlpatterns + attendance_websocket_urlpatterns
)

application = ProtocolTypeRouter({
    "http": django_asgi_app,
    "websocket": JWTAuthMiddleware(URLRouter(websocket_urlpatterns)),
})
