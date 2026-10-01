
from django.urls import path, include
from rest_framework.routers import DefaultRouter
from .views import (
    CompanyLeavePolicyViewSet,
    CompanyLeaveSignatoryLayerViewSet,
    HRLeaveRequestViewSet,
    LeaveApprovalViewSet,
    EmployeeLeaveBalanceViewSet,
    EmployeeLeaveViewSet,
    LeaveReportViewSet,
)

# Create the URL patterns for each viewset

# Admin/HR Leave Policy routes
policy_routes = [
    path('fetch-all/', CompanyLeavePolicyViewSet.as_view({'get': 'fetch_all'}), name='leave-policy-fetch-all'),
    path('fetch-all-active-inactive/', CompanyLeavePolicyViewSet.as_view({'get': 'fetch_all_active_inactive'}), name='leave-policy-fetch-all-active-inactive'),
    path('<int:pk>/fetch-policy/', CompanyLeavePolicyViewSet.as_view({'get': 'fetch_policy'}), name='leave-policy-fetch'),
    path('create/', CompanyLeavePolicyViewSet.as_view({'post': 'create_policy'}), name='leave-policy-create'),
    path('<int:pk>/update/', CompanyLeavePolicyViewSet.as_view({'put': 'update_policy'}), name='leave-policy-update'),
    path('<int:pk>/delete/', CompanyLeavePolicyViewSet.as_view({'delete': 'delete_policy'}), name='leave-policy-delete'),
]

# Admin/HR Signatory Layer routes
signatory_routes = [
    path('fetch-all/', CompanyLeaveSignatoryLayerViewSet.as_view({'get': 'fetch_all'}), name='signatory-layer-fetch-all'),
    path('<int:pk>/fetch-layer/', CompanyLeaveSignatoryLayerViewSet.as_view({'get': 'fetch_layer'}), name='signatory-layer-fetch'),
    path('create/', CompanyLeaveSignatoryLayerViewSet.as_view({'post': 'create_layer'}), name='signatory-layer-create'),
    path('<int:pk>/update/', CompanyLeaveSignatoryLayerViewSet.as_view({'put': 'update_layer'}), name='signatory-layer-update'),
    path('<int:pk>/delete/', CompanyLeaveSignatoryLayerViewSet.as_view({'delete': 'delete_layer'}), name='signatory-layer-delete'),
]

# Admin/HR Leave Request Management routes
hr_leave_request_routes = [
    path('utils/',HRLeaveRequestViewSet.as_view({'get':'utils'}),name='utils'),
    path('fetch-all/', HRLeaveRequestViewSet.as_view({'get': 'fetch_all'}), name='hr-leave-request-fetch-all'),
    path('fetch-employee-special-leave-eligibility/',HRLeaveRequestViewSet.as_view({'get':'fetch_employee_special_leave_eligiblity'}),name='fetch-employee-special-leave-eligiblity'),
    path('fetch-employee-earned-leave-eligibility/',HRLeaveRequestViewSet.as_view({'get':'fetch_employee_earned_leave_eligiblity'}),name='fetch-employee-earned-leave-eligibility'),
    path('<int:pk>/fetch-request/', HRLeaveRequestViewSet.as_view({'get': 'fetch_request'}), name='hr-leave-request-fetch'),
    path('create/', HRLeaveRequestViewSet.as_view({'post': 'create_request'}), name='hr-leave-request-create'),
    path('<int:pk>/update/', HRLeaveRequestViewSet.as_view({'put': 'update_request'}), name='hr-leave-request-update'),
    path('<int:pk>/delete/', HRLeaveRequestViewSet.as_view({'delete': 'delete_request'}), name='hr-leave-request-delete'),
    path('<int:pk>/approve/', HRLeaveRequestViewSet.as_view({'post': 'approve_request'}), name='hr-leave-request-approve'),
    path('<int:pk>/reject/', HRLeaveRequestViewSet.as_view({'post': 'reject_request'}), name='hr-leave-request-reject'),
]

# Leave Approval Workflow routes
leave_approval_routes = [
    path('fetch-all/', LeaveApprovalViewSet.as_view({'get': 'fetch_all'}), name='leave-approval-fetch-all'),
    path('<int:pk>/fetch-approval/', LeaveApprovalViewSet.as_view({'get': 'fetch_approval'}), name='leave-approval-fetch'),
    path('<int:pk>/can-edit/',LeaveApprovalViewSet.as_view({'get':'can_edit_leave'}),name='can-edit-leave'),
    path('<int:pk>/edit-leave/',LeaveApprovalViewSet.as_view({'post':'edit_leave'}),name='edit-leave'),
    path('<int:pk>/approve/', LeaveApprovalViewSet.as_view({'post': 'approve'}), name='leave-approval-approve'),
    path('<int:pk>/reject/', LeaveApprovalViewSet.as_view({'post': 'reject'}), name='leave-approval-reject'),
    path('pending-approvals/', LeaveApprovalViewSet.as_view({'get': 'pending_approvals'}), name='leave-approval-pending'),
    path('<int:pk>/cancel-leave-request/', LeaveApprovalViewSet.as_view({'post': 'cancel_leave_request'}), name='cancel-leave-request'),
    path('bulk-approve/',LeaveApprovalViewSet.as_view({'post':'bulk_approve'}),name = 'bulk-approve'),
    path('bulk-reject/',LeaveApprovalViewSet.as_view({'post':'bulk_reject'}),name='bulk-reject'),
]

