# attendance/tasks.py
from celery import shared_task
from celery.utils.log import get_task_logger
from django.utils import timezone
from django.db import transaction
from django.db.models import Q
from datetime import datetime, timedelta, time
from .models import AttendanceSettings, AttendanceRecord, WorkShift
from .biotime_service import BiotimeService
from business_company.models import Company
from employee.models import EmployeeBasicInformation, EmployeeWorkSchedule
from .attendance_lock import AttendanceLock
from utils.services.email.automated_email_service import AutomatedEmailService
from django.core.cache import cache

logger = get_task_logger(__name__)

@shared_task
def sent_email_test():
    email_service = AutomatedEmailService()
    email_status, email_message, log_id = email_service.send_email(
        to_emails=['sahamimsak@gmail.com'],
        subject="HRM CELERY PRODUCTION",
        text_content=f"This is a test email to check whether celery is working on production for HRM",
        purpose='auth'
    )

@shared_task(bind=True, max_retries=2, default_retry_delay=300)  # 5 minute retry delay
def process_company_attendance(self, company_id: str, date: str = None):
    """
    Process attendance for a specific company on a given date with distributed locking.
    If no date is provided, uses today's date.
    """
    try:
        email_service = AutomatedEmailService()
        logger.info(f"🚀 Starting attendance processing for company {company_id}")
        
        # Get company
        try:
            company = Company.objects.get(id=company_id)
        except Company.DoesNotExist:
            logger.error(f"❌ Company {company_id} not found")
            return {'success': False, 'error': f'Company {company_id} not found'}
        
        # Get attendance settings
        try:
            attendance_settings = AttendanceSettings.objects.get(company=company)
        except AttendanceSettings.DoesNotExist:
            logger.error(f"❌ No attendance settings found for company {company.name}")
            return {'success': False, 'error': f'No attendance settings for company {company.name}'}
        
        # Use provided date or today
        if not date:
            date = timezone.now().date().strftime('%Y-%m-%d')
        
        # Parse date for holiday checking
        check_date = datetime.strptime(date, '%Y-%m-%d').date()
        
        # Import Holiday model
        from business_company.models import Holiday
        
        # Check if the date is a holiday
        if Holiday.is_date_off(company, check_date):
            logger.info(f"🏖️ {date} is a holiday for company {company.name}")
            return {
                'success': True,
                'message': f'{date} is a holiday',
                'holiday': True,
                'processed': False,
                'company_name': company.name
            }
        
        # Check if today is a working day
        weekday = check_date.strftime('%A').lower()
        if weekday not in attendance_settings.working_days:
            logger.info(f"📅 {date} is not a working day for company {company.name}")
            return {
                'success': True,
                'message': f'{date} is not a working day',
                'working_days': list(attendance_settings.working_days),
                'processed': False,
                'company_name': company.name
            }
        
        # Check if biometric tracking is enabled
        if 'biometric' not in attendance_settings.tracking_methods:
            logger.info(f"📱 Biometric tracking not enabled for company {company.name}")
            return {
                'success': True,
                'message': 'Biometric tracking not enabled',
                'tracking_methods': list(attendance_settings.tracking_methods),
                'processed': False,
                'company_name': company.name
            }
        
        # 🔒 COMPANY-LEVEL LOCK: Prevent parallel processing for same company-date
        company_lock_key = f"company-attendance-processing-{company_id}-{date}"
        
        # Try to acquire lock
        if not cache.add(company_lock_key, True, timeout=1800):  # 30-minute lock
            logger.warning(f"⏰ Another task is already processing attendance for {company.name} on {date}")
            
            # Retry logic for lock acquisition
            if self.request.retries < self.max_retries:
                retry_delay = self.default_retry_delay * (2 ** self.request.retries)  # Exponential backoff
                logger.info(f"🔄 Retrying in {retry_delay} seconds... (Attempt {self.request.retries + 1}/{self.max_retries + 1})")
                raise self.retry(countdown=retry_delay)
            else:
                logger.error(f"❌ Max retries reached for company {company.name} on {date}")
                return {
                    'success': False,
                    'error': f'Could not acquire processing lock after {self.max_retries} attempts',
                    'lock_failed': True,
                    'company_name': company.name,
                    'date': date
                }
        
        try:
            logger.info(f"🔒 Acquired processing lock for {company.name} on {date}")
            
            # Initialize BioTime service and process attendance
            biotime_service = BiotimeService(company_id)
            result = biotime_service.process_attendance_for_date(date, company_id)
            
            # Add additional context to result
            result['processed'] = True
            result['company_name'] = company.name
            result['date'] = date
            result['task_retries'] = self.request.retries
            
            if result.get('success'):
                logger.info(f"✅ Successfully processed attendance for {company.name} on {date}")
                logger.info(f"📊 Processed: {result.get('processed_count', 0)}, Errors: {result.get('error_count', 0)}")
                email_status, email_message, log_id = email_service.send_email(
                    to_emails=['sahamimsak@gmail.com'],
                    subject="HRM CELERY - FINISHED RUNNING ATASK PROCESS COMPANY ATTENDANCE",
                    text_content=f"FINISHED RUNNING TASK PROCESS COMPANY ATTENDANCE for HRM, company id = {company_id}",
                    purpose='auth'
                )
            else:
                logger.error(f"❌ Failed to process attendance for {company.name}: {result.get('error')}")
            
            return result
            
        finally:
            # Always release the lock
            cache.delete(company_lock_key)
            logger.info(f"🔓 Released processing lock for {company.name} on {date}")
        
    except Exception as e:
        logger.error(f"❌ Unexpected error processing attendance for company {company_id}: {str(e)}")
        
        # Retry on unexpected errors
        if self.request.retries < self.max_retries:
            retry_delay = self.default_retry_delay * (2 ** self.request.retries)
            logger.info(f"🔄 Retrying due to unexpected error... (Attempt {self.request.retries + 1}/{self.max_retries + 1})")
            raise self.retry(countdown=retry_delay, exc=e)
        
        return {
            'success': False, 
            'error': str(e),
            'company_id': company_id,
            'date': date,
            'task_retries': self.request.retries
        }
    
