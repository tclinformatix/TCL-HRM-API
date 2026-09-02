# attendance/attendance_record_viewset.py
from datetime import datetime
from rest_framework import viewsets, status
from rest_framework.decorators import action
from rest_framework.response import Response
from rest_framework.permissions import IsAuthenticated
from django.utils import timezone
from django.db.models import Q
from datetime import datetime, date, timedelta
import logging
import uuid
from ..models import AttendanceRecord,AttendanceSettings, AttendanceRegularizationRequest
from attendance.audit_snapshot import attendance_snapshot
from employee.models import EmployeeBasicInformation,EmployeeWorkSchedule
from audit.models import CRUDLog
from ..biotime_service import BiotimeService
from business_company.models import Company, Holiday,CompanyDepartment,CompanyLocation
import pytz
from django.http import HttpResponse
import os
from notification.utils.service import notification_service
from datetime import timedelta
from system_manager.utils.private_user_data import PrivateUserData
from reportlab.lib.pagesizes import A4
from reportlab.platypus import SimpleDocTemplate, Table, TableStyle, Paragraph, Spacer, PageBreak
from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
from io import BytesIO
from reportlab.lib import colors
from django.db import models
from reportlab.platypus import Image, Spacer, Paragraph
from reportlab.lib.units import inch
import calendar
from ..attendance_lock import AttendanceLock
from attendance.utils.utils_holiday.utils_employee_specific_holiday import EmployeeSpecificHolidayUtil
from attendance.tasks import sync_biotime
from attendance.utils.utils_attendance_record_export.utils_export_attendance_record import ExportAttendanceRecordUtils
from system_manager.utils.numbered_canvas import NumberedCanvas
from attendance.tasks import sync_biotime, generate_company_monthly_excel_report
from django.conf import settings
from system_manager.utils.export import Export
from ..utils.utils_attendance_record.utils_attendance_record import AttendanceRecordUtil
from system_manager.utils.error_handler import flatten_error
from ..serializers.attendance_record_serializer import AttendanceRecordSerializer
from system_manager.utils.audit_history_utils import get_instance_history,get_model_history
from manage_permissions.manage_permission_decorators import require_permission

WEEKLY_HOLIDAYS = 'Weekly Holidays'

