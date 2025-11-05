from business_company.utils_audit import AuditLogMixin
from rest_framework.decorators import action
from rest_framework import viewsets, status
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from employee.models import EmployeeBasicInformation
from django.utils.dateparse import parse_date
from datetime import datetime, timedelta
from calendar import monthrange
from collections import defaultdict
from django.db.models import Q, Sum
from employee.models import EmployeeReportingHierarchy
from employee.serializers import EmployeeDetailSerializer
from business_company.models import Company,Designation,CompanyDepartment
from service_leave_management.models import CompanyLeavePolicy
from service_payroll.models import EmployeeSalaryStructure
from manage_permissions.manage_permission_decorators import require_permission
from ..utils.employee_dashboard import EmployeeDashboard


class EmployeeDashboardViewSet(AuditLogMixin, viewsets.ViewSet):
    permission_classes = [IsAuthenticated]

    @require_permission(['analytics'],['view'])
    @action(detail=False, methods=['GET'], url_name='employee-hierarchy-tree', url_path='employee-hierarchy-tree')
    def employee_hierarchy_tree(self, request):
        def build_employee_summary(employee_obj, hierarchy_level):
            data = {}
            serializer = EmployeeDetailSerializer(employee_obj, context={'request': request})
            empl_data = serializer.data

            data['hierarchy_level'] = hierarchy_level
            data['employee_photo'] = empl_data.get('employee_photo')
            data['employee_id'] = empl_data.get('employee_id')
            data['status'] = empl_data.get('employee_status')

            # Safely extract full name
            personal_info = empl_data.get('personal_information') or {}
            employee_id_details = personal_info.get('employee_id_details') or {}
            data['employee_full_name'] = employee_id_details.get('employee_full_name')
            if employee_id_details == {}:
                data['employee_full_name'] = f"{employee_obj.employee_first_name} {employee_obj.employee_middle_name or ''} {employee_obj.employee_last_name}".strip()

            company_id = empl_data.get('employee_company')
            data['employee_company'] = Company.objects.filter(pk=company_id).values_list('name', flat=True).first()

            designation_id = empl_data.get('employee_designation')
            data['designation'] = Designation.objects.filter(pk=designation_id, company__pk=company_id).values_list('title', flat=True).first()

            department_id = empl_data.get('employee_department')
            data['department'] = CompanyDepartment.objects.filter(pk=department_id, company__pk=company_id).values_list('name', flat=True).first()

            return data

        def get_nested_subordinates(manager_employee, current_level=1):
            """Recursively build nested structure of subordinates"""
            nested_subordinates = []
            
            # Get direct reports for this manager
            direct_reports = EmployeeReportingHierarchy.objects.filter(
                manager=manager_employee, 
                is_active=True
            )
            
            for report in direct_reports:
                # Build the subordinate data
                subordinate_data = build_employee_summary(report.employee, current_level)
                
                # RECURSIVELY get their subordinates and nest them
                subordinate_data['report_from'] = get_nested_subordinates(report.employee, current_level + 1)
                
                # Add to the current level
                nested_subordinates.append(subordinate_data)
            
            return nested_subordinates

        try:
            employee_id = request.user.employee_profile.employee_id
            if not employee_id:
                return Response({'error': 'Employee ID is required'}, status=status.HTTP_400_BAD_REQUEST)

            try:
                employee = EmployeeBasicInformation.objects.get(employee_id=employee_id)
            except EmployeeBasicInformation.DoesNotExist:
                return Response({'error': 'No Employee With this ID found'}, status=status.HTTP_400_BAD_REQUEST)

            # Get only DIRECT managers (can be multiple, but only direct level)
            employee_direct_managers = EmployeeReportingHierarchy.objects.filter(
                employee=employee, 
                is_active=True
            )

            # Build direct managers data only
            employee_managers_data = [
                build_employee_summary(item.manager, item.hierarchy_level) 
                for item in employee_direct_managers
            ]

            # MODIFIED: Get nested subordinates structure
            employee_reporter_data = get_nested_subordinates(employee)

            current_employee_data = build_employee_summary(employee, 0)

            return Response({
                'current_employee': current_employee_data,
                'report_to': employee_managers_data,
                'report_from': employee_reporter_data  # Now nested structure
            }, status=status.HTTP_200_OK)

        except Exception as e:
            return Response({'error': f'An error occurred: {str(e)}'}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)
        
    @require_permission(['analytics'],['view'])
    @action(detail=False, methods=['GET'], url_name='employee-calendar', url_path='employee-calendar')
    def employee_calendar(self, request):
        """
        Employee Calendar API - Shows all employee-related events for calendar view
        
        Query Parameters:
        - month: Month (1-12, default: current month)
        - year: Year (default: current year)  
        - start_date: Custom start date (YYYY-MM-DD format)
        - end_date: Custom end date (YYYY-MM-DD format)
        - event_types: Comma-separated list of event types to include (optional)
                      Available: attendance,leaves,holidays,payroll,loans,bonuses,overtime,advances
        - employee_id: Employee ID (optional, defaults to logged-in user's employee record)
        """
        
        try:
            # Get query parameters
            month = request.GET.get('month')
            year = request.GET.get('year')
            start_date_param = request.GET.get('start_date')
            end_date_param = request.GET.get('end_date')
            event_types_param = request.GET.get('event_types', '')
            
            employee_id = request.user.employee_profile.employee_id
            
            # Get target employee (logged-in user's employee record or specified employee)
            if employee_id:
                try:
                    employee = EmployeeBasicInformation.objects.get(employee_id=employee_id)
                except EmployeeBasicInformation.DoesNotExist:
                    return Response({
                        'error': f'Employee with ID {employee_id} not found.'
                    }, status=status.HTTP_404_NOT_FOUND)
            else:
                # Try to get employee record for logged-in user
                # This assumes there's a way to link User to Employee - adjust as needed
                try:
                    # You may need to adjust this based on your User-Employee relationship
                    employee = EmployeeBasicInformation.objects.filter(
                        # Add your User to Employee linking logic here
                        # For example: user=request.user or employee_email=request.user.email
                        employee_status='Active'
                    ).first()
                    
                    if not employee:
                        return Response({
                            'error': 'No employee record found for the current user.'
                        }, status=status.HTTP_404_NOT_FOUND)
                except Exception as e:
                    return Response({
                        'error': 'Unable to find employee record for current user.'
                    }, status=status.HTTP_400_BAD_REQUEST)
            
            # Determine date range
            if start_date_param and end_date_param:
                try:
                    start_date = parse_date(start_date_param)
                    end_date = parse_date(end_date_param)
                    if not start_date or not end_date:
                        return Response({
                            'error': 'Invalid date format. Use YYYY-MM-DD format.'
                        }, status=status.HTTP_400_BAD_REQUEST)
                    if start_date > end_date:
                        return Response({
                            'error': 'start_date must be before or equal to end_date.'
                        }, status=status.HTTP_400_BAD_REQUEST)
                except Exception:
                    return Response({
                        'error': 'Invalid date parameters.'
                    }, status=status.HTTP_400_BAD_REQUEST)
            else:
                # Use month/year or default to current month
                today = datetime.now().date()
                target_year = int(year) if year else today.year
                target_month = int(month) if month else today.month
                
                # Validate month and year
                if not (1 <= target_month <= 12):
                    return Response({
                        'error': 'Month must be between 1 and 12.'
                    }, status=status.HTTP_400_BAD_REQUEST)
                
                if not (1900 <= target_year <= 2100):
                    return Response({
                        'error': 'Year must be between 1900 and 2100.'
                    }, status=status.HTTP_400_BAD_REQUEST)
                
                # Get first and last day of the month
                start_date = datetime(target_year, target_month, 1).date()
                last_day = monthrange(target_year, target_month)[1]
                end_date = datetime(target_year, target_month, last_day).date()
            
            # Parse event types filter
            event_types = []
            if event_types_param:
                event_types = [et.strip().lower() for et in event_types_param.split(',')]
                valid_types = ['attendance', 'leaves', 'holidays', 'payroll', 'loans', 'bonuses', 'overtime', 'advances']
                invalid_types = [et for et in event_types if et not in valid_types]
                if invalid_types:
                    return Response({
                        'error': f'Invalid event types: {", ".join(invalid_types)}. Valid types: {", ".join(valid_types)}'
                    }, status=status.HTTP_400_BAD_REQUEST)
            else:
                # Include all event types by default
                event_types = ['attendance', 'leaves', 'holidays', 'payroll', 'loans', 'bonuses', 'overtime', 'advances']
            
            # Gather events for the date range
            employee_dashboard = EmployeeDashboard()
            calendar_events = employee_dashboard._gather_employee_calendar_events(
                employee, start_date, end_date, event_types
            )
            
            # Prepare response
            response_data = {
                'employee_info': {
                    'employee_id': employee.employee_id,
                    'employee_name': employee.employee_full_name(),
                    'department': employee.employee_department.name if employee.employee_department else None,
                    'designation': employee.employee_designation.title if employee.employee_designation else None,
                    'company': employee.employee_company.name if employee.employee_company else None,
                },
                'calendar_period': {
                    'start_date': start_date.strftime('%Y-%m-%d'),
                    'end_date': end_date.strftime('%Y-%m-%d'),
                    'month_name': start_date.strftime('%B %Y') if start_date.month == end_date.month else f"{start_date.strftime('%B %Y')} - {end_date.strftime('%B %Y')}",
                    'total_days': (end_date - start_date).days + 1
                },
                'event_types_included': event_types,
                'calendar_events': calendar_events,
                'summary': employee_dashboard._get_calendar_summary(calendar_events)
            }
            
            return Response(response_data, status=status.HTTP_200_OK)
            
        except Exception as e:
            return Response({
                'error': f'An error occurred: {str(e)}'
            }, status=status.HTTP_500_INTERNAL_SERVER_ERROR)
        
    @require_permission(['analytics'],['view'])
    @action(detail=False, methods=['GET'], url_name='employee-summary-stats', url_path='employee-summary-stats')
    def employee_summary_stats(self, request):
        """
        Employee Summary Statistics API - Shows key stats for employee dashboard
        
        Query Parameters:
        - employee_id: Employee ID (optional, defaults to logged-in user's employee record)
        
        Returns:
        - leave_balance_remaining: Total leave days remaining this year
        - current_month_attendance_rate: Attendance rate for current month (percentage)
        - current_month_present_days: Number of present days this month
        - last_monthly_salary: Last salary payment details
        """
        
        try:
            # Get query parameters
            employee_id = request.user.employee_profile.employee_id
            
            # Determine target employee
            if employee_id:
                try:
                    employee = EmployeeBasicInformation.objects.get(employee_id=employee_id)
                except EmployeeBasicInformation.DoesNotExist:
                    return Response({
                        'error': f'Employee with ID {employee_id} not found.'
                    }, status=status.HTTP_404_NOT_FOUND)
            else:
                return Response({'error': "No Employee ID found"}, status=status.HTTP_400_BAD_REQUEST)
            
            # Get current date info
            today = datetime.now().date()
            current_year = today.year
            current_month = today.month
            current_month_start = datetime(current_year, current_month, 1).date()
            
            # Get last day of current month
            last_day = monthrange(current_year, current_month)[1] 
            current_month_end = datetime(current_year, current_month, last_day).date()
            
            # Initialize response data
            stats_data = {
                'employee_info': {
                    'employee_id': employee.employee_id,
                    'employee_name': employee.employee_full_name(),
                    'department': employee.employee_department.name if employee.employee_department else None,
                    'designation': employee.employee_designation.title if employee.employee_designation else None,
                    'company': employee.employee_company.name if employee.employee_company else None,
                },
                'period_info': {
                    'current_year': current_year,
                    'current_month': today.strftime('%B %Y'),
                    'calculation_date': today.strftime('%Y-%m-%d')
                },
                'leave_balance_remaining': 0,
                'current_month_attendance': {
                    'attendance_rate': 0.0,
                    'present_days': 0,
                    'total_working_days': 0,
                    'absent_days': 0,
                    'late_days': 0,
                    'half_days': 0,
                    'leave_days': 0,
                    'total_days_in_month': (current_month_end - current_month_start).days + 1
                },
                'last_monthly_salary': {
                    'amount': 0.0,
                    'payment_date': None,
                    'gross_salary': 0.0,
                    'net_salary': 0.0,
                    'total_deductions': 0.0,
                    'payroll_period': None
                }
            }
            
            # 1. Calculate Leave Balance Remaining (This Year)
            try:
                from service_leave_management.models import EmployeeLeaveBalance
                
                # Get all leave balances for current year
                leave_balances = EmployeeLeaveBalance.objects.filter(
                    employee=employee,
                    year=current_year,
                    leave_policy__is_active=True,
                    leave_policy__is_special_leave=False
                ).select_related('leave_policy')

                if len(leave_balances)>0:
                
                    total_remaining_balance = 0
                    leave_details = []
                    
                    for balance in leave_balances:
                        available_balance = balance.get_available_balance()
                        total_remaining_balance += available_balance
                        
                        leave_details.append({
                            'leave_type': balance.leave_policy.leave_type,
                            'available_balance': available_balance,
                            'total_allocated': balance.leave_policy.leave_days_per_year,
                            'used_days': balance.total_used_days,
                            'carry_forward': balance.carry_forward_balance
                        })
                    
                    stats_data['leave_balance_remaining'] = total_remaining_balance
                    stats_data['leave_balance_details'] = leave_details
                
                else:
                    
                    leave_details = []
                    unused_leave_policies = CompanyLeavePolicy.objects.filter(company=employee.employee_company,is_active=True).aggregate(Sum('leave_days_per_year'))
                    leave_details.append({
                            'leave_type': None,
                            'available_balance': unused_leave_policies['leave_days_per_year__sum'] if unused_leave_policies['leave_days_per_year__sum'] else 0,
                            'total_allocated': 0,
                            'used_days': 0,
                            'carry_forward': 0
                        })
                    stats_data['leave_balance_remaining'] = unused_leave_policies['leave_days_per_year__sum'] if unused_leave_policies['leave_days_per_year__sum'] else 0
                    stats_data['leave_balance_details'] = leave_details

            except ImportError:
                stats_data['leave_balance_remaining'] = "Leave management module not available"
            except Exception as e:
                stats_data['leave_balance_remaining'] = f"Error calculating leave balance: {str(e)}"
            
            # 2. Calculate Current Month Attendance Stats
            try:
                from attendance.models import AttendanceRecord
                
                # Get attendance records for current month
                attendance_records = AttendanceRecord.objects.filter(
                    employee=employee,
                    date__gte=current_month_start,
                    date__lte=current_month_end
                )
                
                # Count different attendance statuses
                present_days = attendance_records.filter(status='present').count()
                late_days = attendance_records.filter(status='late').count()
                absent_days = attendance_records.filter(status='absent').count()
                half_days = attendance_records.filter(status='half day').count()
                leave_days = attendance_records.filter(status='on leave').count()
                
                employee_dashboard = EmployeeDashboard()
                # Get company's working days to calculate total working days in month
                total_working_days = employee_dashboard._calculate_working_days_in_month(
                    employee, current_month_start, current_month_end
                )
                worked_days = employee_dashboard._calculate_working_days_in_month(
                    employee, current_month_start, today
                )
                # Calculate attendance rate (present + late days + half days + leave days/ total working days * 100)
                effective_present_days = present_days + late_days + half_days 
                total_present_days = present_days + late_days + half_days + leave_days
                attendance_rate = (
                    (total_present_days / worked_days * 100) 
                    if worked_days > 0 else 0.0
                )
                
                stats_data['current_month_attendance'].update({
                    'attendance_rate': round(attendance_rate, 2),
                    'present_days': effective_present_days,
                    'total_working_days': total_working_days,
                    'absent_days': absent_days,
                    'late_days': late_days,
                    'half_days': half_days,
                    'leave_days': leave_days,
                    'effective_present_days': effective_present_days
                })
                
            except ImportError:
                stats_data['current_month_attendance']['error'] = "Attendance module not available"
            except Exception as e:
                stats_data['current_month_attendance']['error'] = f"Error calculating attendance: {str(e)}"
            
            # 3. Get Last Monthly Salary Information
            try:
                from service_payroll.models import PayrollRecord
                
                # Get the most recent salary payment
                last_payroll = PayrollRecord.objects.filter(
                    employee=employee,
                    is_paid=True,
                    payment_date__isnull=False
                ).select_related('payroll_run', 'payroll_run__pay_period').order_by('-payment_date').first()

                employee_salary_structure = EmployeeSalaryStructure.objects.filter(employee=employee).first()
                if employee_salary_structure:
                    salary = employee_salary_structure.salary_amount
                else:
                    salary = 0

                print("PRINTING SALARY")
                print(salary)
                
                stats_data['last_monthly_salary'].update({
                    # 'amount': float(last_payroll.net_salary),
                    # 'payment_date': last_payroll.payment_date.strftime('%Y-%m-%d'),
                    # 'gross_salary': float(last_payroll.gross_salary),
                    'net_salary': salary,
                    # 'total_deductions': float(last_payroll.total_deductions),
                    # 'tax_deductions': float(last_payroll.tax_deductions),
                    # 'payroll_period': (
                    #     last_payroll.payroll_run.pay_period.period_name 
                    #     if last_payroll.payroll_run and last_payroll.payroll_run.pay_period 
                    #     else None
                    # ),
                    # 'payroll_run_name': (
                    #     last_payroll.payroll_run.run_name 
                    #     if last_payroll.payroll_run 
                    #     else None
                    # )
                })
                    
            except ImportError:
                stats_data['last_monthly_salary']['error'] = "Payroll module not available"
            except Exception as e:
                stats_data['last_monthly_salary']['error'] = f"Error fetching salary info: {str(e)}"
            
            # 4. Add Quick Summary Stats
            stats_data['quick_summary'] = {
                'total_leave_days_remaining': stats_data['leave_balance_remaining'],
                'attendance_percentage_this_month': stats_data['current_month_attendance']['attendance_rate'],
                'present_days_this_month': stats_data['current_month_attendance']['present_days'],
                'last_salary_amount': stats_data['last_monthly_salary']['amount'],
                'last_salary_date': stats_data['last_monthly_salary']['payment_date']
            }
            
            return Response(stats_data, status=status.HTTP_200_OK)
            
        except Exception as e:
            return Response({
                'error': f'An error occurred while fetching employee summary statistics: {str(e)}'
            }, status=status.HTTP_500_INTERNAL_SERVER_ERROR)
