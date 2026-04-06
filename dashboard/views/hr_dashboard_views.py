
from business_company.utils_audit import AuditLogMixin
from rest_framework.decorators import action
from rest_framework import viewsets, status
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from django.db.models import Count, Q
from django.utils.dateparse import parse_date
from datetime import datetime, timedelta
from calendar import monthrange
from attendance.models import AttendanceRecord,AttendanceRegularizationRequest
from business_company.models import Company, CompanyLocation
from employee.models import EmployeeBasicInformation,InvestmentSignatoryApproval,EmployeeWorkingLocationTransferSignatoryApprovalLayer
from system_manager.utils.private_user_data import PrivateUserData
from service_leave_management.models import LeaveRequestApproval,EncashmentSignatoryApprovalLayer
import os
from manage_permissions.models import Permission
from manage_permissions.utils.util_manage_permission import ManagePermission
from service_payroll.models import PayrollSignatoryApprovalLayer
from manage_permissions.manage_permission_decorators import require_permission
from ..utils.hr_dashboard import HrDashboard
from salary_appraisal.models import SalaryIncrementSignatoryApprovalLayer

DEVELOPMENT_BASE_LINK = os.environ.get('DEVELOPMENT_BASE_LINK')
PRODUCTION_BASE_LINK = os.environ.get('PRODUCTION_BASE_LINK')


