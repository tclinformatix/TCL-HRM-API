from django.urls import path
from .views import (
    CompanySyncView,
    LocationSyncView,
    EmployeeSyncView,
    HealthCheckView,
    NotificationView,
    CompanyImageView
)

urlpatterns = [
    path('health/', HealthCheckView.as_view(), name='sync-health'),
    path('companies/', CompanySyncView.as_view(), name='sync-companies'),
    path('companies/image/', CompanyImageView.as_view(), name='companies-image'),
    path('locations/', LocationSyncView.as_view(), name='sync-locations'),
    path('employees/', EmployeeSyncView.as_view(), name='sync-employees'),
    path('send-notification/',NotificationView.as_view(),name='send-notification')
]