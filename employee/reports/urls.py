"""
Employee report routes.

A slug here must match the registry's, or the hub renders a card whose buttons
404 -- which is why a test asserts the two lists agree.
"""

from hr_reports.routes import module_routes

from .catalogue.views import EmployeeReportCatalogueViewSet
from .employee_master.views import EmployeeMasterReportViewSet
from .headcount_movement.views import HeadcountMovementReportViewSet
from .org_structure.views import OrgStructureReportViewSet
from .profile_completeness.views import ProfileCompletenessReportViewSet

REPORT_VIEWSETS = {
    'employee-master': EmployeeMasterReportViewSet,
    'headcount-movement': HeadcountMovementReportViewSet,
    'profile-completeness': ProfileCompletenessReportViewSet,
    'org-structure': OrgStructureReportViewSet,
}

employee_report_routes = module_routes(
    EmployeeReportCatalogueViewSet, 'employee-reports', REPORT_VIEWSETS,
)
