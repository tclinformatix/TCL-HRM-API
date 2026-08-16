from django.db import models
from django.core.validators import MinValueValidator, MaxValueValidator
from business_company.models import Company,CompanyDepartment,CompanyLocation
from multiselectfield import MultiSelectField
from django.contrib.auth.models import User
from django.conf import settings 
from django.contrib.auth import get_user_model 


User = get_user_model()


class AttendanceStatus(models.TextChoices):
    """
    Single source of truth for attendance status values.

    Migrations 0050/0051 normalised the stored values to the underscore form, but
    several writers kept emitting the legacy space-separated variants ('on leave',
    'half day', 'exchanged leave') and kept re-polluting the table. Everything that
    reads or writes a status must go through these constants.
    """
    PRESENT = 'present', 'Present'
    ABSENT = 'absent', 'Absent'
    LATE = 'late', 'Late'
    HALF_DAY = 'half_day', 'Half Day'
    ON_LEAVE = 'on_leave', 'On Leave'
    EXCHANGED_LEAVE = 'exchanged_leave', 'Exchanged Leave'
    HOLIDAY = 'holiday', 'Holiday'


#: Legacy space-separated spellings mapped to their canonical value. Used by the
#: normalisation data migration and by any lingering external input.
LEGACY_ATTENDANCE_STATUS_MAP = {
    'half day': AttendanceStatus.HALF_DAY,
    'on leave': AttendanceStatus.ON_LEAVE,
    'exchanged leave': AttendanceStatus.EXCHANGED_LEAVE,
}


class AttendanceRecordQuerySet(models.QuerySet):

    def mutable(self):
        """
        Rows an automated process (device sync, leave rollout, scheduled task) is
        permitted to overwrite.

        A record is off-limits once it is locked (closed payroll period) or
        regularized (a human has set its values deliberately). Automated writes must
        go through this, not through hand-rolled boolean checks - an inverted one of
        those is what let the sync wipe manual attendance in the first place.
        """
        return self.filter(is_locked=False, is_regularized=False)


class AttendanceSettings(models.Model):

    """
    This model is for storing attendance settings for a single company
    """

    TRACKING_METHOD_CHOICES = [
        ('biometric', 'Biometric'),
        ('card', 'Card'),
        ('mobile', 'Mobile'),
        ('manual', 'Manual'),
    ]
    
    DAY_CHOICES = [
        ('monday', 'Monday'),
        ('tuesday', 'Tuesday'),
        ('wednesday', 'Wednesday'),
        ('thursday', 'Thursday'),
        ('friday', 'Friday'),
        ('saturday', 'Saturday'),
        ('sunday', 'Sunday'),
    ]

    company  = models.OneToOneField(Company, on_delete=models.CASCADE, related_name='attendance_settings')
    
    tracking_methods = MultiSelectField(max_length=255, choices=TRACKING_METHOD_CHOICES)
    working_days = MultiSelectField(max_length=200, choices=DAY_CHOICES)
    standard_work_hours = models.DecimalField(
        max_digits=4, 
        decimal_places=2,
        validators=[MinValueValidator(1), MaxValueValidator(24)]
    )
    overtime_enabled = models.BooleanField(default=False)
    geolocation_required = models.BooleanField(default=False)
    strict_attendance = models.BooleanField(default=False)

    auto_lock_enabled = models.BooleanField(default=True, help_text="Enable automatic monthly attendance locking")
    lock_day_of_month = models.IntegerField(
        default=5,
        validators=[MinValueValidator(1), MaxValueValidator(31)],
        help_text="Day of the month when previous month's attendance gets locked (e.g., 5 means lock on 5th of each month)"
    )
    time_zone = models.CharField(max_length=100,null=True,blank=True,default="Asia/Dhaka")

    week_start_date = models.IntegerField(default=5) #0=monday, 6=Sunday
    
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    
    def __str__(self):
        return f"Attendance Settings for {self.company.name}"
    
    class Meta:
        verbose_name = "Attendance Setting"
        verbose_name_plural = "Attendance Settings"


