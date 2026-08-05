from django.urls import path, include
from rest_framework.routers import DefaultRouter
from .viewset.attendance_settings_viewset import AttendanceSettingsViewSet
from .viewset.workshift_views import WorkShiftViewSet
from .viewset.attendance_record_viewset import AttendanceRecordViewSet
from .attendance_regularization_request_viewset import AttendanceRegularizationRecordViewSet
from .viewset.manual_attendance_record_viewset import ManualAttendanceViewSet
from .viewset.company_holiday_viewset import CompanyHolidayViewSet
from .viewset.employee_holiday_viewset import EmployeeSpecificHolidayViewset
from .viewset.overtime_type_viewset import OvertimeTypeViewSet
from .viewset.overtime_record_viewset import OvertimeRecordViewSet
from .viewset.employee_regularization_viewset import EmployeeRegularizationViewSet

# Create a router and register our viewset with it
router = DefaultRouter()
router.register('attendance-settings', AttendanceSettingsViewSet,basename='attendance-settings'),
router.register('workshifts',WorkShiftViewSet,basename='workshifts')
router.register('attendance-records',AttendanceRecordViewSet,basename='attendance-records')
router.register('manual-attendance',ManualAttendanceViewSet,basename='manual-attendance')
router.register('attendance-regularization-requests', AttendanceRegularizationRecordViewSet, basename='attendance-regularization-requests')
router.register('company-holiday',CompanyHolidayViewSet,basename='company-holiday')
router.register('employee-specific-holiday',EmployeeSpecificHolidayViewset,basename='employee-specific-holiday')
router.register('overtime-type',OvertimeTypeViewSet,basename='overtime-type')
router.register('overtime-record',OvertimeRecordViewSet,basename='overtime-record')
router.register('employee-regularization',EmployeeRegularizationViewSet,basename='employee-regularization')

urlpatterns = [
    path('', include(router.urls)),
]