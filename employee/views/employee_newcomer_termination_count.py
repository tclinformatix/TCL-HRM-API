from rest_framework import viewsets
from rest_framework import status
from rest_framework.decorators import action
from rest_framework.response import Response
from django.db.models import Q
from datetime import datetime, date
from employee.models import EmployeeBasicInformation, EmployeeResignation, CompanyTermination
from manage_permissions.manage_permission_decorators import require_permission

    
class EmployeeNewComerTerminationCountViewset(viewsets.ModelViewSet):
    """Viewsets for counting newcomer and termination/resignation in a selected time period"""
    
    queryset = EmployeeBasicInformation.objects.all()
    
    @require_permission(['employee-list'],['analysis'])
    @action(detail=False, methods=['get'])
    def get_newcomer_termination_count(self, request):
        """
        API to get count and list of newcomer and terminated/resigned employees

        http://127.0.0.1:8000/api/employee/employee-newcomer/count/?start_date=2025-08-01&end_date=2025-08-28
        This api will return data without any filtering

        {
        "filters": {
        "company_id": null,
        "location_id": null,
        "status_filter": [],
        "include_newcomers": true,
        "include_separations": true
         },

        If  "include_newcomers": false--> The new joinee data will not be shown
        If  "include_separations": false----> The terminated/ resigned data will not be shown
        
        
        Query Parameters:
        - start_date: Start date (YYYY-MM-DD format)
        - end_date: End date (YYYY-MM-DD format)
        - company_id: Optional - Filter by company ID
        - location_id: Optional - Filter by location ID
        - status_filter: Optional - Comma separated statuses (e.g., 'resigned,terminated,active')
        - include_newcomers: Optional - Include newcomers (default: true)
        - include_separations: Optional - Include resignations/terminations (default: true)
        """
        try:
            # Get query parameters
            start_date_str = request.query_params.get('start_date')
            end_date_str = request.query_params.get('end_date')
            company_id = request.query_params.get('company_id')
            location_id = request.query_params.get('location_id')
            status_filter = request.query_params.get('status_filter')
            include_newcomers = request.query_params.get('include_newcomers', 'true').lower() == 'true'
            include_separations = request.query_params.get('include_separations', 'true').lower() == 'true'
            
            # Validate required parameters
            if not start_date_str or not end_date_str:
                return Response(
                    {
                        'error': 'start_date and end_date are required parameters',
                        'format': 'Use YYYY-MM-DD format'
                    }
                )
            
            # Parse dates
            try:
                start_date = datetime.strptime(start_date_str, '%Y-%m-%d').date()
                end_date = datetime.strptime(end_date_str, '%Y-%m-%d').date()
            except ValueError:
                return Response(
                    {
                        'error': 'Invalid date format. Use YYYY-MM-DD format'
                    }
                )
            
            # Validate date range
            if start_date > end_date:
                return Response(
                    {
                        'error': 'start_date cannot be greater than end_date'
                    },
                    status=status.HTTP_400_BAD_REQUEST
                )
            
            # Parse status filter
            status_list = []
            if status_filter:
                status_list = [s.strip() for s in status_filter.split(',')]
            
            # Build base filter
            base_filter = {}
            if company_id:
                base_filter['employee_company_id'] = company_id
            if location_id:
                base_filter['employee_working_location'] = location_id  # Adjust field name as per your model
            
            # Initialize response data
            all_employees = []
            status_counts = {}
            newcomers_data = []
            separations_data = []
            
            # Get newcomers if requested
            if include_newcomers:
                newcomers_queryset = EmployeeBasicInformation.objects.filter(
                    **base_filter,
                    employee_joining_date__range=[start_date, end_date]
                ).select_related('employee_department', 'employee_designation', 'employee_company')
                
                # Apply status filter if provided
                if status_list:
                    newcomers_queryset = newcomers_queryset.filter(employee_status__in=status_list)
                
                for employee in newcomers_queryset:
                    employee_data = {
                        'employee_id': employee.employee_id,
                        'name': employee.employee_full_name(),
                        'department': employee.employee_department.name if employee.employee_department else None,
                        'designation': employee.employee_designation.title if employee.employee_designation else None,
                        'company': employee.employee_company.name if employee.employee_company else None,
                        'location': getattr(employee.employee_working_location, 'name', None) if hasattr(employee, 'employee_working_location') else None,
                        'joining_date': employee.employee_joining_date.strftime('%Y-%m-%d') if employee.employee_joining_date else None,
                        'employment_status': employee.employee_status,
                    }
                    newcomers_data.append(employee_data)
                    all_employees.append(employee_data)
                    
                    # Count by status
                    emp_status = employee.employee_status.lower() 
                    status_counts[emp_status] = status_counts.get(emp_status, 0) + 1
            
            # Get separations if requested
            if include_separations:
                # Get all resigned employees (regardless of formal resignation records)
                resigned_filter = {**base_filter, 'employee_status__iexact': 'resigned'}
                if status_list and 'resigned' not in [s.lower() for s in status_list]:
                    pass  # Skip resigned if not in status filter
                else:
                    resigned_employees = EmployeeBasicInformation.objects.filter(
                        **resigned_filter
                    ).select_related('employee_department', 'employee_designation', 'employee_company')
                    
                    for employee in resigned_employees:
                        # Try to get resignation record for additional details
                        resignation = EmployeeResignation.objects.filter(employee=employee).first()
                        
                        employee_data = {
                            'employee_id': employee.employee_id,
                            'name': employee.employee_full_name(),
                            'department': employee.employee_department.name if employee.employee_department else None,
                            'designation': employee.employee_designation.title if employee.employee_designation else None,
                            'company': employee.employee_company.name if employee.employee_company else None,
                            'location': getattr(employee.employee_working_location, 'name', None) if hasattr(employee, 'employee_working_location') else None,
                            'resignation_reason': resignation.resignation_reason if resignation else None,
                            'submission_date': resignation.submission_date.strftime('%Y-%m-%d') if resignation and resignation.submission_date else None,
                            'status': resignation.status if resignation else 'Manual',
                            'employment_status': 'resigned',
                        }
                        separations_data.append(employee_data)
                        all_employees.append(employee_data)
                        
                        # Count by status
                        status_counts['resigned'] = status_counts.get('resigned', 0) + 1
                
                # Get all terminated employees (regardless of formal termination records)
                terminated_filter = {**base_filter, 'employee_status__iexact': 'terminated'}
                if status_list and 'terminated' not in [s.lower() for s in status_list]:
                    pass  # Skip terminated if not in status filter
                else:
                    terminated_employees = EmployeeBasicInformation.objects.filter(
                        **terminated_filter
                    ).select_related('employee_department', 'employee_designation', 'employee_company')
                    
                    for employee in terminated_employees:
                        # Try to get termination record for additional details
                        termination = CompanyTermination.objects.filter(employee=employee).first()
                        
                        employee_data = {
                            'employee_id': employee.employee_id,
                            'name': employee.employee_full_name(),
                            'department': employee.employee_department.name if employee.employee_department else None,
                            'designation': employee.employee_designation.title if employee.employee_designation else None,
                            'company': employee.employee_company.name if employee.employee_company else None,
                            'location': getattr(employee.employee_working_location, 'name', None) if hasattr(employee, 'employee_working_location') else None,
                            'termination_type': termination.termination_type if termination else None,
                            'termination_reason': termination.termination_reason if termination else None,
                            'initiation_date': termination.initiation_date.strftime('%Y-%m-%d') if termination and termination.initiation_date else None,
                            'effective_date': termination.effective_date.strftime('%Y-%m-%d') if termination and termination.effective_date else None,
                            'status': termination.status if termination else 'Manual',
                            'employment_status': 'terminated',
                        }
                        separations_data.append(employee_data)
                        all_employees.append(employee_data)
                        
                        # Count by status
                        status_counts['terminated'] = status_counts.get('terminated', 0) + 1
            
            # Prepare response data
            response_data = {
                'date_range': {
                    'start_date': start_date.strftime('%Y-%m-%d'),
                    'end_date': end_date.strftime('%Y-%m-%d')
                },
                'filters': {
                    'company_id': company_id,
                    'location_id': location_id,
                    'status_filter': status_list,
                    'include_newcomers': include_newcomers,
                    'include_separations': include_separations
                },
                'summary': {
                    'total_employees': len(all_employees),
                    'total_newcomers': len(newcomers_data),
                    'total_separations': len(separations_data),
                    'status_breakdown': status_counts
                },
                'all_employees': all_employees,
                'newcomers': {
                    'count': len(newcomers_data),
                    'employees': newcomers_data
                },
                'separations': {
                    'count': len(separations_data),
                    'employees': separations_data
                }
            }
            
            return Response(response_data)
            
        except Exception as e:
            return Response(
                {
                    'error': 'An error occurred while processing the request',
                    'detail': str(e)
                },
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )