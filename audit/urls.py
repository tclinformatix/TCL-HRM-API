from django.urls import path, include
from rest_framework.routers import DefaultRouter

from .views import CRUDLogViewSet

app_name = 'audit'

# Create a router for the viewset
router = DefaultRouter()
router.register(r'logs', CRUDLogViewSet, basename='crudlog')

urlpatterns = [
    # Include router URLs
    path('', include(router.urls)),
]

# The router will automatically create the following endpoints:
# - /api/audit/logs/ - List all logs (GET)
# - /api/audit/logs/{id}/ - Retrieve a specific log (GET)
# - /api/audit/logs/model/{model_name}/ - Custom action for model logs
# - /api/audit/logs/record/{model_name}/{record_id}/ - Custom action for record logs
# - /api/audit/logs/my-logs/ - Custom action for current user's logs