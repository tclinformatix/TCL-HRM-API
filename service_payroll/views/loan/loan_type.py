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


class LoanTypeViewSet(AuditLogMixin, viewsets.ViewSet):
    """
    ViewSet for managing loan types.
    """
    permission_classes = [IsAuthenticated]

    def get_queryset(self,request):
        companies,locations = PrivateUserData._get_user_company_and_location(request)
        return LoanType.objects.filter(company__in=companies)

    @require_permission(['loan-calculator','loan-reports','loan-types',
                         'employee-loans'],['view'])
    @action(detail=False, methods=['get'])
    def fetch_all(self, request):
        """Fetch all loan types"""
        queryset = self.get_queryset(request)
        serializer = LoanTypeSerializer(queryset, many=True)

        # Log the read action
        self.log_action(
            request=request,
            action='READ',
            model_name='LoanType',
            record_id='all'
        )

        return Response(serializer.data)

    @require_permission(['restricted'],['view'])
    @action(detail=True, methods=['get'])
    def fetch_loan_type(self, request, pk=None):
        """Fetch a single loan type"""
        try:
            loan_type = get_object_or_404(LoanType, pk=pk)
            serializer = LoanTypeSerializer(loan_type)

            # Log the read action
            self.log_action(
                request=request,
                action='READ',
                model_name='LoanType',
                record_id=pk
            )

            return Response(serializer.data)
        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_404_NOT_FOUND)

    @require_permission(['restricted'],['view'])
    @action(detail=False, methods=['get'])
    def fetch_by_company(self, request):
        """Fetch loan types by company"""
        company_id = request.query_params.get('company_id')
        if not company_id:
            return Response(
                {"error": "company_id parameter is required"},
                status=status.HTTP_400_BAD_REQUEST
            )

        try:
            queryset = LoanType.objects.filter(company_id=company_id, is_active=True)
            serializer = LoanTypeSerializer(queryset, many=True)

            # Log the read action
            self.log_action(
                request=request,
                action='READ',
                model_name='LoanType',
                record_id=f'company_{company_id}'
            )

            return Response(serializer.data)
        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_404_NOT_FOUND)

    @require_permission(['loan-types'],['create'])
    @action(detail=False, methods=['post'])
    def create_loan_type(self, request):
        """Create a new loan type"""
        serializer = LoanTypeSerializer(data=request.data)

        if serializer.is_valid():
            with transaction.atomic():
                loan_type = serializer.save()

                # Log the create action
                self.log_action(
                    request=request,
                    action='CREATE',
                    model_name='LoanType',
                    record_id=str(loan_type.id),
                    changes=serializer.data
                )

                return Response(serializer.data, status=status.HTTP_201_CREATED)
        return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)

    @require_permission(['loan-types'],['update'])
    @action(detail=True, methods=['put'])
    def update_loan_type(self, request, pk=None):
        """Update a loan type"""
        try:
            loan_type = get_object_or_404(LoanType, pk=pk)

            # Get old data for change tracking
            old_data = LoanTypeSerializer(loan_type).data

            serializer = LoanTypeSerializer(loan_type, data=request.data)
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
                        model_name='LoanType',
                        record_id=pk,
                        changes=changes
                    )

                    return Response(serializer.data)
            return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)
        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_404_NOT_FOUND)

    @require_permission(['loan-types'],['delete'])
    @action(detail=True, methods=['delete'])
    def delete_loan_type(self, request, pk=None):
        """Delete a loan type"""
        try:
            loan_type = get_object_or_404(LoanType, pk=pk)

            # Check if loan type is being used in any active loans
            active_loans = EmployeeLoan.objects.filter(
                loan_type=loan_type,
                status__in=['PENDING', 'APPROVED', 'ACTIVE']
            )
            if active_loans.exists():
                return Response(
                    {"error": "Cannot delete loan type that has active loans"},
                    status=status.HTTP_400_BAD_REQUEST
                )

            # Get data for logging before deleting
            loan_type_data = LoanTypeSerializer(loan_type).data

            with transaction.atomic():
                loan_type.delete()

                # Log the delete action
                self.log_action(
                    request=request,
                    action='DELETE',
                    model_name='LoanType',
                    record_id=pk,
                    changes=loan_type_data
                )

                return Response(status=status.HTTP_204_NO_CONTENT)
        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_404_NOT_FOUND)