import calendar
from django.utils import timezone
from .models import AttendanceRecord,AttendanceSettings
from business_company.models import Company
from audit.utils import log_system_action

class AttendanceLock:
    """Simple service to handle attendance locking using existing fields"""
    
    @staticmethod
    def check_and_lock_attendance(company_id:str=None):
        """
        Check all companies and lock previous month's attendance if needed
        This locks the PREVIOUS month when the lock day arrives
        """
        today = timezone.localdate()
        locked_count = 0
        last_day_of_month = calendar.monthrange(today.year, today.month)[1]
        
        # Get companies with auto-lock enabled for today's date
        auto_lock_enabled_companies = []
        if company_id:
            try:
                company = Company.objects.get(pk=company_id)
                try:
                    attendance_settings = AttendanceSettings.objects.filter(company=company).first()
                    if attendance_settings and attendance_settings.auto_lock_enabled:
                        # The beat row for lock days 29-31 fires on days 28-31, so the
                        # day is decided here, with the same clamp as the branch below.
                        if min(attendance_settings.lock_day_of_month, last_day_of_month) == today.day:
                            auto_lock_enabled_companies.append(company)
                except AttendanceSettings.DoesNotExist:
                    print(f"No attendance settings found for company {company.name}, skipping auto-lock check.")

            except Company.DoesNotExist:
                print(f"Company with this ID: {company_id}, was not found")
                return locked_count
        else:
            companies = Company.objects.all()
            for i in companies:
                try:
                    attendance_settings = AttendanceSettings.objects.filter(company=i).first()
                    if attendance_settings and attendance_settings.auto_lock_enabled:
                        # Day 29-31 falls back to the month's last day, or short months never lock.
                        if min(attendance_settings.lock_day_of_month, last_day_of_month) == today.day:
                            auto_lock_enabled_companies.append(i)
                except AttendanceSettings.DoesNotExist:
                    print(f"No attendance settings found for company {i.name}, skipping auto-lock check.")

        for company in auto_lock_enabled_companies:
            # Calculate previous month to lock
            if today.month == 1:
                lock_year = today.year - 1
                lock_month = 12
            else:
                lock_year = today.year
                lock_month = today.month - 1
            
            # Lock all attendance records for the previous month
            updated_count = AttendanceRecord.objects.filter(
                employee__employee_company=company,
                date__year=lock_year,
                date__month=lock_month,
                is_locked=False
            ).update(
                is_locked=True,
                locked_at=timezone.now()
            )
            
            if updated_count > 0:
                locked_count += 1
                month_names = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec']
                period_name = f"{month_names[lock_month-1]} {lock_year}"
                print(f"Locked {period_name} attendance for {company.name} ({updated_count} records)")

                log_system_action(
                    action='UPDATE',
                    model_name='AttendanceRecord',
                    record_id=f'company-{company.id}-{lock_year}-{lock_month:02d}',
                    operation=f'Auto-locked {period_name} attendance',
                    actor_label='Scheduled Auto-Lock',
                    changes={
                        'action': 'PERIOD_AUTO_LOCKED',
                        'company_id': str(company.id),
                        'company_name': company.name,
                        'period': period_name,
                        'records_locked': updated_count,
                    },
                )
        
        return locked_count
    
    @staticmethod
    def lock_specific_period(company, start_date, end_date, locked_by=None):
        """Manually lock a specific period"""
        updated_count = AttendanceRecord.objects.filter(
            employee__employee_company=company,
            date__range=[start_date, end_date],
            is_locked=False
        ).update(
            is_locked=True,
            locked_at=timezone.now(),
            locked_by=locked_by
        )

        log_system_action(
            action='UPDATE',
            model_name='AttendanceRecord',
            record_id=f'company-{company.id}-{start_date}-{end_date}',
            operation=f'Locked attendance {start_date} to {end_date}',
            actor_label=None if locked_by else 'System',
            user=locked_by,
            changes={
                'action': 'PERIOD_LOCKED',
                'company_id': str(company.id),
                'start_date': str(start_date),
                'end_date': str(end_date),
                'records_locked': updated_count,
            },
        )
        return updated_count
    
    @staticmethod
    def unlock_period(company, start_date, end_date, unlocked_by=None):
        """Unlock attendance for any custom date range"""
        updated_count = AttendanceRecord.objects.filter(
            employee__employee_company=company,
            date__range=[start_date, end_date],
            is_locked=True
        ).update(
            is_locked=False,
            locked_at=None,
            locked_by=None
        )

        # Unlocking strips a closed period's protection and clears locked_by, erasing
        # who had locked it. Without this entry there would be no record that the
        # period was ever reopened, or by whom.
        log_system_action(
            action='UPDATE',
            model_name='AttendanceRecord',
            record_id=f'company-{company.id}-{start_date}-{end_date}',
            operation=f'Unlocked attendance {start_date} to {end_date}',
            actor_label=None if unlocked_by else 'System',
            user=unlocked_by,
            changes={
                'action': 'PERIOD_UNLOCKED',
                'company_id': str(company.id),
                'start_date': str(start_date),
                'end_date': str(end_date),
                'records_unlocked': updated_count,
            },
        )
        return updated_count
    
    @staticmethod
    def is_record_locked(attendance_record):
        """Check if a specific record is locked"""
        return attendance_record.is_locked
    
    @staticmethod
    def get_locked_periods_summary(company):
        """Get summary of locked periods for a company"""
        locked_records = AttendanceRecord.objects.filter(
            employee__employee_company=company,
            is_locked=True
        ).values('date__year', 'date__month').distinct().order_by('-date__year', '-date__month')
        
        periods = []
        month_names = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec']
        
        for record in locked_records:
            year = record['date__year']
            month = record['date__month']
            
            # Count locked records for this period
            record_count = AttendanceRecord.objects.filter(
                employee__employee_company=company,
                date__year=year,
                date__month=month,
                is_locked=True
            ).count()
            
            # Get first locked record to get lock date
            first_locked = AttendanceRecord.objects.filter(
                employee__employee_company=company,
                date__year=year,
                date__month=month,
                is_locked=True,
                locked_at__isnull=False
            ).order_by('locked_at').first()
            
            periods.append({
                'year': year,
                'month': month,
                'period_display': f"{month_names[month-1]} {year}",
                'record_count': record_count,
                'locked_at': first_locked.locked_at if first_locked else None
            })
        
        return periods
    
    @staticmethod
    def is_period_locked(company, start_date, end_date):
        """Check if a specific period has any locked records"""
        return AttendanceRecord.objects.filter(
            employee__employee_company=company,
            date__range=[start_date, end_date],
            is_locked=True
        ).exists()