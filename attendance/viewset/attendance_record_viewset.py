# attendance/attendance_record_viewset.py
from datetime import datetime
from rest_framework import viewsets, status
from rest_framework.decorators import action
from rest_framework.response import Response
from rest_framework.permissions import IsAuthenticated
from django.utils import timezone
from django.db.models import Count
from datetime import datetime, date, timedelta
import logging
import uuid
from ..models import AttendanceRecord,AttendanceSettings, AttendanceRegularizationRequest, AttendanceStatus
from ..metrics import attendance_rate, format_rate
from attendance.audit_snapshot import attendance_snapshot
from employee.models import EmployeeBasicInformation,EmployeeWorkSchedule
from audit.models import CRUDLog
from ..biotime_service import BiotimeService
from business_company.models import Company, Holiday
import pytz
from django.http import HttpResponse
import os
from notification.utils.service import notification_service
from datetime import timedelta
from system_manager.utils.private_user_data import PrivateUserData
from django.db import models
from ..attendance_lock import AttendanceLock
from attendance.utils.utils_holiday.utils_employee_specific_holiday import EmployeeSpecificHolidayUtil
from attendance.report_context import ReportContext
from attendance.shift_resolver import resolve_window, resolve_windows
from attendance.utils.utils_attendance_record_export.utils_export_attendance_record import ExportAttendanceRecordUtils
from attendance.tasks import sync_biotime, generate_company_monthly_excel_report
from django.conf import settings
from system_manager.utils.export import Export
from ..utils.utils_attendance_record.utils_attendance_record import AttendanceRecordUtil
from ..utils.utils_attendance_analytics.utils_attendance_analytics import AttendanceAnalyticsUtil
from system_manager.utils.error_handler import flatten_error
from ..serializers.attendance_record_serializer import AttendanceRecordSerializer
from system_manager.utils.audit_history_utils import get_instance_history,get_model_history
from system_manager.utils.audit_history_utils import HistoryNotFound, scoped_instance_history
from manage_permissions.manage_permission_decorators import require_permission
from manage_permissions.crud_permissions import permission_gated_crud

WEEKLY_HOLIDAYS = 'Weekly Holidays'

logger = logging.getLogger(__name__)


def _shift_summary_payload(window, format_hours):
    """
    The ``work_schedule`` block reports render for an employee.

    Built from a resolved :class:`~attendance.shift_resolver.ShiftWindow`, so a night
    shift reports a positive duration and a 24-hour shift reports 24 - both of which
    the previous inline ``combine(today, end) - combine(today, start)`` got wrong.
    """
    if window is None or window.workshift is None:
        return {
            'duty_duration_hours': "0 hrs 0 mints",
            'shift_start': 'N/A',
            'shift_end': 'N/A',
            'is_night_shift': False,
            'is_24_hour_shift': False,
        }

    return {
        'duty_duration_hours': format_hours(window.duration_hours) if window.duration_hours else "0 hrs 0 mints",
        'shift_start': window.workshift.start_time.strftime('%H:%M:%S'),
        'shift_end': window.workshift.end_time.strftime('%H:%M:%S'),
        'is_night_shift': window.is_night,
        'is_24_hour_shift': window.is_24h,
    }


def _resolve_attendance_settings(company):
    """
    The company's attendance settings, or an unsaved default when it has none.

    Every report did ``AttendanceSettings.objects.filter(company=company).first()``
    and then read ``.strict_attendance`` straight off the result. A company that has
    never had its attendance settings created returns ``None`` there, so the
    ``AttributeError`` fell through the method's blanket ``except`` and came back to
    the user as a 400 reading "'NoneType' object has no attribute
    'strict_attendance'" - on a report that has nothing to do with settings.

    An unsaved instance carries the model's own field defaults (non-strict, Asia/Dhaka
    timezone), which is exactly the behaviour a company without settings should get.
    """
    return (
        AttendanceSettings.objects.filter(company=company).first()
        or AttendanceSettings(company=company)
    )


