from rest_framework import viewsets, status
from rest_framework.decorators import action
from rest_framework.response import Response
from rest_framework.permissions import IsAuthenticated
from ..utils.utils_encashment.leave_encashment_requests import LeaveEncashmentRequestUtils
from manage_permissions.manage_permission_decorators import require_permission
from system_manager.utils.error_handler import flatten_error


class LeaveEncashmentRequestViewSet(viewsets.ViewSet):

    permission_classes = [IsAuthenticated]
    permission_name = "employee-encashment"

    @property
    def _leave_encashment_request_utils(self):
        return LeaveEncashmentRequestUtils(self.request)

    @require_permission([permission_name],['view'])
    @action(detail=False, methods=["GET"], url_path="utils")
    def leave_encashment_request_utils(self, request):
        try:
            return Response(
                self._leave_encashment_request_utils.utils(),
                status=status.HTTP_200_OK,
            )
        except Exception as e:
            return Response(
                {"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST
            )

    @require_permission([permission_name],['view'])
    @action(detail=False, methods=["GET"], url_path="encashable-balance")
    def encashable_balance(self, request):
        try:
            return Response(
                self._leave_encashment_request_utils.encashable_balance(),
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
                self._leave_encashment_request_utils.fetch_all(),
                status=status.HTTP_200_OK,
            )
        except Exception as e:
            return Response(
                {"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST
            )

    @require_permission([permission_name],['view'])
    @action(detail=True, methods=["GET"], url_path="details")
    def fetch_details(self, request,pk=None):
        try:
            return Response(
                self._leave_encashment_request_utils.details(pk),
                status=status.HTTP_200_OK,
            )
        except Exception as e:
            return Response(
                {"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST
            )

    @require_permission([permission_name],['create'])
    @action(detail=False, methods=["POST"], url_path="create")
    def create_request(self, request):
        try:
            return Response(
                self._leave_encashment_request_utils.create_request(),
                status=status.HTTP_200_OK,
            )
        except Exception as e:
            return Response(
                {"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST
            )

    @require_permission([permission_name],['update'])
    @action(detail=True, methods=["PATCH"], url_path="update")
    def update_request(self, request,pk=None):
        try:
            return Response(
                self._leave_encashment_request_utils.update(pk),
                status=status.HTTP_200_OK,
            )
        except Exception as e:
            return Response(
                {"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST
            )

    @require_permission([permission_name],['cancel'])
    @action(detail=True, methods=["PATCH"], url_path="cancel")
    def cancel_request(self, request,pk=None):
        try:
            return Response(
                self._leave_encashment_request_utils.cancel_request(pk),
                status=status.HTTP_200_OK,
            )
        except Exception as e:
            return Response(
                {"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST
            )

    @require_permission([permission_name],['submit'])
    @action(detail=True, methods=["POST"], url_path="submit")
    def submit_request(self, request,pk=None):
        try:
            return Response(
                self._leave_encashment_request_utils.submit(pk,all_false=True),
                status=status.HTTP_200_OK,
            )
        except Exception as e:
            return Response(
                {"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST
            )
