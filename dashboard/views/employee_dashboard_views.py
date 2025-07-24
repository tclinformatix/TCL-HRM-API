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
from django.db.models import Q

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
            employee_id = request.query_params.get('employee_id')
            scope = request.query_params.get('scope', 'department').lower()
            include_pictures = request.query_params.get('include_pictures', 'true').lower() == 'true'
            max_levels_up = int(request.query_params.get('max_levels_up', 3))
            max_levels_down = int(request.query_params.get('max_levels_down', 3))
            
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
            else:
                return Response({'error':"No Employee ID found"},status=status.HTTP_400_BAD_REQUEST)
                
            # Build hierarchy tree
            hierarchy_data = self._build_employee_hierarchy_tree(employee, scope, include_pictures, max_levels_up, max_levels_down, request)
            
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
            employee_id = request.GET.get('employee_id')
            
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
            calendar_events = self._gather_employee_calendar_events(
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
                'summary': self._get_calendar_summary(calendar_events)
            }
            
            return Response(response_data, status=status.HTTP_200_OK)
            
        except Exception as e:
            return Response({
                'error': f'An error occurred: {str(e)}'
            }, status=status.HTTP_500_INTERNAL_SERVER_ERROR)
        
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
            employee_id = request.query_params.get('employee_id')
            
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
                    year=current_year
                ).select_related('leave_policy')
                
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
                
                # Get company's working days to calculate total working days in month
                total_working_days = self._calculate_working_days_in_month(
                    employee, current_month_start, current_month_end
                )
                
                # Calculate attendance rate (present + late days / total working days * 100)
                effective_present_days = present_days + late_days + half_days
                attendance_rate = (
                    (effective_present_days / total_working_days * 100) 
                    if total_working_days > 0 else 0.0
                )
                
                stats_data['current_month_attendance'].update({
                    'attendance_rate': round(attendance_rate, 2),
                    'present_days': present_days,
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
                
                if last_payroll:
                    stats_data['last_monthly_salary'].update({
                        'amount': float(last_payroll.net_salary),
                        'payment_date': last_payroll.payment_date.strftime('%Y-%m-%d'),
                        'gross_salary': float(last_payroll.gross_salary),
                        'net_salary': float(last_payroll.net_salary),
                        'total_deductions': float(last_payroll.total_deductions),
                        'tax_deductions': float(last_payroll.tax_deductions),
                        'payroll_period': (
                            last_payroll.payroll_run.pay_period.period_name 
                            if last_payroll.payroll_run and last_payroll.payroll_run.pay_period 
                            else None
                        ),
                        'payroll_run_name': (
                            last_payroll.payroll_run.run_name 
                            if last_payroll.payroll_run 
                            else None
                        )
                    })
                else:
                    stats_data['last_monthly_salary']['message'] = "No salary payments found"
                    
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

    def _calculate_working_days_in_month(self, employee, month_start, month_end):
        """Calculate total working days in the month based on company attendance settings"""
        
        try:
            from attendance.models import AttendanceSettings
            from business_company.models import Holiday
            
            # Get company attendance settings
            attendance_settings = AttendanceSettings.objects.filter(
                company=employee.employee_company
            ).first()
            
            if not attendance_settings:
                # Default to 22 working days if no settings found
                return 22
            
            # Get working days from settings
            working_days = attendance_settings.working_days
            if isinstance(working_days, str):
                working_days = [day.strip() for day in working_days.split(',')]
            elif not isinstance(working_days, list):
                working_days = list(working_days)
            
            # Convert day names to weekday numbers (Monday=0, Sunday=6)
            day_mapping = {
                'monday': 0, 'tuesday': 1, 'wednesday': 2, 'thursday': 3,
                'friday': 4, 'saturday': 5, 'sunday': 6
            }
            
            working_weekdays = [day_mapping.get(day.lower()) for day in working_days if day.lower() in day_mapping]
            
            # Count working days in the month
            working_days_count = 0
            current_date = month_start
            
            while current_date <= month_end:
                # Check if it's a working weekday
                if current_date.weekday() in working_weekdays:
                    # Check if it's not a holiday
                    is_holiday = Holiday.objects.filter(
                        company=employee.employee_company,
                        date=current_date
                    ).filter(
                        Q(location__isnull=True) | Q(location=employee.employee_working_location)  
                    ).exists()
                    
                    if not is_holiday:
                        working_days_count += 1
                
                current_date += timedelta(days=1)
            
            return working_days_count
            
        except Exception as e:
            # Fallback to estimated working days (roughly 22 days per month)
            days_in_month = (month_end - month_start).days + 1
            return max(int(days_in_month * 0.7), 1)
    
    def _gather_employee_calendar_events(self, employee, start_date, end_date, event_types):
        """Gather all events for the employee within the date range"""
        
        # Initialize events dictionary
        events_by_date = defaultdict(list)
        
        # Import models as needed
        if 'attendance' in event_types:
            from attendance.models import AttendanceRecord
            attendance_records = AttendanceRecord.objects.filter(
                employee=employee,
                date__gte=start_date,
                date__lte=end_date
            ).order_by('date')
            
            for record in attendance_records:
                event = {
                    'type': 'attendance',
                    'status': record.status,
                    'check_in_time': record.check_in_time.strftime('%H:%M') if record.check_in_time else None,
                    'check_out_time': record.check_out_time.strftime('%H:%M') if record.check_out_time else None,
                    'work_hours': float(record.workhours) if record.workhours else 0,
                    'overtime_hours': float(record.overtime_hours) if record.overtime_hours else 0,
                    'is_regularized': record.is_regularized,
                    'notes': record.notes
                }
                events_by_date[record.date.strftime('%Y-%m-%d')].append(event)
        
        if 'leaves' in event_types:
            try:
                from service_leave_management.models import LeaveRequest
                leave_requests = LeaveRequest.objects.filter(
                    employee=employee,
                    leave_start_date__lte=end_date,
                    leave_end_date__gte=start_date
                ).select_related('leave_policy')
                
                for leave in leave_requests:
                    # Add event for each day of the leave
                    current_date = max(leave.leave_start_date, start_date)
                    leave_end = min(leave.leave_end_date, end_date)
                    
                    while current_date <= leave_end:
                        event = {
                            'type': 'leave',
                            'leave_type': leave.leave_policy.leave_type if leave.leave_policy else 'Unknown',
                            'status': leave.status,
                            'reason': leave.leave_reason,
                            'is_start_date': current_date == leave.leave_start_date,
                            'is_end_date': current_date == leave.leave_end_date,
                            'total_leave_days': leave.leave_days
                        }
                        events_by_date[current_date.strftime('%Y-%m-%d')].append(event)
                        current_date += timedelta(days=1)
            except ImportError:
                pass  # Leave management module not available
        
        if 'holidays' in event_types:
            from business_company.models import Holiday
            # Get holidays for the employee's company
            holidays = Holiday.objects.filter(
                company=employee.employee_company,
                date__gte=start_date,
                date__lte=end_date
            ).filter(
                Q(location__isnull=True) | Q(location=employee.employee_working_location)
            )
            
            for holiday in holidays:
                event = {
                    'type': 'holiday',
                    'name': holiday.name,
                    'description': holiday.description,
                    'is_recurring': any([holiday.is_recurring_weekly, holiday.is_recurring_monthly, holiday.is_recurring_yearly])
                }
                events_by_date[holiday.date.strftime('%Y-%m-%d')].append(event)
        
        if 'payroll' in event_types:
            try:
                from service_payroll.models import PayrollRecord
                payroll_records = PayrollRecord.objects.filter(
                    employee=employee,
                    payment_date__gte=start_date,
                    payment_date__lte=end_date,
                    is_paid=True
                ).select_related('payroll_run')
                
                for payroll in payroll_records:
                    if payroll.payment_date:
                        event = {
                            'type': 'salary_payment',
                            'gross_salary': float(payroll.gross_salary),
                            'net_salary': float(payroll.net_salary),
                            'total_deductions': float(payroll.total_deductions),
                            'payroll_run': payroll.payroll_run.run_name if payroll.payroll_run else None,
                            'payment_period': f"{payroll.payroll_run.pay_period.period_name}" if payroll.payroll_run and payroll.payroll_run.pay_period else None
                        }
                        events_by_date[payroll.payment_date.strftime('%Y-%m-%d')].append(event)
            except ImportError:
                pass
        
        if 'loans' in event_types:
            try:
                from service_payroll.models import EmployeeLoan, LoanRepayment
                
                # Loan disbursements
                loans = EmployeeLoan.objects.filter(
                    employee=employee,
                    loan_date__gte=start_date,
                    loan_date__lte=end_date,
                    status__in=['APPROVED', 'ACTIVE', 'COMPLETED']
                ).select_related('loan_type')
                
                for loan in loans:
                    event = {
                        'type': 'loan_disbursement',
                        'loan_type': loan.loan_type.loan_name,
                        'amount': float(loan.loan_amount),
                        'status': loan.status,
                        'installments': loan.total_installments
                    }
                    events_by_date[loan.loan_date.strftime('%Y-%m-%d')].append(event)
                
                # Loan repayments
                repayments = LoanRepayment.objects.filter(
                    loan__employee=employee,
                    repayment_date__gte=start_date,
                    repayment_date__lte=end_date
                ).select_related('loan', 'loan__loan_type')
                
                for repayment in repayments:
                    event = {
                        'type': 'loan_repayment',
                        'loan_type': repayment.loan.loan_type.loan_name,
                        'amount_paid': float(repayment.amount_paid),
                        'principal_amount': float(repayment.principal_amount),
                        'interest_amount': float(repayment.interest_amount)
                    }
                    events_by_date[repayment.repayment_date.strftime('%Y-%m-%d')].append(event)
            except ImportError:
                pass
        
        if 'bonuses' in event_types:
            try:
                from service_payroll.models import BonusRecord
                bonuses = BonusRecord.objects.filter(
                    employee=employee,
                    bonus_date__gte=start_date,
                    bonus_date__lte=end_date,
                    status__in=['APPROVED', 'PAID']
                ).select_related('bonus_type')
                
                for bonus in bonuses:
                    event = {
                        'type': 'bonus',
                        'bonus_type': bonus.bonus_type.bonus_name,
                        'amount': float(bonus.bonus_amount),
                        'status': bonus.status
                    }
                    events_by_date[bonus.bonus_date.strftime('%Y-%m-%d')].append(event)
            except ImportError:
                pass
        
        if 'overtime' in event_types:
            try:
                from service_payroll.models import OvertimeRecord
                overtime_records = OvertimeRecord.objects.filter(
                    employee=employee,
                    overtime_date__gte=start_date,
                    overtime_date__lte=end_date,
                    status='APPROVED'
                ).select_related('overtime_type')
                
                for overtime in overtime_records:
                    event = {
                        'type': 'overtime',
                        'overtime_type': overtime.overtime_type.overtime_name,
                        'hours_worked': float(overtime.hours_worked),
                        'total_amount': float(overtime.total_amount),
                        'hourly_rate': float(overtime.hourly_rate)
                    }
                    events_by_date[overtime.overtime_date.strftime('%Y-%m-%d')].append(event)
            except ImportError:
                pass
        
        if 'advances' in event_types:
            try:
                from service_payroll.models import SalaryAdvance
                
                # Advance disbursements
                advances = SalaryAdvance.objects.filter(
                    employee=employee,
                    advance_date__gte=start_date,
                    advance_date__lte=end_date,
                    status__in=['APPROVED', 'PAID']
                )
                
                for advance in advances:
                    event = {
                        'type': 'salary_advance',
                        'amount': float(advance.advance_amount),
                        'status': advance.status,
                        'recovery_installments': advance.recovery_installments,
                        'reason': advance.reason
                    }
                    events_by_date[advance.advance_date.strftime('%Y-%m-%d')].append(event)
            except ImportError:
                pass
        
        # Convert defaultdict to regular dict and sort events by priority
        calendar_events = {}
        event_priority = {
            'holiday': 1,
            'leave': 2,
            'attendance': 3,
            'salary_payment': 4,
            'bonus': 5,
            'overtime': 6,
            'loan_disbursement': 7,
            'loan_repayment': 8,
            'salary_advance': 9
        }
        
        for date_str, events in events_by_date.items():
            # Sort events by priority
            sorted_events = sorted(events, key=lambda x: event_priority.get(x['type'], 10))
            calendar_events[date_str] = sorted_events
        
        return calendar_events
    
    def _get_calendar_summary(self, calendar_events):
        """Generate summary statistics for the calendar period"""
        
        summary = {
            'total_event_days': len(calendar_events),
            'event_type_counts': defaultdict(int),
            'attendance_summary': {
                'present_days': 0,
                'absent_days': 0,
                'late_days': 0,
                'half_days': 0,
                'leave_days': 0
            },
            'financial_summary': {
                'total_salary_received': 0,
                'total_bonuses': 0,
                'total_overtime_earnings': 0,
                'total_loan_disbursed': 0,
                'total_advances_received': 0,
                'total_loan_repayments': 0
            }
        }
        
        for date_str, events in calendar_events.items():
            for event in events:
                event_type = event['type']
                summary['event_type_counts'][event_type] += 1
                
                # Attendance summary
                if event_type == 'attendance':
                    status = event['status']
                    if status == 'present':
                        summary['attendance_summary']['present_days'] += 1
                    elif status == 'absent':
                        summary['attendance_summary']['absent_days'] += 1
                    elif status == 'late':
                        summary['attendance_summary']['late_days'] += 1
                    elif status == 'half day':
                        summary['attendance_summary']['half_days'] += 1
                elif event_type == 'leave':
                    summary['attendance_summary']['leave_days'] += 1
                
                # Financial summary
                elif event_type == 'salary_payment':
                    summary['financial_summary']['total_salary_received'] += event.get('net_salary', 0)
                elif event_type == 'bonus':
                    summary['financial_summary']['total_bonuses'] += event.get('amount', 0)
                elif event_type == 'overtime':
                    summary['financial_summary']['total_overtime_earnings'] += event.get('total_amount', 0)
                elif event_type == 'loan_disbursement':
                    summary['financial_summary']['total_loan_disbursed'] += event.get('amount', 0)
                elif event_type == 'salary_advance':
                    summary['financial_summary']['total_advances_received'] += event.get('amount', 0)
                elif event_type == 'loan_repayment':
                    summary['financial_summary']['total_loan_repayments'] += event.get('amount_paid', 0)
        
        # Convert defaultdict to regular dict
        summary['event_type_counts'] = dict(summary['event_type_counts'])
        
        return summary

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
        
        print("=== DEBUG: All Hierarchies ===")
        for h in hierarchies:
            print(f"{h.employee.employee_id} → {h.manager.employee_id if h.manager else 'None'} (level: {getattr(h, 'hierarchy_level', 'N/A')})")
        
        # Build employee data mapping
        employee_data = {}
        reporting_map = {}  # employee_id -> manager_id (primary)
        subordinates_map = {}  # manager_id -> [employee_ids]
        all_managers_map = {}  # employee_id -> [all manager details]
        
        # Add all employees in scope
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
                'level_from_target': 0,
                'in_scope': True
            }
        
        # Add managers who might be outside the scope
        manager_ids = set()
        for hierarchy in hierarchies:
            if hierarchy.manager:
                manager_ids.add(hierarchy.manager.employee_id)
        
        # Get managers who are not already in employee_data
        missing_managers = manager_ids - set(employee_data.keys())
        if missing_managers:
            missing_manager_objects = EmployeeBasicInformation.objects.filter(
                employee_id__in=missing_managers
            ).select_related('employee_department', 'employee_designation', 'employee_company')
            
            for emp in missing_manager_objects:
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
                    'level_from_target': 0,
                    'in_scope': False  # Mark as outside scope
                }

        # Build reporting relationships and collect all managers
        primary_managers = {}  # employee_id -> (manager_id, hierarchy_level)
        
        for hierarchy in hierarchies:
            emp_id = hierarchy.employee.employee_id
            manager_id = hierarchy.manager.employee_id if hierarchy.manager else None
            hierarchy_level = getattr(hierarchy, 'hierarchy_level', 1)
            
            if manager_id and manager_id in employee_data:
                # Track all managers for each employee
                if emp_id not in all_managers_map:
                    all_managers_map[emp_id] = []
                
                all_managers_map[emp_id].append({
                    'manager_id': manager_id,
                    'manager_name': employee_data[manager_id]['employee_name'],
                    'hierarchy_level': hierarchy_level,
                    'department': employee_data[manager_id]['department'],
                    'designation': employee_data[manager_id]['designation']
                })
                
                # Keep track of primary manager (lowest hierarchy level)
                if emp_id not in primary_managers or hierarchy_level < primary_managers[emp_id][1]:
                    primary_managers[emp_id] = (manager_id, hierarchy_level)

        # Build maps using primary managers for tree structure
        for emp_id, (manager_id, level) in primary_managers.items():
            reporting_map[emp_id] = manager_id
            
            if manager_id not in subordinates_map:
                subordinates_map[manager_id] = []
            subordinates_map[manager_id].append(emp_id)

        # Add all managers info to employee data
        for emp_id, managers_list in all_managers_map.items():
            if emp_id in employee_data:
                employee_data[emp_id]['all_managers'] = sorted(managers_list, key=lambda x: x['hierarchy_level'])

        print(f"=== DEBUG: Target Employee {target_employee.employee_id} ===")
        if target_employee.employee_id in all_managers_map:
            print(f"All managers: {all_managers_map[target_employee.employee_id]}")
        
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
                    sorted_subordinates = sorted(
                        subordinates_map[emp_id],
                        key=lambda x: employee_data[x]['designation_weight'],
                        reverse=True
                    )
                    
                    for sub_id in sorted_subordinates:
                        sub_level_from_target = employee_data[sub_id]['level_from_target']
                        if sub_level_from_target <= max_levels_down:
                            sub_node = build_tree_node(sub_id, current_level + 1)
                            if sub_node:
                                emp_data['subordinates'].append(sub_node)
            
            # Add additional info
            emp_data['direct_subordinates_count'] = len(subordinates_map.get(emp_id, []))
            emp_data['total_subordinates_count'] = self._count_total_subordinates(emp_id, subordinates_map)
            
            return emp_data
        
        # Build the tree starting from appropriate root
        tree_root = self._find_tree_root(
            target_employee.employee_id, 
            employee_data, 
            reporting_map, 
            max_levels_up
        )
        
        if tree_root:
            hierarchy_tree = build_tree_node(tree_root)
        else:
            hierarchy_tree = build_tree_node(target_employee.employee_id)
        
        # Add summary of multiple reporting relationships
        hierarchy_tree['multiple_reporting_summary'] = {
            'target_employee_all_managers': all_managers_map.get(target_employee.employee_id, []),
            'has_multiple_managers': len(all_managers_map.get(target_employee.employee_id, [])) > 1
        }
        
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