class HRDashboardViewSet(AuditLogMixin, viewsets.ViewSet):

    permission_classes = [IsAuthenticated]

    @require_permission(['hr-dashboard'],['view'])
    @action(detail=False, methods=['GET'], url_name='employees-on-leave', url_path='employees-on-leave')
    def employees_on_leave(self, request):
        """
        HR Dashboard Employees on Leave API (Using Leave Management System)
        
        Query Parameters:
        - company: Company ID (optional)
        - company_location: Company Location ID (optional)
        - date: Specific date to check (YYYY-MM-DD format, default: today)
        - start_date: Start date for date range filter (YYYY-MM-DD format)
        - end_date: End date for date range filter (YYYY-MM-DD format)
        - period_type: 'daily', 'weekly', 'monthly' (default: 'daily')
        - include_details: 'true' to include detailed leave records (default: 'true')
        - department: Department ID filter (optional)
        - status: 'current', 'upcoming', 'past', 'all' (default: 'current')
        - leave_type: Specific leave type filter (optional)
        - approval_status: 'approved', 'pending', 'rejected', 'all' (default: 'approved')
        """
        
        try:
            # Get query parameters
            companies,locations = PrivateUserData._get_user_company_and_location(request)
            company_id = request.GET.get('company')
            location_id = request.GET.get('company_location')
            department_id = request.GET.get('department')
            date_param = request.GET.get('date', datetime.now().strftime('%Y-%m-%d'))
            start_date_param = request.GET.get('start_date')
            end_date_param = request.GET.get('end_date')
            period_type = request.GET.get('period_type', 'daily').lower()
            include_details = request.GET.get('include_details', 'true').lower() == 'true'
            status_filter = request.GET.get('status', 'current').lower()
            leave_type = request.GET.get('leave_type')
            approval_status = request.GET.get('approval_status', 'approved').lower()
            
            # Validate period_type
            if period_type not in ['daily', 'weekly', 'monthly']:
                return Response({
                    'error': 'Invalid period_type. Use: daily, weekly, or monthly.'
                }, status=status.HTTP_400_BAD_REQUEST)
            
            # Validate status filter
            if status_filter not in ['current', 'upcoming', 'past', 'all']:
                return Response({
                    'error': 'Invalid status. Use: current, upcoming, past, or all.'
                }, status=status.HTTP_400_BAD_REQUEST)
            
            # Validate approval status
            if approval_status not in ['approved', 'pending', 'rejected', 'all']:
                return Response({
                    'error': 'Invalid approval_status. Use: approved, pending, rejected, or all.'
                }, status=status.HTTP_400_BAD_REQUEST)
            
            # Parse and validate dates
            target_date = None
            start_date = None
            end_date = None
            
            # Handle target date
            if date_param:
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
            
            # Handle date range
            if start_date_param:
                try:
                    start_date = parse_date(start_date_param)
                    if not start_date:
                        return Response({
                            'error': 'Invalid start_date format. Use YYYY-MM-DD format.'
                        }, status=status.HTTP_400_BAD_REQUEST)
                except Exception:
                    return Response({
                        'error': 'Invalid start_date parameter.'
                    }, status=status.HTTP_400_BAD_REQUEST)
            
            if end_date_param:
                try:
                    end_date = parse_date(end_date_param)
                    if not end_date:
                        return Response({
                            'error': 'Invalid end_date format. Use YYYY-MM-DD format.'
                        }, status=status.HTTP_400_BAD_REQUEST)
                except Exception:
                    return Response({
                        'error': 'Invalid end_date parameter.'
                    }, status=status.HTTP_400_BAD_REQUEST)
            
            # Validate date range
            if start_date and end_date and start_date > end_date:
                return Response({
                    'error': 'start_date must be before or equal to end_date.'
                }, status=status.HTTP_400_BAD_REQUEST)
            
            # Determine date range based on period_type or explicit dates
            hr_dashboard = HrDashboard()
            if not start_date or not end_date:
                if target_date:
                    date_range = hr_dashboard._get_date_range(target_date, period_type)
                    start_date = date_range['start_date']
                    end_date = date_range['end_date']
                else:
                    # Default to today
                    today = datetime.now().date()
                    date_range = hr_dashboard._get_date_range(today, period_type)
                    start_date = date_range['start_date']
                    end_date = date_range['end_date']
                    target_date = today
            
            # Import leave models
            from service_leave_management.models import LeaveRequest, CompanyLeavePolicy, EmployeeLeaveBalance
            
            # Build base queryset for leave requests
            leave_requests_queryset = LeaveRequest.objects.filter(employee__employee_company__in=companies,employee__employee_working_location__in=locations).select_related(
                'employee',
                'employee__employee_company',
                'employee__employee_working_location',
                'employee__employee_department',
                'employee__employee_designation',
                'leave_policy'
            ).prefetch_related(
                'approvals',
                'approvals__signatory',
                'approvals__signatory__signatory_department'
            )
            
            # Apply approval status filter
            if approval_status == 'approved':
                leave_requests_queryset = leave_requests_queryset.filter(status='Approved')
            elif approval_status == 'pending':
                leave_requests_queryset = leave_requests_queryset.filter(status='Pending')
            elif approval_status == 'rejected':
                leave_requests_queryset = leave_requests_queryset.filter(status='Rejected')
            # 'all' requires no status filtering
            
            # Apply date range filters based on status
            today = datetime.now().date()
            if status_filter == 'current':
                # Leave requests that overlap with today
                leave_requests_queryset = leave_requests_queryset.filter(
                    leave_start_date__lte=start_date,
                    leave_end_date__gte=end_date
                )
            elif status_filter == 'upcoming':
                # Leave requests that start in the future
                leave_requests_queryset = leave_requests_queryset.filter(
                    leave_start_date__gt=today,
                    leave_start_date__gte=start_date,
                    leave_start_date__lte=end_date
                )
            elif status_filter == 'past':
                # Leave requests that have ended
                leave_requests_queryset = leave_requests_queryset.filter(
                    leave_end_date__lt=today,
                    leave_end_date__gte=start_date,
                    leave_end_date__lte=end_date
                )
            else:  # 'all'
                # Leave requests that overlap with the date range
                leave_requests_queryset = leave_requests_queryset.filter(
                    Q(leave_start_date__lte=end_date) & Q(leave_end_date__gte=start_date)
                )
            
            # Apply company filter
            company = None
            if company_id:
                try:
                    company = Company.objects.get(id=company_id)
                    leave_requests_queryset = leave_requests_queryset.filter(
                        employee__employee_company=company
                    )
                except Company.DoesNotExist:
                    return Response({
                        'error': f'Company with ID {company_id} not found.'
                    }, status=status.HTTP_404_NOT_FOUND)
            
            # Apply location filter
            location = None
            if location_id:
                try:
                    location = CompanyLocation.objects.get(id=location_id)
                    leave_requests_queryset = leave_requests_queryset.filter(
                        employee__employee_working_location=location
                    )
                except CompanyLocation.DoesNotExist:
                    return Response({
                        'error': f'Company Location with ID {location_id} not found.'
                    }, status=status.HTTP_404_NOT_FOUND)
            
            # Apply department filter
            department = None
            if department_id:
                try:
                    from business_company.models import CompanyDepartment
                    department = CompanyDepartment.objects.get(id=department_id)
                    leave_requests_queryset = leave_requests_queryset.filter(
                        employee__employee_department=department
                    )
                except CompanyDepartment.DoesNotExist:
                    return Response({
                        'error': f'Department with ID {department_id} not found.'
                    }, status=status.HTTP_404_NOT_FOUND)
            
            # Apply leave type filter
            if leave_type:
                leave_requests_queryset = leave_requests_queryset.filter(
                    leave_policy__leave_type__icontains=leave_type
                )
            
            # Get leave requests
            leave_requests = list(leave_requests_queryset.order_by('leave_start_date'))
            
            # Process leave requests data
            employees_on_leave = hr_dashboard._process_leave_requests(leave_requests, start_date, end_date, target_date or today)
            
            # Calculate summary statistics
            total_employees_on_leave = len(employees_on_leave)
            total_leave_days = sum(emp['total_leave_days_in_period'] for emp in employees_on_leave)
            current_employees_on_leave = len([
                emp for emp in employees_on_leave 
                if emp['is_currently_on_leave']
            ])
            
            # Group by department and leave type for analysis
            leave_by_department = hr_dashboard._group_leave_by_department_enhanced(employees_on_leave)
            leave_by_type = hr_dashboard._group_leave_by_type(employees_on_leave)
            
            # Get leave balances summary if company is specified
            leave_balances_summary = []
            if company_id:
                leave_balances_summary = hr_dashboard._get_leave_balances_summary(company_id, location_id, department_id)
            
            # Get leave trends (if period is weekly or monthly)
            leave_trends = []
            if period_type in ['weekly', 'monthly']:
                leave_trends = hr_dashboard._get_leave_trends_enhanced(
                    target_date or today, 
                    period_type, 
                    company_id, 
                    location_id, 
                    department_id
                )
            
            # Prepare response data
            response_data = {
                'filters_applied': {
                    'company_id': company_id,
                    'company_location_id': location_id,
                    'department_id': department_id,
                    'company_name': company.name if company else None,
                    'location_name': location.name if location else None,
                    'department_name': department.name if department else None,
                    'start_date': start_date.strftime('%Y-%m-%d'),
                    'end_date': end_date.strftime('%Y-%m-%d'),
                    'period_type': period_type,
                    'status_filter': status_filter,
                    'approval_status': approval_status,
                    'leave_type': leave_type,
                    'period_description': hr_dashboard._get_period_description(target_date or start_date, period_type)
                },
                'summary': {
                    'total_employees_on_leave': total_employees_on_leave,
                    'current_employees_on_leave': current_employees_on_leave,
                    'total_leave_days_in_period': total_leave_days,
                    'average_leave_days_per_employee': round(total_leave_days / total_employees_on_leave, 2) if total_employees_on_leave > 0 else 0,
                    'leave_by_department': leave_by_department,
                    'leave_by_type': leave_by_type
                },
                'employees_on_leave': employees_on_leave
            }
            
            # Add detailed leave records if requested
            if include_details:
                response_data['detailed_leave_requests'] = [
                    hr_dashboard._format_leave_request_detailed(request) for request in leave_requests
                ]
            
            # Add leave balances summary
            if leave_balances_summary:
                response_data['leave_balances_summary'] = leave_balances_summary
            
            # Add trends for weekly/monthly views
            if leave_trends:
                response_data['leave_trends'] = leave_trends
            
            return Response(response_data, status=status.HTTP_200_OK)
            
        except Exception as e:
            return Response({
                'error': f'An error occurred: {str(e)}'
            }, status=status.HTTP_500_INTERNAL_SERVER_ERROR)
    
    @require_permission(['hr-dashboard'],['view'])
    @action(detail=False, methods=['GET'], url_name='holidays-list', url_path='holidays-list')
    def holidays_list(self, request):
        """
        HR Dashboard Holidays List API
        
        Query Parameters:
        - company: Company ID (optional, if not provided returns holidays for user's companies)
        - company_location: Company Location ID (optional)
        - year: Year to filter holidays (default: current year)
        - start_date: Start date for date range filter (YYYY-MM-DD format)
        - end_date: End date for date range filter (YYYY-MM-DD format)
        - include_recurring: 'true' to expand recurring holidays (default: 'true')
        - holiday_type: 'all', 'fixed', 'recurring' (default: 'all')
        """
        
        try:
            # Get query parameters
            companies,locations = PrivateUserData._get_user_company_and_location(request)
            company_id = request.GET.get('company')
            location_id = request.GET.get('company_location')
            year = request.GET.get('year', datetime.now().year)
            start_date_param = request.GET.get('start_date')
            end_date_param = request.GET.get('end_date')
            include_recurring = request.GET.get('include_recurring', 'true').lower() == 'true'
            holiday_type = request.GET.get('holiday_type', 'all').lower()
            
            # Validate holiday_type
            if holiday_type not in ['all', 'fixed', 'recurring']:
                return Response({
                    'error': 'Invalid holiday_type. Use: all, fixed, or recurring.'
                }, status=status.HTTP_400_BAD_REQUEST)
            
            # Validate and parse year
            try:
                year = int(year)
                if year < 1900 or year > 2100:
                    return Response({
                        'error': 'Year must be between 1900 and 2100.'
                    }, status=status.HTTP_400_BAD_REQUEST)
            except (ValueError, TypeError):
                return Response({
                    'error': 'Invalid year format. Use 4-digit year (e.g., 2024).'
                }, status=status.HTTP_400_BAD_REQUEST)
            
            # Parse date range if provided
            start_date = None
            end_date = None
            
            if start_date_param:
                try:
                    start_date = parse_date(start_date_param)
                    if not start_date:
                        return Response({
                            'error': 'Invalid start_date format. Use YYYY-MM-DD format.'
                        }, status=status.HTTP_400_BAD_REQUEST)
                except Exception:
                    return Response({
                        'error': 'Invalid start_date parameter.'
                    }, status=status.HTTP_400_BAD_REQUEST)
            
            if end_date_param:
                try:
                    end_date = parse_date(end_date_param)
                    if not end_date:
                        return Response({
                            'error': 'Invalid end_date format. Use YYYY-MM-DD format.'
                        }, status=status.HTTP_400_BAD_REQUEST)
                except Exception:
                    return Response({
                        'error': 'Invalid end_date parameter.'
                    }, status=status.HTTP_400_BAD_REQUEST)
            
            # Validate date range
            if start_date and end_date and start_date > end_date:
                return Response({
                    'error': 'start_date must be before or equal to end_date.'
                }, status=status.HTTP_400_BAD_REQUEST)
            
            # If no date range provided, use the entire year
            if not start_date and not end_date:
                start_date = datetime(year, 1, 1).date()
                end_date = datetime(year, 12, 31).date()
            elif start_date and not end_date:
                end_date = datetime(year, 12, 31).date()
            elif end_date and not start_date:
                start_date = datetime(year, 1, 1).date()
            
            # Build base queryset
            from business_company.models import Holiday
            holidays_queryset = Holiday.objects.filter(company__in=companies,location__in=locations)
            
            # Apply company filter
            if company_id:
                try:
                    company = Company.objects.get(id=company_id)
                    holidays_queryset = holidays_queryset.filter(company=company)
                except Company.DoesNotExist:
                    return Response({
                        'error': f'Company with ID {company_id} not found.'
                    }, status=status.HTTP_404_NOT_FOUND)
            
            # Apply location filter
            location = None
            if location_id:
                try:
                    location = CompanyLocation.objects.get(id=location_id)
                    holidays_queryset = holidays_queryset.filter(
                        Q(location=location) | Q(location__isnull=True)
                    )
                except CompanyLocation.DoesNotExist:
                    return Response({
                        'error': f'Company Location with ID {location_id} not found.'
                    }, status=status.HTTP_404_NOT_FOUND)
            
            # Apply holiday type filter
            if holiday_type == 'fixed':
                holidays_queryset = holidays_queryset.filter(
                    is_recurring_weekly=False,
                    is_recurring_monthly=False,
                    is_recurring_yearly=False
                )
            elif holiday_type == 'recurring':
                holidays_queryset = holidays_queryset.filter(
                    Q(is_recurring_weekly=True) |
                    Q(is_recurring_monthly=True) |
                    Q(is_recurring_yearly=True)
                )
            
            # Get holidays from database
            holidays_queryset = holidays_queryset.select_related('company', 'location').order_by('date')
            
            # Process holidays and expand recurring ones
            holidays_list = []
            recurring_holidays_count = 0
            fixed_holidays_count = 0
            
            hr_dashboard = HrDashboard()
            for holiday in holidays_queryset:
                if hr_dashboard._is_recurring_holiday(holiday):
                    recurring_holidays_count += 1
                    if include_recurring:
                        # Expand recurring holidays
                        expanded_holidays = hr_dashboard._expand_recurring_holiday(
                            holiday, start_date, end_date
                        )
                        holidays_list.extend(expanded_holidays)
                    else:
                        # Add as recurring holiday without expansion
                        holiday_data = hr_dashboard._format_holiday_data(holiday, is_recurring=True)
                        holidays_list.append(holiday_data)
                else:
                    fixed_holidays_count += 1
                    # Regular fixed holiday
                    if hr_dashboard._is_holiday_in_range(holiday, start_date, end_date):
                        holiday_data = hr_dashboard._format_holiday_data(holiday, is_recurring=False)
                        holidays_list.append(holiday_data)
            
            # Sort holidays by date
            holidays_list.sort(key=lambda x: x.get('actual_date', x.get('date', '')))
            
            # Calculate summary statistics
            total_holidays = len(holidays_list)
            upcoming_holidays = [
                h for h in holidays_list 
                if parse_date(h.get('actual_date', h.get('date', ''))) >= datetime.now().date()
            ]
            
            # Group holidays by month for better visualization
            holidays_by_month = {}
            for holiday in holidays_list:
                holiday_date = parse_date(holiday.get('actual_date', holiday.get('date', '')))
                if holiday_date:
                    month_key = holiday_date.strftime('%Y-%m')
                    month_name = holiday_date.strftime('%B %Y')
                    
                    if month_key not in holidays_by_month:
                        holidays_by_month[month_key] = {
                            'month_name': month_name,
                            'month_key': month_key,
                            'holidays': []
                        }
                    holidays_by_month[month_key]['holidays'].append(holiday)
            
            # Prepare response data
            response_data = {
                'filters_applied': {
                    'company_id': company_id,
                    'company_location_id': location_id,
                    'company_name': company.name if company_id else None,
                    'location_name': location.name if location_id else None,
                    'year': year,
                    'start_date': start_date.strftime('%Y-%m-%d'),
                    'end_date': end_date.strftime('%Y-%m-%d'),
                    'holiday_type': holiday_type,
                    'include_recurring': include_recurring
                },
                'summary': {
                    'total_holidays': total_holidays,
                    'fixed_holidays_count': fixed_holidays_count,
                    'recurring_holidays_count': recurring_holidays_count,
                    'upcoming_holidays_count': len(upcoming_holidays),
                    'period_description': f"{start_date.strftime('%B %d, %Y')} to {end_date.strftime('%B %d, %Y')}"
                },
                'holidays': holidays_list,
                'holidays_by_month': list(holidays_by_month.values()),
                'upcoming_holidays': upcoming_holidays[:10]  # Next 10 upcoming holidays
            }
            
            return Response(response_data, status=status.HTTP_200_OK)
            
        except Exception as e:
            return Response({
                'error': f'An error occurred: {str(e)}'
            }, status=status.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_permission(['hr-dashboard'],['view'])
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
            
            hr_dashboard = HrDashboard()
            # Calculate date range based on period_type
            date_range = hr_dashboard._get_date_range(target_date, period_type)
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
                'exchanged leave':'present',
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
            if period_type == 'daily' and total_records > 0:
                status_counts['absent'] += employees_without_records
            
            # Calculate percentages
            total_for_percentage = total_eligible_employees if total_eligible_employees > 0 else 1
            percentages = {
                key: round((value / total_for_percentage) * 100, 2)
                for key, value in status_counts.items()
            }
            
            total_attendance = status_counts['present'] + status_counts['late'] + status_counts['half_day'] 
            status_counts['total_attendance'] = total_attendance

            # Prepare response data
            response_data = {
                'period_info': {
                    'period_type': period_type,
                    'start_date': start_date.strftime('%Y-%m-%d'),
                    'end_date': end_date.strftime('%Y-%m-%d'),
                    'target_date': target_date.strftime('%Y-%m-%d'),
                    'period_description': hr_dashboard._get_period_description(target_date, period_type)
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
                employee_details = hr_dashboard._get_employee_details(
                    attendance_queryset, 
                    employee_queryset, 
                    start_date, 
                    end_date
                )
                response_data['employee_details'] = employee_details
            
            # Add trend data for weekly/monthly/yearly views
            if period_type in ['weekly', 'monthly', 'yearly']:
                trend_data = hr_dashboard._get_trend_data(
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
        
    @require_permission(['hr-dashboard'],['view'])
    @action(detail=False, methods=['GET'], url_name='pending-requests', url_path='pending-requests')
    def pending_requests(self, request):
        
        try:

            logged_in_username = request.user.username
            try:
                current_employee = EmployeeBasicInformation.objects.get(employee_id=logged_in_username)
            except EmployeeBasicInformation.DoesNotExist:
                return Response({"error": "Employee profile not found"}, status=status.HTTP_400_BAD_REQUEST)
            
            

            leave_request_dic = []
            #leave request pending if any
            leave_requests = LeaveRequestApproval.objects.select_related('signatory_layer','signatory_employee','department_lead','leave_request','leave_request__leave_policy','leave_request__employee').filter(signatory_employee=current_employee,status='Pending').order_by('-leave_request__pk')
            for _ in leave_requests:
                if os.environ.get('PROJECT_ENVIRONMENT') == 'development':
                    url = f'{DEVELOPMENT_BASE_LINK}leave-management/leave-approval'
                    detailed_url = f'{DEVELOPMENT_BASE_LINK}leave-management/leave-approval?id={_.pk}'
                else:
                    url = f'{PRODUCTION_BASE_LINK}leave-management/leave-approval'
                    detailed_url = f'{PRODUCTION_BASE_LINK}leave-management/leave-approval?id={_.pk}'
                leave_request_dic.append({
                    'pk':_.pk,
                    'leave_type':_.leave_request.leave_policy.leave_type,
                    'start_date':_.leave_request.leave_start_date,
                    'end_date':_.leave_request.leave_end_date,
                    'number_of_days':_.leave_request.leave_days,
                    'leave_taken_by':_.leave_request.employee.employee_full_name(),
                    'url':url,
                    'detailed_url':detailed_url
                })

            #attendance regularization requests
            attendance_regularization_request_dic = []
            permissions = Permission.objects.filter(
                feature__name='attendance-regularization-request',
                actions__name__in=['approve', 'reject']
            )
            users = ManagePermission.get_users_with_permission(permissions)
            if request.user in users:
                regularization_requests = AttendanceRegularizationRequest.objects.select_related('employee').filter(status='pending').order_by('-pk')
                for _ in regularization_requests:
                    if os.environ.get('PROJECT_ENVIRONMENT') == 'development':
                        url = f'{DEVELOPMENT_BASE_LINK}attendance/attendance-regularization-request'
                        detailed_url = f'{DEVELOPMENT_BASE_LINK}attendance/attendance-regularization-request?id={_.pk}'
                    else:
                        url = f'{PRODUCTION_BASE_LINK}attendance/attendance-regularization-request'
                        detailed_url = f'{PRODUCTION_BASE_LINK}attendance/attendance-regularization-request?id={_.pk}'
                    attendance_regularization_request_dic.append({
                    'pk':_.pk,
                    'requested_by':_.employee.employee_full_name(),
                    'date':_.date,
                    'reason':_.reason,
                    'url':url,
                    'detailed_url':detailed_url
                    })

            #payroll requests if any
            payroll_requests_dic = []
            pending_payroll_approvals = PayrollSignatoryApprovalLayer.objects.filter(status='Pending',signatory__signatory=current_employee).select_related('payroll_run', 'signatory').order_by('-payroll_run__pk')
            for approval in pending_payroll_approvals:
                if os.environ.get('PROJECT_ENVIRONMENT') == 'development':
                    url = f'{DEVELOPMENT_BASE_LINK}payroll/payroll-approval/'
                    detailed_url = f'{DEVELOPMENT_BASE_LINK}payroll/payroll-approval?id={_.pk}'
                else:
                    url = f'{PRODUCTION_BASE_LINK}payroll/payroll-approval/'
                    detailed_url = f'{PRODUCTION_BASE_LINK}payroll/payroll-approval?id={_.pk}'
                
                payroll_requests_dic.append({
                    'pk': approval.pk,
                    'payroll_run_id': approval.payroll_run.id,
                    'company': approval.payroll_run.company.name,
                    'url': url,
                    'detailed_url': detailed_url
                })

            #investments approval
            investment_requests_dic = []
            investment_approval_layer = InvestmentSignatoryApproval.objects.filter(approval_status='Pending',signatory_layer__signatory_employee=current_employee).select_related('investment', 'signatory_layer','investment__employee').order_by('-investment__pk')
            for approval in investment_approval_layer:
                if os.environ.get('PROJECT_ENVIRONMENT') == 'development':
                    url = f'{DEVELOPMENT_BASE_LINK}investment/investment-approval/'
                    detailed_url = f'{DEVELOPMENT_BASE_LINK}investment/investment-approval?id={approval.pk}'
                else:
                    url = f'{PRODUCTION_BASE_LINK}investment/investment-approval/'
                    detailed_url = f'{PRODUCTION_BASE_LINK}investment/investment-approval?id={approval.pk}'
                
                investment_requests_dic.append({
                    'pk': approval.pk,
                    'employee': approval.investment.employee.employee_full_name(),
                    'url': url,
                    'detailed_url': detailed_url
                })

            #encashment approval
            encashment_request_dic = []
            encashment_approval_layer = EncashmentSignatoryApprovalLayer.objects.filter(status='Pending',signatory__signatory = current_employee).select_related('signatory','encashment_request__employee').order_by('-encashment_request__pk')
            for approval in encashment_approval_layer:
                if os.environ.get('PROJECT_ENVIRONMENT') == 'development':
                    url = f'{DEVELOPMENT_BASE_LINK}leave-management/encashment-approval'
                    detailed_url = f'{DEVELOPMENT_BASE_LINK}leave-management/encashment-approval?id={_.pk}'
                else:
                    url = f'{PRODUCTION_BASE_LINK}leave-management/encashment-approval'
                    detailed_url = f'{PRODUCTION_BASE_LINK}leave-management/encashment-approval?id={_.pk}'
                
                encashment_request_dic.append({
                    'pk': approval.pk,
                    'encashment_id': approval.encashment_request.pk,
                    'company': approval.encashment_request.employee.employee_company.name,
                    'url': url,
                    'detailed_url': detailed_url
                })

            #working location change
            change_working_location_dic = []
            change_working_location_layer = EmployeeWorkingLocationTransferSignatoryApprovalLayer.objects.filter(status='Pending',signatory__signatory = current_employee).select_related('signatory','transfer_request__employee').order_by('-transfer_request__pk')
            for approval in change_working_location_layer:
                if os.environ.get('PROJECT_ENVIRONMENT') == 'development':
                    url = f'{DEVELOPMENT_BASE_LINK}employees/employee-working-location-transfer-approval'
                    detailed_url = f'{DEVELOPMENT_BASE_LINK}employees/employee-working-location-transfer-approval?id={_.pk}'
                else:
                    url = f'{PRODUCTION_BASE_LINK}employees/employee-working-location-transfer-approval'
                    detailed_url = f'{PRODUCTION_BASE_LINK}employees/employee-working-location-transfer-approval?id={_.pk}'
                
                change_working_location_dic.append({
                    'pk': approval.pk,
                    'transfer_request_id': approval.transfer_request.pk,
                    'company': approval.transfer_request.employee.employee_company.name,
                    'url': url,
                    'detailed_url': detailed_url
                })

            #salary appraisal
            salary_apprasial_dic = []
            salary_appraisal_layer = SalaryIncrementSignatoryApprovalLayer.objects.filter(status='Pending',signatory__signatory = current_employee).select_related('signatory','salary_increment_request').order_by('-salary_increment_request__pk')
            for approval in salary_appraisal_layer:
                if os.environ.get('PROJECT_ENVIRONMENT') == 'development':
                    url = f'{DEVELOPMENT_BASE_LINK}salary-appraisal/salary-increment-approval'
                    detailed_url = f'{DEVELOPMENT_BASE_LINK}salary-appraisal/salary-increment-approval?id={_.pk}'
                else:
                    url = f'{PRODUCTION_BASE_LINK}salary-appraisal/salary-increment-approval'
                    detailed_url = f'{PRODUCTION_BASE_LINK}salary-appraisal/salary-increment-approval?id={_.pk}'
                
                salary_apprasial_dic.append({
                    'pk': approval.pk,
                    'salary_appraisal_request_id': approval.salary_increment_request.pk,
                    'company': approval.salary_increment_request.employee.employee_company.name,
                    'url': url,
                    'detailed_url': detailed_url
                })


            return Response({'data':{
                'leave_request':leave_request_dic,
                'regularization_requests':attendance_regularization_request_dic,
                'payroll_requests':payroll_requests_dic,
                'investment_requests':investment_requests_dic,
                'encashment_requests':encashment_request_dic,
                'change_working_requests':change_working_location_dic,
                'salary_appraisal_requests':salary_apprasial_dic

            }},status=status.HTTP_200_OK)
        
        except Exception as e:
            return Response({
                'error': f'An error occurred: {str(e)}'
            }, status=status.HTTP_500_INTERNAL_SERVER_ERROR)



    