from rest_framework import viewsets, status
from rest_framework.decorators import action
from rest_framework.response import Response
from rest_framework.permissions import IsAuthenticated

from bulk_operations.constants import UploadFormat
from bulk_operations.viewsets import BulkJobActionsMixin
from ..bulk_upload.specs.company_department import department_bulk_spec
from ..utils.utils_company_department import CompanyDepartmentUtils
from manage_permissions.manage_permission_decorators import require_permission
from system_manager.utils.error_handler import flatten_error
from system_manager.utils.audit_history_utils import (
    get_instance_history,
    get_model_history,
)
from system_manager.utils.audit_history_utils import HistoryNotFound, scoped_instance_history


class CompanyDepartmentViewset_(BulkJobActionsMixin, viewsets.ViewSet):

    permission_classes = [IsAuthenticated]
    permission_name = "company-department"
    bulk_feature = "company-department"
    bulk_specs = (department_bulk_spec,)

    # ── Bulk Operations: Discovery ───────────────────────────────────────────

    @require_permission([permission_name], ['bulk-upload', 'bulk-upload-excel', 'bulk-upload-csv', 'bulk-upload-json', 'create', 'view'])
    @action(detail=False, methods=['get'], url_path='options')
    def bulk_options(self, request):
        return self._options(request)

    @require_permission([permission_name], ['bulk-upload', 'bulk-upload-excel', 'bulk-upload-csv', 'bulk-upload-json', 'create', 'view'])
    @action(detail=False, methods=['get'], url_path='bulk-options')
    def bulk_options_alias(self, request):
        return self._options(request)

    # ── Bulk Operations: Template Downloads ──────────────────────────────────

    @require_permission([permission_name], ['bulk-upload-excel', 'bulk-upload', 'create', 'view'])
    @action(detail=False, methods=['get'], url_path='template/excel')
    def template_excel(self, request):
        return self._template(request, UploadFormat.XLSX)

    @require_permission([permission_name], ['bulk-upload-csv', 'bulk-upload', 'create', 'view'])
    @action(detail=False, methods=['get'], url_path='template/csv')
    def template_csv(self, request):
        return self._template(request, UploadFormat.CSV)

    @require_permission([permission_name], ['bulk-upload-json', 'bulk-upload', 'create', 'view'])
    @action(detail=False, methods=['get'], url_path='template/json')
    def template_json(self, request):
        return self._template(request, UploadFormat.JSON)

    # ── Bulk Operations: Uploads ─────────────────────────────────────────────

    @require_permission([permission_name], ['bulk-upload-excel', 'bulk-upload', 'create'])
    @action(detail=False, methods=['post'], url_path='upload/excel')
    def upload_excel(self, request):
        return self._upload(request, UploadFormat.XLSX)

    @require_permission([permission_name], ['bulk-upload-csv', 'bulk-upload', 'create'])
    @action(detail=False, methods=['post'], url_path='upload/csv')
    def upload_csv(self, request):
        return self._upload(request, UploadFormat.CSV)

    @require_permission([permission_name], ['bulk-upload-json', 'bulk-upload', 'create'])
    @action(detail=False, methods=['post'], url_path='upload/json')
    def upload_json(self, request):
        return self._upload(request, UploadFormat.JSON)

    # ── Bulk Operations: Progress, Results & Control ────────────────────────

    @require_permission([permission_name], ['bulk-upload', 'bulk-upload-excel', 'bulk-upload-csv', 'bulk-upload-json', 'create', 'view'])
    @action(detail=True, methods=['get'], url_path='status')
    def job_status(self, request, pk=None):
        return self._status(request, pk)

    @require_permission([permission_name], ['bulk-upload', 'bulk-upload-excel', 'bulk-upload-csv', 'bulk-upload-json', 'create', 'view'])
    @action(detail=True, methods=['get'], url_path='job-status')
    def job_status_alias(self, request, pk=None):
        return self._status(request, pk)

    @require_permission([permission_name], ['bulk-upload', 'bulk-upload-excel', 'bulk-upload-csv', 'bulk-upload-json', 'create', 'view'])
    @action(detail=True, methods=['get'], url_path='rows')
    def job_rows(self, request, pk=None):
        return self._rows(request, pk)

    @require_permission([permission_name], ['bulk-upload', 'bulk-upload-excel', 'bulk-upload-csv', 'bulk-upload-json', 'create', 'view'])
    @action(detail=True, methods=['get'], url_path='job-rows')
    def job_rows_alias(self, request, pk=None):
        return self._rows(request, pk)

    @require_permission([permission_name], ['bulk-upload', 'bulk-upload-excel', 'bulk-upload-csv', 'bulk-upload-json', 'create', 'view'])
    @action(detail=True, methods=['get'], url_path='error-report')
    def job_error_report(self, request, pk=None):
        return self._error_report(request, pk)

    @require_permission([permission_name], ['bulk-upload', 'bulk-upload-excel', 'bulk-upload-csv', 'bulk-upload-json', 'create', 'view'])
    @action(detail=True, methods=['get'], url_path='job-error-report')
    def job_error_report_alias(self, request, pk=None):
        return self._error_report(request, pk)

    @require_permission([permission_name], ['bulk-upload', 'bulk-upload-excel', 'bulk-upload-csv', 'bulk-upload-json', 'create', 'view'])
    @action(detail=False, methods=['get'], url_path='history')
    def bulk_history(self, request):
        return self._history(request)

    @require_permission([permission_name], ['bulk-upload', 'bulk-upload-excel', 'bulk-upload-csv', 'bulk-upload-json', 'create', 'view'])
    @action(detail=False, methods=['get'], url_path='job-history')
    def job_history(self, request):
        return self._history(request)

    @require_permission([permission_name], ['bulk-upload', 'bulk-upload-excel', 'bulk-upload-csv', 'bulk-upload-json', 'create'])
    @action(detail=True, methods=['post'], url_path='commit')
    def job_commit(self, request, pk=None):
        return self._commit(request, pk)

    @require_permission([permission_name], ['bulk-upload', 'bulk-upload-excel', 'bulk-upload-csv', 'bulk-upload-json', 'create'])
    @action(detail=True, methods=['post'], url_path='job-commit')
    def job_commit_alias(self, request, pk=None):
        return self._commit(request, pk)

    @require_permission([permission_name], ['bulk-upload', 'bulk-upload-excel', 'bulk-upload-csv', 'bulk-upload-json', 'create'])
    @action(detail=True, methods=['post'], url_path='cancel')
    def job_cancel(self, request, pk=None):
        return self._cancel(request, pk)

    @require_permission([permission_name], ['bulk-upload', 'bulk-upload-excel', 'bulk-upload-csv', 'bulk-upload-json', 'create'])
    @action(detail=True, methods=['post'], url_path='job-cancel')
    def job_cancel_alias(self, request, pk=None):
        return self._cancel(request, pk)

    @property
    def company_department_utils(self):
        return CompanyDepartmentUtils(self.request)

    @require_permission([permission_name], ['view'])
    @action(detail=False, methods=["GET"], url_path="utils")
    def utils(self, request):
        try:
            return Response(self.company_department_utils.company_department_utils(), status=status.HTTP_200_OK)
        except Exception as e:
            return Response(
                {"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST
            )

    @require_permission([permission_name], ['view'])
    @action(detail=False, methods=["GET"], url_path="fetch-all")
    def fetch_company_departments(self, request):
        try:
            return Response(self.company_department_utils.fetch_all_company_departments(), status=status.HTTP_200_OK)
        except Exception as e:
            return Response(
                {"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST
            )

    @require_permission([permission_name], ['view'])
    @action(detail=True, methods=["GET"], url_path="details")
    def company_department_details(self, request, pk=None):
        try:
            return Response(self.company_department_utils.details(pk), status=status.HTTP_200_OK)
        except Exception as e:
            return Response(
                {"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST
            )

    @require_permission([permission_name], ['create'])
    @action(detail=False, methods=["POST"], url_path="create")
    def create_company_department(self, request):
        try:
            return Response(self.company_department_utils.create_company_department(), status=status.HTTP_200_OK)
        except Exception as e:
            return Response(
                {"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST
            )

    @require_permission([permission_name], ['update'])
    @action(detail=True, methods=["PATCH"], url_path="update")
    def update_company_department(self, request, pk=None):
        try:
            return Response(self.company_department_utils.update_company_department(pk), status=status.HTTP_200_OK)
        except Exception as e:
            return Response(
                {"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST
            )

    @require_permission([permission_name], ['delete'])
    @action(detail=True, methods=["DELETE"], url_path="delete")
    def delete_company_department(self, request, pk=None):
        try:
            return Response(self.company_department_utils.delete_company_department(pk), status=status.HTTP_200_OK)
        except Exception as e:
            return Response(
                {"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST
            )

    @require_permission([permission_name], ['create'])
    @action(detail=False, methods=["POST"], url_path="bulk-create")
    def bulk_create_departments(self, request):
        try:
            return Response(self.company_department_utils.bulk_create_departments(), status=status.HTTP_201_CREATED)
        except Exception as e:
            return Response(
                {"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST
            )

    @require_permission([permission_name], ['assign'])
    @action(detail=False, methods=["POST"], url_path="assign-employee")
    def assign_employee(self, request):
        try:
            return Response(self.company_department_utils.assign_employee_to_department(), status=status.HTTP_200_OK)
        except Exception as e:
            return Response(
                {"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST
            )

    @require_permission([permission_name], ['assign'])
    @action(detail=False, methods=["POST"], url_path="bulk-assign")
    def bulk_assign_employees(self, request):
        try:
            return Response(self.company_department_utils.bulk_assign_employees(), status=status.HTTP_200_OK)
        except Exception as e:
            return Response(
                {"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST
            )

    @require_permission([permission_name], ['assign'])
    @action(detail=False, methods=["POST"], url_path="remove-employees")
    def remove_employees(self, request):
        try:
            return Response(self.company_department_utils.remove_employees_from_department(), status=status.HTTP_200_OK)
        except Exception as e:
            return Response(
                {"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST
            )

    @require_permission([permission_name], ['audit-view'])
    @action(detail=True, methods=["get"], url_path="history")
    def get_history(self, request, pk=None):
        try:
            history = scoped_instance_history(
                request, 'business_company.CompanyDepartment', company='company', location='location',
                model_name="CompanyDepartment",
                record_id=pk,
                label="Company Department",
            )
            return Response(history, status=status.HTTP_200_OK)
        except HistoryNotFound as e:
            return Response({"error": str(e)}, status=status.HTTP_404_NOT_FOUND)
        except Exception as e:
            return Response(
                {"error": f"{flatten_error(e)}"},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR,
            )

    @require_permission([permission_name], ['audit-view-model'])
    @action(detail=False, methods=["get"], url_path="model-history")
    def get_model_history(self, request):
        try:
            from ..models import CompanyDepartment
            history = get_model_history(CompanyDepartment, request)
            return Response(history, status=status.HTTP_200_OK)
        except Exception as e:
            return Response(
                {
                    "error": f"Error fetching company department model history: {flatten_error(e)}"
                },
                status=status.HTTP_400_BAD_REQUEST,
            )
