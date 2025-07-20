from django.urls import path, include
from rest_framework.routers import DefaultRouter
from .views.employee_dashboard_views import EmployeeDashboardViewSet
from .views.hr_dashboard_views import HRDashboardViewSet

app_name = 'dashboard'

router=DefaultRouter()
router.register(r'employee-dashboard',EmployeeDashboardViewSet, basename='employee')
router.register(r'hr-dashboard',HRDashboardViewSet,basename='hr-dashboard')

urlpatterns = [
    path('', include(router.urls)),
]