class WorkShift(models.Model):

    """
    This model is for storing WorkShifts of a company
    """
    company=models.ManyToManyField(Company,related_name='workshifts')
    department=models.ManyToManyField(CompanyDepartment)
    location=models.ManyToManyField(CompanyLocation)
    name=models.CharField(max_length=255,null=False,blank=False)
    start_time=models.TimeField(auto_now=False, auto_now_add=False)
    end_time=models.TimeField(auto_now=False, auto_now_add=False)
    break_duration_minutes=models.IntegerField()
    flexible_hours=models.BooleanField(default=False)
    grace_period_minutes=models.IntegerField(
        validators=[MinValueValidator(0), MaxValueValidator(120)])
    
    is_night_shift=models.BooleanField(default=False)
    repeat_late_schedule = models.IntegerField(default=0)
    
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    @property
    def is_24_hour_shift(self):
        return self.start_time == self.end_time

    def __str__(self):
        try:
            company_names = list(self.company.values_list('name', flat=True))
            department_names = list(self.department.values_list('name', flat=True))
            return f"WorkShift: {self.name} - {', '.join(company_names)} - {', '.join(department_names)}"
        except:
            return f"WorkShift: {self.name}"
        
    def clean(self):
        super().clean()

    def save(self, *args, **kwargs):
        self.clean()
        return super().save(*args, **kwargs)
         
    class Meta:
        verbose_name="WorkShift"
        verbose_name_plural="WorkShifts"