logger = logging.getLogger(__name__)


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
        holidays = company.holidays.get(name=WEEKLY_HOLIDAYS, is_recurring_weekly=True)
        holidays = holidays.non_working_days.split(',') if "," in holidays.non_working_days else [holidays.non_working_days]
        
        return holidays

    @require_permission(['record-attendance'],['audit-view'])
    @action(detail=True, methods=['get'],url_path='history')
    def get_history(self,request,pk=None):
        try:
            history = get_instance_history(model_name='AttendanceRecord',record_id=pk,label='Attendance Record')
            return Response(history, status=status.HTTP_200_OK)
        except Exception as e:
            return Response({"error": f"{flatten_error(e)}"},status=status.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_permission(['record-attendance'],['audit-view-model'])
    @action(detail=False, methods=['get'],url_path='model-history')
    def get_model_history(self, request):
        try:
            from attendance.models import AttendanceRecord
            history = get_model_history(AttendanceRecord,request)
            return Response(history, status=status.HTTP_200_OK)
        except Exception as e:
            return Response(
                {'error': f"Error fetching attendance record model history: {flatten_error(e)}"},
                status=status.HTTP_400_BAD_REQUEST
            )
    
    @require_permission(['record-attendance'],['view'])
    @action(detail=False, methods=['GET'], url_path='utils',url_name='utils')
    def utils(self,request):
        try:
            attendance_record = AttendanceRecordUtil(request)
            return Response(attendance_record.utility_information(),status=status.HTTP_200_OK)
        except Exception as e:
            return Response({"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST)
        
    @require_permission(['record-attendance'],['view'])
    @action(detail=False, methods=['GET'], url_path='list-attendance-records',url_name='list-attendance-records')
    def list_attendance_records(self,request):
        try:
            attendance_record = AttendanceRecordUtil(request)
            return Response(attendance_record.fetch_attendance_records(),status=status.HTTP_200_OK)
        except Exception as e:
            return Response({"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST)

    @require_permission(['record-attendance'],['view'])
    @action(detail=True, methods=['GET'], url_path='detail',url_name='detail')
    def attendance_record_details(self, request,pk=None):
        try:
            attendance_record = AttendanceRecordUtil(request)
            return Response(attendance_record.fetch_attendnace_record_detail(pk), status=status.HTTP_200_OK)
        except Exception as e:
            return Response({"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST)

    # TODO: Remove to regularization
    @require_permission(['attendance-regularization-request'],['view'])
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
            location_id = request.query_params.get('location_id',None)
            location = None
            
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
            queryset = AttendanceRecord.objects.select_related('employee').filter(date=target_date)
            
            # Apply filters
            if company_id:
                queryset = queryset.filter(employee__employee_company__id=company_id)
            if employee_id:
                queryset = queryset.filter(employee__employee_id=employee_id)
            if department_id:
                queryset = queryset.filter(employee__employee_department__id=department_id)
            if status_filter:
                queryset = queryset.filter(status=status_filter)
            if location_id:
                location = CompanyLocation.objects.filter(pk=location_id).first()
            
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
                    is_holiday = Holiday.is_date_off(company, target_date,location)
                    if is_holiday:
                        # Try to get holiday details
                        from django.db.models import Q
                        if location:
                            location_filter = Q(location=location)
                        else:
                            location_filter = Q(location__isnull=True)
                        holiday = Holiday.objects.filter(
                            Q(company=company) & location_filter &
                            (Q(date=target_date, end_date__isnull=True) | 
                            Q(date__lte=target_date, end_date__gte=target_date) |
                            Q(is_recurring_monthly=True, date__day=target_date.day) |
                            Q(is_recurring_yearly=True, date__day=target_date.day, date__month=target_date.month)
                        )).first()
                        
                        # If not found, check weekly recurring holidays
                        if not holiday:
                            holiday = Holiday.objects.filter(
                                company=company,
                                is_recurring_weekly=True,
                            ).filter(location_filter).first()
                        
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

    
    @require_permission(['record-attendance'],['lock_unlock_attendance'])
    @action(detail=False, methods=['PATCH'], url_path='lock-attendance')
    def lock_attendance(self,request):
        try:
            company_id = request.data.get('company_id')
            start_date = request.data.get('start_date')
            end_date = request.data.get('end_date')

            if not company_id or not start_date or not end_date:
                return Response({'error': 'company_id, start_date and end_date are required'},status=status.HTTP_400_BAD_REQUEST)

            company = Company.objects.get(pk=company_id)
            start_date = datetime.strptime(start_date, "%Y-%m-%d").date()
            end_date = datetime.strptime(end_date, "%Y-%m-%d").date()

            updated_count = AttendanceLock.lock_specific_period(company, start_date, end_date, request.user)
            return Response({'success':f"{updated_count}"},status=status.HTTP_200_OK)
        except Exception as e:
            return Response({'error':flatten_error(e)},status=status.HTTP_400_BAD_REQUEST)
        
    @require_permission(['record-attendance'],['lock_unlock_attendance'])
    @action(detail=False, methods=['PATCH'], url_path='unlock-attendance')
    def unlock_attendance(self,request):
        try:

            company_id = request.data.get('company_id')
            start_date = request.data.get('start_date')
            end_date = request.data.get('end_date')

            if not company_id or not start_date or not end_date:
                return Response({'error': 'company_id, start_date and end_date are required'},status=status.HTTP_400_BAD_REQUEST)
            
            company = Company.objects.get(pk=company_id)
            start_date = datetime.strptime(start_date, "%Y-%m-%d").date()
            end_date = datetime.strptime(end_date, "%Y-%m-%d").date()
            if start_date > end_date:
                return Response({'error': 'start_date cannot be greater than end_date'},
                                status=status.HTTP_400_BAD_REQUEST)

            updated_count = AttendanceLock.unlock_period(company, start_date, end_date, request.user)
            return Response({'success':f"{updated_count}"},status=status.HTTP_200_OK)
        except Exception as e:
            return Response({'error':'Error unlocking attendance'},status=status.HTTP_400_BAD_REQUEST)
    
    @require_permission(['record-attendance'],['update'])
    @action(detail=False, methods=['POST'], url_path='sync-biotime')
    def sync_from_biotime(self, request):
        """Manually trigger sync from BioTime for a specific date."""
        try:
            start_date_str = request.data.get('start_date')
            end_date_str = request.data.get('end_date')
            company_id = request.data.get('company_id',None)
            location_id = request.data.get('location_id',None)

            if not company_id:
                return Response({"error": "Company ID is required"},status=status.HTTP_400_BAD_REQUEST)
            if not start_date_str:
                return Response({"error": "Start Date is required."},status=status.HTTP_400_BAD_REQUEST)
            if not end_date_str:
                return Response({"error": "End Date is required."},status=status.HTTP_400_BAD_REQUEST)
            
            sync_by = str(request.user.username)
            sync_biotime.delay(company_id,start_date_str,end_date_str,location_id,sync_by)

            message = f"Sync in Process. You will be notified when it is completed."
            self.create_log(
                request=request,
                action='SYNC',
                model_name='AttendanceRecord',
                changes={
                    'source': 'biotime',
                    'start_date': start_date_str,
                    'end_date':end_date_str,
                    'sync_by':sync_by,
                    'company_id': company_id,
                }
            )
            return Response({'success':message},status=status.HTTP_200_OK)
            
        except Exception as e:
            return Response({"detail": str(e)}, status=status.HTTP_400_BAD_REQUEST)
    
    # TODO: remove
    @require_permission(['record-attendance'],['update'])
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
            
            if attendance_record.is_regularized:
                return Response(
                    {"detail": "This attendance record was set manually and cannot be changed here. "
                               "Edit it through manual attendance instead."},
                    status=status.HTTP_409_CONFLICT
                )

            # Store original state
            original_status = attendance_record.status
            original_values = attendance_snapshot(attendance_record)

            # Update status
            attendance_record.status = new_status
            if notes:
                existing_notes = attendance_record.notes or ''
                attendance_record.notes = f"{existing_notes}\nStatus updated: {notes}".strip()
            attendance_record.updated_by = request.user
            # This is a deliberate human decision, so it has to be protected from the
            # sync like any other manual entry - without this the next BioTime run
            # simply overwrites it.
            attendance_record.is_regularized = True
            attendance_record.save()

            # Log the update
            self.create_log(
                request=request,
                action='UPDATE',
                model_name='AttendanceRecord',
                record_id=attendance_record.id,
                changes={
                    'action': 'STATUS_UPDATE',
                    'field': 'status',
                    'before': original_status,
                    'after': new_status,
                    'notes': notes,
                    'original_values': original_values,
                    'new_values': attendance_snapshot(attendance_record)
                }
            )
            serializer = self.get_serializer(attendance_record)

            # Notifying the employee must never fail the update that already committed.
            try:
                link = notification_service.generate_link('dashboards/my-attendance-report')
                notification = notification_service.create_notification(
                    title="Attendance Status Updated",
                    description=(
                        f"Your attendance status, for the date - {attendance_record.date}, "
                        f"has been updated from {original_status} to {new_status}"
                    ),
                    link=link,
                    company=attendance_record.employee.employee_company,
                )
                notification_service.send_to_user(notification, attendance_record.employee.employee_id)
            except Exception:
                logger.exception(
                    "Attendance status updated for record %s but the employee notification failed",
                    attendance_record.id,
                )

            return Response(serializer.data)
            
        except Exception as e:
            return Response({"detail": str(e)}, status=status.HTTP_400_BAD_REQUEST)
    
    @require_permission(['record-attendance','hr-dashboard','employee-list'],['view','export'])
    @action(detail=False, methods=['GET'], url_path='employee-monthly-report')
    def employee_monthly_report(self, request):
        """Get detailed monthly attendance report for an employee."""
        return self._employee_monthly_report(request)

    def _employee_monthly_report(self, request):
        """Inner logic for the employee monthly attendance report (reusable)."""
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
            
            total_late_minutes = attendance_records.aggregate(
                total_late=models.Sum('late_minutes')
            )['total_late'] or 0
            total_late_hours = round(total_late_minutes / 60, 2)

            late_days_count = attendance_records.filter(late_minutes__gt=0).count()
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
                location = employee.employee_working_location
                employee_specific_holiday = EmployeeSpecificHolidayUtil.employee_has_specific_holiday(employee,current_date)
                is_holiday = Holiday.is_date_off(company, current_date,location) or employee_specific_holiday
                
                # Get holiday details if it's a holiday
                holiday_info = None
                if is_holiday:
                    # Find the specific holiday record
                    holiday_record = Holiday.objects.filter(
                        company=company,
                        location=location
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
                        holiday_record = Holiday.objects.filter(
                            company=company,
                            is_recurring_weekly=True,
                            location=location
                        ).first()
                    
                    if holiday_record:
                        holiday_type =  'weekly' if (holiday_record.is_recurring_weekly or employee_specific_holiday) else \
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
                                'late_minutes': attendance_record.late_minutes or 0, 
                                'status': attendance_record.status.capitalize(),
                                'is_weekend': is_weekend,
                                'is_holiday': is_holiday,
                                'is_non_working_day': is_non_working_day,
                                'holiday_info': holiday_info,
                                'notes': AttendanceRecordViewSet.format_attendance_notes(attendance_record) or '',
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
                                'late_minutes': attendance_record.late_minutes or 0, 
                                'status': attendance_record.status.capitalize(),
                                'is_weekend': is_weekend,
                                'is_holiday': is_holiday,
                                'is_non_working_day': is_non_working_day,
                                'holiday_info': holiday_info,
                                'notes': AttendanceRecordViewSet.format_attendance_notes(attendance_record) or '',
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
                            'late_minutes': attendance_record.late_minutes or 0, 
                            'status': attendance_record.status.capitalize(),
                            'is_weekend': is_weekend,
                            'is_holiday': is_holiday,
                            'is_non_working_day': is_non_working_day,
                            'holiday_info': holiday_info,
                            'notes': AttendanceRecordViewSet.format_attendance_notes(attendance_record) or '',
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
                        'late_minutes': 0,  # ADD THIS LINE
                        'late_hours': 0.00,  # ADD THIS LINE
                        'late_display': 'No record',  # ADD THIS LINE
                        'status': 'Holiday' if is_holiday else ('Weekend' if is_weekend else 'No Record'),
                        'is_weekend': is_weekend,
                        'is_holiday': is_holiday,
                        'is_non_working_day': is_non_working_day,
                        'holiday_info': holiday_info,
                        'notes': holiday_info['name'] if holiday_info else ('Weekend' if is_weekend else 'No Record'),
                        'check_in_location': 'N/A',
                        'check_out_location': 'N/A'
                    }

                    if strict_attendance:
                        base_record.update({
                            'all_punches': [],
                            'total_punches': 0
                        })

                    record_data = base_record

                record_data['leave_details'] = self.get_leave_details_for(employee, current_date)
                record_data['regularization_details'] = self.get_regularization_details_for(employee, current_date)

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
            half_days = attendance_records.filter(status='half_day').count()
            on_leave_days = attendance_records.filter(status='on_leave').count()
            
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
                    'total_late_hours': f"{total_late_hours:.2f}",
                    'late_days_count': late_days_count,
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
        
    @require_permission(['analytics'],['view'])
    @action(detail=False, methods=['GET'], url_path='my-monthly-report')
    def my_monthly_report(self, request):
        try:
            month = request.query_params.get('month')  # Format: YYYY-MM

            employee_id = request.user.employee_profile.employee_id
            company_id = request.user.employee_profile.employee_company.pk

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
            
            total_late_minutes = attendance_records.aggregate(
                total_late=models.Sum('late_minutes')
            )['total_late'] or 0
            total_late_hours = round(total_late_minutes / 60, 2)

            late_days_count = attendance_records.filter(late_minutes__gt=0).count()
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
                location = employee.employee_working_location
                employee_specific_holiday = EmployeeSpecificHolidayUtil.employee_has_specific_holiday(employee,current_date)
                is_holiday = Holiday.is_date_off(company, current_date,location) or employee_specific_holiday
                
                # Get holiday details if it's a holiday
                holiday_info = None
                if is_holiday:
                    # Find the specific holiday record
                    from django.db.models import Q
                    holiday_record = Holiday.objects.filter(
                        company=company,
                        location=location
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
                        holiday_record = Holiday.objects.filter(
                            company=company,
                            is_recurring_weekly=True,
                            location=location
                        ).first()
                    
                    if holiday_record:
                        holiday_type = 'weekly' if (holiday_record.is_recurring_weekly or employee_specific_holiday) else \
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
                                'late_minutes': attendance_record.late_minutes or 0, 
                                'status': attendance_record.status,
                                'is_weekend': is_weekend,
                                'is_holiday': is_holiday,
                                'is_non_working_day': is_non_working_day,
                                'holiday_info': holiday_info,
                                'notes': AttendanceRecordViewSet.format_attendance_notes(attendance_record) or '',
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
                                'late_minutes': attendance_record.late_minutes or 0, 
                                'status': attendance_record.status,
                                'is_weekend': is_weekend,
                                'is_holiday': is_holiday,
                                'is_non_working_day': is_non_working_day,
                                'holiday_info': holiday_info,
                                'notes': AttendanceRecordViewSet.format_attendance_notes(attendance_record) or '',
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
                            'late_minutes': attendance_record.late_minutes or 0, 
                            'status': attendance_record.status,
                            'is_weekend': is_weekend,
                            'is_holiday': is_holiday,
                            'is_non_working_day': is_non_working_day,
                            'holiday_info': holiday_info,
                            'notes': AttendanceRecordViewSet.format_attendance_notes(attendance_record) or '',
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
                        'late_minutes': 0,  
                        'late_hours': 0.00, 
                        'late_display': 'No record', 
                        'status': 'holiday' if is_holiday else ('weekend' if is_weekend else 'no record'),
                        'is_weekend': is_weekend,
                        'is_holiday': is_holiday,
                        'is_non_working_day': is_non_working_day,
                        'holiday_info': holiday_info,
                        'notes': holiday_info['name'] if holiday_info else ('Weekend' if is_weekend else 'No Record'),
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
            half_days = attendance_records.filter(status='half_day').count()
            on_leave_days = attendance_records.filter(status='on_leave').count()
            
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
                    'total_late_hours': f"{total_late_hours:.2f}",
                    'late_days_count': late_days_count,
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
        
    
    @require_permission(['record-attendance','hr-dashboard','employee-list'],['view','export'])
    @action(detail=False, methods=['GET'], url_path='employee-weekly-report')
    def employee_weekly_report(self, request):
        """Get weekly attendance report for an employee."""
        return self._employee_weekly_report(request)

    def _employee_weekly_report(self, request):
        """Inner logic for the employee weekly attendance report (reusable)."""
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

            total_late_minutes = attendance_records.aggregate(
                total_late=models.Sum('late_minutes')
            )['total_late'] or 0
            total_late_hours = round(total_late_minutes / 60, 2)

            late_days_count = attendance_records.filter(late_minutes__gt=0).count()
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
                location = employee.employee_working_location
                employee_specific_holiday = EmployeeSpecificHolidayUtil.employee_has_specific_holiday(employee,current_date)
                is_holiday = Holiday.is_date_off(company, current_date,location) or employee_specific_holiday
                
                # Get holiday details if it's a holiday
                holiday_info = None
                if is_holiday:
                    # Find the specific holiday record
                    holiday_record = Holiday.objects.filter(
                        company=company,
                        location=location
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
                        holiday_record = Holiday.objects.filter(
                            company=company,
                            is_recurring_weekly=True,
                            location=location
                        ).first()
                    
                    if holiday_record:
                        holiday_type = 'weekly' if (holiday_record.is_recurring_weekly or employee_specific_holiday) else \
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
                        'late_minutes':attendance_record.late_minutes or 0,
                        'status': attendance_record.status.capitalize(),
                        'is_weekend': is_weekend,
                        'is_holiday': is_holiday,
                        'is_non_working_day': is_non_working_day,
                        'holiday_info': holiday_info,
                        'notes': AttendanceRecordViewSet.format_attendance_notes(attendance_record) or '',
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
                        'late_minutes':'0.00',
                        'status': 'Holiday' if is_holiday else ('Weekend' if is_weekend else 'No Record'),
                        'is_weekend': is_weekend,
                        'is_holiday': is_holiday,
                        'is_non_working_day': is_non_working_day,
                        'holiday_info': holiday_info,
                        'notes': holiday_info['name'] if holiday_info else ('Weekend' if is_weekend else 'No Record'),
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

                daily_record['leave_details'] = self.get_leave_details_for(employee, current_date)
                daily_record['regularization_details'] = self.get_regularization_details_for(employee, current_date)

                daily_records.append(daily_record)
                current_date += timedelta(days=1)
            
            # Calculate summary statistics
            present_days = attendance_records.filter(status='present').count()
            absent_days = attendance_records.filter(status='absent').count()
            late_days = attendance_records.filter(status='late').count()
            half_days = attendance_records.filter(status='half_day').count()
            on_leave_days = attendance_records.filter(status='on_leave').count()
            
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
                    'total_late_hours': f"{total_late_hours:.2f}",
                    'late_days_count': late_days_count,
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
        
    @require_permission(['analytics'],['view'])
    @action(detail=False, methods=['GET'], url_path='my-weekly-report')
    def my_weekly_report(self, request):
        try:
            week_start = request.query_params.get('date')  # Format: YYYY-MM-DD
            
            employee_id = request.user.employee_profile.employee_id
            company_id = request.user.employee_profile.employee_company.pk
            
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

            total_late_minutes = attendance_records.aggregate(
                total_late=models.Sum('late_minutes')
            )['total_late'] or 0
            total_late_hours = round(total_late_minutes / 60, 2)

            late_days_count = attendance_records.filter(late_minutes__gt=0).count()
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
                location = employee.employee_working_location
                employee_specific_holiday = EmployeeSpecificHolidayUtil.employee_has_specific_holiday(employee,current_date)
                is_holiday = Holiday.is_date_off(company, current_date,location) or employee_specific_holiday
                
                # Get holiday details if it's a holiday
                holiday_info = None
                if is_holiday:
                    # Find the specific holiday record
                    holiday_record = Holiday.objects.filter(
                        company=company,
                        location=location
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
                        holiday_record = Holiday.objects.filter(
                            company=company,
                            is_recurring_weekly=True,
                            location=location
                        ).first()
                    
                    if holiday_record:
                        holiday_type = 'weekly' if (holiday_record.is_recurring_weekly or employee_specific_holiday) else \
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
                        'late_minutes':attendance_record.late_minutes or 0,
                        'status': attendance_record.status,
                        'is_weekend': is_weekend,
                        'is_holiday': is_holiday,
                        'is_non_working_day': is_non_working_day,
                        'holiday_info': holiday_info,
                        'notes': AttendanceRecordViewSet.format_attendance_notes(attendance_record) or '',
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
                        'late_minutes':'0.00',
                        'status': 'holiday' if is_holiday else ('weekend' if is_weekend else 'no record'),
                        'is_weekend': is_weekend,
                        'is_holiday': is_holiday,
                        'is_non_working_day': is_non_working_day,
                        'holiday_info': holiday_info,
                        'notes': holiday_info['name'] if holiday_info else ('Weekend' if is_weekend else 'No Record'),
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
            half_days = attendance_records.filter(status='half_day').count()
            on_leave_days = attendance_records.filter(status='on_leave').count()
            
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
                    'total_late_hours': f"{total_late_hours:.2f}",
                    'late_days_count': late_days_count,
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
     
    @require_permission(['record-attendance','hr-dashboard','employee-list'],['view','export'])
    @action(detail=False, methods=['GET'], url_path='employee-daily-report')
    def employee_daily_report(self, request):
        """Get daily attendance report with all punch times for an employee."""
        return self._employee_daily_report(request)

    def _employee_daily_report(self, request):
        """Inner logic for the employee daily attendance report.

        Standalone method so it can be reused from other viewsets (e.g. the
        employee viewset via ``EmployeeUtils``) without changing the business
        logic or the response.
        """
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

            total_late_minutes = attendance_record.late_minutes if attendance_record else 0

            total_late_hours = round(total_late_minutes / 60, 2)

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
            current_date = datetime.strptime(report_date, "%Y-%m-%d").date()
            holiday_status = Holiday.is_date_off(employee.employee_company,current_date,employee.employee_working_location) or EmployeeSpecificHolidayUtil.employee_has_specific_holiday(employee,current_date)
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
                    'clock_in': attendance_record.check_in_time.astimezone(pytz.timezone(attendance_settings.time_zone)).strftime('%H:%M:%S') if attendance_record and attendance_record.check_in_time else '--:--:--',
                    'clock_out': attendance_record.check_out_time.astimezone(pytz.timezone(attendance_settings.time_zone)).strftime('%H:%M:%S') if attendance_record and attendance_record.check_out_time else '--:--:--',
                    'total_worked_hours': f"{worked_hours:.2f}",
                    'regular_hours': f"{regular_hours:.2f}",
                    'overtime_hours': f"{overtime_hours:.2f}",
                    'late_minutes':attendance_record.late_minutes if attendance_record else 0,
                    'late_hours':total_late_hours,
                    'status': attendance_record.status.upper() if attendance_record else ('HOLIDAY' if holiday_status else 'ABSENT'),
                    'notes': AttendanceRecordViewSet.format_attendance_notes(attendance_record) or '',
                    'check_in_location': attendance_record.check_in_location if attendance_record else 'N/A',
                    'check_out_location': attendance_record.check_out_location if attendance_record else 'N/A'
                }
            }

            response_data['attendance_data']['leave_details'] = self.get_leave_details_for(employee, target_date)
            response_data['attendance_data']['regularization_details'] = self.get_regularization_details_for(employee, target_date)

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

    @require_permission(['analytics'],['view'])
    @action(detail=False, methods=['GET'], url_path='my-daily-report')
    def my_daily_report(self, request):
        try:
            report_date = request.query_params.get('date')  # Format: YYYY-MM-DD

            employee_id = request.user.employee_profile.employee_id
            company_id = request.user.employee_profile.employee_company.pk
            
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

            total_late_minutes = attendance_record.late_minutes if attendance_record else 0

            total_late_hours = round(total_late_minutes / 60, 2)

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
            current_date = datetime.strptime(report_date, "%Y-%m-%d").date()
            holiday_status = Holiday.is_date_off(employee.employee_company,current_date,employee.employee_working_location) or EmployeeSpecificHolidayUtil.employee_has_specific_holiday(employee,current_date)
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
                    'clock_in': attendance_record.check_in_time.astimezone(pytz.timezone(attendance_settings.time_zone)).strftime('%H:%M:%S') if attendance_record and attendance_record.check_in_time else '--:--:--',
                    'clock_out': attendance_record.check_out_time.astimezone(pytz.timezone(attendance_settings.time_zone)).strftime('%H:%M:%S') if attendance_record and attendance_record.check_out_time else '--:--:--',
                    'total_worked_hours': f"{worked_hours:.2f}",
                    'regular_hours': f"{regular_hours:.2f}",
                    'overtime_hours': f"{overtime_hours:.2f}",
                    'late_minutes':attendance_record.late_minutes if attendance_record else 0,
                    'late_hours':total_late_hours,
                    'status': attendance_record.status.upper() if attendance_record else ('HOLIDAY' if holiday_status else 'ABSENT'),
                    'notes': AttendanceRecordViewSet.format_attendance_notes(attendance_record) if attendance_record else '',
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
  
    @require_permission(['record-attendance','hr-dashboard','employee-list'],['view','export'])
    @action(detail=False, methods=['GET'], url_path='employee-daily-pdf')
    def employee_daily_pdf(self, request):
        """Generate PDF for daily attendance report."""
        try:
            export_utils = ExportAttendanceRecordUtils(request)
            response, status_code = export_utils.export_employee_daily_attendance_pdf()
            if isinstance(response, HttpResponse):
                return response
            else:
                return Response(response, status=status_code)
        except Exception as e:
            return Response({"detail": str(e)}, status=status.HTTP_400_BAD_REQUEST)
            
    @require_permission(['record-attendance','hr-dashboard','employee-list'],['excel_export'])
    @action(detail=False, methods=['GET'], url_path='employee-daily-excel')
    def employee_daily_excel(self, request):
        """Generate Excel report for daily attendance report."""
        try:
            
            export_utils = ExportAttendanceRecordUtils(request)
            response, status_code = export_utils.export_employee_daily_attendance_excel()
            if isinstance(response, HttpResponse):
                return response
            else:
                return Response(response, status=status_code)
            
        except Exception as e:
            return Response({"detail": str(e)}, status=status.HTTP_400_BAD_REQUEST)

    @require_permission(['record-attendance','hr-dashboard','employee-list'],['view','export'])
    @action(detail=False, methods=['GET'], url_path='employee-weekly-pdf')
    def employee_weekly_pdf(self, request):
        """Generate PDF for weekly attendance report."""
        try:
            
            export_utils = ExportAttendanceRecordUtils(request)
            response, status_code = export_utils.export_employee_weekly_attendance_pdf()
            if isinstance(response, HttpResponse):
                return response
            else:
                return Response(response, status=status_code)
            
        except Exception as e:
            return Response({"detail": str(e)}, status=status.HTTP_400_BAD_REQUEST)
        
    @require_permission(['record-attendance','hr-dashboard','employee-list'],['excel_export'])
    @action(detail=False, methods=['GET'], url_path='employee-weekly-excel')
    def employee_weekly_excel(self, request):
        """Generate Excel report for weekly attendance report."""
        try:
            
            export_utils = ExportAttendanceRecordUtils(request)
            response, status_code = export_utils.export_employee_weekly_attendance_excel()
            if isinstance(response, HttpResponse):
                return response
            else:
                return Response(response, status=status_code)
            
        except Exception as e:
            return Response({"detail": str(e)}, status=status.HTTP_400_BAD_REQUEST)
        
    @require_permission(['record-attendance','hr-dashboard','employee-list'],['view','export'])
    @action(detail=False, methods=['GET'], url_path='employee-monthly-pdf')
    def employee_monthly_pdf(self, request):
        """Generate PDF for monthly attendance report - Single Page Layout."""
        try:
            
            export_utils = ExportAttendanceRecordUtils(request)
            response, status_code = export_utils.export_employee_monthly_attendance_pdf()
            if isinstance(response, HttpResponse):
                return response
            else:
                return Response(response, status=status_code)
            
        except Exception as e:
            return Response({"detail": str(e)}, status=status.HTTP_400_BAD_REQUEST)
        
    @require_permission(['record-attendance','hr-dashboard','employee-list'],['excel_export'])
    @action(detail=False, methods=['GET'], url_path='employee-monthly-excel')
    def employee_monthly_excel_report(self, request):
        """Generate Excel report for a single employee's monthly attendance."""
        try:
            
            export_utils = ExportAttendanceRecordUtils(request)
            response, status_code = export_utils.export_employee_monthly_attendance_excel()
            if isinstance(response, HttpResponse):
                return response
            else:
                return Response(response, status=status_code)
            
        except Exception as e:
            return Response({"detail": str(e)}, status=status.HTTP_400_BAD_REQUEST)
            
    @require_permission(['record-attendance','hr-dashboard'],['excel_export'])
    @action(detail=False, methods=['GET'], url_path='company-daily-excel')
    def company_daily_excel_report(self, request):
        """Generate Excel report for all employees' daily attendance in a company with optional status filtering."""
        try:
            
            export_utils = ExportAttendanceRecordUtils(request)
            response, status_code = export_utils.export_company_daily_attendance_excel()
            if isinstance(response, HttpResponse):
                return response
            else:
                return Response(response, status=status_code)
            
            
        except Exception as e:
            return Response({"detail": str(e)}, status=status.HTTP_400_BAD_REQUEST)
        
    @require_permission(['record-attendance','hr-dashboard'],['view','export'])
    @action(detail=False, methods=['GET'], url_path='company-daily-pdf')
    def company_daily_pdf_report(self, request):
        try:
        
            export_utils = ExportAttendanceRecordUtils(request)
            response, status_code = export_utils.export_company_daily_attendance_pdf()
            if isinstance(response, HttpResponse):
                return response
            else:
                return Response(response, status=status_code)
            
        except Exception as e:
            return Response({"detail": str(e)}, status=status.HTTP_400_BAD_REQUEST)
    
    @require_permission(['record-attendance','hr-dashboard'],['excel_export'])
    @action(detail=False, methods=['GET'], url_path='company-monthly-calendar-excel')
    def company_monthly_excel_report(self, request):
        date_str      = request.query_params.get('date')
        company_id    = request.query_params.get('company_id')
        location_id   = request.query_params.get('location_id')
        department_id = request.query_params.get('department_id')

        if not all([date_str, company_id]):
            return Response({'detail': 'Required parameters missing.'}, status=status.HTTP_400_BAD_REQUEST)

        generate_company_monthly_excel_report.delay(
            date_str, company_id, location_id, department_id,
            request.user.id,
        )
        return Response(
            {'detail': 'Your report is being generated. You will receive a notification when it is ready.'},
            status=status.HTTP_202_ACCEPTED,
        )
    
    @require_permission(['record-attendance','hr-dashboard'],['view','export'])
    @action(detail=False, methods=['GET'], url_path='company-monthly-calendar-pdf')
    def company_monthly_pdf_report(self, request):
        """Generate PDF report for all employees' monthly attendance in a company."""
        try:
            export_utils = ExportAttendanceRecordUtils(request)
            response, status_code = export_utils.export_company_monthly_calendar_attendance_pdf()
            if isinstance(response, HttpResponse):
                return response
            else:
                return Response(response, status=status_code)
        except Exception as e:
            return Response({"detail": str(e)}, status=status.HTTP_400_BAD_REQUEST)
        
    @require_permission(['record-attendance','hr-dashboard'],['excel_export'])
    @action(detail=False, methods=['GET'], url_path='company-monthly-summary-excel')
    def company_monthly_summary_excel_report(self, request):
        try:
            
            export_utils = ExportAttendanceRecordUtils(request)
            response, status_code = export_utils.export_company_monthly_attendance_summarize_excel()
            if isinstance(response, HttpResponse):
                return response
            else:
                return Response(response, status=status_code)
            
        except Exception as e:
            return Response({"detail": str(e)}, status=status.HTTP_400_BAD_REQUEST)
    
    @require_permission(['record-attendance','hr-dashboard'],['view','export'])
    @action(detail=False, methods=['GET'], url_path='company-monthly-summary-pdf')
    def company_monthly_summary_pdf_report(self, request):
        try:
            export_utils = ExportAttendanceRecordUtils(request)
            response, status_code = export_utils.export_company_monthly_attendance_summarize_pdf()
            if isinstance(response, HttpResponse):
                return response
            else:
                return Response(response, status=status_code)
        except Exception as e:
            return Response({"detail": str(e)}, status=status.HTTP_400_BAD_REQUEST)
           
    @require_permission(['restricted'],['view'])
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
                employee_status__in = ['Active','On Leave','Resigned','Terminated','Retired']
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

            locations = PrivateUserData._get_user_company_and_location(request)[1]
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
            
            # Calculate working days, holidays, and weekends for the period (company-wide for general stats)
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
                
                # Check if it's a holiday (company-wide for general period info)
                is_holiday = Holiday.is_date_off(company, current_date) or EmployeeSpecificHolidayUtil.employee_has_specific_holiday(employee,current_date.strftime('%Y-%m-%d'))
                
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

                total_late_minutes = attendance_records.aggregate(
                total_late=models.Sum('late_minutes')
                )['total_late'] or 0
                total_late_hours = round(total_late_minutes / 60, 2)
                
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
                    
                    # Check if it's a holiday for this employee's location
                    employee_location = employee.employee_working_location
                    is_holiday = Holiday.is_date_off(company, current_date, employee_location) or EmployeeSpecificHolidayUtil.employee_has_specific_holiday(employee,current_date)
                    
                    # Get holiday details if it's a holiday
                    holiday_info = None
                    if is_holiday:
                        
                        holiday_record = Holiday.objects.filter(
                            company=company,location=employee_location
                        ).filter(
                            Q(date=current_date, end_date__isnull=True) | 
                            Q(date__lte=current_date, end_date__gte=current_date) |
                            Q(is_recurring_monthly=True, date__day=current_date.day) |
                            Q(is_recurring_yearly=True, date__day=current_date.day, date__month=current_date.month)
                        ).first()
                        
                        if not holiday_record:
                            holiday_record = Holiday.objects.filter(
                                company=company,
                                is_recurring_weekly=True,
                                location=employee_location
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
                            'duty_duration_hours': self.format_hours_minutes(duty_duration_hours) if duty_duration_hours else "0 hrs 0 mints",
                            'total_worked_hours': self.format_hours_minutes(total_worked_hours) if total_worked_hours else "0 hrs 0 mints",
                            'regular_hours': self.format_hours_minutes(regular_hours) if regular_hours else "0 hrs 0 mints",
                            'overtime_hours': self.format_hours_minutes(overtime_hours) if overtime_hours else "0 hrs 0 mints",
                            'status': attendance_record.status,
                            'late_hours':attendance_record.late_minutes or 0,
                            'is_weekend': is_weekend,
                            'is_holiday': is_holiday,
                            'is_non_working_day': is_weekend or is_holiday,
                            'holiday_info': holiday_info,
                            'notes': AttendanceRecordViewSet.format_attendance_notes(attendance_record) or '',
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
                            'duty_duration_hours': self.format_hours_minutes(duty_duration_hours) if duty_duration_hours else "0 hrs 0 mints",
                            'total_worked_hours': '0 hrs 0 mints',
                            'regular_hours': '0 hrs 0 mints',
                            'overtime_hours': '0 hrs 0 mints',
                            'late_hours':0,
                            'status': 'holiday' if is_holiday else ('weekend' if is_weekend else 'no record'),
                            'is_weekend': is_weekend,
                            'is_holiday': is_holiday,
                            'is_non_working_day': is_weekend or is_holiday,
                            'holiday_info': holiday_info,
                            'notes': holiday_info['name'] if holiday_info else ('Weekend' if is_weekend else 'No Record'),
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
                present_days = attendance_records.filter(Q(status='present')|Q(status='exchanged_leave')).count()
                absent_days = attendance_records.filter(status='absent').count()
                late_days = attendance_records.filter(status='late').count()
                half_days = attendance_records.filter(status='half_day').count()
                on_leave_days = attendance_records.filter(status='on_leave').count()
                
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
                        'duty_duration_hours': self.format_hours_minutes(duty_duration_hours) if duty_duration_hours else "0 hrs 0 mints",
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
                        'total_worked_hours': self.format_hours_minutes(total_worked_hours) if total_worked_hours else "0 hrs 0 mints",
                        'total_regular_hours': self.format_hours_minutes(total_regular_hours) if total_regular_hours else "0 hrs 0 mints",
                        'total_overtime_hours': self.format_hours_minutes(total_overtime_hours) if total_overtime_hours else "0 hrs 0 mints",
                        'total_late_hours':self.format_hours_minutes(total_late_hours) if total_late_hours else "0 hrs 0 mints",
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
                action='READ',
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
                    'total_worked_hours': self.format_hours_minutes(company_totals['total_worked_hours']) if company_totals['total_worked_hours'] else "0 hrs 0 mints",
                    'total_regular_hours': self.format_hours_minutes(company_totals['total_regular_hours']) if company_totals['total_regular_hours'] else "0 hrs 0 mints",
                    'total_overtime_hours': self.format_hours_minutes(company_totals['total_overtime_hours']) if company_totals['total_overtime_hours'] else "0 hrs 0 mints",
                    'average_hours_per_employee': f"{company_totals['total_worked_hours'] / company_totals['total_employees']:.2f}" if company_totals['total_employees'] > 0 else "0.00"
                },
                'employees_summary': employees_summary
            }
            
            return Response(response_data)
            
        except Exception as e:
            return Response({"detail": str(e)}, status=status.HTTP_400_BAD_REQUEST)

    @require_permission(['restricted'],['view'])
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

            total_late_minutes = attendance_records.aggregate(
            total_late=models.Sum('late_minutes')
            )['total_late'] or 0

            total_late_hours = total_late_minutes / 60  # Convert minutes to hours

            late_days_count = attendance_records.filter(late_minutes__gt=0).count()
            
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
                employee_location = employee.employee_working_location
                employee_specific_holiday = EmployeeSpecificHolidayUtil.employee_has_specific_holiday(employee,current_date)
                is_holiday = Holiday.is_date_off(company, current_date,employee_location) or employee_specific_holiday
                
                # Get holiday details if it's a holiday
                holiday_info = None
                if is_holiday:
                    holiday_record = Holiday.objects.filter(
                        company=company,location=employee_location
                    ).filter(
                        Q(date=current_date, end_date__isnull=True) | 
                        Q(date__lte=current_date, end_date__gte=current_date) |
                        Q(is_recurring_monthly=True, date__day=current_date.day) |
                        Q(is_recurring_yearly=True, date__day=current_date.day, date__month=current_date.month)
                    ).first()
                    
                    if not holiday_record:
                        holiday_record = Holiday.objects.filter(
                            company=company,
                            is_recurring_weekly=True,
                            location=employee_location
                        ).first()
                    
                    if holiday_record:
                        holiday_type = 'weekly' if (holiday_record.is_recurring_weekly or employee_specific_holiday) else \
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
                        'duty_duration_hours': self.format_hours_minutes(duty_duration_hours) if duty_duration_hours else "0 hrs 0 mints",
                        'total_worked_hours': self.format_hours_minutes(total_worked_hours) if total_worked_hours else "0 hrs 0 mints",
                        'regular_hours': self.format_hours_minutes(regular_hours) if regular_hours else "0 hrs 0 mints",
                        'overtime_hours': self.format_hours_minutes(overtime_hours) if overtime_hours else "0 hrs 0 mints",
                        'late_hours': round((attendance_record.late_minutes or 0) / 60, 2),
                        'status': attendance_record.status,
                        'is_weekend': is_weekend,
                        'is_holiday': is_holiday,
                        'is_non_working_day': is_non_working_day,
                        'holiday_info': holiday_info,
                        'notes': AttendanceRecordViewSet.format_attendance_notes(attendance_record) or '',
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
                        'total_worked_hours': '0 hrs 0 mints',
                        'regular_hours': '0 hrs 0 mints',
                        'overtime_hours': '0 hrs 0 mints',
                        'late_hours': 0,
                        'status': 'holiday' if is_holiday else ('weekend' if is_weekend else 'no record'),
                        'is_weekend': is_weekend,
                        'is_holiday': is_holiday,
                        'is_non_working_day': is_non_working_day,
                        'holiday_info': holiday_info,
                        'notes': holiday_info['name'] if holiday_info else ('Weekend' if is_weekend else 'No Record'),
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
            
            present_days = attendance_records.filter(Q(status='present')|Q(status='exchanged_leave')).count()
            absent_days = attendance_records.filter(status='absent').count()
            late_days = attendance_records.filter(status='late').count()
            half_days = attendance_records.filter(status='half_day').count()
            on_leave_days = attendance_records.filter(status='on_leave').count()
            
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
                    'duty_duration_hours': self.format_hours_minutes(duty_duration_hours) if duty_duration_hours else "0 hrs 0 mints",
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
                    'total_worked_hours': self.format_hours_minutes(total_worked_hours) if total_worked_hours else "0 hrs 0 mints",
                    'total_regular_hours': self.format_hours_minutes(total_regular_hours) if total_regular_hours else "0 hrs 0 mints",
                    'total_overtime_hours': self.format_hours_minutes(total_overtime_hours) if total_overtime_hours else "0 hrs 0 mints",
                    'total_late_hours':self.format_hours_minutes(total_late_hours) if total_late_hours else "0 hrs 0 mints",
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
    
    @require_permission(['record-attendance','hr-dashboard'],['excel_report'])
    @action(detail=False, methods=['GET'], url_path='company-custom-range-excel')
    def company_custom_range_excel_report(self, request):
        """Generate Excel report for all employees' custom date range attendance in a company."""
        try:
            export_utils = ExportAttendanceRecordUtils(request)
            response, status_code = export_utils.export_company_custom_range_excel()
            if isinstance(response, HttpResponse):
                return response
            return Response(response, status=status_code)
        except Exception as e:
            return Response({"detail": str(e)}, status=status.HTTP_400_BAD_REQUEST)

    @require_permission(['record-attendance','hr-dashboard'],['view'])
    @action(detail=False, methods=['GET'], url_path='company-custom-range-pdf')
    def company_custom_range_pdf_report(self, request):
        """Generate PDF report for all employees' custom date range attendance in a company."""
        try:
            export_utils = ExportAttendanceRecordUtils(request)
            response, status_code = export_utils.export_company_custom_range_pdf()
            if isinstance(response, HttpResponse):
                return response
            return Response(response, status=status_code)
        except Exception as e:
            return Response({"detail": str(e)}, status=status.HTTP_400_BAD_REQUEST)
    
    @require_permission(['record-attendance','hr-dashboard','employee-list'],['view','export'])
    @action(detail=False, methods=['GET'], url_path='employee-custom-range-pdf')
    def employee_custom_range_pdf(self, request):
        """Generate PDF report for custom date range attendance for a single employee."""
        try:

            export_utils = ExportAttendanceRecordUtils(request)
            response, status_code = export_utils.export_employee_custom_range_attendance_pdf()
            if isinstance(response, HttpResponse):
                return response
            else:
                return Response(response, status=status_code)
            
            
        except Exception as e:
            return Response({"detail": str(e)}, status=status.HTTP_400_BAD_REQUEST)
        
    @require_permission(['record-attendance','hr-dashboard','employee-list'],['excel_export'])
    @action(detail=False, methods=['GET'], url_path='employee-custom-range-excel')
    def employee_custom_range_excel_report(self, request):
        """Generate Excel report for a single employee's custom date range attendance."""
        try:
            
            export_utils = ExportAttendanceRecordUtils(request)
            response, status_code = export_utils.export_employee_custom_range_attendance_excel()
            if isinstance(response, HttpResponse):
                return response
            else:
                return Response(response, status=status_code)
            
        except Exception as e:
            return Response({"detail": str(e)})
        
    def format_hours_minutes(self, decimal_hours):

        if isinstance(decimal_hours, str) and any(x in decimal_hours for x in ["hr", "hrs", "min", "mints"]):
            return decimal_hours

        if not decimal_hours or decimal_hours == 0:
            return "0 hr 0 mint"
        
        hours = int(decimal_hours)
        minutes = int((decimal_hours - hours) * 60)
        
        # Handle singular/plural
        hour_text = "hr" if hours == 1 else "hrs"
        minute_text = "min" if minutes == 1 else "mints"
        
        if hours == 0:
            return f"{minutes} {minute_text}"
        elif minutes == 0:
            return f"{hours} {hour_text}"
        else:
            return f"{hours} {hour_text} {minutes} {minute_text}"

    @staticmethod
    def get_leave_details_for(employee, report_date):
        """Pending leave request (if any) for an employee on a given date.

        Same lookup as ``AttendanceRecordSerializer.get_leave_details`` but keyed
        on the employee/date directly so it works for days without an
        ``AttendanceRecord``.
        """
        from service_leave_management.models import LeaveRequest
        employee_leave = LeaveRequest.objects.filter(
            employee=employee,
            leave_start_date__lte=report_date,
            leave_end_date__gte=report_date,
            status='Pending',
        ).first()
        if employee_leave:
            link = notification_service.generate_link(
                f'leave-management/hr-leave-requests?id={employee_leave.pk}'
            )
            return {'applied_for_leave': True, 'link': link}
        return {'applied_for_leave': False, 'link': ''}

    @staticmethod
    def get_regularization_details_for(employee, report_date):
        """Pending regularization request (if any) for an employee on a given date.

        Same lookup as ``AttendanceRecordSerializer.get_regularization_details``.
        """
        regularization_request = AttendanceRegularizationRequest.objects.filter(
            employee=employee,
            attendance_record__date=report_date,
            status='pending',
        ).first()
        if regularization_request:
            link = notification_service.generate_link(
                f'attendance/employee-regularization/{regularization_request.pk}'
                f'?company={regularization_request.employee.employee_company.pk}'
            )
            return {'applied_for_regularization': True, 'link': link}
        return {'applied_for_regularization': False, 'link': ''}

    @staticmethod
    def format_attendance_notes(obj):

        if not obj:
            return ""

        notes_parts = []

        # --- Manually created attendance ---
        if obj.manually_attendance_notes:
            try:
                created_by_user = obj.created_by.username if obj.created_by else None
                created_by_emp = None
                if created_by_user:
                    created_by_emp = EmployeeBasicInformation.objects.filter(employee_id=created_by_user).first()

                if created_by_emp:
                    name = created_by_emp.employee_full_name()
                    created_by_id = created_by_emp.employee_id
                else:
                    name = 'Admin'
                    created_by_id = 'Super User'
            except Exception:
                name = 'Admin'
                created_by_id = 'Super User'

            reason = obj.manually_attendance_notes
            notes_parts.append(f"Manually created by {name} ({created_by_id}): {reason}")

        # --- Regularization Notes ---
        if obj.is_regularized:
            try:
                regularization = AttendanceRegularizationRequest.objects.filter(
                    attendance_record=obj,
                    status='approved'
                ).first()

                if regularization:
                    reviewer_name = "Admin"
                    try:
                        if hasattr(regularization.reviewed_by, 'employee_profile'):
                            emp = regularization.reviewed_by.employee_profile
                            reviewer_name = f"{emp.employee_full_name()} ({emp.employee_id})"
                        elif regularization.reviewed_by:
                            emp = EmployeeBasicInformation.objects.filter(
                                employee_id=regularization.reviewed_by.username
                            ).first()
                            if emp:
                                reviewer_name = f"{emp.employee_full_name()} ({emp.employee_id})"
                    except Exception:
                        pass

                    remarks = regularization.reviewer_comments or "Approved"
                    notes_parts.append(f"Regularized by {reviewer_name}: {remarks}")
            except Exception:
                pass

        # --- Punch Info ---
        notes_parts.append("Punches:")
        if obj.notes:
            cleaned_notes = obj.notes.replace(" +06", "")
            notes_parts.append(cleaned_notes)

        return "\n\n".join(notes_parts)
    
    @require_permission(['record-attendance','hr-dashboard','employee-list'],['view','export'])
    @action(detail=False,methods=['GET'],url_path='employee-bulk-attendance-report-pdf')
    def employee_bulk_attendance_report_pdf(self, request):
        """
        Generate bulk attendance reports for multiple employees in a single PDF.
        
        Query Parameters:
        - employee_ids: Comma-separated employee IDs (required)
        - location_id: Company location ID (optional - filters by location)
        - month: Month number 1-12 (required)
        - year: Year (required)
        """
        try:
            # Get parameters
            employee_ids_str = request.query_params.get('employee_ids')
            location_id = request.query_params.get('location_id')
            month = request.query_params.get('month')
            year = request.query_params.get('year')
            company_id = request.query_params.get('company_id')
            
            # Validate required parameters
            if not employee_ids_str:
                return Response(
                    {"detail": "employee_ids parameter is required (comma-separated)"},
                    status=status.HTTP_400_BAD_REQUEST
                )
            
            if not month or not year:
                return Response(
                    {"detail": "month and year parameters are required"},
                    status=status.HTTP_400_BAD_REQUEST
                )
            
            if not company_id:
                return Response(
                    {"detail": "company_id parameter is required"},
                    status=status.HTTP_400_BAD_REQUEST
                )
            
            # Parse employee IDs
            employee_ids = [emp_id.strip() for emp_id in employee_ids_str.split(',')]
            
            # Validate month and year
            try:
                month = int(month)
                year = int(year)
                if not (1 <= month <= 12):
                    raise ValueError("Month must be between 1 and 12")
            except ValueError as e:
                return Response(
                    {"detail": f"Invalid month or year: {str(e)}"},
                    status=status.HTTP_400_BAD_REQUEST
                )
            
            # Get company
            try:
                company = Company.objects.get(id=company_id)
            except Company.DoesNotExist:
                return Response(
                    {"detail": "Company not found"},
                    status=status.HTTP_404_NOT_FOUND
                )
            
            # Calculate date range for the month
            start_date = date(year, month, 1)
            last_day = calendar.monthrange(year, month)[1]
            end_date = date(year, month, last_day)
            
            # Build employee query
            employee_query = EmployeeBasicInformation.objects.filter(
                employee_id__in=employee_ids,
                employee_company=company
            )
            
            # Filter by location if provided
            if location_id:
                employee_query = employee_query.filter(employee_working_location_id=location_id)
            
            employees = employee_query.select_related(
                'employee_department',
                'employee_working_location',
                'employee_designation'
            ).order_by('employee_id')
            
            if not employees.exists():
                return Response(
                    {"detail": "No employees found matching the criteria"},
                    status=status.HTTP_404_NOT_FOUND
                )

            export_utils = ExportAttendanceRecordUtils(request)

            # Create PDF with landscape A4
            buffer = BytesIO()
            doc = SimpleDocTemplate(
                buffer,
                pagesize=A4,
                rightMargin=0.5*inch,
                leftMargin=0.5*inch,
                topMargin=0.1*inch,
                bottomMargin=0.7*inch
            )
            
            # Container for all PDF elements
            elements = []
            styles = getSampleStyleSheet()
            
            # Process each employee
            for idx, employee in enumerate(employees):
                # Add page break between employees (except for first employee)
                if idx > 0:
                    elements.append(PageBreak())
                
                # Get attendance records for this employee
                attendance_records = AttendanceRecord.objects.filter(
                    employee=employee,
                    date__range=[start_date, end_date]
                ).order_by('date')
                
                # Generate all dates in the month
                current_date = start_date
                monthly_data = []
                working_days_count = 0
                
                while current_date <= end_date:
                    # Find attendance record for this date
                    attendance_record = attendance_records.filter(date=current_date).first()
                    
                    # Check if it's a weekend using company's non-working days
                    is_weekend = False
                    company_weekend_days = list(self.get_company_non_working_days(company))
                    for days in company_weekend_days:
                        if current_date.weekday() == self.get_week_day_number(days):
                            is_weekend = True
                            break
                    
                    # Check if it's a company holiday
                    location = employee.employee_working_location
                    is_holiday = Holiday.is_date_off(company, current_date, location) or EmployeeSpecificHolidayUtil.employee_has_specific_holiday(employee,current_date)
                    is_non_working_day = is_weekend or is_holiday
                    
                    holiday_info = None
                    if is_holiday:
                        from django.db.models import Q
                        holiday_record = Holiday.objects.filter(
                            company=company,
                            location=location
                        ).filter(
                            Q(date=current_date, end_date__isnull=True) | 
                            Q(date__lte=current_date, end_date__gte=current_date) |
                            Q(is_recurring_monthly=True, date__day=current_date.day) |
                            Q(is_recurring_yearly=True, date__day=current_date.day, date__month=current_date.month)
                        ).first()
                        
                        if not holiday_record:
                            holiday_record = Holiday.objects.filter(
                                company=company,
                                is_recurring_weekly=True,
                                location=location
                            ).first()
                        
                        if holiday_record:
                            holiday_info = {
                                'name': holiday_record.name,
                                'description': holiday_record.description or ''
                            }
                        else:
                            holiday_info = {
                                'name':'Weekly Holiday',
                                'description': 'Employee Specific Holiday'
                            }
                    
                    # Count working days
                    if not is_non_working_day:
                        working_days_count += 1
                    
                    # Get attendance data
                    day_name = current_date.strftime('%A')
                    
                    if attendance_record:
                        # Convert timezone-aware datetime to local time
                        clock_in_time = '-'
                        clock_out_time = '-'
                        
                        if attendance_record.check_in_time:
                            if timezone.is_aware(attendance_record.check_in_time):
                                local_time = timezone.localtime(attendance_record.check_in_time)
                                clock_in_time = local_time.strftime('%I:%M %p')
                            else:
                                clock_in_time = attendance_record.check_in_time.strftime('%I:%M %p')
                        
                        if attendance_record.check_out_time:
                            if timezone.is_aware(attendance_record.check_out_time):
                                local_time = timezone.localtime(attendance_record.check_out_time)
                                clock_out_time = local_time.strftime('%I:%M %p')
                            else:
                                clock_out_time = attendance_record.check_out_time.strftime('%I:%M %p')
                        
                        att_status = attendance_record.status.upper()
                    else:
                        clock_in_time = '-'
                        clock_out_time = '-'
                        
                        # Determine status based on holiday only (no weekend status)
                        if is_holiday:
                            att_status = 'HOLIDAY'
                        else:
                            att_status = 'ABSENT'
                    
                    monthly_data.append({
                        'date': current_date.strftime('%d %b, %Y'),
                        'day': day_name,
                        'clock_in': clock_in_time,
                        'clock_out': clock_out_time,
                        'status': att_status,
                        'pending_markers': export_utils.get_pending_markers(employee, current_date)
                    })
                    
                    current_date += timedelta(days=1)
                
                # Create header
                title_style = ParagraphStyle(
                    'CustomTitle',
                    parent=styles['Heading1'],
                    fontSize=16,
                    spaceAfter=10,
                    alignment=1
                )

                subtitle_style = ParagraphStyle(
                    'Subtitle',
                    parent=styles['Heading2'],
                    fontSize=12,
                    spaceAfter=10,
                    alignment=1
                )

                text_style = ParagraphStyle(
                    'TextStyle',
                    parent=styles['Normal'],
                    fontSize=8,
                    alignment=1,
                    wordWrap='CJK'
                )
                
                if company.logo and os.path.exists(company.logo.path):
                    logo = Image(company.logo.path, width=100, height=100)
                    logo.hAlign = 'LEFT'
                else:
                    logo = Spacer(1, 80)

                # Title text
                title = Paragraph(f"{company.name.upper()}<br/>", title_style)
                sub_heading = Paragraph(f"Monthly Attendance Report - {calendar.month_name[month]} {year}", subtitle_style)

                nexora_logo = NumberedCanvas.get_nexora_logo()

                header_table = Table(
                    [[logo, title, nexora_logo]],
                    colWidths=[90, doc.width - 180, 90],
                    rowHeights=90
                )

                header_table.setStyle(TableStyle([
                    ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
                    ('ALIGN', (0, 0), (0, 0), 'LEFT'),
                    ('ALIGN', (1, 0), (1, 0), 'CENTER'),
                    ('ALIGN', (2, 0), (2, 0), 'RIGHT'),
                    ('LEFTPADDING', (0, 0), (-1, -1), 0),
                    ('RIGHTPADDING', (0, 0), (-1, -1), 0),
                    ('TOPPADDING', (0, 0), (-1, -1), 0),
                    ('BOTTOMPADDING', (0, 0), (-1, -1), 0),
                ]))

                elements.append(header_table)
                elements.append(Spacer(1, 5))
                elements.append(sub_heading)
                elements.append(Spacer(1, 5))
                
                # Employee information section
                info_style = ParagraphStyle(
                    'InfoStyle',
                    parent=styles['Normal'],
                    fontSize=9,
                    textColor=colors.HexColor('#333333'),
                    leftIndent=0,
                    spaceAfter=4
                )
                
                employee_info = [
                    f"<b>Employee Name:</b> {employee.employee_full_name()}",
                    f"<b>Employee ID:</b> {employee.employee_id}",
                    f"<b>Department:</b> {employee.employee_department.name if employee.employee_department else 'N/A'}",
                    f"<b>Designation:</b> {employee.employee_designation.title if employee.employee_designation else 'N/A'}",
                    f"<b>Location:</b> {employee.employee_working_location.name if employee.employee_working_location else 'N/A'}",
                    f"<b>Working Days:</b> {working_days_count}"
                ]
                
                for info in employee_info:
                    elements.append(Paragraph(info, info_style))
                
                elements.append(Spacer(1, 0.2*inch))
                
                # Create attendance table
                table_data = [
                    ['Date', 'Day', 'Check In', 'Check Out', 'Status']
                ]
                
                for record in monthly_data:
                    table_data.append([
                        Paragraph(record['date'], text_style),
                        Paragraph(record['day'], text_style),
                        Paragraph(record['clock_in'], text_style),
                        Paragraph(record['clock_out'], text_style),
                        Paragraph(export_utils.build_status_paragraph_text(record['pending_markers'], record['status']), text_style)
                    ])
                
                # Create table
                col_widths = [1.2*inch, 0.9*inch, 1*inch, 1*inch, 1*inch]
                table = Table(table_data, colWidths=col_widths, repeatRows=1)
                
                # Table styling
                table_style = [
                    ('BACKGROUND', (0, 0), (-1, 0), colors.green),
                    ('TEXTCOLOR', (0, 0), (-1, 0), colors.white),
                    ('ALIGN', (0, 0), (-1, -1), 'CENTER'),
                    ('FONTNAME', (0, 0), (-1, 0), 'Helvetica-Bold'),
                    ('FONTSIZE', (0, 0), (-1, -1), 8),
                    ('BOTTOMPADDING', (0, 0), (-1, -1), 2),
                    ('TOPPADDING', (0, 0), (-1, -1), 2),
                    ('GRID', (0, 0), (-1, -1), 0.5, colors.black),
                    ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
                ]
                
                # Add status-based coloring - ONLY for absent and late
                for i, record in enumerate(monthly_data, start=1):
                    status_type = record['status'].lower()
                    
                    if status_type == 'absent':
                        # Red background for Check In, Check Out, and Status columns
                        table_style.extend([
                            ('BACKGROUND', (2, i), (2, i), colors.Color(red=240/255, green=129/255, blue=129/255)),   # Check In
                            ('TEXTCOLOR',  (2, i), (2, i), colors.black),
                            ('BACKGROUND', (3, i), (3, i), colors.Color(red=240/255, green=129/255, blue=129/255)),   # Check Out
                            ('TEXTCOLOR',  (3, i), (3, i), colors.black),
                            ('BACKGROUND', (4, i), (4, i), colors.Color(red=240/255, green=129/255, blue=129/255)),   # Status
                            ('TEXTCOLOR',  (4, i), (4, i), colors.black),
                        ])
                    elif status_type == 'late':
                        # Yellow background for Check In, Check Out, and Status columns
                        table_style.extend([
                            ('BACKGROUND', (2, i), (2, i), colors.Color(red=245/255, green=241/255, blue=78/255)),  # Check In
                            ('TEXTCOLOR',  (2, i), (2, i), colors.black),
                            ('BACKGROUND', (3, i), (3, i), colors.Color(red=245/255, green=241/255, blue=78/255)),  # Check Out
                            ('TEXTCOLOR',  (3, i), (3, i), colors.black),
                            ('BACKGROUND', (4, i), (4, i), colors.Color(red=245/255, green=241/255, blue=78/255)),  # Status
                            ('TEXTCOLOR',  (4, i), (4, i), colors.black),
                        ])
                    # Present and Holiday remain white (no color)
                
                table.setStyle(TableStyle(table_style))
                elements.append(table)
            

            # Build PDF
            doc.build(elements, canvasmaker=lambda *args, **kwargs: NumberedCanvas(*args, request=request, **kwargs))
            
            # Get PDF from buffer
            pdf = buffer.getvalue()
            buffer.close()
            
            # Create response
            response = HttpResponse(content_type='application/pdf')
            month_name = calendar.month_name[month]
            filename = f"Bulk_Attendance_Report_{month_name}_{year}.pdf"
            response['Content-Disposition'] = f'attachment; filename="{filename}"'
            response.write(pdf)
            
            # Log the report generation
            self.create_log(
                request=request,
                action='PDF_REPORT',
                model_name='AttendanceRecord',
                changes={
                    'report_type': 'bulk_employee_attendance_pdf',
                    'employee_ids': employee_ids,
                    'location_id': location_id,
                    'month': month,
                    'year': year,
                    'company_id': company_id,
                    'total_employees': len(employees),
                    'file_name': filename
                }
            )
            
            return response
            
        except Exception as e:
            import traceback
            traceback.print_exc()
            return Response(
                {"detail": f"Error generating PDF: {str(e)}"},
                status=status.HTTP_400_BAD_REQUEST
            )
        
    @action(detail=False, methods=['GET'], url_path='download-temp')
    def download_temp_excel(self, request):
        try:
            export = Export(request)
            response, status_code = export.export_saved_file()
            if isinstance(response, HttpResponse):
                return response
            return Response(response, status=status_code)
        except Exception as e:
            return Response({'error': f'{str(e)}'}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)