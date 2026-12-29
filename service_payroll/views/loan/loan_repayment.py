from django.shortcuts import get_object_or_404
from rest_framework import viewsets, status
from rest_framework.decorators import action
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from system_manager.utils.audit_log import AuditLogMixin
from service_payroll.serializers import *
from system_manager.utils.private_user_data import PrivateUserData
from manage_permissions.manage_permission_decorators import require_permission
from system_manager.utils.error_handler import flatten_error

from ...utils._utils_loan.settlement.browser import LoanRepaymentBrowser


class LoanRepaymentViewSet(AuditLogMixin, viewsets.ViewSet):
    """
    Reading loan repayments.

    Nothing here writes one. Payroll records its own at approval, and money paid in directly
    goes through a loan settlement, which is approved and raises a voucher.
    """
    permission_classes = [IsAuthenticated]

    def get_queryset(self,request):
        companies,locations = PrivateUserData._get_user_company_and_location(request)
        return LoanRepayment.objects.filter(loan__employee__employee_company__in=companies,loan__employee__employee_working_location__in=locations).select_related('loan', 'loan__employee', 'loan__loan_type')

    @require_permission(['loan-repayments'],['view'])
    @action(detail=False, methods=['get'])
    def fetch_all(self, request):
        """Fetch all loan repayments"""
        queryset = self.get_queryset(request)
        serializer = LoanRepaymentSerializer(queryset, many=True)

        # Log the read action
        self.log_action(
            request=request,
            action='READ',
            model_name='LoanRepayment',
            record_id='all'
        )

        return Response(serializer.data)

    @require_permission(['restricted'],['view'])
    @action(detail=True, methods=['get'])
    def fetch_repayment(self, request, pk=None):
        """Fetch a single loan repayment"""
        try:
            repayment = get_object_or_404(self.get_queryset(request), pk=pk)
            serializer = LoanRepaymentSerializer(repayment)

            # Log the read action
            self.log_action(
                request=request,
                action='READ',
                model_name='LoanRepayment',
                record_id=pk
            )

            return Response(serializer.data)
        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_404_NOT_FOUND)

    @require_permission(['restricted'],['view'])
    @action(detail=False, methods=['get'])
    def fetch_by_loan(self, request):
        """Fetch repayments by loan"""
        loan_id = request.query_params.get('loan_id')
        if not loan_id:
            return Response(
                {"error": "loan_id parameter is required"},
                status=status.HTTP_400_BAD_REQUEST
            )

        try:
            queryset = self.get_queryset(request).filter(loan_id=loan_id)
            serializer = LoanRepaymentSerializer(queryset, many=True)

            # Log the read action
            self.log_action(
                request=request,
                action='READ',
                model_name='LoanRepayment',
                record_id=f'loan_{loan_id}'
            )

            return Response(serializer.data)
        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_404_NOT_FOUND)

    @require_permission(['loan-repayments'], ['view'])
    @action(detail=False, methods=['get'])
    def utils(self, request):
        return self._answer(lambda: LoanRepaymentBrowser(request).utils())

    @require_permission(['loan-repayments'], ['view'])
    @action(detail=False, methods=['get'])
    def browse(self, request):
        """Repayments, filtered and paged by the server."""
        return self._answer(lambda: LoanRepaymentBrowser(request).browse())

    @require_permission(['loan-repayments'], ['view'])
    @action(detail=False, methods=['get'])
    def summary(self, request):
        return self._answer(lambda: LoanRepaymentBrowser(request).summary())

    @require_permission(['loan-repayments'], ['view'])
    @action(detail=False, methods=['get'])
    def open_loans(self, request):
        """Loans still owed, with arrears and any settlement under way."""
        return self._answer(lambda: LoanRepaymentBrowser(request).open_loans())

    @require_permission(['loan-repayments'], ['export'])
    @action(detail=False, methods=['get'])
    def export(self, request):
        try:
            response = LoanRepaymentBrowser(request).export()
            self.log_action(request=request, action='READ', model_name='LoanRepayment',
                            record_id='export', operation='Exported loan repayments')
            return response
        except Exception as e:
            return Response({'error': flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST)

    @staticmethod
    def _answer(read):
        try:
            return Response(read(), status=status.HTTP_200_OK)
        except Exception as e:
            return Response({'error': flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST)
