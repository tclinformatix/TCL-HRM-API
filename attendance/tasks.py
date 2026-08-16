# attendance/tasks.py
from celery import shared_task,current_task
from celery.utils.log import get_task_logger
from django.utils import timezone
from django.db import transaction
from django.db.models import Q
from datetime import datetime, timedelta, time
from .models import AttendanceSettings, AttendanceRecord, WorkShift, AttendanceStatus
from .biotime_service import BiotimeService
from business_company.models import Company,CompanyLocation
from employee.models import EmployeeBasicInformation, EmployeeWorkSchedule
from .attendance_lock import AttendanceLock
from notification.utils.service import notification_service
from system_manager.utils.private_user_data import PrivateUserData
import os, uuid
from django.conf import settings
from authentication.models import HRMUser
from attendance.utils.utils_attendance_record_export.utils_export_attendance_record import ExportAttendanceRecordUtils
from audit.utils import log_system_action

logger = get_task_logger(__name__)

class _TaskRequest:
    def __init__(self, params: dict, user):
        self.query_params = params
        self.user = user
        self.META = {}

@shared_task
def generate_company_monthly_excel_report(date_str, company_id, location_id, department_id, requesting_user_id):
    try:
        user = HRMUser.objects.get(id=requesting_user_id)
        company = Company.objects.get(id=company_id)

        fake_request = _TaskRequest(
            params={
                'date':          date_str,
                'company_id':    company_id,
                'location_id':   location_id,
                'department_id': department_id,
            },
            user=user,
        )

        export_utils = ExportAttendanceRecordUtils(fake_request)
        result = export_utils.export_company_monthly_calendar_attendance_excel()

        # result is (HttpResponse, status_code) on success, (dict, status_code) on error
        if isinstance(result, tuple):
            response_obj, status_code = result
        else:
            logger.error("Unexpected return from export_company_monthly_calendar_attendance_excel")
            return

        if not hasattr(response_obj, 'content'):
            logger.error(f"Excel export failed: {response_obj}")
            return

        # ── Save file to temporary directory ──────────────────────────────────
        token    = str(uuid.uuid4())
        temp_dir = os.path.join(settings.MEDIA_ROOT, 'Temporary_Files')
        os.makedirs(temp_dir, exist_ok=True)

        # Derive filename from Content-Disposition header
        content_disp = response_obj.get('Content-Disposition', '')
        raw_filename  = content_disp.split('filename=')[-1].strip('"') if 'filename=' in content_disp else 'report.xlsx'
        file_name     = f"{token}_{raw_filename}"
        file_path     = os.path.join(temp_dir, file_name)

        with open(file_path, 'wb') as f:
            f.write(response_obj.content)

        # ── Notification ──────────────────────────────────────────────────────
        if os.environ.get('PROJECT_ENVIRONMENT') == 'development':
            api_base = os.environ.get('API_DEVELOPMENT_BASE_LINK', '')
        else:
            api_base = os.environ.get('API_PRODUCTION_BASE_LINK', '')

        download_link = f"{api_base}api/service_attendance/attendance-records/download-temp/?token={token}"

        notification = notification_service.create_notification(
            title='Monthly Attendance Excel Report Ready',
            description='Your monthly attendance Excel report has been generated. Click to download.',
            notification_type='info',
            link=download_link,
            company=company,
            created_by=user,
        )
        notification_service.send_to_user(notification, user)

    except Exception as e:
        logger.error(f"[generate_company_monthly_excel_report] {str(e)}", exc_info=True)