class AttendanceRecord(models.Model):
    """
    This model is for storing an employees attendance record
    """

    ATTENDANCE_STATUS = AttendanceStatus.choices

    ATTENDANCE_METHOD_CHOICES = [
        ('biometric', 'Biometric'),
        ('card', 'Card'),
        ('mobile', 'Mobile'),
        ('manual', 'Manual'),
    ]

    employee = models.ForeignKey(
        'employee.EmployeeBasicInformation',  
        on_delete=models.CASCADE,
        related_name="attendance_records"
    )
    date=models.DateField(auto_now=False, auto_now_add=False)  
    check_in_time=models.DateTimeField(auto_now=False, auto_now_add=False,null=True,blank=True)  
    check_out_time=models.DateTimeField(auto_now=False, auto_now_add=False,null=True,blank=True) 
    status=models.CharField(max_length=255,choices=ATTENDANCE_STATUS)
    check_in_method=models.CharField(max_length=255,choices=ATTENDANCE_METHOD_CHOICES)
    check_out_method=models.CharField(max_length=255,choices=ATTENDANCE_METHOD_CHOICES)
    check_in_location=models.CharField(max_length=255,blank=False,null=False)
    check_out_location=models.CharField(max_length=255,blank=False,null=False)
    # new fields
    late_minutes = models.IntegerField(default=0, help_text="Minutes late beyond grace period")
    
    workhours=models.DecimalField(max_digits=5, decimal_places=2,null=True,blank=True)  
    overtime_hours=models.DecimalField(max_digits=5, decimal_places=2,null=True,blank=True)  
    is_regularized=models.BooleanField(default=False)
    notes=models.TextField(blank=True,null=True)
    manually_attendance_notes = models.TextField(blank=True,null=True)
    
    is_locked = models.BooleanField(default=False, help_text="Is this record in a locked period?")
    locked_at = models.DateTimeField(null=True,blank=True)
    locked_by = models.ForeignKey(
        User, 
        on_delete=models.DO_NOTHING, 
        related_name='attendance_locked_records', 
        null=True, 
        blank=True,
    )
    created_by = models.ForeignKey(
        User, 
        on_delete=models.DO_NOTHING, 
        related_name='manual_attendance_created_by', 
        null=True, 
        blank=True,
    )
    updated_by = models.ForeignKey(
        User, 
        on_delete=models.DO_NOTHING, 
        related_name='manual_attendance_updated_by', 
        null=True, 
        blank=True,
    )
    
    created_at=models.DateTimeField(auto_now_add=True)
    updated_at=models.DateTimeField(auto_now=True)

    objects = AttendanceRecordQuerySet.as_manager()

    def __str__(self):
        status_display = dict(self.ATTENDANCE_STATUS).get(self.status, self.status)
        return f"{self.employee} - {self.date.strftime('%Y-%m-%d')} - {status_display}"

    @property
    def is_protected(self):
        """True when no automated process may overwrite this record."""
        return bool(self.is_locked or self.is_regularized)

    def save(self, *args, **kwargs):
        # Only calculate if we have check_in_time and it's not already calculated
        if self.check_in_time and not hasattr(self, '_late_minutes_calculated'):
            self.late_minutes = self._calculate_late_minutes()
            self._late_minutes_calculated = True
        super().save(*args, **kwargs)
    
    def _calculate_late_minutes(self):
        """Calculate late minutes for this attendance record."""
        if not self.check_in_time:
            return 0
        
        try:
            from employee.models import EmployeeWorkSchedule
            from django.utils import timezone
            from datetime import datetime, timedelta
            import pytz
            
            # Get attendance settings for timezone
            attendance_settings = AttendanceSettings.objects.filter(
                company=self.employee.employee_company
            ).first()
            if not attendance_settings:
                return 0
            
            # Get work schedule
            work_schedule = EmployeeWorkSchedule.objects.filter(
                employee=self.employee,
                is_current=True,
                effective_from__lte=self.date,
                effective_to__gte=self.date
            ).first()
            
            if not work_schedule or not work_schedule.workshift:
                return 0
            
            workshift = work_schedule.workshift
            
            # Get expected start time
            expected_start_time = datetime.combine(self.date, workshift.start_time)
            expected_start_time = timezone.make_aware(
                expected_start_time, 
                pytz.timezone(attendance_settings.time_zone)
            )

            if workshift.is_24_hour_shift:
                grace_end_time = expected_start_time + timedelta(minutes=workshift.grace_period_minutes)
                
                if self.check_in_time > grace_end_time:
                    # Check if it's within 24 hours
                    hours_diff = (self.check_in_time - expected_start_time).total_seconds() / 3600
                    if 0 <= hours_diff <= 24:
                        late_duration = self.check_in_time - grace_end_time
                        return max(0, int(late_duration.total_seconds() / 60))
                return 0
            
            # Add grace period
            grace_end_time = expected_start_time + timedelta(minutes=workshift.grace_period_minutes)
            
            # Calculate late minutes
            if self.check_in_time > grace_end_time:
                late_duration = self.check_in_time - grace_end_time
                return max(0, int(late_duration.total_seconds() / 60))
            
            return 0
            
        except Exception as e:
            return 0

    @property
    def late_hours(self):
        """Convert late minutes to hours for reporting"""
        return round(self.late_minutes / 60, 2) if self.late_minutes > 0 else 0

    class Meta:
        verbose_name="AttendanceRecord"
        verbose_name_plural="AttendanceRecords"

        constraints = [
            models.UniqueConstraint(
                fields=['employee', 'date'],
                name='unique_employee_date_attendance'
            )
        ]

