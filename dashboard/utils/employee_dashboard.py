from employee.models import EmployeeBasicInformation
from django.utils.dateparse import parse_date
from datetime import timedelta
from collections import defaultdict
from django.db.models import Q
from django.utils import timezone
from attendance.utils.utils_holiday.utils_employee_specific_holiday import EmployeeSpecificHolidayUtil

class EmployeeDashboard:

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
                    is_holiday = EmployeeSpecificHolidayUtil.employee_has_specific_holiday(employee,current_date) or Holiday.is_date_off(company=employee.employee_company,check_date=current_date,location=employee.employee_working_location)
                    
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
            from business_company.models import Holiday
            attendance_records = AttendanceRecord.objects.filter(
                employee=employee,
                date__gte=start_date,
                date__lte=end_date
            ).order_by('date')
            
            for record in attendance_records:
                event = {
                    'type': 'attendance',
                    'status': record.status,
                    'check_in_time': timezone.localtime(record.check_in_time).strftime('%I:%M %p') if record.check_in_time else None,
                    'check_out_time': timezone.localtime(record.check_out_time).strftime('%I:%M %p') if record.check_out_time else None,
                    'work_hours': float(record.workhours) if record.workhours else 0,
                    'overtime_hours': float(record.overtime_hours) if record.overtime_hours else 0,
                    'is_regularized': record.is_regularized,
                    'notes': record.notes
                }
                events_by_date[record.date.strftime('%Y-%m-%d')].append(event)
        
        if 'leaves' in event_types:
            try:
                from service_leave_management.models import LeaveRequest
                from business_company.models import Holiday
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
                    payroll_run__pay_period__start_date__gte=start_date,
                    payroll_run__pay_period__end_date__lte=end_date,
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
                
                # Advance disbursements.
                # LIVE_STATUSES rather than the literal ['APPROVED', 'PAID'] — DISBURSED is
                # what PAID became, and the timeline would have quietly stopped showing
                # advances the day that status was introduced.
                advances = SalaryAdvance.objects.filter(
                    employee=employee,
                    advance_date__gte=start_date,
                    advance_date__lte=end_date,
                    status__in=SalaryAdvance.LIVE_STATUSES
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
                    elif status == 'half_day':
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