@shared_task
def sync_biotime(company_id, start_date, end_date, location_id, sync_by):

    try:
        company_id = int(company_id)
        location_id = int(location_id) if location_id else None

        company = Company.objects.get(pk=company_id)
        biotime_service = BiotimeService(company_id)

        # Parse Dates
        start_date_formatted = datetime.strptime(start_date, "%Y-%m-%d").date()
        end_date_formatted = datetime.strptime(end_date, "%Y-%m-%d").date()

        # User allowed locations
        user_companies, user_locations = PrivateUserData._get_user_company_and_location_by_username(sync_by)
        allowed_location_ids = [loc.id for loc in user_locations]

        # Check location permission
        location = None
        if location_id:
            if location_id not in allowed_location_ids:
                title = f"Error in Biotime Sync for {start_date_formatted:%d-%m-%Y} to {end_date_formatted:%d-%m-%Y}"
                link = notification_service.generate_link(
                    f"attendance/record-attendance?date={start_date_formatted:%d-%m-%Y}"
                )
                notification = notification_service.create_notification(
                    title=title,
                    link=link,
                    description=f"You do not have permission to sync for this location.",
                    company=company
                )
                notification_service.send_to_user(notification, sync_by)
                return

            location = CompanyLocation.objects.filter(pk=location_id)
        else:
            location = CompanyLocation.objects.filter(pk__in=allowed_location_ids)

        try:
            attendance_settings = AttendanceSettings.objects.get(company=company)
        except AttendanceSettings.DoesNotExist:
            logger.error(f"No attendance settings found for company {company.name}")
            return {'success': False, 'error': f'No attendance settings for company {company.name}'}

        # Process Dates
        current_date = start_date_formatted
        while current_date <= end_date_formatted:
            formatted_date = current_date.strftime("%Y-%m-%d")
            all_records = biotime_service.fetch_all_records(formatted_date)
            for loc in location:
                biotime_service.process_employee_attendance(all_records, formatted_date, company_id,attendance_settings.strict_attendance,loc)
            current_date += timedelta(days=1)

        # Success Notification
        title = f"Biotime Sync Completed for {start_date_formatted:%d-%m-%Y} to {end_date_formatted:%d-%m-%Y}"
        link = notification_service.generate_link(
            f"attendance/record-attendance?date={start_date_formatted:%d-%m-%Y}"
        )
        notification = notification_service.create_notification(
            title=title,
            link=link,
            description=f"Sync from Biotime has been successfully completed.",
            company=company
        )
        notification_service.send_to_user(notification, sync_by)

    except Exception as e:
        logger.error(f"[Biotime Sync Error] {str(e)}", exc_info=True)


    
@shared_task(bind=True) #binds allows us to use self in the shared task methods
def process_company_attendance(self,company_id: str, date: str = None, periodic_task_name: str = None, process_previous_day: bool = False):

    try:
        print(f"RUNNING TASK PROCESS COMPANY ATTENDANCE - COMPANY ID:{company_id}\n\n")
        logger.info(f"Starting attendance processing for company {company_id}")
        # The periodic tasks encode their workshift id as the name prefix. Callers that
        # invoke this task directly (process_all_companies_attendance, ad-hoc runs) pass
        # no name at all - that used to raise AttributeError here.
        workshift = None
        if periodic_task_name:
            workshift_id = periodic_task_name.split('_')[0]
            workshift = WorkShift.objects.filter(id=workshift_id).first()
            if workshift is None:
                logger.warning(f"No workshift {workshift_id} for periodic task {periodic_task_name}")
        locations = workshift.location.all() if workshift else None
        # Get company
        try:
            company = Company.objects.get(id=company_id)
        except Company.DoesNotExist:
            logger.error(f"Company {company_id} not found")
            return {'success': False, 'error': f'Company {company_id} not found'}
        
        # Get attendance settings (back to OneToOne)
        try:
            attendance_settings = AttendanceSettings.objects.get(company=company)
        except AttendanceSettings.DoesNotExist:
            logger.error(f"No attendance settings found for company {company.name}")
            return {'success': False, 'error': f'No attendance settings for company {company.name}'}
        
        # Get all locations for the company
        all_locations = CompanyLocation.objects.filter(company=company)
        if not all_locations.exists():
            logger.error(f"No locations found for company {company.name}")
            return {'success': False, 'error': f'No locations found for company {company.name}'}
        if locations:
            all_locations = locations
        
        # Use provided date, else today - or yesterday for the night-shift end-of-day
        # run, which closes out the previous day's shift.
        if not date:
            target_date = timezone.now().date()
            if process_previous_day:
                target_date = target_date - timedelta(days=1)
            date = target_date.strftime('%Y-%m-%d')
        
        # Check biometric tracking once (applies to all locations)
        if 'biometric' not in attendance_settings.tracking_methods:
            logger.info(f"Biometric tracking not enabled for company {company.name}")
            return {
                'success': True,
                'message': 'Biometric tracking not enabled',
                'tracking_methods': list(attendance_settings.tracking_methods),
                'processed': False
            }
        
        # Process each location for holidays and attendance
        location_results = []
        holiday_locations = []
        processed_locations = []

        biotime_service = BiotimeService(company_id)
        all_records = biotime_service.fetch_all_records(date)
        
        for location in all_locations:
            # Process attendance for this location
            try:
                result = biotime_service.process_employee_attendance(all_records, date, company_id,attendance_settings.strict_attendance,location)
                
                location_results.append({
                    'location_id': location.id,
                    'location_name': location.name,
                    'status': 'processed',
                    'message': f'Attendance processed successfully for location {location.name}',
                    'processed': True,
                    'attendance_result': result
                })
                processed_locations.append(location.name)
                logger.info(f"Completed attendance processing for location {location.name}")
                
            except Exception as e:
                location_results.append({
                    'location_id': location.id,
                    'location_name': location.name,
                    'status': 'error',
                    'message': f'Error processing attendance for location {location.name}: {str(e)}',
                    'processed': False
                })
                logger.error(f"Error processing attendance for location {location.name}: {str(e)}")
        
        # Prepare final result
        final_result = {
            'success': True,
            'company_id': company_id,
            'company_name': company.name,
            'date': date,
            'total_locations': len(all_locations),
            'holiday_locations': holiday_locations,
            'processed_locations': processed_locations,
            'location_results': location_results,
            'processed': len(processed_locations) > 0
        }
             
        return final_result
        
    except Exception as e:
        logger.error(f"Error processing attendance for company {company_id}: {str(e)}")
        return {'success': False, 'error': str(e)}


