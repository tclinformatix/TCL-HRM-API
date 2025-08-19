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
        """Get hierarchical tree structure of employees with detailed information"""
        try:
            # Get all active hierarchies
            all_hierarchies = self.get_queryset().filter(is_active=True)
            
            # Get set of all employee IDs in hierarchy
            all_employee_ids = set(
                all_hierarchies.values_list('employee__employee_id', flat=True)
            )
            
            # Find top-level employees (those whose managers are not in the hierarchy or have no manager)
            top_level_hierarchies = []
            
            for hierarchy in all_hierarchies:
                if (not hierarchy.manager or 
                    hierarchy.manager.employee_id not in all_employee_ids):
                    top_level_hierarchies.append(hierarchy)
            
            # Build tree for each top-level employee
            tree_data = []
            for hierarchy in top_level_hierarchies:
                tree_node = self._build_detailed_tree_node(
                    request,hierarchy, all_hierarchies, all_employee_ids
                )
                tree_data.append(tree_node)
            
            # Prepare response in the same format as filtered_hierarchy_tree
            response_data = {
                'filters_applied': {
                    'company_id': None,
                    'location_id': None,
                    'department_id': None,
                    'employee_id': None
                },
                'total_employees_in_tree': len(all_employee_ids),
                'tree_data': tree_data
            }
            
            # Log the read action
            self.log_action(
                request=request,
                action='READ',
                model_name='EmployeeReportingHierarchy',
                record_id='hierarchy_tree'
            )
            
            return Response(response_data)
            
        except Exception as e:
            return Response(
                {"error": f"Error building hierarchy tree: {str(e)}"}, 
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )
        
    def _build_detailed_tree_node(self,request,employee_hierarchy, all_hierarchies, all_employee_ids):
        """
        Build detailed hierarchy tree node with all employee information
        (Similar to _build_filtered_tree_node but for all employees)
        """
        # Get subordinates within the hierarchy
        subordinates_hierarchies = [
            h for h in all_hierarchies 
            if (h.manager and 
                h.manager.employee_id == employee_hierarchy.employee.employee_id and
                h.employee.employee_id in all_employee_ids)
        ]
        
        # Build tree node with detailed information
        tree_node = {
            'employee_id': employee_hierarchy.employee.employee_id,
            'employee_name': employee_hierarchy.employee.employee_full_name(),
            'employee_photo':request.build_absolute_uri(employee_hierarchy.employee.employee_photo.url),
            'hierarchy_level': employee_hierarchy.hierarchy_level,
            'is_active': employee_hierarchy.is_active,
            'company_name': employee_hierarchy.employee.employee_company.name if employee_hierarchy.employee.employee_company else None,
            'department_name': employee_hierarchy.employee.employee_department.name if employee_hierarchy.employee.employee_department else None,
            'appointment_location': employee_hierarchy.employee.employee_appointment_location.name if employee_hierarchy.employee.employee_appointment_location else None,
            'working_location': employee_hierarchy.employee.employee_working_location.name if employee_hierarchy.employee.employee_working_location else None,
            'designation': employee_hierarchy.employee.employee_designation.title if employee_hierarchy.employee.employee_designation else None,
            'subordinates': [],
            'direct_subordinates_count': len(subordinates_hierarchies),
            'total_subordinates_count': 0
        }
        
        # Recursively build subordinate nodes
        total_subordinates = 0
        for sub_hierarchy in subordinates_hierarchies:
            sub_node = self._build_detailed_tree_node(
                request,sub_hierarchy, all_hierarchies, all_employee_ids
            )
            tree_node['subordinates'].append(sub_node)
            total_subordinates += 1 + sub_node['total_subordinates_count']
        
        tree_node['total_subordinates_count'] = total_subordinates
        
        return tree_node
    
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
        pk = request.data.get('pk')
        
        if not pk:
            return Response(
                {"error": "pk is required"}, 
                status=status.HTTP_400_BAD_REQUEST
            )
        
        try:
            hierarchy = get_object_or_404(
                EmployeeReportingHierarchy, 
                pk=pk,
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
    
    @action(detail=False, methods=['get'])
    def filtered_hierarchy_tree(self, request):
        """
        Get hierarchical tree structure of employees based on filter parameters
        Query params: company, location, department, employee
        """
        # Get query parameters
        company_id = request.query_params.get('company')
        location_id = request.query_params.get('location')
        department_id = request.query_params.get('department')
        employee_id = request.query_params.get('employee')
        
        # Validate required company parameter
        if not company_id:
            return Response(
                {"error": "company parameter is required"}, 
                status=status.HTTP_400_BAD_REQUEST
            )
        
        try:
            # Start with base queryset of active hierarchies
            hierarchy_queryset = self.get_queryset().filter(is_active=True)
            
            if employee_id:
                # Special handling for employee-specific requests
                # Get the employee and all their subordinates (recursive)
                filtered_hierarchies = self._get_employee_and_subordinates_hierarchy(
                    employee_id, company_id, location_id, department_id
                )
            else:
                # Regular filtering for company/location/department
                # Filter employees based on company
                employee_filter = Q(employee__employee_company_id=company_id)
                
                # Add location filter if provided
                if location_id:
                    employee_filter &= (
                        Q(employee__employee_appointment_location_id=location_id) |
                        Q(employee__employee_working_location_id=location_id)
                    )
                
                # Add department filter if provided
                if department_id:
                    employee_filter &= Q(employee__employee_department_id=department_id)
                
                # Apply filters to get relevant hierarchies
                filtered_hierarchies = hierarchy_queryset.filter(employee_filter)
            
            # Get set of filtered employee IDs
            filtered_employee_ids = set(
                filtered_hierarchies.values_list('employee__employee_id', flat=True)
            )
            
            # If we have a specific employee, return their hierarchy chain
            if employee_id:
                tree_data = self._build_employee_hierarchy_chain(request,employee_id, filtered_hierarchies)
            else:
                # Find top-level employees in the filtered set
                # (those whose managers are not in the filtered set or have no manager)
                top_level_hierarchies = []
                
                for hierarchy in filtered_hierarchies:
                    if (not hierarchy.manager or 
                        hierarchy.manager.employee_id not in filtered_employee_ids):
                        top_level_hierarchies.append(hierarchy)
                
                # Build tree for each top-level employee
                tree_data = []
                for hierarchy in top_level_hierarchies:
                    tree_node = self._build_filtered_tree_node(
                        request,hierarchy, filtered_hierarchies, filtered_employee_ids
                    )
                    tree_data.append(tree_node)
            
            # Prepare response metadata
            response_data = {
                'filters_applied': {
                    'company_id': company_id,
                    'location_id': location_id,
                    'department_id': department_id,
                    'employee_id': employee_id
                },
                'total_employees_in_tree': len(filtered_employee_ids),
                'tree_data': tree_data
            }
            
            # Log the read action
            filter_description = f"company_{company_id}"
            if location_id:
                filter_description += f"_location_{location_id}"
            if department_id:
                filter_description += f"_department_{department_id}"
            if employee_id:
                filter_description += f"_employee_{employee_id}"
                
            self.log_action(
                request=request,
                action='READ',
                model_name='EmployeeReportingHierarchy',
                record_id=f'filtered_hierarchy_tree_{filter_description}'
            )
            
            return Response(response_data)
            
        except Exception as e:
            return Response(
                {"error": f"Error building hierarchy tree: {str(e)}"}, 
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )
        
    def _get_employee_and_subordinates_hierarchy(self, employee_id, company_id, location_id=None, department_id=None):
        """
        Get hierarchy records for an employee and all their subordinates (recursively)
        """
        from django.db.models import Q
        
        # Start with base filter for company
        base_filter = Q(employee__employee_company_id=company_id, is_active=True)
        
        # Add location filter if provided
        if location_id:
            base_filter &= (
                Q(employee__employee_appointment_location_id=location_id) |
                Q(employee__employee_working_location_id=location_id)
            )
        
        # Add department filter if provided
        if department_id:
            base_filter &= Q(employee__employee_department_id=department_id)
        
        # Get all hierarchies matching the base filter
        all_filtered_hierarchies = EmployeeReportingHierarchy.objects.filter(base_filter)
        
        # Find the specific employee's hierarchy record
        target_employee_hierarchy = all_filtered_hierarchies.filter(
            employee__employee_id=employee_id
        ).first()
        
        if not target_employee_hierarchy:
            # Return empty queryset if employee not found
            return EmployeeReportingHierarchy.objects.none()
        
        # Get all subordinates recursively
        subordinate_ids = self._get_all_subordinate_ids(employee_id, all_filtered_hierarchies)
        subordinate_ids.add(employee_id)  # Include the employee themselves
        
        # Return hierarchies for the employee and all their subordinates
        return all_filtered_hierarchies.filter(employee__employee_id__in=subordinate_ids)

    def _get_all_subordinate_ids(self, manager_employee_id, all_hierarchies):
        """
        Recursively get all subordinate employee IDs for a given manager
        """
        subordinate_ids = set()
        
        # Get direct subordinates
        direct_subordinates = all_hierarchies.filter(
            manager__employee_id=manager_employee_id
        )
        
        for subordinate in direct_subordinates:
            subordinate_id = subordinate.employee.employee_id
            subordinate_ids.add(subordinate_id)
            
            # Recursively get subordinates of this subordinate
            nested_subordinates = self._get_all_subordinate_ids(subordinate_id, all_hierarchies)
            subordinate_ids.update(nested_subordinates)
        
        return subordinate_ids

    def _build_filtered_tree_node(self,request,employee_hierarchy, all_filtered_hierarchies, filtered_employee_ids):
        """
        Recursively build hierarchy tree node for filtered employees
        """
        # Get subordinates within the filtered set
        subordinates_hierarchies = [
            h for h in all_filtered_hierarchies 
            if (h.manager and 
                h.manager.employee_id == employee_hierarchy.employee.employee_id and
                h.employee.employee_id in filtered_employee_ids)
        ]
        
        # Build tree node
        tree_node = {
            'employee_id': employee_hierarchy.employee.employee_id,
            'employee_name': employee_hierarchy.employee.employee_full_name(),
            'employee_photo': request.build_absolute_uri(employee_hierarchy.employee.employee_photo.url),
            'hierarchy_level': employee_hierarchy.hierarchy_level,
            'is_active': employee_hierarchy.is_active,
            'company_name': employee_hierarchy.employee.employee_company.name if employee_hierarchy.employee.employee_company else None,
            'department_name': employee_hierarchy.employee.employee_department.name if employee_hierarchy.employee.employee_department else None,
            'appointment_location': employee_hierarchy.employee.employee_appointment_location.name if employee_hierarchy.employee.employee_appointment_location else None,
            'working_location': employee_hierarchy.employee.employee_working_location.name if employee_hierarchy.employee.employee_working_location else None,
            'designation': employee_hierarchy.employee.employee_designation.title if employee_hierarchy.employee.employee_designation else None,
            'subordinates': [],
            'direct_subordinates_count': len(subordinates_hierarchies),
            'total_subordinates_count': 0
        }
        
        # Recursively build subordinate nodes
        total_subordinates = 0
        for sub_hierarchy in subordinates_hierarchies:
            sub_node = self._build_filtered_tree_node(
                request,sub_hierarchy, all_filtered_hierarchies, filtered_employee_ids
            )
            tree_node['subordinates'].append(sub_node)
            total_subordinates += 1 + sub_node['total_subordinates_count']
        
        tree_node['total_subordinates_count'] = total_subordinates
        
        return tree_node

    def _build_employee_hierarchy_chain(self, request, employee_id, filtered_hierarchies):
        """
        Build hierarchy chain for a specific employee (upward and downward)
        Handles multiple hierarchy records for the same employee
        """
        try:
            # Get ALL hierarchy records for the specific employee
            employee_hierarchies = filtered_hierarchies.filter(
                employee__employee_id=employee_id
            )
            
            if not employee_hierarchies.exists():
                return {
                    'employee_id': employee_id,
                    'message': 'Employee not found in hierarchy or not active',
                    'upward_chain': [],
                    'employee_details': None,
                    'downward_tree': []
                }
            
            # Get employee details from the first hierarchy record
            primary_hierarchy = employee_hierarchies.first()
            employee_details = {
                'employee_id': primary_hierarchy.employee.employee_id,
                'employee_name': primary_hierarchy.employee.employee_full_name(),
                'employee_photo': request.build_absolute_uri(primary_hierarchy.employee.employee_photo.url),
                'hierarchy_level': primary_hierarchy.hierarchy_level,
                'designation': primary_hierarchy.employee.employee_designation.title if primary_hierarchy.employee.employee_designation else None,
                'department_name': primary_hierarchy.employee.employee_department.name if primary_hierarchy.employee.employee_department else None,
                'company_name': primary_hierarchy.employee.employee_company.name if primary_hierarchy.employee.employee_company else None
            }
            
            # Build upward chain from ALL hierarchy records
            all_managers = {}
            
            # Process each hierarchy record for this employee
            for employee_hierarchy in employee_hierarchies:
                # Add direct manager from this hierarchy record
                if employee_hierarchy.manager:
                    manager_id = employee_hierarchy.manager.employee_id
                    
                    # Get manager's hierarchy info
                    manager_hierarchy = EmployeeReportingHierarchy.objects.filter(
                        employee=employee_hierarchy.manager,
                        is_active=True
                    ).first()
                    
                    if manager_hierarchy and manager_id not in all_managers:
                        all_managers[manager_id] = {
                            'employee_id': manager_hierarchy.employee.employee_id,
                            'employee_name': manager_hierarchy.employee.employee_full_name(),
                            'employee_photo': request.build_absolute_uri(manager_hierarchy.employee.employee_photo.url),
                            'hierarchy_level': manager_hierarchy.hierarchy_level,
                            'designation': manager_hierarchy.employee.employee_designation.title if manager_hierarchy.employee.employee_designation else None,
                            'department_name': manager_hierarchy.employee.employee_department.name if manager_hierarchy.employee.employee_department else None
                        }
                        
                        # Follow the chain upward for this manager
                        current_hierarchy = manager_hierarchy
                        visited = {manager_id}
                        
                        while (current_hierarchy.manager and 
                            current_hierarchy.manager.employee_id not in visited):
                            next_manager_id = current_hierarchy.manager.employee_id
                            visited.add(next_manager_id)
                            
                            next_manager_hierarchy = EmployeeReportingHierarchy.objects.filter(
                                employee=current_hierarchy.manager,
                                is_active=True
                            ).first()
                            
                            if next_manager_hierarchy and next_manager_id not in all_managers:
                                all_managers[next_manager_id] = {
                                    'employee_id': next_manager_hierarchy.employee.employee_id,
                                    'employee_name': next_manager_hierarchy.employee.employee_full_name(),
                                    'employee_photo': request.build_absolute_uri(next_manager_hierarchy.employee.employee_photo.url),
                                    'hierarchy_level': next_manager_hierarchy.hierarchy_level,
                                    'designation': next_manager_hierarchy.employee.employee_designation.title if next_manager_hierarchy.employee.employee_designation else None,
                                    'department_name': next_manager_hierarchy.employee.employee_department.name if next_manager_hierarchy.employee.employee_department else None
                                }
                                current_hierarchy = next_manager_hierarchy
                            else:
                                break
            
            # Sort upward chain by hierarchy level (top-down)
            upward_chain = sorted(all_managers.values(), key=lambda x: x['hierarchy_level'])
            
            # Get filtered employee IDs for building downward tree
            filtered_employee_ids = set(
                filtered_hierarchies.values_list('employee__employee_id', flat=True)
            )
            
            # Build downward tree using the primary hierarchy record
            downward_tree_node = self._build_filtered_tree_node(
                request, primary_hierarchy, filtered_hierarchies, filtered_employee_ids
            )
            
            return {
                'employee_id': employee_id,
                'upward_chain': upward_chain,
                'employee_details': employee_details,
                'downward_tree': downward_tree_node['subordinates']  # Only show subordinates
            }
            
        except Exception as e:
            return {
                'employee_id': employee_id,
                'error': f"Error building employee hierarchy chain: {str(e)}",
                'upward_chain': [],
                'employee_details': None,
                'downward_tree': []
            }
        
        