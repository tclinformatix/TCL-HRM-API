from django.db import transaction
from django.shortcuts import get_object_or_404
from rest_framework import viewsets, status
from rest_framework.decorators import action
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from service_payroll.audit_utils import AuditLogMixin
from service_payroll.serializers import *
from system_manager.utils import PrivateUserData


class EmployeeDeductionViewSet(AuditLogMixin, viewsets.ViewSet):
    """
    ViewSet for managing employee deductions.
    """
    permission_classes = [IsAuthenticated]

    def get_queryset(self,request):
        companies,locations = PrivateUserData._get_user_company_and_location(request)
        return EmployeeDeduction.objects.filter(employee__employee_company__in=companies,employee__employee_working_location__in=locations).select_related(
            'employee', 'deduction_type', 'deduction_type__company'
        ).all()

    @action(detail=False, methods=['get'])
    def fetch_all(self, request):
        """Fetch all employee deductions"""
        queryset = self.get_queryset(request)
        serializer = EmployeeDeductionSerializer(queryset, many=True)

        # Log the read action
        self.log_action(
            request=request,
            action='READ',
            model_name='EmployeeDeduction',
            record_id='all'
        )

        return Response(serializer.data)

    @action(detail=True, methods=['get'])
    def fetch_deduction(self, request, pk=None):
        """Fetch a single employee deduction"""
        try:
            deduction = get_object_or_404(EmployeeDeduction, pk=pk)
            serializer = EmployeeDeductionSerializer(deduction)

            # Log the read action
            self.log_action(
                request=request,
                action='READ',
                model_name='EmployeeDeduction',
                record_id=pk
            )

            return Response(serializer.data)
        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_404_NOT_FOUND)

    @action(detail=False, methods=['get'])
    def fetch_by_employee(self, request):
        """Fetch deductions for a specific employee"""
        employee_id = request.query_params.get('employee_id')
        active_only = request.query_params.get('active_only', 'false').lower() == 'true'

        if not employee_id:
            return Response({"error": "employee_id parameter is required"},
                            status=status.HTTP_400_BAD_REQUEST)

        try:
            queryset = self.get_queryset(request).filter(employee_id=employee_id)

            if active_only:
                today = timezone.now().date()
                queryset = queryset.filter(
                    effective_from__lte=today,
                    is_active=True
                ).filter(
                    models.Q(effective_to__isnull=True) | models.Q(effective_to__gte=today)
                )

            serializer = EmployeeDeductionSerializer(queryset, many=True)

            # Log the read action
            self.log_action(
                request=request,
                action='READ',
                model_name='EmployeeDeduction',
                record_id=f'employee_{employee_id}'
            )

            return Response(serializer.data)
        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_404_NOT_FOUND)

    @action(detail=False, methods=['post'])
    def create_deduction(self, request):
        """Create a new employee deduction"""
        serializer = EmployeeDeductionSerializer(data=request.data)

        if serializer.is_valid():
            with transaction.atomic():
                deduction = serializer.save()

                # Log the create action
                self.log_action(
                    request=request,
                    action='CREATE',
                    model_name='EmployeeDeduction',
                    record_id=str(deduction.id),
                    changes=serializer.data
                )

                return Response(serializer.data, status=status.HTTP_201_CREATED)
        return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)

    @action(detail=True, methods=['put'])
    def update_deduction(self, request, pk=None):
        """Update an employee deduction"""
        try:
            deduction = get_object_or_404(EmployeeDeduction, pk=pk)

            # Get old data for change tracking
            old_data = EmployeeDeductionSerializer(deduction).data

            serializer = EmployeeDeductionSerializer(deduction, data=request.data)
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
                        model_name='EmployeeDeduction',
                        record_id=pk,
                        changes=changes
                    )

                    return Response(serializer.data)
            return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)
        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_404_NOT_FOUND)

    @action(detail=True, methods=['delete'])
    def delete_deduction(self, request, pk=None):
        """Delete an employee deduction"""
        try:
            deduction = get_object_or_404(EmployeeDeduction, pk=pk)

            # Get data for logging before deleting
            deduction_data = EmployeeDeductionSerializer(deduction).data

            with transaction.atomic():
                deduction.delete()

                # Log the delete action
                self.log_action(
                    request=request,
                    action='DELETE',
                    model_name='EmployeeDeduction',
                    record_id=pk,
                    changes=deduction_data
                )

                return Response(status=status.HTTP_204_NO_CONTENT)
        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_404_NOT_FOUND)

    @action(detail=False, methods=['post'])
    def bulk_create_deductions(self, request):
        """Bulk create deductions for multiple employees"""
        deductions_data = request.data.get('deductions', [])

        if not isinstance(deductions_data, list):
            return Response(
                {"error": "deductions must be a list"},
                status=status.HTTP_400_BAD_REQUEST
            )

        created_deductions = []
        errors = []

        with transaction.atomic():
            for idx, deduction_data in enumerate(deductions_data):
                serializer = EmployeeDeductionSerializer(data=deduction_data)
                if serializer.is_valid():
                    deduction = serializer.save()
                    created_deductions.append(serializer.data)
                else:
                    errors.append({
                        'index': idx,
                        'data': deduction_data,
                        'errors': serializer.errors
                    })

            if errors:
                transaction.set_rollback(True)
                return Response(
                    {"error": "Validation errors", "details": errors},
                    status=status.HTTP_400_BAD_REQUEST
                )

            # Log the bulk create action
            self.log_action(
                request=request,
                action='CREATE',
                model_name='EmployeeDeduction',
                record_id='bulk',
                changes={
                    'action': 'bulk_create_deductions',
                    'count': len(created_deductions),
                    'deductions': created_deductions
                }
            )

            return Response({
                'message': f'Successfully created {len(created_deductions)} deductions',
                'deductions': created_deductions
            }, status=status.HTTP_201_CREATED)

    @action(detail=False, methods=['get'])
    def get_deduction_types(self, request):
        """Get available deduction types for a company"""
        company_id = request.query_params.get('company_id')
        if not company_id:
            return Response({"error": "company_id parameter is required"},
                            status=status.HTTP_400_BAD_REQUEST)

        try:
            deduction_types = DeductionType.objects.filter(
                company_id=company_id,
                is_active=True
            )
            serializer = DeductionTypeListSerializer(deduction_types, many=True)
            return Response(serializer.data)
        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)
