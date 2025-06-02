from django.urls import path, include
from rest_framework.routers import DefaultRouter
from .notification_viewset import *

router = DefaultRouter()
router.register('notification',NotificationViewSet,basename='notification')

urlpatterns = [
    path('', include(router.urls)),
]
