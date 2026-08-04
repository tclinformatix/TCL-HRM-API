from django.urls import path, include
from rest_framework.routers import DefaultRouter
from .viewset.attendance_settings_viewset import AttendanceSettingsViewSet
from .viewset.workshift_views import WorkShiftViewSet
from .viewset.attendance_record_viewset import AttendanceRecordViewSet
from .attendance_regularization_request_viewset import AttendanceRegularizationRecordViewSet
from .viewset.manual_attendance_record_viewset import ManualAttendanceViewSet

# Create a router and register our viewset with it
router = DefaultRouter()
router.register('attendance-settings', AttendanceSettingsViewSet,basename='attendance-settings'),
router.register('workshifts',WorkShiftViewSet,basename='workshifts')
router.register('attendance-records',AttendanceRecordViewSet,basename='attendance-records')
router.register('manual-attendance',ManualAttendanceViewSet,basename='manual-attendance')
router.register('attendance-regularization-requests', AttendanceRegularizationRecordViewSet, basename='attendance-regularization-requests')

urlpatterns = [
    path('', include(router.urls)),
]