from django.db import transaction
from django.db.models import Sum
from django.shortcuts import get_object_or_404
from rest_framework import viewsets, status
from rest_framework.decorators import action
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from service_payroll.audit_utils import AuditLogMixin
from service_payroll.serializers import *
from system_manager.utils import PrivateUserData


class EmployeeLoanViewSet(AuditLogMixin, viewsets.ViewSet):
    """
    ViewSet for managing employee loans.
    """
    permission_classes = [IsAuthenticated]

    def get_queryset(self,request):
        companies,locations = PrivateUserData._get_user_company_and_location(request)
        return EmployeeLoan.objects.filter(employee__employee_company__in=companies,employee__employee_working_location__in=locations).select_related('employee', 'loan_type', 'approved_by')

    @action(detail=False, methods=['get'])
    def fetch_all(self, request):
        """Fetch all employee loans"""
        queryset = self.get_queryset(request)
        serializer = EmployeeLoanSerializer(queryset, many=True)

        # Log the read action
        self.log_action(
            request=request,
            action='READ',
            model_name='EmployeeLoan',
            record_id='all'
        )

        return Response(serializer.data)

    @action(detail=True, methods=['get'])
    def fetch_loan(self, request, pk=None):
        """Fetch a single employee loan"""
        try:
            loan = get_object_or_404(self.get_queryset(request), pk=pk)
            serializer = EmployeeLoanSerializer(loan)

            # Log the read action
            self.log_action(
                request=request,
                action='READ',
                model_name='EmployeeLoan',
                record_id=pk
            )

            return Response(serializer.data)
        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_404_NOT_FOUND)

    @action(detail=True, methods=['get'])
    def fetch_loan_detail(self, request, pk=None):
        """Fetch detailed employee loan with repayment history"""
        try:
            loan = get_object_or_404(
                self.get_queryset(request).prefetch_related('repayments'),
                pk=pk
            )
            serializer = EmployeeLoanDetailSerializer(loan)

            # Log the read action
            self.log_action(
                request=request,
                action='READ',
                model_name='EmployeeLoan',
                record_id=f'{pk}_detail'
            )

            return Response(serializer.data)
        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_404_NOT_FOUND)

    @action(detail=False, methods=['get'])
    def fetch_by_employee(self, request):
        """Fetch loans by employee"""
        employee_id = request.query_params.get('employee_id')
        if not employee_id:
            return Response(
                {"error": "employee_id parameter is required"},
                status=status.HTTP_400_BAD_REQUEST
            )

        try:
            queryset = self.get_queryset(request).filter(employee_id=employee_id)
            serializer = EmployeeLoanSerializer(queryset, many=True)

            # Log the read action
            self.log_action(
                request=request,
                action='READ',
                model_name='EmployeeLoan',
                record_id=f'employee_{employee_id}'
            )

            return Response(serializer.data)
        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_404_NOT_FOUND)

    @action(detail=False, methods=['get'])
    def fetch_by_status(self, request):
        """Fetch loans by status"""
        loan_status = request.query_params.get('status')
        if not loan_status:
            return Response(
                {"error": "status parameter is required"},
                status=status.HTTP_400_BAD_REQUEST
            )

        try:
            queryset = self.get_queryset(request).filter(status=loan_status)
            serializer = EmployeeLoanSerializer(queryset, many=True)

            # Log the read action
            self.log_action(
                request=request,
                action='READ',
                model_name='EmployeeLoan',
                record_id=f'status_{loan_status}'
            )

            return Response(serializer.data)
        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_404_NOT_FOUND)

    @action(detail=False, methods=['post'])
    def create_loan(self, request):
        """Create a new employee loan"""
        serializer = EmployeeLoanSerializer(data=request.data)

        if serializer.is_valid():
            with transaction.atomic():
                loan = serializer.save()

                # Log the create action
                self.log_action(
                    request=request,
                    action='CREATE',
                    model_name='EmployeeLoan',
                    record_id=str(loan.id),
                    changes=serializer.data
                )

                return Response(serializer.data, status=status.HTTP_201_CREATED)
        return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)

    @action(detail=True, methods=['put'])
    def update_loan(self, request, pk=None):
        """Update an employee loan"""
        try:
            loan = get_object_or_404(EmployeeLoan, pk=pk)

            # Get old data for change tracking
            old_data = EmployeeLoanSerializer(loan).data

            if loan.status != 'PENDING':
                return Response(
                    {"error": "Only pending loans can be approved"},
                    status=status.HTTP_400_BAD_REQUEST
                )

            serializer = EmployeeLoanSerializer(loan, data=request.data)
            if serializer.is_valid():
                with transaction.atomic():
                    serializer.save()

                    # Get new data and compare for changes
                    new_data = serializer.data
                    changes = self._get_changes(old_data, new_data)

                    # Log the update action
                    self.log_action(
                        request=request,
                        action='UPDATE',
                        model_name='EmployeeLoan',
                        record_id=pk,
                        changes=changes
                    )

                    return Response(serializer.data)
            return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)
        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_404_NOT_FOUND)

    @action(detail=True, methods=['post'])
    def approve_loan(self, request, pk=None):
        """Approve a loan"""
        try:
            loan = get_object_or_404(EmployeeLoan, pk=pk)

            if loan.status != 'PENDING':
                return Response(
                    {"error": "Only pending loans can be approved"},
                    status=status.HTTP_400_BAD_REQUEST
                )

            # Get old data for change tracking
            old_data = EmployeeLoanSerializer(loan).data

            with transaction.atomic():
                loan.status = 'APPROVED'
                loan.approved_by = request.user.employee_profile if hasattr(request.user,
                                                                            'employee_profile') and request.user.employee_profile else None
                loan.approved_at = timezone.now()
                loan.save()

                # Get new data
                new_data = EmployeeLoanSerializer(loan).data
                changes = self._get_changes(old_data, new_data)

                # Log the update action
                self.log_action(
                    request=request,
                    action='UPDATE',
                    model_name='EmployeeLoan',
                    record_id=pk,
                    changes=changes
                )

                return Response(new_data)
        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_404_NOT_FOUND)

    @action(detail=True, methods=['post'])
    def reject_loan(self, request, pk=None):
        """Reject a loan"""
        try:
            loan = get_object_or_404(EmployeeLoan, pk=pk)

            if loan.status != 'PENDING':
                return Response(
                    {"error": "Only pending loans can be rejected"},
                    status=status.HTTP_400_BAD_REQUEST
                )

            # Get old data for change tracking
            old_data = EmployeeLoanSerializer(loan).data

            with transaction.atomic():
                loan.status = 'REJECTED'
                loan.remarks = request.data.get('remarks', loan.remarks)
                loan.save()

                # Get new data
                new_data = EmployeeLoanSerializer(loan).data
                changes = self._get_changes(old_data, new_data)

                # Log the update action
                self.log_action(
                    request=request,
                    action='UPDATE',
                    model_name='EmployeeLoan',
                    record_id=pk,
                    changes=changes
                )

                return Response(new_data)
        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_404_NOT_FOUND)

    @action(detail=True, methods=['post'])
    def activate_loan(self, request, pk=None):
        """Activate an approved loan"""
        try:
            loan = get_object_or_404(EmployeeLoan, pk=pk)

            if loan.status != 'APPROVED':
                return Response(
                    {"error": "Only approved loans can be activated"},
                    status=status.HTTP_400_BAD_REQUEST
                )

            # Get old data for change tracking
            old_data = EmployeeLoanSerializer(loan).data

            with transaction.atomic():
                loan.status = 'ACTIVE'
                loan.save()

                # Get new data
                new_data = EmployeeLoanSerializer(loan).data
                changes = self._get_changes(old_data, new_data)

                # Log the update action
                self.log_action(
                    request=request,
                    action='UPDATE',
                    model_name='EmployeeLoan',
                    record_id=pk,
                    changes=changes
                )

                return Response(new_data)
        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_404_NOT_FOUND)

    @action(detail=True, methods=['delete'])
    def delete_loan(self, request, pk=None):
        """Delete an employee loan"""
        try:
            loan = get_object_or_404(EmployeeLoan, pk=pk)

            # Check if loan has any repayments
            if loan.repayments.exists():
                return Response(
                    {"error": "Cannot delete loan with existing repayments"},
                    status=status.HTTP_400_BAD_REQUEST
                )

            # Only allow deletion of pending or rejected loans
            if loan.status not in ['PENDING', 'REJECTED']:
                return Response(
                    {"error": "Only pending or rejected loans can be deleted"},
                    status=status.HTTP_400_BAD_REQUEST
                )

            # Get data for logging before deleting
            loan_data = EmployeeLoanSerializer(loan).data

            with transaction.atomic():
                loan.delete()

                # Log the delete action
                self.log_action(
                    request=request,
                    action='DELETE',
                    model_name='EmployeeLoan',
                    record_id=pk,
                    changes=loan_data
                )

                return Response(status=status.HTTP_204_NO_CONTENT)
        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_404_NOT_FOUND)

    @action(detail=False, methods=['get'])
    def loan_summary(self, request):
        """Get loan summary statistics"""
        try:
            company_id = request.query_params.get('company_id')
            queryset = self.get_queryset(request)

            if company_id:
                queryset = queryset.filter(loan_type__company_id=company_id)

            summary_data = {
                'total_loans': queryset.count(),
                'active_loans': queryset.filter(status='ACTIVE').count(),
                'completed_loans': queryset.filter(status='COMPLETED').count(),
                'total_loan_amount': queryset.aggregate(
                    total=Sum('loan_amount'))['total'] or Decimal('0'),
                'total_outstanding': queryset.aggregate(
                    total=Sum('remaining_balance'))['total'] or Decimal('0'),
                'total_paid': queryset.aggregate(
                    total=Sum('total_paid'))['total'] or Decimal('0'),
            }

            serializer = LoanSummarySerializer(summary_data)

            # Log the read action
            self.log_action(
                request=request,
                action='READ',
                model_name='EmployeeLoan',
                record_id='summary'
            )

            return Response(serializer.data)
        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)