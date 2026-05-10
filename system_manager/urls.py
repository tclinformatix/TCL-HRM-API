from django.urls import path, include
from rest_framework.routers import DefaultRouter
from .views import CommonViewSet

# Create a router and register our viewset with it
router = DefaultRouter()
router.register('common-properties', CommonViewSet,basename='common-properties'),

urlpatterns = [
    path('', include(router.urls)),
]