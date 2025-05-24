from django.urls import path, include
from rest_framework.routers import DefaultRouter
from .attendance_settings_viewset import AttendanceSettingsViewSet
from .workshift_views import WorkShiftViewSet
from .attendance_record_viewset import AttendanceRecordViewSet

# Create a router and register our viewset with it
router = DefaultRouter()
router.register('attendance-settings', AttendanceSettingsViewSet,basename='attendance-settings'),
router.register('workshifts',WorkShiftViewSet,basename='workshifts')
router.register('attendance-records',AttendanceRecordViewSet,basename='attendance-records')

urlpatterns = [
    path('', include(router.urls)),
]