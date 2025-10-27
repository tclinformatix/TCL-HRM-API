from django.urls import path
from .views import (
    CompanySyncView,
    LocationSyncView,
    EmployeeSyncView,
    HealthCheckView
)

urlpatterns = [
    path('health/', HealthCheckView.as_view(), name='sync-health'),
    path('companies/', CompanySyncView.as_view(), name='sync-companies'),
    path('locations/', LocationSyncView.as_view(), name='sync-locations'),
    path('employees/', EmployeeSyncView.as_view(), name='sync-employees'),
]