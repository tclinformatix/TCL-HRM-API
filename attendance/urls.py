from django.urls import path, include, re_path
from rest_framework.routers import DefaultRouter
from . import consumers
from .viewset.attendance_settings_viewset import AttendanceSettingsViewSet
from .viewset.location_attendance_settings_viewset import LocationAttendanceSettingsViewSet
from .viewset.workshift_views import WorkShiftViewSet
from .viewset.attendance_record_viewset import AttendanceRecordViewSet
from .viewset.manual_attendance_record_viewset import ManualAttendanceViewSet
from .viewset.manual_attendance_bulk_viewset import ManualAttendanceBulkUploadViewSet
from .viewset.company_holiday_viewset import CompanyHolidayViewSet
from .viewset.employee_holiday_viewset import EmployeeSpecificHolidayViewset
from .viewset.overtime_type_viewset import OvertimeTypeViewSet
from .viewset.overtime_record_viewset import OvertimeRecordViewSet
from .viewset.employee_regularization_viewset import EmployeeRegularizationViewSet
from .viewset.my_regularization_request_viewset import MyRegularizationRequestViewSet

# Create a router and register our viewset with it
router = DefaultRouter()
router.register('attendance-settings', AttendanceSettingsViewSet,basename='attendance-settings')
router.register('attendance-location-settings', LocationAttendanceSettingsViewSet,basename='attendance-location-settings')
router.register('workshifts',WorkShiftViewSet,basename='workshifts')
router.register('attendance-records',AttendanceRecordViewSet,basename='attendance-records')
# Registered before 'manual-attendance' so `bulk/...` is not read as a record pk.
router.register('manual-attendance/bulk',ManualAttendanceBulkUploadViewSet,basename='manual-attendance-bulk')
router.register('manual-attendance',ManualAttendanceViewSet,basename='manual-attendance')
router.register('company-holiday',CompanyHolidayViewSet,basename='company-holiday')
router.register('employee-specific-holiday',EmployeeSpecificHolidayViewset,basename='employee-specific-holiday')
router.register('overtime-type',OvertimeTypeViewSet,basename='overtime-type')
router.register('overtime-record',OvertimeRecordViewSet,basename='overtime-record')
router.register('employee-regularization',EmployeeRegularizationViewSet,basename='employee-regularization')
router.register('my-regularization-request',MyRegularizationRequestViewSet,basename='my-regularization-request')

from .reports.urls import attendance_report_routes

urlpatterns = [
    # Mounted before the router so `reports/` cannot be swallowed by a
    # router-generated detail route.
    path('reports/', include(attendance_report_routes)),
    path('', include(router.urls)),
]


# attendance websocket routing - live punch updates. Wired into the same
# JWTAuthMiddleware(URLRouter(...)) stack as notifications, in tcl_hrm_api/asgi.py.
websocket_urlpatterns = [
    re_path(r"^ws/attendance/$", consumers.AttendanceConsumer.as_asgi()),
]