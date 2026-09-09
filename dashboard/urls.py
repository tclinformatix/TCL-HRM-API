from django.urls import include, path
from rest_framework.routers import DefaultRouter

from .approvals.views import ApprovalCenterViewSet
from .manifest.views import DashboardManifestViewSet, DashboardPreferenceViewSet
from .views.employee_dashboard_views import EmployeeDashboardViewSet
from .views.hr_analytics_views import HRAnalyticsViewSet
from .views.hr_dashboard_views import HRDashboardViewSet
from .views.payroll_views import PayrollAnalyticsViewSet
from .views.workspace_views import WorkspaceViewSet

app_name = 'dashboard'

router = DefaultRouter()
# Kept while the workspace is built out. These are the endpoints the two legacy
# dashboard pages call; they are replaced tab by tab and removed once the pages
# they serve are gone.
router.register(r'employee-dashboard', EmployeeDashboardViewSet, basename='employee')
router.register(r'hr-dashboard', HRDashboardViewSet, basename='hr-dashboard')

# Explicit paths rather than router actions: these are singletons, not
# collections, and `/api/dashboard/manifest/` reads better than the
# `/api/dashboard/<prefix>/manifest/` a router would produce.
workspace_routes = [
    path(
        'manifest/',
        DashboardManifestViewSet.as_view({'get': 'manifest'}),
        name='dashboard-manifest',
    ),
    path(
        'approvals/summary/',
        ApprovalCenterViewSet.as_view({'get': 'summary'}),
        name='dashboard-approvals-summary',
    ),
    path(
        'approvals/queue/',
        ApprovalCenterViewSet.as_view({'get': 'queue'}),
        name='dashboard-approvals-queue',
    ),
    # My Workspace. `me/` rather than `employee/<id>/` on purpose: there is no id
    # to supply, because the subject is always the authenticated user.
    path('me/summary/', WorkspaceViewSet.as_view({'get': 'summary'}),
         name='dashboard-me-summary'),
    path('me/calendar/', WorkspaceViewSet.as_view({'get': 'calendar'}),
         name='dashboard-me-calendar'),
    path('me/requests/', WorkspaceViewSet.as_view({'get': 'requests'}),
         name='dashboard-me-requests'),
    path('me/attendance/', WorkspaceViewSet.as_view({'get': 'attendance'}),
         name='dashboard-me-attendance'),
    path('me/leave/', WorkspaceViewSet.as_view({'get': 'leave'}),
         name='dashboard-me-leave'),
    path('me/pay-forecast/', WorkspaceViewSet.as_view({'get': 'pay_forecast'}),
         name='dashboard-me-pay-forecast'),
    path('me/payslips/', WorkspaceViewSet.as_view({'get': 'payslips'}),
         name='dashboard-me-payslips'),
    path('me/org-graph/', WorkspaceViewSet.as_view({'get': 'org_graph'}),
         name='dashboard-me-org-graph'),
    # HR Analytics.
    path('hr/workforce/summary/', HRAnalyticsViewSet.as_view({'get': 'workforce_summary'}),
         name='dashboard-hr-workforce-summary'),
    path('hr/workforce/breakdown/', HRAnalyticsViewSet.as_view({'get': 'workforce_breakdown'}),
         name='dashboard-hr-workforce-breakdown'),
    path('hr/workforce/series/', HRAnalyticsViewSet.as_view({'get': 'headcount_series'}),
         name='dashboard-hr-workforce-series'),
    path('hr/attendance/summary/', HRAnalyticsViewSet.as_view({'get': 'attendance_summary'}),
         name='dashboard-hr-attendance-summary'),
    path('hr/attendance/series/', HRAnalyticsViewSet.as_view({'get': 'attendance_series'}),
         name='dashboard-hr-attendance-series'),
    path('hr/attendance/breakdown/', HRAnalyticsViewSet.as_view({'get': 'attendance_breakdown'}),
         name='dashboard-hr-attendance-breakdown'),
    path('hr/leave/summary/', HRAnalyticsViewSet.as_view({'get': 'leave_summary'}),
         name='dashboard-hr-leave-summary'),
    path('hr/data-quality/', HRAnalyticsViewSet.as_view({'get': 'data_quality'}),
         name='dashboard-hr-data-quality'),
    path('hr/hierarchy/', HRAnalyticsViewSet.as_view({'get': 'hierarchy'}),
         name='dashboard-hr-hierarchy'),
    # Payroll.
    path('payroll/summary/', PayrollAnalyticsViewSet.as_view({'get': 'summary'}),
         name='dashboard-payroll-summary'),
    path('payroll/periods/', PayrollAnalyticsViewSet.as_view({'get': 'periods'}),
         name='dashboard-payroll-periods'),
    path('payroll/deductions/', PayrollAnalyticsViewSet.as_view({'get': 'deductions'}),
         name='dashboard-payroll-deductions'),
    path('payroll/exceptions/', PayrollAnalyticsViewSet.as_view({'get': 'exceptions'}),
         name='dashboard-payroll-exceptions'),
    path('payroll/forecast/', PayrollAnalyticsViewSet.as_view({'get': 'forecast'}),
         name='dashboard-payroll-forecast'),
    path('payroll/comparison/', PayrollAnalyticsViewSet.as_view({'get': 'comparison'}),
         name='dashboard-payroll-comparison'),
    path('payroll/disbursement/', PayrollAnalyticsViewSet.as_view({'get': 'disbursement'}),
         name='dashboard-payroll-disbursement'),
    path(
        'preferences/',
        DashboardPreferenceViewSet.as_view({
            'get': 'retrieve', 'put': 'update', 'patch': 'update',
        }),
        name='dashboard-preferences',
    ),
]

from .reports.urls import approval_report_routes

urlpatterns = [
    path('reports/', include(approval_report_routes)),
    path('', include(workspace_routes)),
    path('', include(router.urls)),
]
