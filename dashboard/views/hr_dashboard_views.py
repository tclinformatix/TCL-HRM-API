
from business_company.utils_audit import AuditLogMixin
from rest_framework.decorators import action
from rest_framework import viewsets, status
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from django.db.models import Count, Q
from django.utils.dateparse import parse_date
from datetime import datetime, timedelta
from calendar import monthrange
from attendance.models import AttendanceRecord
from business_company.models import Company, CompanyLocation
from employee.models import EmployeeBasicInformation
from system_manager.utils import PrivateUserData


class DashboardViewSet(AuditLogMixin, viewsets.ViewSet):
    permission_classes = [IsAuthenticated]

    @action(detail=False, methods=['GET'], url_name='attendance-analytics', url_path='attendace-analytics')
    def attendance_analytics(self, request):
        """
        HR Dashboard Attendance Analytics API
        
        Query Parameters:
        - date: Date in YYYY-MM-DD format (default: today)
        - company: Company ID (optional)
        - company_location: Company Location ID (optional)
        - period_type: 'daily', 'weekly', 'monthly', 'yearly' (default: 'daily')
        - include_details: 'true' to include employee details (default: 'false')
        """
        
        try:
            # Get query parameters
            date_param = request.GET.get('date', datetime.now().strftime('%Y-%m-%d'))
            company_id = request.GET.get('company')
            location_id = request.GET.get('company_location')
            period_type = request.GET.get('period_type', 'daily').lower()
            include_details = request.GET.get('include_details', 'false').lower() == 'true'

            companies,locations = PrivateUserData._get_user_company_and_location(request)
            
            # Validate date parameter
            try:
                target_date = parse_date(date_param)
                if not target_date:
                    return Response({
                        'error': 'Invalid date format. Use YYYY-MM-DD format.'
                    }, status=status.HTTP_400_BAD_REQUEST)
            except Exception:
                return Response({
                    'error': 'Invalid date parameter.'
                }, status=status.HTTP_400_BAD_REQUEST)
            
            # Validate period_type
            if period_type not in ['daily', 'weekly', 'monthly', 'yearly']:
                return Response({
                    'error': 'Invalid period_type. Use: daily, weekly, monthly, or yearly.'
                }, status=status.HTTP_400_BAD_REQUEST)
            
            # Calculate date range based on period_type
            date_range = self._get_date_range(target_date, period_type)
            start_date = date_range['start_date']
            end_date = date_range['end_date']
            
            # Build base queryset for attendance records
            attendance_queryset = AttendanceRecord.objects.filter(
                date__gte=start_date,
                date__lte=end_date
            )
            
            # Build employee queryset for filtering
            employee_queryset = EmployeeBasicInformation.objects.filter(
                employee_status='Active',  # Only active employees,
                employee_company__in=companies,
                employee_working_location__in = locations
            )
            
            # Apply company filter
            if company_id:
                try:
                    company = Company.objects.get(id=company_id)
                    employee_queryset = employee_queryset.filter(employee_company=company)
                    attendance_queryset = attendance_queryset.filter(
                        employee__employee_company=company
                    )
                except Company.DoesNotExist:
                    return Response({
                        'error': f'Company with ID {company_id} not found.'
                    }, status=status.HTTP_404_NOT_FOUND)
            
            # Apply location filter
            if location_id:
                try:
                    location = CompanyLocation.objects.get(id=location_id)
                    employee_queryset = employee_queryset.filter(
                        employee_working_location=location
                    )
                    attendance_queryset = attendance_queryset.filter(
                        employee__employee_working_location=location
                    )
                except CompanyLocation.DoesNotExist:
                    return Response({
                        'error': f'Company Location with ID {location_id} not found.'
                    }, status=status.HTTP_404_NOT_FOUND)
            
            # Get attendance counts by status
            attendance_counts = attendance_queryset.values('status').annotate(
                count=Count('id')
            ).order_by('status')
            
            # Initialize status counts
            status_counts = {
                'present': 0,
                'absent': 0,
                'late': 0,
                'half_day': 0,
                'on_leave': 0
            }
            
            # Map attendance status to our standard keys
            status_mapping = {
                'present': 'present',
                'absent': 'absent',
                'late': 'late',
                'half day': 'half_day',
                'on leave': 'on_leave'
            }
            
            # Update counts from queryset
            for record in attendance_counts:
                mapped_status = status_mapping.get(record['status'])
                if mapped_status:
                    status_counts[mapped_status] = record['count']
            
            # Calculate total attendance records
            total_records = sum(status_counts.values())
            
            # Get total eligible employees count
            total_eligible_employees = employee_queryset.count()
            
            # Calculate employees without attendance records
            employees_with_records = attendance_queryset.values('employee').distinct().count()
            employees_without_records = total_eligible_employees - employees_with_records
            
            # Add employees without records to absent count if it's daily view
            if period_type == 'daily':
                status_counts['absent'] += employees_without_records
            
            # Calculate percentages
            total_for_percentage = total_eligible_employees if total_eligible_employees > 0 else 1
            percentages = {
                key: round((value / total_for_percentage) * 100, 2)
                for key, value in status_counts.items()
            }
            
            # Prepare response data
            response_data = {
                'period_info': {
                    'period_type': period_type,
                    'start_date': start_date.strftime('%Y-%m-%d'),
                    'end_date': end_date.strftime('%Y-%m-%d'),
                    'target_date': target_date.strftime('%Y-%m-%d'),
                    'period_description': self._get_period_description(target_date, period_type)
                },
                'filters_applied': {
                    'company_id': company_id,
                    'company_location_id': location_id,
                    'company_name': company.name if company_id else None,
                    'location_name': location.name if location_id else None
                },
                'attendance_summary': {
                    'total_eligible_employees': total_eligible_employees,
                    'total_attendance_records': total_records,
                    'employees_without_records': employees_without_records,
                    'attendance_counts': status_counts,
                    'attendance_percentages': percentages
                },
                'detailed_breakdown': {
                    'present_employees': status_counts['present'],
                    'absent_employees': status_counts['absent'],
                    'late_employees': status_counts['late'],
                    'half_day_employees': status_counts['half_day'],
                    'on_leave_employees': status_counts['on_leave']
                }
            }
            
            # Add employee details if requested
            if include_details:
                employee_details = self._get_employee_details(
                    attendance_queryset, 
                    employee_queryset, 
                    start_date, 
                    end_date
                )
                response_data['employee_details'] = employee_details
            
            # Add trend data for weekly/monthly/yearly views
            if period_type in ['weekly', 'monthly', 'yearly']:
                trend_data = self._get_trend_data(
                    target_date, 
                    period_type, 
                    employee_queryset, 
                    company_id, 
                    location_id
                )
                response_data['trend_data'] = trend_data
            
            return Response(response_data, status=status.HTTP_200_OK)
            
        except Exception as e:
            return Response({
                'error': f'An error occurred: {str(e)}'
            }, status=status.HTTP_500_INTERNAL_SERVER_ERROR)

    def _get_date_range(self, target_date, period_type):
        """Calculate start and end dates based on period type"""
        
        if period_type == 'daily':
            return {
                'start_date': target_date,
                'end_date': target_date
            }
        
        elif period_type == 'weekly':
            # Get Monday of the week containing target_date
            days_since_monday = target_date.weekday()
            start_date = target_date - timedelta(days=days_since_monday)
            end_date = start_date + timedelta(days=6)
            return {
                'start_date': start_date,
                'end_date': end_date
            }
        
        elif period_type == 'monthly':
            # First and last day of the month
            start_date = target_date.replace(day=1)
            last_day = monthrange(target_date.year, target_date.month)[1]
            end_date = target_date.replace(day=last_day)
            return {
                'start_date': start_date,
                'end_date': end_date
            }
        
        elif period_type == 'yearly':
            # First and last day of the year
            start_date = target_date.replace(month=1, day=1)
            end_date = target_date.replace(month=12, day=31)
            return {
                'start_date': start_date,
                'end_date': end_date
            }

    def _get_period_description(self, target_date, period_type):
        """Generate human-readable period description"""
        
        if period_type == 'daily':
            return target_date.strftime('%B %d, %Y')
        
        elif period_type == 'weekly':
            days_since_monday = target_date.weekday()
            start_date = target_date - timedelta(days=days_since_monday)
            end_date = start_date + timedelta(days=6)
            return f"Week of {start_date.strftime('%B %d')} - {end_date.strftime('%B %d, %Y')}"
        
        elif period_type == 'monthly':
            return target_date.strftime('%B %Y')
        
        elif period_type == 'yearly':
            return target_date.strftime('%Y')

    def _get_employee_details(self, attendance_queryset, employee_queryset, start_date, end_date):
        """Get detailed employee information grouped by attendance status"""
        
        # Get employees with attendance records
        employees_with_attendance = attendance_queryset.select_related(
            'employee',
            'employee__employee_company',
            'employee__employee_working_location',
            'employee__employee_department',
            'employee__employee_designation'
        ).order_by('employee__employee_id')
        
        # Group by status
        employee_details = {
            'present': [],
            'absent': [],
            'late': [],
            'half_day': [],
            'on_leave': []
        }
        
        status_mapping = {
            'present': 'present',
            'absent': 'absent',
            'late': 'late',
            'half day': 'half_day',
            'on leave': 'on_leave'
        }
        
        # Process employees with attendance records
        for record in employees_with_attendance:
            mapped_status = status_mapping.get(record.status)
            if mapped_status:
                employee_info = {
                    'employee_id': record.employee.employee_id,
                    'employee_name': record.employee.employee_full_name(),
                    'department': record.employee.employee_department.name if record.employee.employee_department else None,
                    'designation': record.employee.employee_designation.title if record.employee.employee_designation else None,
                    'location': record.employee.employee_working_location.name if record.employee.employee_working_location else None,
                    'attendance_date': record.date.strftime('%Y-%m-%d'),
                    'check_in_time': record.check_in_time.strftime('%H:%M:%S') if record.check_in_time else None,
                    'check_out_time': record.check_out_time.strftime('%H:%M:%S') if record.check_out_time else None,
                    'work_hours': float(record.workhours) if record.workhours else 0,
                    'overtime_hours': float(record.overtime_hours) if record.overtime_hours else 0
                }
                employee_details[mapped_status].append(employee_info)
        
        # Add employees without attendance records to absent (for daily view)
        if start_date == end_date:  # Daily view
            attended_employee_ids = set(
                attendance_queryset.values_list('employee__employee_id', flat=True)
            )
            
            absent_employees = employee_queryset.exclude(
                employee_id__in=attended_employee_ids
            ).select_related(
                'employee_company',
                'employee_working_location',
                'employee_department',
                'employee_designation'
            )
            
            for employee in absent_employees:
                employee_info = {
                    'employee_id': employee.employee_id,
                    'employee_name': employee.employee_full_name(),
                    'department': employee.employee_department.name if employee.employee_department else None,
                    'designation': employee.employee_designation.title if employee.employee_designation else None,
                    'location': employee.employee_working_location.name if employee.employee_working_location else None,
                    'attendance_date': start_date.strftime('%Y-%m-%d'),
                    'check_in_time': None,
                    'check_out_time': None,
                    'work_hours': 0,
                    'overtime_hours': 0
                }
                employee_details['absent'].append(employee_info)
        
        return employee_details

    def _get_trend_data(self, target_date, period_type, employee_queryset, company_id, location_id):
        """Get trend data for comparison with previous periods"""
        
        trend_data = []
        
        if period_type == 'weekly':
            # Get last 4 weeks
            periods = []
            for i in range(4):
                week_start = target_date - timedelta(days=target_date.weekday()) - timedelta(weeks=i)
                week_end = week_start + timedelta(days=6)
                periods.append({
                    'start': week_start,
                    'end': week_end,
                    'label': f"Week {i+1}"
                })
        
        elif period_type == 'monthly':
            # Get last 3 months
            periods = []
            for i in range(3):
                if target_date.month - i <= 0:
                    month = target_date.month - i + 12
                    year = target_date.year - 1
                else:
                    month = target_date.month - i
                    year = target_date.year
                
                start_date = datetime(year, month, 1).date()
                last_day = monthrange(year, month)[1]
                end_date = datetime(year, month, last_day).date()
                
                periods.append({
                    'start': start_date,
                    'end': end_date,
                    'label': start_date.strftime('%B %Y')
                })
        
        elif period_type == 'yearly':
            # Get last 2 years
            periods = []
            for i in range(2):
                year = target_date.year - i
                start_date = datetime(year, 1, 1).date()
                end_date = datetime(year, 12, 31).date()
                
                periods.append({
                    'start': start_date,
                    'end': end_date,
                    'label': str(year)
                })
        
        # Calculate attendance for each period
        for period in periods:
            attendance_queryset = AttendanceRecord.objects.filter(
                date__gte=period['start'],
                date__lte=period['end']
            )
            
            # Apply filters
            if company_id:
                attendance_queryset = attendance_queryset.filter(
                    employee__employee_company_id=company_id
                )
            
            if location_id:
                attendance_queryset = attendance_queryset.filter(
                    employee__employee_working_location_id=location_id
                )
            
            # Get counts
            period_counts = attendance_queryset.values('status').annotate(
                count=Count('id')
            )
            
            status_counts = {
                'present': 0,
                'absent': 0,
                'late': 0,
                'half_day': 0,
                'on_leave': 0
            }
            
            status_mapping = {
                'present': 'present',
                'absent': 'absent',
                'late': 'late',
                'half day': 'half_day',
                'on leave': 'on_leave'
            }
            
            for record in period_counts:
                mapped_status = status_mapping.get(record['status'])
                if mapped_status:
                    status_counts[mapped_status] = record['count']
            
            trend_data.append({
                'period': period['label'],
                'start_date': period['start'].strftime('%Y-%m-%d'),
                'end_date': period['end'].strftime('%Y-%m-%d'),
                'attendance_counts': status_counts,
                'total_records': sum(status_counts.values())
            })
        
        return trend_data