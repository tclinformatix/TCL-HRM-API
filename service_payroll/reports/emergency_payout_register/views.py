from rest_framework import status, viewsets
from rest_framework.response import Response

from manage_permissions.manage_permission_decorators import (
    check_user_permission, require_permission,
)
from report_engine.views import SectionReportViewSetMixin

from ..base.views import ADVANCE_REPORT_FEATURE
from .utils import EmergencyPayoutRegisterReport

EMERGENCY_FEATURE = 'emergency-advance-payout'
#: Served from the advance report hub *and* the Emergency Advance & Early Payouts page, so
#: either module's permission opens it.
FEATURES = [ADVANCE_REPORT_FEATURE, EMERGENCY_FEATURE]


def _may_export(user):
    """The report hub's ``export``, or - for the emergency page, whose module has no export
    action - simply being allowed to view emergency records."""
    if user.is_superuser:
        return True
    profile = getattr(user, 'employee_profile', None)
    company_id = getattr(getattr(profile, 'employee_company', None), 'id', None)
    return (check_user_permission(user, ADVANCE_REPORT_FEATURE, 'export', company_id)
            or check_user_permission(user, EMERGENCY_FEATURE, 'view', company_id))


class EmergencyPayoutRegisterReportViewSet(SectionReportViewSetMixin, viewsets.ViewSet):
    report_class = EmergencyPayoutRegisterReport

    @require_permission(FEATURES, ['view'])
    def preview(self, request):
        return self.do_preview(request)

    @require_permission(FEATURES, ['view'])
    def export_pdf(self, request):
        if not _may_export(request.user):
            return Response({'error': 'Permission denied'}, status=status.HTTP_403_FORBIDDEN)
        return self.do_export_pdf(request)

    @require_permission(FEATURES, ['view'])
    def export_excel(self, request):
        if not _may_export(request.user):
            return Response({'error': 'Permission denied'}, status=status.HTTP_403_FORBIDDEN)
        return self.do_export_excel(request)