class AttendanceRegularizationRequest(models.Model):
    """
    This model is for storing attendance regularization requests
    """

    ATTENDANCE_STATUS = AttendanceStatus.choices

    STATUS_CHOICES=[
        ('draft','Draft'),
        ('pending','Pending'),
        ('approved','Approved'),
        ('rejected','Rejected')
    ]
    attendance_record=models.OneToOneField(AttendanceRecord,on_delete=models.CASCADE,related_name='attendance_regularization_request')
    # new field
    requested_status=models.CharField(max_length=50,choices=ATTENDANCE_STATUS,default='',null=True,blank=True)
    employee=models.ForeignKey('employee.EmployeeBasicInformation',on_delete=models.CASCADE)
    date=models.DateField(auto_now=False,auto_now_add=False)
    current_check_in_time = models.DateTimeField(auto_now=False,auto_now_add=False,null=True,blank=True)
    current_check_out_time = models.DateTimeField(auto_now=False,auto_now_add=False,null=True,blank=True)
    # Snapshot of the attendance record's own fields at request-creation time,
    # so an approval can be fully reverted if the request is rejected afterwards.
    current_status=models.CharField(max_length=255,choices=ATTENDANCE_STATUS,null=True,blank=True)
    current_workhours=models.DecimalField(max_digits=5,decimal_places=2,null=True,blank=True)
    current_overtime_hours=models.DecimalField(max_digits=5,decimal_places=2,null=True,blank=True)
    requested_check_in_time=models.DateTimeField(auto_now=False,auto_now_add=False,null=True,blank=True)
    requested_check_out_time=models.DateTimeField(auto_now=False,auto_now_add=False,null=True,blank=True)
    status=models.CharField(max_length=20, choices=STATUS_CHOICES, default='draft')
    requested_leave_type=models.ForeignKey('service_leave_management.CompanyLeavePolicy',null=True,blank=True,on_delete=models.CASCADE, related_name='attendance_regularization_requests')

    # HR Approvaal
    approved_check_in_time=models.DateTimeField(auto_now=False,auto_now_add=False,null=True,blank=True)
    approved_check_out_time=models.DateTimeField(auto_now=False,auto_now_add=False,null=True,blank=True)
    approved_requested_status=models.CharField(max_length=50,choices=ATTENDANCE_STATUS,default='',null=True,blank=True)

    reason=models.TextField()
    reviewed_by = models.ForeignKey(User,on_delete=models.DO_NOTHING,related_name='attendance_regularization_request',null=True,blank=True)
    reviewed_at=models.DateTimeField(auto_now_add=True)
    reviewer_comments=models.TextField()
    created_at=models.DateTimeField(auto_now_add=True)
    updated_at=models.DateTimeField(auto_now=True)

    def __str__(self):
        employee_name = str(self.employee)
        date_str = self.date.strftime('%Y-%m-%d') if self.date else "No date"
        
        # Use approval status based on whether reviewed_at is set
        # (This is just an approximation, you should ideally have a proper status field)
        if self.reviewer_comments:
            status = "Reviewed"
        else:
            status = "Pending"
        
        return f"Regularization request by {employee_name} for {date_str} - {status}"

    class Meta:
        verbose_name="AttendanceRegularizationRequest"
        verbose_name_plural="AttendanceRegularizationRequests"

    def _get_department_heads(self, employee):
        from django.db.models import Max
        from employee.models import EmployeeBasicInformation
        if not employee.employee_department:
            return None
        
        department_employees = EmployeeBasicInformation.objects.filter(
            employee_status = 'Active',
            employee_department=employee.employee_department,
            employee_designation__isnull=False
        ).select_related('employee_designation')
        
        if not department_employees.exists():
            return None
        
        highest_weight = department_employees.filter(
            employee_designation__is_management=True
        ).aggregate(Max('employee_designation__designation_weight'))['employee_designation__designation_weight__max']
        
        if highest_weight is None:
            return None
        
        department_heads = list(department_employees.filter(
            employee_designation__is_management=True,
            employee_designation__designation_weight=highest_weight
        ).exclude(pk=employee.pk))
        
        return department_heads if department_heads else None

class BioTime(models.Model):

    company = models.OneToOneField(Company, on_delete=models.CASCADE, related_name='bio_time')
    terminals = models.JSONField(default = list,null=True,blank=True)

    #apis for biotime
    bio_time_base_url = models.CharField(max_length=1000,null=True,blank=True)
    bio_time_username = models.CharField(max_length=100,null=True,blank=True)
    bio_time_password = models.CharField(max_length=100, null=True, blank=True)
    bio_time_auth_url = models.CharField(max_length=1000,null=True,blank=True)
    bio_time_transaction_url = models.CharField(max_length=1000,null=True,blank=True)



