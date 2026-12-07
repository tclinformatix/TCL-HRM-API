from django.urls import path
from .views import (
    CompanySyncView,
    LocationSyncView,
    EmployeeSyncView,
    HealthCheckView,
    NotificationView,
    CompanyImageView,
    SkillSyncView,
    EmployeeSalarySyncView,
    LeaveSyncView,
    AttendanceSyncView,
    ShiftSyncView,
    HolidaySyncView,
)
from signatory_bridge.views import SignatoryApprovalPrecheckView, SignatoryCallbackView, SignatoryRejectionPrecheckView

urlpatterns = [
    path('health/', HealthCheckView.as_view(), name='sync-health'),
    path('companies/', CompanySyncView.as_view(), name='sync-companies'),
    path('companies/image/', CompanyImageView.as_view(), name='companies-image'),
    path('locations/', LocationSyncView.as_view(), name='sync-locations'),
    path('employees/', EmployeeSyncView.as_view(), name='sync-employees'),
    path('skills/', SkillSyncView.as_view(), name='sync-skills'),
    path('employee-salaries/', EmployeeSalarySyncView.as_view(), name='sync-employee-salaries'),
    path('leave/', LeaveSyncView.as_view(), name='sync-leave'),
    path('attendance/', AttendanceSyncView.as_view(), name='sync-attendance'),
    path('shifts/', ShiftSyncView.as_view(), name='sync-shifts'),
    path('holidays/', HolidaySyncView.as_view(), name='sync-holidays'),
    path('send-notification/',NotificationView.as_view(),name='send-notification'),
    path('signatory-callback/', SignatoryCallbackView.as_view(), name='signatory-callback'),
    path('signatory-approval-precheck/', SignatoryApprovalPrecheckView.as_view(), name='signatory-approval-precheck'),
    path('signatory-rejection-precheck/', SignatoryRejectionPrecheckView.as_view(), name='signatory-rejection-precheck'),
]