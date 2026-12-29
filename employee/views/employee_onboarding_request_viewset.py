from rest_framework import status, viewsets
from rest_framework.decorators import action
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from manage_permissions.manage_permission_decorators import require_permission
from system_manager.utils.audit_history_utils import (
    HistoryNotFound,
    get_model_history,
    scoped_instance_history,
)
from system_manager.utils.error_handler import flatten_error

from ..models import EmployeeOnboardingRequest
from ..utils.utils_employee_onboarding.decisions import record_decisions
from ..utils.utils_employee_onboarding.submission import OnboardingSubmission
from ..utils.utils_employee_onboarding.utils_onboarding_requests import EmployeeOnboardingRequestUtils


def _bad_request(error):
    return Response({'error': flatten_error(error)}, status=status.HTTP_400_BAD_REQUEST)


class EmployeeOnboardingRequestViewSet_(viewsets.ViewSet):
    """New employees and employee changes waiting for, or decided by, the signatories."""

    permission_classes = [IsAuthenticated]
    permission_name = 'onboarding-requests'

    @property
    def _utils(self):
        return EmployeeOnboardingRequestUtils(self.request)

    @require_permission([permission_name], ['view'])
    @action(detail=False, methods=['GET'], url_path='utils')
    def onboarding_request_utils(self, request):
        try:
            return Response(self._utils.utils(), status=status.HTTP_200_OK)
        except Exception as e:
            return _bad_request(e)

    @require_permission([permission_name], ['view'])
    @action(detail=False, methods=['GET'], url_path='fetch')
    def fetch_all(self, request):
        try:
            return Response(self._utils.fetch_all(), status=status.HTTP_200_OK)
        except Exception as e:
            return _bad_request(e)

    @require_permission([permission_name], ['view'])
    @action(detail=True, methods=['GET'], url_path='details')
    def fetch_details(self, request, pk=None):
        try:
            return Response(self._utils.details(pk), status=status.HTTP_200_OK)
        except Exception as e:
            return _bad_request(e)

    # Read by the pages whose edits become requests, so their viewers may see it.
    @require_permission(['employee', 'employee-salary-structures', permission_name], ['view'])
    @action(detail=False, methods=['GET'], url_path='pending-for-employee')
    def pending_for_employee(self, request):
        try:
            return Response(self._utils.pending_for_employee(), status=status.HTTP_200_OK)
        except Exception as e:
            return _bad_request(e)

    @require_permission(['employee'], ['update'])
    @action(detail=False, methods=['POST'], url_path='submit-changes')
    def submit_changes(self, request):
        try:
            return Response(OnboardingSubmission(request).submit_changes(), status=status.HTTP_201_CREATED)
        except Exception as e:
            return _bad_request(e)

    @require_permission([permission_name], ['update'])
    @action(detail=True, methods=['PATCH'], url_path='resubmit')
    def resubmit(self, request, pk=None):
        try:
            self._utils._get(pk)
            return Response(OnboardingSubmission(request).resubmit(pk), status=status.HTTP_200_OK)
        except Exception as e:
            return _bad_request(e)

    @require_permission([permission_name], ['update'])
    @action(detail=True, methods=['POST'], url_path='resend')
    def resend(self, request, pk=None):
        try:
            return Response(self._utils.resend(pk), status=status.HTTP_200_OK)
        except Exception as e:
            return _bad_request(e)

    # `view` is enough: ERP decides whether the caller is the signatory whose turn it is,
    # exactly as it does for a single approval.
    @require_permission([permission_name], ['view'])
    @action(detail=False, methods=['POST'], url_path='bulk-approve-reject')
    def bulk_approve_reject(self, request):
        try:
            return Response(self._utils.bulk_approve_reject(), status=status.HTTP_200_OK)
        except Exception as e:
            return _bad_request(e)

    @require_permission([permission_name], ['audit-view'])
    @action(detail=True, methods=['GET'], url_path='history')
    def get_history(self, request, pk=None):
        try:
            history_of = dict(
                model='employee.EmployeeOnboardingRequest', record_id=pk,
                model_name='EmployeeOnboardingRequest', label='Employee Onboarding Request',
                company='company', location='working_location',
            )
            scoped_instance_history(request, **history_of)
            # Picks up a decision whose callback could not read the chain at the time.
            record_decisions(pk)
            return Response(scoped_instance_history(request, **history_of), status=status.HTTP_200_OK)
        except HistoryNotFound as e:
            return Response({'error': str(e)}, status=status.HTTP_404_NOT_FOUND)
        except Exception as e:
            return Response({'error': flatten_error(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_permission([permission_name], ['audit-view-model'])
    @action(detail=False, methods=['GET'], url_path='model-history')
    def get_model_history(self, request):
        try:
            return Response(
                get_model_history(EmployeeOnboardingRequest, request), status=status.HTTP_200_OK)
        except Exception as e:
            return _bad_request(e)
