"""The leave hub's catalogue and filter options."""

from hr_reports import WorkforceCatalogueViewSet
from manage_permissions.manage_permission_decorators import require_permission
from service_leave_management.models import CompanyLeavePolicy, LeaveRequest

from ..base import LEAVE_REPORT_FEATURE
from .registry import catalogue


class LeaveReportCatalogueViewSet(WorkforceCatalogueViewSet):
    catalogue_builder = staticmethod(catalogue)

    def module_options(self, request, company_id):
        return {
            'leave_policies': [
                {'id': policy.id, 'name': policy.leave_type}
                for policy in CompanyLeavePolicy.objects
                .filter(company_id=company_id, is_active=True).order_by('leave_type')
            ],
            'leave_statuses': [{'id': value, 'name': label}
                               for value, label in LeaveRequest.STATUS_CHOICES],
        }

    @require_permission([LEAVE_REPORT_FEATURE], ['view'])
    def list_catalogue(self, request):
        return self._catalogue(request)

    @require_permission([LEAVE_REPORT_FEATURE], ['view'])
    def utils(self, request):
        return self._utils(request)
