from rest_framework import viewsets, status
from rest_framework.decorators import action
from rest_framework.response import Response
from rest_framework.permissions import IsAuthenticated
from manage_permissions.manage_permission_decorators import require_permission
from system_manager.utils.error_handler import flatten_error
from ..utils.employee_leave import EmployeeLeaveRequestUtils

class EmployeeLeaveRequestViewset(viewsets.ViewSet):

    permission_classes = [IsAuthenticated]
    permission_name = "employee-leave-request"

    @property
    def employee_leave_request_utils(self):
        return EmployeeLeaveRequestUtils(self.request)

    @require_permission([permission_name],['view'])
    @action(detail=False, methods=["GET"], url_path="utils")
    def employee_leave_request_utilility_information(self, request):
        try:
            return Response(self.employee_leave_request_utils.utils(),status=status.HTTP_200_OK,)
        except Exception as e:
            return Response(
                {"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST
            )

    @require_permission([permission_name],['create','update']) 
    @action(detail=False, methods=["GET"], url_path="eligible-leave-policy")
    def employee_eligible_leave_policy(self, request):
        try:
            return Response(self.employee_leave_request_utils.get_employee_eligible_leave_policies(),status=status.HTTP_200_OK,)
        except Exception as e:
            return Response(
                {"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST
            )

    @require_permission([permission_name],['create','update'])
    @action(detail=False, methods=["GET"], url_path="leave-policy-breakdown")
    def employee_leave_policy_breakdown(self, request):
        try:
            return Response(self.employee_leave_request_utils.get_employee_leave_policy_breakdown(),status=status.HTTP_200_OK,)
        except Exception as e:
            return Response(
                {"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST
            )

    @require_permission([permission_name],['view'])
    @action(detail=False, methods=["GET"], url_path="leave-balance")
    def employee_leave_balance(self, request):
        try:
            return Response(self.employee_leave_request_utils.get_employee_leave_balances(),status=status.HTTP_200_OK,)
        except Exception as e:
            return Response(
                {"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST
            )

    @require_permission([permission_name],['view'])
    @action(detail=False, methods=["GET"], url_path="fetch")
    def fetch_employee_leave_request(self, request):
        try:
            return Response(self.employee_leave_request_utils.fetch_employee_leave_requests(),status=status.HTTP_200_OK,)
        except Exception as e:
            return Response(
                {"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST
            )

    @require_permission([permission_name],['view'])
    @action(detail=True, methods=["GET"], url_path="detail")
    def get_details(self, request,pk=None):
        try:
            return Response(self.employee_leave_request_utils.get_leave_details(pk),status=status.HTTP_200_OK,)
        except Exception as e:
            return Response(
                {"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST
            )

    @require_permission([permission_name],['create'])
    @action(detail=False, methods=["POST"], url_path="create")
    def create_employee_leave_request(self, request):
        try:
            return Response(self.employee_leave_request_utils.create_request(),status=status.HTTP_200_OK,)
        except Exception as e:
            return Response(
                {"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST
            )

    @require_permission([permission_name],['update'])
    @action(detail=True, methods=["PATCH"], url_path="update")
    def update_employee_leave_request(self, request,pk=None):
        try:
            return Response(self.employee_leave_request_utils.update_request(pk),status=status.HTTP_200_OK,)
        except Exception as e:
            return Response(
                {"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST
            )

    @require_permission([permission_name],['cancel'])
    @action(detail=True, methods=["PATCH"], url_path="cancel")
    def cancel_employee_leave_request(self, request,pk=None):
        try:
            return Response(self.employee_leave_request_utils.cancel_request(pk),status=status.HTTP_200_OK,)
        except Exception as e:
            return Response(
                {"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST
            )

    @require_permission([permission_name],['export'])
    @action(detail=True, methods=["GET"], url_path="export")
    def download_leave_request(self, request,pk=None):
        try:
            return self.employee_leave_request_utils.download_leave_request_pdf(pk)
        except Exception as e:
            return Response(
                {"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST
            )
    

    