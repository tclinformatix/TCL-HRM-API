"""The attendance hub's catalogue and filter options."""

from hr_reports import WorkforceCatalogueViewSet
from manage_permissions.manage_permission_decorators import require_permission

from ..base import ATTENDANCE_REPORT_FEATURE
from .registry import FILTER_DEFINITIONS, catalogue
from .registry import REPORTS
from ..attendance_exception.utils import KINDS

#: Offered thresholds. A grace period is already applied when the record is
#: computed, so 1 minute means "anything the system called late".
LATE_THRESHOLDS = (1, 5, 15, 30, 60)


class AttendanceReportCatalogueViewSet(WorkforceCatalogueViewSet):
    catalogue_builder = staticmethod(catalogue)

    def module_options(self, request, company_id):
        return {
            'exception_types': [{'id': kind, 'name': kind} for kind in KINDS],
            'late_thresholds': [{'id': str(n), 'name': f'{n} minute(s) or more'}
                                for n in LATE_THRESHOLDS],
        }

    @require_permission([ATTENDANCE_REPORT_FEATURE], ['view'])
    def list_catalogue(self, request):
        return self._catalogue(request)

    @require_permission([ATTENDANCE_REPORT_FEATURE], ['view'])
    def utils(self, request):
        return self._utils(request)
