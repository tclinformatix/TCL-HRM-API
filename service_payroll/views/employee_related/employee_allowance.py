from django.db import transaction
from django.shortcuts import get_object_or_404
from rest_framework import viewsets, status
from rest_framework.decorators import action
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from service_payroll.audit_utils import AuditLogMixin
from service_payroll.serializers import *
from system_manager.utils import PrivateUserData

class EmployeeAllowanceViewSet(AuditLogMixin, viewsets.ViewSet):
    """
    ViewSet for managing employee allowances.
    """
    permission_classes = [IsAuthenticated]

    def get_queryset(self,request):
        companies,locations = PrivateUserData._get_user_company_and_location(request)
        return EmployeeAllowance.objects.filter(employee__employee_company__in=companies,employee__employee_working_location__in=locations).select_related(
            'employee', 'allowance_type', 'allowance_type__company'
        ).all()

    @action(detail=False, methods=['get'])
    def fetch_all(self, request):
        """Fetch all employee allowances"""
        queryset = self.get_queryset(request)
        serializer = EmployeeAllowanceSerializer(queryset, many=True)

        # Log the read action
        self.log_action(
            request=request,
            action='READ',
            model_name='EmployeeAllowance',
            record_id='all'
        )

        return Response(serializer.data)

    @action(detail=True, methods=['get'])
    def fetch_allowance(self, request, pk=None):
        """Fetch a single employee allowance"""
        try:
            allowance = get_object_or_404(EmployeeAllowance, pk=pk)
            serializer = EmployeeAllowanceSerializer(allowance)

            # Log the read action
            self.log_action(
                request=request,
                action='READ',
                model_name='EmployeeAllowance',
                record_id=pk
            )

            return Response(serializer.data)
        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_404_NOT_FOUND)

    @action(detail=False, methods=['get'])
    def fetch_by_employee(self, request):
        """Fetch allowances for a specific employee"""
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

            serializer = EmployeeAllowanceSerializer(queryset, many=True)

            # Log the read action
            self.log_action(
                request=request,
                action='READ',
                model_name='EmployeeAllowance',
                record_id=f'employee_{employee_id}'
            )

            return Response(serializer.data)
        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_404_NOT_FOUND)

    @action(detail=False, methods=['post'])
    def create_allowance(self, request):
        """Create a new employee allowance"""
        serializer = EmployeeAllowanceSerializer(data=request.data)

        if serializer.is_valid():
            with transaction.atomic():
                allowance = serializer.save()

                # Log the create action
                self.log_action(
                    request=request,
                    action='CREATE',
                    model_name='EmployeeAllowance',
                    record_id=str(allowance.id),
                    changes=serializer.data
                )

                return Response(serializer.data, status=status.HTTP_201_CREATED)
        return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)

    @action(detail=True, methods=['put'])
    def update_allowance(self, request, pk=None):
        """Update an employee allowance"""
        try:
            allowance = get_object_or_404(EmployeeAllowance, pk=pk)

            # Get old data for change tracking
            old_data = EmployeeAllowanceSerializer(allowance).data

            serializer = EmployeeAllowanceSerializer(allowance, data=request.data)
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
                        model_name='EmployeeAllowance',
                        record_id=pk,
                        changes=changes
                    )

                    return Response(serializer.data)
            return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)
        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_404_NOT_FOUND)

    @action(detail=True, methods=['delete'])
    def delete_allowance(self, request, pk=None):
        """Delete an employee allowance"""
        try:
            allowance = get_object_or_404(EmployeeAllowance, pk=pk)

            # Get data for logging before deleting
            allowance_data = EmployeeAllowanceSerializer(allowance).data

            with transaction.atomic():
                allowance.delete()

                # Log the delete action
                self.log_action(
                    request=request,
                    action='DELETE',
                    model_name='EmployeeAllowance',
                    record_id=pk,
                    changes=allowance_data
                )

                return Response(status=status.HTTP_204_NO_CONTENT)
        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_404_NOT_FOUND)

    @action(detail=False, methods=['post'])
    def bulk_create_allowances(self, request):
        """Bulk create allowances for multiple employees"""
        allowances_data = request.data.get('allowances', [])

        if not isinstance(allowances_data, list):
            return Response(
                {"error": "allowances must be a list"},
                status=status.HTTP_400_BAD_REQUEST
            )

        created_allowances = []
        errors = []

        with transaction.atomic():
            for idx, allowance_data in enumerate(allowances_data):
                serializer = EmployeeAllowanceSerializer(data=allowance_data)
                if serializer.is_valid():
                    allowance = serializer.save()
                    created_allowances.append(serializer.data)
                else:
                    errors.append({
                        'index': idx,
                        'data': allowance_data,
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
                model_name='EmployeeAllowance',
                record_id='bulk',
                changes={
                    'action': 'bulk_create_allowances',
                    'count': len(created_allowances),
                    'allowances': created_allowances
                }
            )

            return Response({
                'message': f'Successfully created {len(created_allowances)} allowances',
                'allowances': created_allowances
            }, status=status.HTTP_201_CREATED)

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