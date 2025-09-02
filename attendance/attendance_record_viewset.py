# attendance/attendance_record_viewset.py
from rest_framework import viewsets, status
from rest_framework.decorators import action
from rest_framework.response import Response
from rest_framework.permissions import IsAuthenticated
from django.utils import timezone
from django.db.models import Q
from datetime import datetime, date, timedelta
import uuid
from .models import AttendanceRecord,AttendanceSettings
from .serializers import AttendanceRecordSerializer,CompanyLocationSerializer
from employee.models import EmployeeBasicInformation,EmployeeWorkSchedule
from audit.models import CRUDLog
from .biotime_service import BiotimeService
from business_company.models import Company, Holiday,CompanyDepartment,CompanyLocation
from service_leave_management.models import CompanyLeavePolicy,EmployeeLeaveBalance
import pytz
from openpyxl import Workbook
from openpyxl.styles import Font, PatternFill, Alignment, Border, Side
from openpyxl.utils import get_column_letter
from django.http import HttpResponse
import io,os
from notification.service import notification_service
from datetime import timedelta
from system_manager.utils import PrivateUserData
from service_leave_management.models import LeaveRequest

class AttendanceRecordViewSet(viewsets.ModelViewSet):
    """
    ViewSet for managing attendance records with both manual and automated.
    """
    queryset = AttendanceRecord.objects.all()
    serializer_class = AttendanceRecordSerializer
    permission_classes = [IsAuthenticated] 
    
    def get_client_info(self, request):
        """Get client IP and user agent for logging."""
        x_forwarded_for = request.META.get('HTTP_X_FORWARDED_FOR')
        if x_forwarded_for:
            ip = x_forwarded_for.split(',')[0]
        else:
            ip = request.META.get('REMOTE_ADDR')
            
        return {
            'ip_address': ip,
            'user_agent': request.META.get('HTTP_USER_AGENT', '')
        }
    
    def create_log(self, request, action, model_name, record_id=None, changes=None):
        """Create a CRUD log entry."""
        client_info = self.get_client_info(request)
        user = request.user if request.user.is_authenticated else None
        
        try:
            CRUDLog.objects.create(
                id=uuid.uuid4(),
                user=user,
                action=action,
                model_name=model_name,
                record_id=str(record_id) if record_id else None,
                timestamp=timezone.now(),
                ip_address=client_info['ip_address'],
                user_agent=client_info['user_agent'],
                changes=changes
            )
        except Exception as e:
            print(f"Error creating CRUD log: {str(e)}")

    def get_week_day_number(self, day_name):
        days = {
            'monday': 0,
            'tuesday': 1,
            'wednesday': 2,
            'thursday': 3,
            'friday': 4,
            'saturday': 5,
            'sunday': 6
        }
        return days.get(day_name.lower())
    
    def get_company_non_working_days(self,company):
        """Get non-working days for a company."""     
        holidays = company.holidays.get(name='Weekly Holidays', is_recurring_weekly=True)
        holidays = holidays.non_working_days.split(',') if "," in holidays.non_working_days else [holidays.non_working_days]
        
        return holidays
    
    @action(detail=False, methods=['GET'], url_path='list-by-date',url_name='list-by-date')
    def list_by_date(self, request):
        """List attendance records for a specific date with optional filters."""
        try:
            # Get query parameters
            date_str = request.query_params.get('date')
            employee_id = request.query_params.get('employee_id')
            department_id = request.query_params.get('department_id')
            status_filter = request.query_params.get('status')
            company_id = request.query_params.get('company_id')
            
            if not date_str:
                return Response(
                    {"detail": "Date parameter is required."},
                    status=status.HTTP_400_BAD_REQUEST
                )
            
            if not company_id:
                return Response(
                    {"detail": "Company ID is required."},
                    status=status.HTTP_400_BAD_REQUEST
                )
            
            # Parsing date
            try:
                target_date = datetime.strptime(date_str, '%Y-%m-%d').date()
            except ValueError:
                return Response(
                    {"detail": "Invalid date format. Use YYYY-MM-DD."},
                    status=status.HTTP_400_BAD_REQUEST
                )
            
            # Build query
            queryset = AttendanceRecord.objects.filter(date=target_date)
            
            # Apply filters
            if company_id:
                queryset = queryset.filter(employee__employee_company__id=company_id)
            if employee_id:
                queryset = queryset.filter(employee__employee_id=employee_id)
            if department_id:
                queryset = queryset.filter(employee__employee_department__id=department_id)
            if status_filter:
                queryset = queryset.filter(status=status_filter)
            
            # Order by check-in time, then by employee name
            # queryset = queryset.order_by('check_in_time', 'employee__employee_first_name')
            queryset = queryset.order_by('employee__employee_id')
            
            serializer = self.get_serializer(queryset, many=True)

            # Holiday information
            is_holiday = False
            holiday_name = None
            holiday_info = None
            company = None

            if company_id:
                try:
                    company = Company.objects.get(id=company_id)
                    is_holiday = Holiday.is_date_off(company, target_date)
                    if is_holiday:
                        # Try to get holiday details
                        from django.db.models import Q
                        holiday = Holiday.objects.filter(
                            company_id=company_id
                        ).filter(
                            Q(date=target_date, end_date__isnull=True) | 
                            Q(date__lte=target_date, end_date__gte=target_date) |
                            Q(is_recurring_monthly=True, date__day=target_date.day) |
                            Q(is_recurring_yearly=True, date__day=target_date.day, date__month=target_date.month)
                        ).first()
                        
                        # If not found, check weekly recurring holidays
                        if not holiday:
                            day_name = target_date.strftime('%A').lower()
                            holiday = Holiday.objects.filter(
                                company_id=company_id,
                                is_recurring_weekly=True,
                                non_working_days__icontains=day_name
                            ).first()
                        
                        if holiday:
                            holiday_name = holiday.name
                            holiday_type = 'weekly' if holiday.is_recurring_weekly else \
                                        'monthly' if holiday.is_recurring_monthly else \
                                        'yearly' if holiday.is_recurring_yearly else 'one-time'
                            
                            holiday_info = {
                                'name': holiday.name,
                                'type': holiday_type,
                                'description': holiday.description or ''
                            }
                except Company.DoesNotExist:
                    pass
                except Exception:
                    pass
            
            # Get summary statistics
            total_records = queryset.count()
            
            # Status breakdown
            status_breakdown = {}
            for status_code, status_display in AttendanceRecord.ATTENDANCE_STATUS:
                count = queryset.filter(status=status_code).count()
                if count > 0:
                    status_breakdown[status_code] = {
                        'count': count,
                        'display': status_display
                    }
            
            # Department breakdown (if not filtering by specific department)
            department_breakdown = {}
            if not department_id:
                departments = queryset.values_list('employee__employee_department__name', flat=True).distinct()
                for dept in departments:
                    if dept:
                        dept_count = queryset.filter(employee__employee_department__name=dept).count()
                        department_breakdown[dept] = dept_count
            
            # Log the read action
            self.create_log(
                request=request,
                action='READ',
                model_name='AttendanceRecord',
                changes={
                    'query_params': request.query_params.dict(),
                    'total_records': total_records
                }
            )
            
            return Response({
                'date': date_str,
                'weekday': target_date.strftime('%A'),
                'is_holiday': is_holiday,
                'holiday_name': holiday_name,
                'holiday_info': holiday_info,
                'company': {
                    'id': company.id,
                    'name': company.name,
                    'company_location': CompanyLocationSerializer(CompanyLocation.objects.filter(company=company).first()).data
                } if company else None,
                'filters_applied': {
                    'company_id': company_id,
                    'employee_id': employee_id,
                    'department_id': department_id,
                    'status': status_filter
                },
                'summary': {
                    'total_records': total_records,
                    'status_breakdown': status_breakdown,
                    'department_breakdown': department_breakdown
                },
                'attendance_records': serializer.data
            })
            
        except Exception as e:
            return Response({"detail": str(e)}, status=status.HTTP_400_BAD_REQUEST)
        
    @action(detail=False, methods=['GET'], url_path='list-employees',url_name='list-employees')
    def list_employees(self, request):
        """List employees for a company and location with optional department filter."""
        try:
            # Get query parameters
            company_id = request.query_params.get('company_id')
            location_id = request.query_params.get('location_id')
            department_id = request.query_params.get('department_id')
            date_str = request.query_params.get('date')

            if not date_str:
                return Response(
                    {"detail": "Date parameter is required."},
                    status=status.HTTP_400_BAD_REQUEST
                )
            
            try:
                target_date = datetime.strptime(date_str, '%Y-%m-%d').date()
            except ValueError:
                return Response(
                    {"detail": "Invalid date format. Use YYYY-MM-DD."},
                    status=status.HTTP_400_BAD_REQUEST
                )

            # Validate required parameters
            if not company_id:
                return Response(
                    {"detail": "Company ID is required."},
                    status=status.HTTP_400_BAD_REQUEST
                )
            
            if not location_id:
                return Response(
                    {"detail": "Location ID is required."},
                    status=status.HTTP_400_BAD_REQUEST
                )
            
            # Verify company exists
            try:
                company = Company.objects.get(id=company_id)
            except Company.DoesNotExist:
                return Response(
                    {"detail": f"Company with ID {company_id} not found."},
                    status=status.HTTP_404_NOT_FOUND
                )
            
            # Verify location exists and belongs to company
            try:
                location = CompanyLocation.objects.get(id=location_id, company=company)
            except CompanyLocation.DoesNotExist:
                return Response(
                    {"detail": f"Location with ID {location_id} not found for this company."},
                    status=status.HTTP_404_NOT_FOUND
                )
            
            # Build employee query
            employee_queryset = EmployeeBasicInformation.objects.filter(
                employee_company=company,
                employee_working_location=location,
                employee_status='Active'  # Only active employees
            ).select_related(
                'employee_department',
                'employee_designation',
                'employee_company'
            )
            
            # Apply department filter if provided
            if department_id:
                try:
                    department = CompanyDepartment.objects.get(id=department_id, company=company)
                    employee_queryset = employee_queryset.filter(employee_department=department)
                except CompanyDepartment.DoesNotExist:
                    return Response(
                        {"detail": f"Department with ID {department_id} not found for this company."},
                        status=status.HTTP_404_NOT_FOUND
                    )
            
            # Order by employee name
            employee_queryset = employee_queryset.order_by('employee_id')
            
            # Prepare employee data
            employees_data = []
            for employee in employee_queryset:
                employee_attendance = AttendanceRecord.objects.filter(date=target_date,employee=employee).first()
                employee_attendance_data = AttendanceRecordSerializer(employee_attendance).data
                employee_data = {
                    'employee_id': employee.employee_id,
                    'full_name': employee.employee_full_name(),
                    'first_name': employee.employee_first_name,
                    'last_name': employee.employee_last_name,
                    'department': {
                        'id': employee.employee_department.id if employee.employee_department else None,
                        'name': employee.employee_department.name if employee.employee_department else 'N/A'
                    },
                    'designation': {
                        'id': employee.employee_designation.id if employee.employee_designation else None,
                        'title': employee.employee_designation.title if employee.employee_designation else 'N/A'
                    },
                    'status': employee.employee_status,
                    'joining_date': employee.employee_joining_date.strftime('%Y-%m-%d') if employee.employee_joining_date else None,
                    'attendance_record':employee_attendance_data
                }
                employees_data.append(employee_data)
            
            # Log the action
            self.create_log(
                request=request,
                action='READ',
                model_name='EmployeeBasicInformation',
                changes={
                    'action': 'list_employees',
                    'company_id': company_id,
                    'location_id': location_id,
                    'department_id': department_id,
                    'total_employees': len(employees_data)
                }
            )
            
            return Response({
                'company': {
                    'id': company.id,
                    'name': company.name
                },
                'location': {
                    'id': location.id,
                    'name': location.name,
                    'type': location.location_type
                },
                'filters_applied': {
                    'company_id': company_id,
                    'location_id': location_id,
                    'department_id': department_id
                },
                'total_employees': len(employees_data),
                'employees': employees_data
            })
            
        except Exception as e:
            return Response({"detail": str(e)}, status=status.HTTP_400_BAD_REQUEST)
        
    @action(detail=False, methods=['POST'], url_path='create-manual-attendance')
    def create_manual_attendance(self, request):
        """Create manual attendance records for multiple employees for a specific date."""
        try:
            # Get data from request
            date_str = request.data.get('date')
            employees_data = request.data.get('employees', [])
            company_id = request.data.get('company_id')
            location_id = request.data.get('location_id')
            department_id = request.data.get('department_id')  # Optional
            
            # Validate required fields
            if not date_str:
                return Response(
                    {"detail": "Date is required."},
                    status=status.HTTP_400_BAD_REQUEST
                )
            
            if not company_id:
                return Response(
                    {"detail": "Company ID is required."},
                    status=status.HTTP_400_BAD_REQUEST
                )
            
            if not location_id:
                return Response(
                    {"detail": "Location ID is required."},
                    status=status.HTTP_400_BAD_REQUEST
                )
            
            if not employees_data or not isinstance(employees_data, list):
                return Response(
                    {"detail": "Employees data is required and must be a list."},
                    status=status.HTTP_400_BAD_REQUEST
                )
            
            # Parse date
            try:
                target_date = datetime.strptime(date_str, '%Y-%m-%d').date()
            except ValueError:
                return Response(
                    {"detail": "Invalid date format. Use YYYY-MM-DD."},
                    status=status.HTTP_400_BAD_REQUEST
                )
            
            # Check if date is not in the future
            if target_date > timezone.now().date():
                return Response(
                    {"detail": "Cannot create attendance for future dates."},
                    status=status.HTTP_400_BAD_REQUEST
                )
            
            # Verify company exists
            try:
                company = Company.objects.get(id=company_id)
            except Company.DoesNotExist:
                return Response(
                    {"detail": f"Company with ID {company_id} not found."},
                    status=status.HTTP_404_NOT_FOUND
                )
            
            # Verify location exists and belongs to company
            try:
                location = CompanyLocation.objects.get(id=location_id, company=company)
            except CompanyLocation.DoesNotExist:
                return Response(
                    {"detail": f"Location with ID {location_id} not found for this company."},
                    status=status.HTTP_404_NOT_FOUND
                )
            
            # Verify department exists and belongs to company (if provided)
            department = None
            if department_id:
                try:
                    department = CompanyDepartment.objects.get(id=department_id, company=company)
                except CompanyDepartment.DoesNotExist:
                    return Response(
                        {"detail": f"Department with ID {department_id} not found for this company."},
                        status=status.HTTP_404_NOT_FOUND
                    )
            
            # Get attendance settings
            attendance_settings = AttendanceSettings.objects.filter(company=company).first()
            if not attendance_settings:
                return Response(
                    {"detail": "Attendance settings not found for this company."},
                    status=status.HTTP_400_BAD_REQUEST
                )
            
            created_records = []
            errors = []
            
            # Process each employee's attendance data
            for emp_data in employees_data:
                employee_id = emp_data.get('employee_id')
                
                if not employee_id:
                    errors.append({"employee_id": "N/A", "error": "Employee ID is required"})
                    continue
                
                try:
                    # Get employee and validate they belong to the specified location
                    employee_filter = {
                        'employee_id': employee_id,
                        'employee_company': company,
                        'employee_working_location': location
                    }
                    
                    # Add department filter if specified
                    if department:
                        employee_filter['employee_department'] = department
                    
                    employee = EmployeeBasicInformation.objects.get(**employee_filter)
                    
                    # Check if attendance already exists for this date
                    existing_record = AttendanceRecord.objects.filter(
                        employee=employee,
                        date=target_date
                    ).first()
                    
                    if existing_record:
                        errors.append({
                            "employee_id": employee_id,
                            "error": f"Attendance record already exists for {target_date}"
                        })
                        continue
                    
                    # Parse times if provided
                    check_in_time = None
                    check_out_time = None
                    
                    check_in_str = emp_data.get('check_in_time')
                    check_out_str = emp_data.get('check_out_time')
                    
                    if check_in_str:
                        try:
                            # Parse time and combine with date
                            check_in_time_parsed = datetime.strptime(check_in_str, '%H:%M:%S').time()
                            check_in_time = timezone.make_aware(
                                datetime.combine(target_date, check_in_time_parsed),
                                pytz.timezone(attendance_settings.time_zone)
                            )
                        except ValueError:
                            errors.append({
                                "employee_id": employee_id,
                                "error": "Invalid check-in time format. Use HH:MM:SS"
                            })
                            continue
                    
                    if check_out_str:
                        try:
                            check_out_time_parsed = datetime.strptime(check_out_str, '%H:%M:%S').time()
                            check_out_time = timezone.make_aware(
                                datetime.combine(target_date, check_out_time_parsed),
                                pytz.timezone(attendance_settings.time_zone)
                            )
                        except ValueError:
                            errors.append({
                                "employee_id": employee_id,
                                "error": "Invalid check-out time format. Use HH:MM:SS"
                            })
                            continue
                    
                    # Validate check-in is before check-out
                    if check_in_time and check_out_time and check_in_time >= check_out_time:
                        errors.append({
                            "employee_id": employee_id,
                            "error": "Check-out time must be after check-in time"
                        })
                        continue
                    
                    # Calculate work hours if both times provided
                    work_hours = 0.0
                    overtime_hours = 0.0
                    
                    if check_in_time and check_out_time:
                        # Calculate total minutes worked
                        time_diff = check_out_time - check_in_time
                        total_minutes = int(time_diff.total_seconds() / 60)
                        
                        # Get break duration from employee's work schedule
                        work_schedule = EmployeeWorkSchedule.objects.filter(
                            employee=employee,
                            is_current=True,
                            effective_from__lte=target_date,
                            effective_to__gte=target_date
                        ).first()
                        
                        break_minutes = 60  # Default break time
                        standard_hours = 8.0  # Default standard hours
                        
                        if work_schedule and work_schedule.workshift:
                            break_minutes = work_schedule.workshift.break_duration_minutes
                            
                            # Calculate standard hours from work schedule
                            shift = work_schedule.workshift
                            shift_start = datetime.combine(target_date, shift.start_time)
                            shift_end = datetime.combine(target_date, shift.end_time)
                            
                            if shift.is_night_shift and shift.end_time <= shift.start_time:
                                shift_end = shift_end + timedelta(days=1)
                            
                            standard_minutes = (shift_end - shift_start).total_seconds() / 60 - break_minutes
                            standard_hours = max(0, standard_minutes / 60)
                        
                        # Calculate net working hours
                        net_working_minutes = max(0, total_minutes - break_minutes)
                        work_hours = round(net_working_minutes / 60, 2)
                        
                        # Calculate overtime
                        overtime_hours = max(0, work_hours - standard_hours)

                    attendance_status = emp_data.get('status','present')
                    if attendance_status == 'on leave':

                        leave_type_id = emp_data.get('new_leave_id')
                        if not leave_type_id:
                            errors.append({
                                "employee_id": employee_id,
                                "error": f"No leave type provided"
                            })
                            continue
                        leave_type = CompanyLeavePolicy.objects.get(id=leave_type_id)
                        current_year = timezone.now().year
                        employee_leave_balance,created = EmployeeLeaveBalance.objects.get_or_create(employee=employee,leave_policy=leave_type,year=current_year)
                        if employee_leave_balance.get_available_balance() > 0:

                            if LeaveRequest.objects.filter(employee=employee,leave_start_date__lte = target_date,leave_end_date__gte = target_date,status='Approved').exists():
                                errors.append({
                                    "employee_id": employee_id,
                                    "error": f"Employee Already has a leave request approved on this date. Cannot add new leave request."
                                })
                                continue
                            leave_request = LeaveRequest(
                                employee=employee,
                                leave_policy=leave_type,
                                leave_start_date = target_date,
                                leave_end_date = target_date,
                                leave_days = 1,
                                status = 'Approved',
                                balance_already_updated = True

                            )
                            leave_request.save(skip_custom_logic=True)
                            employee_leave_balance.total_used_days += 1
                            employee_leave_balance.save()
                        else:
                            errors.append({
                                "employee_id": employee_id,
                                "error": f"No more leave days available for this type - {leave_type.leave_type}."
                            })
                            continue
  
                    # Create attendance record
                    attendance_record, created = AttendanceRecord.objects.update_or_create(
                        employee=employee,
                        date=target_date,
                        check_in_time=check_in_time,
                        check_out_time=check_out_time,
                        status=attendance_status,
                        check_in_method='manual',
                        check_out_method='manual',
                        check_in_location=emp_data.get('check_in_location', 'Manual Entry'),
                        check_out_location=emp_data.get('check_out_location', 'Manual Entry'),
                        workhours=work_hours,
                        overtime_hours=overtime_hours,
                        notes=emp_data.get('notes', 'Manual attendance entry')
                    )
                    
                    # Serialize the created record
                    serializer = self.get_serializer(attendance_record)
                    created_records.append(serializer.data)

                    if os.environ.get('PROJECT_ENVIRONMENT') == 'development':
                        link = 'http://localhost:3000/dashboards/my-attendance-report'
                    else:
                        link = 'https://hrm.tclinformatix.com/dashboards/my-attendance-report'

                    notification = notification_service.create_notification(title=f"Attendance Submitted",description=f"Your attendance, for the date - {target_date}, has been created.",
                                                                    link=link,company=employee.employee_company)
                    notification_service.send_to_user(notification,employee.employee_id)
                    
                except EmployeeBasicInformation.DoesNotExist:
                    if department:
                        error_msg = f"Employee with ID {employee_id} not found in this company, location, or department"
                    else:
                        error_msg = f"Employee with ID {employee_id} not found in this company or location"
                    errors.append({
                        "employee_id": employee_id,
                        "error": error_msg
                    })
                except Exception as e:
                    errors.append({
                        "employee_id": employee_id,
                        "error": str(e)
                    })
            
            # Log the bulk creation
            self.create_log(
                request=request,
                action='CREATE',
                model_name='AttendanceRecord',
                changes={
                    'action': 'bulk_manual_create',
                    'date': date_str,
                    'company_id': company_id,
                    'location_id': location_id,
                    'department_id': department_id,
                    'total_attempted': len(employees_data),
                    'successful_creations': len(created_records),
                    'errors_count': len(errors)
                }
            )
            
            response_data = {
                'date': date_str,
                'company': {
                    'id': company.id,
                    'name': company.name
                },
                'location': {
                    'id': location.id,
                    'name': location.name,
                    'type': location.location_type
                },
                'department': {
                    'id': department.id,
                    'name': department.name
                } if department else None,
                'filters_applied': {
                    'company_id': company_id,
                    'location_id': location_id,
                    'department_id': department_id
                },
                'summary': {
                    'total_attempted': len(employees_data),
                    'successful_creations': len(created_records),
                    'errors_count': len(errors)
                },
                'created_records': created_records,
                'errors': errors
            }
            
            # Return appropriate status based on results
            if len(created_records) == 0:
                return Response(response_data, status=status.HTTP_400_BAD_REQUEST)
            elif len(errors) > 0:
                return Response(response_data, status=status.HTTP_207_MULTI_STATUS)
            else:
                return Response(response_data, status=status.HTTP_201_CREATED)
            
        except Exception as e:
            return Response({"detail": str(e)}, status=status.HTTP_400_BAD_REQUEST)
        
    @action(detail=False, methods=['PATCH'], url_path='edit-manual-attendance',url_name='edit-manual-attendance')
    def edit_manual_attendance(self, request):
        """Edit an existing manual attendance record."""
        try:
            # Get data from request
            employee_id = request.data.get('employee_id')
            date_str = request.data.get('date')
            
        
            # Get the attendance record
            attendance_record = None
            
            # Find by employee_id and date
            try:
                target_date = datetime.strptime(date_str, '%Y-%m-%d').date()
            except ValueError:
                return Response(
                    {"detail": "Invalid date format. Use YYYY-MM-DD."},
                    status=status.HTTP_400_BAD_REQUEST
                )
            
            try:
                employee = EmployeeBasicInformation.objects.get(employee_id=employee_id)
                attendance_record = AttendanceRecord.objects.get(
                    employee=employee,
                    date=target_date
                )
            except EmployeeBasicInformation.DoesNotExist:
                return Response(
                    {"detail": f"Employee with ID {employee_id} not found."},
                    status=status.HTTP_404_NOT_FOUND
                )
            except AttendanceRecord.DoesNotExist:
                return Response(
                    {"detail": f"Attendance record for employee {employee_id} on {date_str} not found."},
                    status=status.HTTP_404_NOT_FOUND
                )
            
            # Check if record is locked
            if attendance_record.is_locked:
                return Response(
                    {"detail": "Cannot edit locked attendance record."},
                    status=status.HTTP_423_LOCKED
                )
            
            # Get company and attendance settings
            company = attendance_record.employee.employee_company
            attendance_settings = AttendanceSettings.objects.filter(company=company).first()
            
            if not attendance_settings:
                return Response(
                    {"detail": "Attendance settings not found for this company."},
                    status=status.HTTP_400_BAD_REQUEST
                )
            
            # Store original values for logging
            original_values = {
                'check_in_time': attendance_record.check_in_time,
                'check_out_time': attendance_record.check_out_time,
                'status': attendance_record.status,
                'workhours': attendance_record.workhours,
                'overtime_hours': attendance_record.overtime_hours,
                'notes': attendance_record.notes,
                'check_in_location': attendance_record.check_in_location,
                'check_out_location': attendance_record.check_out_location
            }
            
            # Update fields if provided
            updated_fields = []
            
            # Update check-in time
            if 'check_in_time' in request.data:
                check_in_str = request.data.get('check_in_time')
                if check_in_str:
                    try:
                        check_in_time_parsed = datetime.strptime(check_in_str, '%H:%M:%S').time()
                        attendance_record.check_in_time = timezone.make_aware(
                            datetime.combine(attendance_record.date, check_in_time_parsed),
                            pytz.timezone(attendance_settings.time_zone)
                        )
                        updated_fields.append('check_in_time')
                    except ValueError:
                        return Response(
                            {"detail": "Invalid check-in time format. Use HH:MM:SS"},
                            status=status.HTTP_400_BAD_REQUEST
                        )
                else:
                    attendance_record.check_in_time = None
                    updated_fields.append('check_in_time')
            
            # Update check-out time
            if 'check_out_time' in request.data:
                check_out_str = request.data.get('check_out_time')
                if check_out_str:
                    try:
                        check_out_time_parsed = datetime.strptime(check_out_str, '%H:%M:%S').time()
                        attendance_record.check_out_time = timezone.make_aware(
                            datetime.combine(attendance_record.date, check_out_time_parsed),
                            pytz.timezone(attendance_settings.time_zone)
                        )
                        updated_fields.append('check_out_time')
                    except ValueError:
                        return Response(
                            {"detail": "Invalid check-out time format. Use HH:MM:SS"},
                            status=status.HTTP_400_BAD_REQUEST
                        )
                else:
                    attendance_record.check_out_time = None
                    updated_fields.append('check_out_time')
            
            # Validate times
            if attendance_record.check_in_time and attendance_record.check_out_time:
                if attendance_record.check_in_time >= attendance_record.check_out_time:
                    return Response(
                        {"detail": "Check-out time must be after check-in time"},
                        status=status.HTTP_400_BAD_REQUEST
                    )
            
            # Update other fields
            if 'status' in request.data:
                new_status = request.data.get('status')
                valid_statuses = [choice[0] for choice in AttendanceRecord.ATTENDANCE_STATUS]
                if new_status in valid_statuses:
                    
                    old_status = attendance_record.status
                    if old_status == 'on leave':
                        old_leave_id = request.data.get('old_leave_id')
                        leave_type = CompanyLeavePolicy.objects.get(pk=old_leave_id)
                        # Find any leave request that covers this date (could be multi-day)
                        overlapping_leave_request = LeaveRequest.objects.filter(
                            employee=employee,
                            leave_policy=leave_type,
                            leave_start_date__lte=target_date,
                            leave_end_date__gte=target_date,
                            status='Approved'
                        ).first()
                        
                        if overlapping_leave_request:
                            leave_type = overlapping_leave_request.leave_policy
                            current_year = timezone.now().year
                            
                            # Get employee leave balance
                            employee_leave_balance, created = EmployeeLeaveBalance.objects.get_or_create(
                                employee=employee, 
                                leave_policy=leave_type, 
                                year=current_year
                            )
                            
                            # Store original leave request details
                            original_start = overlapping_leave_request.leave_start_date
                            original_end = overlapping_leave_request.leave_end_date
                            original_reason = overlapping_leave_request.leave_reason
                            
                            # Delete the original leave request
                            overlapping_leave_request.delete()
                            
                            # Restore one day to the balance (for the work day)
                            if not created:
                                employee_leave_balance.total_used_days = max(0, employee_leave_balance.total_used_days - 1)
                                employee_leave_balance.save()
                            
                            # Create new leave requests for periods before and after the work day
                            split_message = ""
                            
                            # Create leave request for period BEFORE work day (if any)
                            if original_start < target_date:
                                # Calculate working days for before period
                                before_working_days = 0
                                current_date = original_start
                                before_end = target_date - timedelta(days=1)
                                
                                while current_date <= before_end:
                                    if not Holiday.is_date_off(company, current_date):
                                        before_working_days += 1
                                    current_date += timedelta(days=1)
                                
                                if before_working_days > 0:
                                    leave_request_before = LeaveRequest(
                                        employee=employee,
                                        leave_policy=leave_type,
                                        leave_start_date=original_start,
                                        leave_end_date=target_date - timedelta(days=1),
                                        leave_days=before_working_days,
                                        status='Approved',
                                        balance_already_updated=True,
                                        leave_reason=f"Split from original leave ({original_start} to {original_end}) - employee worked on {target_date}. Original reason: {original_reason or 'N/A'}"
                                    )
                                    leave_request_before.save(skip_custom_logic=True)
                                    employee_leave_balance.total_used_days += before_working_days
                                    split_message += f"Leave period {original_start} to {target_date - timedelta(days=1)} maintained. "
                            
                            # Create leave request for period AFTER work day (if any)
                            if original_end > target_date:
                                # Calculate working days for after period
                                after_working_days = 0
                                current_date = target_date + timedelta(days=1)
                                after_end = original_end
                                
                                while current_date <= after_end:
                                    if not Holiday.is_date_off(company, current_date):
                                        after_working_days += 1
                                    current_date += timedelta(days=1)
                                
                                if after_working_days > 0:
                                    leave_request_after = LeaveRequest(
                                        employee=employee,
                                        leave_policy=leave_type,
                                        leave_start_date=target_date + timedelta(days=1),
                                        leave_end_date=original_end,
                                        leave_days=after_working_days,
                                        status='Approved',
                                        balance_already_updated=True,
                                        leave_reason=f"Split from original leave ({original_start} to {original_end}) - employee worked on {target_date}. Original reason: {original_reason or 'N/A'}"
                                    )
                                    leave_request_after.save(skip_custom_logic=True)
                                    employee_leave_balance.total_used_days += after_working_days
                                    split_message += f"Leave period {target_date + timedelta(days=1)} to {original_end} maintained."
                            
                            # Save the updated balance
                            employee_leave_balance.save()
                            
                            # Add split information to attendance notes
                            split_info = f"Original leave request ({original_start} to {original_end}) was split due to attendance on {target_date}. {split_message}"
                            existing_notes = attendance_record.notes or ''
                            timestamp = timezone.now().strftime('%Y-%m-%d %H:%M:%S')
                            attendance_record.notes = f"{existing_notes}\n[{timestamp}] Leave Split: {split_info}".strip()

                    if new_status == 'on leave':
                        new_leave_id = request.data.get('new_leave_id')
                        leave_type = CompanyLeavePolicy.objects.get(pk=new_leave_id)
                        current_year = timezone.now().year
                        employee_leave_balance,created = EmployeeLeaveBalance.objects.get_or_create(employee=employee,leave_policy=leave_type,year=current_year)
                        if employee_leave_balance.get_available_balance() > 0:
                            if LeaveRequest.objects.filter(employee=employee,leave_start_date__lte = target_date,leave_end_date__gte = target_date,status='Approved').exists():
                                return Response({'error':f"Employee {employee.employee_id} already has a leave request on this date"},status=status.HTTP_400_BAD_REQUEST)

                            leave_request = LeaveRequest(
                                employee=employee,
                                leave_policy=leave_type,
                                leave_start_date = target_date,
                                leave_end_date = target_date,
                                leave_days = 1,
                                status = 'Approved',
                                balance_already_updated = True
                            )
                            leave_request.save(skip_custom_logic=True)
                            employee_leave_balance.total_used_days += leave_request.leave_days
                            employee_leave_balance.save()
                        else:
                            return Response({'error':f'No more leave days available for this type -{leave_type.leave_type} for the employee - {employee.employee_id}'},status=status.HTTP_400_BAD_REQUEST)

                    attendance_record.status = new_status
                    updated_fields.append('status')
                else:
                    return Response(
                        {"detail": f"Invalid status. Choose from: {valid_statuses}"},
                        status=status.HTTP_400_BAD_REQUEST
                    )
            
            if 'check_in_location' in request.data:
                attendance_record.check_in_location = request.data.get('check_in_location', attendance_record.check_in_location)
                updated_fields.append('check_in_location')
            
            if 'check_out_location' in request.data:
                attendance_record.check_out_location = request.data.get('check_out_location', attendance_record.check_out_location)
                updated_fields.append('check_out_location')
            
            if 'notes' in request.data:
                new_notes = request.data.get('notes', '')
                if new_notes:
                    existing_notes = attendance_record.notes or ''
                    timestamp = timezone.now().strftime('%Y-%m-%d %H:%M:%S')
                    attendance_record.notes = f"{existing_notes}\n[{timestamp}] Manual edit: {new_notes}".strip()
                updated_fields.append('notes')
            
            # Recalculate work hours if times were updated
            if attendance_record.check_in_time and attendance_record.check_out_time:
                # Calculate total minutes worked
                time_diff = attendance_record.check_out_time - attendance_record.check_in_time
                total_minutes = int(time_diff.total_seconds() / 60)
                
                # Get break duration from employee's work schedule
                work_schedule = EmployeeWorkSchedule.objects.filter(
                    employee=attendance_record.employee,
                    is_current=True,
                    effective_from__lte=attendance_record.date,
                    effective_to__gte=attendance_record.date
                ).first()
                
                break_minutes = 60  # Default break time
                standard_hours = 8.0  # Default standard hours
                
                if work_schedule and work_schedule.workshift:
                    break_minutes = work_schedule.workshift.break_duration_minutes
                    
                    # Calculate standard hours from work schedule
                    shift = work_schedule.workshift
                    shift_start = datetime.combine(attendance_record.date, shift.start_time)
                    shift_end = datetime.combine(attendance_record.date, shift.end_time)
                    
                    if shift.is_night_shift and shift.end_time <= shift.start_time:
                        shift_end = shift_end + timedelta(days=1)
                    
                    standard_minutes = (shift_end - shift_start).total_seconds() / 60 - break_minutes
                    standard_hours = max(0, standard_minutes / 60)
                
                # Calculate net working hours
                net_working_minutes = max(0, total_minutes - break_minutes)
                work_hours = round(net_working_minutes / 60, 2)
                
                # Calculate overtime
                overtime_hours = max(0, work_hours - standard_hours)
                
                attendance_record.workhours = work_hours
                attendance_record.overtime_hours = overtime_hours
                updated_fields.extend(['workhours', 'overtime_hours'])
            
            # Save the record
            attendance_record.save()
            
            # Prepare changes for logging
            changes = {
                'updated_fields': updated_fields,
                'original_values': {k: str(v) for k, v in original_values.items()},
                'new_values': {
                    'check_in_time': str(attendance_record.check_in_time),
                    'check_out_time': str(attendance_record.check_out_time),
                    'status': attendance_record.status,
                    'workhours': str(attendance_record.workhours),
                    'overtime_hours': str(attendance_record.overtime_hours),
                    'notes': attendance_record.notes,
                    'check_in_location': attendance_record.check_in_location,
                    'check_out_location': attendance_record.check_out_location
                }
            }
            
            # Log the update
            self.create_log(
                request=request,
                action='UPDATE',
                model_name='AttendanceRecord',
                record_id=attendance_record.id,
                changes=changes
            )
            
            # Serialize and return the updated record
            serializer = self.get_serializer(attendance_record)
            if os.environ.get('PROJECT_ENVIRONMENT') == 'development':
                link = 'http://localhost:3000/dashboards/my-attendance-report'
            else:
                link = 'https://hrm.tclinformatix.com/dashboards/my-attendance-report'
            notification = notification_service.create_notification(title=f"Attendance Updated",description=f"Your attendance, for the date - {target_date}, has been updated.",
                                                                    link=link,company=employee.employee_company)
            notification_service.send_to_user(notification,employee.employee_id)
            
            return Response({
                'message': 'Attendance record updated successfully',
                'updated_fields': updated_fields,
                'attendance_record': serializer.data
            })
            
        except Exception as e:
            return Response({"detail": str(e)}, status=status.HTTP_400_BAD_REQUEST)
    
    @action(detail=False, methods=['POST'], url_path='sync-biotime')
    def sync_from_biotime(self, request):
        """Manually trigger sync from BioTime for a specific date."""
        try:
            date_str = request.data.get('date')
            company_id = request.data.get('company_id',None)
            
            if not date_str:
                return Response(
                    {"detail": "Date parameter is required."},
                    status=status.HTTP_400_BAD_REQUEST
                )
            
            # Initialize BioTime service
            print(company_id)
            biotime_service = BiotimeService(company_id)
            
            # Fetch and process attendance
            result = biotime_service.process_attendance_for_date(date_str, company_id)
            
            # Log the sync action
            self.create_log(
                request=request,
                action='SYNC',
                model_name='AttendanceRecord',
                changes={
                    'source': 'biotime',
                    'date': date_str,
                    'company_id': company_id,
                    'result': result
                }
            )
            
            return Response(result)
            
        except Exception as e:
            return Response({"detail": str(e)}, status=status.HTTP_400_BAD_REQUEST)
    
    @action(detail=True, methods=['patch'], url_path='update-status')
    def update_attendance_status(self, request, pk=None):
        """Update attendance status for a specific record."""
        try:
            attendance_record = self.get_object()
            new_status = request.data.get('status')
            notes = request.data.get('notes', '')
            
            if not new_status:
                return Response(
                    {"detail": "Status is required."},
                    status=status.HTTP_400_BAD_REQUEST
                )
            
            if attendance_record.is_locked:
                return Response(
                    {"detail": f"Cannot Update Attendance Now. Attendance is locked."},
                    status=status.HTTP_423_LOCKED
                )
            
            # Validate status
            valid_statuses = [choice[0] for choice in AttendanceRecord.ATTENDANCE_STATUS]
            if new_status not in valid_statuses:
                return Response(
                    {"detail": f"Invalid status. Choose from: {valid_statuses}"},
                    status=status.HTTP_400_BAD_REQUEST
                )
            
            # Store original status
            original_status = attendance_record.status
            
            # Update status
            attendance_record.status = new_status
            if notes:
                existing_notes = attendance_record.notes or ''
                attendance_record.notes = f"{existing_notes}\nStatus updated: {notes}".strip()
            attendance_record.save()
            
            # Log the update
            self.create_log(
                request=request,
                action='UPDATE',
                model_name='AttendanceRecord',
                record_id=attendance_record.id,
                changes={
                    'field': 'status',
                    'before': original_status,
                    'after': new_status,
                    'notes': notes
                }
            )
            if os.environ.get('PROJECT_ENVIRONMENT') == 'development':
                link = 'http://localhost:3000/dashboards/my-attendance-report'
            else:
                link = 'https://hrm.tclinformatix.com/dashboards/my-attendance-report'
            serializer = self.get_serializer(attendance_record)
            notification = notification_service.create_notification(title=f"Attendance Status Updated",description=f"Your attendance status, for the date - {target_date}, has been updated from {original_status} to {new_status}",
                                                                    link=link,company=employee.employee_company)
            notification_service.send_to_user(notification,attendance_record.employee.employee_id)
            return Response(serializer.data)
            
        except Exception as e:
            return Response({"detail": str(e)}, status=status.HTTP_400_BAD_REQUEST)
    
    @action(detail=False, methods=['GET'], url_path='employee-monthly-report')
    def employee_monthly_report(self, request):
        """Get detailed monthly attendance report for an employee."""
        try:
            employee_id = request.query_params.get('employee_id')
            month = request.query_params.get('month')  # Format: YYYY-MM
            company_id = request.query_params.get('company_id')

            
            if not all([employee_id, month, company_id]):
                return Response(
                    {"detail": "employee_id, company_id and month are required."},
                    status=status.HTTP_400_BAD_REQUEST
                )
            
            # Parse month
            try:
                year, month_num = month.split('-')
                year = int(year)
                month_num = int(month_num)
            except ValueError:
                return Response(
                    {"detail": "Invalid month format. Use YYYY-MM."},
                    status=status.HTTP_400_BAD_REQUEST
                )
            
            try:
                company = Company.objects.get(id=company_id)
            except Company.DoesNotExist:
                return Response(
                    {"detail": f"Company with ID {company_id} not found."},
                    status=status.HTTP_404_NOT_FOUND
                )
            
            # Get employee with related data
            try:
                employee = EmployeeBasicInformation.objects.select_related(
                    'employee_department',
                    'employee_company'
                ).get(employee_id=employee_id)
            except EmployeeBasicInformation.DoesNotExist:
                return Response(
                    {"detail": f"Employee with ID {employee_id} not found."},
                    status=status.HTTP_404_NOT_FOUND
                )

            attendace_settings = AttendanceSettings.objects.filter(company=company).first()
            strict_attendance = attendace_settings.strict_attendance
            if not company:
                return Response(
                    {"detail": "Employee has no associated company."},
                    status=status.HTTP_400_BAD_REQUEST
                )
            
            # Get attendance records for the month
            start_date = date(year, month_num, 1)
            if month_num == 12:
                end_date = date(year + 1, 1, 1) - timedelta(days=1)
            else:
                end_date = date(year, month_num + 1, 1) - timedelta(days=1)
            
            attendance_records = AttendanceRecord.objects.filter(
                employee=employee,
                date__range=[start_date, end_date]
            ).order_by('date')
            # Initialize BiotimeService if strict_attendance is enabled
            biotime_service = BiotimeService(company.pk)
            if strict_attendance:
                try:
                    company_id = company.id
                    biotime_service = BiotimeService(company_id)
                    # Authenticate once for the month
                    if not biotime_service.authenticate():
                        # If authentication fails, fall back to non-strict mode
                        strict_attendance = False
                        biotime_service = None
                except Exception as e:
                    # If BiotimeService initialization fails, fall back to non-strict mode
                    strict_attendance = False
                    biotime_service = None
            
            # Get employee's work schedule for the month
            work_schedule = EmployeeWorkSchedule.objects.filter(
                employee=employee,
                is_current=True,
                effective_from__lte=end_date,
                effective_to__gte=start_date
            ).first()
            # Calculate duty duration from work schedule
            duty_duration_hours = 0
            if work_schedule and work_schedule.workshift:
                shift = work_schedule.workshift
                shift_start = datetime.combine(date.today(), shift.start_time)
                shift_end = datetime.combine(date.today(), shift.end_time)
                
                # Handle night shifts
                if shift.is_night_shift and shift.end_time <= shift.start_time:
                    shift_end = shift_end + timedelta(days=1)
                
                # Calculate duty duration in hours
                duty_duration_seconds = (shift_end - shift_start).total_seconds()
                duty_duration_hours = duty_duration_seconds / 3600
            
            # Create detailed attendance data
            detailed_records = []
            total_worked_hours = 0
            total_regular_hours = 0
            total_overtime_hours = 0
            
            # Holiday tracking
            holiday_days = []
            weekend_days = []
            working_days_count = 0
            # Create a record for each day of the month
            current_date = start_date
            while current_date <= end_date:
                # Find attendance record for this date
                attendance_record = attendance_records.filter(date=current_date).first()
                # Get weekday name
                weekday = current_date.strftime('%A')

                is_weekend = False
                company_weekend_days = list(self.get_company_non_working_days(company))
                for days in company_weekend_days:
                    if current_date.weekday() == self.get_week_day_number(days):
                        is_weekend = True
                        break
                # Check if it's a company holiday
                is_holiday = Holiday.is_date_off(company, current_date)
                
                # Get holiday details if it's a holiday
                holiday_info = None
                if is_holiday:
                    # Find the specific holiday record
                    from django.db.models import Q
                    holiday_record = Holiday.objects.filter(
                        company=company
                    ).filter(
                        # Single or multi-day holiday matches
                        Q(date=current_date, end_date__isnull=True) | 
                        Q(date__lte=current_date, end_date__gte=current_date) |
                        # Monthly recurring (same day of month)
                        Q(is_recurring_monthly=True, date__day=current_date.day) |
                        # Yearly recurring (same day and month)
                        Q(is_recurring_yearly=True, date__day=current_date.day, date__month=current_date.month)
                    ).first()
                    
                    # If not found, check weekly recurring holidays
                    if not holiday_record:
                        day_name = current_date.strftime('%A').lower()
                        holiday_record = Holiday.objects.filter(
                            company=company,
                            is_recurring_weekly=True,
                            non_working_days__icontains=day_name
                        ).first()
                    
                    if holiday_record:
                        holiday_type = 'weekly' if holiday_record.is_recurring_weekly else \
                                    'monthly' if holiday_record.is_recurring_monthly else \
                                    'yearly' if holiday_record.is_recurring_yearly else 'one-time'
                        
                        holiday_info = {
                            'name': holiday_record.name,
                            'type': holiday_type,
                            'description': holiday_record.description or ''
                        }
                
                # Determine if it's a non-working day (weekend OR holiday)
                is_non_working_day = is_weekend or is_holiday
                
                # Count working days (exclude weekends and holidays)
                if not is_non_working_day:
                    working_days_count += 1
                
                # Track holiday and weekend days for summary
                if is_holiday:
                    holiday_days.append({
                        'date': current_date.strftime('%Y-%m-%d'),
                        'name': holiday_info['name'] if holiday_info else 'Holiday',
                        'type': holiday_info['type'] if holiday_info else 'unknown'
                    })
                if is_weekend:
                    weekend_days.append(current_date.strftime('%Y-%m-%d'))
                
                if attendance_record:
                    # Calculate worked hours
                    worked_hours = attendance_record.workhours or 0
                    overtime_hours = attendance_record.overtime_hours or 0
                    regular_hours = max(0, worked_hours - overtime_hours)
                    
                    # Add to totals
                    total_worked_hours += worked_hours
                    total_regular_hours += regular_hours
                    total_overtime_hours += overtime_hours
                    
                    if strict_attendance and biotime_service:
                        # Fetch all punch records for this date
                        try:
                            date_str = current_date.strftime('%Y-%m-%d')
                            biotime_records = biotime_service.fetch_all_records(date_str)
                            
                            # Filter records for this specific employee
                            emp_code = employee_id
                            if company.employee_id_prefix:
                                # Remove prefix if it exists for matching
                                prefix = company.employee_id_prefix
                                if emp_code.startswith(prefix):
                                    emp_code = emp_code[len(prefix):]
                            
                            employee_punches = [
                                record for record in biotime_records 
                                if record.get('emp_code') == emp_code
                            ]
                            
                            # Sort punches by time
                            sorted_punches = sorted(employee_punches, key=lambda x: x['punch_time'])
                            
                            # Format all punch times
                            all_punches = []
                            for punch in sorted_punches:
                                punch_datetime = datetime.strptime(punch['punch_time'], '%Y-%m-%d %H:%M:%S')
                                all_punches.append({
                                    'time': punch_datetime.strftime('%H:%M:%S'),
                                    'location': punch.get('area_alias', 'Unknown'),
                                    'terminal': punch.get('terminal_alias', 'Unknown')
                                })
                            
                            record_data = {
                                'employee_id': employee.employee_id,
                                'first_name': employee.employee_first_name,
                                'department_name': employee.employee_department.name if employee.employee_department else 'N/A',
                                'date': current_date.strftime('%Y-%m-%d'),
                                'weekday': weekday,
                                'clock_in': attendance_record.check_in_time.astimezone(pytz.timezone(attendace_settings.time_zone)).strftime('%H:%M:%S') if attendance_record.check_in_time else '--:--:--',
                                'clock_out': attendance_record.check_out_time.astimezone(pytz.timezone(attendace_settings.time_zone)).strftime('%H:%M:%S') if attendance_record.check_out_time else '--:--:--',
                                'all_punches': all_punches,  # All punch times with details
                                'total_punches': len(all_punches),
                                'duty_duration_hours': f"{duty_duration_hours:.2f}",
                                'total_worked_hours': f"{worked_hours:.2f}",
                                'regular_hours': f"{regular_hours:.2f}",
                                'overtime_hours': f"{overtime_hours:.2f}",
                                'status': attendance_record.status,
                                'is_weekend': is_weekend,
                                'is_holiday': is_holiday,
                                'is_non_working_day': is_non_working_day,
                                'holiday_info': holiday_info,
                                'notes': attendance_record.notes or '',
                                'check_in_location': attendance_record.check_in_location or 'N/A',
                                'check_out_location': attendance_record.check_out_location or 'N/A'
                            }
                        except Exception as e:
                            # If fetching punch data fails, fall back to regular format
                            record_data = {
                                'employee_id': employee.employee_id,
                                'first_name': employee.employee_first_name,
                                'department_name': employee.employee_department.name if employee.employee_department else 'N/A',
                                'date': current_date.strftime('%Y-%m-%d'),
                                'weekday': weekday,
                                'clock_in': attendance_record.check_in_time.astimezone(pytz.timezone(attendace_settings.time_zone)).strftime('%H:%M:%S') if attendance_record.check_in_time else '--:--:--',
                                'clock_out': attendance_record.check_out_time.astimezone(pytz.timezone(attendace_settings.time_zone)).strftime('%H:%M:%S') if attendance_record.check_out_time else '--:--:--',
                                'all_punches': [],
                                'total_punches': 0,
                                'punch_fetch_error': str(e),
                                'duty_duration_hours': f"{duty_duration_hours:.2f}",
                                'total_worked_hours': f"{worked_hours:.2f}",
                                'regular_hours': f"{regular_hours:.2f}",
                                'overtime_hours': f"{overtime_hours:.2f}",
                                'status': attendance_record.status,
                                'is_weekend': is_weekend,
                                'is_holiday': is_holiday,
                                'is_non_working_day': is_non_working_day,
                                'holiday_info': holiday_info,
                                'notes': attendance_record.notes or '',
                                'check_in_location': attendance_record.check_in_location or 'N/A',
                                'check_out_location': attendance_record.check_out_location or 'N/A'
                            }
                    else:
                        # Regular format (non-strict mode)
                        record_data = {
                            'employee_id': employee.employee_id,
                            'first_name': employee.employee_first_name,
                            'department_name': employee.employee_department.name if employee.employee_department else 'N/A',
                            'date': current_date.strftime('%Y-%m-%d'),
                            'weekday': weekday,
                            'clock_in': attendance_record.check_in_time.astimezone(pytz.timezone(attendace_settings.time_zone)).strftime('%H:%M:%S') if attendance_record.check_in_time else '--:--:--',
                            'clock_out': attendance_record.check_out_time.astimezone(pytz.timezone(attendace_settings.time_zone)).strftime('%H:%M:%S') if attendance_record.check_out_time else '--:--:--',
                            'duty_duration_hours': f"{duty_duration_hours:.2f}",
                            'total_worked_hours': f"{worked_hours:.2f}",
                            'regular_hours': f"{regular_hours:.2f}",
                            'overtime_hours': f"{overtime_hours:.2f}",
                            'status': attendance_record.status,
                            'is_weekend': is_weekend,
                            'is_holiday': is_holiday,
                            'is_non_working_day': is_non_working_day,
                            'holiday_info': holiday_info,
                            'notes': attendance_record.notes or '',
                            'check_in_location': attendance_record.check_in_location or 'N/A',
                            'check_out_location': attendance_record.check_out_location or 'N/A'
                        }
                else:
                    # No attendance record for this date
                    base_record = {
                        'employee_id': employee.employee_id,
                        'first_name': employee.employee_first_name,
                        'department_name': employee.employee_department.name if employee.employee_department else 'N/A',
                        'date': current_date.strftime('%Y-%m-%d'),
                        'weekday': weekday,
                        'clock_in': '--:--:--',
                        'clock_out': '--:--:--',
                        'duty_duration_hours': f"{duty_duration_hours:.2f}",
                        'total_worked_hours': '0.00',
                        'regular_hours': '0.00',
                        'overtime_hours': '0.00',
                        'status': 'holiday' if is_holiday else ('weekend' if is_weekend else 'no_record'),
                        'is_weekend': is_weekend,
                        'is_holiday': is_holiday,
                        'is_non_working_day': is_non_working_day,
                        'holiday_info': holiday_info,
                        'notes': holiday_info['name'] if holiday_info else ('Weekend' if is_weekend else 'No attendance record'),
                        'check_in_location': 'N/A',
                        'check_out_location': 'N/A'
                    }
                    
                    if strict_attendance:
                        base_record.update({
                            'all_punches': [],
                            'total_punches': 0
                        })
                    
                    record_data = base_record
                
                detailed_records.append(record_data)
                current_date += timedelta(days=1)
            
            # Calculate summary statistics
            total_days = (end_date - start_date).days + 1
            weekends = len(weekend_days)
            holidays = len(holiday_days)
            
            # Get attendance statistics (only from actual attendance records)
            present_days = attendance_records.filter(status='present').count()
            absent_days = attendance_records.filter(status='absent').count()
            late_days = attendance_records.filter(status='late').count()
            half_days = attendance_records.filter(status='half day').count()
            on_leave_days = attendance_records.filter(status='on leave').count()
            
            # Days with no attendance records (excluding holidays and weekends)
            no_record_days = working_days_count - attendance_records.count()
            
            # Calculate attendance percentage based on working days only
            attendance_percentage = (present_days / working_days_count * 100) if working_days_count > 0 else 0
            
            # Log the report generation
            self.create_log(
                request=request,
                action='REPORT',
                model_name='AttendanceRecord',
                changes={
                    'report_type': 'detailed_monthly',
                    'employee_id': employee_id,
                    'company_id': company_id,
                    'month': month,
                    'strict_attendance': strict_attendance,
                    'total_records': len(detailed_records),
                    'working_days': working_days_count,
                    'holidays': holidays,
                    'weekends': weekends
                }
            )
            
            response_data = {
                'strict_attendance_mode': strict_attendance,
                'employee_info': {
                    'employee_id': employee.employee_id,
                    'full_name': employee.employee_full_name(),
                    'first_name': employee.employee_first_name,
                    'last_name': employee.employee_last_name,
                    'department': employee.employee_department.name if employee.employee_department else 'N/A',
                    'company': company.name if company else 'N/A'
                },
                'report_period': {
                    'month': month,
                    'start_date': start_date.strftime('%Y-%m-%d'),
                    'end_date': end_date.strftime('%Y-%m-%d'),
                    'total_days': total_days,
                    'working_days': working_days_count,
                    'weekends': weekends,
                    'holidays': holidays,
                },
                'work_schedule': {
                    'duty_duration_hours': f"{duty_duration_hours:.2f}",
                    'shift_start': work_schedule.workshift.start_time.strftime('%H:%M:%S') if work_schedule and work_schedule.workshift else 'N/A',
                    'shift_end': work_schedule.workshift.end_time.strftime('%H:%M:%S') if work_schedule and work_schedule.workshift else 'N/A',
                    'is_night_shift': work_schedule.workshift.is_night_shift if work_schedule and work_schedule.workshift else False
                },
                'summary': {
                    'total_days': total_days,
                    'working_days': working_days_count,
                    'weekends': weekends,
                    'holidays': holidays,
                    'present_days': present_days,
                    'absent_days': absent_days,
                    'late_days': late_days,
                    'half_days': half_days,
                    'on_leave_days': on_leave_days,
                    'no_record_days': max(0, no_record_days),
                    'attendance_percentage': f"{attendance_percentage:.1f}%"
                },
                'time_summary': {
                    'total_worked_hours': f"{total_worked_hours:.2f}",
                    'total_regular_hours': f"{total_regular_hours:.2f}",
                    'total_overtime_hours': f"{total_overtime_hours:.2f}",
                    'average_daily_hours': f"{total_worked_hours / working_days_count:.2f}" if working_days_count > 0 else "0.00"
                },
                'holiday_details': {
                    'total_holidays': len(holiday_days),
                    'holiday_list': holiday_days
                },
                'weekend_details': {
                    'total_weekends': len(weekend_days),
                    'weekend_dates': weekend_days
                },
                'detailed_attendance': detailed_records
            }
            
            return Response(response_data)
            
        except Exception as e:
            return Response({"detail": str(e)}, status=status.HTTP_400_BAD_REQUEST)
        
    @action(detail=False, methods=['GET'], url_path='employee-weekly-report')
    def employee_weekly_report(self, request):
        """Get weekly attendance report for an employee."""
        try:
            employee_id = request.query_params.get('employee_id')
            week_start = request.query_params.get('date')  # Format: YYYY-MM-DD
            company_id = request.query_params.get('company_id')
            
            if not all([employee_id, week_start,company_id]):
                return Response(
                    {"detail": "employee_id, company_id and week_start are required."},
                    status=status.HTTP_400_BAD_REQUEST
                )
            
            # Parse selected date and calculate previous 6 days
            try:
                end_date = datetime.strptime(week_start, '%Y-%m-%d').date()
                start_date = end_date - timedelta(days=6)
            except ValueError:
                return Response(
                    {"detail": "Invalid week_start format. Use YYYY-MM-DD."},
                    status=status.HTTP_400_BAD_REQUEST
                )
            
            try:
                company = Company.objects.get(id=company_id)
            except Company.DoesNotExist:
                return Response(
                    {"detail": f"Company with ID {company_id} not found."},
                    status=status.HTTP_404_NOT_FOUND
                )
            
            # Get employee with related data
            try:
                employee = EmployeeBasicInformation.objects.select_related(
                    'employee_department',
                    'employee_company'
                ).get(employee_id=employee_id)
            except EmployeeBasicInformation.DoesNotExist:
                return Response(
                    {"detail": f"Employee with ID {employee_id} not found."},
                    status=status.HTTP_404_NOT_FOUND
                )
            
            attendace_settings = AttendanceSettings.objects.filter(company=company).first()
            strict_attendance = attendace_settings.strict_attendance
            if not company:
                return Response(
                    {"detail": "Employee has no associated company."},
                    status=status.HTTP_400_BAD_REQUEST
                )
            
            # Get attendance records for the week
            attendance_records = AttendanceRecord.objects.filter(
                employee=employee,
                date__gte=start_date,
                date__lte=end_date
            ).order_by('date')
            
            # Initialize BiotimeService if strict_attendance is enabled
            biotime_service = None
            if strict_attendance:
                try:
                    company_id = company.id
                    biotime_service = BiotimeService(company_id)
                    # Authenticate once for the week
                    if not biotime_service.authenticate():
                        # If authentication fails, fall back to non-strict mode
                        strict_attendance = False
                        biotime_service = None
                except Exception as e:
                    # If BiotimeService initialization fails, fall back to non-strict mode
                    strict_attendance = False
                    biotime_service = None
            
            # Get employee's work schedule for duty duration calculation
            work_schedule = EmployeeWorkSchedule.objects.filter(
                employee=employee,
                is_current=True,
                effective_from__lte=end_date,
                effective_to__gte=start_date
            ).first()
            
            # Calculate duty duration from work schedule
            duty_duration_hours = 0
            if work_schedule and work_schedule.workshift:
                shift = work_schedule.workshift
                shift_start = datetime.combine(date.today(), shift.start_time)
                shift_end = datetime.combine(date.today(), shift.end_time)
                
                # Handle night shifts
                if shift.is_night_shift and shift.end_time <= shift.start_time:
                    shift_end = shift_end + timedelta(days=1)
                
                # Calculate duty duration in hours
                duty_duration_seconds = (shift_end - shift_start).total_seconds()
                duty_duration_hours = duty_duration_seconds / 3600
            
            # Process each day of the week
            daily_records = []
            total_weekly_hours = 0
            total_regular_hours = 0
            total_overtime_hours = 0
            
            # Holiday and weekend tracking
            holiday_days = []
            weekend_days = []
            working_days_count = 0
            
            current_date = start_date
            while current_date <= end_date:
                # Find attendance record for this date
                attendance_record = attendance_records.filter(date=current_date).first()
                
                # Get weekday name
                weekday = current_date.strftime('%A')
                
                # Check if it's a weekend using company's non-working days
                is_weekend = False
                company_weekend_days = list(self.get_company_non_working_days(company))
                for days in company_weekend_days:
                    if current_date.weekday() == self.get_week_day_number(days):
                        is_weekend = True
                        break
                
                # Check if it's a company holiday
                is_holiday = Holiday.is_date_off(company, current_date)
                
                # Get holiday details if it's a holiday
                holiday_info = None
                if is_holiday:
                    # Find the specific holiday record
                    from django.db.models import Q
                    holiday_record = Holiday.objects.filter(
                        company=company
                    ).filter(
                        # Single or multi-day holiday matches
                        Q(date=current_date, end_date__isnull=True) | 
                        Q(date__lte=current_date, end_date__gte=current_date) |
                        # Monthly recurring (same day of month)
                        Q(is_recurring_monthly=True, date__day=current_date.day) |
                        # Yearly recurring (same day and month)
                        Q(is_recurring_yearly=True, date__day=current_date.day, date__month=current_date.month)
                    ).first()
                    
                    # If not found, check weekly recurring holidays
                    if not holiday_record:
                        day_name = current_date.strftime('%A').lower()
                        holiday_record = Holiday.objects.filter(
                            company=company,
                            is_recurring_weekly=True,
                            non_working_days__icontains=day_name
                        ).first()
                    
                    if holiday_record:
                        holiday_type = 'weekly' if holiday_record.is_recurring_weekly else \
                                    'monthly' if holiday_record.is_recurring_monthly else \
                                    'yearly' if holiday_record.is_recurring_yearly else 'one-time'
                        
                        holiday_info = {
                            'name': holiday_record.name,
                            'type': holiday_type,
                            'description': holiday_record.description or ''
                        }
                
                # Determine if it's a non-working day (weekend OR holiday)
                is_non_working_day = is_weekend or is_holiday
                
                # Count working days (exclude weekends and holidays)
                if not is_non_working_day:
                    working_days_count += 1
                
                # Track holiday and weekend days for summary
                if is_holiday:
                    holiday_days.append({
                        'date': current_date.strftime('%Y-%m-%d'),
                        'name': holiday_info['name'] if holiday_info else 'Holiday',
                        'type': holiday_info['type'] if holiday_info else 'unknown'
                    })
                if is_weekend:
                    weekend_days.append(current_date.strftime('%Y-%m-%d'))
                
                # Initialize daily data
                daily_hours = 0
                overtime_hours = 0
                regular_hours = 0
                all_punches = []
                punch_fetch_error = None
                
                if attendance_record:
                    # Calculate worked hours
                    worked_hours = attendance_record.workhours or 0
                    overtime_hours = attendance_record.overtime_hours or 0
                    regular_hours = max(0, worked_hours - overtime_hours)
                    daily_hours = worked_hours
                    
                    # Add to weekly totals
                    total_weekly_hours += daily_hours
                    total_regular_hours += regular_hours
                    total_overtime_hours += overtime_hours
                    
                    # Fetch punch data if strict_attendance is enabled
                    if strict_attendance and biotime_service:
                        try:
                            date_str = current_date.strftime('%Y-%m-%d')
                            biotime_records = biotime_service.fetch_all_records(date_str)
                            
                            # Filter records for this specific employee
                            emp_code = employee_id
                            if company.employee_id_prefix:
                                prefix = company.employee_id_prefix
                                if emp_code.startswith(prefix):
                                    emp_code = emp_code[len(prefix):]
                            
                            employee_punches = [
                                record for record in biotime_records 
                                if record.get('emp_code') == emp_code
                            ]
                            
                            # Sort punches by time
                            sorted_punches = sorted(employee_punches, key=lambda x: x['punch_time'])
                            
                            # Format all punch times with location and terminal details
                            for punch in sorted_punches:
                                punch_datetime = datetime.strptime(punch['punch_time'], '%Y-%m-%d %H:%M:%S')
                                all_punches.append({
                                    'time': punch_datetime.strftime('%H:%M:%S'),
                                    'location': punch.get('area_alias', 'Unknown'),
                                    'terminal': punch.get('terminal_alias', 'Unknown')
                                })
                                
                        except Exception as e:
                            punch_fetch_error = f"Error fetching punch data: {str(e)}"
                    
                    # Create daily record
                    daily_record = {
                        'date': current_date.strftime('%Y-%m-%d'),
                        'weekday': weekday,
                        'clock_in': attendance_record.check_in_time.astimezone(pytz.timezone(attendace_settings.time_zone)).strftime('%H:%M:%S') if attendance_record.check_in_time else '--:--:--',
                        'clock_out': attendance_record.check_out_time.astimezone(pytz.timezone(attendace_settings.time_zone)).strftime('%H:%M:%S') if attendance_record.check_out_time else '--:--:--',
                        'duty_duration_hours': f"{duty_duration_hours:.2f}",
                        'total_worked_hours': f"{daily_hours:.2f}",
                        'regular_hours': f"{regular_hours:.2f}",
                        'overtime_hours': f"{overtime_hours:.2f}",
                        'status': attendance_record.status,
                        'is_weekend': is_weekend,
                        'is_holiday': is_holiday,
                        'is_non_working_day': is_non_working_day,
                        'holiday_info': holiday_info,
                        'notes': attendance_record.notes or '',
                        'check_in_location': attendance_record.check_in_location or 'N/A',
                        'check_out_location': attendance_record.check_out_location or 'N/A'
                    }
                    
                    # Add punch data if strict_attendance is enabled
                    if strict_attendance:
                        daily_record.update({
                            'all_punches': all_punches,
                            'total_punches': len(all_punches),
                            'punch_fetch_error': punch_fetch_error
                        })
                        
                else:
                    # No attendance record for this date
                    daily_record = {
                        'date': current_date.strftime('%Y-%m-%d'),
                        'weekday': weekday,
                        'clock_in': '--:--:--',
                        'clock_out': '--:--:--',
                        'duty_duration_hours': f"{duty_duration_hours:.2f}",
                        'total_worked_hours': '0.00',
                        'regular_hours': '0.00',
                        'overtime_hours': '0.00',
                        'status': 'holiday' if is_holiday else ('weekend' if is_weekend else 'no_record'),
                        'is_weekend': is_weekend,
                        'is_holiday': is_holiday,
                        'is_non_working_day': is_non_working_day,
                        'holiday_info': holiday_info,
                        'notes': holiday_info['name'] if holiday_info else ('Weekend' if is_weekend else 'No attendance record'),
                        'check_in_location': 'N/A',
                        'check_out_location': 'N/A'
                    }
                    
                    # Add punch data if strict_attendance is enabled
                    if strict_attendance:
                        daily_record.update({
                            'all_punches': [],
                            'total_punches': 0,
                            'punch_fetch_error': None
                        })
                
                daily_records.append(daily_record)
                current_date += timedelta(days=1)
            
            # Calculate summary statistics
            present_days = attendance_records.filter(status='present').count()
            absent_days = attendance_records.filter(status='absent').count()
            late_days = attendance_records.filter(status='late').count()
            half_days = attendance_records.filter(status='half day').count()
            on_leave_days = attendance_records.filter(status='on leave').count()
            
            # Days with no attendance records (excluding holidays and weekends)
            no_record_days = working_days_count - attendance_records.count()
            
            # Calculate attendance percentage based on working days only
            attendance_percentage = (present_days / working_days_count * 100) if working_days_count > 0 else 0
            
            # Log the report generation
            self.create_log(
                request=request,
                action='REPORT',
                model_name='AttendanceRecord',
                changes={
                    'report_type': 'weekly_attendance',
                    'employee_id': employee_id,
                    'company_id': company_id,
                    'week_start': week_start,
                    'week_end': end_date.strftime('%Y-%m-%d'),
                    'strict_attendance': strict_attendance,
                    'total_records': len(daily_records),
                    'working_days': working_days_count,
                    'holidays': len(holiday_days),
                    'weekends': len(weekend_days)
                }
            )
            
            response_data = {
                'strict_attendance_mode': strict_attendance,
                'employee_info': {
                    'employee_id': employee.employee_id,
                    'full_name': employee.employee_full_name(),
                    'first_name': employee.employee_first_name,
                    'last_name': employee.employee_last_name,
                    'department': employee.employee_department.name if employee.employee_department else 'N/A',
                    'company': company.name if company else 'N/A'
                },
                'report_period': {
                    'week_start': start_date.strftime('%Y-%m-%d'),
                    'week_end': end_date.strftime('%Y-%m-%d'),
                    'total_days': 7,
                    'working_days': working_days_count,
                    'weekends': len(weekend_days),
                    'holidays': len(holiday_days),
                },
                'work_schedule': {
                    'duty_duration_hours': f"{duty_duration_hours:.2f}",
                    'shift_start': work_schedule.workshift.start_time.strftime('%H:%M:%S') if work_schedule and work_schedule.workshift else 'N/A',
                    'shift_end': work_schedule.workshift.end_time.strftime('%H:%M:%S') if work_schedule and work_schedule.workshift else 'N/A',
                    'is_night_shift': work_schedule.workshift.is_night_shift if work_schedule and work_schedule.workshift else False
                },
                'summary': {
                    'total_days': 7,
                    'working_days': working_days_count,
                    'weekends': len(weekend_days),
                    'holidays': len(holiday_days),
                    'present_days': present_days,
                    'absent_days': absent_days,
                    'late_days': late_days,
                    'half_days': half_days,
                    'on_leave_days': on_leave_days,
                    'no_record_days': max(0, no_record_days),
                    'attendance_percentage': f"{attendance_percentage:.1f}%"
                },
                'time_summary': {
                    'total_worked_hours': f"{total_weekly_hours:.2f}",
                    'total_regular_hours': f"{total_regular_hours:.2f}",
                    'total_overtime_hours': f"{total_overtime_hours:.2f}",
                    'average_daily_hours': f"{total_weekly_hours / working_days_count:.2f}" if working_days_count > 0 else "0.00"
                },
                'holiday_details': {
                    'total_holidays': len(holiday_days),
                    'holiday_list': holiday_days
                },
                'weekend_details': {
                    'total_weekends': len(weekend_days),
                    'weekend_dates': weekend_days
                },
                'daily_attendance': daily_records
            }
            
            return Response(response_data)
            
        except Exception as e:
            return Response({"detail": str(e)}, status=status.HTTP_400_BAD_REQUEST)
    
    @action(detail=False, methods=['GET'], url_path='employee-daily-report')
    def employee_daily_report(self, request):
        """Get daily attendance report with all punch times for an employee."""
        try:
            employee_id = request.query_params.get('employee_id')
            report_date = request.query_params.get('date')  # Format: YYYY-MM-DD
            company_id = request.query_params.get('company_id')
            
            if not all([employee_id, report_date,company_id]):
                return Response(
                    {"detail": "employee_id, company_id and date are required."},
                    status=status.HTTP_400_BAD_REQUEST
                )
            
            # Parse date
            try:
                target_date = datetime.strptime(report_date, '%Y-%m-%d').date()
            except ValueError:
                return Response(
                    {"detail": "Invalid date format. Use YYYY-MM-DD."},
                    status=status.HTTP_400_BAD_REQUEST
                )
            
            try:
                company = Company.objects.get(id=company_id)
            except Company.DoesNotExist:
                return Response(
                    {"detail": f"Company with ID {company_id} not found."},
                    status=status.HTTP_404_NOT_FOUND
                )

            
            # Get employee with related data
            try:
                employee = EmployeeBasicInformation.objects.select_related(
                    'employee_department',
                    'employee_company'
                ).get(employee_id=employee_id)
            except EmployeeBasicInformation.DoesNotExist:
                return Response(
                    {"detail": f"Employee with ID {employee_id} not found."},
                    status=status.HTTP_404_NOT_FOUND
                )

            attendance_settings = AttendanceSettings.objects.filter(company=company).first()
            strict_attendance = attendance_settings.strict_attendance
            if not company:
                return Response(
                    {"detail": "Employee has no associated company."},
                    status=status.HTTP_400_BAD_REQUEST
                )
            
            # Get attendance record for the date
            attendance_record = AttendanceRecord.objects.filter(
                employee=employee,
                date=target_date
            ).first()
            
            # Initialize BiotimeService if strict_attendance is enabled
            biotime_service = None
            all_punches = []
            punch_fetch_error = None
            
            if strict_attendance:
                try:
                    company_id = company.id
                    biotime_service = BiotimeService(company_id)
                    # Authenticate with biotime service
                    if biotime_service.authenticate():
                        date_str = target_date.strftime('%Y-%m-%d')
                        biotime_records = biotime_service.fetch_all_records(date_str)
                        
                        # Filter records for this specific employee
                        emp_code = employee_id
                        if company.employee_id_prefix:
                            prefix = company.employee_id_prefix
                            if emp_code.startswith(prefix):
                                emp_code = emp_code[len(prefix):]
                        
                        employee_punches = [
                            record for record in biotime_records 
                            if record.get('emp_code') == emp_code
                        ]
                        
                        # Sort punches by time
                        sorted_punches = sorted(employee_punches, key=lambda x: x['punch_time'])
                        
                        # Format all punch times with location and terminal details
                        for punch in sorted_punches:
                            punch_datetime = datetime.strptime(punch['punch_time'], '%Y-%m-%d %H:%M:%S')
                            all_punches.append({
                                'time': punch_datetime.strftime('%H:%M:%S'),
                                'location': punch.get('area_alias', 'Unknown'),
                                'terminal': punch.get('terminal_alias', 'Unknown')
                            })
                            
                    else:
                        punch_fetch_error = "Failed to authenticate with biotime service"
                        strict_attendance = False
                        
                except Exception as e:
                    punch_fetch_error = f"Error fetching punch data: {str(e)}"
                    strict_attendance = False
            
            # Get basic attendance info
            worked_hours = 0
            overtime_hours = 0
            regular_hours = 0
            
            if attendance_record:
                worked_hours = attendance_record.workhours or 0
                overtime_hours = attendance_record.overtime_hours or 0
                regular_hours = max(0, worked_hours - overtime_hours)
            
            # Log the report generation
            self.create_log(
                request=request,
                action='REPORT',
                model_name='AttendanceRecord',
                changes={
                    'report_type': 'daily_attendance',
                    'employee_id': employee_id,
                    'company_id': company_id,
                    'date': report_date,
                    'strict_attendance': strict_attendance,
                    'total_punches': len(all_punches)
                }
            )
            
            response_data = {
                'strict_attendance_mode': strict_attendance,
                'employee_info': {
                    'employee_id': employee.employee_id,
                    'full_name': employee.employee_full_name(),
                    'first_name': employee.employee_first_name,
                    'last_name': employee.employee_last_name,
                    'department': employee.employee_department.name if employee.employee_department else 'N/A',
                    'company': company.name if company else 'N/A'
                },
                'report_date': {
                    'date': target_date.strftime('%Y-%m-%d'),
                    'weekday': target_date.strftime('%A')
                },
                'attendance_data': {
                    'clock_in': attendance_record.check_in_time.astimezone(pytz.timezone(attendance_settings.time_zone)).strftime('%H:%M:%S') if attendance_record.check_in_time else '--:--:--',
                    'clock_out': attendance_record.check_out_time.astimezone(pytz.timezone(attendance_settings.time_zone)).strftime('%H:%M:%S') if attendance_record.check_out_time else '--:--:--',
                    'total_worked_hours': f"{worked_hours:.2f}",
                    'regular_hours': f"{regular_hours:.2f}",
                    'overtime_hours': f"{overtime_hours:.2f}",
                    'status': attendance_record.status if attendance_record else 'no_record',
                    'notes': attendance_record.notes if attendance_record else '',
                    'check_in_location': attendance_record.check_in_location if attendance_record else 'N/A',
                    'check_out_location': attendance_record.check_out_location if attendance_record else 'N/A'
                }
            }
            
            # Add punch data only if strict_attendance is enabled
            if strict_attendance:
                response_data['punch_details'] = {
                    'all_punch_times': all_punches,
                    'total_punches': len(all_punches),
                    'punch_fetch_error': punch_fetch_error
                }
            
            return Response(response_data)
            
        except Exception as e:
            return Response({"detail": str(e)}, status=status.HTTP_400_BAD_REQUEST)
        
    @action(detail=False, methods=['GET'], url_path='company-daily-excel')
    def company_daily_excel_report(self, request):
        """Generate Excel report for all employees' daily attendance in a company."""
        try:
            # Get parameters
            date_str = request.query_params.get('date')  # Format: YYYY-MM-DD
            company_id = request.query_params.get('company_id')
            location_id = request.query_params.get('location_id')  # Optional
            department_id = request.query_params.get('department_id')  # Optional
            
            # Validate required parameters
            if not all([date_str, company_id]):
                return Response(
                    {"detail": "date and company_id are required."},
                    status=status.HTTP_400_BAD_REQUEST
                )
            
            # Parse date
            try:
                target_date = datetime.strptime(date_str, '%Y-%m-%d').date()
            except ValueError:
                return Response(
                    {"detail": "Invalid date format. Use YYYY-MM-DD."},
                    status=status.HTTP_400_BAD_REQUEST
                )
            
            # Verify company exists
            try:
                company = Company.objects.get(id=company_id)
            except Company.DoesNotExist:
                return Response(
                    {"detail": f"Company with ID {company_id} not found."},
                    status=status.HTTP_404_NOT_FOUND
                )
            
            # Verify location if provided
            location = None
            if location_id:
                try:
                    location = CompanyLocation.objects.get(id=location_id, company=company)
                except CompanyLocation.DoesNotExist:
                    return Response(
                        {"detail": f"Location with ID {location_id} not found for this company."},
                        status=status.HTTP_404_NOT_FOUND
                    )
            
            # Verify department if provided
            department = None
            if department_id:
                try:
                    department = CompanyDepartment.objects.get(id=department_id, company=company)
                except CompanyDepartment.DoesNotExist:
                    return Response(
                        {"detail": f"Department with ID {department_id} not found for this company."},
                        status=status.HTTP_404_NOT_FOUND
                    )
            
            # Get attendance settings
            attendance_settings = AttendanceSettings.objects.filter(company=company).first()
            if not attendance_settings:
                return Response(
                    {"detail": "Attendance settings not found for this company."},
                    status=status.HTTP_400_BAD_REQUEST
                )
            
            strict_attendance = attendance_settings.strict_attendance
            
            # Build employee query
            employee_queryset = EmployeeBasicInformation.objects.filter(
                employee_company=company,
                employee_status='Active'
            ).select_related(
                'employee_department',
                'employee_designation',
                'employee_working_location'
            )
            
            # Apply filters
            if location:
                employee_queryset = employee_queryset.filter(employee_working_location=location)
            if department:
                employee_queryset = employee_queryset.filter(employee_department=department)

            companies,locations = PrivateUserData._get_user_company_and_location(request)
            if not location:
                employee_queryset = employee_queryset.filter(employee_working_location__in=locations)

            # Order by employee_id
            employee_queryset = employee_queryset.order_by(
                'employee_id'
            )
            
            if not employee_queryset.exists():
                return Response(
                    {"detail": "No active employees found with the specified criteria."},
                    status=status.HTTP_404_NOT_FOUND
                )
            
            # Initialize BiotimeService if strict_attendance is enabled
            biotime_service = None
            if strict_attendance:
                try:
                    biotime_service = BiotimeService(company.id)
                    # Authenticate with biotime service
                    if not biotime_service.authenticate():
                        strict_attendance = False
                        biotime_service = None
                except Exception as e:
                    strict_attendance = False
                    biotime_service = None
            
            # Check if target date is a holiday or weekend
            is_weekend = False
            company_weekend_days = list(self.get_company_non_working_days(company))
            for days in company_weekend_days:
                if target_date.weekday() == self.get_week_day_number(days):
                    is_weekend = True
                    break
            
            is_holiday = Holiday.is_date_off(company, target_date)
            
            # Get holiday details if it's a holiday
            holiday_info = None
            if is_holiday:
                from django.db.models import Q
                holiday_record = Holiday.objects.filter(
                    company=company
                ).filter(
                    Q(date=target_date, end_date__isnull=True) | 
                    Q(date__lte=target_date, end_date__gte=target_date) |
                    Q(is_recurring_monthly=True, date__day=target_date.day) |
                    Q(is_recurring_yearly=True, date__day=target_date.day, date__month=target_date.month)
                ).first()
                
                if not holiday_record:
                    day_name = target_date.strftime('%A').lower()
                    holiday_record = Holiday.objects.filter(
                        company=company,
                        is_recurring_weekly=True,
                        non_working_days__icontains=day_name
                    ).first()
                
                if holiday_record:
                    holiday_type = 'weekly' if holiday_record.is_recurring_weekly else \
                                'monthly' if holiday_record.is_recurring_monthly else \
                                'yearly' if holiday_record.is_recurring_yearly else 'one-time'
                    
                    holiday_info = {
                        'name': holiday_record.name,
                        'type': holiday_type,
                        'description': holiday_record.description or ''
                    }
            
            # Create Excel workbook
            wb = Workbook()
            ws = wb.active
            ws.title = "Daily Attendance Report"
            
            # Define styles
            header_font = Font(bold=True, color="FFFFFF")
            header_fill = PatternFill(start_color="366092", end_color="366092", fill_type="solid")
            info_font = Font(bold=True)
            center_alignment = Alignment(horizontal="center", vertical="center")
            border = Border(
                left=Side(style='thin'),
                right=Side(style='thin'),
                top=Side(style='thin'),
                bottom=Side(style='thin')
            )
            
            # Company Information Section
            row = 1
            columns_count = 12 if strict_attendance else 10
            ws.merge_cells(f'A{row}:{get_column_letter(columns_count)}{row}')
            cell = ws[f'A{row}']
            cell.value = f"DAILY ATTENDANCE REPORT - {company.name.upper()}"
            cell.font = Font(bold=True, size=16)
            cell.alignment = center_alignment
            
            row += 2
            # Report details
            report_info = [
                ['Company:', company.name, 'Date:', target_date.strftime('%Y-%m-%d (%A)')],
                ['Location:', location.name if location else 'All Locations', 'Holiday:', holiday_info['name'] if holiday_info else ('Weekend' if is_weekend else 'Working Day')],
                ['Department:', department.name if department else 'All Departments', 'Total Employees:', len(employee_queryset)]
            ]
            
            for info_row in report_info:
                for col, value in enumerate(info_row, 1):
                    cell = ws.cell(row=row, column=col, value=value)
                    if col % 2 == 1:  # Labels
                        cell.font = info_font
                row += 1
            
            # Employee Daily Attendance Table
            row += 2
            headers = [
                'SL no.','Employee ID', 'Employee Name', 'Department', 'Designation', 'Location',
                'Check In', 'Check Out', 'Work Hours', 'Regular Hours', 'Overtime', 'Remarks','Status'
            ]
            
            # Add punch details columns if strict attendance is enabled
            if strict_attendance:
                headers.extend(['Total Punches', 'All Punch Times'])
            
            for col, header in enumerate(headers, 1):
                cell = ws.cell(row=row, column=col, value=header)
                cell.font = header_font
                cell.fill = header_fill
                cell.alignment = center_alignment
                cell.border = border
            
            row += 1
            
            # Process each employee
            total_employees = 0
            present_count = 0
            absent_count = 0
            late_count = 0
            half_day_count = 0
            on_leave_count = 0
            
            for index, employee in enumerate(employee_queryset, start=1):
                total_employees += 1
                
                # Get attendance record for this employee and date
                attendance_record = AttendanceRecord.objects.filter(
                    employee=employee,
                    date=target_date
                ).first()
                
                # Initialize data
                employee_data = [
                    index,
                    employee.employee_id,
                    employee.employee_full_name(),
                    employee.employee_department.name if employee.employee_department else 'N/A',
                    employee.employee_designation.title if employee.employee_designation else 'N/A',
                    employee.employee_working_location.name if employee.employee_working_location else 'N/A'
                ]
                
                if attendance_record:
                    # Calculate totals for summary
                    attendance_status = None
                    if attendance_record.status == 'present':
                        present_count += 1
                        attendance_status = 'present'
                    elif attendance_record.status == 'exchanged leave':
                        present_count += 1
                        attendance_status = 'present'
                    elif attendance_record.status == 'absent':
                        absent_count += 1
                        attendance_status = 'absent'
                    elif attendance_record.status == 'late':
                        late_count += 1
                        attendance_status = 'late'
                    elif attendance_record.status == 'half day':
                        half_day_count += 1
                        attendance_status = 'half day'
                    elif attendance_record.status == 'on leave':
                        on_leave_count += 1
                        attendance_status = 'on leave'

                    # Add attendance data
                    employee_data.extend([
                        attendance_record.check_in_time.astimezone(pytz.timezone(attendance_settings.time_zone)).strftime('%H:%M:%S') if attendance_record.check_in_time else '--:--:--',
                        attendance_record.check_out_time.astimezone(pytz.timezone(attendance_settings.time_zone)).strftime('%H:%M:%S') if attendance_record.check_out_time else '--:--:--',
                        f"{attendance_record.workhours:.2f}" if attendance_record.workhours else "0.00",
                        f"{max(0, (attendance_record.workhours or 0) - (attendance_record.overtime_hours or 0)):.2f}",
                        f"{attendance_record.overtime_hours:.2f}" if attendance_record.overtime_hours else "0.00",
                        attendance_record.notes,
                        attendance_status.upper()
                    ])
                    
                    # Add punch data if strict_attendance is enabled
                    if strict_attendance and biotime_service:
                        try:
                            date_str = target_date.strftime('%Y-%m-%d')
                            biotime_records = biotime_service.fetch_all_records(date_str)
                            
                            # Filter records for this specific employee
                            emp_code = employee.employee_id
                            if company.employee_id_prefix:
                                prefix = company.employee_id_prefix
                                if emp_code.startswith(prefix):
                                    emp_code = emp_code[len(prefix):]
                            
                            employee_punches = [
                                record for record in biotime_records 
                                if record.get('emp_code') == emp_code
                            ]
                            
                            # Sort punches by time
                            sorted_punches = sorted(employee_punches, key=lambda x: x['punch_time'])
                            
                            # Format all punch times
                            punch_times = []
                            for punch in sorted_punches:
                                punch_datetime = datetime.strptime(punch['punch_time'], '%Y-%m-%d %H:%M:%S')
                                location_info = punch.get('area_alias', 'Unknown')
                                punch_times.append(f"{punch_datetime.strftime('%H:%M:%S')} ({location_info})")
                            
                            employee_data.extend([
                                len(punch_times),
                                ' | '.join(punch_times) if punch_times else 'No punches'
                            ])
                            
                        except Exception as e:
                            employee_data.extend([0, f'Error: {str(e)}'])
                    elif strict_attendance:
                        employee_data.extend([0, 'No punch data'])
                else:
                    # No attendance record
                    status = 'HOLIDAY' if is_holiday else ('WEEKEND' if is_weekend else 'NO RECORD')
                    employee_data.extend([
                        '--:--:--',  # Check In
                        '--:--:--',  # Check Out
                        '0.00',      # Work Hours
                        '0.00',      # Regular Hours
                        '0.00',      # Overtime
                        status       # Status
                    ])
                    
                    if strict_attendance:
                        employee_data.extend([0, 'No attendance record'])
                
                # Add employee data to sheet
                for col, value in enumerate(employee_data, 1):
                    cell = ws.cell(row=row, column=col, value=value)
                    cell.border = border
                    cell.alignment = center_alignment
                    
                    if col == 13:
                        # Color coding based on status
                        if attendance_record:
                            if attendance_record.status == 'present' or attendance_record.status == 'exchanged leave':
                                cell.fill = PatternFill(start_color="90EE90", end_color="90EE90", fill_type="solid")
                            elif attendance_record.status == 'absent':
                                cell.fill = PatternFill(start_color="FFB6C1", end_color="FFB6C1", fill_type="solid")
                            elif attendance_record.status == 'late':
                                cell.fill = PatternFill(start_color="FFF8DC", end_color="FFF8DC", fill_type="solid")
                            elif attendance_record.status == 'half day':
                                cell.fill = PatternFill(start_color="FFFFE0", end_color="FFFFE0", fill_type="solid")
                            elif attendance_record.status == 'on leave':
                                cell.fill = PatternFill(start_color="E6E6FA", end_color="E6E6FA", fill_type="solid")
                        elif is_holiday:
                            cell.fill = PatternFill(start_color="FFE4E1", end_color="FFE4E1", fill_type="solid")
                        elif is_weekend:
                            cell.fill = PatternFill(start_color="E6E6FA", end_color="E6E6FA", fill_type="solid")
                
                row += 1
            
            # Add summary row
            row += 1
            summary_data = [
                '', 'SUMMARY', f"Total: {total_employees}", f"Present: {present_count}", f"Absent: {absent_count}", 
                f"Late: {late_count}", f"Half Day: {half_day_count}", f"On Leave: {on_leave_count}", '', '', '', ''
            ]
            
            if strict_attendance:
                summary_data.extend(['', ''])
            
            for col, value in enumerate(summary_data, 1):
                if col <= len(summary_data):
                    cell = ws.cell(row=row, column=col, value=value)
                    cell.font = Font(bold=True)
                    cell.border = border
                    cell.alignment = center_alignment
                    cell.fill = PatternFill(start_color="D3D3D3", end_color="D3D3D3", fill_type="solid")
            
            # Auto-adjust column widths
            for column in ws.columns:
                max_length = 0
                column_letter = get_column_letter(column[0].column)
                for cell in column:
                    try:
                        if len(str(cell.value)) > max_length:
                            max_length = len(str(cell.value))
                    except:
                        pass
                adjusted_width = min(max_length + 2, 50)
                ws.column_dimensions[column_letter].width = adjusted_width
            
            # Create HTTP response with Excel file
            response = HttpResponse(
                content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'
            )
            
            filename_parts = [company.name.replace(' ', '_')]
            if location:
                filename_parts.append(location.name.replace(' ', '_'))
            if department:
                filename_parts.append(department.name.replace(' ', '_'))
            filename_parts.append(target_date.strftime('%Y_%m_%d'))
            
            filename = f"Daily_Attendance_{'_'.join(filename_parts)}.xlsx"
            response['Content-Disposition'] = f'attachment; filename="{filename}"'
            
            # Save workbook to response
            wb.save(response)
            
            # Log the report generation
            self.create_log(
                request=request,
                action='EXCEL_REPORT',
                model_name='AttendanceRecord',
                changes={
                    'report_type': 'company_daily_excel',
                    'company_id': company_id,
                    'location_id': location_id,
                    'department_id': department_id,
                    'date': date_str,
                    'total_employees': total_employees,
                    'strict_attendance': strict_attendance,
                    'file_name': filename
                }
            )
            
            return response
            
        except Exception as e:
            return Response({"detail": str(e)}, status=status.HTTP_400_BAD_REQUEST)
        
    @action(detail=False, methods=['GET'], url_path='employee-monthly-excel')
    def employee_monthly_excel_report(self, request):
        """Generate Excel report for a single employee's monthly attendance."""
        try:
            
            # Get parameters
            employee_id = request.query_params.get('employee_id')
            date_str = request.query_params.get('date')  # Format: YYYY-MM-DD
            company_id = request.query_params.get('company_id')
            
            # Validate required parameters
            if not all([employee_id, date_str, company_id]):
                return Response(
                    {"detail": "employee_id, date, and company_id are required."},
                    status=status.HTTP_400_BAD_REQUEST
                )
            
            # Parse date to get month and year
            try:
                target_date = datetime.strptime(date_str, '%Y-%m-%d').date()
                year = target_date.year
                month_num = target_date.month
                month = f"{year}-{month_num:02d}"
            except ValueError:
                return Response(
                    {"detail": "Invalid date format. Use YYYY-MM-DD."},
                    status=status.HTTP_400_BAD_REQUEST
                )
            
            # Verify company exists
            try:
                company = Company.objects.get(id=company_id)
            except Company.DoesNotExist:
                return Response(
                    {"detail": f"Company with ID {company_id} not found."},
                    status=status.HTTP_404_NOT_FOUND
                )
            
            # Get employee with related data and validate they belong to the company
            try:
                employee = EmployeeBasicInformation.objects.select_related(
                    'employee_department',
                    'employee_company'
                ).get(employee_id=employee_id, employee_company=company)
            except EmployeeBasicInformation.DoesNotExist:
                return Response(
                    {"detail": f"Employee with ID {employee_id} not found in company {company.name}."},
                    status=status.HTTP_404_NOT_FOUND
                )
            
            # Get attendance settings
            attendance_settings = AttendanceSettings.objects.filter(company=company).first()
            if not attendance_settings:
                return Response(
                    {"detail": "Attendance settings not found for this company."},
                    status=status.HTTP_400_BAD_REQUEST
                )
            
            # Get attendance records for the month (reuse logic from monthly report)
            start_date = date(year, month_num, 1)
            if month_num == 12:
                end_date = date(year + 1, 1, 1) - timedelta(days=1)
            else:
                end_date = date(year, month_num + 1, 1) - timedelta(days=1)
            
            attendance_records = AttendanceRecord.objects.filter(
                employee=employee,
                date__range=[start_date, end_date]
            ).order_by('date')
            
            # Get employee's work schedule
            work_schedule = EmployeeWorkSchedule.objects.filter(
                employee=employee,
                is_current=True,
                effective_from__lte=end_date,
                effective_to__gte=start_date
            ).first()
            
            # Calculate duty duration from work schedule
            duty_duration_hours = 0
            if work_schedule and work_schedule.workshift:
                shift = work_schedule.workshift
                shift_start = datetime.combine(date.today(), shift.start_time)
                shift_end = datetime.combine(date.today(), shift.end_time)
                
                if shift.is_night_shift and shift.end_time <= shift.start_time:
                    shift_end = shift_end + timedelta(days=1)
                
                duty_duration_seconds = (shift_end - shift_start).total_seconds()
                duty_duration_hours = duty_duration_seconds / 3600
            
            # Process attendance data (similar to monthly report logic)
            detailed_records = []
            total_worked_hours = 0
            total_regular_hours = 0
            total_overtime_hours = 0
            holiday_days = []
            weekend_days = []
            working_days_count = 0
            
            current_date = start_date
            while current_date <= end_date:
                attendance_record = attendance_records.filter(date=current_date).first()
                weekday = current_date.strftime('%A')
                
                # Check weekend and holidays
                is_weekend = False
                company_weekend_days = list(self.get_company_non_working_days(company))
                for days in company_weekend_days:
                    if current_date.weekday() == self.get_week_day_number(days):
                        is_weekend = True
                        break
                
                is_holiday = Holiday.is_date_off(company, current_date)
                is_non_working_day = is_weekend or is_holiday
                
                if not is_non_working_day:
                    working_days_count += 1
                
                # Track holidays and weekends
                if is_holiday:
                    holiday_days.append(current_date.strftime('%Y-%m-%d'))
                if is_weekend:
                    weekend_days.append(current_date.strftime('%Y-%m-%d'))
                
                # Process attendance record
                if attendance_record:
                    worked_hours = attendance_record.workhours or 0
                    overtime_hours = attendance_record.overtime_hours or 0
                    regular_hours = max(0, worked_hours - overtime_hours)
                    
                    total_worked_hours += worked_hours
                    total_regular_hours += regular_hours
                    total_overtime_hours += overtime_hours

                    attendance_status = None
                    if attendance_record.status == 'present':
                        attendance_status = 'present'
                    elif attendance_record.status == 'exchanged leave':
                        attendance_status = 'present'
                    elif attendance_record.status == 'absent':
                        attendance_status = 'absent'
                    elif attendance_record.status == 'late':
                        attendance_status = 'late'
                    elif attendance_record.status == 'half day':
                        attendance_status = 'half day'
                    elif attendance_record.status == 'on leave':
                        attendance_status = 'on leave'

                    record_data = {
                        'date': current_date.strftime('%Y-%m-%d'),
                        'weekday': weekday,
                        'clock_in': attendance_record.check_in_time.astimezone(pytz.timezone(attendance_settings.time_zone)).strftime('%H:%M:%S') if attendance_record.check_in_time else '--:--:--',
                        'clock_out': attendance_record.check_out_time.astimezone(pytz.timezone(attendance_settings.time_zone)).strftime('%H:%M:%S') if attendance_record.check_out_time else '--:--:--',
                        'total_worked_hours': f"{worked_hours:.2f}",
                        'regular_hours': f"{regular_hours:.2f}",
                        'overtime_hours': f"{overtime_hours:.2f}",
                        'status': attendance_status,
                        'is_weekend': is_weekend,
                        'is_holiday': is_holiday,
                        'notes': attendance_record.notes or '',
                        'check_in_location': attendance_record.check_in_location or 'N/A',
                        'check_out_location': attendance_record.check_out_location or 'N/A'
                    }
                else:
                    record_data = {
                        'date': current_date.strftime('%Y-%m-%d'),
                        'weekday': weekday,
                        'clock_in': '--:--:--',
                        'clock_out': '--:--:--',
                        'total_worked_hours': '0.00',
                        'regular_hours': '0.00',
                        'overtime_hours': '0.00',
                        'status': 'holiday' if is_holiday else ('weekend' if is_weekend else 'no_record'),
                        'is_weekend': is_weekend,
                        'is_holiday': is_holiday,
                        'notes': 'Holiday' if is_holiday else ('Weekend' if is_weekend else 'No attendance record'),
                        'check_in_location': 'N/A',
                        'check_out_location': 'N/A'
                    }
                
                detailed_records.append(record_data)
                current_date += timedelta(days=1)
            
            # Calculate summary statistics
            present_days = attendance_records.filter(Q(status='present')|Q(status='exchanged leave')).count()
            absent_days = attendance_records.filter(status='absent').count()
            late_days = attendance_records.filter(status='late').count()
            half_days = attendance_records.filter(status='half day').count()
            on_leave_days = attendance_records.filter(status='on leave').count()
            attendance_percentage = (present_days / working_days_count * 100) if working_days_count > 0 else 0
            
            # Create Excel workbook
            wb = Workbook()
            ws = wb.active
            ws.title = f"Attendance Report - {employee.employee_first_name}"
            
            # Define styles
            header_font = Font(bold=True, color="FFFFFF")
            header_fill = PatternFill(start_color="366092", end_color="366092", fill_type="solid")
            info_font = Font(bold=True)
            center_alignment = Alignment(horizontal="center", vertical="center")
            border = Border(
                left=Side(style='thin'),
                right=Side(style='thin'),
                top=Side(style='thin'),
                bottom=Side(style='thin')
            )
            
            # Employee Information Section
            row = 1
            ws.merge_cells(f'A{row}:K{row}')
            cell = ws[f'A{row}']
            cell.value = f"MONTHLY ATTENDANCE REPORT - {company.name.upper()}"
            cell.font = Font(bold=True, size=16)
            cell.alignment = center_alignment
            
            row += 2
            # Employee details
            employee_info = [
                ['Employee ID:', employee.employee_id, 'Department:', employee.employee_department.name if employee.employee_department else 'N/A'],
                ['Employee Name:', employee.employee_full_name(), 'Month:', f"{start_date.strftime('%B %Y')}"],
                ['Designation:', employee.employee_designation.title if employee.employee_designation else 'N/A', 'Report Period:', f"{start_date.strftime('%Y-%m-%d')} to {end_date.strftime('%Y-%m-%d')}"]
            ]
            
            for info_row in employee_info:
                for col, value in enumerate(info_row, 1):
                    cell = ws.cell(row=row, column=col, value=value)
                    if col % 2 == 1:  # Labels
                        cell.font = info_font
                row += 1
            
            # Summary Section
            row += 1
            ws.merge_cells(f'A{row}:K{row}')
            cell = ws[f'A{row}']
            cell.value = "MONTHLY SUMMARY"
            cell.font = Font(bold=True, size=14)
            cell.alignment = center_alignment
            
            row += 1
            summary_data = [
                ['Total Days:', (end_date - start_date).days + 1, 'Working Days:', working_days_count],
                ['Present Days:', present_days, 'Absent Days:', absent_days],
                ['Late Days:', late_days, 'Half Days:', half_days],
                ['Leave Days:', on_leave_days, 'Attendance %:', f"{attendance_percentage:.1f}%"],
                ['Total Hours:', f"{total_worked_hours:.2f}", 'Overtime Hours:', f"{total_overtime_hours:.2f}"]
            ]
            
            for summary_row in summary_data:
                for col, value in enumerate(summary_row, 1):
                    cell = ws.cell(row=row, column=col, value=value)
                    if col % 2 == 1:  # Labels
                        cell.font = info_font
                row += 1
            
            # Daily Attendance Table
            row += 2
            headers = ['SL no.','Date', 'Day', 'Check In', 'Check Out', 'Work Hours', 'Regular Hours', 'Overtime', 'Status', 'In Location', 'Out Location', 'Notes']
            
            for col, header in enumerate(headers, 1):
                cell = ws.cell(row=row, column=col, value=header)
                cell.font = header_font
                cell.fill = header_fill
                cell.alignment = center_alignment
                cell.border = border
            
            row += 1
            
            # Add daily records
            for index, record in enumerate(detailed_records, start=1):
                data = [
                    index,
                    record['date'],
                    record['weekday'],
                    record['clock_in'],
                    record['clock_out'],
                    record['total_worked_hours'],
                    record['regular_hours'],
                    record['overtime_hours'],
                    record['status'].upper(),
                    record['check_in_location'],
                    record['check_out_location'],
                    record['notes']
                ]
                
                for col, value in enumerate(data, 1):
                    cell = ws.cell(row=row, column=col, value=value)
                    cell.border = border
                    cell.alignment = center_alignment
                    
                    # Color coding for status
                    if record['is_weekend']:
                        cell.fill = PatternFill(start_color="E6E6FA", end_color="E6E6FA", fill_type="solid")
                    elif record['is_holiday']:
                        cell.fill = PatternFill(start_color="FFE4E1", end_color="FFE4E1", fill_type="solid")
                    elif record['status'] == 'absent':
                        cell.fill = PatternFill(start_color="FFB6C1", end_color="FFB6C1", fill_type="solid")
                    elif record['status'] == 'late':
                        cell.fill = PatternFill(start_color="FFF8DC", end_color="FFF8DC", fill_type="solid")
                
                row += 1
            
            # Auto-adjust column widths
            for column in ws.columns:
                max_length = 0
                column_letter = get_column_letter(column[0].column)
                for cell in column:
                    try:
                        if len(str(cell.value)) > max_length:
                            max_length = len(str(cell.value))
                    except:
                        pass
                adjusted_width = min(max_length + 2, 50)
                ws.column_dimensions[column_letter].width = adjusted_width
            
            # Create HTTP response with Excel file
            response = HttpResponse(
                content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'
            )
            response['Content-Disposition'] = f'attachment; filename="{employee.employee_id}_{start_date.strftime("%Y_%m")}_Attendance_Report.xlsx"'
            
            # Save workbook to response
            wb.save(response)
            
            # Log the report generation
            self.create_log(
                request=request,
                action='EXCEL_REPORT',
                model_name='AttendanceRecord',
                changes={
                    'report_type': 'employee_monthly_excel',
                    'employee_id': employee_id,
                    'company_id': company_id,
                    'month': month,
                    'file_name': f"Attendance_Report_{employee.employee_id}_{start_date.strftime('%Y_%m')}.xlsx"
                }
            )
            
            return response
            
        except Exception as e:
            return Response({"detail": str(e)}, status=status.HTTP_400_BAD_REQUEST)
    
    @action(detail=False, methods=['GET'], url_path='company-monthly-excel')
    def company_monthly_excel_report(self, request):
        """Generate Excel report for all employees' monthly attendance in a company."""
        try:
            # Get parameters
            date_str = request.query_params.get('date')  # Format: YYYY-MM-DD
            company_id = request.query_params.get('company_id')
            location_id = request.query_params.get('location_id')  # Optional
            department_id = request.query_params.get('department_id')  # Optional
            
            # Validate required parameters
            if not all([date_str, company_id]):
                return Response(
                    {"detail": "date and company_id are required."},
                    status=status.HTTP_400_BAD_REQUEST
                )
            
            # Parse date to get month and year
            try:
                target_date = datetime.strptime(date_str, '%Y-%m-%d').date()
                year = target_date.year
                month_num = target_date.month
                month = f"{year}-{month_num:02d}"
            except ValueError:
                return Response(
                    {"detail": "Invalid date format. Use YYYY-MM-DD."},
                    status=status.HTTP_400_BAD_REQUEST
                )
            
            # Verify company exists
            try:
                company = Company.objects.get(id=company_id)
            except Company.DoesNotExist:
                return Response(
                    {"detail": f"Company with ID {company_id} not found."},
                    status=status.HTTP_404_NOT_FOUND
                )
            
            # Verify location if provided
            location = None
            if location_id:
                try:
                    location = CompanyLocation.objects.get(id=location_id, company=company)
                except CompanyLocation.DoesNotExist:
                    return Response(
                        {"detail": f"Location with ID {location_id} not found for this company."},
                        status=status.HTTP_404_NOT_FOUND
                    )
            
            # Verify department if provided
            department = None
            if department_id:
                try:
                    department = CompanyDepartment.objects.get(id=department_id, company=company)
                except CompanyDepartment.DoesNotExist:
                    return Response(
                        {"detail": f"Department with ID {department_id} not found for this company."},
                        status=status.HTTP_404_NOT_FOUND
                    )
            
            # Get attendance settings
            attendance_settings = AttendanceSettings.objects.filter(company=company).first()
            if not attendance_settings:
                return Response(
                    {"detail": "Attendance settings not found for this company."},
                    status=status.HTTP_400_BAD_REQUEST
                )
            
            # Build employee query
            employee_queryset = EmployeeBasicInformation.objects.filter(
                employee_company=company,
                employee_status='Active'
            ).select_related(
                'employee_department',
                'employee_designation',
                'employee_working_location'
            )
            
            # Apply filters
            if location:
                employee_queryset = employee_queryset.filter(employee_working_location=location)
            if department:
                employee_queryset = employee_queryset.filter(employee_department=department)

            companies,locations = PrivateUserData._get_user_company_and_location(request)
            if not location:
                employee_queryset = employee_queryset.filter(employee_working_location__in=locations)
            
            # Order by department and employee name
            employee_queryset = employee_queryset.order_by(
                'employee_id',
            )
            
            if not employee_queryset.exists():
                return Response(
                    {"detail": "No active employees found with the specified criteria."},
                    status=status.HTTP_404_NOT_FOUND
                )
            
            # Date range for the month
            start_date = date(year, month_num, 1)
            if month_num == 12:
                end_date = date(year + 1, 1, 1) - timedelta(days=1)
            else:
                end_date = date(year, month_num + 1, 1) - timedelta(days=1)
            
            # Create Excel workbook
            wb = Workbook()
            ws = wb.active
            ws.title = "Company Attendance Summary"
            
            # Define styles
            header_font = Font(bold=True, color="FFFFFF")
            header_fill = PatternFill(start_color="366092", end_color="366092", fill_type="solid")
            info_font = Font(bold=True)
            center_alignment = Alignment(horizontal="center", vertical="center")
            border = Border(
                left=Side(style='thin'),
                right=Side(style='thin'),
                top=Side(style='thin'),
                bottom=Side(style='thin')
            )
            
            # Company Information Section
            row = 1
            ws.merge_cells(f'A{row}:P{row}')
            cell = ws[f'A{row}']
            cell.value = f"COMPANY MONTHLY ATTENDANCE REPORT - {company.name.upper()}"
            cell.font = Font(bold=True, size=16)
            cell.alignment = center_alignment
            
            row += 2
            # Report details
            report_info = [
                ['Company:', company.name, 'Month:', f"{start_date.strftime('%B %Y')}"],
                ['Location:', location.name if location else 'All Locations', 'Period:', f"{start_date.strftime('%Y-%m-%d')} to {end_date.strftime('%Y-%m-%d')}"],
                ['Department:', department.name if department else 'All Departments', 'Total Employees:', len(employee_queryset)]
            ]
            
            for info_row in report_info:
                for col, value in enumerate(info_row, 1):
                    cell = ws.cell(row=row, column=col, value=value)
                    if col % 2 == 1:  # Labels
                        cell.font = info_font
                row += 1
            
            # Employee Summary Table
            row += 2
            headers = [
                'SL no.','Employee ID', 'Employee Name', 'Department', 'Designation', 'Location',
                'Working Days', 'Present', 'Absent', 'Late', 'Half Day', 'On Leave',
                'Total Hours', 'Regular Hours', 'Overtime', 'Attendance %', 'Status'
            ]
            
            for col, header in enumerate(headers, 1):
                cell = ws.cell(row=row, column=col, value=header)
                cell.font = header_font
                cell.fill = header_fill
                cell.alignment = center_alignment
                cell.border = border
            
            row += 1
            
            # Process each employee
            total_employees = 0
            company_totals = {
                'working_days': 0,
                'present': 0,
                'absent': 0,
                'late': 0,
                'half_day': 0,
                'on_leave': 0,
                'total_hours': 0,
                'regular_hours': 0,
                'overtime_hours': 0
            }
            
            for index, employee in enumerate(employee_queryset, start=1):
                total_employees += 1
                
                # Get attendance records for this employee
                attendance_records = AttendanceRecord.objects.filter(
                    employee=employee,
                    date__range=[start_date, end_date]
                ).order_by('date')
                
                # Calculate working days and statistics
                working_days_count = 0
                total_worked_hours = 0
                total_regular_hours = 0
                total_overtime_hours = 0
                
                current_date = start_date
                while current_date <= end_date:
                    # Check if it's a working day
                    is_weekend = False
                    company_weekend_days = list(self.get_company_non_working_days(company))
                    for days in company_weekend_days:
                        if current_date.weekday() == self.get_week_day_number(days):
                            is_weekend = True
                            break
                    
                    is_holiday = Holiday.is_date_off(company, current_date)
                    if not (is_weekend or is_holiday):
                        working_days_count += 1
                    
                    current_date += timedelta(days=1)
                
                # Calculate attendance statistics
                present_days = attendance_records.filter(Q(status='present')|Q(status='exchanged leave')).count()
                absent_days = attendance_records.filter(status='absent').count()
                late_days = attendance_records.filter(status='late').count()
                half_days = attendance_records.filter(status='half day').count()
                on_leave_days = attendance_records.filter(status='on leave').count()
                
                # Calculate total hours
                for record in attendance_records:
                    if record.workhours:
                        total_worked_hours += record.workhours
                    if record.overtime_hours:
                        total_overtime_hours += record.overtime_hours
                
                total_regular_hours = total_worked_hours - total_overtime_hours
                attendance_percentage = (present_days / working_days_count * 100) if working_days_count > 0 else 0
                
                # Determine overall status
                if attendance_percentage >= 95:
                    status = "Excellent"
                elif attendance_percentage >= 85:
                    status = "Good"
                elif attendance_percentage >= 75:
                    status = "Average"
                else:
                    status = "Poor"
                
                # Add to company totals
                company_totals['working_days'] += working_days_count
                company_totals['present'] += present_days
                company_totals['absent'] += absent_days
                company_totals['late'] += late_days
                company_totals['half_day'] += half_days
                company_totals['on_leave'] += on_leave_days
                company_totals['total_hours'] += total_worked_hours
                company_totals['regular_hours'] += total_regular_hours
                company_totals['overtime_hours'] += total_overtime_hours
                
                # Add employee data to sheet
                employee_data = [
                    index,
                    employee.employee_id,
                    employee.employee_full_name(),
                    employee.employee_department.name if employee.employee_department else 'N/A',
                    employee.employee_designation.title if employee.employee_designation else 'N/A',
                    employee.employee_working_location.name if employee.employee_working_location else 'N/A',
                    working_days_count,
                    present_days,
                    absent_days,
                    late_days,
                    half_days,
                    on_leave_days,
                    f"{total_worked_hours:.2f}",
                    f"{total_regular_hours:.2f}",
                    f"{total_overtime_hours:.2f}",
                    f"{attendance_percentage:.1f}%",
                    status
                ]
                
                for col, value in enumerate(employee_data, 1):
                    cell = ws.cell(row=row, column=col, value=value)
                    cell.border = border
                    cell.alignment = center_alignment
                    
                    # Color coding based on attendance percentage
                    if col == 17:  # Attendance percentage column
                        if attendance_percentage >= 95:
                            cell.fill = PatternFill(start_color="90EE90", end_color="90EE90", fill_type="solid")
                        elif attendance_percentage >= 85:
                            cell.fill = PatternFill(start_color="FFFFE0", end_color="FFFFE0", fill_type="solid")
                        elif attendance_percentage >= 75:
                            cell.fill = PatternFill(start_color="FFA500", end_color="FFA500", fill_type="solid")
                        else:
                            cell.fill = PatternFill(start_color="FFB6C1", end_color="FFB6C1", fill_type="solid")
                
                row += 1
            
            # Add company totals row
            row += 1
            total_data = [
                '', 'COMPANY TOTAL', f"{total_employees} Employees", '', '', '',
                company_totals['working_days'],
                company_totals['present'],
                company_totals['absent'],
                company_totals['late'],
                company_totals['half_day'],
                company_totals['on_leave'],
                f"{company_totals['total_hours']:.2f}",
                f"{company_totals['regular_hours']:.2f}",
                f"{company_totals['overtime_hours']:.2f}",
                f"{(company_totals['present'] / company_totals['working_days'] * 100) if company_totals['working_days'] > 0 else 0:.1f}%",
                ''
            ]
            
            for col, value in enumerate(total_data, 1):
                cell = ws.cell(row=row, column=col, value=value)
                cell.font = Font(bold=True)
                cell.border = border
                cell.alignment = center_alignment
                cell.fill = PatternFill(start_color="D3D3D3", end_color="D3D3D3", fill_type="solid")
            
            # Auto-adjust column widths
            for column in ws.columns:
                max_length = 0
                column_letter = get_column_letter(column[0].column)
                for cell in column:
                    try:
                        if len(str(cell.value)) > max_length:
                            max_length = len(str(cell.value))
                    except:
                        pass
                adjusted_width = min(max_length + 2, 50)
                ws.column_dimensions[column_letter].width = adjusted_width
            
            # Create HTTP response with Excel file
            response = HttpResponse(
                content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'
            )
            
            filename_parts = [company.name.replace(' ', '_')]
            if location:
                filename_parts.append(location.name.replace(' ', '_'))
            if department:
                filename_parts.append(department.name.replace(' ', '_'))
            filename_parts.append(start_date.strftime('%Y_%m'))
            
            filename = f"{'_'.join(filename_parts)}.xlsx"
            response['Content-Disposition'] = f'attachment; filename="{filename}"'
            
            # Save workbook to response
            wb.save(response)
            
            # Log the report generation
            self.create_log(
                request=request,
                action='EXCEL_REPORT',
                model_name='AttendanceRecord',
                changes={
                    'report_type': 'company_monthly_excel',
                    'company_id': company_id,
                    'location_id': location_id,
                    'department_id': department_id,
                    'month': month,
                    'total_employees': total_employees,
                    'file_name': filename
                }
            )
            
            return response
            
        except Exception as e:
            return Response({"detail": str(e)}, status=status.HTTP_400_BAD_REQUEST)
        
    @action(detail=False, methods=['GET'], url_path='company-custom-range-report')
    def company_custom_range_report(self, request):
        """Get custom date range attendance report for all employees in a company."""
        try:
            # Get query parameters
            start_date_str = request.query_params.get('start_date')  # Format: YYYY-MM-DD
            end_date_str = request.query_params.get('end_date')      # Format: YYYY-MM-DD
            company_id = request.query_params.get('company_id')
            location_id = request.query_params.get('location_id')    # Optional
            department_id = request.query_params.get('department_id') # Optional
            
            # Validate required parameters
            if not all([start_date_str, end_date_str, company_id]):
                return Response(
                    {"detail": "start_date, end_date, and company_id are required."},
                    status=status.HTTP_400_BAD_REQUEST
                )
            
            # Parse dates
            try:
                start_date = datetime.strptime(start_date_str, '%Y-%m-%d').date()
                end_date = datetime.strptime(end_date_str, '%Y-%m-%d').date()
            except ValueError:
                return Response(
                    {"detail": "Invalid date format. Use YYYY-MM-DD."},
                    status=status.HTTP_400_BAD_REQUEST
                )
            
            # Validate date range
            if start_date > end_date:
                return Response(
                    {"detail": "start_date must be before or equal to end_date."},
                    status=status.HTTP_400_BAD_REQUEST
                )
            
            # Limit date range to prevent excessive processing
            date_diff = (end_date - start_date).days
            if date_diff > 365:
                return Response(
                    {"detail": "Date range cannot exceed 365 days."},
                    status=status.HTTP_400_BAD_REQUEST
                )
            
            # Verify company exists
            try:
                company = Company.objects.get(id=company_id)
            except Company.DoesNotExist:
                return Response(
                    {"detail": f"Company with ID {company_id} not found."},
                    status=status.HTTP_404_NOT_FOUND
                )
            
            # Verify location if provided
            location = None
            if location_id:
                try:
                    location = CompanyLocation.objects.get(id=location_id, company=company)
                except CompanyLocation.DoesNotExist:
                    return Response(
                        {"detail": f"Location with ID {location_id} not found for this company."},
                        status=status.HTTP_404_NOT_FOUND
                    )
            
            # Verify department if provided
            department = None
            if department_id:
                try:
                    department = CompanyDepartment.objects.get(id=department_id, company=company)
                except CompanyDepartment.DoesNotExist:
                    return Response(
                        {"detail": f"Department with ID {department_id} not found for this company."},
                        status=status.HTTP_404_NOT_FOUND
                    )
            
            # Get attendance settings
            attendance_settings = AttendanceSettings.objects.filter(company=company).first()
            if not attendance_settings:
                return Response(
                    {"detail": "Attendance settings not found for this company."},
                    status=status.HTTP_400_BAD_REQUEST
                )
            
            strict_attendance = attendance_settings.strict_attendance
            
            # Build employee query
            employee_queryset = EmployeeBasicInformation.objects.filter(
                employee_company=company,
                employee_status='Active'
            ).select_related(
                'employee_department',
                'employee_designation',
                'employee_working_location'
            )
            
            # Apply filters
            if location:
                employee_queryset = employee_queryset.filter(employee_working_location=location)
            if department:
                employee_queryset = employee_queryset.filter(employee_department=department)

            companies, locations = PrivateUserData._get_user_company_and_location(request)
            if not location:
                employee_queryset = employee_queryset.filter(employee_working_location__in=locations)
            
            # Order by employee_id
            employee_queryset = employee_queryset.order_by('employee_id')
            
            if not employee_queryset.exists():
                return Response(
                    {"detail": "No active employees found with the specified criteria."},
                    status=status.HTTP_404_NOT_FOUND
                )
            
            # Initialize BiotimeService if strict_attendance is enabled
            biotime_service = None
            if strict_attendance:
                try:
                    biotime_service = BiotimeService(company.id)
                    if not biotime_service.authenticate():
                        strict_attendance = False
                        biotime_service = None
                except Exception as e:
                    strict_attendance = False
                    biotime_service = None
            
            # Calculate working days, holidays, and weekends for the period
            working_days_list = []
            holiday_days_list = []
            weekend_days_list = []
            
            current_date = start_date
            while current_date <= end_date:
                # Check if it's a weekend
                is_weekend = False
                company_weekend_days = list(self.get_company_non_working_days(company))
                for days in company_weekend_days:
                    if current_date.weekday() == self.get_week_day_number(days):
                        is_weekend = True
                        break
                
                # Check if it's a holiday
                is_holiday = Holiday.is_date_off(company, current_date)
                
                if is_weekend:
                    weekend_days_list.append(current_date.strftime('%Y-%m-%d'))
                elif is_holiday:
                    holiday_days_list.append(current_date.strftime('%Y-%m-%d'))
                else:
                    working_days_list.append(current_date.strftime('%Y-%m-%d'))
                
                current_date += timedelta(days=1)
            
            total_days = (end_date - start_date).days + 1
            working_days_count = len(working_days_list)
            
            # Process each employee
            employees_summary = []
            company_totals = {
                'total_employees': 0,
                'total_present': 0,
                'total_absent': 0,
                'total_late': 0,
                'total_half_day': 0,
                'total_on_leave': 0,
                'total_worked_hours': 0,
                'total_regular_hours': 0,
                'total_overtime_hours': 0
            }
            
            for employee in employee_queryset:
                company_totals['total_employees'] += 1
                
                # Get attendance records for this employee in the date range
                attendance_records = AttendanceRecord.objects.filter(
                    employee=employee,
                    date__range=[start_date, end_date]
                ).order_by('date')
                
                # Get employee's work schedule for duty duration calculation
                work_schedule = EmployeeWorkSchedule.objects.filter(
                    employee=employee,
                    is_current=True,
                    effective_from__lte=end_date,
                    effective_to__gte=start_date
                ).first()
                
                # Calculate duty duration from work schedule
                duty_duration_hours = 0
                if work_schedule and work_schedule.workshift:
                    shift = work_schedule.workshift
                    shift_start = datetime.combine(date.today(), shift.start_time)
                    shift_end = datetime.combine(date.today(), shift.end_time)
                    
                    if shift.is_night_shift and shift.end_time <= shift.start_time:
                        shift_end = shift_end + timedelta(days=1)
                    
                    duty_duration_seconds = (shift_end - shift_start).total_seconds()
                    duty_duration_hours = duty_duration_seconds / 3600
                
                # Create detailed daily attendance records for each day
                daily_attendance_records = []
                total_worked_hours = 0
                total_regular_hours = 0
                total_overtime_hours = 0
                
                current_date = start_date
                while current_date <= end_date:
                    # Find attendance record for this date
                    attendance_record = attendance_records.filter(date=current_date).first()
                    
                    # Get weekday name
                    weekday = current_date.strftime('%A')
                    
                    # Check if it's a weekend
                    is_weekend = False
                    company_weekend_days = list(self.get_company_non_working_days(company))
                    for days in company_weekend_days:
                        if current_date.weekday() == self.get_week_day_number(days):
                            is_weekend = True
                            break
                    
                    # Check if it's a company holiday
                    is_holiday = Holiday.is_date_off(company, current_date)
                    
                    # Get holiday details if it's a holiday
                    holiday_info = None
                    if is_holiday:
                        from django.db.models import Q
                        holiday_record = Holiday.objects.filter(
                            company=company
                        ).filter(
                            Q(date=current_date, end_date__isnull=True) | 
                            Q(date__lte=current_date, end_date__gte=current_date) |
                            Q(is_recurring_monthly=True, date__day=current_date.day) |
                            Q(is_recurring_yearly=True, date__day=current_date.day, date__month=current_date.month)
                        ).first()
                        
                        if not holiday_record:
                            day_name = current_date.strftime('%A').lower()
                            holiday_record = Holiday.objects.filter(
                                company=company,
                                is_recurring_weekly=True,
                                non_working_days__icontains=day_name
                            ).first()
                        
                        if holiday_record:
                            holiday_type = 'weekly' if holiday_record.is_recurring_weekly else \
                                        'monthly' if holiday_record.is_recurring_monthly else \
                                        'yearly' if holiday_record.is_recurring_yearly else 'one-time'
                            
                            holiday_info = {
                                'name': holiday_record.name,
                                'type': holiday_type,
                                'description': holiday_record.description or ''
                            }
                    
                    # Initialize daily data
                    daily_hours = 0
                    overtime_hours = 0
                    regular_hours = 0
                    all_punches = []
                    punch_fetch_error = None
                    
                    if attendance_record:
                        # Calculate worked hours
                        worked_hours = attendance_record.workhours or 0
                        overtime_hours = attendance_record.overtime_hours or 0
                        regular_hours = max(0, worked_hours - overtime_hours)
                        daily_hours = worked_hours
                        
                        # Add to totals
                        total_worked_hours += daily_hours
                        total_regular_hours += regular_hours
                        total_overtime_hours += overtime_hours
                        
                        # Fetch punch data if strict_attendance is enabled
                        if strict_attendance and biotime_service:
                            try:
                                date_str = current_date.strftime('%Y-%m-%d')
                                biotime_records = biotime_service.fetch_all_records(date_str)
                                
                                # Filter records for this specific employee
                                emp_code = employee.employee_id
                                if company.employee_id_prefix:
                                    prefix = company.employee_id_prefix
                                    if emp_code.startswith(prefix):
                                        emp_code = emp_code[len(prefix):]
                                
                                employee_punches = [
                                    record for record in biotime_records 
                                    if record.get('emp_code') == emp_code
                                ]
                                
                                # Sort punches by time
                                sorted_punches = sorted(employee_punches, key=lambda x: x['punch_time'])
                                
                                # Format all punch times with location and terminal details
                                for punch in sorted_punches:
                                    punch_datetime = datetime.strptime(punch['punch_time'], '%Y-%m-%d %H:%M:%S')
                                    all_punches.append({
                                        'time': punch_datetime.strftime('%H:%M:%S'),
                                        'location': punch.get('area_alias', 'Unknown'),
                                        'terminal': punch.get('terminal_alias', 'Unknown')
                                    })
                                    
                            except Exception as e:
                                punch_fetch_error = f"Error fetching punch data: {str(e)}"
                        
                        # Create daily record
                        daily_record = {
                            'date': current_date.strftime('%Y-%m-%d'),
                            'weekday': weekday,
                            'clock_in': attendance_record.check_in_time.astimezone(pytz.timezone(attendance_settings.time_zone)).strftime('%H:%M:%S') if attendance_record.check_in_time else '--:--:--',
                            'clock_out': attendance_record.check_out_time.astimezone(pytz.timezone(attendance_settings.time_zone)).strftime('%H:%M:%S') if attendance_record.check_out_time else '--:--:--',
                            'duty_duration_hours': f"{duty_duration_hours:.2f}",
                            'total_worked_hours': f"{daily_hours:.2f}",
                            'regular_hours': f"{regular_hours:.2f}",
                            'overtime_hours': f"{overtime_hours:.2f}",
                            'status': attendance_record.status,
                            'is_weekend': is_weekend,
                            'is_holiday': is_holiday,
                            'is_non_working_day': is_weekend or is_holiday,
                            'holiday_info': holiday_info,
                            'notes': attendance_record.notes or '',
                            'check_in_location': attendance_record.check_in_location or 'N/A',
                            'check_out_location': attendance_record.check_out_location or 'N/A',
                            'check_in_method': attendance_record.check_in_method or 'N/A',
                            'check_out_method': attendance_record.check_out_method or 'N/A'
                        }
                        
                        # Add punch data if strict_attendance is enabled
                        if strict_attendance:
                            daily_record.update({
                                'all_punches': all_punches,
                                'total_punches': len(all_punches),
                                'punch_fetch_error': punch_fetch_error
                            })
                            
                    else:
                        # No attendance record for this date
                        daily_record = {
                            'date': current_date.strftime('%Y-%m-%d'),
                            'weekday': weekday,
                            'clock_in': '--:--:--',
                            'clock_out': '--:--:--',
                            'duty_duration_hours': f"{duty_duration_hours:.2f}",
                            'total_worked_hours': '0.00',
                            'regular_hours': '0.00',
                            'overtime_hours': '0.00',
                            'status': 'holiday' if is_holiday else ('weekend' if is_weekend else 'no_record'),
                            'is_weekend': is_weekend,
                            'is_holiday': is_holiday,
                            'is_non_working_day': is_weekend or is_holiday,
                            'holiday_info': holiday_info,
                            'notes': holiday_info['name'] if holiday_info else ('Weekend' if is_weekend else 'No attendance record'),
                            'check_in_location': 'N/A',
                            'check_out_location': 'N/A',
                            'check_in_method': 'N/A',
                            'check_out_method': 'N/A'
                        }
                        
                        # Add punch data if strict_attendance is enabled
                        if strict_attendance:
                            daily_record.update({
                                'all_punches': [],
                                'total_punches': 0,
                                'punch_fetch_error': None
                            })
                    
                    daily_attendance_records.append(daily_record)
                    current_date += timedelta(days=1)
                
                # Calculate employee statistics
                present_days = attendance_records.filter(Q(status='present')|Q(status='exchanged leave')).count()
                absent_days = attendance_records.filter(status='absent').count()
                late_days = attendance_records.filter(status='late').count()
                half_days = attendance_records.filter(status='half day').count()
                on_leave_days = attendance_records.filter(status='on leave').count()
                
                # Calculate attendance percentage
                attendance_percentage = (present_days / working_days_count * 100) if working_days_count > 0 else 0
                
                # Add to company totals
                company_totals['total_present'] += present_days
                company_totals['total_absent'] += absent_days
                company_totals['total_late'] += late_days
                company_totals['total_half_day'] += half_days
                company_totals['total_on_leave'] += on_leave_days
                company_totals['total_worked_hours'] += total_worked_hours
                company_totals['total_regular_hours'] += total_regular_hours
                company_totals['total_overtime_hours'] += total_overtime_hours
                
                employee_summary = {
                    'employee_id': employee.employee_id,
                    'full_name': employee.employee_full_name(),
                    'first_name': employee.employee_first_name,
                    'last_name': employee.employee_last_name,
                    'department': employee.employee_department.name if employee.employee_department else 'N/A',
                    'designation': employee.employee_designation.title if employee.employee_designation else 'N/A',
                    'location': employee.employee_working_location.name if employee.employee_working_location else 'N/A',
                    'work_schedule': {
                        'duty_duration_hours': f"{duty_duration_hours:.2f}",
                        'shift_start': work_schedule.workshift.start_time.strftime('%H:%M:%S') if work_schedule and work_schedule.workshift else 'N/A',
                        'shift_end': work_schedule.workshift.end_time.strftime('%H:%M:%S') if work_schedule and work_schedule.workshift else 'N/A',
                        'is_night_shift': work_schedule.workshift.is_night_shift if work_schedule and work_schedule.workshift else False
                    },
                    'summary': {
                        'working_days_in_period': working_days_count,
                        'present_days': present_days,
                        'absent_days': absent_days,
                        'late_days': late_days,
                        'half_days': half_days,
                        'on_leave_days': on_leave_days,
                        'attendance_percentage': f"{attendance_percentage:.1f}%",
                        'total_worked_hours': f"{total_worked_hours:.2f}",
                        'total_regular_hours': f"{total_regular_hours:.2f}",
                        'total_overtime_hours': f"{total_overtime_hours:.2f}",
                        'average_daily_hours': f"{total_worked_hours / working_days_count:.2f}" if working_days_count > 0 else "0.00"
                    },
                    'daily_attendance': daily_attendance_records
                }
                
                employees_summary.append(employee_summary)
            
            # Calculate company averages
            avg_attendance_percentage = (company_totals['total_present'] / (company_totals['total_employees'] * working_days_count) * 100) if working_days_count > 0 and company_totals['total_employees'] > 0 else 0
            
            # Log the report generation
            self.create_log(
                request=request,
                action='REPORT',
                model_name='AttendanceRecord',
                changes={
                    'report_type': 'company_custom_range',
                    'company_id': company_id,
                    'location_id': location_id,
                    'department_id': department_id,
                    'start_date': start_date_str,
                    'end_date': end_date_str,
                    'total_days': total_days,
                    'working_days': working_days_count,
                    'total_employees': company_totals['total_employees'],
                    'strict_attendance': strict_attendance
                }
            )
            
            response_data = {
                'strict_attendance_mode': strict_attendance,
                'company_info': {
                    'id': company.id,
                    'name': company.name
                },
                'location_info': {
                    'id': location.id,
                    'name': location.name
                } if location else None,
                'department_info': {
                    'id': department.id,
                    'name': department.name
                } if department else None,
                'report_period': {
                    'start_date': start_date.strftime('%Y-%m-%d'),
                    'end_date': end_date.strftime('%Y-%m-%d'),
                    'total_days': total_days,
                    'working_days': working_days_count,
                    'weekend_days': len(weekend_days_list),
                    'holiday_days': len(holiday_days_list)
                },
                'period_details': {
                    'working_days_list': working_days_list,
                    'weekend_days_list': weekend_days_list,
                    'holiday_days_list': holiday_days_list
                },
                'company_summary': {
                    'total_employees': company_totals['total_employees'],
                    'total_present_records': company_totals['total_present'],
                    'total_absent_records': company_totals['total_absent'],
                    'total_late_records': company_totals['total_late'],
                    'total_half_day_records': company_totals['total_half_day'],
                    'total_on_leave_records': company_totals['total_on_leave'],
                    'company_attendance_percentage': f"{avg_attendance_percentage:.1f}%",
                    'total_worked_hours': f"{company_totals['total_worked_hours']:.2f}",
                    'total_regular_hours': f"{company_totals['total_regular_hours']:.2f}",
                    'total_overtime_hours': f"{company_totals['total_overtime_hours']:.2f}",
                    'average_hours_per_employee': f"{company_totals['total_worked_hours'] / company_totals['total_employees']:.2f}" if company_totals['total_employees'] > 0 else "0.00"
                },
                'employees_summary': employees_summary
            }
            
            return Response(response_data)
            
        except Exception as e:
            return Response({"detail": str(e)}, status=status.HTTP_400_BAD_REQUEST)

    @action(detail=False, methods=['GET'], url_path='employee-custom-range-report')
    def employee_custom_range_report(self, request):
        """Get custom date range attendance report for a single employee."""
        try:
            # Get query parameters
            employee_id = request.query_params.get('employee_id')
            start_date_str = request.query_params.get('start_date')  # Format: YYYY-MM-DD
            end_date_str = request.query_params.get('end_date')      # Format: YYYY-MM-DD
            company_id = request.query_params.get('company_id')
            
            # Validate required parameters
            if not all([employee_id, start_date_str, end_date_str, company_id]):
                return Response(
                    {"detail": "employee_id, start_date, end_date, and company_id are required."},
                    status=status.HTTP_400_BAD_REQUEST
                )
            
            # Parse dates
            try:
                start_date = datetime.strptime(start_date_str, '%Y-%m-%d').date()
                end_date = datetime.strptime(end_date_str, '%Y-%m-%d').date()
            except ValueError:
                return Response(
                    {"detail": "Invalid date format. Use YYYY-MM-DD."},
                    status=status.HTTP_400_BAD_REQUEST
                )
            
            # Validate date range
            if start_date > end_date:
                return Response(
                    {"detail": "start_date must be before or equal to end_date."},
                    status=status.HTTP_400_BAD_REQUEST
                )
            
            # Limit date range to prevent excessive processing
            date_diff = (end_date - start_date).days
            if date_diff > 365:
                return Response(
                    {"detail": "Date range cannot exceed 365 days."},
                    status=status.HTTP_400_BAD_REQUEST
                )
            
            # Verify company exists
            try:
                company = Company.objects.get(id=company_id)
            except Company.DoesNotExist:
                return Response(
                    {"detail": f"Company with ID {company_id} not found."},
                    status=status.HTTP_404_NOT_FOUND
                )
            
            # Get employee with related data
            try:
                employee = EmployeeBasicInformation.objects.select_related(
                    'employee_department',
                    'employee_company'
                ).get(employee_id=employee_id, employee_company=company)
            except EmployeeBasicInformation.DoesNotExist:
                return Response(
                    {"detail": f"Employee with ID {employee_id} not found in company {company.name}."},
                    status=status.HTTP_404_NOT_FOUND
                )
            
            # Get attendance settings
            attendance_settings = AttendanceSettings.objects.filter(company=company).first()
            if not attendance_settings:
                return Response(
                    {"detail": "Attendance settings not found for this company."},
                    status=status.HTTP_400_BAD_REQUEST
                )
            
            strict_attendance = attendance_settings.strict_attendance
            
            # Get attendance records for the date range
            attendance_records = AttendanceRecord.objects.filter(
                employee=employee,
                date__range=[start_date, end_date]
            ).order_by('date')
            
            # Initialize BiotimeService if strict_attendance is enabled
            biotime_service = None
            if strict_attendance:
                try:
                    biotime_service = BiotimeService(company.id)
                    if not biotime_service.authenticate():
                        strict_attendance = False
                        biotime_service = None
                except Exception as e:
                    strict_attendance = False
                    biotime_service = None
            
            # Get employee's work schedule
            work_schedule = EmployeeWorkSchedule.objects.filter(
                employee=employee,
                is_current=True,
                effective_from__lte=end_date,
                effective_to__gte=start_date
            ).first()
            
            # Calculate duty duration from work schedule
            duty_duration_hours = 0
            if work_schedule and work_schedule.workshift:
                shift = work_schedule.workshift
                shift_start = datetime.combine(date.today(), shift.start_time)
                shift_end = datetime.combine(date.today(), shift.end_time)
                
                if shift.is_night_shift and shift.end_time <= shift.start_time:
                    shift_end = shift_end + timedelta(days=1)
                
                duty_duration_seconds = (shift_end - shift_start).total_seconds()
                duty_duration_hours = duty_duration_seconds / 3600
            
            # Process each day in the date range
            daily_records = []
            total_worked_hours = 0
            total_regular_hours = 0
            total_overtime_hours = 0
            
            # Track different types of days
            working_days_list = []
            holiday_days_list = []
            weekend_days_list = []
            
            current_date = start_date
            while current_date <= end_date:
                # Find attendance record for this date
                attendance_record = attendance_records.filter(date=current_date).first()
                
                # Get weekday name
                weekday = current_date.strftime('%A')
                
                # Check if it's a weekend
                is_weekend = False
                company_weekend_days = list(self.get_company_non_working_days(company))
                for days in company_weekend_days:
                    if current_date.weekday() == self.get_week_day_number(days):
                        is_weekend = True
                        break
                
                # Check if it's a company holiday
                is_holiday = Holiday.is_date_off(company, current_date)
                
                # Get holiday details if it's a holiday
                holiday_info = None
                if is_holiday:
                    from django.db.models import Q
                    holiday_record = Holiday.objects.filter(
                        company=company
                    ).filter(
                        Q(date=current_date, end_date__isnull=True) | 
                        Q(date__lte=current_date, end_date__gte=current_date) |
                        Q(is_recurring_monthly=True, date__day=current_date.day) |
                        Q(is_recurring_yearly=True, date__day=current_date.day, date__month=current_date.month)
                    ).first()
                    
                    if not holiday_record:
                        day_name = current_date.strftime('%A').lower()
                        holiday_record = Holiday.objects.filter(
                            company=company,
                            is_recurring_weekly=True,
                            non_working_days__icontains=day_name
                        ).first()
                    
                    if holiday_record:
                        holiday_type = 'weekly' if holiday_record.is_recurring_weekly else \
                                    'monthly' if holiday_record.is_recurring_monthly else \
                                    'yearly' if holiday_record.is_recurring_yearly else 'one-time'
                        
                        holiday_info = {
                            'name': holiday_record.name,
                            'type': holiday_type,
                            'description': holiday_record.description or ''
                        }
                
                # Categorize the day
                is_non_working_day = is_weekend or is_holiday
                if is_weekend:
                    weekend_days_list.append(current_date.strftime('%Y-%m-%d'))
                elif is_holiday:
                    holiday_days_list.append({
                        'date': current_date.strftime('%Y-%m-%d'),
                        'name': holiday_info['name'] if holiday_info else 'Holiday',
                        'type': holiday_info['type'] if holiday_info else 'unknown'
                    })
                else:
                    working_days_list.append(current_date.strftime('%Y-%m-%d'))
                
                # Initialize daily data
                daily_hours = 0
                overtime_hours = 0
                regular_hours = 0
                all_punches = []
                punch_fetch_error = None
                
                if attendance_record:
                    # Calculate worked hours
                    worked_hours = attendance_record.workhours or 0
                    overtime_hours = attendance_record.overtime_hours or 0
                    regular_hours = max(0, worked_hours - overtime_hours)
                    daily_hours = worked_hours
                    
                    # Add to totals
                    total_worked_hours += daily_hours
                    total_regular_hours += regular_hours
                    total_overtime_hours += overtime_hours
                    
                    # Fetch punch data if strict_attendance is enabled
                    if strict_attendance and biotime_service:
                        try:
                            date_str = current_date.strftime('%Y-%m-%d')
                            biotime_records = biotime_service.fetch_all_records(date_str)
                            
                            # Filter records for this specific employee
                            emp_code = employee_id
                            if company.employee_id_prefix:
                                prefix = company.employee_id_prefix
                                if emp_code.startswith(prefix):
                                    emp_code = emp_code[len(prefix):]
                            
                            employee_punches = [
                                record for record in biotime_records 
                                if record.get('emp_code') == emp_code
                            ]
                            
                            # Sort punches by time
                            sorted_punches = sorted(employee_punches, key=lambda x: x['punch_time'])
                            
                            # Format all punch times with location and terminal details
                            for punch in sorted_punches:
                                punch_datetime = datetime.strptime(punch['punch_time'], '%Y-%m-%d %H:%M:%S')
                                all_punches.append({
                                    'time': punch_datetime.strftime('%H:%M:%S'),
                                    'location': punch.get('area_alias', 'Unknown'),
                                    'terminal': punch.get('terminal_alias', 'Unknown')
                                })
                                
                        except Exception as e:
                            punch_fetch_error = f"Error fetching punch data: {str(e)}"
                    
                    # Create comprehensive daily record
                    daily_record = {
                        'date': current_date.strftime('%Y-%m-%d'),
                        'weekday': weekday,
                        'clock_in': attendance_record.check_in_time.astimezone(pytz.timezone(attendance_settings.time_zone)).strftime('%H:%M:%S') if attendance_record.check_in_time else '--:--:--',
                        'clock_out': attendance_record.check_out_time.astimezone(pytz.timezone(attendance_settings.time_zone)).strftime('%H:%M:%S') if attendance_record.check_out_time else '--:--:--',
                        'clock_in_full_datetime': attendance_record.check_in_time.astimezone(pytz.timezone(attendance_settings.time_zone)).strftime('%Y-%m-%d %H:%M:%S') if attendance_record.check_in_time else None,
                        'clock_out_full_datetime': attendance_record.check_out_time.astimezone(pytz.timezone(attendance_settings.time_zone)).strftime('%Y-%m-%d %H:%M:%S') if attendance_record.check_out_time else None,
                        'duty_duration_hours': f"{duty_duration_hours:.2f}",
                        'total_worked_hours': f"{daily_hours:.2f}",
                        'regular_hours': f"{regular_hours:.2f}",
                        'overtime_hours': f"{overtime_hours:.2f}",
                        'status': attendance_record.status,
                        'is_weekend': is_weekend,
                        'is_holiday': is_holiday,
                        'is_non_working_day': is_non_working_day,
                        'holiday_info': holiday_info,
                        'notes': attendance_record.notes or '',
                        'check_in_location': attendance_record.check_in_location or 'N/A',
                        'check_out_location': attendance_record.check_out_location or 'N/A',
                        'check_in_method': attendance_record.check_in_method or 'N/A',
                        'check_out_method': attendance_record.check_out_method or 'N/A',
                        'is_locked': attendance_record.is_locked if hasattr(attendance_record, 'is_locked') else False,
                        'record_id': str(attendance_record.id) if attendance_record.id else None,
                        'created_at': attendance_record.created_at.astimezone(pytz.timezone(attendance_settings.time_zone)).strftime('%Y-%m-%d %H:%M:%S') if hasattr(attendance_record, 'created_at') and attendance_record.created_at else None,
                        'updated_at': attendance_record.updated_at.astimezone(pytz.timezone(attendance_settings.time_zone)).strftime('%Y-%m-%d %H:%M:%S') if hasattr(attendance_record, 'updated_at') and attendance_record.updated_at else None
                    }
                    
                    # Add punch data if strict_attendance is enabled
                    if strict_attendance:
                        daily_record.update({
                            'all_punches': all_punches,
                            'total_punches': len(all_punches),
                            'punch_fetch_error': punch_fetch_error,
                            'first_punch': all_punches[0]['time'] if all_punches else None,
                            'last_punch': all_punches[-1]['time'] if all_punches else None,
                            'punch_locations': list(set([punch['location'] for punch in all_punches])) if all_punches else [],
                            'punch_terminals': list(set([punch['terminal'] for punch in all_punches])) if all_punches else []
                        })
                    else:
                        daily_record.update({
                            'all_punches': [],
                            'total_punches': 0,
                            'punch_fetch_error': None,
                            'first_punch': None,
                            'last_punch': None,
                            'punch_locations': [],
                            'punch_terminals': []
                        })
                        
                else:
                    # No attendance record for this date - comprehensive no-record entry
                    daily_record = {
                        'date': current_date.strftime('%Y-%m-%d'),
                        'weekday': weekday,
                        'clock_in': '--:--:--',
                        'clock_out': '--:--:--',
                        'clock_in_full_datetime': None,
                        'clock_out_full_datetime': None,
                        'duty_duration_hours': f"{duty_duration_hours:.2f}",
                        'total_worked_hours': '0.00',
                        'regular_hours': '0.00',
                        'overtime_hours': '0.00',
                        'status': 'holiday' if is_holiday else ('weekend' if is_weekend else 'no_record'),
                        'is_weekend': is_weekend,
                        'is_holiday': is_holiday,
                        'is_non_working_day': is_non_working_day,
                        'holiday_info': holiday_info,
                        'notes': holiday_info['name'] if holiday_info else ('Weekend' if is_weekend else 'No attendance record'),
                        'check_in_location': 'N/A',
                        'check_out_location': 'N/A',
                        'check_in_method': 'N/A',
                        'check_out_method': 'N/A',
                        'is_locked': False,
                        'record_id': None,
                        'created_at': None,
                        'updated_at': None,
                        'all_punches': [],
                        'total_punches': 0,
                        'punch_fetch_error': None,
                        'first_punch': None,
                        'last_punch': None,
                        'punch_locations': [],
                        'punch_terminals': []
                    }
                
                daily_records.append(daily_record)
                current_date += timedelta(days=1)
            
            # Calculate summary statistics
            total_days = (end_date - start_date).days + 1
            working_days_count = len(working_days_list)
            weekend_days_count = len(weekend_days_list)
            holiday_days_count = len(holiday_days_list)
            
            present_days = attendance_records.filter(Q(status='present')|Q(status='exchanged leave')).count()
            absent_days = attendance_records.filter(status='absent').count()
            late_days = attendance_records.filter(status='late').count()
            half_days = attendance_records.filter(status='half day').count()
            on_leave_days = attendance_records.filter(status='on leave').count()
            
            # Days with no attendance records (excluding holidays and weekends)
            no_record_days = working_days_count - attendance_records.count()
            
            # Calculate attendance percentage based on working days only
            attendance_percentage = (present_days / working_days_count * 100) if working_days_count > 0 else 0
            
            # Log the report generation
            self.create_log(
                request=request,
                action='REPORT',
                model_name='AttendanceRecord',
                changes={
                    'report_type': 'employee_custom_range',
                    'employee_id': employee_id,
                    'company_id': company_id,
                    'start_date': start_date_str,
                    'end_date': end_date_str,
                    'total_days': total_days,
                    'working_days': working_days_count,
                    'strict_attendance': strict_attendance
                }
            )
            
            response_data = {
                'strict_attendance_mode': strict_attendance,
                'employee_info': {
                    'employee_id': employee.employee_id,
                    'full_name': employee.employee_full_name(),
                    'first_name': employee.employee_first_name,
                    'last_name': employee.employee_last_name,
                    'department': employee.employee_department.name if employee.employee_department else 'N/A',
                    'company': company.name
                },
                'report_period': {
                    'start_date': start_date.strftime('%Y-%m-%d'),
                    'end_date': end_date.strftime('%Y-%m-%d'),
                    'total_days': total_days,
                    'working_days': working_days_count,
                    'weekend_days': weekend_days_count,
                    'holiday_days': holiday_days_count
                },
                'work_schedule': {
                    'duty_duration_hours': f"{duty_duration_hours:.2f}",
                    'shift_start': work_schedule.workshift.start_time.strftime('%H:%M:%S') if work_schedule and work_schedule.workshift else 'N/A',
                    'shift_end': work_schedule.workshift.end_time.strftime('%H:%M:%S') if work_schedule and work_schedule.workshift else 'N/A',
                    'is_night_shift': work_schedule.workshift.is_night_shift if work_schedule and work_schedule.workshift else False
                },
                'summary': {
                    'total_days': total_days,
                    'working_days': working_days_count,
                    'weekend_days': weekend_days_count,
                    'holiday_days': holiday_days_count,
                    'present_days': present_days,
                    'absent_days': absent_days,
                    'late_days': late_days,
                    'half_days': half_days,
                    'on_leave_days': on_leave_days,
                    'no_record_days': max(0, no_record_days),
                    'attendance_percentage': f"{attendance_percentage:.1f}%"
                },
                'time_summary': {
                    'total_worked_hours': f"{total_worked_hours:.2f}",
                    'total_regular_hours': f"{total_regular_hours:.2f}",
                    'total_overtime_hours': f"{total_overtime_hours:.2f}",
                    'average_daily_hours': f"{total_worked_hours / working_days_count:.2f}" if working_days_count > 0 else "0.00"
                },
                'period_breakdown': {
                    'working_days_list': working_days_list,
                    'weekend_days_list': weekend_days_list,
                    'holiday_days_list': holiday_days_list
                },
                'daily_attendance': daily_records
            }
            
            return Response(response_data)
            
        except Exception as e:
            return Response({"detail": str(e)}, status=status.HTTP_400_BAD_REQUEST)
    
    @action(detail=False, methods=['GET'], url_path='company-custom-range-excel')
    def company_custom_range_excel_report(self, request):
        """Generate Excel report for all employees' custom date range attendance in a company."""
        try:
            # Get parameters
            start_date_str = request.query_params.get('start_date')  # Format: YYYY-MM-DD
            end_date_str = request.query_params.get('end_date')      # Format: YYYY-MM-DD
            company_id = request.query_params.get('company_id')
            location_id = request.query_params.get('location_id')    # Optional
            department_id = request.query_params.get('department_id') # Optional
            
            # Validate required parameters
            if not all([start_date_str, end_date_str, company_id]):
                return Response(
                    {"detail": "start_date, end_date, and company_id are required."},
                    status=status.HTTP_400_BAD_REQUEST
                )
            
            # Parse dates
            try:
                start_date = datetime.strptime(start_date_str, '%Y-%m-%d').date()
                end_date = datetime.strptime(end_date_str, '%Y-%m-%d').date()
            except ValueError:
                return Response(
                    {"detail": "Invalid date format. Use YYYY-MM-DD."},
                    status=status.HTTP_400_BAD_REQUEST
                )
            
            # Validate date range
            if start_date > end_date:
                return Response(
                    {"detail": "start_date must be before or equal to end_date."},
                    status=status.HTTP_400_BAD_REQUEST
                )
            
            # Limit date range for Excel processing
            date_diff = (end_date - start_date).days
            if date_diff > 90:
                return Response(
                    {"detail": "Date range cannot exceed 90 days for Excel reports."},
                    status=status.HTTP_400_BAD_REQUEST
                )
            
            # Verify company exists
            try:
                company = Company.objects.get(id=company_id)
            except Company.DoesNotExist:
                return Response(
                    {"detail": f"Company with ID {company_id} not found."},
                    status=status.HTTP_404_NOT_FOUND
                )
            
            # Verify location if provided
            location = None
            if location_id:
                try:
                    location = CompanyLocation.objects.get(id=location_id, company=company)
                except CompanyLocation.DoesNotExist:
                    return Response(
                        {"detail": f"Location with ID {location_id} not found for this company."},
                        status=status.HTTP_404_NOT_FOUND
                    )
            
            # Verify department if provided
            department = None
            if department_id:
                try:
                    department = CompanyDepartment.objects.get(id=department_id, company=company)
                except CompanyDepartment.DoesNotExist:
                    return Response(
                        {"detail": f"Department with ID {department_id} not found for this company."},
                        status=status.HTTP_404_NOT_FOUND
                    )
            
            # Get attendance settings
            attendance_settings = AttendanceSettings.objects.filter(company=company).first()
            if not attendance_settings:
                return Response(
                    {"detail": "Attendance settings not found for this company."},
                    status=status.HTTP_400_BAD_REQUEST
                )
            
            strict_attendance = attendance_settings.strict_attendance
            
            # Build employee query
            employee_queryset = EmployeeBasicInformation.objects.filter(
                employee_company=company,
                employee_status='Active'
            ).select_related(
                'employee_department',
                'employee_designation',
                'employee_working_location'
            )
            
            # Apply filters
            if location:
                employee_queryset = employee_queryset.filter(employee_working_location=location)
            if department:
                employee_queryset = employee_queryset.filter(employee_department=department)

            companies, locations = PrivateUserData._get_user_company_and_location(request)
            if not location:
                employee_queryset = employee_queryset.filter(employee_working_location__in=locations)
            
            # Order by employee_id
            employee_queryset = employee_queryset.order_by('employee_id')
            
            if not employee_queryset.exists():
                return Response(
                    {"detail": "No active employees found with the specified criteria."},
                    status=status.HTTP_404_NOT_FOUND
                )
            
            # Initialize BiotimeService if strict_attendance is enabled
            biotime_service = None
            if strict_attendance:
                try:
                    biotime_service = BiotimeService(company.id)
                    if not biotime_service.authenticate():
                        strict_attendance = False
                        biotime_service = None
                except Exception as e:
                    strict_attendance = False
                    biotime_service = None
            
            # Calculate working days for the period
            working_days_count = 0
            current_date = start_date
            while current_date <= end_date:
                is_weekend = False
                company_weekend_days = list(self.get_company_non_working_days(company))
                for days in company_weekend_days:
                    if current_date.weekday() == self.get_week_day_number(days):
                        is_weekend = True
                        break
                
                is_holiday = Holiday.is_date_off(company, current_date)
                if not (is_weekend or is_holiday):
                    working_days_count += 1
                
                current_date += timedelta(days=1)
            
            # Create Excel workbook
            wb = Workbook()
            
            # Create Summary Sheet
            ws_summary = wb.active
            ws_summary.title = "Attendance Summary"
            
            # Create Detailed Sheet
            ws_detailed = wb.create_sheet(title="Daily Details")
            
            # Define styles
            header_font = Font(bold=True, color="FFFFFF")
            header_fill = PatternFill(start_color="366092", end_color="366092", fill_type="solid")
            info_font = Font(bold=True)
            center_alignment = Alignment(horizontal="center", vertical="center")
            border = Border(
                left=Side(style='thin'),
                right=Side(style='thin'),
                top=Side(style='thin'),
                bottom=Side(style='thin')
            )
            
            # === SUMMARY SHEET ===
            total_days = (end_date - start_date).days + 1
            
            # Company Information Section
            row = 1
            ws_summary.merge_cells(f'A{row}:Q{row}')
            cell = ws_summary[f'A{row}']
            cell.value = f"CUSTOM RANGE ATTENDANCE REPORT - {company.name.upper()}"
            cell.font = Font(bold=True, size=16)
            cell.alignment = center_alignment
            
            row += 2
            # Report details
            report_info = [
                ['Company:', company.name, 'Period:', f"{start_date.strftime('%Y-%m-%d')} to {end_date.strftime('%Y-%m-%d')}"],
                ['Location:', location.name if location else 'All Locations', 'Total Days:', total_days],
                ['Department:', department.name if department else 'All Departments', 'Working Days:', working_days_count]
            ]
            
            for info_row in report_info:
                for col, value in enumerate(info_row, 1):
                    cell = ws_summary.cell(row=row, column=col, value=value)
                    if col % 2 == 1:  # Labels
                        cell.font = info_font
                row += 1
            
            # Summary Table Headers
            row += 2
            summary_headers = [
                'SL no.', 'Employee ID', 'Employee Name', 'Department', 'Designation', 'Location',
                'Working Days', 'Present', 'Absent', 'Late', 'Half Day', 'On Leave',
                'Total Hours', 'Regular Hours', 'Overtime', 'Attendance %', 'Status'
            ]
            
            for col, header in enumerate(summary_headers, 1):
                cell = ws_summary.cell(row=row, column=col, value=header)
                cell.font = header_font
                cell.fill = header_fill
                cell.alignment = center_alignment
                cell.border = border
            
            row += 1
            
            # === DETAILED SHEET HEADERS ===
            detailed_headers = ['Employee ID', 'Employee Name', 'Date', 'Day', 'Clock In', 'Clock Out', 
                               'Work Hours', 'Regular Hours', 'Overtime', 'Status', 'In Location', 
                               'Out Location', 'In Method', 'Out Method', 'Notes']
            
            if strict_attendance:
                detailed_headers.extend(['Total Punches', 'All Punch Times'])
            
            detailed_row = 1
            for col, header in enumerate(detailed_headers, 1):
                cell = ws_detailed.cell(row=detailed_row, column=col, value=header)
                cell.font = header_font
                cell.fill = header_fill
                cell.alignment = center_alignment
                cell.border = border
            
            detailed_row += 1
            
            # Process each employee
            company_totals = {
                'total_employees': 0,
                'total_present': 0,
                'total_absent': 0,
                'total_late': 0,
                'total_half_day': 0,
                'total_on_leave': 0,
                'total_worked_hours': 0,
                'total_regular_hours': 0,
                'total_overtime_hours': 0
            }
            
            for index, employee in enumerate(employee_queryset, start=1):
                company_totals['total_employees'] += 1
                
                # Get attendance records for this employee
                attendance_records = AttendanceRecord.objects.filter(
                    employee=employee,
                    date__range=[start_date, end_date]
                ).order_by('date')
                
                # Get work schedule
                work_schedule = EmployeeWorkSchedule.objects.filter(
                    employee=employee,
                    is_current=True,
                    effective_from__lte=end_date,
                    effective_to__gte=start_date
                ).first()
                
                duty_duration_hours = 0
                if work_schedule and work_schedule.workshift:
                    shift = work_schedule.workshift
                    shift_start = datetime.combine(date.today(), shift.start_time)
                    shift_end = datetime.combine(date.today(), shift.end_time)
                    
                    if shift.is_night_shift and shift.end_time <= shift.start_time:
                        shift_end = shift_end + timedelta(days=1)
                    
                    duty_duration_seconds = (shift_end - shift_start).total_seconds()
                    duty_duration_hours = duty_duration_seconds / 3600
                
                # Calculate statistics
                present_days = attendance_records.filter(Q(status='present')|Q(status='exchanged leave')).count()
                absent_days = attendance_records.filter(status='absent').count()
                late_days = attendance_records.filter(status='late').count()
                half_days = attendance_records.filter(status='half day').count()
                on_leave_days = attendance_records.filter(status='on leave').count()
                
                total_worked_hours = sum(record.workhours or 0 for record in attendance_records)
                total_overtime_hours = sum(record.overtime_hours or 0 for record in attendance_records)
                total_regular_hours = total_worked_hours - total_overtime_hours
                
                attendance_percentage = (present_days / working_days_count * 100) if working_days_count > 0 else 0
                
                # Determine status
                if attendance_percentage >= 95:
                    status = "Excellent"
                elif attendance_percentage >= 85:
                    status = "Good"
                elif attendance_percentage >= 75:
                    status = "Average"
                else:
                    status = "Poor"
                
                # Add to company totals
                company_totals['total_present'] += present_days
                company_totals['total_absent'] += absent_days
                company_totals['total_late'] += late_days
                company_totals['total_half_day'] += half_days
                company_totals['total_on_leave'] += on_leave_days
                company_totals['total_worked_hours'] += total_worked_hours
                company_totals['total_regular_hours'] += total_regular_hours
                company_totals['total_overtime_hours'] += total_overtime_hours
                
                # Add summary row
                summary_data = [
                    index,
                    employee.employee_id,
                    employee.employee_full_name(),
                    employee.employee_department.name if employee.employee_department else 'N/A',
                    employee.employee_designation.title if employee.employee_designation else 'N/A',
                    employee.employee_working_location.name if employee.employee_working_location else 'N/A',
                    working_days_count,
                    present_days,
                    absent_days,
                    late_days,
                    half_days,
                    on_leave_days,
                    f"{total_worked_hours:.2f}",
                    f"{total_regular_hours:.2f}",
                    f"{total_overtime_hours:.2f}",
                    f"{attendance_percentage:.1f}%",
                    status
                ]
                
                for col, value in enumerate(summary_data, 1):
                    cell = ws_summary.cell(row=row, column=col, value=value)
                    cell.border = border
                    cell.alignment = center_alignment
                    
                    # Color coding based on attendance percentage
                    if col == 16:  # Attendance percentage column
                        if attendance_percentage >= 95:
                            cell.fill = PatternFill(start_color="90EE90", end_color="90EE90", fill_type="solid")
                        elif attendance_percentage >= 85:
                            cell.fill = PatternFill(start_color="FFFFE0", end_color="FFFFE0", fill_type="solid")
                        elif attendance_percentage >= 75:
                            cell.fill = PatternFill(start_color="FFA500", end_color="FFA500", fill_type="solid")
                        else:
                            cell.fill = PatternFill(start_color="FFB6C1", end_color="FFB6C1", fill_type="solid")
                
                row += 1
                
                # Add detailed daily records for this employee
                current_date = start_date
                while current_date <= end_date:
                    attendance_record = attendance_records.filter(date=current_date).first()
                    weekday = current_date.strftime('%A')
                    
                    # Check weekend/holiday status
                    is_weekend = False
                    company_weekend_days = list(self.get_company_non_working_days(company))
                    for days in company_weekend_days:
                        if current_date.weekday() == self.get_week_day_number(days):
                            is_weekend = True
                            break
                    
                    is_holiday = Holiday.is_date_off(company, current_date)
                    
                    if attendance_record:
                        worked_hours = attendance_record.workhours or 0
                        overtime_hours = attendance_record.overtime_hours or 0
                        regular_hours = max(0, worked_hours - overtime_hours)
                        
                        # Get punch data if strict_attendance
                        all_punches = []
                        if strict_attendance and biotime_service:
                            try:
                                date_str = current_date.strftime('%Y-%m-%d')
                                biotime_records = biotime_service.fetch_all_records(date_str)
                                
                                emp_code = employee.employee_id
                                if company.employee_id_prefix:
                                    prefix = company.employee_id_prefix
                                    if emp_code.startswith(prefix):
                                        emp_code = emp_code[len(prefix):]
                                
                                employee_punches = [
                                    record for record in biotime_records 
                                    if record.get('emp_code') == emp_code
                                ]
                                
                                sorted_punches = sorted(employee_punches, key=lambda x: x['punch_time'])
                                
                                for punch in sorted_punches:
                                    punch_datetime = datetime.strptime(punch['punch_time'], '%Y-%m-%d %H:%M:%S')
                                    all_punches.append(f"{punch_datetime.strftime('%H:%M:%S')} ({punch.get('area_alias', 'Unknown')})")
                                    
                            except Exception as e:
                                pass
                        
                        detailed_data = [
                            employee.employee_id,
                            employee.employee_full_name(),
                            current_date.strftime('%Y-%m-%d'),
                            weekday,
                            attendance_record.check_in_time.astimezone(pytz.timezone(attendance_settings.time_zone)).strftime('%H:%M:%S') if attendance_record.check_in_time else '--:--:--',
                            attendance_record.check_out_time.astimezone(pytz.timezone(attendance_settings.time_zone)).strftime('%H:%M:%S') if attendance_record.check_out_time else '--:--:--',
                            f"{worked_hours:.2f}",
                            f"{regular_hours:.2f}",
                            f"{overtime_hours:.2f}",
                            attendance_record.status.upper(),
                            attendance_record.check_in_location or 'N/A',
                            attendance_record.check_out_location or 'N/A',
                            attendance_record.check_in_method or 'N/A',
                            attendance_record.check_out_method or 'N/A',
                            attendance_record.notes or ''
                        ]
                        
                        if strict_attendance:
                            detailed_data.extend([
                                len(all_punches),
                                ' | '.join(all_punches) if all_punches else 'No punches'
                            ])
                    else:
                        # No attendance record
                        status = 'HOLIDAY' if is_holiday else ('WEEKEND' if is_weekend else 'NO RECORD')
                        detailed_data = [
                            employee.employee_id,
                            employee.employee_full_name(),
                            current_date.strftime('%Y-%m-%d'),
                            weekday,
                            '--:--:--',
                            '--:--:--',
                            '0.00',
                            '0.00',
                            '0.00',
                            status,
                            'N/A',
                            'N/A',
                            'N/A',
                            'N/A',
                            status
                        ]
                        
                        if strict_attendance:
                            detailed_data.extend([0, 'No attendance record'])
                    
                    # Add detailed row
                    for col, value in enumerate(detailed_data, 1):
                        cell = ws_detailed.cell(row=detailed_row, column=col, value=value)
                        cell.border = border
                        cell.alignment = center_alignment
                        
                        # Color coding based on status
                        if col == 10:  # Status column
                            if attendance_record and (attendance_record.status == 'present' or attendance_record.status == 'exchanged leave'):
                                cell.fill = PatternFill(start_color="90EE90", end_color="90EE90", fill_type="solid")
                            elif attendance_record and attendance_record.status == 'absent':
                                cell.fill = PatternFill(start_color="FFB6C1", end_color="FFB6C1", fill_type="solid")
                            elif attendance_record and attendance_record.status == 'late':
                                cell.fill = PatternFill(start_color="FFF8DC", end_color="FFF8DC", fill_type="solid")
                            elif is_holiday:
                                cell.fill = PatternFill(start_color="FFE4E1", end_color="FFE4E1", fill_type="solid")
                            elif is_weekend:
                                cell.fill = PatternFill(start_color="E6E6FA", end_color="E6E6FA", fill_type="solid")
                    
                    detailed_row += 1
                    current_date += timedelta(days=1)
            
            # Add company totals row in summary
            row += 1
            total_data = [
                '', 'COMPANY TOTAL', f"{company_totals['total_employees']} Employees", '', '', '',
                working_days_count * company_totals['total_employees'],
                company_totals['total_present'],
                company_totals['total_absent'],
                company_totals['total_late'],
                company_totals['total_half_day'],
                company_totals['total_on_leave'],
                f"{company_totals['total_worked_hours']:.2f}",
                f"{company_totals['total_regular_hours']:.2f}",
                f"{company_totals['total_overtime_hours']:.2f}",
                f"{(company_totals['total_present'] / (company_totals['total_employees'] * working_days_count) * 100) if working_days_count > 0 and company_totals['total_employees'] > 0 else 0:.1f}%",
                ''
            ]
            
            for col, value in enumerate(total_data, 1):
                cell = ws_summary.cell(row=row, column=col, value=value)
                cell.font = Font(bold=True)
                cell.border = border
                cell.alignment = center_alignment
                cell.fill = PatternFill(start_color="D3D3D3", end_color="D3D3D3", fill_type="solid")
            
            # Auto-adjust column widths for both sheets
            for sheet in [ws_summary, ws_detailed]:
                for column in sheet.columns:
                    max_length = 0
                    column_letter = get_column_letter(column[0].column)
                    for cell in column:
                        try:
                            if len(str(cell.value)) > max_length:
                                max_length = len(str(cell.value))
                        except:
                            pass
                    adjusted_width = min(max_length + 2, 50)
                    sheet.column_dimensions[column_letter].width = adjusted_width
            
            # Create HTTP response with Excel file
            response = HttpResponse(
                content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'
            )
            
            filename_parts = [company.name.replace(' ', '_')]
            if location:
                filename_parts.append(location.name.replace(' ', '_'))
            if department:
                filename_parts.append(department.name.replace(' ', '_'))
            filename_parts.extend([start_date.strftime('%Y_%m_%d'), 'to', end_date.strftime('%Y_%m_%d')])
            
            filename = f"Custom_Range_Report_{'_'.join(filename_parts)}.xlsx"
            response['Content-Disposition'] = f'attachment; filename="{filename}"'
            
            # Save workbook to response
            wb.save(response)
            
            # Log the report generation
            self.create_log(
                request=request,
                action='EXCEL_REPORT',
                model_name='AttendanceRecord',
                changes={
                    'report_type': 'company_custom_range_excel',
                    'company_id': company_id,
                    'location_id': location_id,
                    'department_id': department_id,
                    'start_date': start_date_str,
                    'end_date': end_date_str,
                    'total_employees': company_totals['total_employees'],
                    'strict_attendance': strict_attendance,
                    'file_name': filename
                }
            )
            
            return response
            
        except Exception as e:
            return Response({"detail": str(e)}, status=status.HTTP_400_BAD_REQUEST)

    @action(detail=False, methods=['GET'], url_path='employee-custom-range-excel')
    def employee_custom_range_excel_report(self, request):
        """Generate Excel report for a single employee's custom date range attendance."""
        try:
            # Get parameters
            employee_id = request.query_params.get('employee_id')
            start_date_str = request.query_params.get('start_date')  # Format: YYYY-MM-DD
            end_date_str = request.query_params.get('end_date')      # Format: YYYY-MM-DD
            company_id = request.query_params.get('company_id')
            
            # Validate required parameters
            if not all([employee_id, start_date_str, end_date_str, company_id]):
                return Response(
                    {"detail": "employee_id, start_date, end_date, and company_id are required."},
                    status=status.HTTP_400_BAD_REQUEST
                )
            
            # Parse dates
            try:
                start_date = datetime.strptime(start_date_str, '%Y-%m-%d').date()
                end_date = datetime.strptime(end_date_str, '%Y-%m-%d').date()
            except ValueError:
                return Response(
                    {"detail": "Invalid date format. Use YYYY-MM-DD."},
                    status=status.HTTP_400_BAD_REQUEST
                )
            
            # Validate date range
            if start_date > end_date:
                return Response(
                    {"detail": "start_date must be before or equal to end_date."},
                    status=status.HTTP_400_BAD_REQUEST
                )
            
            # Limit date range for Excel processing
            date_diff = (end_date - start_date).days
            if date_diff > 365:
                return Response(
                    {"detail": "Date range cannot exceed 365 days for Excel reports."},
                    status=status.HTTP_400_BAD_REQUEST
                )
            
            # Verify company exists
            try:
                company = Company.objects.get(id=company_id)
            except Company.DoesNotExist:
                return Response(
                    {"detail": f"Company with ID {company_id} not found."},
                    status=status.HTTP_404_NOT_FOUND
                )
            
            # Get employee with related data
            try:
                employee = EmployeeBasicInformation.objects.select_related(
                    'employee_department',
                    'employee_company'
                ).get(employee_id=employee_id, employee_company=company)
            except EmployeeBasicInformation.DoesNotExist:
                return Response(
                    {"detail": f"Employee with ID {employee_id} not found in company {company.name}."},
                    status=status.HTTP_404_NOT_FOUND
                )
            
            # Get attendance settings
            attendance_settings = AttendanceSettings.objects.filter(company=company).first()
            if not attendance_settings:
                return Response(
                    {"detail": "Attendance settings not found for this company."},
                    status=status.HTTP_400_BAD_REQUEST
                )
            
            strict_attendance = attendance_settings.strict_attendance
            
            # Get attendance records
            attendance_records = AttendanceRecord.objects.filter(
                employee=employee,
                date__range=[start_date, end_date]
            ).order_by('date')
            
            # Initialize BiotimeService if strict_attendance is enabled
            biotime_service = None
            if strict_attendance:
                try:
                    biotime_service = BiotimeService(company.id)
                    if not biotime_service.authenticate():
                        strict_attendance = False
                        biotime_service = None
                except Exception as e:
                    strict_attendance = False
                    biotime_service = None
            
            # Get work schedule
            work_schedule = EmployeeWorkSchedule.objects.filter(
                employee=employee,
                is_current=True,
                effective_from__lte=end_date,
                effective_to__gte=start_date
            ).first()
            
            duty_duration_hours = 0
            if work_schedule and work_schedule.workshift:
                shift = work_schedule.workshift
                shift_start = datetime.combine(date.today(), shift.start_time)
                shift_end = datetime.combine(date.today(), shift.end_time)
                
                if shift.is_night_shift and shift.end_time <= shift.start_time:
                    shift_end = shift_end + timedelta(days=1)
                
                duty_duration_seconds = (shift_end - shift_start).total_seconds()
                duty_duration_hours = duty_duration_seconds / 3600
            
            # Calculate working days
            working_days_count = 0
            current_date = start_date
            while current_date <= end_date:
                is_weekend = False
                company_weekend_days = list(self.get_company_non_working_days(company))
                for days in company_weekend_days:
                    if current_date.weekday() == self.get_week_day_number(days):
                        is_weekend = True
                        break
                
                is_holiday = Holiday.is_date_off(company, current_date)
                if not (is_weekend or is_holiday):
                    working_days_count += 1
                
                current_date += timedelta(days=1)
            
            # Calculate statistics
            total_days = (end_date - start_date).days + 1
            present_days = attendance_records.filter(Q(status='present')|Q(status='exchanged leave')).count()
            absent_days = attendance_records.filter(status='absent').count()
            late_days = attendance_records.filter(status='late').count()
            half_days = attendance_records.filter(status='half day').count()
            on_leave_days = attendance_records.filter(status='on leave').count()
            
            total_worked_hours = sum(record.workhours or 0 for record in attendance_records)
            total_overtime_hours = sum(record.overtime_hours or 0 for record in attendance_records)
            total_regular_hours = total_worked_hours - total_overtime_hours
            
            attendance_percentage = (present_days / working_days_count * 100) if working_days_count > 0 else 0
            
            # Create Excel workbook
            wb = Workbook()
            ws = wb.active
            ws.title = f"{employee.employee_first_name} Attendance"
            
            # Define styles
            header_font = Font(bold=True, color="FFFFFF")
            header_fill = PatternFill(start_color="366092", end_color="366092", fill_type="solid")
            info_font = Font(bold=True)
            center_alignment = Alignment(horizontal="center", vertical="center")
            border = Border(
                left=Side(style='thin'),
                right=Side(style='thin'),
                top=Side(style='thin'),
                bottom=Side(style='thin')
            )
            
            # Employee Information Section
            row = 1
            max_cols = 17 if strict_attendance else 15
            ws.merge_cells(f'A{row}:{get_column_letter(max_cols)}{row}')
            cell = ws[f'A{row}']
            cell.value = f"CUSTOM RANGE ATTENDANCE REPORT - {company.name.upper()}"
            cell.font = Font(bold=True, size=16)
            cell.alignment = center_alignment
            
            row += 2
            # Employee details
            employee_info = [
                ['Employee ID:', employee.employee_id, 'Period:', f"{start_date.strftime('%Y-%m-%d')} to {end_date.strftime('%Y-%m-%d')}"],
                ['Employee Name:', employee.employee_full_name(), 'Total Days:', total_days],
                ['Department:', employee.employee_department.name if employee.employee_department else 'N/A', 'Working Days:', working_days_count],
                ['Designation:', employee.employee_designation.title if employee.employee_designation else 'N/A', 'Duty Hours/Day:', f"{duty_duration_hours:.2f}"]
            ]
            
            for info_row in employee_info:
                for col, value in enumerate(info_row, 1):
                    cell = ws.cell(row=row, column=col, value=value)
                    if col % 2 == 1:  # Labels
                        cell.font = info_font
                row += 1
            
            # Summary Section
            row += 1
            ws.merge_cells(f'A{row}:{get_column_letter(max_cols)}{row}')
            cell = ws[f'A{row}']
            cell.value = "ATTENDANCE SUMMARY"
            cell.font = Font(bold=True, size=14)
            cell.alignment = center_alignment
            
            row += 1
            summary_data = [
                ['Present Days:', present_days, 'Total Worked Hours:', f"{total_worked_hours:.2f}"],
                ['Absent Days:', absent_days, 'Regular Hours:', f"{total_regular_hours:.2f}"],
                ['Late Days:', late_days, 'Overtime Hours:', f"{total_overtime_hours:.2f}"],
                ['Half Days:', half_days, 'Attendance %:', f"{attendance_percentage:.1f}%"],
                ['Leave Days:', on_leave_days, 'Average Daily Hours:', f"{total_worked_hours / working_days_count:.2f}" if working_days_count > 0 else "0.00"]
            ]
            
            for summary_row in summary_data:
                for col, value in enumerate(summary_row, 1):
                    cell = ws.cell(row=row, column=col, value=value)
                    if col % 2 == 1:  # Labels
                        cell.font = info_font
                row += 1
            
            # Daily Attendance Table
            row += 2
            headers = ['SL no.', 'Date', 'Day', 'Clock In', 'Clock Out', 'Work Hours', 'Regular Hours', 
                      'Overtime', 'Status', 'In Location', 'Out Location', 'In Method', 'Out Method', 'Notes']
            
            if strict_attendance:
                headers.extend(['Total Punches', 'All Punch Times'])
            
            for col, header in enumerate(headers, 1):
                cell = ws.cell(row=row, column=col, value=header)
                cell.font = header_font
                cell.fill = header_fill
                cell.alignment = center_alignment
                cell.border = border
            
            row += 1
            
            # Add daily records
            sl_no = 1
            current_date = start_date
            while current_date <= end_date:
                attendance_record = attendance_records.filter(date=current_date).first()
                weekday = current_date.strftime('%A')
                
                # Check weekend/holiday status
                is_weekend = False
                company_weekend_days = list(self.get_company_non_working_days(company))
                for days in company_weekend_days:
                    if current_date.weekday() == self.get_week_day_number(days):
                        is_weekend = True
                        break
                
                is_holiday = Holiday.is_date_off(company, current_date)
                
                if attendance_record:
                    worked_hours = attendance_record.workhours or 0
                    overtime_hours = attendance_record.overtime_hours or 0
                    regular_hours = max(0, worked_hours - overtime_hours)
                    
                    # Get punch data if strict_attendance
                    all_punches = []
                    if strict_attendance and biotime_service:
                        try:
                            date_str = current_date.strftime('%Y-%m-%d')
                            biotime_records = biotime_service.fetch_all_records(date_str)
                            
                            emp_code = employee_id
                            if company.employee_id_prefix:
                                prefix = company.employee_id_prefix
                                if emp_code.startswith(prefix):
                                    emp_code = emp_code[len(prefix):]
                            
                            employee_punches = [
                                record for record in biotime_records 
                                if record.get('emp_code') == emp_code
                            ]
                            
                            sorted_punches = sorted(employee_punches, key=lambda x: x['punch_time'])
                            
                            for punch in sorted_punches:
                                punch_datetime = datetime.strptime(punch['punch_time'], '%Y-%m-%d %H:%M:%S')
                                all_punches.append(f"{punch_datetime.strftime('%H:%M:%S')} ({punch.get('area_alias', 'Unknown')})")
                                
                        except Exception as e:
                            pass
                    
                    data = [
                        sl_no,
                        current_date.strftime('%Y-%m-%d'),
                        weekday,
                        attendance_record.check_in_time.astimezone(pytz.timezone(attendance_settings.time_zone)).strftime('%H:%M:%S') if attendance_record.check_in_time else '--:--:--',
                        attendance_record.check_out_time.astimezone(pytz.timezone(attendance_settings.time_zone)).strftime('%H:%M:%S') if attendance_record.check_out_time else '--:--:--',
                        f"{worked_hours:.2f}",
                        f"{regular_hours:.2f}",
                        f"{overtime_hours:.2f}",
                        attendance_record.status.upper(),
                        attendance_record.check_in_location or 'N/A',
                        attendance_record.check_out_location or 'N/A',
                        attendance_record.check_in_method or 'N/A',
                        attendance_record.check_out_method or 'N/A',
                        attendance_record.notes or ''
                    ]
                    
                    if strict_attendance:
                        data.extend([
                            len(all_punches),
                            ' | '.join(all_punches) if all_punches else 'No punches'
                        ])
                else:
                    # No attendance record
                    status = 'HOLIDAY' if is_holiday else ('WEEKEND' if is_weekend else 'NO RECORD')
                    data = [
                        sl_no,
                        current_date.strftime('%Y-%m-%d'),
                        weekday,
                        '--:--:--',
                        '--:--:--',
                        '0.00',
                        '0.00',
                        '0.00',
                        status,
                        'N/A',
                        'N/A',
                        'N/A',
                        'N/A',
                        status
                    ]
                    
                    if strict_attendance:
                        data.extend([0, 'No attendance record'])
                
                for col, value in enumerate(data, 1):
                    cell = ws.cell(row=row, column=col, value=value)
                    cell.border = border
                    cell.alignment = center_alignment
                    
                    # Color coding based on status
                    if is_weekend:
                        cell.fill = PatternFill(start_color="E6E6FA", end_color="E6E6FA", fill_type="solid")
                    elif is_holiday:
                        cell.fill = PatternFill(start_color="FFE4E1", end_color="FFE4E1", fill_type="solid")
                    elif attendance_record and attendance_record.status == 'absent':
                        cell.fill = PatternFill(start_color="FFB6C1", end_color="FFB6C1", fill_type="solid")
                    elif attendance_record and attendance_record.status == 'late':
                        cell.fill = PatternFill(start_color="FFF8DC", end_color="FFF8DC", fill_type="solid")
                    elif attendance_record and (attendance_record.status == 'present' or attendance_record.status == 'exchanged leave'):
                        cell.fill = PatternFill(start_color="90EE90", end_color="90EE90", fill_type="solid")
                
                row += 1
                sl_no += 1
                current_date += timedelta(days=1)
            
            # Auto-adjust column widths
            for column in ws.columns:
                max_length = 0
                column_letter = get_column_letter(column[0].column)
                for cell in column:
                    try:
                        if len(str(cell.value)) > max_length:
                            max_length = len(str(cell.value))
                    except:
                        pass
                adjusted_width = min(max_length + 2, 50)
                ws.column_dimensions[column_letter].width = adjusted_width
            
            # Create HTTP response with Excel file
            response = HttpResponse(
                content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'
            )
            response['Content-Disposition'] = f'attachment; filename="{employee.employee_id}_Custom_Range_{start_date.strftime("%Y_%m_%d")}_to_{end_date.strftime("%Y_%m_%d")}_Report.xlsx"'
            
            # Save workbook to response
            wb.save(response)
            
            # Log the report generation
            self.create_log(
                request=request,
                action='EXCEL_REPORT',
                model_name='AttendanceRecord',
                changes={
                    'report_type': 'employee_custom_range_excel',
                    'employee_id': employee_id,
                    'company_id': company_id,
                    'start_date': start_date_str,
                    'end_date': end_date_str,
                    'total_days': total_days,
                    'working_days': working_days_count,
                    'strict_attendance': strict_attendance,
                    'file_name': f"{employee.employee_id}_Custom_Range_{start_date.strftime('%Y_%m_%d')}_to_{end_date.strftime('%Y_%m_%d')}_Report.xlsx"
                }
            )
            
            return response
            
        except Exception as e:
            return Response({"detail": str(e)}, status=status.HTTP_400_BAD_REQUEST)