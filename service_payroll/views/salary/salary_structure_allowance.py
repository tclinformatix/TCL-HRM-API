from django.db import transaction
from django.shortcuts import get_object_or_404
from rest_framework import viewsets, status
from rest_framework.decorators import action
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from service_payroll.audit_utils import AuditLogMixin
from service_payroll.serializers import *


def get_queryset():
    return SalaryStructureAllowance.objects.select_related(
        'salary_structure', 'allowance_type'
    ).all()


class SalaryStructureAllowanceViewSet(AuditLogMixin, viewsets.ViewSet):
    """
    ViewSet for managing salary structure allowances.
    """
    permission_classes = [IsAuthenticated]

    @action(detail=False, methods=['get'])
    def fetch_all(self, request):
        """Fetch all salary structure allowances"""
        queryset = get_queryset()
        serializer = SalaryStructureAllowanceSerializer(queryset, many=True)

        # Log the read action
        self.log_action(
            request=request,
            action='READ',
            model_name='SalaryStructureAllowance',
            record_id='all'
        )

        return Response(serializer.data)

    @action(detail=False, methods=['get'])
    def fetch_by_structure(self, request):
        """Fetch allowances for a specific salary structure"""
        structure_id = request.query_params.get('structure_id')
        if not structure_id:
            return Response({"error": "structure_id parameter is required"},
                            status=status.HTTP_400_BAD_REQUEST)

        try:
            queryset = get_queryset().filter(salary_structure_id=structure_id)
            serializer = SalaryStructureAllowanceSerializer(queryset, many=True)

            # Log the read action
            self.log_action(
                request=request,
                action='READ',
                model_name='SalaryStructureAllowance',
                record_id=f'structure_{structure_id}'
            )

            return Response(serializer.data)
        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_404_NOT_FOUND)

    @action(detail=True, methods=['get'])
    def fetch_allowance(self, request, pk=None):
        """Fetch a single salary structure allowance"""
        try:
            allowance = get_object_or_404(SalaryStructureAllowance, pk=pk)
            serializer = SalaryStructureAllowanceSerializer(allowance)

            # Log the read action
            self.log_action(
                request=request,
                action='READ',
                model_name='SalaryStructureAllowance',
                record_id=pk
            )

            return Response(serializer.data)
        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_404_NOT_FOUND)

    @action(detail=False, methods=['post'])
    def create_allowance(self, request):
        """Create a new salary structure allowance"""
        serializer = SalaryStructureAllowanceSerializer(data=request.data)

        if serializer.is_valid():
            with transaction.atomic():
                allowance = serializer.save()

                # Log the create action
                self.log_action(
                    request=request,
                    action='CREATE',
                    model_name='SalaryStructureAllowance',
                    record_id=str(allowance.id),
                    changes=serializer.data
                )

                return Response(serializer.data, status=status.HTTP_201_CREATED)
        return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)

    @action(detail=True, methods=['put'])
    def update_allowance(self, request, pk=None):
        """Update a salary structure allowance"""
        try:
            allowance = get_object_or_404(SalaryStructureAllowance, pk=pk)

            # Get old data for change tracking
            old_data = SalaryStructureAllowanceSerializer(allowance).data

            serializer = SalaryStructureAllowanceSerializer(allowance, data=request.data)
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
                        model_name='SalaryStructureAllowance',
                        record_id=pk,
                        changes=changes
                    )

                    return Response(serializer.data)
            return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)
        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_404_NOT_FOUND)

    @action(detail=True, methods=['delete'])
    def delete_allowance(self, request, pk=None):
        """Delete a salary structure allowance"""
        try:
            allowance = get_object_or_404(SalaryStructureAllowance, pk=pk)

            # Get data for logging before deleting
            allowance_data = SalaryStructureAllowanceSerializer(allowance).data

            with transaction.atomic():
                allowance.delete()

                # Log the delete action
                self.log_action(
                    request=request,
                    action='DELETE',
                    model_name='SalaryStructureAllowance',
                    record_id=pk,
                    changes=allowance_data
                )

                return Response(status=status.HTTP_204_NO_CONTENT)
        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_404_NOT_FOUND)

    @action(detail=False, methods=['get'])
    def get_allowance_types(self, request):
        """Get available allowance types for a company"""
        company_id = request.query_params.get('company_id')
        if not company_id:
            return Response({"error": "company_id parameter is required"},
                            status=status.HTTP_400_BAD_REQUEST)

        try:
            allowance_types = AllowanceType.objects.filter(
                company_id=company_id,
                is_active=True
            )
            serializer = AllowanceTypeListSerializer(allowance_types, many=True)
            return Response(serializer.data)
        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)