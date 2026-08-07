from datetime import datetime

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


class EmployeeSalaryStructureViewSet(AuditLogMixin, viewsets.ViewSet):
    """
    ViewSet for managing employee salary structure assignments.
    """
    permission_classes = [IsAuthenticated]

    def get_queryset(self,request):
        companies,locations = PrivateUserData._get_user_company_and_location(request)
        return EmployeeSalaryStructure.objects.filter(employee__employee_company__in=companies,employee__employee_working_location__in=locations).select_related(
            'employee', 'salary_structure', 'salary_structure__company', 'salary_structure__salary_grade'
        ).all().order_by('employee__employee_id')

    @require_permission(['employee-salary-structures'],['view'])
    @action(detail=False, methods=['get'])
    def fetch_all(self, request):
        """Fetch all employee salary structure assignments"""
        queryset = self.get_queryset(request)
        serializer = EmployeeSalaryStructureSerializer(queryset, many=True)

        # Log the read action
        self.log_action(
            request=request,
            action='READ',
            model_name='EmployeeSalaryStructure',
            record_id='all'
        )

        return Response(serializer.data)

    @require_permission(['restricted'],['view'])
    @action(detail=True, methods=['get'])
    def fetch_assignment(self, request, pk=None):
        """Fetch a single employee salary structure assignment"""
        try:
            assignment = get_object_or_404(EmployeeSalaryStructure, pk=pk)
            serializer = EmployeeSalaryStructureDetailSerializer(assignment)

            # Log the read action
            self.log_action(
                request=request,
                action='READ',
                model_name='EmployeeSalaryStructure',
                record_id=pk
            )

            return Response(serializer.data)
        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_404_NOT_FOUND)

    @require_permission(['restricted'],['view'])
    @action(detail=False, methods=['get'])
    def fetch_by_employee(self, request):
        """Fetch salary structure assignments for a specific employee"""
        employee_id = request.query_params.get('employee_id')
        if not employee_id:
            return Response({"error": "employee_id parameter is required"},
                            status=status.HTTP_400_BAD_REQUEST)

        try:
            queryset = self.get_queryset(request).filter(employee_id=employee_id)
            serializer = EmployeeSalaryStructureSerializer(queryset, many=True)

            # Log the read action
            self.log_action(
                request=request,
                action='READ',
                model_name='EmployeeSalaryStructure',
                record_id=f'employee_{employee_id}'
            )

            return Response(serializer.data)
        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_404_NOT_FOUND)

    @require_permission(['employee-list', 'employee-salary-increment-request', 'salary-increment-approval'],['view'])
    @action(detail=False, methods=['get'])
    def fetch_current_assignment(self, request):
        """Fetch current active salary structure assignment for an employee"""
        employee_id = request.query_params.get('employee_id')
        if not employee_id:
            return Response({"error": "employee_id parameter is required"},
                            status=status.HTTP_400_BAD_REQUEST)

        try:
            today = timezone.now().date()
            assignment = self.get_queryset(request).filter(
                employee_id=employee_id,
                effective_from__lte=today,
                is_active=True
            ).filter(
                models.Q(effective_to__isnull=True) | models.Q(effective_to__gte=today)
            ).first()

            if not assignment:
                return Response({"error": "No active salary structure assignment found"},
                                status=status.HTTP_404_NOT_FOUND)

            serializer = EmployeeSalaryStructureDetailSerializer(assignment)

            # Log the read action
            self.log_action(
                request=request,
                action='READ',
                model_name='EmployeeSalaryStructure',
                record_id=f'current_employee_{employee_id}'
            )

            return Response(serializer.data)
        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_404_NOT_FOUND)

    @require_permission(['employee-list','add-employee','employee-salary-structures'],['create','update'])
    @action(detail=False, methods=['post'])
    def create_assignment(self, request):
        """Create a new employee salary structure assignment"""
        serializer = EmployeeSalaryStructureSerializer(data=request.data)

        if serializer.is_valid():
            try:
                with transaction.atomic():
                    # Validate that no overlapping assignments exist
                    employee_id = serializer.validated_data['employee'].employee_id
                    effective_from = serializer.validated_data['effective_from']
                    effective_to = serializer.validated_data.get('effective_to')

                    # Check for overlapping assignments
                    overlapping = EmployeeSalaryStructure.objects.filter(
                        employee_id=employee_id,
                        is_active=True,
                        effective_from__lte=effective_to if effective_to else date.max,
                    ).filter(
                        models.Q(effective_to__isnull=True) |
                        models.Q(effective_to__gte=effective_from)
                    )

                    if overlapping.exists():
                        return Response(
                            {"error": "Overlapping salary structure assignment exists"},
                            status=status.HTTP_400_BAD_REQUEST
                        )

                    assignment = serializer.save()

                    # Log the create action
                    self.log_action(
                        request=request,
                        action='CREATE',
                        model_name='EmployeeSalaryStructure',
                        record_id=str(assignment.id),
                        changes=serializer.data
                    )

                    return Response(serializer.data, status=status.HTTP_201_CREATED)

            except Exception as e:
                return Response({"error": str(e)}, status=status.HTTP_400_BAD_REQUEST)
        return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)

    @require_permission(['employee-list','employee-salary-structures'],['update'])
    @action(detail=True, methods=['put'])
    def update_assignment(self, request, pk=None):
        """Update an employee salary structure assignment"""
        try:
            assignment = get_object_or_404(EmployeeSalaryStructure, pk=pk)

            # Get old data for change tracking
            old_data = EmployeeSalaryStructureSerializer(assignment).data

            serializer = EmployeeSalaryStructureSerializer(assignment, data=request.data)
            if serializer.is_valid():
                with transaction.atomic():
                    # Validate no overlapping assignments (excluding current one)
                    employee_id = serializer.validated_data['employee'].employee_id
                    effective_from = serializer.validated_data['effective_from']
                    effective_to = serializer.validated_data.get('effective_to')

                    overlapping = EmployeeSalaryStructure.objects.filter(
                        employee_id=employee_id,
                        is_active=True,
                        effective_from__lte=effective_to if effective_to else date.max,
                    ).filter(
                        models.Q(effective_to__isnull=True) |
                        models.Q(effective_to__gte=effective_from)
                    ).exclude(pk=pk)

                    if overlapping.exists():
                        return Response(
                            {"error": "Overlapping salary structure assignment exists"},
                            status=status.HTTP_400_BAD_REQUEST
                        )

                    serializer.save()

                    # Get new data and compare for changes
                    new_data = serializer.data
                    changes = self._get_changes(old_data, new_data)

                    # Log the update action
                    self.log_action(
                        request=request,
                        action='UPDATE',
                        model_name='EmployeeSalaryStructure',
                        record_id=pk,
                        changes=changes
                    )

                    return Response(serializer.data)
            return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)
        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_404_NOT_FOUND)

    @require_permission(['employee-list','employee-salary-structures'],['update','delete'])
    @action(detail=True, methods=['delete'])
    def delete_assignment(self, request, pk=None):
        """Delete an employee salary structure assignment"""
        try:
            assignment = get_object_or_404(EmployeeSalaryStructure, pk=pk)

            # Get data for logging before deleting
            assignment_data = EmployeeSalaryStructureSerializer(assignment).data

            with transaction.atomic():
                assignment.delete()

                # Log the delete action
                self.log_action(
                    request=request,
                    action='DELETE',
                    model_name='EmployeeSalaryStructure',
                    record_id=pk,
                    changes=assignment_data
                )

                return Response(status=status.HTTP_204_NO_CONTENT)
        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_404_NOT_FOUND)

    @require_permission(['employee-salary-structures'],['update'])
    @action(detail=True, methods=['post'])
    def deactivate_assignment(self, request, pk=None):
        """Deactivate an employee salary structure assignment"""
        try:
            assignment = get_object_or_404(EmployeeSalaryStructure, pk=pk)
            effective_to = request.data.get('effective_to')

            if not effective_to:
                return Response(
                    {"error": "effective_to date is required"},
                    status=status.HTTP_400_BAD_REQUEST
                )

            try:
                effective_to_date = datetime.strptime(effective_to, '%Y-%m-%d').date()
            except ValueError:
                return Response(
                    {"error": "Invalid date format. Use YYYY-MM-DD"},
                    status=status.HTTP_400_BAD_REQUEST
                )

            if effective_to_date < assignment.effective_from:
                return Response(
                    {"error": "Effective to date cannot be before effective from date"},
                    status=status.HTTP_400_BAD_REQUEST
                )

            old_data = EmployeeSalaryStructureSerializer(assignment).data

            with transaction.atomic():
                assignment.effective_to = effective_to_date
                assignment.is_active = False
                assignment.save()

                new_data = EmployeeSalaryStructureSerializer(assignment).data
                changes = self._get_changes(old_data, new_data)

                # Log the update action
                self.log_action(
                    request=request,
                    action='UPDATE',
                    model_name='EmployeeSalaryStructure',
                    record_id=pk,
                    changes={
                        'action': 'deactivate_assignment',
                        'changes': changes
                    }
                )

                return Response(new_data)
        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_404_NOT_FOUND)

    @require_permission(['employee-list','employee-salary-structures'],['view'])
    @action(detail=False, methods=['get'])
    def get_assignment_history(self, request):
        """Get salary structure assignment history for an employee"""
        employee_id = request.query_params.get('employee_id')
        if not employee_id:
            return Response({"error": "employee_id parameter is required"},
                            status=status.HTTP_400_BAD_REQUEST)

        try:
            assignments = self.get_queryset(request).filter(
                employee_id=employee_id
            ).order_by('-effective_from')

            serializer = EmployeeSalaryStructureSerializer(assignments, many=True)

            # Log the read action
            self.log_action(
                request=request,
                action='READ',
                model_name='EmployeeSalaryStructure',
                record_id=f'history_employee_{employee_id}'
            )

            return Response({
                'employee_id': employee_id,
                'assignments': serializer.data,
                'total_assignments': len(serializer.data)
            })
        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_permission(['employee-list','add-employee','employee-salary-structures',
                         'generate-documents'],['view'])
    @action(detail=False, methods=['get'])
    def get_related_data(self, request):
        """Get related data for salary structure assignment creation/editing"""
        try:
            company_id = request.query_params.get('company_id')

            # Get active employees
            employees_queryset = EmployeeBasicInformation.objects.filter(employee_status='Active')
            if company_id:
                employees_queryset = employees_queryset.filter(employee_company_id=company_id)
            employees_data = EmployeeListSerializer(employees_queryset, many=True).data

            # Get active salary structures
            structures_queryset = SalaryStructure.objects.filter(is_active=True)
            if company_id:
                structures_queryset = structures_queryset.filter(company_id=company_id)
            structures_data = SalaryStructureListSerializer(structures_queryset, many=True).data

            data = {
                'employees': employees_data,
                'salary_structures': structures_data
            }

            return Response(data)
        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)