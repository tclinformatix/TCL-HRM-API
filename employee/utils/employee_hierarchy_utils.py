from django.db.models import Count
from employee.models import EmployeeReportingHierarchy, EmployeeBasicInformation
from typing import List, Dict


class HierarchyValidator:
    """
    Utility class for validating reporting hierarchy operations
    """
    
    @staticmethod
    def validate_circular_reporting(employee_id: int, manager_id: int) -> bool:
        """
        Check if setting a reporting relationship would create a circular dependency
        
        Args:
            employee_id: ID of the employee
            manager_id: ID of the proposed manager
            
        Returns:
            True if circular dependency would be created, False otherwise
        """
        if employee_id == manager_id:
            return True
        
        # Check if manager reports to employee (directly or indirectly)
        current_manager_id = manager_id
        visited = set()
        
        while current_manager_id:
            if current_manager_id in visited:
                # Already visited - circular dependency in existing structure
                return True
            
            if current_manager_id == employee_id:
                # Manager reports to employee
                return True
            
            visited.add(current_manager_id)
            
            # Get the next level manager
            try:
                next_hierarchy = EmployeeReportingHierarchy.objects.get(
                    employee_id=current_manager_id, 
                    is_active=True
                )
                current_manager_id = next_hierarchy.manager_id
            except EmployeeReportingHierarchy.DoesNotExist:
                break
        
        return False
    
    @staticmethod
    def validate_hierarchy_level_basic(hierarchy_level: int) -> bool:
        """
        Basic validation for hierarchy level (must be positive)
        
        Args:
            hierarchy_level: Proposed hierarchy level for employee
            
        Returns:
            True if hierarchy level is valid, False otherwise
        """
        return hierarchy_level >= 1
    
    @staticmethod
    def validate_bulk_hierarchy_update(hierarchy_updates: List[Dict]) -> List[str]:
        """
        Validate a bulk hierarchy update for potential issues
        
        Args:
            hierarchy_updates: List of hierarchy update dictionaries
            
        Returns:
            List of validation error messages
        """
        errors = []
        
        # Check for duplicate employees in the update
        employee_ids = [update.get('employee_id') for update in hierarchy_updates]
        if len(employee_ids) != len(set(employee_ids)):
            errors.append("Duplicate employee IDs found in bulk update")
        
        # Validate each update individually
        for i, update in enumerate(hierarchy_updates):
            employee_id = update.get('employee_id')
            manager_id = update.get('manager_id')
            hierarchy_level = update.get('hierarchy_level', 1)
            
            # Check for circular reporting
            if manager_id and HierarchyValidator.validate_circular_reporting(employee_id, manager_id):
                errors.append(f"Update {i+1}: Circular reporting detected for employee {employee_id}")
            
            # Basic hierarchy level validation
            if not HierarchyValidator.validate_hierarchy_level_basic(hierarchy_level):
                errors.append(f"Update {i+1}: Invalid hierarchy level for employee {employee_id}")
        
        return errors


