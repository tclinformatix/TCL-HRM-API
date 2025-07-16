from django.db import transaction
from django.shortcuts import get_object_or_404
from rest_framework import viewsets, status
from rest_framework.decorators import action
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from service_payroll.audit_utils import AuditLogMixin
from service_payroll.serializers import *
from system_manager.utils import PrivateUserData


class BonusRecordViewSet(AuditLogMixin, viewsets.ViewSet):
    """
    ViewSet for managing bonus records.
    """
    permission_classes = [IsAuthenticated]

    def get_queryset(self,request):
        companies,locations = PrivateUserData._get_user_company_and_location(request)
        return BonusRecord.objects.filter(employee__employee_company__in=companies,employee__employee_working_location__in=locations)

    @action(detail=False, methods=['get'])
    def fetch_all(self, request):
        """Fetch all bonus records"""
        queryset = self.get_queryset(request).select_related('employee', 'bonus_type', 'bonus_type__company')
        serializer = BonusRecordListSerializer(queryset, many=True)

        # Log the read action
        self.log_action(
            request=request,
            action='READ',
            model_name='BonusRecord',
            record_id='all'
        )

        return Response(serializer.data)

    @action(detail=True, methods=['get'])
    def fetch_bonus_record(self, request, pk=None):
        """Fetch a single bonus record"""
        try:
            bonus_record = get_object_or_404(BonusRecord, pk=pk)
            serializer = BonusRecordSerializer(bonus_record)

            # Log the read action
            self.log_action(
                request=request,
                action='READ',
                model_name='BonusRecord',
                record_id=str(pk)
            )

            return Response(serializer.data)
        except Exception as e:
            return Response({"error": "Bonus record not found"}, status=status.HTTP_404_NOT_FOUND)

    @action(detail=False, methods=['get'])
    def fetch_by_employee(self, request):
        """Fetch bonus records by employee"""
        employee_id = request.query_params.get('employee_id')
        if not employee_id:
            return Response({"error": "employee_id parameter is required"}, status=status.HTTP_400_BAD_REQUEST)

        try:
            queryset = BonusRecord.objects.filter(employee__employee_id=employee_id).select_related(
                'employee', 'bonus_type', 'bonus_type__company'
            )
            serializer = BonusRecordListSerializer(queryset, many=True)

            # Log the read action
            self.log_action(
                request=request,
                action='READ',
                model_name='BonusRecord',
                record_id=f'employee_{employee_id}'
            )

            return Response(serializer.data)
        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_400_BAD_REQUEST)

    @action(detail=False, methods=['get'])
    def fetch_by_status(self, request):
        """Fetch bonus records by status"""
        status_filter = request.query_params.get('status')
        if not status_filter:
            return Response({"error": "status parameter is required"}, status=status.HTTP_400_BAD_REQUEST)

        try:
            queryset = BonusRecord.objects.filter(status=status_filter).select_related(
                'employee', 'bonus_type', 'bonus_type__company'
            )
            serializer = BonusRecordListSerializer(queryset, many=True)

            # Log the read action
            self.log_action(
                request=request,
                action='READ',
                model_name='BonusRecord',
                record_id=f'status_{status_filter}'
            )

            return Response(serializer.data)
        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_400_BAD_REQUEST)

    @action(detail=False, methods=['get'])
    def fetch_pending_approvals(self, request):
        """Fetch bonus records pending approval"""
        queryset = BonusRecord.objects.filter(status='PENDING').select_related(
            'employee', 'bonus_type', 'bonus_type__company'
        )
        serializer = BonusRecordListSerializer(queryset, many=True)

        # Log the read action
        self.log_action(
            request=request,
            action='READ',
            model_name='BonusRecord',
            record_id='pending_approvals'
        )

        return Response(serializer.data)

    @action(detail=False, methods=['post'])
    def create_bonus_record(self, request):
        """Create a new bonus record"""
        serializer = BonusRecordSerializer(data=request.data)

        if serializer.is_valid():
            try:
                with transaction.atomic():
                    bonus_record = serializer.save()

                    # Log the create action
                    self.log_action(
                        request=request,
                        action='CREATE',
                        model_name='BonusRecord',
                        record_id=str(bonus_record.id),
                        changes=serializer.data
                    )

                    return Response(serializer.data, status=status.HTTP_201_CREATED)
            except Exception as e:
                return Response({"error": str(e)}, status=status.HTTP_400_BAD_REQUEST)

        return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)

    @action(detail=True, methods=['put'])
    def update_bonus_record(self, request, pk=None):
        """Update a bonus record"""
        try:
            bonus_record = get_object_or_404(BonusRecord, pk=pk)

            # Check if record can be updated
            if bonus_record.status in ['PAID']:
                return Response(
                    {"error": "Cannot update bonus record that has been paid"},
                    status=status.HTTP_400_BAD_REQUEST
                )

            # Get old data for change tracking
            old_data = BonusRecordSerializer(bonus_record).data

            serializer = BonusRecordSerializer(bonus_record, data=request.data)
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
                        model_name='BonusRecord',
                        record_id=str(pk),
                        changes=changes
                    )

                    return Response(serializer.data)
            return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)
        except Exception as e:
            return Response({"error": "Bonus record not found"}, status=status.HTTP_404_NOT_FOUND)

    @action(detail=True, methods=['patch'])
    def approve_bonus(self, request, pk=None):
        """Approve a bonus record"""
        try:
            bonus_record = get_object_or_404(BonusRecord, pk=pk)

            if bonus_record.status != 'PENDING':
                return Response(
                    {"error": f"Cannot approve bonus record with status '{bonus_record.status}'"},
                    status=status.HTTP_400_BAD_REQUEST
                )

            # Get current user's employee profile
            user_employee = getattr(request.user, 'employee_profile', None)
            if not user_employee:
                return Response(
                    {"error": "User must have an employee profile to approve bonuses"},
                    status=status.HTTP_400_BAD_REQUEST
                )

            serializer = BonusRecordApprovalSerializer(
                data={'status': 'APPROVED', 'remarks': request.data.get('remarks', '')})
            if serializer.is_valid():
                with transaction.atomic():
                    old_status = bonus_record.status
                    bonus_record.status = 'APPROVED'
                    bonus_record.approved_by = user_employee
                    bonus_record.approved_at = timezone.now()
                    bonus_record.remarks = serializer.validated_data.get('remarks', bonus_record.remarks)
                    bonus_record.save()

                    # Log the update action
                    self.log_action(
                        request=request,
                        action='UPDATE',
                        model_name='BonusRecord',
                        record_id=str(pk),
                        changes={
                            'status': {'old': old_status, 'new': 'APPROVED'},
                            'approved_by': user_employee.employee_id,
                            'approved_at': bonus_record.approved_at.isoformat(),
                            'action': 'APPROVED'
                        }
                    )

                    return Response({
                        'id': bonus_record.id,
                        'status': bonus_record.status,
                        'approved_by': user_employee.employee_id,
                        'approved_at': bonus_record.approved_at,
                        'message': 'Bonus record approved successfully'
                    })
            return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)
        except Exception as e:
            return Response({"error": "Bonus record not found"}, status=status.HTTP_404_NOT_FOUND)

    @action(detail=True, methods=['patch'])
    def reject_bonus(self, request, pk=None):
        """Reject a bonus record"""
        try:
            bonus_record = get_object_or_404(BonusRecord, pk=pk)

            if bonus_record.status != 'PENDING':
                return Response(
                    {"error": f"Cannot reject bonus record with status '{bonus_record.status}'"},
                    status=status.HTTP_400_BAD_REQUEST
                )

            # Get current user's employee profile
            user_employee = getattr(request.user, 'employee_profile', None)
            if not user_employee:
                return Response(
                    {"error": "User must have an employee profile to reject bonuses"},
                    status=status.HTTP_400_BAD_REQUEST
                )

            serializer = BonusRecordApprovalSerializer(
                data={'status': 'REJECTED', 'remarks': request.data.get('remarks', '')})
            if serializer.is_valid():
                with transaction.atomic():
                    old_status = bonus_record.status
                    bonus_record.status = 'REJECTED'
                    bonus_record.approved_by = user_employee
                    bonus_record.approved_at = timezone.now()
                    bonus_record.remarks = serializer.validated_data.get('remarks', bonus_record.remarks)
                    bonus_record.save()

                    # Log the update action
                    self.log_action(
                        request=request,
                        action='UPDATE',
                        model_name='BonusRecord',
                        record_id=str(pk),
                        changes={
                            'status': {'old': old_status, 'new': 'REJECTED'},
                            'approved_by': user_employee.employee_id,
                            'approved_at': bonus_record.approved_at.isoformat(),
                            'action': 'REJECTED'
                        }
                    )

                    return Response({
                        'id': bonus_record.id,
                        'status': bonus_record.status,
                        'approved_by': user_employee.employee_id,
                        'approved_at': bonus_record.approved_at,
                        'message': 'Bonus record rejected successfully'
                    })
            return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)
        except Exception as e:
            return Response({"error": "Bonus record not found"}, status=status.HTTP_404_NOT_FOUND)

    @action(detail=True, methods=['patch'])
    def mark_as_paid(self, request, pk=None):
        """Mark bonus record as paid"""
        try:
            bonus_record = get_object_or_404(BonusRecord, pk=pk)

            if bonus_record.status != 'APPROVED':
                return Response(
                    {
                        "error": f"Cannot mark bonus record as paid with status '{bonus_record.status}'. Must be approved first."},
                    status=status.HTTP_400_BAD_REQUEST
                )

            with transaction.atomic():
                old_status = bonus_record.status
                bonus_record.status = 'PAID'
                bonus_record.save()

                # Log the update action
                self.log_action(
                    request=request,
                    action='UPDATE',
                    model_name='BonusRecord',
                    record_id=str(pk),
                    changes={
                        'status': {'old': old_status, 'new': 'PAID'},
                        'action': 'MARKED_AS_PAID'
                    }
                )

                return Response({
                    'id': bonus_record.id,
                    'status': bonus_record.status,
                    'message': 'Bonus record marked as paid successfully'
                })
        except Exception as e:
            return Response({"error": "Bonus record not found"}, status=status.HTTP_404_NOT_FOUND)

    @action(detail=True, methods=['delete'])
    def delete_bonus_record(self, request, pk=None):
        """Delete a bonus record"""
        try:
            bonus_record = get_object_or_404(BonusRecord, pk=pk)

            # Check if record can be deleted
            if bonus_record.status in ['APPROVED', 'PAID']:
                return Response(
                    {"error": "Cannot delete bonus record that has been approved or paid"},
                    status=status.HTTP_400_BAD_REQUEST
                )

            # Get data for logging before deleting
            bonus_record_data = BonusRecordSerializer(bonus_record).data

            with transaction.atomic():
                bonus_record.delete()

                # Log the delete action
                self.log_action(
                    request=request,
                    action='DELETE',
                    model_name='BonusRecord',
                    record_id=str(pk),
                    changes=bonus_record_data
                )

                return Response(status=status.HTTP_204_NO_CONTENT)
        except Exception as e:
            return Response({"error": "Bonus record not found"}, status=status.HTTP_404_NOT_FOUND)