@shared_task
def mark_absent_employees(company_id: str, date: str):
    """
    Mark employees as absent if they haven't punched in for the day.
    Skips marking if the date is a holiday.
    """
    try:
        logger.info(f"Marking absent employees for company {company_id} on {date}")
        
        # Parse date
        attendance_date = datetime.strptime(date, '%Y-%m-%d').date()
        
        # Get company
        try:
            company = Company.objects.get(id=company_id)
        except Company.DoesNotExist:
            logger.error(f"Company {company_id} not found")
            return {'success': False, 'error': f'Company {company_id} not found'}
        
        # Import Holiday model
        from business_company.models import Holiday
        
        # Check if the date is a holiday - if so, skip marking absent
        if Holiday.is_date_off(company, attendance_date):
            logger.info(f"{date} is a holiday for company {company.name} - skipping absent marking")
            return {
                'success': True,
                'message': f'{date} is a holiday - no absent marking needed',
                'holiday': True,
                'absent_count': 0,
                'date': date,
                'company_id': company_id
            }
        
        # Get all active employees of the company
        active_employees = EmployeeBasicInformation.objects.filter(
            employee_company_id=company_id,
            employee_status='Active'
        )
        
        absent_count = 0
        
        with transaction.atomic():
            for employee in active_employees:
                # Check if employee has a work schedule for this date
                work_schedule = EmployeeWorkSchedule.objects.filter(
                    employee=employee,
                    effective_from__lte=attendance_date,
                    effective_to__gte=attendance_date,
                    is_current=True
                ).first()
                
                if not work_schedule:
                    continue  # Skip if no work schedule
                
                # Check if attendance record exists
                attendance_exists = AttendanceRecord.objects.filter(
                    employee=employee,
                    date=attendance_date
                ).exists()
                
                if not attendance_exists:
                    # Create absent record
                    AttendanceRecord.objects.create(
                        employee=employee,
                        date=attendance_date,
                        check_in_time=None,
                        check_out_time=None,
                        status=AttendanceStatus.ABSENT,
                        check_in_method=None,
                        check_out_method=None,
                        check_in_location='N/A',
                        check_out_location='N/A',
                        workhours=0,
                        overtime_hours=0,
                        is_regularized=False,
                        notes='Auto-marked absent - No punch records found'
                    )
                    absent_count += 1
                    logger.info(f"Marked {employee.employee_id} as absent")
        
        logger.info(f"Marked {absent_count} employees as absent for {date}")
        return {
            'success': True,
            'absent_count': absent_count,
            'date': date,
            'company_id': company_id
        }
        
    except Exception as e:
        logger.error(f"Error marking absent employees: {str(e)}")
        return {'success': False, 'error': str(e)}


