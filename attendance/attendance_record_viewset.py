# attendance/attendance_record_viewset.py
from rest_framework import viewsets, status
from rest_framework.decorators import action
from rest_framework.response import Response
from rest_framework.permissions import IsAuthenticated, AllowAny
from django.db import transaction
from django.utils import timezone
from django.db.models import Q
from datetime import datetime, date, timedelta
import uuid
from .models import AttendanceRecord
from .serializers import AttendanceRecordSerializer
from employee.models import EmployeeBasicInformation,EmployeeWorkSchedule
from audit.models import CRUDLog
from .biotime_service import BiotimeService
from business_company.models import Company, Holiday
from django.db.models import Sum, Avg, Count

class AttendanceRecordViewSet(viewsets.ModelViewSet):
    """
    ViewSet for managing attendance records with both manual and automated.
    """
    queryset = AttendanceRecord.objects.all()
    serializer_class = AttendanceRecordSerializer
    permission_classes = [AllowAny] 
    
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
            if employee_id:
                queryset = queryset.filter(employee__employee_id=employee_id)
            if department_id:
                queryset = queryset.filter(employee__employee_department__id=department_id)
            if status_filter:
                queryset = queryset.filter(status=status_filter)
            
            # Order by check-in time
            queryset = queryset.order_by('check_in_time')
            
            serializer = self.get_serializer(queryset, many=True)

            is_holiday = False
            holiday_name = None

            if company_id:
                try:
                    company = Company.objects.get(id=company_id)
                    is_holiday = Holiday.is_date_off(company, target_date)
                    if is_holiday:
                        # Try to get holiday name
                        holiday = Holiday.objects.filter(
                            company_id=company_id
                        ).filter(
                            Q(date=target_date) | 
                            Q(date__lte=target_date, end_date__gte=target_date) |
                            Q(is_recurring_monthly=True, date__day=target_date.day) |
                            Q(is_recurring_yearly=True, date__day=target_date.day, date__month=target_date.month)
                        ).first()
                        if holiday:
                            holiday_name = holiday.name
                except:
                    pass
            
            # Log the read action
            self.create_log(
                request=request,
                action='READ',
                model_name='AttendanceRecord',
                changes={'query_params': request.query_params.dict()}
            )
            
            return Response({
                'date': date_str,
                'is_holiday': is_holiday,
                'holiday_name': holiday_name,
                'total_records': queryset.count(),
                'attendance_records': serializer.data
            })
            
        except Exception as e:
            return Response({"detail": str(e)}, status=status.HTTP_400_BAD_REQUEST)
    
    @action(detail=False, methods=['POST'], url_path='manual-attendance',url_name='manual-attendance')
    def create_manual_attendance(self, request):
        """Create or update manual attendance for an employee."""
        try:
            employee_id = request.data.get('employee_id')
            date_str = request.data.get('date')
            check_in_time = request.data.get('check_in_time')
            check_out_time = request.data.get('check_out_time')
            _status = request.data.get('status', 'present')
            check_in_method = request.data.get('check_in_method','biometric')
            check_out_method = request.data.get('check_out_method','biometric')
            check_in_location = request.data.get('check_in_location','Manual Entry')
            check_out_location = request.data.get('check_out_location','Manual Entry')
            notes = request.data.get('notes', '')
            
            if not employee_id:
                return Response({'error':'Employee ID is required'},status=status.HTTP_400_BAD_REQUEST)
            if not check_in_time:
                return Response({'error':'Check-in time is required'},status=status.HTTP_400_BAD_REQUEST)
            if not check_in_location:
                return Response({'error':'Check-in location is required'},status=status.HTTP_400_BAD_REQUEST)
            if not check_out_location:
                return Response({'error':'Check-out location is required'},status=status.HTTP_400_BAD_REQUEST)
            
            try:
                attendance_date = datetime.strptime(date_str, '%Y-%m-%d').date()
            except ValueError:
                return Response(
                    {"error": "Invalid date format. Use YYYY-MM-DD."},
                    status=status.HTTP_400_BAD_REQUEST
                )
            
            try:
                check_in_datetime = datetime.strptime(check_in_time, '%Y-%m-%d %H:%M:%S')
                if check_out_time:
                    check_out_datetime = datetime.strptime(check_out_time, '%Y-%m-%d %H:%M:%S')
            except ValueError:
                return Response(
                    {"error": "Invalid datetime format. Use YYYY-MM-DD HH:MM:SS."},
                    status=status.HTTP_400_BAD_REQUEST
                )

            if check_out_time:
                if check_in_datetime >= check_out_datetime:
                    return Response(
                        {'error':'Check-out time must be after check-in time'}, 
                        status=status.HTTP_400_BAD_REQUEST
                    )

            try:
                employee = EmployeeBasicInformation.objects.get(employee_id=employee_id)
            except EmployeeBasicInformation.DoesNotExist:
                return Response(
                    {'detail': f"Employee with ID: {employee_id} not found."},
                    status=status.HTTP_404_NOT_FOUND
                )

            overtime_hours = 0
            working_hours = 0
            if check_out_time:
                #calculating working hours only
                time_diff = check_out_datetime - check_in_datetime
                total_minutes = int(time_diff.total_seconds() / 60)

                try:
                    work_schedule = EmployeeWorkSchedule.objects.get(
                        employee=employee,
                        is_current=True,
                        effective_from__lte=attendance_date,
                        effective_to__gte=attendance_date
                    )
                    work_shift = work_schedule.workshift

                    shift_start = datetime.combine(attendance_date, work_shift.start_time)
                    shift_end = datetime.combine(attendance_date, work_shift.end_time)

                    if work_shift.is_night_shift and work_shift.end_time <= work_shift.start_time:
                        shift_end = shift_end + timedelta(days=1)

                    standard_shift_duration = (shift_end - shift_start).total_seconds() / 60
                    standard_work_minutes = int(standard_shift_duration - work_shift.break_duration_minutes)

                    break_minutes = 0
                    break_minutes = work_shift.break_duration_minutes
                    net_working_minutes = max(0, total_minutes - break_minutes)
                    overtime_minutes = max(0, net_working_minutes - standard_work_minutes)

                    overtime_hours = overtime_minutes // 60
                    working_hours = net_working_minutes // 60
                except:
                    pass

            with transaction.atomic():
                # Check if attendance record already exists
                attendance_record, created = AttendanceRecord.objects.update_or_create(
                    employee=employee,
                    date=attendance_date,
                    defaults={
                        'check_in_time': check_in_datetime,
                        'check_out_time': check_out_datetime if check_out_time else None,
                        'status': _status,
                        'check_in_method': check_in_method,
                        'check_out_method': check_out_method if check_out_time else None,
                        'check_in_location': check_in_location,
                        'check_out_location': check_out_location,
                        'is_regularized': True, #not sure
                        'notes': f"Manual entry: {notes}" if notes else "Manual entry",
                        'workhours':working_hours,
                        'overtime_hours':overtime_hours,
                    }
                )
                
                # Log the action
                self.create_log(
                    request=request,
                    action='CREATE' if created else 'UPDATE',
                    model_name='AttendanceRecord',
                    record_id=attendance_record.id,
                    changes={
                        'manual_entry': True,
                        'employee_id': employee_id,
                        'date': date_str,
                        'created': created
                    }
                )
                
                serializer = self.get_serializer(attendance_record)
                return Response(
                    {
                        'message': f"Attendance {'created' if created else 'updated'} successfully.",
                        'attendance_record': serializer.data
                    },
                    status=status.HTTP_201_CREATED if created else status.HTTP_200_OK
                )
                
        except Exception as e:
            return Response({"detail": str(e)}, status=status.HTTP_400_BAD_REQUEST)
    
    @action(detail=False, methods=['POST'], url_path='bulk-manual-attendance')
    def create_bulk_manual_attendance(self, request):
        """Create manual attendance for multiple employees."""
        try:
            attendance_records = request.data.get('attendance_records', [])
            
            if not attendance_records:
                return Response(
                    {"detail": "No attendance records provided."},
                    status=status.HTTP_400_BAD_REQUEST
                )
            
            created_records = []
            updated_records = []
            errors = []
            
            with transaction.atomic():
                for record_data in attendance_records:
                    try:
                        employee_id = record_data.get('employee_id')
                        date_str = record_data.get('date')
                        
                        employee = EmployeeBasicInformation.objects.get(employee_id=employee_id)
                        attendance_date = datetime.strptime(date_str, '%Y-%m-%d').date()
                        
                        check_in_datetime = datetime.strptime(
                            f"{date_str} {record_data.get('check_in_time')}", 
                            '%Y-%m-%d %H:%M:%S'
                        )
                        
                        check_out_datetime = None
                        if record_data.get('check_out_time'):
                            check_out_datetime = datetime.strptime(
                                f"{date_str} {record_data.get('check_out_time')}", 
                                '%Y-%m-%d %H:%M:%S'
                            )

                        overtime_hours = 0
                        working_hours = 0
                        if check_out_datetime:
                            #calculating working hours only
                            time_diff = check_out_datetime - check_in_datetime
                            total_minutes = int(time_diff.total_seconds() / 60)

                            try:
                                work_schedule = EmployeeWorkSchedule.objects.get(
                                    employee=employee,
                                    is_current=True,
                                    effective_from__lte=attendance_date,
                                    effective_to__gte=attendance_date
                                )
                                work_shift = work_schedule.workshift

                                shift_start = datetime.combine(attendance_date, work_shift.start_time)
                                shift_end = datetime.combine(attendance_date, work_shift.end_time)

                                if work_shift.is_night_shift and work_shift.end_time <= work_shift.start_time:
                                    shift_end = shift_end + timedelta(days=1)

                                standard_shift_duration = (shift_end - shift_start).total_seconds() / 60
                                standard_work_minutes = int(standard_shift_duration - work_shift.break_duration_minutes)

                                break_minutes = 0
                                break_minutes = work_shift.break_duration_minutes
                                net_working_minutes = max(0, total_minutes - break_minutes)
                                overtime_minutes = max(0, net_working_minutes - standard_work_minutes)

                                overtime_hours = overtime_minutes // 60
                                working_hours = net_working_minutes // 60
                            except:
                                pass
                        
                        attendance_record, created = AttendanceRecord.objects.update_or_create(
                            employee=employee,
                            date=attendance_date,
                            defaults={
                                'check_in_time': check_in_datetime,
                                'check_out_time': check_out_datetime,
                                'status': record_data.get('status', 'present'),
                                'check_in_method': record_data.get('check_in_method', 'biometric'),
                                'check_out_method': 'Manual' if check_out_datetime else None,
                                'check_in_location': record_data.get('check_in_location', 'Manual Entry'),
                                'check_out_location': 'Manual Entry',
                                'is_regularized': True,
                                'notes': record_data.get('notes', 'Bulk manual entry'),
                                'workhours':working_hours,
                                'overtime_hours':overtime_hours,
                            }
                        )
                        
                        if created:
                            created_records.append(employee_id)
                        else:
                            updated_records.append(employee_id)
                            
                    except Exception as e:
                        errors.append({
                            'employee_id': record_data.get('employee_id'),
                            'error': str(e)
                        })
                
                # Log the bulk action
                self.create_log(
                    request=request,
                    action='CREATE',
                    model_name='AttendanceRecord',
                    changes={
                        'created_count': len(created_records),
                        'updated_count': len(updated_records),
                        'error_count': len(errors)
                    }
                )
            
            return Response({
                'created': created_records,
                'updated': updated_records,
                'errors': errors,
                'summary': {
                    'total_processed': len(attendance_records),
                    'created_count': len(created_records),
                    'updated_count': len(updated_records),
                    'error_count': len(errors)
                }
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
            
            serializer = self.get_serializer(attendance_record)
            return Response(serializer.data)
            
        except Exception as e:
            return Response({"detail": str(e)}, status=status.HTTP_400_BAD_REQUEST)
    
    @action(detail=False, methods=['GET'], url_path='employee-monthly-report')
    def employee_monthly_report(self, request):
        """Get detailed monthly attendance report for an employee."""
        try:
            employee_id = request.query_params.get('employee_id')
            month = request.query_params.get('month')  # Format: YYYY-MM
            strict_attendance = request.query_params.get('strict_attendance', 'false').lower() == 'true'
            
            if not all([employee_id, month]):
                return Response(
                    {"detail": "employee_id and month are required."},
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
            
            # Get company for holiday checking
            company = employee.employee_company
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
            biotime_service = None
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
                
                # Check if it's a weekend (Saturday=5, Sunday=6)
                is_weekend = current_date.weekday() >= 4
                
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
                                'department_name': employee.employee_department.department_name if employee.employee_department else 'N/A',
                                'date': current_date.strftime('%Y-%m-%d'),
                                'weekday': weekday,
                                'clock_in': attendance_record.check_in_time.strftime('%H:%M:%S') if attendance_record.check_in_time else '--:--:--',
                                'clock_out': attendance_record.check_out_time.strftime('%H:%M:%S') if attendance_record.check_out_time else '--:--:--',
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
                                'department_name': employee.employee_department.department_name if employee.employee_department else 'N/A',
                                'date': current_date.strftime('%Y-%m-%d'),
                                'weekday': weekday,
                                'clock_in': attendance_record.check_in_time.strftime('%H:%M:%S') if attendance_record.check_in_time else '--:--:--',
                                'clock_out': attendance_record.check_out_time.strftime('%H:%M:%S') if attendance_record.check_out_time else '--:--:--',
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
                            'department_name': employee.employee_department.department_name if employee.employee_department else 'N/A',
                            'date': current_date.strftime('%Y-%m-%d'),
                            'weekday': weekday,
                            'clock_in': attendance_record.check_in_time.strftime('%H:%M:%S') if attendance_record.check_in_time else '--:--:--',
                            'clock_out': attendance_record.check_out_time.strftime('%H:%M:%S') if attendance_record.check_out_time else '--:--:--',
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
                        'department_name': employee.employee_department.department_name if employee.employee_department else 'N/A',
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
                    'department': employee.employee_department.department_name if employee.employee_department else 'N/A',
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
                    'non_working_days': weekends + holidays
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
                    'non_working_days': weekends + holidays,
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
            strict_attendance = request.query_params.get('strict_attendance', 'true').lower() == 'true'
            
            if not all([employee_id, week_start]):
                return Response(
                    {"detail": "employee_id and week_start are required."},
                    status=status.HTTP_400_BAD_REQUEST
                )
            
            # Parse week start date
            try:
                start_date = datetime.strptime(week_start, '%Y-%m-%d').date()
                end_date = start_date + timedelta(days=6)
            except ValueError:
                return Response(
                    {"detail": "Invalid week_start format. Use YYYY-MM-DD."},
                    status=status.HTTP_400_BAD_REQUEST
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
            
            # Get company for biotime service
            company = employee.employee_company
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
            
            # Process each day of the week
            daily_records = []
            total_weekly_hours = 0
            total_regular_hours = 0
            total_overtime_hours = 0
            
            current_date = start_date
            while current_date <= end_date:
                # Find attendance record for this date
                attendance_record = attendance_records.filter(date=current_date).first()
                
                # Get weekday name
                weekday = current_date.strftime('%A')
                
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
                        'clock_in': attendance_record.check_in_time.strftime('%H:%M:%S') if attendance_record.check_in_time else '--:--:--',
                        'clock_out': attendance_record.check_out_time.strftime('%H:%M:%S') if attendance_record.check_out_time else '--:--:--',
                        'total_worked_hours': f"{daily_hours:.2f}",
                        'regular_hours': f"{regular_hours:.2f}",
                        'overtime_hours': f"{overtime_hours:.2f}",
                        'status': attendance_record.status,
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
                        'total_worked_hours': '0.00',
                        'regular_hours': '0.00',
                        'overtime_hours': '0.00',
                        'status': 'no_record',
                        'notes': 'No attendance record',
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
            
            # Log the report generation
            self.create_log(
                request=request,
                action='REPORT',
                model_name='AttendanceRecord',
                changes={
                    'report_type': 'weekly_attendance',
                    'employee_id': employee_id,
                    'week_start': week_start,
                    'week_end': end_date.strftime('%Y-%m-%d'),
                    'strict_attendance': strict_attendance,
                    'total_records': len(daily_records),
                    'days_worked': present_days
                }
            )
            
            response_data = {
                'strict_attendance_mode': strict_attendance,
                'employee_info': {
                    'employee_id': employee.employee_id,
                    'full_name': employee.employee_full_name(),
                    'first_name': employee.employee_first_name,
                    'last_name': employee.employee_last_name,
                    'department': employee.employee_department.department_name if employee.employee_department else 'N/A',
                    'company': company.name if company else 'N/A'
                },
                'report_period': {
                    'week_start': start_date.strftime('%Y-%m-%d'),
                    'week_end': end_date.strftime('%Y-%m-%d'),
                    'total_days': 7
                },
                'summary': {
                    'total_days': 7,
                    'present_days': present_days,
                    'absent_days': absent_days,
                    'late_days': late_days,
                    'half_days': half_days,
                    'on_leave_days': on_leave_days,
                    'no_record_days': 7 - attendance_records.count()
                },
                'time_summary': {
                    'total_worked_hours': f"{total_weekly_hours:.2f}",
                    'total_regular_hours': f"{total_regular_hours:.2f}",
                    'total_overtime_hours': f"{total_overtime_hours:.2f}",
                    'average_daily_hours': f"{total_weekly_hours / 7:.2f}"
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
            strict_attendance = request.query_params.get('strict_attendance', 'true').lower() == 'true'
            
            if not all([employee_id, report_date]):
                return Response(
                    {"detail": "employee_id and date are required."},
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
            
            # Get company for biotime service
            company = employee.employee_company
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
                    'department': employee.employee_department.department_name if employee.employee_department else 'N/A',
                    'company': company.name if company else 'N/A'
                },
                'report_date': {
                    'date': target_date.strftime('%Y-%m-%d'),
                    'weekday': target_date.strftime('%A')
                },
                'attendance_data': {
                    'clock_in': attendance_record.check_in_time.strftime('%H:%M:%S') if attendance_record and attendance_record.check_in_time else '--:--:--',
                    'clock_out': attendance_record.check_out_time.strftime('%H:%M:%S') if attendance_record and attendance_record.check_out_time else '--:--:--',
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