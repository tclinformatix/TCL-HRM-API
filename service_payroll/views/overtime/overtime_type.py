from django.db import transaction
from django.db.models import Q
from django.shortcuts import get_object_or_404
from rest_framework import viewsets, status
from rest_framework.decorators import action
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from system_manager.utils.audit_log import AuditLogMixin
from service_payroll.serializers import *
from system_manager.utils.private_user_data import PrivateUserData
from manage_permissions.manage_permission_decorators import require_permission


class OvertimeTypeViewSet(AuditLogMixin, viewsets.ViewSet):
    """
    ViewSet for managing overtime types.
    """
    permission_classes = [IsAuthenticated]

    def get_queryset(self,request):
        companies,locations = PrivateUserData._get_user_company_and_location(request)
        return OvertimeType.objects.filter(company__in=companies)

    @require_permission(['overtime-records','overtime-types'],['view'])
    @action(detail=False, methods=['get'])
    def fetch_all(self, request):
        """Fetch all overtime types"""
        queryset = self.get_queryset(request)

        # Filter by company if provided
        company_id = request.query_params.get('company_id')
        if company_id:
            queryset = queryset.filter(company_id=company_id)

        # Filter by active status if provided
        is_active = request.query_params.get('is_active')
        if is_active is not None:
            queryset = queryset.filter(is_active=is_active.lower() == 'true')

        # Search functionality
        search = request.query_params.get('search')
        if search:
            queryset = queryset.filter(
                Q(overtime_name__icontains=search) |
                Q(overtime_code__icontains=search) |
                Q(description__icontains=search)
            )

        serializer = OvertimeTypeSerializer(queryset, many=True)

        # Log the read action
        self.log_action(
            request=request,
            action='READ',
            model_name='OvertimeType',
            record_id='all'
        )

        return Response(serializer.data)

    @require_permission(['restricted'],['view'])
    @action(detail=True, methods=['get'])
    def fetch_overtime_type(self, request, pk=None):
        """Fetch a single overtime type"""
        try:
            overtime_type = get_object_or_404(OvertimeType, pk=pk)
            serializer = OvertimeTypeSerializer(overtime_type)

            # Log the read action
            self.log_action(
                request=request,
                action='READ',
                model_name='OvertimeType',
                record_id=pk
            )

            return Response(serializer.data)
        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_404_NOT_FOUND)

    @require_permission(['overtime-types'],['create'])
    @action(detail=False, methods=['post'])
    def create_overtime_type(self, request):
        """Create a new overtime type"""
        serializer = OvertimeTypeSerializer(data=request.data)

        if serializer.is_valid():
            with transaction.atomic():
                overtime_type = serializer.save()

                # Log the create action
                self.log_action(
                    request=request,
                    action='CREATE',
                    model_name='OvertimeType',
                    record_id=overtime_type.pk,
                    changes=serializer.data
                )

                return Response(serializer.data, status=status.HTTP_201_CREATED)
        return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)

    @require_permission(['overtime-types'],['update'])
    @action(detail=True, methods=['put'])
    def update_overtime_type(self, request, pk=None):
        """Update an overtime type"""
        try:
            overtime_type = get_object_or_404(OvertimeType, pk=pk)

            # Get old data for change tracking
            old_data = OvertimeTypeSerializer(overtime_type).data

            serializer = OvertimeTypeSerializer(overtime_type, data=request.data)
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
                        model_name='OvertimeType',
                        record_id=pk,
                        changes=changes
                    )

                    return Response(serializer.data)
            return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)
        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_404_NOT_FOUND)

    @require_permission(['overtime-types'],['delete'])
    @action(detail=True, methods=['delete'])
    def delete_overtime_type(self, request, pk=None):
        """Delete an overtime type"""
        try:
            overtime_type = get_object_or_404(OvertimeType, pk=pk)

            # Check if overtime type is being used in any overtime records
            if overtime_type.overtimerecord_set.exists():
                return Response(
                    {"error": "Cannot delete overtime type that is being used in overtime records."},
                    status=status.HTTP_400_BAD_REQUEST
                )

            # Get data for logging before deleting
            overtime_type_data = OvertimeTypeSerializer(overtime_type).data

            with transaction.atomic():
                overtime_type.delete()

                # Log the delete action
                self.log_action(
                    request=request,
                    action='DELETE',
                    model_name='OvertimeType',
                    record_id=pk,
                    changes=overtime_type_data
                )

                return Response(status=status.HTTP_204_NO_CONTENT)
        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_404_NOT_FOUND)

    @require_permission(['overtime-types'],['update'])
    @action(detail=True, methods=['patch'])
    def toggle_active(self, request, pk=None):
        """Toggle active status of overtime type"""
        try:
            overtime_type = get_object_or_404(OvertimeType, pk=pk)

            old_status = overtime_type.is_active
            overtime_type.is_active = not overtime_type.is_active
            overtime_type.save()

            # Log the update action
            self.log_action(
                request=request,
                action='UPDATE',
                model_name='OvertimeType',
                record_id=pk,
                changes={
                    'is_active': {
                        'old': old_status,
                        'new': overtime_type.is_active
                    }
                }
            )

            serializer = OvertimeTypeSerializer(overtime_type)
            return Response(serializer.data)
        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_404_NOT_FOUND)