@shared_task
def process_all_companies_attendance():
    """
    Process attendance for all companies that have attendance settings.
    This task should be scheduled to run daily.
    """
    try:
        logger.info("Starting daily attendance processing for all companies")
        
        # Get all companies with attendance settings
        companies_with_settings = AttendanceSettings.objects.select_related('company').all()
        
        results = []
        for settings in companies_with_settings:
            company = settings.company
            
            # Check if biometric tracking is enabled
            if 'biometric' in settings.tracking_methods:
                result = process_company_attendance.delay(str(company.id))
                results.append({
                    'company_id': str(company.id),
                    'company_name': company.name,
                    'task_id': result.id
                })
                logger.info(f"Queued attendance processing for {company.name}")
            else:
                logger.info(f"Skipping {company.name} - biometric tracking not enabled")
        
        return {
            'success': True,
            'companies_processed': len(results),
            'results': results
        }
        
    except Exception as e:
        logger.error(f"Error in daily attendance processing: {str(e)}")
        return {'success': False, 'error': str(e)}


@shared_task
def check_late_arrivals(company_id: str, date: str = None, workshift_id: str = None):
    """
    Check for late arrivals and update attendance status after grace period.
    Now supports checking for specific workshift.
    """
    try:
        print(f"RUNNING TASK CHECK LATE ARRIVALS - COMPANY ID:{company_id}\n\n")
        logger.info(f"Checking late arrivals for company {company_id}, workshift {workshift_id}")
        
        if not date:
            date = timezone.now().date()
        else:
            date = datetime.strptime(date, '%Y-%m-%d').date()
        
        # Base query for attendance records. .mutable() keeps this off locked periods
        # and off records a human has regularized - a manually entered 'present' day
        # must not be flipped to 'late' by an automated sweep.
        attendance_query = AttendanceRecord.objects.mutable().filter(
            employee__employee_company_id=company_id,
            date=date,
            status=AttendanceStatus.PRESENT  # Only check present employees
        ).select_related('employee')
        
        # If specific workshift is provided, filter by employees with that workshift
        if workshift_id:
            try:
                workshift = WorkShift.objects.get(id=workshift_id)
                # Get employees with this specific workshift
                from employee.models import EmployeeWorkSchedule
                employees_with_shift = EmployeeWorkSchedule.objects.filter(
                    workshift=workshift,
                    effective_from__lte=date,
                    effective_to__gte=date,
                    is_current=True
                ).values_list('employee_id', flat=True)
                
                attendance_query = attendance_query.filter(
                    employee_id__in=employees_with_shift
                )
                logger.info(f"Filtering for workshift: {workshift.name}")
                
            except WorkShift.DoesNotExist:
                logger.warning(f"Workshift {workshift_id} not found, checking all employees")
        
        attendance_records = attendance_query
        late_count = 0
        
        with transaction.atomic():
            for record in attendance_records:
                # Get employee's work schedule
                work_schedule = EmployeeWorkSchedule.objects.filter(
                    employee=record.employee,
                    effective_from__lte=date,
                    effective_to__gte=date,
                    is_current=True
                ).first()
                
                if not work_schedule:
                    continue
                
                workshift = work_schedule.workshift
                
                # If checking for specific workshift, ensure it matches
                if workshift_id and str(workshift.id) != workshift_id:
                    continue
                
                # Calculate expected check-in time with grace period
                expected_time = datetime.combine(date, workshift.start_time)
                
                if timezone.is_aware(record.check_in_time):
                    expected_time = timezone.make_aware(expected_time)
                elif timezone.is_aware(expected_time):
                    expected_time = timezone.make_naive(expected_time)

                grace_time = expected_time + timedelta(minutes=workshift.grace_period_minutes)

                if workshift.is_24_hour_shift:
                    hours_diff = (record.check_in_time - expected_time).total_seconds() / 3600
                    is_late = (record.check_in_time > grace_time) and (0 <= hours_diff <= 24)
                else:
                    is_late = record.check_in_time and record.check_in_time > grace_time
                
                # Update status if late
                if is_late:
                    record.status = AttendanceStatus.LATE
                    record.notes = f"{record.notes or ''}\nMarked late - arrived after grace period ({workshift.name})".strip()
                    record.save()
                    late_count += 1
                    logger.info(f"Marked {record.employee.employee_id} as late for {workshift.name}")
        
        logger.info(f"Found {late_count} late arrivals for {date}")
        print("FINISHED RUNNING CHECK LATE ARRIVALS\n\n")

        if late_count:
            # This task silently rewrites status on records nobody is watching, so the
            # sweep needs to leave a trace even though it is not per-record.
            log_system_action(
                action='UPDATE',
                model_name='AttendanceRecord',
                record_id=f'late-check-{company_id}-{date}',
                operation=f'Marked {late_count} record(s) late for {date}',
                actor_label='Late Arrival Check',
                changes={
                    'action': 'LATE_CHECK_SWEEP',
                    'company_id': str(company_id),
                    'workshift_id': str(workshift_id) if workshift_id else None,
                    'date': str(date),
                    'records_marked_late': late_count,
                },
            )
        
        return {
            'success': True,
            'late_count': late_count,
            'date': str(date),
            'company_id': company_id,
            'workshift_id': workshift_id
        }
        
    except Exception as e:
        logger.error(f"Error checking late arrivals: {str(e)}")
        return {'success': False, 'error': str(e)}


