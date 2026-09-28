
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
    EmployeeEncashmentViewset,
    EncashmentSignatoryLayerViewset,
    EmployeeEncashmentApprovalViewset,
    HREncashmentViewset
)

from .reports.urls import leave_section_report_routes
encashment_routes = [
    path('my-earned-leave-balance/',EmployeeEncashmentViewset.as_view({'get': 'my_earned_leave_balance'}), name='my-earned-leave-balance'),
    path('my-encashments/',EmployeeEncashmentViewset.as_view({'get': 'my_encashment_requests'}), name='my-encashment-requests'),
    path('create-request/',EmployeeEncashmentViewset.as_view({'post':'create_encashment_request'}),name='create_encashment_request'),
    path('<int:pk>/update-request/',EmployeeEncashmentViewset.as_view({'put':'update_encashment_request'}),name='update_encashment_request'),
    path('<int:pk>/cancel-request/',EmployeeEncashmentViewset.as_view({'put':'cancel_encashment_request'}),name='cancel_encashment_request'),
]

encashment_approve_routes = [
    path('fetch-signatory-requests/',EmployeeEncashmentApprovalViewset.as_view({'get':'fetch_signatory_requests'}),name='fetch-signatory-requests'),
    path('fetch-can-override/',EmployeeEncashmentApprovalViewset.as_view({'get':'fetch_can_override'}),name='fetch-can-override'),
    path('<int:pk>/can-approve-or-reject/',EmployeeEncashmentApprovalViewset.as_view({'get':'can_approve_or_reject'}),name='can_approve_or_reject'),
    path('<int:pk>/approve/',EmployeeEncashmentApprovalViewset.as_view({'post':'approve'}),name='approve'),
    path('<int:pk>/reject/',EmployeeEncashmentApprovalViewset.as_view({'post':'reject'}),name='reject'),
    path('<int:pk>/override/',EmployeeEncashmentApprovalViewset.as_view({'post':'override'}),name='reject'),

]

encashment_signatory_routes=[
    path('create-encashment-signatory/',EncashmentSignatoryLayerViewset.as_view({'post':'create_encashment_signatory_layer'})),
    path('<int:pk>/update-encashment-signatory/',EncashmentSignatoryLayerViewset.as_view({'patch':'update_encashment_signatory_layer'})),
    path('<int:pk>/delete-encashment-signatory/',EncashmentSignatoryLayerViewset.as_view({'delete':'delete_encashment_signatory_layer'})),
    path('<int:pk>/get-individual-signatory/',EncashmentSignatoryLayerViewset.as_view({'get':'get_individual_signatory_layer'})),
    path('get-all/',EncashmentSignatoryLayerViewset.as_view({'get':'get_all_signatory_layers'})),
]

encashment_hr_routes = [
    path('fetch-employees/',HREncashmentViewset.as_view({'get':'fetch_employees'})),
    path('fetch/',HREncashmentViewset.as_view({'get':'fetch_encashment_requests'})),
    path('create/',HREncashmentViewset.as_view({'post':'create_encashment'})),
    path('<int:pk>/update/',HREncashmentViewset.as_view({'put':'update_encashment'})),
    path('<int:pk>/delete/',HREncashmentViewset.as_view({'delete':'delete_encashment'}))
]

from .view.employee_leave_request_viewset import EmployeeLeaveRequestViewset
from .view.leave_management_viewset import LeaveManagementViewset
from .view.leave_policy_viewset import LeavePolicyViewSet
from .view.signatory_layer_viewset import LeaveSignatoryLayerViewSet
from .view.leave_balance_viewset import EmployeeLeaveBalanceViewSet as EmployeeLeaveBalanceViewSetV2

router = DefaultRouter()
router.register('employee-leave-request', EmployeeLeaveRequestViewset, basename='employee-leave-request')
router.register('leave-management', LeaveManagementViewset, basename='leave-management')
router.register('leave-policies', LeavePolicyViewSet, basename='leave-policies')
router.register('leave-signatory-layers', LeaveSignatoryLayerViewSet, basename='leave-signatory-layers')
router.register('employee-leave-balances', EmployeeLeaveBalanceViewSetV2, basename='employee-leave-balances')



# Combine all routes under their respective paths
urlpatterns = [
    path('encashment/',include(encashment_routes)),
    path('encashment/hr/',include(encashment_hr_routes)),
    path('encashment-signatory/',include(encashment_signatory_routes)),
    path('encashment-approve/',include(encashment_approve_routes)),


    path('', include(router.urls)),
]