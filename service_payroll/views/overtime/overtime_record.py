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


class OvertimeRecordViewSet(AuditLogMixin, viewsets.ViewSet):
    """
    ViewSet for managing overtime records.
    """
    permission_classes = [IsAuthenticated]

    def get_queryset(self,request):
        companies,locations = PrivateUserData._get_user_company_and_location(request)
        return OvertimeRecord.objects.filter(employee__employee_company__in=companies,employee__employee_working_location__in=locations).select_related(
            'employee', 'overtime_type', 'pay_period', 'approved_by'
        ).all()

    @require_permission(['overtime-records'],['view'])
    @action(detail=False, methods=['get'])
    def fetch_all(self, request):
        """Fetch all overtime records with filtering options"""
        queryset = self.get_queryset(request)

        # Filter by employee
        employee_id = request.query_params.get('employee_id')
        if employee_id:
            queryset = queryset.filter(employee__employee_id=employee_id)

        # Filter by company
        company_id = request.query_params.get('company_id')
        if company_id:
            queryset = queryset.filter(overtime_type__company_id=company_id)

        # Filter by overtime type
        overtime_type_id = request.query_params.get('overtime_type_id')
        if overtime_type_id:
            queryset = queryset.filter(overtime_type_id=overtime_type_id)

        # Filter by status
        status_filter = request.query_params.get('status')
        if status_filter:
            queryset = queryset.filter(status=status_filter)

        # Filter by pay period
        pay_period_id = request.query_params.get('pay_period_id')
        if pay_period_id:
            queryset = queryset.filter(pay_period_id=pay_period_id)

        # Filter by date range
        start_date = request.query_params.get('start_date')
        end_date = request.query_params.get('end_date')
        if start_date:
            queryset = queryset.filter(overtime_date__gte=start_date)
        if end_date:
            queryset = queryset.filter(overtime_date__lte=end_date)

        # Use list serializer for better performance
        use_detailed = request.query_params.get('detailed', 'false').lower() == 'true'
        if use_detailed:
            serializer = OvertimeRecordSerializer(queryset, many=True)
        else:
            serializer = OvertimeRecordListSerializer(queryset, many=True)

        # Log the read action
        self.log_action(
            request=request,
            action='READ',
            model_name='OvertimeRecord',
            record_id='all'
        )

        return Response(serializer.data)

    @require_permission(['overtime-records'],['view'])
    @action(detail=True, methods=['get'])
    def fetch_overtime_record(self, request, pk=None):
        """Fetch a single overtime record"""
        try:
            overtime_record = get_object_or_404(
                self.get_queryset(request),
                pk=pk
            )
            serializer = OvertimeRecordSerializer(overtime_record)

            # Log the read action
            self.log_action(
                request=request,
                action='READ',
                model_name='OvertimeRecord',
                record_id=pk
            )

            return Response(serializer.data)
        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_404_NOT_FOUND)

    @require_permission(['overtime-records'],['create'])
    @action(detail=False, methods=['post'])
    def create_overtime_record(self, request):
        """Create a new overtime record"""
        serializer = OvertimeRecordSerializer(data=request.data)

        if serializer.is_valid():
            with transaction.atomic():
                overtime_record = serializer.save()
                # Log the create action
                self.log_action(
                    request=request,
                    action='CREATE',
                    model_name='OvertimeRecord',
                    record_id=overtime_record.pk,
                    changes=serializer.data
                )

                return Response(serializer.data, status=status.HTTP_201_CREATED)
        return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)

    @require_permission(['overtime-records'],['update'])
    @action(detail=True, methods=['put'])
    def update_overtime_record(self, request, pk=None):
        """Update an overtime record"""
        try:
            overtime_record = get_object_or_404(OvertimeRecord, pk=pk)

            # Check if record can be updated
            if overtime_record.status == 'PAID':
                return Response(
                    {"error": "Cannot update paid overtime records."},
                    status=status.HTTP_400_BAD_REQUEST
                )

            # Get old data for change tracking
            old_data = OvertimeRecordSerializer(overtime_record).data

            serializer = OvertimeRecordSerializer(overtime_record, data=request.data)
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
                        model_name='OvertimeRecord',
                        record_id=pk,
                        changes=changes
                    )

                    return Response(serializer.data)
            return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)
        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_404_NOT_FOUND)

    @require_permission(['overtime-records'],['delete'])
    @action(detail=True, methods=['delete'])
    def delete_overtime_record(self, request, pk=None):
        """Delete an overtime record"""
        overtime_record = get_object_or_404(OvertimeRecord, pk=pk)

        # Check if record can be deleted
        if overtime_record.status in ['APPROVED', 'PAID']:
            return Response(
                {"error": "Cannot delete approved or paid overtime records."},
                status=status.HTTP_400_BAD_REQUEST
            )

        # Get data for logging before deleting
        overtime_record_data = OvertimeRecordSerializer(overtime_record).data

        with transaction.atomic():
            overtime_record.delete()

            # Log the delete action
            self.log_action(
                request=request,
                action='DELETE',
                model_name='OvertimeRecord',
                record_id=pk,
                changes=overtime_record_data
            )

        return Response(status=status.HTTP_204_NO_CONTENT)

    @require_permission(['overtime-records'],['approve'])
    @action(detail=True, methods=['patch'])
    def approve_overtime(self, request, pk=None):
        """Approve or reject an overtime record"""
        overtime_record = get_object_or_404(OvertimeRecord, pk=pk)

        # Check if record can be approved
        if overtime_record.status != 'PENDING':
            return Response(
                {"error": "Only pending overtime records can be approved/rejected."},
                status=status.HTTP_400_BAD_REQUEST
            )

        # Get old data for change tracking
        old_data = OvertimeRecordSerializer(overtime_record).data

        # Add approved_by to request data
        approval_data = request.data.copy()
        if hasattr(request.user, 'employee_profile') and request.user.employee_profile:
            approval_data['approved_by'] = request.user.employee_profile.pk
        else:
            approval_data['approved_by'] = None

        serializer = OvertimeRecordApprovalSerializer(overtime_record, data=approval_data, partial=True)
        if serializer.is_valid():
            with transaction.atomic():
                serializer.save()

                # Get new data and compare for changes
                new_data = OvertimeRecordSerializer(overtime_record).data
                changes = self._get_changes(old_data, new_data)

                # Log the update action
                self.log_action(
                    request=request,
                    action='UPDATE',
                    model_name='OvertimeRecord',
                    record_id=pk,
                    changes=changes
                )

                return Response(OvertimeRecordSerializer(overtime_record).data)
        return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)

    @require_permission(['restricted'],['view'])
    @action(detail=False, methods=['get'])
    def pending_approvals(self, request):
        """Get overtime records pending approval"""
        queryset = self.get_queryset(request).filter(status='PENDING')

        # Filter by company if user has company context
        company_id = request.query_params.get('company_id')
        if company_id:
            queryset = queryset.filter(overtime_type__company_id=company_id)

        serializer = OvertimeRecordListSerializer(queryset, many=True)

        # Log the read action
        self.log_action(
            request=request,
            action='READ',
            model_name='OvertimeRecord',
            record_id='pending_approvals'
        )

        return Response(serializer.data)

    @require_permission(['restricted'],['view'])
    @action(detail=False, methods=['get'])
    def employee_overtime_summary(self, request):
        """Get overtime summary for an employee"""
        employee_id = request.query_params.get('employee_id')
        if not employee_id:
            return Response(
                {"error": "employee_id parameter is required."},
                status=status.HTTP_400_BAD_REQUEST
            )

        queryset = self.get_queryset(request).filter(employee__employee_id=employee_id)

        # Filter by date range if provided
        start_date = request.query_params.get('start_date')
        end_date = request.query_params.get('end_date')
        if start_date:
            queryset = queryset.filter(overtime_date__gte=start_date)
        if end_date:
            queryset = queryset.filter(overtime_date__lte=end_date)

        # Calculate summary
        total_records = queryset.count()
        total_hours = sum(record.hours_worked for record in queryset)
        total_amount = sum(record.total_amount for record in queryset)

        summary = {
            'employee_id': employee_id,
            'total_records': total_records,
            'total_hours': total_hours,
            'total_amount': total_amount,
            'status_breakdown': {
                'pending': queryset.filter(status='PENDING').count(),
                'approved': queryset.filter(status='APPROVED').count(),
                'rejected': queryset.filter(status='REJECTED').count(),
                'paid': queryset.filter(status='PAID').count(),
            }
        }

        # Log the read action
        self.log_action(
            request=request,
            action='READ',
            model_name='OvertimeRecord',
            record_id=f'employee_summary_{employee_id}'
        )

        return Response(summary)