@permission_gated_crud('record-attendance')
class AttendanceRecordViewSet(viewsets.ModelViewSet):
    """
    ViewSet for managing attendance records with both manual and automated.
    """
    queryset = AttendanceRecord.objects.all()
    serializer_class = AttendanceRecordSerializer
    permission_classes = [IsAuthenticated] 

    def get_queryset(self):
        # Every route that resolves a record (built-in CRUD, get_object actions)
        # is limited to the caller's companies.
        company_ids, _ = PrivateUserData._get_user_company_and_location(
            request=self.request, only_id=True
        )
        return AttendanceRecord.objects.filter(employee__employee_company__in=company_ids)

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
        """
        Get non-working days for a company.

        Kept for callers outside the report paths. Inside a per-day loop use
        ``ReportContext.is_weekend`` instead - this issues a query every call, and an
        unguarded ``.get()`` at that, which raises when a company has no "Weekly
        Holidays" row or more than one.
        """
        holidays = company.holidays.get(name=WEEKLY_HOLIDAYS, is_recurring_weekly=True)
        holidays = holidays.non_working_days.split(',') if "," in holidays.non_working_days else [holidays.non_working_days]

        return holidays

    @staticmethod
    def _display_punches(ctx, employee, current_date, tz):
        """
        One day's punches, formatted for display, from the prefetched context.

        Punches are grouped by the shift that *owns* them, so an overnight shift's
        early-morning exit appears on the shift's own row rather than the next day's.
        """
        return [
            {
                'time': punch['time'].astimezone(tz).strftime('%H:%M:%S'),
                'location': punch['location'],
                'terminal': punch['terminal'],
            }
            for punch in ctx.punches_for(employee, current_date)
        ]

    @require_permission(['record-attendance'],['audit-view'])
    @action(detail=True, methods=['get'],url_path='history')
    def get_history(self,request,pk=None):
        try:
            history = scoped_instance_history(request, 'attendance.AttendanceRecord', company='employee__employee_company', location='employee__employee_working_location', model_name='AttendanceRecord',record_id=pk,label='Attendance Record')
            return Response(history, status=status.HTTP_200_OK)
        except HistoryNotFound as e:
            return Response({"error": str(e)}, status=status.HTTP_404_NOT_FOUND)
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

    @require_permission(['record-attendance'],['view'])
    @action(detail=False, methods=['GET'], url_path='analytics',url_name='analytics')
    def analytics(self, request):
        """
        Day-level attendance analytics for the records page, plus a short trend.

        Separate from ``list-attendance-records`` on purpose: it takes every filter
        that endpoint takes *except* ``status``, so the KPI cards - which are
        themselves the status filter - keep showing the whole day when one of them is
        clicked.
        """
        try:
            return Response(
                AttendanceAnalyticsUtil(request).analytics(), status=status.HTTP_200_OK
            )
        except Exception as e:
            return Response({"error": flatten_error(e)}, status=status.HTTP_400_BAD_REQUEST)

    @require_permission(['record-attendance'],['lock_unlock_attendance'])
    @action(detail=False, methods=['PATCH'], url_path='lock-attendance')
    def lock_attendance(self,request):
        try:
            company_id = request.data.get('company_id')
            start_date = request.data.get('start_date')
            end_date = request.data.get('end_date')

            if not company_id or not start_date or not end_date:
                return Response({'error': 'company_id, start_date and end_date are required'},status=status.HTTP_400_BAD_REQUEST)

            PrivateUserData.can_action(request, company_id)
            company = Company.objects.get(pk=company_id)
            start_date = datetime.strptime(start_date, "%Y-%m-%d").date()
            end_date = datetime.strptime(end_date, "%Y-%m-%d").date()
            if start_date > end_date:
                return Response({'error': 'start_date cannot be greater than end_date'},
                                status=status.HTTP_400_BAD_REQUEST)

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
            
            PrivateUserData.can_action(request, company_id)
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
            
            PrivateUserData.can_action(request, company_id, location_id)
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
    
    @require_permission(['record-attendance','employee-list'],['view','export'])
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
                PrivateUserData.can_action(request, company_id)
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
                    {"detail": f"Employee with ID {employee_id} not found."},
                    status=status.HTTP_404_NOT_FOUND
                )

            attendance_settings = _resolve_attendance_settings(company)
            strict_attendance = attendance_settings.strict_attendance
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
            # Everything the per-day loop below asks - the attendance record, whether
            # the day is a weekend or a holiday, the shift, pending markers, and the
            # punches - read once here instead of queried inside the loop. Punches in
            # particular used to be a full-company BioTime HTTP crawl per day.
            ctx = ReportContext(
                company, [employee], start_date, end_date, with_punches=strict_attendance,
            )
            company_tz_info = pytz.timezone(attendance_settings.time_zone)
            
            # Get employee's work schedule for the month
            # Duty duration comes from the resolved shift window for the period's
            # first day. The block this replaces had three separate defects: the
            # schedule lookup ignored NULL effective_to (so open-ended schedules were
            # invisible and the employee silently became a 10:00-18:00 day worker), the
            # window was built with `datetime.combine(date.today(), ...)` against
            # *today* rather than the day being reported, and a 24-hour shift measured
            # zero because the midnight roll was gated on the is_night_shift flag.
            duty_duration_hours = ctx.duty_duration_hours(employee, start_date)
            
            # Create detailed attendance data
            detailed_records = []
            total_worked_hours = 0
            total_regular_hours = 0
            total_overtime_hours = 0
            
            # Holiday tracking
            holiday_days = []
            weekend_days = []
            working_days_count = 0
            working_days_with_record = 0
            # Create a record for each day of the month
            current_date = start_date
            while current_date <= end_date:
                # Find attendance record for this date
                # Dict lookup on the prefetched context. `attendance_records` is a
                # lazy queryset, so filtering it inside the loop re-issued a SELECT
                # for every single day.
                attendance_record = ctx.record_for(employee, current_date)
                # Get weekday name
                weekday = current_date.strftime('%A')

                # Weekend, holiday and holiday details, all answered from the
                # prefetched calendar. This was five queries per day: one for the
                # company's weekly non-working days, one for the employee's own weekly
                # off, two inside Holiday.is_date_off, and one or two more to re-find
                # the very holiday row is_date_off had just matched and discarded.
                location = employee.employee_working_location
                is_weekend = ctx.is_weekend(current_date)
                employee_specific_holiday = ctx.calendar.has_specific_holiday(employee, current_date)
                is_holiday = ctx.is_holiday(employee, current_date)
                holiday_info = ctx.holiday_info(employee, current_date) if is_holiday else None
                
                # Determine if it's a non-working day (weekend OR holiday)
                is_non_working_day = is_weekend or is_holiday
                
                # Count working days (exclude weekends and holidays)
                if not is_non_working_day:
                    working_days_count += 1
                    if attendance_record:
                        working_days_with_record += 1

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
                    
                    if strict_attendance:
                        # Read from stored punches. This was a full-company BioTime
                        # HTTP crawl per day - 30 remote calls to render one employee's
                        # month - whose result was then thrown away except for this one
                        # person's rows.
                        try:
                            all_punches = self._display_punches(ctx, employee, current_date, company_tz_info)
                            
                            record_data = {
                                'employee_id': employee.employee_id,
                                'first_name': employee.employee_first_name,
                                'department_name': employee.employee_department.name if employee.employee_department else 'N/A',
                                'date': current_date.strftime('%Y-%m-%d'),
                                'weekday': weekday,
                                'clock_in': attendance_record.check_in_time.astimezone(pytz.timezone(attendance_settings.time_zone)).strftime('%H:%M:%S') if attendance_record.check_in_time else '--:--:--',
                                'clock_out': attendance_record.check_out_time.astimezone(pytz.timezone(attendance_settings.time_zone)).strftime('%H:%M:%S') if attendance_record.check_out_time else '--:--:--',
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
                                'clock_in': attendance_record.check_in_time.astimezone(pytz.timezone(attendance_settings.time_zone)).strftime('%H:%M:%S') if attendance_record.check_in_time else '--:--:--',
                                'clock_out': attendance_record.check_out_time.astimezone(pytz.timezone(attendance_settings.time_zone)).strftime('%H:%M:%S') if attendance_record.check_out_time else '--:--:--',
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
                            'clock_in': attendance_record.check_in_time.astimezone(pytz.timezone(attendance_settings.time_zone)).strftime('%H:%M:%S') if attendance_record.check_in_time else '--:--:--',
                            'clock_out': attendance_record.check_out_time.astimezone(pytz.timezone(attendance_settings.time_zone)).strftime('%H:%M:%S') if attendance_record.check_out_time else '--:--:--',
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

                # From the prefetched context - these were two EXISTS queries per day.
                record_data['leave_details'] = ctx.leave_details(employee, current_date)
                record_data['regularization_details'] = ctx.regularization_details(employee, current_date)
                record_data.update(self._editable_row_fields(attendance_record, employee, current_date, attendance_settings))

                detailed_records.append(record_data)
                current_date += timedelta(days=1)
            
            # Calculate summary statistics
            total_days = (end_date - start_date).days + 1
            weekends = len(weekend_days)
            holidays = len(holiday_days)
            
            # Get attendance statistics (only from actual attendance records)
            # One grouped aggregate rather than five separate COUNTs over the same
            # queryset, keyed on AttendanceStatus instead of repeated string literals.
            # `.order_by()` is not decoration. `attendance_records` carries
            # `.order_by('date')`, and Django folds any ordering field into the GROUP
            # BY - so this grouped by (status, date) and every count came back as 1.
            status_counts = dict(
                attendance_records.order_by()
                .values_list('status')
                .annotate(n=Count('status'))
                .values_list('status', 'n')
            )
            present_days = status_counts.get(AttendanceStatus.PRESENT, 0)
            absent_days = status_counts.get(AttendanceStatus.ABSENT, 0)
            late_days = status_counts.get(AttendanceStatus.LATE, 0)
            half_days = status_counts.get(AttendanceStatus.HALF_DAY, 0)
            on_leave_days = status_counts.get(AttendanceStatus.ON_LEAVE, 0)
            exchanged_leave_days = status_counts.get(AttendanceStatus.EXCHANGED_LEAVE, 0)

            # Working days that produced no record at all. Subtracting the whole
            # queryset's count was wrong - it also spans weekends and holidays, so a
            # period with more non-working records than working days went negative and
            # got clamped to 0, hiding the very gaps this number exists to surface.
            no_record_days = working_days_count - working_days_with_record

            # Shared definition - see attendance/metrics.py. This was present_days
            # alone, which disagreed with the same employee's own PDF export.
            attendance_percentage = attendance_rate(
                present=present_days, late=late_days, half_day=half_days,
                on_leave=on_leave_days, exchanged_leave=exchanged_leave_days,
                working_days=working_days_count,
            )
            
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
                    **_shift_summary_payload(
                        ctx.window_for(employee, start_date), self.format_hours_minutes
                    ),
                    'duty_duration_hours': f"{duty_duration_hours:.2f}",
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
                    'attendance_percentage': format_rate(attendance_percentage),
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
                'employee_eligible_leave_policies': self._eligible_leave_policies(employee),
                'detailed_attendance': detailed_records
            }
            
            return Response(response_data)
            
        except Exception as e:
            return Response({"detail": str(e)}, status=status.HTTP_400_BAD_REQUEST)
        
    @require_permission(['record-attendance','employee-list'],['view','export'])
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
                PrivateUserData.can_action(request, company_id)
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
                    {"detail": f"Employee with ID {employee_id} not found."},
                    status=status.HTTP_404_NOT_FOUND
                )
            
            attendance_settings = _resolve_attendance_settings(company)
            strict_attendance = attendance_settings.strict_attendance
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
            # Everything the per-day loop below asks - the attendance record, whether
            # the day is a weekend or a holiday, the shift, pending markers, and the
            # punches - read once here instead of queried inside the loop. Punches in
            # particular used to be a full-company BioTime HTTP crawl per day.
            ctx = ReportContext(
                company, [employee], start_date, end_date, with_punches=strict_attendance,
            )
            company_tz_info = pytz.timezone(attendance_settings.time_zone)
            
            # Get employee's work schedule for duty duration calculation
            # Duty duration comes from the resolved shift window for the period's
            # first day. The block this replaces had three separate defects: the
            # schedule lookup ignored NULL effective_to (so open-ended schedules were
            # invisible and the employee silently became a 10:00-18:00 day worker), the
            # window was built with `datetime.combine(date.today(), ...)` against
            # *today* rather than the day being reported, and a 24-hour shift measured
            # zero because the midnight roll was gated on the is_night_shift flag.
            duty_duration_hours = ctx.duty_duration_hours(employee, start_date)
            
            # Process each day of the week
            daily_records = []
            total_weekly_hours = 0
            total_regular_hours = 0
            total_overtime_hours = 0
            
            # Holiday and weekend tracking
            holiday_days = []
            weekend_days = []
            working_days_count = 0
            working_days_with_record = 0

            current_date = start_date
            while current_date <= end_date:
                # Find attendance record for this date
                # Dict lookup on the prefetched context. `attendance_records` is a
                # lazy queryset, so filtering it inside the loop re-issued a SELECT
                # for every single day.
                attendance_record = ctx.record_for(employee, current_date)
                
                # Get weekday name
                weekday = current_date.strftime('%A')
                
                # Check if it's a weekend using company's non-working days
                # Weekend, holiday and holiday details, all from the prefetched
                # calendar. This block was five queries per day: one for the company's
                # weekly non-working days, one for the employee's own weekly off, two
                # inside Holiday.is_date_off, and one or two more to re-find the very
                # holiday row is_date_off had already matched and thrown away.
                location = employee.employee_working_location
                is_weekend = ctx.is_weekend(current_date)
                employee_specific_holiday = ctx.calendar.has_specific_holiday(employee, current_date)
                is_holiday = ctx.is_holiday(employee, current_date)
                holiday_info = ctx.holiday_info(employee, current_date) if is_holiday else None
                
                # Determine if it's a non-working day (weekend OR holiday)
                is_non_working_day = is_weekend or is_holiday
                
                # Count working days (exclude weekends and holidays)
                if not is_non_working_day:
                    working_days_count += 1
                    if attendance_record:
                        working_days_with_record += 1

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
                    
                    # Punch data, read from stored punches rather than re-crawling
                    # the BioTime API once per day.
                    if strict_attendance:
                        try:
                            all_punches.extend(
                                self._display_punches(ctx, employee, current_date, company_tz_info)
                            )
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

                # From the prefetched context - these were two EXISTS queries per day.
                daily_record['leave_details'] = ctx.leave_details(employee, current_date)
                daily_record['regularization_details'] = ctx.regularization_details(employee, current_date)
                daily_record.update(self._editable_row_fields(attendance_record, employee, current_date, attendance_settings))

                daily_records.append(daily_record)
                current_date += timedelta(days=1)
            
            # Calculate summary statistics
            # One grouped aggregate rather than five separate COUNTs over the same
            # queryset, keyed on AttendanceStatus instead of repeated string literals.
            # `.order_by()` is not decoration. `attendance_records` carries
            # `.order_by('date')`, and Django folds any ordering field into the GROUP
            # BY - so this grouped by (status, date) and every count came back as 1.
            status_counts = dict(
                attendance_records.order_by()
                .values_list('status')
                .annotate(n=Count('status'))
                .values_list('status', 'n')
            )
            present_days = status_counts.get(AttendanceStatus.PRESENT, 0)
            absent_days = status_counts.get(AttendanceStatus.ABSENT, 0)
            late_days = status_counts.get(AttendanceStatus.LATE, 0)
            half_days = status_counts.get(AttendanceStatus.HALF_DAY, 0)
            on_leave_days = status_counts.get(AttendanceStatus.ON_LEAVE, 0)
            exchanged_leave_days = status_counts.get(AttendanceStatus.EXCHANGED_LEAVE, 0)

            # Working days that produced no record at all. Subtracting the whole
            # queryset's count was wrong - it also spans weekends and holidays, so a
            # period with more non-working records than working days went negative and
            # got clamped to 0, hiding the very gaps this number exists to surface.
            no_record_days = working_days_count - working_days_with_record

            # Shared definition - see attendance/metrics.py. This was present_days
            # alone, which disagreed with the same employee's own PDF export.
            attendance_percentage = attendance_rate(
                present=present_days, late=late_days, half_day=half_days,
                on_leave=on_leave_days, exchanged_leave=exchanged_leave_days,
                working_days=working_days_count,
            )
            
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
                    **_shift_summary_payload(
                        ctx.window_for(employee, start_date), self.format_hours_minutes
                    ),
                    'duty_duration_hours': f"{duty_duration_hours:.2f}",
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
                    'attendance_percentage': format_rate(attendance_percentage),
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
                'employee_eligible_leave_policies': self._eligible_leave_policies(employee),
                'daily_attendance': daily_records
            }
            
            return Response(response_data)
            
        except Exception as e:
            return Response({"detail": str(e)}, status=status.HTTP_400_BAD_REQUEST)
        
    @require_permission(['record-attendance','employee-list'],['view','export'])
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
                PrivateUserData.can_action(request, company_id)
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
                    {"detail": f"Employee with ID {employee_id} not found."},
                    status=status.HTTP_404_NOT_FOUND
                )

            attendance_settings = _resolve_attendance_settings(company)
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

            # Punches come from local storage, so rendering a daily report no longer
            # authenticates against BioTime and crawls the whole company's punches
            # inside the request.
            # Read unconditionally. `strict_attendance` decides how the day's *hours*
            # are computed (session pairing vs first-in/last-out); it says nothing
            # about whether punches exist. Gating the punch list on it meant every
            # non-strict company saw an empty "All Punch Times" table while its punches
            # sat in BiotimePunch - and a single read failure used to flip
            # `strict_attendance` off, misreporting the company's own mode back to the
            # client for the rest of the response.
            all_punches = []
            punch_fetch_error = None

            try:
                ctx = ReportContext(
                    company, [employee], target_date, target_date, with_punches=True,
                )
                all_punches = self._display_punches(
                    ctx, employee, target_date,
                    pytz.timezone(attendance_settings.time_zone),
                )
            except Exception as e:
                punch_fetch_error = f"Error reading punch data: {str(e)}"
            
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

            # Always present, so the client can render the punch log (or say there is
            # none) without having to know the company's attendance mode.
            response_data['punch_details'] = {
                'all_punch_times': all_punches,
                'total_punches': len(all_punches),
                'punch_fetch_error': punch_fetch_error
            }

            return Response(response_data)
            
        except Exception as e:
            return Response({"detail": str(e)}, status=status.HTTP_400_BAD_REQUEST)

    @require_permission(['record-attendance','employee-list'],['view','export'])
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
            
    @require_permission(['record-attendance','employee-list'],['excel_export'])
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

    @require_permission(['record-attendance','employee-list'],['view','export'])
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
        
    @require_permission(['record-attendance','employee-list'],['excel_export'])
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
        
    @require_permission(['record-attendance','employee-list'],['view','export'])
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
        
    @require_permission(['record-attendance','employee-list'],['excel_export'])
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
            
    @require_permission(['record-attendance'],['excel_export'])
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
        
    @require_permission(['record-attendance'],['view','export'])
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
    
    @require_permission(['record-attendance'],['excel_export'])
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
    
    @require_permission(['record-attendance'],['view','export'])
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
        
    @require_permission(['record-attendance'],['excel_export'])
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
    
    @require_permission(['record-attendance'],['view','export'])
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
           
    @require_permission(['record-attendance'],['excel_export'])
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

    @require_permission(['record-attendance'],['view'])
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
    
    @require_permission(['record-attendance','employee-list'],['view','export'])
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
        
    @require_permission(['record-attendance','employee-list'],['excel_export'])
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
                f'leave-management/employee-leave-management/{employee_leave.pk}'
                f'?company={employee_leave.employee.employee_company_id}'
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
    def _editable_row_fields(attendance_record, employee, current_date, attendance_settings):
        """Raw values the Weekly/Monthly report editor needs to edit a day in
        place: the display fields (capitalised status, HH:MM:SS or '--:--:--')
        are not round-trippable."""
        if not attendance_record:
            return {
                'has_record': False,
                'attendance_record_id': None,
                'raw_status': None,
                'is_locked': False,
                'leave_id': None,
                'leave_type_name': None,
                'manually_attendance_notes': None,
                'clock_in_hm': None,
                'clock_out_hm': None,
            }
        tz = pytz.timezone(attendance_settings.time_zone)
        leave_id = leave_type_name = None
        if attendance_record.status == AttendanceStatus.ON_LEAVE:
            from service_leave_management.models import LeaveRequest
            leave_request = LeaveRequest.objects.filter(
                employee=employee,
                leave_start_date__lte=current_date,
                leave_end_date__gte=current_date,
                status='Approved',
            ).select_related('leave_policy').first()
            if leave_request:
                leave_id = leave_request.leave_policy_id
                leave_type_name = leave_request.leave_policy.leave_type
        return {
            'has_record': True,
            'attendance_record_id': attendance_record.pk,
            'raw_status': attendance_record.status,
            'is_locked': bool(attendance_record.is_locked),
            'leave_id': leave_id,
            'leave_type_name': leave_type_name,
            'manually_attendance_notes': attendance_record.manually_attendance_notes,
            'clock_in_hm': attendance_record.check_in_time.astimezone(tz).strftime('%H:%M') if attendance_record.check_in_time else None,
            'clock_out_hm': attendance_record.check_out_time.astimezone(tz).strftime('%H:%M') if attendance_record.check_out_time else None,
        }

    @staticmethod
    def _eligible_leave_policies(employee):
        from service_leave_management.utils.utils_service_leavel_management import ServiceLeaveManagementUtils
        try:
            return ServiceLeaveManagementUtils.get_employee_eligible_leave_policies(employee=employee, include_details=False)
        except Exception:
            logging.getLogger(__name__).exception("Could not load eligible leave policies")
            return []

    @staticmethod
    def format_attendance_notes(obj):
        return AttendanceRecordUtil.get_display_notes(obj)
    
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

    @action(detail=False, methods=['GET'], url_path='ingest-health')
    def ingest_health(self, request):
        """
        Is attendance ingestion actually running?

        Deliberately answered by the **web** process, from stored state, with no
        dependency on Celery. Beat died at 04:15 one morning and nothing reported it -
        it could not, because anything scheduled to notice would have died with it.
        A check that runs when a person opens the page has no such blind spot.

        Scoped to the companies the caller can already see, through the same helper the
        rest of this viewset scopes by.
        """
        try:
            from attendance.ingest_health import health_for_companies

            companies, _locations = PrivateUserData._get_user_company_and_location(request)
            if not companies:
                return Response({'severity': 'ok', 'healthy': True, 'companies': []},
                                status=status.HTTP_200_OK)

            return Response(health_for_companies(companies), status=status.HTTP_200_OK)
        except Exception as e:
            return Response({'detail': f'{flatten_error(e)}'},
                            status=status.HTTP_500_INTERNAL_SERVER_ERROR)