"""The employee hub's catalogue and filter options."""

from hr_reports import WorkforceCatalogueViewSet
from manage_permissions.manage_permission_decorators import require_permission

from ..base import EMPLOYEE_REPORT_FEATURE
from .registry import catalogue


class EmployeeReportCatalogueViewSet(WorkforceCatalogueViewSet):
    catalogue_builder = staticmethod(catalogue)

    @require_permission([EMPLOYEE_REPORT_FEATURE], ['view'])
    def list_catalogue(self, request):
        return self._catalogue(request)

    @require_permission([EMPLOYEE_REPORT_FEATURE], ['view'])
    def utils(self, request):
        return self._utils(request)
