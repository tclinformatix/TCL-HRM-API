from business_company.utils_audit import AuditLogMixin
from rest_framework.decorators import action
from rest_framework import viewsets, status
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from employee.models import EmployeeBasicInformation


class EmployeeDashboardViewSet(AuditLogMixin, viewsets.ViewSet):
    permission_classes = [IsAuthenticated]

    @action(detail=False, methods=['GET'], url_name='employee-hierarchy-tree', url_path='employee-hierarchy-tree')
    def employee_hierarchy_tree(self, request):
        """
        Employee Hierarchy Tree API - Shows organizational hierarchy for logged-in employee
        
        Query Parameters:
        - employee_id: Employee ID (optional if employee viewing own, required if admin)
        - scope: 'company', 'department', 'team' (default: 'department')
        - include_pictures: 'true' to include employee photos (default: 'true')
        - max_levels_up: Maximum levels above employee to show (default: 3)
        - max_levels_down: Maximum levels below employee to show (default: 3)
        """
        
        try:
            # Get query parameters
            employee_id = request.GET.get('employee_id')
            scope = request.GET.get('scope', 'department').lower()
            include_pictures = request.GET.get('include_pictures', 'true').lower() == 'true'
            max_levels_up = int(request.GET.get('max_levels_up', 3))
            max_levels_down = int(request.GET.get('max_levels_down', 3))
            
            # Validate scope
            if scope not in ['company', 'department', 'team']:
                return Response({
                    'error': 'Invalid scope. Use: company, department, or team.'
                }, status=status.HTTP_400_BAD_REQUEST)
            
            # Validate level limits
            if max_levels_up < 0 or max_levels_up > 10:
                return Response({
                    'error': 'max_levels_up must be between 0 and 10.'
                }, status=status.HTTP_400_BAD_REQUEST)
            
            if max_levels_down < 0 or max_levels_down > 10:
                return Response({
                    'error': 'max_levels_down must be between 0 and 10.'
                }, status=status.HTTP_400_BAD_REQUEST)
            
            # Determine target employee
            if employee_id:
                try:
                    employee = EmployeeBasicInformation.objects.get(employee_id=employee_id)
                except EmployeeBasicInformation.DoesNotExist:
                    return Response({
                        'error': f'Employee with ID {employee_id} not found.'
                    }, status=status.HTTP_404_NOT_FOUND)
            
            # Build hierarchy tree
            hierarchy_data = self._build_employee_hierarchy_tree(
                employee, scope, include_pictures, max_levels_up, max_levels_down, request
            )
            
            # Get additional analytics
            hierarchy_analytics = self._get_hierarchy_analytics(employee, scope)
            
            # Prepare response
            response_data = {
                'current_employee': {
                    'employee_id': employee.employee_id,
                    'employee_name': employee.employee_full_name(),
                    'department': employee.employee_department.name if employee.employee_department else None,
                    'designation': employee.employee_designation.title if employee.employee_designation else None,
                    'company': employee.employee_company.name if employee.employee_company else None,
                    'employee_photo_url': self._get_employee_photo_url(employee, request) if include_pictures else None
                },
                'hierarchy_info': {
                    'scope': scope,
                    'max_levels_up': max_levels_up,
                    'max_levels_down': max_levels_down,
                    'include_pictures': include_pictures
                },
                'hierarchy_analytics': hierarchy_analytics,
                'hierarchy_tree': hierarchy_data
            }
            
            return Response(response_data, status=status.HTTP_200_OK)
            
        except Exception as e:
            return Response({
                'error': f'An error occurred: {str(e)}'
            }, status=status.HTTP_500_INTERNAL_SERVER_ERROR)

    def _build_employee_hierarchy_tree(self, target_employee, scope, include_pictures, max_levels_up, max_levels_down, request):
        """Build complete hierarchy tree for the employee"""
        
        # Get all employees based on scope
        employees_queryset = self._get_employees_by_scope(target_employee, scope)
        
        # Get all active reporting relationships for these employees
        from employee.models import EmployeeReportingHierarchy
        hierarchies = EmployeeReportingHierarchy.objects.filter(
            employee__in=employees_queryset,
            is_active=True
        ).select_related('employee', 'manager')
        
        # Build employee data mapping
        employee_data = {}
        reporting_map = {}  # employee_id -> manager_id
        subordinates_map = {}  # manager_id -> [employee_ids]
        
        for emp in employees_queryset:
            employee_data[emp.employee_id] = {
                'employee_id': emp.employee_id,
                'employee_name': emp.employee_full_name(),
                'department': emp.employee_department.name if emp.employee_department else None,
                'department_id': emp.employee_department.id if emp.employee_department else None,
                'designation': emp.employee_designation.title if emp.employee_designation else None,
                'designation_weight': emp.employee_designation.designation_weight if emp.employee_designation else 0,
                'company': emp.employee_company.name if emp.employee_company else None,
                'employee_photo_url': self._get_employee_photo_url(emp, request) if include_pictures else None,
                'status': emp.employee_status,
                'is_current_employee': emp.employee_id == target_employee.employee_id,
                'subordinates': [],
                'level_from_target': 0  # Will be calculated later
            }
        
        # Build reporting relationships
        for hierarchy in hierarchies:
            emp_id = hierarchy.employee.employee_id
            manager_id = hierarchy.manager.employee_id if hierarchy.manager else None
            
            if manager_id and manager_id in employee_data:
                reporting_map[emp_id] = manager_id
                
                if manager_id not in subordinates_map:
                    subordinates_map[manager_id] = []
                subordinates_map[manager_id].append(emp_id)
        
        # Find root managers (employees with no manager or manager outside scope)
        root_managers = []
        for emp_id in employee_data.keys():
            if emp_id not in reporting_map or reporting_map[emp_id] not in employee_data:
                root_managers.append(emp_id)
        
        # Calculate levels from target employee
        self._calculate_levels_from_target(
            target_employee.employee_id, 
            employee_data, 
            reporting_map, 
            subordinates_map
        )
        
        # Build tree structure with level limits
        def build_tree_node(emp_id, current_level=0):
            if emp_id not in employee_data:
                return None
            
            emp_data = employee_data[emp_id].copy()
            emp_data['tree_level'] = current_level
            
            # Add subordinates if within level limit
            level_from_target = employee_data[emp_id]['level_from_target']
            if (level_from_target >= 0 and level_from_target < max_levels_down) or \
               (level_from_target < 0 and abs(level_from_target) <= max_levels_up):
                
                if emp_id in subordinates_map:
                    # Sort subordinates by designation weight (higher weight = higher position)
                    sorted_subordinates = sorted(
                        subordinates_map[emp_id],
                        key=lambda x: employee_data[x]['designation_weight'],
                        reverse=True
                    )
                    
                    for sub_id in sorted_subordinates:
                        sub_level_from_target = employee_data[sub_id]['level_from_target']
                        # Only include if within level limits
                        if sub_level_from_target <= max_levels_down:
                            sub_node = build_tree_node(sub_id, current_level + 1)
                            if sub_node:
                                emp_data['subordinates'].append(sub_node)
            
            # Add additional info
            emp_data['direct_subordinates_count'] = len(subordinates_map.get(emp_id, []))
            emp_data['total_subordinates_count'] = self._count_total_subordinates(emp_id, subordinates_map)
            
            return emp_data
        
        # Build the tree starting from appropriate root
        target_level = employee_data[target_employee.employee_id]['level_from_target']
        
        # Find the best root to start the tree from
        tree_root = self._find_tree_root(
            target_employee.employee_id, 
            employee_data, 
            reporting_map, 
            max_levels_up
        )
        
        if tree_root:
            hierarchy_tree = build_tree_node(tree_root)
        else:
            # Fallback: create tree with target employee as root
            hierarchy_tree = build_tree_node(target_employee.employee_id)
        
        return hierarchy_tree

    def _get_employees_by_scope(self, target_employee, scope):
        """Get employees based on the specified scope"""
        
        if scope == 'company':
            # All employees in the same company
            return EmployeeBasicInformation.objects.filter(
                employee_company=target_employee.employee_company,
                employee_status='Active'
            ).select_related('employee_department', 'employee_designation', 'employee_company')
        
        elif scope == 'department':
            # All employees in the same department
            if target_employee.employee_department:
                return EmployeeBasicInformation.objects.filter(
                    employee_department=target_employee.employee_department,
                    employee_status='Active'
                ).select_related('employee_department', 'employee_designation', 'employee_company')
            else:
                # If no department, show only the employee
                return EmployeeBasicInformation.objects.filter(
                    employee_id=target_employee.employee_id
                )
        
        else:  # team
            # Employee and their direct reports + direct manager
            from employee.models import EmployeeReportingHierarchy
            
            team_employee_ids = {target_employee.employee_id}
            
            # Add direct subordinates
            direct_subordinates = EmployeeReportingHierarchy.objects.filter(
                manager=target_employee,
                is_active=True
            ).values_list('employee__employee_id', flat=True)
            team_employee_ids.update(direct_subordinates)
            
            # Add direct manager
            direct_manager = EmployeeReportingHierarchy.objects.filter(
                employee=target_employee,
                is_active=True
            ).first()
            if direct_manager and direct_manager.manager:
                team_employee_ids.add(direct_manager.manager.employee_id)
            
            return EmployeeBasicInformation.objects.filter(
                employee_id__in=team_employee_ids,
                employee_status='Active'
            ).select_related('employee_department', 'employee_designation', 'employee_company')

    def _calculate_levels_from_target(self, target_emp_id, employee_data, reporting_map, subordinates_map):
        """Calculate relative levels from target employee (0 = target, +ve = below, -ve = above)"""
        
        # BFS to calculate levels
        from collections import deque
        
        visited = set()
        queue = deque([(target_emp_id, 0)])
        
        while queue:
            emp_id, level = queue.popleft()
            
            if emp_id in visited:
                continue
            
            visited.add(emp_id)
            
            if emp_id in employee_data:
                employee_data[emp_id]['level_from_target'] = level
            
            # Add manager (higher level, negative)
            if emp_id in reporting_map:
                manager_id = reporting_map[emp_id]
                if manager_id not in visited and manager_id in employee_data:
                    queue.append((manager_id, level - 1))
            
            # Add subordinates (lower level, positive)
            if emp_id in subordinates_map:
                for sub_id in subordinates_map[emp_id]:
                    if sub_id not in visited and sub_id in employee_data:
                        queue.append((sub_id, level + 1))

    def _find_tree_root(self, target_emp_id, employee_data, reporting_map, max_levels_up):
        """Find the appropriate root for the tree based on level limits"""
        
        current_emp = target_emp_id
        levels_up = 0
        
        # Go up the hierarchy until we reach max_levels_up or find a root
        while levels_up < max_levels_up and current_emp in reporting_map:
            manager_id = reporting_map[current_emp]
            if manager_id in employee_data:
                current_emp = manager_id
                levels_up += 1
            else:
                break
        
        return current_emp

    def _count_total_subordinates(self, emp_id, subordinates_map):
        """Recursively count total subordinates"""
        
        if emp_id not in subordinates_map:
            return 0
        
        total = len(subordinates_map[emp_id])
        
        for sub_id in subordinates_map[emp_id]:
            total += self._count_total_subordinates(sub_id, subordinates_map)
        
        return total

    def _get_hierarchy_analytics(self, target_employee, scope):
        """Get analytics about the hierarchy"""
        
        employees_queryset = self._get_employees_by_scope(target_employee, scope)
        
        from employee.models import EmployeeReportingHierarchy
        hierarchies = EmployeeReportingHierarchy.objects.filter(
            employee__in=employees_queryset,
            is_active=True
        )
        
        total_employees = employees_queryset.count()
        total_managers = hierarchies.filter(manager__isnull=False).values('manager').distinct().count()
        employees_without_manager = total_employees - hierarchies.count()
        
        # Calculate span of control
        manager_subordinate_counts = {}
        for hierarchy in hierarchies:
            if hierarchy.manager:
                manager_id = hierarchy.manager.employee_id
                manager_subordinate_counts[manager_id] = manager_subordinate_counts.get(manager_id, 0) + 1
        
        avg_span_of_control = (
            sum(manager_subordinate_counts.values()) / len(manager_subordinate_counts)
            if manager_subordinate_counts else 0
        )
        
        # Find managers with most subordinates
        top_managers = sorted(
            manager_subordinate_counts.items(),
            key=lambda x: x[1],
            reverse=True
        )[:5]
        
        managers_with_most_subordinates = []
        for manager_id, count in top_managers:
            try:
                manager = EmployeeBasicInformation.objects.get(employee_id=manager_id)
                managers_with_most_subordinates.append({
                    'manager_id': manager_id,
                    'manager_name': manager.employee_full_name(),
                    'subordinates_count': count,
                    'department': manager.employee_department.name if manager.employee_department else None
                })
            except EmployeeBasicInformation.DoesNotExist:
                continue
        
        # Calculate hierarchy depth
        hierarchy_levels = {}
        for emp in employees_queryset:
            level = self._calculate_employee_hierarchy_level(emp, hierarchies)
            hierarchy_levels[level] = hierarchy_levels.get(level, 0) + 1
        
        return {
            'scope': scope.title(),
            'total_employees': total_employees,
            'total_managers': total_managers,
            'employees_without_manager': employees_without_manager,
            'average_span_of_control': round(avg_span_of_control, 2),
            'max_hierarchy_depth': max(hierarchy_levels.keys()) if hierarchy_levels else 0,
            'hierarchy_levels_distribution': hierarchy_levels,
            'managers_with_most_subordinates': managers_with_most_subordinates,
            'target_employee_info': {
                'has_manager': hierarchies.filter(employee=target_employee).exists(),
                'direct_subordinates': hierarchies.filter(manager=target_employee).count(),
                'hierarchy_level': self._calculate_employee_hierarchy_level(target_employee, hierarchies)
            }
        }

    def _calculate_employee_hierarchy_level(self, employee, hierarchies):
        """Calculate how many levels deep an employee is (0 = top level)"""
        
        level = 0
        current_employee = employee
        visited = set()
        
        while current_employee:
            if current_employee.employee_id in visited:
                break  # Circular reference protection
            
            visited.add(current_employee.employee_id)
            
            # Find manager
            hierarchy = hierarchies.filter(employee=current_employee).first()
            if hierarchy and hierarchy.manager:
                current_employee = hierarchy.manager
                level += 1
            else:
                break
        
        return level

    def _get_employee_photo_url(self, employee, request=None):
        """Get employee photo URL"""
        if employee.employee_photo:
            if request:
                return request.build_absolute_uri(employee.employee_photo.url)
            else:
                # For cases where request is not available
                return employee.employee_photo.url
        return None