@shared_task
def process_company_attendance2(company_id: str, date: str = None):
    """
    Process attendance for a specific company on a given date.
    If no date is provided, uses today's date.
    """
    try:
        email_service = AutomatedEmailService()
        print(f"RUNNING TASK PROCESS COMPANY ATTENDANCE - COMPANY ID:{company_id}\n\n")
        logger.info(f"Starting attendance processing for company {company_id}")
        
        # Get company
        try:
            company = Company.objects.get(id=company_id)
        except Company.DoesNotExist:
            logger.error(f"Company {company_id} not found")
            return {'success': False, 'error': f'Company {company_id} not found'}
        
        # Get attendance settings
        try:
            attendance_settings = AttendanceSettings.objects.get(company=company)
        except AttendanceSettings.DoesNotExist:
            logger.error(f"No attendance settings found for company {company.name}")
            return {'success': False, 'error': f'No attendance settings for company {company.name}'}
        
        # Use provided date or today
        if not date:
            date = timezone.now().date().strftime('%Y-%m-%d')
        # Parse date for holiday checking
        check_date = datetime.strptime(date, '%Y-%m-%d').date()
        
        # Import Holiday model
        from business_company.models import Holiday
        
        # Check if the date is a holiday
        if Holiday.is_date_off(company, check_date):
            logger.info(f"{date} is a holiday for company {company.name}")
            return {
                'success': True,
                'message': f'{date} is a holiday',
                'holiday': True,
                'processed': False
            }
        
        # Check if today is a working day
        weekday = check_date.strftime('%A').lower()
        if weekday not in attendance_settings.working_days:
            logger.info(f"{date} is not a working day for company {company.name}")
            return {
                'success': True,
                'message': f'{date} is not a working day',
                'working_days': list(attendance_settings.working_days),
                'processed': False
            }
        
        # Check if biometric tracking is enabled
        if 'biometric' not in attendance_settings.tracking_methods:
            logger.info(f"Biometric tracking not enabled for company {company.name}")
            return {
                'success': True,
                'message': 'Biometric tracking not enabled',
                'tracking_methods': list(attendance_settings.tracking_methods),
                'processed': False
            }
        # Initialize BioTime service and process attendance
        biotime_service = BiotimeService(company_id)
        result = biotime_service.process_attendance_for_date(date, company_id)
        logger.info(f"Completed attendance processing for company {company.name}: {result}")
        result['processed'] = True

        email_status, email_message, log_id = email_service.send_email(
                to_emails=['sahamimsak@gmail.com'],
                subject="HRM CELERY - FINISHED RUNNING ATASK PROCESS COMPANY ATTENDANCE",
                text_content=f"FINISHED RUNNING TASK PROCESS COMPANY ATTENDANCE for HRM, company id = {company_id}",
                purpose='auth'
            )
        print("FINISHED RUNNING TASK PROCESS COMPANY ATTENDANCE\n\n")
        return result
        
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
                        status='absent',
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
        email_service = AutomatedEmailService()
        logger.info(f"Checking late arrivals for company {company_id}, workshift {workshift_id}")
        
        if not date:
            date = timezone.now().date()
        else:
            date = datetime.strptime(date, '%Y-%m-%d').date()
        
        # Base query for attendance records
        attendance_query = AttendanceRecord.objects.filter(
            employee__employee_company_id=company_id,
            date=date,
            status='present'  # Only check present employees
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
                
                # Update status if late
                if record.check_in_time and record.check_in_time > grace_time:
                    record.status = 'late'
                    record.notes = f"{record.notes or ''}\nMarked late - arrived after grace period ({workshift.name})".strip()
                    record.save()
                    late_count += 1
                    logger.info(f"Marked {record.employee.employee_id} as late for {workshift.name}")
        
        logger.info(f"Found {late_count} late arrivals for {date}")
        print("FINISHED RUNNING CHECK LATE ARRIVALS\n\n")
        email_status, email_message, log_id = email_service.send_email(
                to_emails=['sahamimsak@gmail.com'],
                subject="HRM CELERY - FINISHED RUNNING CHECK LATE ARRIVALS",
                text_content=f"FINISHED RUNNING CHECK LATE ARRIVALS for HRM",
                purpose='auth'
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
        
        present_count = attendance_records.filter(status='present').count()
        absent_count = attendance_records.filter(status='absent').count()
        late_count = attendance_records.filter(status='late').count()
        half_day_count = attendance_records.filter(status='half day').count()
        on_leave_count = attendance_records.filter(status='on leave').count()
        
        # Department-wise breakdown
        department_stats = {}
        departments = attendance_records.values_list('employee__employee_department__name', flat=True).distinct()
        
        for dept in departments:
            if dept:
                dept_records = attendance_records.filter(employee__employee_department__name=dept)
                department_stats[dept] = {
                    'present': dept_records.filter(status='present').count(),
                    'absent': dept_records.filter(status='absent').count(),
                    'late': dept_records.filter(status='late').count(),
                    'half_day': dept_records.filter(status='half day').count(),
                    'on_leave': dept_records.filter(status='on leave').count(),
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
        email_service = AutomatedEmailService()

        if company_id:
            # Lock for specific company
            locked_count = AttendanceLock.check_and_lock_attendance(company_id=company_id)
            logger.info(f"Auto-lock completed for company {company_id}. Locked attendance for {locked_count} records.")
        else:
            # Lock for all companies (legacy behavior)
            locked_count = AttendanceLock.check_and_lock_attendance()
            logger.info(f"Auto-lock completed for all companies. Locked attendance for {locked_count} companies.")

        email_status, email_message, log_id = email_service.send_email(
                to_emails=['sahamimsak@gmail.com'],
                subject="HRM CELERY - FINISHED RUNNING AUTO LOCK ATTENDANCE",
                text_content=f"FINISHED RUNNING AUTO LOCK ATTENDANCE for HRM",
                purpose='auth'
            )
        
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