class HierarchyAnalyzer:
    """
    Utility class for analyzing reporting hierarchy data
    """
    
    @staticmethod
    def get_employee_reporting_chain(employee_id: int) -> List[Dict]:
        """
        Get the complete reporting chain for an employee (from employee to top-level manager)
        
        Args:
            employee_id: ID of the employee
            
        Returns:
            List of dictionaries representing the reporting chain
        """
        chain = []
        current_employee_id = employee_id
        visited = set()
        
        while current_employee_id and current_employee_id not in visited:
            visited.add(current_employee_id)
            
            try:
                hierarchy = EmployeeReportingHierarchy.objects.select_related(
                    'employee', 'manager'
                ).get(employee_id=current_employee_id, is_active=True)
                
                chain.append({
                    'employee_id': hierarchy.employee.employee_id,
                    'employee_name': hierarchy.employee.employee_full_name(),
                    'hierarchy_level': hierarchy.hierarchy_level,
                    'manager_id': hierarchy.manager.employee_id if hierarchy.manager else None,
                    'manager_name': hierarchy.manager.employee_full_name() if hierarchy.manager else None
                })
                
                current_employee_id = hierarchy.manager_id
            except EmployeeReportingHierarchy.DoesNotExist:
                break
        
        return chain
    
    @staticmethod
    def get_all_subordinates(manager_id: int, include_indirect: bool = True) -> List[Dict]:
        """
        Get all subordinates for a manager
        
        Args:
            manager_id: ID of the manager
            include_indirect: Whether to include indirect subordinates
            
        Returns:
            List of dictionaries representing subordinates
        """
        direct_subordinates = EmployeeReportingHierarchy.objects.filter(
            manager_id=manager_id, 
            is_active=True
        ).select_related('employee')
        
        subordinates = []
        
        for hierarchy in direct_subordinates:
            subordinate = {
                'employee_id': hierarchy.employee.employee_id,
                'employee_full_name': hierarchy.employee.employee_full_name(),
                'hierarchy_level': hierarchy.hierarchy_level,
                'is_direct': True
            }
            subordinates.append(subordinate)
            
            # Recursively get indirect subordinates if requested
            if include_indirect:
                indirect_subordinates = HierarchyAnalyzer.get_all_subordinates(
                    hierarchy.employee_id, 
                    include_indirect=True
                )
                for indirect in indirect_subordinates:
                    indirect['is_direct'] = False
                subordinates.extend(indirect_subordinates)
        
        return subordinates
    
    @staticmethod
    def get_hierarchy_metrics() -> Dict:
        """
        Get comprehensive metrics about the reporting hierarchy
        
        Returns:
            Dictionary containing various hierarchy metrics
        """
        from django.db.models import Avg, Max, Min
        
        total_employees = EmployeeReportingHierarchy.objects.filter(is_active=True).count()
        
        # Managers and their subordinate counts
        manager_stats = EmployeeReportingHierarchy.objects.filter(
            is_active=True, 
            manager__isnull=False
        ).values('manager_id').annotate(
            subordinate_count=Count('id')
        ).aggregate(
            avg_subordinates=Avg('subordinate_count'),
            max_subordinates=Max('subordinate_count'),
            min_subordinates=Min('subordinate_count')
        )
        
        # Hierarchy depth
        hierarchy_depth = EmployeeReportingHierarchy.objects.filter(
            is_active=True
        ).aggregate(
            max_level=Max('hierarchy_level'),
            min_level=Min('hierarchy_level')
        )
        
        # Top-level employees (no manager)
        top_level_count = EmployeeReportingHierarchy.objects.filter(
            is_active=True, 
            manager__isnull=True
        ).count()
        
        # Leaf employees (no subordinates)
        managers_with_subordinates = set(
            EmployeeReportingHierarchy.objects.filter(
                is_active=True, 
                manager__isnull=False
            ).values_list('manager_id', flat=True)
        )
        
        all_employees = set(
            EmployeeReportingHierarchy.objects.filter(
                is_active=True
            ).values_list('employee_id', flat=True)
        )
        
        leaf_employees_count = len(all_employees - managers_with_subordinates)
        
        return {
            'total_employees': total_employees,
            'total_managers': len(managers_with_subordinates),
            'top_level_employees': top_level_count,
            'leaf_employees': leaf_employees_count,
            'average_subordinates_per_manager': round(manager_stats['avg_subordinates'] or 0, 2),
            'max_subordinates_per_manager': manager_stats['max_subordinates'] or 0,
            'min_subordinates_per_manager': manager_stats['min_subordinates'] or 0,
            'hierarchy_depth': (hierarchy_depth['max_level'] or 0) - (hierarchy_depth['min_level'] or 0) + 1,
            'max_hierarchy_level': hierarchy_depth['max_level'] or 0,
            'min_hierarchy_level': hierarchy_depth['min_level'] or 0
        }
    
    @staticmethod
    def find_potential_hierarchy_issues() -> Dict:
        """
        Identify potential issues in the hierarchy structure
        
        Returns:
            Dictionary containing lists of potential issues
        """
        issues = {
            'circular_dependencies': [],
            'orphaned_employees': [],
            'multiple_active_hierarchies': []
        }
        
        # Check for employees with multiple active hierarchies
        duplicate_hierarchies = EmployeeReportingHierarchy.objects.filter(
            is_active=True
        ).values('employee_id').annotate(
            count=Count('id')
        ).filter(count__gt=1)
        
        for dup in duplicate_hierarchies:
            issues['multiple_active_hierarchies'].append({
                'employee_id': dup['employee_id'],
                'count': dup['count']
            })
        
        # Check for orphaned employees (manager exists but has no hierarchy record)
        hierarchies = EmployeeReportingHierarchy.objects.filter(
            is_active=True, 
            manager__isnull=False
        ).select_related('manager')
        
        for hierarchy in hierarchies:
            try:
                manager_hierarchy = EmployeeReportingHierarchy.objects.get(
                    employee=hierarchy.manager, 
                    is_active=True
                )
            except EmployeeReportingHierarchy.DoesNotExist:
                # Manager doesn't have a hierarchy record
                issues['orphaned_employees'].append({
                    'employee_id': hierarchy.employee.employee_id,
                    'manager_id': hierarchy.manager.employee_id,
                    'issue': 'Manager has no hierarchy record'
                })
        
        return issues


