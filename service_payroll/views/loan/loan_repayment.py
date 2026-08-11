from django.db import transaction
from django.shortcuts import get_object_or_404
from rest_framework import viewsets, status
from rest_framework.decorators import action
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from system_manager.utils.audit_log import AuditLogMixin
from service_payroll.serializers import *
from system_manager.utils.private_user_data import PrivateUserData
from manage_permissions.manage_permission_decorators import require_permission


class LoanRepaymentViewSet(AuditLogMixin, viewsets.ViewSet):
    """
    ViewSet for managing loan repayments.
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

    @require_permission(['loan-repayments'],['create'])
    @action(detail=False, methods=['post'])
    def create_repayment(self, request):
        """Create a new loan repayment"""
        serializer = LoanRepaymentSerializer(data=request.data)

        if serializer.is_valid():
            with transaction.atomic():
                repayment = serializer.save()

                # Update loan's total_paid and remaining_balance
                loan = repayment.loan
                loan.total_paid += repayment.amount_paid
                loan.remaining_balance = loan.loan_amount - loan.total_paid

                # Check if loan is fully paid
                if loan.remaining_balance <= 0:
                    loan.status = 'COMPLETED'
                    loan.remaining_balance = Decimal('0')

                loan.save()

                # Log the create action
                self.log_action(
                    request=request,
                    action='CREATE',
                    model_name='LoanRepayment',
                    record_id=str(repayment.id),
                    changes=serializer.data
                )

                return Response(serializer.data, status=status.HTTP_201_CREATED)
        return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)

    @require_permission(['restricted'],['view'])
    @action(detail=True, methods=['put'])
    def update_repayment(self, request, pk=None):
        """Update a loan repayment"""
        try:
            repayment = get_object_or_404(LoanRepayment, pk=pk)

            # Get old data for change tracking
            old_data = LoanRepaymentSerializer(repayment).data
            old_amount = repayment.amount_paid

            serializer = LoanRepaymentSerializer(repayment, data=request.data)
            if serializer.is_valid():
                with transaction.atomic():
                    # Calculate difference in payment amount
                    new_amount = serializer.validated_data['amount_paid']
                    amount_difference = new_amount - old_amount

                    # Update repayment
                    repayment = serializer.save()

                    # Update loan's total_paid and remaining_balance
                    loan = repayment.loan
                    loan.total_paid += amount_difference
                    loan.remaining_balance = loan.loan_amount - loan.total_paid

                    # Update loan status based on remaining balance
                    if loan.remaining_balance <= 0:
                        loan.status = 'COMPLETED'
                        loan.remaining_balance = Decimal('0')
                    elif loan.status == 'COMPLETED' and loan.remaining_balance > 0:
                        loan.status = 'ACTIVE'

                    loan.save()

                    # Get new data and compare for changes
                    new_data = LoanRepaymentSerializer(repayment).data
                    changes = self._get_changes(old_data, new_data)

                    # Log the update action
                    self.log_action(
                        request=request,
                        action='UPDATE',
                        model_name='LoanRepayment',
                        record_id=pk,
                        changes=changes
                    )

                    return Response(serializer.data)
            return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)
        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_404_NOT_FOUND)

    @require_permission(['restricted'],['view'])
    @action(detail=True, methods=['delete'])
    def delete_repayment(self, request, pk=None):
        """Delete a loan repayment"""
        try:
            repayment = get_object_or_404(LoanRepayment, pk=pk)

            # Get data for logging before deleting
            repayment_data = LoanRepaymentSerializer(repayment).data
            amount_paid = repayment.amount_paid

            with transaction.atomic():
                # Update loan's total_paid and remaining_balance
                loan = repayment.loan
                loan.total_paid -= amount_paid
                loan.remaining_balance = loan.loan_amount - loan.total_paid

                # Update loan status if needed
                if loan.status == 'COMPLETED' and loan.remaining_balance > 0:
                    loan.status = 'ACTIVE'

                loan.save()

                # Delete repayment
                repayment.delete()

                # Log the delete action
                self.log_action(
                    request=request,
                    action='DELETE',
                    model_name='LoanRepayment',
                    record_id=pk,
                    changes=repayment_data
                )

                return Response(status=status.HTTP_204_NO_CONTENT)
        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_404_NOT_FOUND)