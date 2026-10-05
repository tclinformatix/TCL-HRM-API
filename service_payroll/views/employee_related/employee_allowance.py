from rest_framework import viewsets, status
from rest_framework.decorators import action
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from manage_permissions.manage_permission_decorators import require_permission
from system_manager.utils.error_handler import flatten_error
from bulk_operations.constants import UploadFormat
from bulk_operations.viewsets import BulkJobActionsMixin
from service_payroll.bulk_upload.specs.employee_allowance import SCOPE_USERNAME_CACHE_KEY, employee_allowance_bulk_spec
from system_manager.utils.audit_history_utils import (
    get_instance_history,
    get_model_history,
)
from system_manager.utils.audit_history_utils import HistoryNotFound, scoped_instance_history
from service_payroll.utils.utils_employee_benefits_and_deductions.utils_employee_benefits import EmployeeBenefitsUtils


class EmployeeAllowanceViewSet(BulkJobActionsMixin, viewsets.ViewSet):
    """
    ViewSet for managing employee allowances.
    """
    permission_classes = [IsAuthenticated]
    permission_name = "employee-allowances"
    bulk_feature = "employee-allowances"
    bulk_specs = (employee_allowance_bulk_spec,)

    @property
    def _employee_benefits_utils(self):
        return EmployeeBenefitsUtils(self.request)

    @require_permission([permission_name],['view'])
    @action(detail=False, methods=["GET"], url_path="utils")
    def employee_allowance_utils(self, request):
        try:
            return Response(
                self._employee_benefits_utils.utils(),
                status=status.HTTP_200_OK,
            )
        except Exception as e:
            return Response(
                {"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST
            )

    @require_permission([permission_name],['view'])
    @action(detail=False, methods=["GET"], url_path="fetch")
    def fetch_all(self, request):
        try:
            return Response(
                self._employee_benefits_utils.fetch_all(),
                status=status.HTTP_200_OK,
            )
        except Exception as e:
            return Response(
                {"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST
            )

    @require_permission([permission_name],['view'])
    @action(detail=True, methods=["GET"], url_path="details")
    def fetch_details(self, request, pk=None):
        try:
            return Response(
                self._employee_benefits_utils.details(pk),
                status=status.HTTP_200_OK,
            )
        except Exception as e:
            return Response(
                {"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST
            )

    @require_permission([permission_name],['create'])
    @action(detail=False, methods=["POST"], url_path="create")
    def create_allowance(self, request):
        try:
            return Response(
                self._employee_benefits_utils.create(),
                status=status.HTTP_201_CREATED,
            )
        except Exception as e:
            return Response(
                {"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST
            )

    @require_permission([permission_name],['update'])
    @action(detail=True, methods=["PATCH"], url_path="update")
    def update_allowance(self, request, pk=None):
        try:
            return Response(
                self._employee_benefits_utils.update(pk),
                status=status.HTTP_200_OK,
            )
        except Exception as e:
            return Response(
                {"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST
            )

    @require_permission([permission_name],['delete'])
    @action(detail=True, methods=["DELETE"], url_path="delete")
    def delete_allowance(self, request, pk=None):
        try:
            return Response(
                self._employee_benefits_utils.delete(pk),
                status=status.HTTP_200_OK,
            )
        except Exception as e:
            return Response(
                {"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST
            )

    @require_permission([permission_name],['create'])
    @action(detail=False, methods=["POST"], url_path="bulk-create")
    def bulk_create_allowances(self, request):
        try:
            return Response(
                self._employee_benefits_utils.bulk_create(),
                status=status.HTTP_201_CREATED,
            )
        except Exception as e:
            return Response(
                {"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST
            )

    # ── Bulk upload (bulk_operations engine) ─────────────────────────────────

    def _context(self, company, params=None):
        # Template references are scoped to the requester's locations; a job
        # body reads the same username from the job instead.
        ctx = super()._context(company, params)
        ctx.cache[SCOPE_USERNAME_CACHE_KEY] = str(getattr(self.request.user, 'username', '') or '')
        return ctx

    @require_permission([permission_name], ['bulk_upload', 'bulk-upload-excel', 'bulk-upload-csv', 'bulk-upload-json'])
    @action(detail=False, methods=['GET'], url_path='bulk/options')
    def bulk_options(self, request):
        return self._options(request)

    @require_permission([permission_name], ['bulk_upload', 'bulk-upload-excel'])
    @action(detail=False, methods=['GET'], url_path='bulk/template/excel')
    def bulk_template_excel(self, request):
        return self._template(request, UploadFormat.XLSX)

    @require_permission([permission_name], ['bulk_upload', 'bulk-upload-csv'])
    @action(detail=False, methods=['GET'], url_path='bulk/template/csv')
    def bulk_template_csv(self, request):
        return self._template(request, UploadFormat.CSV)

    @require_permission([permission_name], ['bulk_upload', 'bulk-upload-json'])
    @action(detail=False, methods=['GET'], url_path='bulk/template/json')
    def bulk_template_json(self, request):
        return self._template(request, UploadFormat.JSON)

    @require_permission([permission_name], ['bulk_upload', 'bulk-upload-excel'])
    @action(detail=False, methods=['POST'], url_path='bulk/upload/excel')
    def bulk_upload_excel(self, request):
        return self._upload(request, UploadFormat.XLSX)

    @require_permission([permission_name], ['bulk_upload', 'bulk-upload-csv'])
    @action(detail=False, methods=['POST'], url_path='bulk/upload/csv')
    def bulk_upload_csv(self, request):
        return self._upload(request, UploadFormat.CSV)

    @require_permission([permission_name], ['bulk_upload', 'bulk-upload-json'])
    @action(detail=False, methods=['POST'], url_path='bulk/upload/json')
    def bulk_upload_json(self, request):
        return self._upload(request, UploadFormat.JSON)

    @require_permission([permission_name], ['bulk_upload', 'bulk-upload-excel', 'bulk-upload-csv', 'bulk-upload-json'])
    @action(detail=True, methods=['GET'], url_path='bulk/status')
    def bulk_job_status(self, request, pk=None):
        return self._status(request, pk)

    @require_permission([permission_name], ['bulk_upload', 'bulk-upload-excel', 'bulk-upload-csv', 'bulk-upload-json'])
    @action(detail=True, methods=['GET'], url_path='bulk/rows')
    def bulk_job_rows(self, request, pk=None):
        return self._rows(request, pk)

    @require_permission([permission_name], ['bulk_upload', 'bulk-upload-excel', 'bulk-upload-csv', 'bulk-upload-json'])
    @action(detail=True, methods=['GET'], url_path='bulk/error-report')
    def bulk_job_error_report(self, request, pk=None):
        return self._error_report(request, pk)

    @require_permission([permission_name], ['bulk_upload', 'bulk-upload-excel', 'bulk-upload-csv', 'bulk-upload-json'])
    @action(detail=False, methods=['GET'], url_path='bulk/history')
    def bulk_history(self, request):
        return self._history(request)

    @require_permission([permission_name], ['bulk_upload', 'bulk-upload-excel', 'bulk-upload-csv', 'bulk-upload-json'])
    @action(detail=True, methods=['POST'], url_path='bulk/commit')
    def bulk_job_commit(self, request, pk=None):
        return self._commit(request, pk)

    @require_permission([permission_name], ['bulk_upload', 'bulk-upload-excel', 'bulk-upload-csv', 'bulk-upload-json'])
    @action(detail=True, methods=['POST'], url_path='bulk/cancel')
    def bulk_job_cancel(self, request, pk=None):
        return self._cancel(request, pk)

    @require_permission([permission_name],['audit-view'])
    @action(detail=True, methods=["get"], url_path="history")
    def get_history(self, request, pk=None):
        try:
            history = scoped_instance_history(
                request, 'service_payroll.EmployeeAllowance', company='employee__employee_company', location='employee__employee_working_location',
                model_name="EmployeeAllowance",
                record_id=pk,
                label="Employee Allowance",
            )
            return Response(history, status=status.HTTP_200_OK)
        except HistoryNotFound as e:
            return Response({"error": str(e)}, status=status.HTTP_404_NOT_FOUND)
        except Exception as e:
            return Response(
                {"error": f"{flatten_error(e)}"},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR,
            )

    @require_permission([permission_name],['audit-view-model'])
    @action(detail=False, methods=["get"], url_path="model-history")
    def get_model_history(self, request):
        try:
            from service_payroll.models import EmployeeAllowance

            history = get_model_history(EmployeeAllowance, request)
            return Response(history, status=status.HTTP_200_OK)
        except Exception as e:
            return Response(
                {
                    "error": f"Error fetching employee allowance model history: {flatten_error(e)}"
                },
                status=status.HTTP_400_BAD_REQUEST,
            )