@shared_task
def generate_daily_attendance_report(company_id: str, date: str = None):
    """
    Generate daily attendance report for a company.
    """
    try:
        print(f"RUNNING TASK GENERATE DAILY ATTENDANCE REPORT, COMPANY ID-{company_id}\n\n")
        logger.info(f"Generating daily attendance report for company {company_id}")
        
        if not date:
            date = timezone.now().date()
        else:
            date = datetime.strptime(date, '%Y-%m-%d').date()
        
        # Get company
        company = Company.objects.get(id=company_id)
        
        # Import Holiday model
        from business_company.models import Holiday
        
        # Check if the date is a holiday
        is_holiday = Holiday.is_date_off(company, date)
        holiday_info = None
        
        if is_holiday:
            # Try to get holiday details
            holiday = Holiday.objects.filter(
                company_id=company_id
            ).filter(
                Q(date=date) | 
                Q(date__lte=date, end_date__gte=date) |
                Q(is_recurring_monthly=True, date__day=date.day) |
                Q(is_recurring_yearly=True, date__day=date.day, date__month=date.month)
            ).first()
            
            if not holiday:
                # Check weekly holidays
                day_name = date.strftime('%A').lower()
                holiday = Holiday.objects.filter(
                    company_id=company_id,
                    is_recurring_weekly=True,
                    non_working_days__icontains=day_name
                ).first()
            
            if holiday:
                holiday_info = {
                    'name': holiday.name,
                    'type': 'weekly' if holiday.is_recurring_weekly else 
                           'monthly' if holiday.is_recurring_monthly else 
                           'yearly' if holiday.is_recurring_yearly else 'one-time'
                }
        
        # Get attendance statistics
        attendance_records = AttendanceRecord.objects.filter(
            employee__employee_company_id=company_id,
            date=date
        )
        
        total_employees = EmployeeBasicInformation.objects.filter(
            employee_company_id=company_id,
            employee_status='Active'
        ).count()
        
        present_count = attendance_records.filter(status=AttendanceStatus.PRESENT).count()
        absent_count = attendance_records.filter(status=AttendanceStatus.ABSENT).count()
        late_count = attendance_records.filter(status=AttendanceStatus.LATE).count()
        half_day_count = attendance_records.filter(status='half_day').count()
        on_leave_count = attendance_records.filter(status='on_leave').count()
        
        # Department-wise breakdown
        department_stats = {}
        departments = attendance_records.values_list('employee__employee_department__name', flat=True).distinct()
        
        for dept in departments:
            if dept:
                dept_records = attendance_records.filter(employee__employee_department__name=dept)
                department_stats[dept] = {
                    'present': dept_records.filter(status=AttendanceStatus.PRESENT).count(),
                    'absent': dept_records.filter(status=AttendanceStatus.ABSENT).count(),
                    'late': dept_records.filter(status=AttendanceStatus.LATE).count(),
                    'half_day': dept_records.filter(status='half_day').count(),
                    'on_leave': dept_records.filter(status='on_leave').count(),
                    'total': dept_records.count()
                }
        
        report = {
            'success': True,
            'company_name': company.name,
            'date': str(date),
            'is_holiday': is_holiday,
            'holiday_info': holiday_info,
            'summary': {
                'total_employees': total_employees,
                'present': present_count,
                'absent': absent_count,
                'late': late_count,
                'half_day': half_day_count,
                'on_leave': on_leave_count,
                'attendance_rate': round((present_count / total_employees * 100), 2) if total_employees > 0 else 0
            },
            'department_breakdown': department_stats
        }
        
        logger.info(f"Generated attendance report for {company.name}: {report['summary']}")
        print("FINISHED RUNNING GENERATE DAILY REPORT\n\n")
        return report
        
    except Exception as e:
        logger.error(f"Error generating attendance report: {str(e)}")
        return {'success': False, 'error': str(e)}


