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
    
    @action(detail=False, methods=['get'], url_path='employee-monthly-report')
    def employee_monthly_report(self, request):
        """Get monthly attendance report for an employee."""
        try:
            employee_id = request.query_params.get('employee_id')
            month = request.query_params.get('month')  # Format: YYYY-MM
            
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
            
            # Get employee
            try:
                employee = EmployeeBasicInformation.objects.get(employee_id=employee_id)
            except EmployeeBasicInformation.DoesNotExist:
                return Response(
                    {"detail": f"Employee with ID {employee_id} not found."},
                    status=status.HTTP_404_NOT_FOUND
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
            
            # Calculate statistics
            total_days = (end_date - start_date).days + 1
            present_days = attendance_records.filter(status='present').count()
            absent_days = attendance_records.filter(status='absent').count()
            late_days = attendance_records.filter(status='late').count()
            half_days = attendance_records.filter(status='half day').count()
            on_leave_days = attendance_records.filter(status='on leave').count()
            
            # Get detailed records
            serializer = self.get_serializer(attendance_records, many=True)
            
            # Log the report generation
            self.create_log(
                request=request,
                action='REPORT',
                model_name='AttendanceRecord',
                changes={
                    'report_type': 'monthly',
                    'employee_id': employee_id,
                    'month': month
                }
            )
            
            return Response({
                'employee_id': employee_id,
                'employee_name': employee.employee_full_name(),
                'month': month,
                'summary': {
                    'total_days': total_days,
                    'present_days': present_days,
                    'absent_days': absent_days,
                    'late_days': late_days,
                    'half_days': half_days,
                    'on_leave_days': on_leave_days,
                    'unrecorded_days': total_days - attendance_records.count()
                },
                'attendance_records': serializer.data
            })
            
        except Exception as e:
            return Response({"detail": str(e)}, status=status.HTTP_400_BAD_REQUEST)
        
    @action(detail=False, methods=['get'], url_path='employee-weekly-worked-hours')
    def employee_weekly_worked_hours(self, request):
        """Get daily worked hours for an employee for a specific week."""
        try:
            employee_id = request.query_params.get('employee_id')
            week_start = request.query_params.get('week_start') 
            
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
            
            # Get employee
            try:
                employee = EmployeeBasicInformation.objects.get(employee_id=employee_id)
            except EmployeeBasicInformation.DoesNotExist:
                return Response(
                    {"detail": f"Employee with ID {employee_id} not found."},
                    status=status.HTTP_404_NOT_FOUND
                )
            
            # Get attendance records for the week
            attendance_records = AttendanceRecord.objects.filter(
                employee=employee,
                date__gte=start_date,
                date__lte=end_date
            ).order_by('date')
            
            # Calculate daily worked hours from actual check-in/check-out times
            daily_worked_hours = []
            total_weekly_hours = 0
            
            for record in attendance_records:
                daily_hours = 0
                
                # Always calculate from check-in/check-out times if available
                if record.check_in_time and record.check_out_time:
                    time_diff = record.check_out_time - record.check_in_time
                    daily_hours = round(time_diff.total_seconds() / 3600, 2)
                
                # Only fallback to stored workhours if no check times
                elif record.workhours and record.workhours > 0:
                    daily_hours = float(record.workhours)
                
                total_weekly_hours += daily_hours
                
                daily_worked_hours.append({
                    'date': record.date.strftime('%Y-%m-%d'),
                    'day_name': record.date.strftime('%A'),
                    'daily_worked_hours': round(daily_hours, 2),
                    'status': record.status,
                    'check_in_time': record.check_in_time.strftime('%H:%M:%S') if record.check_in_time else None,
                    'check_out_time': record.check_out_time.strftime('%H:%M:%S') if record.check_out_time else None,
                    'stored_workhours': float(record.workhours) if record.workhours else 0
                })
            
            return Response({
                'employee_id': employee_id,
                'employee_name': employee.employee_full_name(),
                'week_start': start_date.strftime('%Y-%m-%d'),
                'week_end': end_date.strftime('%Y-%m-%d'),
                'daily_worked_hours': daily_worked_hours,
                'total_weekly_hours': round(total_weekly_hours, 2),
                'days_worked': len(daily_worked_hours)
            })
            
        except Exception as e:
            return Response({"detail": str(e)}, status=status.HTTP_400_BAD_REQUEST)