class HierarchyImporter:
    """
    Utility class for importing hierarchy data from external sources
    """
    
    @staticmethod
    def import_from_csv_data(csv_data: List[Dict]) -> Dict:
        """
        Import hierarchy data from CSV format
        
        Args:
            csv_data: List of dictionaries containing hierarchy data
            
        Returns:
            Dictionary containing import results
        """
        results = {
            'imported': 0,
            'updated': 0,
            'errors': [],
            'warnings': []
        }
        
        # Validate CSV data structure
        required_fields = ['employee_id', 'hierarchy_level']
        optional_fields = ['manager_id', 'is_active']
        
        for i, row in enumerate(csv_data):
            row_num = i + 1
            
            # Check required fields
            missing_fields = [field for field in required_fields if field not in row or not row[field]]
            if missing_fields:
                results['errors'].append(f"Row {row_num}: Missing required fields: {missing_fields}")
                continue
            
            try:
                employee_id = row['employee_id']
                manager_id = row.get('manager_id')
                hierarchy_level = int(row['hierarchy_level'])
                is_active = row.get('is_active', 'true').lower() == 'true'
                
                # Validate employee exists
                try:
                    employee = EmployeeBasicInformation.objects.get(employee_id=employee_id)
                except EmployeeBasicInformation.DoesNotExist:
                    results['errors'].append(f"Row {row_num}: Employee {employee_id} does not exist")
                    continue
                
                # Validate manager exists if provided
                manager = None
                if manager_id:
                    try:
                        manager = EmployeeBasicInformation.objects.get(employee_id=manager_id)
                    except EmployeeBasicInformation.DoesNotExist:
                        results['errors'].append(f"Row {row_num}: Manager {manager_id} does not exist")
                        continue
                
                # Check for circular reporting
                if manager_id and HierarchyValidator.validate_circular_reporting(employee.id, manager.id):
                    results['errors'].append(f"Row {row_num}: Circular reporting detected")
                    continue
                
                # Basic hierarchy level validation
                if not HierarchyValidator.validate_hierarchy_level_basic(hierarchy_level):
                    results['errors'].append(f"Row {row_num}: Invalid hierarchy level")
                    continue
                
                # Create or update hierarchy
                hierarchy, created = EmployeeReportingHierarchy.objects.update_or_create(
                    employee=employee,
                    defaults={
                        'manager': manager,
                        'hierarchy_level': hierarchy_level,
                        'is_active': is_active
                    }
                )
                
                if created:
                    results['imported'] += 1
                else:
                    results['updated'] += 1
                    
            except ValueError as e:
                results['errors'].append(f"Row {row_num}: Invalid data format - {str(e)}")
            except Exception as e:
                results['errors'].append(f"Row {row_num}: Unexpected error - {str(e)}")
        
        return results