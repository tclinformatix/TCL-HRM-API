"""The approval hub's catalogue and filter options."""

from dashboard.approvals import descriptors  # noqa: F401 - importing registers them
from dashboard.approvals.registry import all_workflows
from hr_reports import WorkforceCatalogueViewSet
from manage_permissions.manage_permission_decorators import require_permission

from ..base import APPROVAL_REPORT_FEATURE
from .registry import catalogue


class ApprovalReportCatalogueViewSet(WorkforceCatalogueViewSet):
    catalogue_builder = staticmethod(catalogue)

    def module_options(self, request, company_id):
        return {
            'workflows': [{'id': workflow.key,
                           'name': f'{workflow.label} ({workflow.module})'}
                          for workflow in all_workflows()],
        }

    @require_permission([APPROVAL_REPORT_FEATURE], ['view'])
    def list_catalogue(self, request):
        return self._catalogue(request)

    @require_permission([APPROVAL_REPORT_FEATURE], ['view'])
    def utils(self, request):
        return self._utils(request)
