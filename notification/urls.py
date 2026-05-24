from django.urls import path, include
from rest_framework.routers import DefaultRouter
from .notification_viewset import *
from django.urls import re_path
from . import consumers

router = DefaultRouter()
router.register('notification',NotificationViewSet,basename='notification')

urlpatterns = [
    path('', include(router.urls)),
]


# notification websocket routing
websocket_urlpatterns = [
    re_path(r"^ws/notifications/$", consumers.NotificationConsumer.as_asgi()),
]