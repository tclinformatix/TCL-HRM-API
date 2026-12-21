import logging

from django.utils.decorators import method_decorator
from django.views.decorators.csrf import csrf_exempt
from rest_framework.views import APIView
from rest_framework.response import Response
from rest_framework import status
from rest_framework.permissions import AllowAny, IsAuthenticated

from sync_provider.authentication import ServiceAuthentication
from authentication.utils.service_auth import IsVerifiedService
from manage_permissions.manage_permission_decorators import require_permission
from .registry import get_task_handler
from .client import ERPSignatoryClient, ERPSignatoryError

logger = logging.getLogger(__name__)


@method_decorator(csrf_exempt, name='dispatch')
class SignatoryCallbackView(APIView):
    """
    Generic receiver for ERP's signatory state-change webhook.

    One endpoint handles every HRM task_type — ERP sends {task_type,
    hrm_object_id, event, overall_status, pending_approvers, actor, comments}
    after every create/approve/reject/override on an HRM-owned task, and this
    view just looks up the registered handler (signatory_bridge.registry) and
    hands the payload off. All business logic (updating the real record,
    running post-approval/rejection workflow, notifying people) lives in that
    handler, not here.
    """
    authentication_classes = [ServiceAuthentication]
    permission_classes = [IsVerifiedService]

    def post(self, request):
        data = request.data
        task_type = data.get('task_type')
        hrm_object_id = data.get('hrm_object_id')
        event = data.get('event')

        if not all([task_type, hrm_object_id, event]):
            return Response(
                {'success': False, 'error': "'task_type', 'hrm_object_id' and 'event' are required."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        handler = get_task_handler(task_type)
        if not handler:
            # Acknowledge so ERP doesn't retry an event nobody registered for.
            logger.info("No signatory handler registered for task_type=%s", task_type)
            return Response({'success': True, 'ignored': True}, status=status.HTTP_202_ACCEPTED)

        try:
            if event == 'layer_advanced':
                handler.on_layer_advanced(hrm_object_id, data.get('pending_approvers') or [], data)
            elif event == 'approved':
                handler.on_approved(hrm_object_id, data)
            elif event == 'rejected':
                handler.on_rejected(hrm_object_id, data)
            else:
                logger.info("Unknown signatory event '%s' for task_type=%s", event, task_type)
        except Exception as e:
            logger.error(
                "Signatory handler for %s:%s (%s) failed: %s",
                task_type, hrm_object_id, event, e, exc_info=True,
            )
            return Response({'success': False, 'error': str(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)

        return Response({'success': True}, status=status.HTTP_200_OK)


@method_decorator(csrf_exempt, name='dispatch')
class SignatoryApprovalPrecheckView(APIView):
    """
    ERP asks, before recording an approval of an HRM task, whether HRM objects to it.

    POST {task_type, hrm_object_id} -> {allowed, reason}. Always 200 when the question was
    understood, so ERP can tell "refused" apart from "HRM unreachable". The decision is the
    registered handler's ``approval_refusal``; a task type without one is always allowed.
    """
    authentication_classes = [ServiceAuthentication]
    permission_classes = [IsVerifiedService]

    def post(self, request):
        task_type = request.data.get('task_type')
        hrm_object_id = request.data.get('hrm_object_id')
        if not task_type or not hrm_object_id:
            return Response(
                {'error': "'task_type' and 'hrm_object_id' are required."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        handler = get_task_handler(task_type)
        reason = self.refusal(handler, hrm_object_id) if handler else None
        return Response({'allowed': not reason, 'reason': reason or ''}, status=status.HTTP_200_OK)

    def refusal(self, handler, hrm_object_id):
        return handler.approval_refusal(hrm_object_id)


class SignatoryRejectionPrecheckView(SignatoryApprovalPrecheckView):
    """The same question before a rejection, answered by the handler's ``rejection_refusal``."""

    def refusal(self, handler, hrm_object_id):
        return handler.rejection_refusal(hrm_object_id)


class _SignatoryActionBaseView(APIView):
    """
    Shared base for the generic approve/reject/override endpoints — one
    endpoint per action, reused by every HRM task_type. There's nothing
    task-type-specific here: approve/reject act on an ERP ERPSignatoryApproval
    pk directly, and override acts on ERP's own (task_content_type_id,
    task_object_id) pair — neither needs to know whether the underlying
    record is a salary advance, a loan, or anything else added later.
    """
    permission_classes = [IsAuthenticated]

    def _employee(self, request):
        from employee.models import EmployeeBasicInformation
        return EmployeeBasicInformation.objects.filter(employee_id=request.user.username).first()

    def _comments(self, request):
        return request.data.get('comments', '') or ''


class SignatoryApproveView(_SignatoryActionBaseView):
    """POST /api/signatory/<approval_pk>/approve/  body: {comments?}"""

    def post(self, request, approval_pk):
        employee = self._employee(request)
        if not employee:
            return Response({'error': 'No employee matches the current user.'}, status=status.HTTP_400_BAD_REQUEST)
        try:
            result = ERPSignatoryClient().approve(approval_pk, employee.employee_id, self._comments(request))
        except ERPSignatoryError as e:
            return Response({'error': str(e)}, status=status.HTTP_400_BAD_REQUEST)
        return Response(result, status=status.HTTP_200_OK)


class SignatoryRejectView(_SignatoryActionBaseView):
    """POST /api/signatory/<approval_pk>/reject/  body: {comments?}"""

    def post(self, request, approval_pk):
        employee = self._employee(request)
        if not employee:
            return Response({'error': 'No employee matches the current user.'}, status=status.HTTP_400_BAD_REQUEST)
        try:
            result = ERPSignatoryClient().reject(approval_pk, employee.employee_id, self._comments(request))
        except ERPSignatoryError as e:
            return Response({'error': str(e)}, status=status.HTTP_400_BAD_REQUEST)
        return Response(result, status=status.HTTP_200_OK)


class _SignatoryOverrideBaseView(_SignatoryActionBaseView):
    """Shared body parsing for the two override directions below."""

    def _task_ids(self, request):
        data = request.data
        task_content_type_id = data.get('task_content_type_id')
        task_object_id = data.get('task_object_id')
        task_type = data.get('task_type')
        if not task_content_type_id or not task_object_id or not task_type:
            return None, None, None,Response(
                {'error': "'task_content_type_id' and 'task_object_id' and 'task_type' are required."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        return task_content_type_id, task_object_id, task_type, None


class SignatoryOverrideApproveView(_SignatoryOverrideBaseView):
    """POST /api/signatory/override-approve/  body: {task_content_type_id, task_object_id, comments?}"""

    def post(self, request):
        task_content_type_id, task_object_id, task_type, error = self._task_ids(request)
        if error:
            return error
        employee = self._employee(request)
        if not employee:
            return Response({'error': 'No employee matches the current user.'}, status=status.HTTP_400_BAD_REQUEST)
        try:
            result = ERPSignatoryClient().override_approve(
                task_type, task_content_type_id, task_object_id, employee.employee_id, self._comments(request)
            )
        except ERPSignatoryError as e:
            return Response({'error': str(e)}, status=status.HTTP_400_BAD_REQUEST)
        return Response(result, status=status.HTTP_200_OK)


class SignatoryOverrideRejectView(_SignatoryOverrideBaseView):
    """POST /api/signatory/override-reject/  body: {task_content_type_id, task_object_id, comments?}"""

    def post(self, request):
        task_content_type_id, task_object_id, task_type, error = self._task_ids(request)
        if error:
            return error
        employee = self._employee(request)
        if not employee:
            return Response({'error': 'No employee matches the current user.'}, status=status.HTTP_400_BAD_REQUEST)
        try:
            result = ERPSignatoryClient().override_reject(
                task_type,task_content_type_id, task_object_id, employee.employee_id, self._comments(request)
            )
        except ERPSignatoryError as e:
            return Response({'error': str(e)}, status=status.HTTP_400_BAD_REQUEST)
        return Response(result, status=status.HTTP_200_OK)


class SignatoryResetView(_SignatoryActionBaseView):
    """
    POST /api/signatory/reset/  body: {task_type, hrm_object_id}

    For resubmission: starts a fresh approval round in ERP (current round
    becomes historical, a new Pending round is created with the same layer
    structure) — use this instead of create-approvals when re-submitting an
    already-rejected/edited task, so its approval history isn't lost.

    Same (task_type, hrm_object_id) identifiers as create-approvals — not
    task_content_type_id/task_object_id, since those are ERP-internal ids
    the caller only has *after* a first create-approvals call.

    HRM's own resubmission code calls ERPSignatoryClient.reset_approvals
    directly; over HTTP this was open to every logged-in user for any task, so
    it is now limited to superusers.
    """

    @require_permission(['restricted'], ['view'])
    def post(self, request):
        data = request.data
        task_type = data.get('task_type')
        hrm_object_id = data.get('hrm_object_id')
        if not task_type or hrm_object_id is None:
            return Response(
                {'error': "'task_type' and 'hrm_object_id' are required."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        try:
            result = ERPSignatoryClient().reset_approvals(task_type, hrm_object_id)
        except ERPSignatoryError as e:
            return Response({'error': str(e)}, status=status.HTTP_400_BAD_REQUEST)
        return Response(result, status=status.HTTP_200_OK)