# Admin/HR Leave Balance Management routes
leave_balance_routes = [
    path('fetch-all/', EmployeeLeaveBalanceViewSet.as_view({'get': 'fetch_all'}), name='leave-balance-fetch-all'),
    path('<int:pk>/fetch-balance/', EmployeeLeaveBalanceViewSet.as_view({'get': 'fetch_balance'}), name='leave-balance-fetch'),
    path('create/', EmployeeLeaveBalanceViewSet.as_view({'post': 'create_balance'}), name='leave-balance-create'),
    path('<int:pk>/update/', EmployeeLeaveBalanceViewSet.as_view({'put': 'update_balance'}), name='leave-balance-update'),
    path('<int:pk>/carry-forward/', EmployeeLeaveBalanceViewSet.as_view({'post': 'carry_forward'}), name='leave-balance-carry-forward'),
    path('bulk-carry-forward/', EmployeeLeaveBalanceViewSet.as_view({'post': 'bulk_carry_forward'}), name='leave-balance-bulk-carry-forward'),

    path('download-template/',EmployeeLeaveBalanceViewSet.as_view({'get':'download_leave_request_template'}),name='download-leave-request-template'),
    path('bulk-create/',EmployeeLeaveBalanceViewSet.as_view({'post':'bulk_create_leave_requests'}),name='bulk-create-leave-requests')
]

# Employee Leave Self-Service routes
#TODO: Remove legacy endpoints
employee_leave_routes = [
    path('my-requests/', EmployeeLeaveViewSet.as_view({'get': 'my_leave_requests'}), name='employee-leave-my-requests'),
    path('fetch-special-leave-eligiblity/',EmployeeLeaveViewSet.as_view({'get':'fetch_employee_special_leave_eligiblity'}),name='fetch-employee-special-leave-eligiblity'),
    path('fetch-earned-leave-eligiblity/',EmployeeLeaveViewSet.as_view({'get':'fetch_employee_earned_leave_eligiblity'}),name='fetch-employee-earned-leave-eligiblity'),
    path('<int:pk>/request/', EmployeeLeaveViewSet.as_view({'get': 'fetch_request'}), name='employee-leave-fetch-request'),
    path('create-request/', EmployeeLeaveViewSet.as_view({'post': 'create_request'}), name='employee-leave-create-request'),
    path('<int:pk>/update-request/', EmployeeLeaveViewSet.as_view({'put': 'update_request'}), name='employee-leave-update-request'),
    path('<int:pk>/cancel-request/', EmployeeLeaveViewSet.as_view({'post': 'cancel_request'}), name='employee-leave-cancel-request'),
    path('my-balance/', EmployeeLeaveViewSet.as_view({'get': 'my_leave_balance'}), name='employee-leave-my-balance'),
    path('available-types/', EmployeeLeaveViewSet.as_view({'get': 'available_leave_types'}), name='employee-leave-available-types'),
]

from .reports.urls import leave_section_report_routes

# Leave Report routes
leave_report_routes = [
    path('download-request-pdf/', EmployeeLeaveViewSet.as_view({'post': 'download_leave_request_pdf'}), name='download-leave-request-pdf'),
    path('employee-summary/', LeaveReportViewSet.as_view({'get': 'employee_leave_summary'}), name='leave-report-employee-summary'),
    path('department-summary/', LeaveReportViewSet.as_view({'get': 'department_leave_summary'}), name='leave-report-department-summary'),
    path('company-summary/', LeaveReportViewSet.as_view({'get': 'company_leave_summary'}), name='leave-report-company-summary'),
    path('download-bulk-leave-pdf/',EmployeeLeaveViewSet.as_view({'post':'download_leave_request_summary'}),name='download-bulk-leave-pdf')
]

from .view.employee_leave_request_viewset import EmployeeLeaveRequestViewset
from .view.leave_management_viewset import LeaveManagementViewset
from .view.leave_policy_viewset import LeavePolicyViewSet
from .view.signatory_layer_viewset import LeaveSignatoryLayerViewSet
from .view.leave_balance_viewset import EmployeeLeaveBalanceViewSet as EmployeeLeaveBalanceViewSetV2
from .view.leave_encashment_request_viewset import LeaveEncashmentRequestViewSet
from .view.leave_encashment_management_viewset import LeaveEncashmentManagementViewSet

router = DefaultRouter()
router.register('employee-leave-request', EmployeeLeaveRequestViewset, basename='employee-leave-request')
router.register('leave-management', LeaveManagementViewset, basename='leave-management')
router.register('leave-policies', LeavePolicyViewSet, basename='leave-policies')
router.register('leave-signatory-layers', LeaveSignatoryLayerViewSet, basename='leave-signatory-layers')
router.register('employee-leave-balances', EmployeeLeaveBalanceViewSetV2, basename='employee-leave-balances')
router.register('leave-encashment-requests', LeaveEncashmentRequestViewSet, basename='leave-encashment-requests')
router.register('leave-encashment-management', LeaveEncashmentManagementViewSet, basename='leave-encashment-management')



# Combine all routes under their respective paths
urlpatterns = [
    path('policies/', include(policy_routes)),
    path('signatory-layers/', include(signatory_routes)),
    path('hr/requests/', include(hr_leave_request_routes)),
    path('approvals/', include(leave_approval_routes)),
    path('balances/', include(leave_balance_routes)),
    path('employee/', include(employee_leave_routes)),
    # The older summary/download endpoints and the section-spec report hub share
    # one prefix; no path collides, and both keep working.
    path('reports/', include(leave_report_routes + leave_section_report_routes)),


    path('', include(router.urls)),
]