from django.db import transaction
from django.db.models import Q, Count
from django.shortcuts import get_object_or_404
from rest_framework import viewsets, status
from rest_framework.decorators import action
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from audit.utils import AuditLogMixin
from employee.models import EmployeeReportingHierarchy, EmployeeBasicInformation
from employee.serializers import (
    EmployeeReportingHierarchySerializer, EmployeeReportingHierarchyListSerializer,
    BulkHierarchyUpdateSerializer
)


class EmployeeReportingHierarchyViewSet(AuditLogMixin, viewsets.ViewSet):
    """
    ViewSet for managing employee reporting hierarchy.
    Provides comprehensive CRUD operations with audit logging.
    """
    permission_classes = [IsAuthenticated]
    
    def get_queryset(self):
        return EmployeeReportingHierarchy.objects.select_related(
            'employee', 'manager'
        ).all()
    
    @action(detail=False, methods=['get'])
    def fetch_all(self, request):
        """Fetch all employee reporting hierarchies"""
        queryset = self.get_queryset()
        
        # Filter by active status if provided
        is_active = request.query_params.get('is_active')
        if is_active is not None:
            queryset = queryset.filter(is_active=is_active.lower() == 'true')
        
        # Filter by hierarchy level if provided
        hierarchy_level = request.query_params.get('hierarchy_level')
        if hierarchy_level:
            queryset = queryset.filter(hierarchy_level=hierarchy_level)
        
        serializer = EmployeeReportingHierarchyListSerializer(queryset, many=True)
        
        # Log the read action
        self.log_action(
            request=request,
            action='READ',
            model_name='EmployeeReportingHierarchy',
            record_id='all'
        )
        
        return Response(serializer.data)
    
    @action(detail=True, methods=['get'])
    def fetch_hierarchy(self, request, pk=None):
        """Fetch a single employee reporting hierarchy"""
        try:
            hierarchy = get_object_or_404(EmployeeReportingHierarchy, pk=pk)
            serializer = EmployeeReportingHierarchySerializer(hierarchy)
            
            # Log the read action
            self.log_action(
                request=request,
                action='READ',
                model_name='EmployeeReportingHierarchy',
                record_id=pk
            )
            
            return Response(serializer.data)
        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_404_NOT_FOUND)
    
    @action(detail=False, methods=['get'])
    def fetch_by_employee(self, request):
        """Fetch reporting hierarchy for a specific employee"""
        employee_id = request.query_params.get('employee_id')
        employee = EmployeeBasicInformation.objects.get(employee_id=employee_id)
        print(f"Employee: {employee}")
        if not employee_id:
            return Response(
                {"error": "employee_id parameter is required"}, 
                status=status.HTTP_400_BAD_REQUEST
            )
        
        try:
            hierarchy = EmployeeReportingHierarchy.objects.filter(employee=employee)

            serializer = EmployeeReportingHierarchySerializer(hierarchy.all(), many=True)
            
            # Log the read action
            self.log_action(
                request=request,
                action='READ',
                model_name='EmployeeReportingHierarchy',
                record_id=f'employee_{employee_id}'
            )
            
            return Response(serializer.data)
        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_404_NOT_FOUND)
    
    @action(detail=False, methods=['get'])
    def fetch_subordinates(self, request):
        """Fetch all subordinates for a specific manager"""
        manager_id = request.query_params.get('manager_id')
        
        if not manager_id:
            return Response(
                {"error": "manager_id parameter is required"}, 
                status=status.HTTP_400_BAD_REQUEST
            )
        
        queryset = self.get_queryset().filter(
            manager_id=manager_id, 
            is_active=True
        )
        serializer = EmployeeReportingHierarchyListSerializer(queryset, many=True)
        
        # Log the read action
        self.log_action(
            request=request,
            action='READ',
            model_name='EmployeeReportingHierarchy',
            record_id=f'subordinates_{manager_id}'
        )
        
        return Response(serializer.data)
    
    @action(detail=False, methods=['get'])
    def hierarchy_tree(self, request):
        """Get hierarchical tree structure of employees"""
        # Get top-level employees (those without managers or with manager_id=None)
        top_level = self.get_queryset().filter(
            Q(manager__isnull=True) | Q(is_active=True),
            is_active=True
        )
        
        def build_tree(employee_hierarchy):
            """Recursively build hierarchy tree"""
            subordinates = self.get_queryset().filter(
                manager=employee_hierarchy.employee, 
                is_active=True
            )
            
            tree_node = {
                'employee_id': employee_hierarchy.employee.employee_id,
                'employee_name': employee_hierarchy.employee.employee_full_name(),
                'hierarchy_level': employee_hierarchy.hierarchy_level,
                'is_active': employee_hierarchy.is_active,
                'subordinates': [build_tree(sub) for sub in subordinates],
                'total_subordinates': subordinates.count()
            }
            
            return tree_node
        
        tree_data = [build_tree(emp) for emp in top_level]
        
        # Log the read action
        self.log_action(
            request=request,
            action='READ',
            model_name='EmployeeReportingHierarchy',
            record_id='hierarchy_tree'
        )
        
        return Response(tree_data)
    
    @action(detail=False, methods=['post'])
    def create_hierarchy(self, request):
        """Create a new employee reporting hierarchy"""
        error_message=""
        serializer = EmployeeReportingHierarchySerializer(data=request.data)
        if serializer.is_valid():
            with transaction.atomic():
                # Check if employee already has an active hierarchy on the same level
                hierarchy_on_same_level=EmployeeReportingHierarchy.objects.filter(
                    employee=serializer.validated_data['employee'],
                    hierarchy_level=serializer.validated_data['hierarchy_level'],
                    is_active=True
                ).first()

                # Check if employee already has same manager in hierarchy.
                hierarchy_has_same_manager=EmployeeReportingHierarchy.objects.filter(
                    employee=serializer.validated_data['employee'],
                    manager=serializer.validated_data['manager'],
                    is_active=True
                ).first()

                # Logics to check if there are existing hierarchy
                if hierarchy_on_same_level and hierarchy_has_same_manager:
                    existing_hierarchy = True
                    error_message = f"Can not create Employee Hierarchy. Employee reporting hierarchy already exists on level - {hierarchy_on_same_level.hierarchy_level} with - {hierarchy_has_same_manager.manager.employee_full_name()} - {hierarchy_has_same_manager.manager.employee_id}. Please enter a different manager or hierarchy level."
                elif hierarchy_on_same_level and not hierarchy_has_same_manager:
                    existing_hierarchy = True
                    error_message=f"Employee Reporting hierarchy already exists on level - {hierarchy_on_same_level.hierarchy_level} with - {hierarchy_on_same_level.manager.employee_full_name()} - {hierarchy_on_same_level.manager.employee_id}. Please choose a different level"
                elif hierarchy_has_same_manager and not hierarchy_on_same_level:
                    existing_hierarchy = True
                    error_message=f"Employee Reporting hierarchy already exists with {hierarchy_has_same_manager.manager.employee_full_name()} - {hierarchy_has_same_manager.manager.employee_id} on level - {hierarchy_has_same_manager.hierarchy_level}. Please choose a different Employee to add as a manager."
                else:
                    existing_hierarchy = False

                if existing_hierarchy:
                    return Response(
                        {"error": error_message},
                        status=status.HTTP_400_BAD_REQUEST
                    )
                
                hierarchy = serializer.save()
                
                # Log the create action
                self.log_action(
                    request=request,
                    action='CREATE',
                    model_name='EmployeeReportingHierarchy',
                    record_id=str(hierarchy.id),
                    changes=serializer.data
                )
                return Response(serializer.data, status=status.HTTP_201_CREATED)
        else:
            return Response(data={"error":serializer.errors}, status=status.HTTP_400_BAD_REQUEST)
    
    @action(detail=True, methods=['put'])
    def update_hierarchy(self, request, pk=None):
        """Update an employee reporting hierarchy"""
        try:
            hierarchy = get_object_or_404(EmployeeReportingHierarchy, pk=pk)
            
            # Get old data for change tracking
            old_data = EmployeeReportingHierarchySerializer(hierarchy).data
            
            serializer = EmployeeReportingHierarchySerializer(hierarchy, data=request.data)
            if serializer.is_valid():
                with transaction.atomic():

                    error_message=""
                    existing_hierarchy = False

                    hierarchy_on_same_level=EmployeeReportingHierarchy.objects.filter(
                        employee=serializer.validated_data['employee'],
                        hierarchy_level=serializer.validated_data['hierarchy_level'],
                        is_active=True
                    ).first()

                    hierarchy_has_same_manager = EmployeeReportingHierarchy.objects.filter(
                        employee=serializer.validated_data['employee'],
                        manager=serializer.validated_data['manager'],
                        is_active=True
                    ).exclude(manager=old_data['manager']).first()

                    print(f"Hierarchy on same level: {hierarchy_on_same_level}")
                    print(f"Hierarchy has same manager: {hierarchy_has_same_manager}")

                    # Logics to check if there are existing hierarchy
                    if hierarchy_on_same_level and hierarchy_has_same_manager:
                        existing_hierarchy = True
                        error_message = f"Can not update Employee Hierarchy. Employee reporting hierarchy already exists on level - {hierarchy_on_same_level.hierarchy_level} with - {hierarchy_has_same_manager.manager.employee_full_name()} - {hierarchy_has_same_manager.manager.employee_id}. Please enter a different manager or hierarchy level."
                    elif hierarchy_on_same_level and not hierarchy_has_same_manager:
                        existing_hierarchy = True
                        error_message = f"Employee Reporting hierarchy already exists on level - {hierarchy_on_same_level.hierarchy_level} with - {hierarchy_on_same_level.manager.employee_full_name()} - {hierarchy_on_same_level.manager.employee_id}. Please choose a different level"
                    elif hierarchy_has_same_manager and not hierarchy_on_same_level:
                        existing_hierarchy = True
                        error_message = f"Employee Reporting hierarchy already exists with {hierarchy_has_same_manager.manager.employee_full_name()} - {hierarchy_has_same_manager.manager.employee_id} on level - {hierarchy_has_same_manager.hierarchy_level}. Please choose a different Employee to add as a manager."

                    if existing_hierarchy:
                        return Response(
                            {"error": error_message},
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
                        model_name='EmployeeReportingHierarchy',
                        record_id=pk,
                        changes=changes
                    )
                    
                    return Response(serializer.data)
            return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)
        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_404_NOT_FOUND)
    
    @action(detail=True, methods=['delete'])
    def delete_hierarchy(self, request, pk=None):
        """Delete an employee reporting hierarchy"""
        try:
            hierarchy = get_object_or_404(EmployeeReportingHierarchy, pk=pk)
            
            # Get data for logging before deleting
            hierarchy_data = EmployeeReportingHierarchySerializer(hierarchy).data
            
            with transaction.atomic():
                hierarchy.delete()
                
                # Log the delete action
                self.log_action(
                    request=request,
                    action='DELETE',
                    model_name='EmployeeReportingHierarchy',
                    record_id=pk,
                    changes=hierarchy_data
                )
                
                return Response(status=status.HTTP_204_NO_CONTENT)
        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_404_NOT_FOUND)
    
    @action(detail=False, methods=['post'])
    def bulk_update_hierarchy(self, request):
        """Bulk update employee reporting hierarchies"""
        serializer = BulkHierarchyUpdateSerializer(data=request.data)
        
        if serializer.is_valid():
            hierarchy_updates = serializer.validated_data['hierarchy_updates']
            updated_hierarchies = []
            errors = []
            
            with transaction.atomic():
                for update in hierarchy_updates:
                    try:
                        employee_id = update['employee_id']
                        manager_id = update.get('manager_id')
                        hierarchy_level = update.get('hierarchy_level', 1)
                        
                        # Get or create hierarchy for employee
                        hierarchy, created = EmployeeReportingHierarchy.objects.get_or_create(
                            employee_id=employee_id,
                            defaults={
                                'manager_id': manager_id,
                                'hierarchy_level': hierarchy_level,
                                'is_active': True
                            }
                        )
                        
                        if not created:
                            # Update existing hierarchy
                            old_data = EmployeeReportingHierarchySerializer(hierarchy).data
                            
                            hierarchy.manager_id = manager_id
                            hierarchy.hierarchy_level = hierarchy_level
                            hierarchy.is_active = True
                            hierarchy.save()
                            
                            new_data = EmployeeReportingHierarchySerializer(hierarchy).data
                            changes = self._get_changes(old_data, new_data)
                            
                            # Log individual update
                            self.log_action(
                                request=request,
                                action='UPDATE',
                                model_name='EmployeeReportingHierarchy',
                                record_id=str(hierarchy.id),
                                changes={
                                    'action': 'BULK_UPDATE',
                                    **changes
                                }
                            )
                        else:
                            # Log creation
                            self.log_action(
                                request=request,
                                action='CREATE',
                                model_name='EmployeeReportingHierarchy',
                                record_id=str(hierarchy.id),
                                changes={
                                    'action': 'BULK_CREATE',
                                    **EmployeeReportingHierarchySerializer(hierarchy).data
                                }
                            )
                        
                        updated_hierarchies.append({
                            'id': hierarchy.id,
                            'employee_id': employee_id,
                            'manager_id': manager_id,
                            'hierarchy_level': hierarchy_level,
                            'created': created
                        })
                        
                    except Exception as e:
                        errors.append({
                            'employee_id': employee_id,
                            'error': str(e)
                        })
                
                if errors and not updated_hierarchies:
                    transaction.set_rollback(True)
                    return Response(
                        {"error": "No hierarchies could be updated", "details": errors}, 
                        status=status.HTTP_400_BAD_REQUEST
                    )
                
                return Response({
                    'message': f'Successfully updated {len(updated_hierarchies)} hierarchies',
                    'updated_hierarchies': updated_hierarchies,
                    'errors': errors
                }, status=status.HTTP_200_OK)
        
        return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)
    
    @action(detail=False, methods=['post'])
    def deactivate_hierarchy(self, request):
        """Deactivate employee reporting hierarchy"""
        employee_id = request.data.get('employee_id')
        
        if not employee_id:
            return Response(
                {"error": "employee_id is required"}, 
                status=status.HTTP_400_BAD_REQUEST
            )
        
        try:
            hierarchy = get_object_or_404(
                EmployeeReportingHierarchy, 
                employee_id=employee_id, 
                is_active=True
            )
            
            with transaction.atomic():
                old_data = EmployeeReportingHierarchySerializer(hierarchy).data
                
                hierarchy.is_active = False
                hierarchy.save()
                
                new_data = EmployeeReportingHierarchySerializer(hierarchy).data
                changes = self._get_changes(old_data, new_data)
                
                # Log the update action
                self.log_action(
                    request=request,
                    action='UPDATE',
                    model_name='EmployeeReportingHierarchy',
                    record_id=str(hierarchy.id),
                    changes={
                        'action': 'DEACTIVATE',
                        **changes
                    }
                )
                
                return Response({
                    'message': 'Hierarchy deactivated successfully',
                    'hierarchy_id': hierarchy.id
                })
        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_404_NOT_FOUND)
    
    @action(detail=False, methods=['get'])
    def hierarchy_analytics(self, request):
        """Get analytics data for reporting hierarchy"""
        from django.db.models import Avg
        
        total_employees = EmployeeReportingHierarchy.objects.filter(is_active=True).count()
        total_managers = EmployeeReportingHierarchy.objects.filter(
            is_active=True, 
            manager__isnull=False
        ).values('manager').distinct().count()
        
        # Hierarchy level distribution
        hierarchy_levels = {}
        for level_data in EmployeeReportingHierarchy.objects.filter(is_active=True).values('hierarchy_level').annotate(count=Count('id')):
            hierarchy_levels[level_data['hierarchy_level']] = level_data['count']
        
        # Employees without manager
        employees_without_manager = EmployeeReportingHierarchy.objects.filter(
            is_active=True, 
            manager__isnull=True
        ).count()
        
        # Managers with most subordinates
        managers_with_subordinates = EmployeeReportingHierarchy.objects.filter(
            is_active=True, 
            manager__isnull=False
        ).values(
            'manager__employee_id', 
        ).annotate(
            subordinate_count=Count('id')
        ).order_by('-subordinate_count')[:5]
        
        # Average span of control
        avg_span = EmployeeReportingHierarchy.objects.filter(
            is_active=True, 
            manager__isnull=False
        ).values('manager').annotate(
            subordinate_count=Count('id')
        ).aggregate(Avg('subordinate_count'))['subordinate_count__avg'] or 0
        
        analytics_data = {
            'total_employees': total_employees,
            'total_managers': total_managers,
            'hierarchy_levels': hierarchy_levels,
            'employees_without_manager': employees_without_manager,
            'managers_with_most_subordinates': list(managers_with_subordinates),
            'average_span_of_control': round(avg_span, 2)
        }
        
        # Log the read action
        self.log_action(
            request=request,
            action='READ',
            model_name='EmployeeReportingHierarchy',
            record_id='analytics'
        )
        
        return Response(analytics_data)
    
    @action(detail=False, methods=['get'])
    def employees_by_level(self, request):
        """Get employees grouped by hierarchy level"""
        level = request.query_params.get('level')
        
        if level:
            queryset = self.get_queryset().filter(
                hierarchy_level=level, 
                is_active=True
            )
        else:
            queryset = self.get_queryset().filter(is_active=True)
        
        # Group by hierarchy level
        employees_by_level = {}
        for hierarchy in queryset:
            level = hierarchy.hierarchy_level
            if level not in employees_by_level:
                employees_by_level[level] = []
            
            employees_by_level[level].append({
                'employee_id': hierarchy.employee.employee_id,
                'employee_full_name': hierarchy.employee.employee_full_name(),
                'manager_id': hierarchy.manager.employee_id if hierarchy.manager else None,
                'manager_full_name': hierarchy.manager.employee_full_name() if hierarchy.manager else None
            })
        
        # Log the read action
        self.log_action(
            request=request,
            action='READ',
            model_name='EmployeeReportingHierarchy',
            record_id=f'by_level_{level}' if level else 'by_level_all'
        )
        
        return Response(employees_by_level)