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


class SalaryAdvanceViewSet(AuditLogMixin, viewsets.ViewSet):
    """
    ViewSet for managing salary advances with full CRUD operations and audit logging.
    """
    permission_classes = [IsAuthenticated]

    def get_queryset(self,request):
        companies,locations = PrivateUserData._get_user_company_and_location(request)
        return SalaryAdvance.objects.filter(employee__employee_company__in=companies,employee__employee_working_location__in=locations).select_related(
            'employee', 'recovery_start_period', 'approved_by'
        ).all()

    @action(detail=False, methods=['get'])
    def fetch_all(self, request):
        """Fetch all salary advances with optional filtering"""
        queryset = self.get_queryset(request)

        # Apply filters
        status_filter = request.query_params.get('status')
        employee_id = request.query_params.get('employee_id')
        start_date = request.query_params.get('start_date')
        end_date = request.query_params.get('end_date')

        if status_filter:
            queryset = queryset.filter(status=status_filter)

        if employee_id:
            queryset = queryset.filter(employee__employee_id=employee_id)

        if start_date:
            queryset = queryset.filter(advance_date__gte=start_date)

        if end_date:
            queryset = queryset.filter(advance_date__lte=end_date)

        # Order by most recent first
        queryset = queryset.order_by('-advance_date', '-created_at')

        serializer = SalaryAdvanceListSerializer(queryset, many=True)

        # Log the read action
        self.log_action(
            request=request,
            action='READ',
            model_name='SalaryAdvance',
            record_id='all'
        )

        return Response(serializer.data)

    @action(detail=True, methods=['get'])
    def fetch_advance(self, request, pk=None):
        """Fetch a single salary advance by ID"""
        try:
            advance = get_object_or_404(SalaryAdvance, pk=pk)
            serializer = SalaryAdvanceSerializer(advance)

            # Log the read action
            self.log_action(
                request=request,
                action='READ',
                model_name='SalaryAdvance',
                record_id=str(pk)
            )

            return Response(serializer.data)
        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_404_NOT_FOUND)

    @action(detail=False, methods=['get'])
    def fetch_by_employee(self, request):
        """Fetch salary advances for a specific employee"""
        employee_id = request.query_params.get('employee_id')
        if not employee_id:
            return Response(
                {"error": "employee_id parameter is required"},
                status=status.HTTP_400_BAD_REQUEST
            )

        try:
            employee = get_object_or_404(EmployeeBasicInformation, employee_id=employee_id)
            queryset = self.get_queryset(request).filter(employee=employee)
            serializer = SalaryAdvanceListSerializer(queryset, many=True)

            # Log the read action
            self.log_action(
                request=request,
                action='READ',
                model_name='SalaryAdvance',
                record_id=f'employee_{employee_id}'
            )

            return Response(serializer.data)
        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_404_NOT_FOUND)

    @action(detail=False, methods=['post'])
    def create_advance(self, request):
        """Create a new salary advance"""
        serializer = SalaryAdvanceSerializer(data=request.data)

        if serializer.is_valid():
            try:
                with transaction.atomic():
                    # Additional validation before creating
                    employee = serializer.validated_data['employee']
                    advance_amount = serializer.validated_data['advance_amount']

                    # Check if employee has any pending advances
                    pending_advances = SalaryAdvance.objects.filter(
                        employee=employee,
                        status__in=['PENDING', 'APPROVED', 'PAID']
                    ).exists()

                    if pending_advances:
                        return Response(
                            {
                                "error": "Employee has pending salary advances. Complete existing advances before requesting new ones."},
                            status=status.HTTP_400_BAD_REQUEST
                        )

                    advance = serializer.save()

                    # Log the create action
                    self.log_action(
                        request=request,
                        action='CREATE',
                        model_name='SalaryAdvance',
                        record_id=str(advance.id),
                        changes=serializer.data
                    )

                    return Response(serializer.data, status=status.HTTP_201_CREATED)
            except Exception as e:
                return Response({"error": str(e)}, status=status.HTTP_400_BAD_REQUEST)

        return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)

    @action(detail=True, methods=['put'])
    def update_advance(self, request, pk=None):
        """Update a salary advance"""
        try:
            advance = get_object_or_404(SalaryAdvance, pk=pk)

            # Check if advance can be updated
            if advance.status != 'PENDING':
                return Response(
                    {"error": f"Cannot update advance with status '{advance.status}'"},
                    status=status.HTTP_400_BAD_REQUEST
                )

            # Get old data for change tracking
            old_data = SalaryAdvanceSerializer(advance).data

            serializer = SalaryAdvanceSerializer(advance, data=request.data, partial=True)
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
                        model_name='SalaryAdvance',
                        record_id=str(pk),
                        changes=changes
                    )

                    return Response(serializer.data)
            return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)
        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_404_NOT_FOUND)

    @action(detail=True, methods=['delete'])
    def delete_advance(self, request, pk=None):
        """Delete a salary advance (only if pending)"""
        try:
            advance = get_object_or_404(SalaryAdvance, pk=pk)

            # Only allow deletion of pending advances
            if advance.status != 'PENDING':
                return Response(
                    {
                        "error": f"Cannot delete advance with status '{advance.status}'. Only pending advances can be deleted."},
                    status=status.HTTP_400_BAD_REQUEST
                )

            # Get data for logging before deleting
            advance_data = SalaryAdvanceSerializer(advance).data

            with transaction.atomic():
                advance.delete()

                # Log the delete action
                self.log_action(
                    request=request,
                    action='DELETE',
                    model_name='SalaryAdvance',
                    record_id=str(pk),
                    changes=advance_data
                )

                return Response(status=status.HTTP_204_NO_CONTENT)
        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_404_NOT_FOUND)

    @action(detail=True, methods=['post'])
    def approve_advance(self, request, pk=None):
        """Approve a salary advance"""
        try:
            advance = get_object_or_404(SalaryAdvance, pk=pk)

            # Check if advance can be approved
            if advance.status != 'PENDING':
                return Response(
                    {"error": f"Cannot approve advance with status '{advance.status}'"},
                    status=status.HTTP_400_BAD_REQUEST
                )

            # Prepare approval data
            approval_data = request.data.copy()
            approval_data['status'] = 'APPROVED'

            old_data = SalaryAdvanceSerializer(advance).data

            serializer = SalaryAdvanceApprovalSerializer(advance, data=approval_data, partial=True)
            if serializer.is_valid():
                with transaction.atomic():
                    serializer.save()

                    new_data = SalaryAdvanceSerializer(advance).data
                    changes = self._get_changes(old_data, new_data)

                    # Log the approval action
                    self.log_action(
                        request=request,
                        action='UPDATE',
                        model_name='SalaryAdvance',
                        record_id=str(pk),
                        changes=changes
                    )

                    return Response(SalaryAdvanceSerializer(advance).data)
            return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)
        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_404_NOT_FOUND)

    @action(detail=True, methods=['post'])
    def reject_advance(self, request, pk=None):
        """Reject a salary advance"""
        try:
            advance = get_object_or_404(SalaryAdvance, pk=pk)

            # Check if advance can be rejected
            if advance.status != 'PENDING':
                return Response(
                    {"error": f"Cannot reject advance with status '{advance.status}'"},
                    status=status.HTTP_400_BAD_REQUEST
                )

            # Prepare rejection data
            rejection_data = request.data.copy()
            rejection_data['status'] = 'REJECTED'

            old_data = SalaryAdvanceSerializer(advance).data

            serializer = SalaryAdvanceApprovalSerializer(advance, data=rejection_data, partial=True)
            if serializer.is_valid():
                with transaction.atomic():
                    serializer.save()

                    new_data = SalaryAdvanceSerializer(advance).data
                    changes = self._get_changes(old_data, new_data)

                    # Log the rejection action
                    self.log_action(
                        request=request,
                        action='UPDATE',
                        model_name='SalaryAdvance',
                        record_id=str(pk),
                        changes=changes
                    )

                    return Response(SalaryAdvanceSerializer(advance).data)
            return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)
        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_404_NOT_FOUND)

    @action(detail=True, methods=['post'])
    def mark_paid(self, request, pk=None):
        """Mark a salary advance as paid"""
        try:
            advance = get_object_or_404(SalaryAdvance, pk=pk)

            # Check if advance can be marked as paid
            if advance.status != 'APPROVED':
                return Response(
                    {
                        "error": f"Cannot mark advance as paid with status '{advance.status}'. Only approved advances can be marked as paid."},
                    status=status.HTTP_400_BAD_REQUEST
                )

            old_data = SalaryAdvanceSerializer(advance).data

            with transaction.atomic():
                advance.status = 'PAID'
                advance.save()

                new_data = SalaryAdvanceSerializer(advance).data
                changes = self._get_changes(old_data, new_data)

                # Log the status change
                self.log_action(
                    request=request,
                    action='UPDATE',
                    model_name='SalaryAdvance',
                    record_id=str(pk),
                    changes=changes
                )

                return Response(SalaryAdvanceSerializer(advance).data)
        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_404_NOT_FOUND)

    @action(detail=True, methods=['post'])
    def record_recovery(self, request, pk=None):
        """Record recovery of salary advance"""
        try:
            advance = get_object_or_404(SalaryAdvance, pk=pk)

            # Check if advance can have recovery recorded
            if advance.status not in ['PAID']:
                return Response(
                    {
                        "error": f"Cannot record recovery for advance with status '{advance.status}'. Only paid advances can have recovery recorded."},
                    status=status.HTTP_400_BAD_REQUEST
                )

            old_data = SalaryAdvanceSerializer(advance).data

            serializer = SalaryAdvanceRecoverySerializer(advance, data=request.data, partial=True)
            if serializer.is_valid():
                with transaction.atomic():
                    serializer.save()

                    new_data = SalaryAdvanceSerializer(advance).data
                    changes = self._get_changes(old_data, new_data)

                    # Log the recovery action
                    self.log_action(
                        request=request,
                        action='UPDATE',
                        model_name='SalaryAdvance',
                        record_id=str(pk),
                        changes=changes
                    )

                    return Response(SalaryAdvanceSerializer(advance).data)
            return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)
        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_404_NOT_FOUND)

    @action(detail=False, methods=['get'])
    def get_statistics(self, request):
        """Get salary advance statistics"""
        try:
            # Get filter parameters
            employee_id = request.query_params.get('employee_id')
            start_date = request.query_params.get('start_date')
            end_date = request.query_params.get('end_date')

            queryset = SalaryAdvance.objects.all()

            if employee_id:
                queryset = queryset.filter(employee__employee_id=employee_id)

            if start_date:
                queryset = queryset.filter(advance_date__gte=start_date)

            if end_date:
                queryset = queryset.filter(advance_date__lte=end_date)

            # Calculate statistics
            total_advances = queryset.count()
            pending_advances = queryset.filter(status='PENDING').count()
            approved_advances = queryset.filter(status='APPROVED').count()
            paid_advances = queryset.filter(status='PAID').count()
            recovered_advances = queryset.filter(status='RECOVERED').count()
            rejected_advances = queryset.filter(status='REJECTED').count()

            total_advance_amount = queryset.aggregate(
                total=Sum('advance_amount')
            )['total'] or 0

            total_recovered_amount = queryset.aggregate(
                total=Sum('total_recovered')
            )['total'] or 0

            total_outstanding = queryset.filter(
                status__in=['PAID']
            ).aggregate(
                total=Sum('remaining_balance')
            )['total'] or 0

            statistics = {
                'total_advances': total_advances,
                'status_breakdown': {
                    'pending': pending_advances,
                    'approved': approved_advances,
                    'paid': paid_advances,
                    'recovered': recovered_advances,
                    'rejected': rejected_advances,
                },
                'financial_summary': {
                    'total_advance_amount': float(total_advance_amount),
                    'total_recovered_amount': float(total_recovered_amount),
                    'total_outstanding': float(total_outstanding),
                }
            }

            # Log the read action
            self.log_action(
                request=request,
                action='READ',
                model_name='SalaryAdvance',
                record_id='statistics'
            )

            return Response(statistics)
        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)

    @action(detail=False, methods=['get'])
    def pending_recoveries(self, request):
        """Get advances that have pending recoveries"""
        try:
            # Get advances that are paid but not fully recovered
            queryset = SalaryAdvance.objects.filter(
                status='PAID',
                remaining_balance__gt=0
            ).select_related('employee', 'recovery_start_period')

            # Apply filters
            employee_id = request.query_params.get('employee_id')
            if employee_id:
                queryset = queryset.filter(employee__employee_id=employee_id)

            serializer = SalaryAdvanceListSerializer(queryset, many=True)

            # Log the read action
            self.log_action(
                request=request,
                action='READ',
                model_name='SalaryAdvance',
                record_id='pending_recoveries'
            )

            return Response(serializer.data)
        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)
        

    @action(detail=False, methods=['get'])
    def advance_salary_table(self, request):

        try:
            company_id = request.query_params.get('company_id')
            employee_id = request.query_params.get('employee_id')
            
            if not company_id:
                return Response(
                    {"error": "company_id parameter is required"},
                    status=status.HTTP_400_BAD_REQUEST
                )
            
            queryset = SalaryAdvance.objects.filter(
                employee__employee_company_id=company_id
            ).select_related('employee', 'recovery_start_period')
            
            # Apply employee filter if provided
            if employee_id:
                queryset = queryset.filter(employee__employee_id=employee_id)
            
            # Check if any data exists
            if not queryset.exists():
                return Response({
                    'message': 'No salary advance data found for the specified criteria',
                    'company_id': company_id,
                    'employee_id': employee_id,
                    'advance_data': []
                })
            
            # Build tabular data
            advance_data = []
            
            for advance in queryset.order_by('-advance_date'):
                # Determine repayment status based on amounts and status
                if advance.status == 'RECOVERED':
                    repayment_status = 'Fully Recovered'
                elif advance.status == 'PAID' and advance.remaining_balance > 0:
                    repayment_status = f'Partially Recovered ({advance.total_recovered}/{advance.advance_amount})'
                elif advance.status == 'PAID' and advance.remaining_balance == 0:
                    repayment_status = 'Fully Recovered'
                elif advance.status == 'APPROVED':
                    repayment_status = 'Approved - Not Paid'
                elif advance.status == 'PENDING':
                    repayment_status = 'Pending Approval'
                elif advance.status == 'REJECTED':
                    repayment_status = 'Rejected'
                elif advance.status == 'CANCELLED':
                    repayment_status = 'Cancelled'
                else:
                    repayment_status = advance.status
                
                # Calculate recovery percentage
                recovery_percentage = (advance.total_recovered / advance.advance_amount * 100) if advance.advance_amount > 0 else 0
                
                advance_data.append({
                    'advance_id': advance.id,
                    'employee_id': advance.employee.employee_id,
                    'employee_name': advance.employee.employee_full_name(),
                    'department': advance.employee.employee_department.name if advance.employee.employee_department else None,
                    'amount_taken': advance.advance_amount,
                    'advance_date': advance.advance_date,
                    'repayment_status': repayment_status,
                    'status': advance.status,
                    'status_display': advance.get_status_display(),
                    'total_recovered': advance.total_recovered,
                    'remaining_balance': advance.remaining_balance,
                    'recovery_percentage': round(recovery_percentage, 2),
                    'recovery_installments': advance.recovery_installments,
                    'installment_amount': advance.installment_amount,
                    'recovery_start_period': advance.recovery_start_period.period_name if advance.recovery_start_period else None,
                    'approved_by': advance.approved_by.employee_full_name() if advance.approved_by else None,
                    'approved_at': advance.approved_at,
                    'reason': advance.reason
                })
            
            # Calculate summary statistics
            total_advances = queryset.count()
            total_amount_taken = queryset.aggregate(Sum('advance_amount'))['advance_amount__sum'] or 0
            total_recovered = queryset.aggregate(Sum('total_recovered'))['total_recovered__sum'] or 0
            total_outstanding = queryset.aggregate(Sum('remaining_balance'))['remaining_balance__sum'] or 0
            
            # Status breakdown
            status_breakdown = {}
            for status_choice in SalaryAdvance.STATUS_CHOICES:
                status_code = status_choice[0]
                status_name = status_choice[1]
                count = queryset.filter(status=status_code).count()
                status_breakdown[status_code] = {
                    'name': status_name,
                    'count': count
                }
            
            response_data = {
                'filters': {
                    'company_id': company_id,
                    'company_name':Company.objects.get(pk=company_id).name,
                    'employee_id': employee_id,
                    'employee_name': EmployeeBasicInformation.objects.filter(employee_id=employee_id).first().employee_full_name() if EmployeeBasicInformation.objects.filter(employee_id=employee_id).exists() else ''
                },
                'summary': {
                    'total_advances': total_advances,
                    'total_amount_taken': total_amount_taken,
                    'total_recovered': total_recovered,
                    'total_outstanding': total_outstanding,
                    'recovery_rate': round((total_recovered / total_amount_taken * 100), 2) if total_amount_taken > 0 else 0,
                    'status_breakdown': status_breakdown
                },
                'advance_data': advance_data
            }
            
            # Log the read action
            self.log_action(
                request=request,
                action='READ',
                model_name='SalaryAdvance',
                record_id=f'table_company_{company_id}_employee_{employee_id or "all"}'
            )
            
            return Response(response_data)
            
        except Exception as e:
            return Response(
                {"error": str(e)},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )