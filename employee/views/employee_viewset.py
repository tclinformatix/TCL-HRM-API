from django.http import HttpResponse
from rest_framework import viewsets, status
from rest_framework.decorators import action
from rest_framework.response import Response
from rest_framework.permissions import IsAuthenticated
from ..utils.utils_employee.employee_utils import EmployeeUtils
from ..utils.utils_employee_onboarding.submission import OnboardingSubmission
from manage_permissions.manage_permission_decorators import require_permission
from system_manager.utils.error_handler import flatten_error
from system_manager.utils.audit_history_utils import (
    get_instance_history,
    get_model_history,
)
from system_manager.utils.audit_history_utils import HistoryNotFound, scoped_instance_history

# Every create, update and delete below files an onboarding request instead of writing the
# employee: the change is applied when the "Employee Onboarding" signatories approve it.
# Deleting a whole employee is the one exception.


class EmployeeBasicInformationViewSet_(viewsets.ViewSet):

    permission_classes = [IsAuthenticated]
    permission_name = "employee"

    @property
    def employee_utils(self):
        return EmployeeUtils(self.request)

    @require_permission([permission_name],['view'])
    @action(detail=False, methods=["get"], url_path="employee-basic-utils")
    def employee_basic_utils(self, request):
        try:
            return Response(
                self.employee_utils.employee_basic_info_utils(),
                status=status.HTTP_200_OK,
            )
        except Exception as e:
            return Response(
                {"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST
            )

    @require_permission([permission_name],['view'])
    @action(detail=False, methods=["get"], url_path="fetch-employees")
    def fetch_all_employees(self, request):
        try:
            return Response(self.employee_utils.fetch_all(), status=status.HTTP_200_OK)
        except Exception as e:
            return Response(
                {"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST
            )

    @require_permission([permission_name],['export','excel_export'])
    @action(detail=False, methods=["get"], url_path="export-report")
    def export(self, request):
        try:
            return self.employee_utils.export_report()
        except Exception as e:
            return Response(
                {"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST
            )


    @require_permission(['add-employee', permission_name],['create'])
    @action(detail=False, methods=["get"], url_path="auto-generate-id")
    def fetch_next_employee_id(self, request):
        try:
            return Response(
                self.employee_utils.auto_generate_id(), status=status.HTTP_200_OK
            )
        except Exception as e:
            return Response(
                {"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST
            )

    @require_permission([permission_name],['view'])
    @action(detail=True, methods=["get"], url_path="detail")
    def employee_basic_information_details(self, request, pk=None):
        try:
            return Response(self.employee_utils.details(pk), status=status.HTTP_200_OK)
        except Exception as e:
            return Response(
                {"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST
            )

    @require_permission(['add-employee'],['create'])
    @action(detail=False, methods=["post"], url_path="create-employee")
    def create_employee(self, request):
        try:
            return Response(
                OnboardingSubmission(request).create_employee(),
                status=status.HTTP_200_OK,
            )
        except Exception as e:
            return Response(
                {"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST
            )

    @require_permission(['add-employee'],['create'])
    @action(detail=False, methods=["post"], url_path="create-basic-information")
    def create_employee_basic_information(self, request):
        try:
            return Response(
                OnboardingSubmission(request).create_basic_information(),
                status=status.HTTP_200_OK,
            )
        except Exception as e:
            return Response(
                {"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST
            )

    @require_permission([permission_name],['update'])
    @action(detail=True, methods=["patch"], url_path="update")
    def update_employee_basic_information(self, request, pk=None):
        try:
            return Response(
                OnboardingSubmission(request).change('basic_information', 'update', pk),
                status=status.HTTP_200_OK,
            )
        except Exception as e:
            return Response(
                {"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST
            )

    @require_permission([permission_name],['delete'])
    @action(detail=True, methods=["delete"], url_path="delete")
    def delete_employee_basic_information(self, request, pk=None):
        try:
            return Response(
                self.employee_utils.delete_employee_basic_information(pk),
                status=status.HTTP_200_OK,
            )
        except Exception as e:
            return Response(
                {"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST
            )

    @require_permission([permission_name],['view'])
    @action(detail=True, methods=["get"], url_path="status-change-history")
    def employee_status_change_history(self, request, pk=None):
        """Paginated employment status change history for one employee."""
        try:
            return Response(
                self.employee_utils.employee_status_change_history(pk),
                status=status.HTTP_200_OK,
            )
        except Exception as e:
            return Response(
                {"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST
            )

    @require_permission([permission_name],['audit-view'])
    @action(detail=True, methods=["get"], url_path="history")
    def get_history(self, request, pk=None):
        try:
            history = scoped_instance_history(
                request, 'employee.EmployeeBasicInformation', company='employee_company', location='employee_working_location',
                model_name="EmployeeBasicInformation",
                record_id=pk,
                label="Employee Basic Information",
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
            from employee.models import EmployeeBasicInformation

            history = get_model_history(EmployeeBasicInformation, request)
            return Response(history, status=status.HTTP_200_OK)
        except Exception as e:
            return Response(
                {
                    "error": f"Error fetching employee basic information model history: {flatten_error(e)}"
                },
                status=status.HTTP_400_BAD_REQUEST,
            )

    # ------------------------------------------------------------------
    # Payroll / attendance export endpoints (reused inner logic)
    # ------------------------------------------------------------------

    def _tuple_response(self, result):
        """Normalise a ``(payload, status)`` result into an HTTP response.

        ``payload`` is returned as-is when it is already an ``HttpResponse``
        (file / zip download), otherwise wrapped in a DRF ``Response``.
        """
        if isinstance(result, HttpResponse):
            return result
        payload, status_code = result
        if isinstance(payload, HttpResponse):
            return payload
        return Response(payload, status=status_code)

    @require_permission([permission_name],['export','excel_export'])
    @action(detail=False, methods=["get"], url_path="export-payroll-doc")
    def export_payroll_doc(self, request):
        try:
            result = self.employee_utils.export_payroll_doc()
            if isinstance(result, HttpResponse):
                return result
            if isinstance(result, tuple):
                return self._tuple_response(result)
            return result
        except Exception as e:
            return Response({"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST)

    @require_permission([permission_name],['view'])
    @action(detail=False, methods=["get"], url_path="employee-daily-report")
    def employee_daily_report(self, request):
        try:
            return self.employee_utils.employee_daily_report()
        except Exception as e:
            return Response({"detail": str(e)}, status=status.HTTP_400_BAD_REQUEST)

    @require_permission([permission_name],['view'])
    @action(detail=False, methods=["get"], url_path="employee-weekly-report")
    def employee_weekly_report(self, request):
        try:
            return self.employee_utils.employee_weekly_report()
        except Exception as e:
            return Response({"detail": str(e)}, status=status.HTTP_400_BAD_REQUEST)

    @require_permission([permission_name],['view'])
    @action(detail=False, methods=["get"], url_path="employee-monthly-report")
    def employee_monthly_report(self, request):
        try:
            return self.employee_utils.employee_monthly_report()
        except Exception as e:
            return Response({"detail": str(e)}, status=status.HTTP_400_BAD_REQUEST)

    @require_permission([permission_name],['export'])
    @action(detail=False, methods=["get"], url_path="employee-daily-pdf")
    def employee_daily_pdf(self, request):
        try:
            return self._tuple_response(self.employee_utils.employee_daily_pdf())
        except Exception as e:
            return Response({"detail": str(e)}, status=status.HTTP_400_BAD_REQUEST)

    @require_permission([permission_name],['excel_export'])
    @action(detail=False, methods=["get"], url_path="employee-daily-excel")
    def employee_daily_excel(self, request):
        try:
            return self._tuple_response(self.employee_utils.employee_daily_excel())
        except Exception as e:
            return Response({"detail": str(e)}, status=status.HTTP_400_BAD_REQUEST)

    @require_permission([permission_name],['export'])
    @action(detail=False, methods=["get"], url_path="employee-weekly-pdf")
    def employee_weekly_pdf(self, request):
        try:
            return self._tuple_response(self.employee_utils.employee_weekly_pdf())
        except Exception as e:
            return Response({"detail": str(e)}, status=status.HTTP_400_BAD_REQUEST)

    @require_permission([permission_name],['excel_export'])
    @action(detail=False, methods=["get"], url_path="employee-weekly-excel")
    def employee_weekly_excel(self, request):
        try:
            return self._tuple_response(self.employee_utils.employee_weekly_excel())
        except Exception as e:
            return Response({"detail": str(e)}, status=status.HTTP_400_BAD_REQUEST)

    @require_permission([permission_name],['export'])
    @action(detail=False, methods=["get"], url_path="employee-monthly-pdf")
    def employee_monthly_pdf(self, request):
        try:
            return self._tuple_response(self.employee_utils.employee_monthly_pdf())
        except Exception as e:
            return Response({"detail": str(e)}, status=status.HTTP_400_BAD_REQUEST)

    @require_permission([permission_name],['excel_export'])
    @action(detail=False, methods=["get"], url_path="employee-monthly-excel")
    def employee_monthly_excel(self, request):
        try:
            return self._tuple_response(self.employee_utils.employee_monthly_excel())
        except Exception as e:
            return Response({"detail": str(e)}, status=status.HTTP_400_BAD_REQUEST)

    @require_permission([permission_name],['export'])
    @action(detail=False, methods=["get"], url_path="employee-custom-range-pdf")
    def employee_custom_range_pdf(self, request):
        try:
            return self._tuple_response(self.employee_utils.employee_custom_range_pdf())
        except Exception as e:
            return Response({"detail": str(e)}, status=status.HTTP_400_BAD_REQUEST)

    @require_permission([permission_name],['excel_export'])
    @action(detail=False, methods=["get"], url_path="employee-custom-range-excel")
    def employee_custom_range_excel(self, request):
        try:
            return self._tuple_response(self.employee_utils.employee_custom_range_excel())
        except Exception as e:
            return Response({"detail": str(e)}, status=status.HTTP_400_BAD_REQUEST)


class EmployeePersonalInformationViewSet_(viewsets.ViewSet):

    permission_classes = [IsAuthenticated]
    permission_name = "employee"

    @property
    def employee_utils(self):
        return EmployeeUtils(self.request)

    @require_permission([permission_name],['view'])
    @action(detail=False, methods=["get"], url_path="utils")
    def utils(self, request):
        try:
            return Response(
                self.employee_utils.employee_personal_information_utils(),
                status=status.HTTP_200_OK,
            )
        except Exception as e:
            return Response(
                {"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST
            )

    @require_permission([permission_name],['view'])
    @action(detail=True, methods=["get"], url_path="detail")
    def employee_personal_information_details(self, request, pk=None):
        try:
            return Response(
                self.employee_utils.employee_personal_information_details(pk),
                status=status.HTTP_200_OK,
            )
        except Exception as e:
            return Response(
                {"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST
            )

    @require_permission([permission_name],['create'])
    @action(detail=False, methods=["post"], url_path="create")
    def create_employee_personal_information(self, request):
        try:
            return Response(
                OnboardingSubmission(request).change('personal_information', 'create'),
                status=status.HTTP_201_CREATED,
            )
        except Exception as e:
            return Response(
                {"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST
            )

    @require_permission([permission_name],['update'])
    @action(detail=True, methods=["patch"], url_path="update")
    def update_employee_personal_information(self, request, pk=None):
        try:
            return Response(
                OnboardingSubmission(request).change('personal_information', 'update', pk),
                status=status.HTTP_200_OK,
            )
        except Exception as e:
            return Response(
                {"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST
            )

    @require_permission([permission_name],['delete'])
    @action(detail=True, methods=["delete"], url_path="delete")
    def delete_employee_personal_information(self, request, pk=None):
        try:
            return Response(
                OnboardingSubmission(request).change('personal_information', 'delete', pk),
                status=status.HTTP_200_OK,
            )
        except Exception as e:
            return Response(
                {"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST
            )

    @require_permission([permission_name],['audit-view'])
    @action(detail=True, methods=["get"], url_path="history")
    def get_history(self, request, pk=None):
        try:
            history = scoped_instance_history(
                request, 'employee.EmployeeBasicInformation', company='employee_company', location='employee_working_location',
                model_name="EmployeePersonalInformation",
                record_id=pk,
                label="Employee Personal Information",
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
            from employee.models import EmployeePersonalInformation

            history = get_model_history(EmployeePersonalInformation, request)
            return Response(history, status=status.HTTP_200_OK)
        except Exception as e:
            return Response(
                {
                    "error": f"Error fetching employee personal information model history: {flatten_error(e)}"
                },
                status=status.HTTP_400_BAD_REQUEST,
            )


class EmployeeContactInformationViewSet_(viewsets.ViewSet):

    permission_classes = [IsAuthenticated]
    permission_name = "employee"

    @property
    def employee_utils(self):
        return EmployeeUtils(self.request)

    @require_permission([permission_name],['view'])
    @action(detail=True, methods=["get"], url_path="detail")
    def employee_contact_information_details(self, request, pk=None):
        try:
            return Response(
                self.employee_utils.employee_contact_information_details(pk),
                status=status.HTTP_200_OK,
            )
        except Exception as e:
            return Response(
                {"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST
            )

    @require_permission([permission_name],['create'])
    @action(detail=False, methods=["post"], url_path="create")
    def create_employee_contact_information(self, request):
        try:
            return Response(
                OnboardingSubmission(request).change('contact_information', 'create'),
                status=status.HTTP_201_CREATED,
            )
        except Exception as e:
            return Response(
                {"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST
            )

    @require_permission([permission_name],['update'])
    @action(detail=True, methods=["patch"], url_path="update")
    def update_employee_contact_information(self, request, pk=None):
        try:
            return Response(
                OnboardingSubmission(request).change('contact_information', 'update', pk),
                status=status.HTTP_200_OK,
            )
        except Exception as e:
            return Response(
                {"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST
            )

    @require_permission([permission_name],['delete'])
    @action(detail=True, methods=["delete"], url_path="delete")
    def delete_employee_contact_information(self, request, pk=None):
        try:
            return Response(
                OnboardingSubmission(request).change('contact_information', 'delete', pk),
                status=status.HTTP_200_OK,
            )
        except Exception as e:
            return Response(
                {"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST
            )

    @require_permission([permission_name],['audit-view'])
    @action(detail=True, methods=["get"], url_path="history")
    def get_history(self, request, pk=None):
        try:
            history = scoped_instance_history(
                request, 'employee.EmployeeBasicInformation', company='employee_company', location='employee_working_location',
                model_name="EmployeeContactInformation",
                record_id=pk,
                label="Employee Contact Information",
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
            from employee.models import EmployeeContactInformation

            history = get_model_history(EmployeeContactInformation, request)
            return Response(history, status=status.HTTP_200_OK)
        except Exception as e:
            return Response(
                {
                    "error": f"Error fetching employee contact information model history: {flatten_error(e)}"
                },
                status=status.HTTP_400_BAD_REQUEST,
            )


class EmployeeEducationalInformationViewSet_(viewsets.ViewSet):

    permission_classes = [IsAuthenticated]
    permission_name = "employee"

    @property
    def employee_utils(self):
        return EmployeeUtils(self.request)

    @require_permission([permission_name],['view'])
    @action(detail=False, methods=["get"], url_path="utils")
    def utils(self, request):
        try:
            return Response(
                self.employee_utils.employee_educational_information_utils(),
                status=status.HTTP_200_OK,
            )
        except Exception as e:
            return Response(
                {"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST
            )

    @require_permission([permission_name],['view'])
    @action(detail=True, methods=["get"], url_path="detail")
    def employee_educational_information_details(self, request, pk=None):
        try:
            return Response(
                self.employee_utils.employee_educational_information_details(pk),
                status=status.HTTP_200_OK,
            )
        except Exception as e:
            return Response(
                {"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST
            )

    @require_permission([permission_name],['create'])
    @action(detail=False, methods=["post"], url_path="create")
    def create_employee_educational_information(self, request):
        try:
            return Response(
                OnboardingSubmission(request).change('educational_information', 'create'),
                status=status.HTTP_201_CREATED,
            )
        except Exception as e:
            return Response(
                {"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST
            )

    @require_permission([permission_name],['update'])
    @action(detail=True, methods=["patch"], url_path="update")
    def update_employee_educational_information(self, request, pk=None):
        try:
            return Response(
                OnboardingSubmission(request).change('educational_information', 'update', pk),
                status=status.HTTP_200_OK,
            )
        except Exception as e:
            return Response(
                {"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST
            )

    @require_permission([permission_name],['delete'])
    @action(detail=True, methods=["delete"], url_path="delete")
    def delete_employee_educational_information(self, request, pk=None):
        try:
            return Response(
                OnboardingSubmission(request).change('educational_information', 'delete', pk),
                status=status.HTTP_200_OK,
            )
        except Exception as e:
            return Response(
                {"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST
            )

    @require_permission([permission_name],['audit-view'])
    @action(detail=True, methods=["get"], url_path="history")
    def get_history(self, request, pk=None):
        try:
            history = scoped_instance_history(
                request, 'employee.EmployeeBasicInformation', company='employee_company', location='employee_working_location',
                model_name="EmployeeEducationalInformation",
                record_id=pk,
                label="Employee Educational Information",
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
            from employee.models import EmployeeEducationalInformation

            history = get_model_history(EmployeeEducationalInformation, request)
            return Response(history, status=status.HTTP_200_OK)
        except Exception as e:
            return Response(
                {
                    "error": f"Error fetching employee educational information model history: {flatten_error(e)}"
                },
                status=status.HTTP_400_BAD_REQUEST,
            )


class EmployeeWorkExperienceViewSet_(viewsets.ViewSet):

    permission_classes = [IsAuthenticated]
    permission_name = "employee"

    @property
    def employee_utils(self):
        return EmployeeUtils(self.request)

    @require_permission([permission_name],['view'])
    @action(detail=True, methods=["get"], url_path="detail")
    def employee_work_experience_details(self, request, pk=None):
        try:
            return Response(
                self.employee_utils.employee_work_experience_details(pk),
                status=status.HTTP_200_OK,
            )
        except Exception as e:
            return Response(
                {"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST
            )

    @require_permission([permission_name],['create'])
    @action(detail=False, methods=["post"], url_path="create")
    def create_employee_work_experience(self, request):
        try:
            return Response(
                OnboardingSubmission(request).change('work_experience', 'create'),
                status=status.HTTP_201_CREATED,
            )
        except Exception as e:
            return Response(
                {"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST
            )

    @require_permission([permission_name],['update'])
    @action(detail=True, methods=["patch"], url_path="update")
    def update_employee_work_experience(self, request, pk=None):
        try:
            return Response(
                OnboardingSubmission(request).change('work_experience', 'update', pk),
                status=status.HTTP_200_OK,
            )
        except Exception as e:
            return Response(
                {"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST
            )

    @require_permission([permission_name],['delete'])
    @action(detail=True, methods=["delete"], url_path="delete")
    def delete_employee_work_experience(self, request, pk=None):
        try:
            return Response(
                OnboardingSubmission(request).change('work_experience', 'delete', pk),
                status=status.HTTP_200_OK,
            )
        except Exception as e:
            return Response(
                {"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST
            )

    @require_permission([permission_name],['audit-view'])
    @action(detail=True, methods=["get"], url_path="history")
    def get_history(self, request, pk=None):
        try:
            history = scoped_instance_history(
                request, 'employee.EmployeeBasicInformation', company='employee_company', location='employee_working_location',
                model_name="EmployeeWorkExperience",
                record_id=pk,
                label="Employee Work Experience",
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
            from employee.models import EmployeeWorkExperience

            history = get_model_history(EmployeeWorkExperience, request)
            return Response(history, status=status.HTTP_200_OK)
        except Exception as e:
            return Response(
                {
                    "error": f"Error fetching employee work experience model history: {flatten_error(e)}"
                },
                status=status.HTTP_400_BAD_REQUEST,
            )


class EmployeeNationalityInformationViewSet_(viewsets.ViewSet):

    permission_classes = [IsAuthenticated]
    permission_name = "employee"

    @property
    def employee_utils(self):
        return EmployeeUtils(self.request)

    @require_permission([permission_name],['view'])
    @action(detail=False, methods=["get"], url_path="utils")
    def utils(self, request):
        try:
            return Response(
                self.employee_utils.employee_nationality_information_utils(),
                status=status.HTTP_200_OK,
            )
        except Exception as e:
            return Response(
                {"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST
            )

    @require_permission([permission_name],['view'])
    @action(detail=True, methods=["get"], url_path="detail")
    def employee_nationality_information_details(self, request, pk=None):
        try:
            return Response(
                self.employee_utils.employee_nationality_information_details(pk),
                status=status.HTTP_200_OK,
            )
        except Exception as e:
            return Response(
                {"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST
            )

    @require_permission([permission_name],['create'])
    @action(detail=False, methods=["post"], url_path="create")
    def create_employee_nationality_information(self, request):
        try:
            return Response(
                OnboardingSubmission(request).change('nationality_information', 'create'),
                status=status.HTTP_201_CREATED,
            )
        except Exception as e:
            return Response(
                {"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST
            )

    @require_permission([permission_name],['update'])
    @action(detail=True, methods=["patch"], url_path="update")
    def update_employee_nationality_information(self, request, pk=None):
        try:
            return Response(
                OnboardingSubmission(request).change('nationality_information', 'update', pk),
                status=status.HTTP_200_OK,
            )
        except Exception as e:
            return Response(
                {"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST
            )

    @require_permission([permission_name],['delete'])
    @action(detail=True, methods=["delete"], url_path="delete")
    def delete_employee_nationality_information(self, request, pk=None):
        try:
            return Response(
                OnboardingSubmission(request).change('nationality_information', 'delete', pk),
                status=status.HTTP_200_OK,
            )
        except Exception as e:
            return Response(
                {"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST
            )

    @require_permission([permission_name],['audit-view'])
    @action(detail=True, methods=["get"], url_path="history")
    def get_history(self, request, pk=None):
        try:
            history = scoped_instance_history(
                request, 'employee.EmployeeBasicInformation', company='employee_company', location='employee_working_location',
                model_name="EmployeeNationalityInformation",
                record_id=pk,
                label="Employee Nationality Information",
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
            from employee.models import EmployeeNationalityInformation

            history = get_model_history(EmployeeNationalityInformation, request)
            return Response(history, status=status.HTTP_200_OK)
        except Exception as e:
            return Response(
                {
                    "error": f"Error fetching employee nationality information model history: {flatten_error(e)}"
                },
                status=status.HTTP_400_BAD_REQUEST,
            )


class EmployeeMedicalHistoryViewSet_(viewsets.ViewSet):

    permission_classes = [IsAuthenticated]
    permission_name = "employee"

    @property
    def employee_utils(self):
        return EmployeeUtils(self.request)

    @require_permission([permission_name],['view'])
    @action(detail=True, methods=["get"], url_path="detail")
    def employee_medical_history_details(self, request, pk=None):
        try:
            return Response(
                self.employee_utils.employee_medical_history_details(pk),
                status=status.HTTP_200_OK,
            )
        except Exception as e:
            return Response(
                {"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST
            )

    @require_permission([permission_name],['create'])
    @action(detail=False, methods=["post"], url_path="create")
    def create_employee_medical_history(self, request):
        try:
            return Response(
                OnboardingSubmission(request).change('medical_history', 'create'),
                status=status.HTTP_201_CREATED,
            )
        except Exception as e:
            return Response(
                {"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST
            )

    @require_permission([permission_name],['update'])
    @action(detail=True, methods=["patch"], url_path="update")
    def update_employee_medical_history(self, request, pk=None):
        try:
            return Response(
                OnboardingSubmission(request).change('medical_history', 'update', pk),
                status=status.HTTP_200_OK,
            )
        except Exception as e:
            return Response(
                {"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST
            )

    @require_permission([permission_name],['delete'])
    @action(detail=True, methods=["delete"], url_path="delete")
    def delete_employee_medical_history(self, request, pk=None):
        try:
            return Response(
                OnboardingSubmission(request).change('medical_history', 'delete', pk),
                status=status.HTTP_200_OK,
            )
        except Exception as e:
            return Response(
                {"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST
            )

    @require_permission([permission_name],['audit-view'])
    @action(detail=True, methods=["get"], url_path="history")
    def get_history(self, request, pk=None):
        try:
            history = scoped_instance_history(
                request, 'employee.EmployeeBasicInformation', company='employee_company', location='employee_working_location',
                model_name="EmployeeMedicalHistory",
                record_id=pk,
                label="Employee Medical History",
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
            from employee.models import EmployeeMedicalHistory

            history = get_model_history(EmployeeMedicalHistory, request)
            return Response(history, status=status.HTTP_200_OK)
        except Exception as e:
            return Response(
                {
                    "error": f"Error fetching employee medical history model history: {flatten_error(e)}"
                },
                status=status.HTTP_400_BAD_REQUEST,
            )


class EmployeePoliceCaseInformationViewSet_(viewsets.ViewSet):

    permission_classes = [IsAuthenticated]
    permission_name = "employee"

    @property
    def employee_utils(self):
        return EmployeeUtils(self.request)

    @require_permission([permission_name],['view'])
    @action(detail=True, methods=["get"], url_path="detail")
    def employee_police_case_information_details(self, request, pk=None):
        try:
            return Response(
                self.employee_utils.employee_police_case_information_details(pk),
                status=status.HTTP_200_OK,
            )
        except Exception as e:
            return Response(
                {"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST
            )

    @require_permission([permission_name],['create'])
    @action(detail=False, methods=["post"], url_path="create")
    def create_employee_police_case_information(self, request):
        try:
            return Response(
                OnboardingSubmission(request).change('police_case_information', 'create'),
                status=status.HTTP_201_CREATED,
            )
        except Exception as e:
            return Response(
                {"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST
            )

    @require_permission([permission_name],['update'])
    @action(detail=True, methods=["patch"], url_path="update")
    def update_employee_police_case_information(self, request, pk=None):
        try:
            return Response(
                OnboardingSubmission(request).change('police_case_information', 'update', pk),
                status=status.HTTP_200_OK,
            )
        except Exception as e:
            return Response(
                {"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST
            )

    @require_permission([permission_name],['delete'])
    @action(detail=True, methods=["delete"], url_path="delete")
    def delete_employee_police_case_information(self, request, pk=None):
        try:
            return Response(
                OnboardingSubmission(request).change('police_case_information', 'delete', pk),
                status=status.HTTP_200_OK,
            )
        except Exception as e:
            return Response(
                {"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST
            )

    @require_permission([permission_name],['audit-view'])
    @action(detail=True, methods=["get"], url_path="history")
    def get_history(self, request, pk=None):
        try:
            history = scoped_instance_history(
                request, 'employee.EmployeeBasicInformation', company='employee_company', location='employee_working_location',
                model_name="EmployeePoliceCaseInformation",
                record_id=pk,
                label="Employee Police Case Information",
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
            from employee.models import EmployeePoliceCaseInformation

            history = get_model_history(EmployeePoliceCaseInformation, request)
            return Response(history, status=status.HTTP_200_OK)
        except Exception as e:
            return Response(
                {
                    "error": f"Error fetching employee police case information model history: {flatten_error(e)}"
                },
                status=status.HTTP_400_BAD_REQUEST,
            )


class EmployeeBankInformationViewSet_(viewsets.ViewSet):

    permission_classes = [IsAuthenticated]
    permission_name = "employee"

    @property
    def employee_utils(self):
        return EmployeeUtils(self.request)

    @require_permission([permission_name],['view'])
    @action(detail=False, methods=["get"], url_path="utils")
    def utils(self, request):
        try:
            return Response(
                self.employee_utils.employee_bank_information_utils(),
                status=status.HTTP_200_OK,
            )
        except Exception as e:
            return Response(
                {"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST
            )

    @require_permission([permission_name],['view'])
    @action(detail=True, methods=["get"], url_path="detail")
    def employee_bank_information_details(self, request, pk=None):
        try:
            return Response(
                self.employee_utils.employee_bank_information_details(pk),
                status=status.HTTP_200_OK,
            )
        except Exception as e:
            return Response(
                {"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST
            )

    @require_permission([permission_name],['create'])
    @action(detail=False, methods=["post"], url_path="create")
    def create_employee_bank_information(self, request):
        try:
            return Response(
                OnboardingSubmission(request).change('bank_information', 'create'),
                status=status.HTTP_201_CREATED,
            )
        except Exception as e:
            return Response(
                {"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST
            )

    @require_permission([permission_name],['update'])
    @action(detail=True, methods=["patch"], url_path="update")
    def update_employee_bank_information(self, request, pk=None):
        try:
            return Response(
                OnboardingSubmission(request).change('bank_information', 'update', pk),
                status=status.HTTP_200_OK,
            )
        except Exception as e:
            return Response(
                {"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST
            )

    @require_permission([permission_name],['delete'])
    @action(detail=True, methods=["delete"], url_path="delete")
    def delete_employee_bank_information(self, request, pk=None):
        try:
            return Response(
                OnboardingSubmission(request).change('bank_information', 'delete', pk),
                status=status.HTTP_200_OK,
            )
        except Exception as e:
            return Response(
                {"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST
            )

    @require_permission([permission_name],['audit-view'])
    @action(detail=True, methods=["get"], url_path="history")
    def get_history(self, request, pk=None):
        try:
            history = scoped_instance_history(
                request, 'employee.EmployeeBasicInformation', company='employee_company', location='employee_working_location',
                model_name="EmployeeBankInformation",
                record_id=pk,
                label="Employee Bank Information",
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
            from employee.models import EmployeeBankInformation

            history = get_model_history(EmployeeBankInformation, request)
            return Response(history, status=status.HTTP_200_OK)
        except Exception as e:
            return Response(
                {
                    "error": f"Error fetching employee bank information model history: {flatten_error(e)}"
                },
                status=status.HTTP_400_BAD_REQUEST,
            )


class EmployeeWorkScheduleViewSet_(viewsets.ViewSet):
    """
    Unlike the one-per-employee blocks above, an employee can have several
    work schedules, so ``list`` is keyed by the employee id while
    detail/update/delete are keyed by the schedule's own id.
    """

    permission_classes = [IsAuthenticated]
    permission_name = "employee"

    @property
    def employee_utils(self):
        return EmployeeUtils(self.request)

    @require_permission([permission_name],['view'])
    @action(detail=True, methods=["get"], url_path="list")
    def employee_work_schedule_list(self, request, pk=None):
        try:
            return Response(
                self.employee_utils.employee_work_schedule_list(pk),
                status=status.HTTP_200_OK,
            )
        except Exception as e:
            return Response(
                {"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST
            )
        
    @require_permission([permission_name],['view'])
    @action(detail=True, methods=['get'], url_path='detail')
    def employee_work_schedule_details(self, request,pk=None):
        try:
            return Response(
                self.employee_utils.employee_work_schedule_details(pk),
                status=status.HTTP_200_OK,
            )
        except Exception as e:
            return Response(
                {"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST
            )

    @require_permission([permission_name],['create'])
    @action(detail=False, methods=["post"], url_path="create")
    def create_employee_work_schedule(self, request):
        try:
            return Response(
                OnboardingSubmission(request).change('work_schedule', 'create'),
                status=status.HTTP_201_CREATED,
            )
        except Exception as e:
            return Response(
                {"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST
            )

    @require_permission([permission_name],['update'])
    @action(detail=True, methods=["patch"], url_path="update")
    def update_employee_work_schedule(self, request, pk=None):
        try:
            return Response(
                OnboardingSubmission(request).change('work_schedule', 'update', pk),
                status=status.HTTP_200_OK,
            )
        except Exception as e:
            return Response(
                {"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST
            )

    @require_permission([permission_name],['delete'])
    @action(detail=True, methods=["delete"], url_path="delete")
    def delete_employee_work_schedule(self, request, pk=None):
        try:
            return Response(
                OnboardingSubmission(request).change('work_schedule', 'delete', pk),
                status=status.HTTP_200_OK,
            )
        except Exception as e:
            return Response(
                {"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST
            )

    @require_permission([permission_name],['audit-view'])
    @action(detail=True, methods=["get"], url_path="history")
    def get_history(self, request, pk=None):
        try:
            history = scoped_instance_history(
                request, 'employee.EmployeeWorkSchedule', lookup=('pk', 'employee'), company='employee__employee_company', location='employee__employee_working_location',
                model_name="EmployeeWorkSchedule",
                record_id=pk,
                label="Employee Work Schedule",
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
            from employee.models import EmployeeWorkSchedule

            history = get_model_history(EmployeeWorkSchedule, request)
            return Response(history, status=status.HTTP_200_OK)
        except Exception as e:
            return Response(
                {
                    "error": f"Error fetching employee work schedule model history: {flatten_error(e)}"
                },
                status=status.HTTP_400_BAD_REQUEST,
            )


class EmployeeEmergencyContactInformationViewSet_(viewsets.ViewSet):
    """
    An employee can have several emergency contacts, so ``list`` is keyed by
    the employee id while detail/update/delete are keyed by the contact's
    own id.
    """

    permission_classes = [IsAuthenticated]
    permission_name = "employee"

    @property
    def employee_utils(self):
        return EmployeeUtils(self.request)

    @require_permission([permission_name],['view'])
    @action(detail=False, methods=["get"], url_path="utils")
    def utils(self, request):
        try:
            return Response(
                self.employee_utils.employee_emergency_contact_information_utils(),
                status=status.HTTP_200_OK,
            )
        except Exception as e:
            return Response(
                {"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST
            )

    @require_permission([permission_name],['view'])
    @action(detail=True, methods=["get"], url_path="list")
    def employee_emergency_contact_information_list(self, request, pk=None):
        try:
            return Response(
                self.employee_utils.employee_emergency_contact_information_list(pk),
                status=status.HTTP_200_OK,
            )
        except Exception as e:
            return Response(
                {"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST
            )

    @require_permission([permission_name],['view'])
    @action(detail=True, methods=['get'], url_path='detail')
    def employee_emergency_contact_information_details(self, request, pk=None):
        try:
            return Response(
                self.employee_utils.employee_emergency_contact_information_details(pk),
                status=status.HTTP_200_OK,
            )
        except Exception as e:
            return Response(
                {"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST
            )

    @require_permission([permission_name],['create'])
    @action(detail=False, methods=["post"], url_path="create")
    def create_employee_emergency_contact_information(self, request):
        try:
            return Response(
                OnboardingSubmission(request).change('emergency_contact', 'create'),
                status=status.HTTP_201_CREATED,
            )
        except Exception as e:
            return Response(
                {"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST
            )

    @require_permission([permission_name],['update'])
    @action(detail=True, methods=["patch"], url_path="update")
    def update_employee_emergency_contact_information(self, request, pk=None):
        try:
            return Response(
                OnboardingSubmission(request).change('emergency_contact', 'update', pk),
                status=status.HTTP_200_OK,
            )
        except Exception as e:
            return Response(
                {"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST
            )

    @require_permission([permission_name],['delete'])
    @action(detail=True, methods=["delete"], url_path="delete")
    def delete_employee_emergency_contact_information(self, request, pk=None):
        try:
            return Response(
                OnboardingSubmission(request).change('emergency_contact', 'delete', pk),
                status=status.HTTP_200_OK,
            )
        except Exception as e:
            return Response(
                {"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST
            )

    @require_permission([permission_name],['audit-view'])
    @action(detail=True, methods=["get"], url_path="history")
    def get_history(self, request, pk=None):
        try:
            history = scoped_instance_history(
                request, 'employee.EmployeeEmergencyContactInformation', lookup=('pk', 'employee_id'), company='employee_id__employee_company', location='employee_id__employee_working_location',
                model_name="EmployeeEmergencyContactInformation",
                record_id=pk,
                label="Employee Emergency Contact Information",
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
            from employee.models import EmployeeEmergencyContactInformation

            history = get_model_history(EmployeeEmergencyContactInformation, request)
            return Response(history, status=status.HTTP_200_OK)
        except Exception as e:
            return Response(
                {
                    "error": f"Error fetching employee emergency contact information model history: {flatten_error(e)}"
                },
                status=status.HTTP_400_BAD_REQUEST,
            )


class EmployeeSalaryStructureViewSet_(viewsets.ViewSet):
    """
    One salary structure assignment per employee (enforced in
    EmployeeSalaryStructure.clean), so this is keyed by the employee id
    like the profile blocks. No delete endpoint — matching the utils layer.
    """

    permission_classes = [IsAuthenticated]
    permission_name = "employee"

    @property
    def employee_utils(self):
        return EmployeeUtils(self.request)

    @require_permission([permission_name],['view'])
    @action(detail=False, methods=["get"], url_path="utils")
    def utils(self, request):
        try:
            return Response(
                self.employee_utils.employee_salary_structure_utils(),
                status=status.HTTP_200_OK,
            )
        except Exception as e:
            return Response(
                {"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST
            )

    @require_permission([permission_name],['view'])
    @action(detail=True, methods=["get"], url_path="detail")
    def employee_salary_structure_details(self, request, pk=None):
        try:
            return Response(
                self.employee_utils.employee_salary_structure_details(pk),
                status=status.HTTP_200_OK,
            )
        except Exception as e:
            return Response(
                {"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST
            )

    @require_permission([permission_name],['create'])
    @action(detail=False, methods=["post"], url_path="create")
    def create_employee_salary_structure(self, request):
        try:
            return Response(
                OnboardingSubmission(request).change('salary_structure', 'create'),
                status=status.HTTP_201_CREATED,
            )
        except Exception as e:
            return Response(
                {"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST
            )

    @require_permission([permission_name],['update'])
    @action(detail=True, methods=["patch"], url_path="update")
    def update_employee_salary_structure(self, request, pk=None):
        try:
            return Response(
                OnboardingSubmission(request).change('salary_structure', 'update', pk),
                status=status.HTTP_200_OK,
            )
        except Exception as e:
            return Response(
                {"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST
            )

    @require_permission([permission_name],['audit-view'])
    @action(detail=True, methods=["get"], url_path="history")
    def get_history(self, request, pk=None):
        try:
            history = scoped_instance_history(
                request, 'employee.EmployeeBasicInformation', company='employee_company', location='employee_working_location',
                model_name="EmployeeSalaryStructure",
                record_id=pk,
                label="Employee Salary Structure",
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
            from service_payroll.models import EmployeeSalaryStructure

            history = get_model_history(EmployeeSalaryStructure, request)
            return Response(history, status=status.HTTP_200_OK)
        except Exception as e:
            return Response(
                {
                    "error": f"Error fetching employee salary structure model history: {flatten_error(e)}"
                },
                status=status.HTTP_400_BAD_REQUEST,
            )
