from rest_framework import viewsets, status
from rest_framework.decorators import action
from rest_framework.response import Response
from rest_framework.permissions import IsAuthenticated
from manage_permissions.manage_permission_decorators import require_permission
from system_manager.utils.error_handler import flatten_error
from ..utils.utils_salary_appraisal_report import SalaryAppraisalReportUtils


class SalaryAppraisalReportViewSet(viewsets.ViewSet):

    permission_classes = [IsAuthenticated]
    permission_name = "hr-salary-appraisal"

    @property
    def _utils(self):
        return SalaryAppraisalReportUtils(self.request)

    @require_permission([permission_name],['export'])
    @action(detail=False, methods=["GET"], url_path="export-pdf")
    def export_pdf(self, request):
        try:
            return self._utils.export_pdf()
        except Exception as e:
            return Response(
                {"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST
            )

    @require_permission([permission_name],['excel_export'])
    @action(detail=False, methods=["GET"], url_path="export-excel")
    def export_excel(self, request):
        try:
            return self._utils.export_excel()
        except Exception as e:
            return Response(
                {"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST
            )
