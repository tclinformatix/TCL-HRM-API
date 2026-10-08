
from django.urls import path, include
from rest_framework.routers import DefaultRouter
from .reports.urls import leave_section_report_routes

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
    path('reports/', include(leave_section_report_routes)),


    path('', include(router.urls)),
]