# Utility function to determine next run time for a company
def get_next_attendance_run_time(company_id: str):
    """
    Calculate the next run time for attendance processing based on company settings.
    Skips holidays when determining the next run time.
    """
    try:
        attendance_settings = AttendanceSettings.objects.get(company_id=company_id)
        company = attendance_settings.company
        
        # Import Holiday model
        from business_company.models import Holiday
        
        # Get current time
        now = timezone.now()
        today = now.date()
        current_weekday = now.strftime('%A').lower()
        
        # Find next working day that is not a holiday
        days_ahead = 0
        max_days_to_check = 365  # Prevent infinite loop
        
        while days_ahead < max_days_to_check:
            check_date = today + timedelta(days=days_ahead)
            weekday = check_date.strftime('%A').lower()
            
            # Check if it's a working day
            if weekday in attendance_settings.working_days:
                # Check if it's not a holiday
                if not Holiday.is_date_off(company, check_date):
                    # Found a valid working day that's not a holiday
                    
                    # Get earliest work shift start time for this company
                    earliest_shift = WorkShift.objects.filter(
                        company=attendance_settings.company
                    ).order_by('start_time').first()
                    
                    if earliest_shift:
                        # Add grace period to start time
                        run_time = datetime.combine(
                            check_date,
                            earliest_shift.start_time
                        ) + timedelta(minutes=earliest_shift.grace_period_minutes)
                        
                        # If the calculated time is in the past, move to next working day
                        if run_time <= now:
                            days_ahead += 1
                            continue
                        
                        logger.info(f"Next attendance run for {company.name}: {run_time} (skipping holidays)")
                        return run_time
                    else:
                        # Default to 9 AM if no shifts found
                        run_time = datetime.combine(check_date, time(9, 0))
                        if run_time <= now:
                            days_ahead += 1
                            continue
                        return run_time
            
            days_ahead += 1
        
        logger.warning(f"Could not find a valid run time within {max_days_to_check} days for company {company.name}")
        return None
        
    except Exception as e:
        logger.error(f"Error calculating next run time: {str(e)}")
        return None
    
@shared_task
def auto_lock_attendance(company_id: str = None):
    """
    Auto lock attendance for a specific company or all companies.
    """
    try:
        print("running task - AUTO LOCK ATTENDANCE")

        if company_id:
            # Lock for specific company
            locked_count = AttendanceLock.check_and_lock_attendance(company_id=company_id)
            logger.info(f"Auto-lock completed for company {company_id}. Locked attendance for {locked_count} records.")
        else:
            # Lock for all companies (legacy behavior)
            locked_count = AttendanceLock.check_and_lock_attendance()
            logger.info(f"Auto-lock completed for all companies. Locked attendance for {locked_count} companies.")

        
        print("FINISHED RUNNING AUTO LOCK ATTENDANCE")
        return {
            'success': True,
            'locked_companies': locked_count,
            'company_id': company_id,
            'date': timezone.now().date().isoformat()
        }
        
    except Exception as e:
        logger.error(f"Error in auto-lock task: {str(e)}")
        return {
            'success': False,
            'error': str(e),
            'company_id': company_id
        }