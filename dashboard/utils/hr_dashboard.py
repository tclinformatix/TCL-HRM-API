from django.db.models import Count, Q
from datetime import datetime, timedelta
from calendar import monthrange
from attendance.models import AttendanceRecord
from employee.models import EmployeeBasicInformation
from django.utils import timezone

class HrDashboard:

    def to_local_time(self,dt):
        if not dt:
            return None
        
        if isinstance(dt, datetime):
            return timezone.localtime(dt)
        
        if isinstance(dt, str):
            try:
                dt = datetime.fromisoformat(dt) 
                return timezone.localtime(dt)
            except Exception:
                return None
        
        return None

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
            local_check_in = self.to_local_time(record.check_in_time)
            local_check_out = self.to_local_time(record.check_out_time)
            if local_check_in and local_check_out:
                work_duration = local_check_out - local_check_in
                work_hours = work_duration.total_seconds() / 3600
            else:
                work_hours = 0
            if mapped_status:
                employee_info = {
                    'employee_id': record.employee.employee_id,
                    'employee_name': record.employee.employee_full_name(),
                    'department': record.employee.employee_department.name if record.employee.employee_department else None,
                    'designation': record.employee.employee_designation.title if record.employee.employee_designation else None,
                    'location': record.employee.employee_working_location.name if record.employee.employee_working_location else None,
                    'attendance_date': record.date.strftime('%Y-%m-%d'),
                    'check_in_time': local_check_in.strftime('%H:%M:%S') if local_check_in else None,
                    'check_out_time': local_check_out.strftime('%H:%M:%S') if local_check_out else None,
                    'work_hours': work_hours,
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

    def _is_recurring_holiday(self, holiday):
        """Check if a holiday is recurring"""
        return (holiday.is_recurring_weekly or 
                holiday.is_recurring_monthly or 
                holiday.is_recurring_yearly)

    def _is_holiday_in_range(self, holiday, start_date, end_date):
        """Check if a fixed holiday falls within the specified date range"""
        if not holiday.date:
            return False
        
        if holiday.end_date:
            # Multi-day holiday
            return (holiday.date <= end_date and holiday.end_date >= start_date)
        else:
            # Single day holiday
            return start_date <= holiday.date <= end_date

    def _expand_recurring_holiday(self, holiday, start_date, end_date):
        """Expand recurring holidays into actual dates within the range"""
        expanded_holidays = []
        
        if holiday.is_recurring_yearly and holiday.date:
            # Yearly recurring (same date every year)
            current_year = start_date.year
            end_year = end_date.year
            
            for year in range(current_year, end_year + 1):
                try:
                    holiday_date = holiday.date.replace(year=year)
                    if start_date <= holiday_date <= end_date:
                        holiday_data = self._format_holiday_data(
                            holiday, 
                            is_recurring=True, 
                            actual_date=holiday_date
                        )
                        expanded_holidays.append(holiday_data)
                except ValueError:
                    # Handle leap year issues (Feb 29)
                    continue
        
        elif holiday.is_recurring_monthly and holiday.date:
            # Monthly recurring (same day of month)
            current_date = start_date.replace(day=1)  # Start from first day of start month
            
            while current_date <= end_date:
                try:
                    holiday_date = current_date.replace(day=holiday.date.day)
                    if start_date <= holiday_date <= end_date:
                        holiday_data = self._format_holiday_data(
                            holiday, 
                            is_recurring=True, 
                            actual_date=holiday_date
                        )
                        expanded_holidays.append(holiday_data)
                except ValueError:
                    # Handle cases where the day doesn't exist in the month
                    pass
                
                # Move to next month
                if current_date.month == 12:
                    current_date = current_date.replace(year=current_date.year + 1, month=1)
                else:
                    current_date = current_date.replace(month=current_date.month + 1)
        
        elif holiday.is_recurring_weekly and holiday.non_working_days:
            # Weekly recurring (specific days of week)
            non_working_days = [day.strip().lower() for day in holiday.non_working_days.split(',')]
            day_mapping = {
                'monday': 0, 'tuesday': 1, 'wednesday': 2, 'thursday': 3,
                'friday': 4, 'saturday': 5, 'sunday': 6
            }
            
            current_date = start_date
            while current_date <= end_date:
                weekday_name = current_date.strftime('%A').lower()
                if weekday_name in non_working_days:
                    holiday_data = self._format_holiday_data(
                        holiday, 
                        is_recurring=True, 
                        actual_date=current_date
                    )
                    expanded_holidays.append(holiday_data)
                
                current_date += timedelta(days=1)
        
        return expanded_holidays

    def _format_holiday_data(self, holiday, is_recurring=False, actual_date=None):
        """Format holiday data for API response"""
        holiday_data = {
            'id': holiday.id,
            'name': holiday.name,
            'description': holiday.description,
            'date': holiday.date.strftime('%Y-%m-%d') if holiday.date else None,
            'end_date': holiday.end_date.strftime('%Y-%m-%d') if holiday.end_date else None,
            'is_recurring': is_recurring,
            'company': {
                'id': holiday.company.id,
                'name': holiday.company.name
            } if holiday.company else None,
            'location': {
                'id': holiday.location.id,
                'name': holiday.location.name
            } if holiday.location else None,
            'created_at': holiday.created_at.strftime('%Y-%m-%d %H:%M:%S'),
            'updated_at': holiday.updated_at.strftime('%Y-%m-%d %H:%M:%S')
        }
        
        # Add recurring information
        if is_recurring:
            recurring_info = {
                'is_recurring_weekly': holiday.is_recurring_weekly,
                'is_recurring_monthly': holiday.is_recurring_monthly,
                'is_recurring_yearly': holiday.is_recurring_yearly,
                'non_working_days': holiday.non_working_days
            }
            holiday_data['recurring_info'] = recurring_info
        
        # Add actual date for expanded recurring holidays
        if actual_date:
            holiday_data['actual_date'] = actual_date.strftime('%Y-%m-%d')
            holiday_data['day_of_week'] = actual_date.strftime('%A')
        elif holiday.date:
            holiday_data['actual_date'] = holiday.date.strftime('%Y-%m-%d')
            holiday_data['day_of_week'] = holiday.date.strftime('%A')
        
        # Calculate if holiday is multi-day
        if holiday.date and holiday.end_date:
            duration = (holiday.end_date - holiday.date).days + 1
            holiday_data['duration_days'] = duration
            holiday_data['is_multi_day'] = duration > 1
        else:
            holiday_data['duration_days'] = 1
            holiday_data['is_multi_day'] = False
        
        # Check if holiday is upcoming
        if actual_date or holiday.date:
            check_date = actual_date or holiday.date
            holiday_data['is_upcoming'] = check_date >= datetime.now().date()
            holiday_data['days_until'] = (check_date - datetime.now().date()).days if holiday_data['is_upcoming'] else None
        
        return holiday_data
    
    def _process_leave_requests(self, leave_requests, start_date, end_date, today):
        """Process leave requests and group by employee with enhanced data"""
        employees_data = {}
        
        for leave_request in leave_requests:
            employee_id = leave_request.employee.employee_id
            
            if employee_id not in employees_data:
                employees_data[employee_id] = {
                    'employee_id': employee_id,
                    'employee_name': leave_request.employee.employee_full_name(),
                    'department': leave_request.employee.employee_department.name if leave_request.employee.employee_department else None,
                    'designation': leave_request.employee.employee_designation.title if leave_request.employee.employee_designation else None,
                    'location': leave_request.employee.employee_working_location.name if leave_request.employee.employee_working_location else None,
                    'company': leave_request.employee.employee_company.name if leave_request.employee.employee_company else None,
                    'leave_requests': [],
                    'total_leave_days_in_period': 0,
                    'is_currently_on_leave': False,
                    'leave_types': set(),
                    'approval_status_summary': {},
                    'upcoming_leaves': [],
                    'current_leave': None
                }
            
            # Calculate overlap with period
            overlap_start = max(leave_request.leave_start_date, start_date)
            overlap_end = min(leave_request.leave_end_date, end_date)
            overlap_days = max(0, (overlap_end - overlap_start).days + 1)
            
            # Check if currently on leave
            is_current = (leave_request.leave_start_date <= today <= leave_request.leave_end_date 
                         and leave_request.status == 'Approved')
            
            if is_current:
                employees_data[employee_id]['is_currently_on_leave'] = True
                employees_data[employee_id]['current_leave'] = {
                    'leave_type': leave_request.leave_policy.leave_type,
                    'start_date': leave_request.leave_start_date.strftime('%Y-%m-%d'),
                    'end_date': leave_request.leave_end_date.strftime('%Y-%m-%d'),
                    'days_remaining': (leave_request.leave_end_date - today).days + 1,
                    'reason': leave_request.leave_reason
                }
            
            # Check if upcoming
            if leave_request.leave_start_date > today and leave_request.status == 'Approved':
                employees_data[employee_id]['upcoming_leaves'].append({
                    'leave_type': leave_request.leave_policy.leave_type,
                    'start_date': leave_request.leave_start_date.strftime('%Y-%m-%d'),
                    'end_date': leave_request.leave_end_date.strftime('%Y-%m-%d'),
                    'days_until': (leave_request.leave_start_date - today).days,
                    'total_days': leave_request.leave_days
                })
            
            # Add to totals
            employees_data[employee_id]['total_leave_days_in_period'] += overlap_days
            employees_data[employee_id]['leave_types'].add(leave_request.leave_policy.leave_type)
            
            # Track approval status
            status = leave_request.status
            if status not in employees_data[employee_id]['approval_status_summary']:
                employees_data[employee_id]['approval_status_summary'][status] = 0
            employees_data[employee_id]['approval_status_summary'][status] += 1
            
            # Add leave request summary
            leave_request_data = {
                'id': leave_request.id,
                'leave_type': leave_request.leave_policy.leave_type,
                'start_date': leave_request.leave_start_date.strftime('%Y-%m-%d'),
                'end_date': leave_request.leave_end_date.strftime('%Y-%m-%d'),
                'total_days': leave_request.leave_days,
                'days_in_period': overlap_days,
                'status': leave_request.status,
                'reason': leave_request.leave_reason,
                'is_current': is_current,
                'is_upcoming': leave_request.leave_start_date > today,
                'approval_progress': self._get_approval_progress(leave_request)
            }
            employees_data[employee_id]['leave_requests'].append(leave_request_data)
        
        # Convert sets to lists for JSON serialization
        for employee_data in employees_data.values():
            employee_data['leave_types'] = list(employee_data['leave_types'])
            employee_data['upcoming_leaves'] = sorted(
                employee_data['upcoming_leaves'], 
                key=lambda x: x['start_date']
            )[:3]  # Next 3 upcoming leaves
        
        return list(employees_data.values())

    def _get_approval_progress(self, leave_request):
        """Get approval progress for a leave request"""
        approvals = leave_request.approvals.all().order_by('signatory__signatory_layer')
        
        total_approvals = approvals.count()
        approved_count = approvals.filter(status='Approved').count()
        rejected_count = approvals.filter(status='Rejected').count()
        pending_count = approvals.filter(status='Pending').count()
        
        progress_data = {
            'total_layers': total_approvals,
            'approved': approved_count,
            'rejected': rejected_count,
            'pending': pending_count,
            'completion_percentage': round((approved_count / total_approvals) * 100, 2) if total_approvals > 0 else 0,
            'current_layer': None,
            'approvers': []
        }
        
        # Find current pending layer
        for approval in approvals:
            if approval.status == 'Pending':
                progress_data['current_layer'] = approval.signatory.signatory_layer
                break
        
        # Add approver details
        for approval in approvals:
            approver_info = {
                'layer': approval.signatory.signatory_layer,
                'signatory_name': approval.signatory.signatory.employee_full_name() if approval.signatory.signatory else None,
                'department': approval.signatory.signatory_department.name if approval.signatory.signatory_department else None,
                'status': approval.status,
                'comments': approval.comments,
                'updated_at': approval.updated_at.strftime('%Y-%m-%d %H:%M:%S') if approval.updated_at else None
            }
            progress_data['approvers'].append(approver_info)
        
        return progress_data

    def _group_leave_by_department_enhanced(self, employees_on_leave):
        """Group leave statistics by department with enhanced data"""
        department_stats = {}
        
        for employee in employees_on_leave:
            dept_name = employee['department'] or 'No Department'
            
            if dept_name not in department_stats:
                department_stats[dept_name] = {
                    'department_name': dept_name,
                    'employees_count': 0,
                    'total_leave_days': 0,
                    'current_employees_on_leave': 0,
                    'upcoming_leaves_count': 0,
                    'leave_types': set(),
                    'approval_status_breakdown': {}
                }
            
            department_stats[dept_name]['employees_count'] += 1
            department_stats[dept_name]['total_leave_days'] += employee['total_leave_days_in_period']
            
            if employee['is_currently_on_leave']:
                department_stats[dept_name]['current_employees_on_leave'] += 1
            
            department_stats[dept_name]['upcoming_leaves_count'] += len(employee['upcoming_leaves'])
            department_stats[dept_name]['leave_types'].update(employee['leave_types'])
            
            # Aggregate approval status
            for status, count in employee['approval_status_summary'].items():
                if status not in department_stats[dept_name]['approval_status_breakdown']:
                    department_stats[dept_name]['approval_status_breakdown'][status] = 0
                department_stats[dept_name]['approval_status_breakdown'][status] += count
        
        # Convert sets to lists and calculate averages
        for dept_data in department_stats.values():
            dept_data['leave_types'] = list(dept_data['leave_types'])
            if dept_data['employees_count'] > 0:
                dept_data['average_leave_days'] = round(
                    dept_data['total_leave_days'] / dept_data['employees_count'], 2
                )
            else:
                dept_data['average_leave_days'] = 0
        
        return list(department_stats.values())

    def _group_leave_by_type(self, employees_on_leave):
        """Group leave statistics by leave type"""
        type_stats = {}
        
        for employee in employees_on_leave:
            for leave_request in employee['leave_requests']:
                leave_type = leave_request['leave_type']
                
                if leave_type not in type_stats:
                    type_stats[leave_type] = {
                        'leave_type': leave_type,
                        'employees_count': 0,
                        'total_requests': 0,
                        'total_days': 0,
                        'current_leaves': 0,
                        'upcoming_leaves': 0,
                        'approved_requests': 0,
                        'pending_requests': 0,
                        'rejected_requests': 0
                    }
                
                type_stats[leave_type]['total_requests'] += 1
                type_stats[leave_type]['total_days'] += leave_request['total_days']
                
                if leave_request['is_current']:
                    type_stats[leave_type]['current_leaves'] += 1
                
                if leave_request['is_upcoming']:
                    type_stats[leave_type]['upcoming_leaves'] += 1
                
                # Count by status
                if leave_request['status'] == 'Approved':
                    type_stats[leave_type]['approved_requests'] += 1
                elif leave_request['status'] == 'Pending':
                    type_stats[leave_type]['pending_requests'] += 1
                elif leave_request['status'] == 'Rejected':
                    type_stats[leave_type]['rejected_requests'] += 1
        
        # Count unique employees per leave type
        for leave_type in type_stats.keys():
            unique_employees = set()
            for employee in employees_on_leave:
                if leave_type in employee['leave_types']:
                    unique_employees.add(employee['employee_id'])
            type_stats[leave_type]['employees_count'] = len(unique_employees)
        
        return list(type_stats.values())

    def _get_leave_balances_summary(self, company_id, location_id=None, department_id=None):
        """Get leave balances summary for employees"""
        from service_leave_management.models import EmployeeLeaveBalance, CompanyLeavePolicy
        
        current_year = datetime.now().year
        
        # Build employee queryset with filters
        employee_queryset = EmployeeBasicInformation.objects.filter(
            employee_company_id=company_id,
            employee_status='Active'
        )
        
        if location_id:
            employee_queryset = employee_queryset.filter(employee_working_location_id=location_id)
        
        if department_id:
            employee_queryset = employee_queryset.filter(employee_department_id=department_id)
        
        # Get leave policies for the company
        leave_policies = CompanyLeavePolicy.objects.filter(company_id=company_id,is_active=True)
        
        balances_summary = []
        
        for policy in leave_policies:
            # Get balances for this policy
            balances = EmployeeLeaveBalance.objects.filter(
                leave_policy=policy,
                year=current_year,
                employee__in=employee_queryset
            ).select_related('employee')
            
            total_employees = employee_queryset.count()
            employees_with_balance = balances.count()
            
            if balances.exists():
                total_allocated = sum(balance.leave_policy.leave_days_per_year for balance in balances)
                total_used = sum(balance.total_used_days for balance in balances)
                total_available = sum(balance.get_available_balance() for balance in balances)
                avg_used = total_used / employees_with_balance if employees_with_balance > 0 else 0
                
                policy_summary = {
                    'leave_type': policy.leave_type,
                    'policy_id': policy.id,
                    'days_per_year': policy.leave_days_per_year,
                    'max_carry_forward': policy.max_carry_forward_days,
                    'is_paid': policy.is_paid,
                    'total_employees': total_employees,
                    'employees_with_balance': employees_with_balance,
                    'total_allocated_days': total_allocated,
                    'total_used_days': total_used,
                    'total_available_days': total_available,
                    'average_used_per_employee': round(avg_used, 2),
                    'utilization_percentage': round((total_used / total_allocated) * 100, 2) if total_allocated > 0 else 0
                }
            else:
                policy_summary = {
                    'leave_type': policy.leave_type,
                    'policy_id': policy.id,
                    'days_per_year': policy.leave_days_per_year,
                    'max_carry_forward': policy.max_carry_forward_days,
                    'is_paid': policy.is_paid,
                    'total_employees': total_employees,
                    'employees_with_balance': employees_with_balance,
                    'total_allocated_days': 0,
                    'total_used_days': 0,
                    'total_available_days': 0,
                    'average_used_per_employee': round(0, 2),
                    'utilization_percentage': 0
                }
            balances_summary.append(policy_summary)

        
        return balances_summary

    def _get_leave_trends_enhanced(self, target_date, period_type, company_id, location_id, department_id):
        """Enhanced leave trends using proper leave management data"""
        from service_leave_management.models import LeaveRequest
        
        trends = []
        
        if period_type == 'weekly':
            # Get last 4 weeks
            periods = []
            for i in range(4):
                week_start = target_date - timedelta(days=target_date.weekday()) - timedelta(weeks=i)
                week_end = week_start + timedelta(days=6)
                periods.append({
                    'start': week_start,
                    'end': week_end,
                    'label': f"Week {i+1}" if i > 0 else "Current Week"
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
        
        # Calculate leave statistics for each period
        for period in periods:
            leave_queryset = LeaveRequest.objects.filter(
                Q(leave_start_date__lte=period['end']) & Q(leave_end_date__gte=period['start'])
            )
            
            # Apply filters
            if company_id:
                leave_queryset = leave_queryset.filter(employee__employee_company_id=company_id)
            if location_id:
                leave_queryset = leave_queryset.filter(employee__employee_working_location_id=location_id)
            if department_id:
                leave_queryset = leave_queryset.filter(employee__employee_department_id=department_id)
            
            # Calculate statistics
            total_requests = leave_queryset.count()
            approved_requests = leave_queryset.filter(status='Approved').count()
            pending_requests = leave_queryset.filter(status='Pending').count()
            rejected_requests = leave_queryset.filter(status='Rejected').count()
            unique_employees = leave_queryset.values('employee').distinct().count()
            
            # Calculate total leave days in period
            total_leave_days = 0
            for leave in leave_queryset:
                overlap_start = max(leave.leave_start_date, period['start'])
                overlap_end = min(leave.leave_end_date, period['end'])
                overlap_days = max(0, (overlap_end - overlap_start).days + 1)
                total_leave_days += overlap_days
            
            trends.append({
                'period': period['label'],
                'start_date': period['start'].strftime('%Y-%m-%d'),
                'end_date': period['end'].strftime('%Y-%m-%d'),
                'total_requests': total_requests,
                'approved_requests': approved_requests,
                'pending_requests': pending_requests,
                'rejected_requests': rejected_requests,
                'unique_employees_on_leave': unique_employees,
                'total_leave_days': total_leave_days,
                'average_leave_days_per_employee': round(total_leave_days / unique_employees, 2) if unique_employees > 0 else 0,
                'approval_rate': round((approved_requests / total_requests) * 100, 2) if total_requests > 0 else 0
            })
        
        return trends

    def _format_leave_request_detailed(self, leave_request):
        """Format detailed leave request for API response"""
        return {
            'id': leave_request.id,
            'employee_id': leave_request.employee.employee_id,
            'employee_name': leave_request.employee.employee_full_name(),
            'department': leave_request.employee.employee_department.name if leave_request.employee.employee_department else None,
            'designation': leave_request.employee.employee_designation.title if leave_request.employee.employee_designation else None,
            'location': leave_request.employee.employee_working_location.name if leave_request.employee.employee_working_location else None,
            'leave_policy': {
                'id': leave_request.leave_policy.id,
                'leave_type': leave_request.leave_policy.leave_type,
                'days_per_year': leave_request.leave_policy.leave_days_per_year,
                'is_paid': leave_request.leave_policy.is_paid
            },
            'leave_start_date': leave_request.leave_start_date.strftime('%Y-%m-%d'),
            'leave_end_date': leave_request.leave_end_date.strftime('%Y-%m-%d'),
            'leave_days': leave_request.leave_days,
            'leave_reason': leave_request.leave_reason,
            'status': leave_request.status,
            'approval_progress': self._get_approval_progress(leave_request),
            'is_current': (leave_request.leave_start_date <= datetime.now().date() <= leave_request.leave_end_date),
            'is_upcoming': leave_request.leave_start_date > datetime.now().date(),
            'created_at': leave_request.created_at.strftime('%Y-%m-%d %H:%M:%S'),
            'updated_at': leave_request.updated_at.strftime('%Y-%m-%d %H:%M:%S')
        }