from django.db import models
from django.core.validators import MinValueValidator, MaxValueValidator
from django.contrib.postgres.fields import ArrayField
from business_company.models import Company,CompanyDepartment,CompanyLocation
from multiselectfield import MultiSelectField
from django.contrib.auth.models import User
from django.utils import timezone
from datetime import timedelta
import uuid
from django.conf import settings 
from django.contrib.auth import get_user_model 

User = get_user_model()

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

    auto_lock_enabled = models.BooleanField(default=True, help_text="Enable automatic monthly attendance locking")
    lock_day_of_month = models.IntegerField(
        default=5,
        validators=[MinValueValidator(1), MaxValueValidator(31)],
        help_text="Day of the month when previous month's attendance gets locked (e.g., 5 means lock on 5th of each month)"
    )
    lock_notification_days = models.IntegerField(
        default=3,
        validators=[MinValueValidator(0), MaxValueValidator(15)],
        help_text="Number of days before lock date to send notifications"
    )
    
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
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    def __str__(self):
        company_names = self.company.all().values_list('name', flat=True)
        company_display = ', '.join(company_names) if company_names else 'No Company'
        
        department_names = self.department.all().values_list('name', flat=True)
        department_display = ', '.join(department_names) if department_names else 'No Department'
        
        return f"WorkShift: {self.name} - {company_display} - {department_display}"
    
    class Meta:
        verbose_name="WorkShift"
        verbose_name_plural="WorkShifts"

class AttendanceLockPeriod(models.Model):
    """
    This model tracks which attendance periods are locked for each company
    """
    LOCK_STATUS_CHOICES = [
        ('unlocked', 'Unlocked'),
        ('locked', 'Locked'),
        ('permanently_locked', 'Permanently Locked'),
    ]
    
    company = models.ForeignKey(Company, on_delete=models.CASCADE, related_name='attendance_lock_periods')
    year = models.IntegerField()
    month = models.IntegerField(validators=[MinValueValidator(1), MaxValueValidator(12)])
    status = models.CharField(max_length=20, choices=LOCK_STATUS_CHOICES, default='unlocked')
    
    # Lock details
    locked_at = models.DateTimeField(null=True, blank=True)
    locked_by = models.ForeignKey(
        User,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='locked_attendance_periods'
    )
    auto_locked = models.BooleanField(default=False, help_text="Was this locked automatically by the system?")
    
    # Unlock details (for temporary unlocks)
    unlocked_at = models.DateTimeField(null=True, blank=True)
    unlocked_by = models.ForeignKey(
        User,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='unlocked_attendance_periods'
    )
    unlock_reason = models.TextField(blank=True, null=True)
    
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    
    def __str__(self):
        return f"{self.company.name} - {self.year}-{self.month:02d} ({self.get_status_display()})"
    
    @property
    def is_locked(self):
        return self.status in ['locked', 'permanently_locked']
    
    @property
    def period_display(self):
        month_names = [
            'January', 'February', 'March', 'April', 'May', 'June',
            'July', 'August', 'September', 'October', 'November', 'December'
        ]
        return f"{month_names[self.month - 1]} {self.year}"
    
    class Meta:
        verbose_name = "Attendance Lock Period"
        verbose_name_plural = "Attendance Lock Periods"
        unique_together = ['company', 'year', 'month']
        ordering = ['-year', '-month']


class AttendanceRecord(models.Model):
    """
    This model is for storing an employees attendance record
    """

    ATTENDANCE_STATUS=[
        ('present','PRESENT'),
        ('absent','ABSENT'),
        ('late','LATE'),
        ('half day','HALF DAY'),
        ('on leave','ON LEAVE'),
    ]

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
    workhours=models.DecimalField(max_digits=5, decimal_places=2,null=True,blank=True)  
    overtime_hours=models.DecimalField(max_digits=5, decimal_places=2,null=True,blank=True)  
    is_regularized=models.BooleanField(default=False)
    notes=models.TextField(max_length=255,blank=True,null=True)
    is_locked = models.BooleanField(default=False, help_text="Is this record in a locked period?")
    last_modified_by = models.ForeignKey(
        User,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='modified_attendance_records'
    )
    last_modified_at = models.DateTimeField(auto_now=True)
    created_at=models.DateTimeField(auto_now_add=True)
    updated_at=models.DateTimeField(auto_now=True)

    def __str__(self):
        status_display = dict(self.ATTENDANCE_STATUS).get(self.status, self.status)
        return f"{self.employee} - {self.date.strftime('%Y-%m-%d')} - {status_display}"
    
    def save(self, *args, **kwargs):
        # Check if this record's period is locked
        try:
            lock_period = AttendanceLockPeriod.objects.get(
                company=self.employee.employee_company, 
                year=self.date.year,
                month=self.date.month
            )
            self.is_locked = lock_period.is_locked
        except AttendanceLockPeriod.DoesNotExist:
            self.is_locked = False
        
        super().save(*args, **kwargs)

    class Meta:
        verbose_name="AttendanceRecord"
        verbose_name_plural="AttendanceRecords"

class AttendanceRegularizationRequest(models.Model):
    """
    This model is for storing attendance regularization requests
    """
    STATUS_CHOICES=[
        ('pending','PENDING'),
        ('approved','APPROVED'),
        ('rejected','REJECTED')
    ]
    attendance_record=models.OneToOneField(AttendanceRecord,on_delete=models.CASCADE,related_name='attendance_regularization_request')
    employee=models.ForeignKey('employee.EmployeeBasicInformation',on_delete=models.CASCADE)
    date=models.DateField(auto_now=False,auto_now_add=False)
    requested_check_in_time=models.DateTimeField(auto_now=False,auto_now_add=False)
    requested_check_out_time=models.DateTimeField(auto_now=False,auto_now_add=False)
    status=models.CharField(max_length=20, choices=STATUS_CHOICES, default='pending')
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


class AttendanceApproval(models.Model):
    """
    This model handles approval requests for changes to locked attendance periods
    """
    
    REQUEST_TYPE_CHOICES = [
        ('regularization', 'Attendance Regularization'),
        ('bulk_edit', 'Bulk Edit Request'),
        ('record_correction', 'Record Correction'),
        ('period_unlock', 'Period Unlock Request'),
        ('manual_entry', 'Manual Entry Request'),
    ]
    
    APPROVAL_STATUS_CHOICES = [
        ('pending', 'Pending'),
        ('approved', 'Approved'),
        ('rejected', 'Rejected'),
        ('cancelled', 'Cancelled'),
    ]
    
    PRIORITY_CHOICES = [
        ('low', 'Low'),
        ('medium', 'Medium'),
        ('high', 'High'),
        ('urgent', 'Urgent'),
    ]
    
    # Basic Information
    company = models.ForeignKey(Company, on_delete=models.CASCADE, related_name='attendance_approvals')
    request_type = models.CharField(max_length=20, choices=REQUEST_TYPE_CHOICES)
    title = models.CharField(max_length=255)
    description = models.TextField()
    priority = models.CharField(max_length=10, choices=PRIORITY_CHOICES, default='medium')
    
    # Requester Information
    requested_by = models.ForeignKey(
        User,
        on_delete=models.CASCADE,
        related_name='attendance_approval_requests'
    )
    employee_affected = models.ForeignKey(
        'employee.EmployeeBasicInformation',
        on_delete=models.CASCADE,
        related_name='attendance_approvals',
        null=True,
        blank=True,
        help_text="Employee whose attendance is being modified (if applicable)"
    )
    
    # Period Information
    period_year = models.IntegerField()
    period_month = models.IntegerField(validators=[MinValueValidator(1), MaxValueValidator(12)])
    specific_dates = models.JSONField(
        null=True, 
        blank=True,
        help_text="Specific dates being modified (if not entire month)"
    )
    
    # Approval Information
    status = models.CharField(max_length=20, choices=APPROVAL_STATUS_CHOICES, default='pending')
    approved_by = models.ForeignKey(
        User,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='attendance_approvals_reviewed'
    )
    approved_at = models.DateTimeField(null=True, blank=True)
    approval_comments = models.TextField(blank=True, null=True)
    
    # Change Details
    original_data = models.JSONField(
        null=True,
        blank=True,
        help_text="Original attendance data before changes"
    )
    requested_changes = models.JSONField(
        help_text="Detailed changes being requested"
    )
    applied_changes = models.JSONField(
        null=True,
        blank=True,
        help_text="Changes that were actually applied after approval"
    )
    
    # Related Objects
    attendance_records = models.ManyToManyField(
        AttendanceRecord,
        blank=True,
        related_name='approval_requests',
        help_text="Attendance records affected by this approval"
    )
    lock_period = models.ForeignKey(
        AttendanceLockPeriod,
        on_delete=models.CASCADE,
        related_name='approval_requests',
        null=True,
        blank=True
    )
    
    # Workflow
    is_urgent = models.BooleanField(default=False)
    requires_secondary_approval = models.BooleanField(default=False)
    secondary_approved_by = models.ForeignKey(
        User,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='secondary_attendance_approvals'
    )
    secondary_approved_at = models.DateTimeField(null=True, blank=True)
    
    # Tracking
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    expires_at = models.DateTimeField(
        null=True,
        blank=True,
        help_text="When does this approval request expire?"
    )
    
    def __str__(self):
        employee_name = str(self.employee_affected) if self.employee_affected else "Multiple/System"
        return f"{self.request_type} - {employee_name} ({self.period_year}-{self.period_month:02d}) - {self.status}"
    
    @property
    def is_expired(self):
        if self.expires_at:
            return timezone.now() > self.expires_at
        return False
    
    @property
    def is_pending(self):
        return self.status == 'pending'
    
    @property
    def can_be_processed(self):
        return self.is_pending and not self.is_expired
    
    @property
    def period_display(self):
        month_names = [
            'January', 'February', 'March', 'April', 'May', 'June',
            'July', 'August', 'September', 'October', 'November', 'December'
        ]
        return f"{month_names[self.period_month - 1]} {self.period_year}"
    
    def approve(self, approved_by, comments=None):
        """Approve the request"""
        self.status = 'approved'
        self.approved_by = approved_by
        self.approved_at = timezone.now()
        if comments:
            self.approval_comments = comments
        self.save()
    
    def reject(self, rejected_by, comments=None):
        """Reject the request"""
        self.status = 'rejected'
        self.approved_by = rejected_by
        self.approved_at = timezone.now()
        if comments:
            self.approval_comments = comments
        self.save()
    
    class Meta:
        verbose_name = "Attendance Approval"
        verbose_name_plural = "Attendance Approvals"
        ordering = ['-created_at']
        indexes = [
            models.Index(fields=['status', 'priority']),
            models.Index(fields=['period_year', 'period_month']),
            models.Index(fields=['company', 'status']),
        ]

class ApprovalWorkflow(models.Model):
    """
    This model defines approval workflows for different types of attendance changes
    """
    
    company = models.ForeignKey(Company, on_delete=models.CASCADE, related_name='approval_workflows')
    request_type = models.CharField(max_length=20, choices=AttendanceApproval.REQUEST_TYPE_CHOICES)
    name = models.CharField(max_length=255)
    description = models.TextField(blank=True)
    
    # Approval Requirements
    requires_primary_approval = models.BooleanField(default=True)
    primary_approvers = models.ManyToManyField(
        User,
        related_name='primary_approval_workflows',
        blank=True
    )
    
    requires_secondary_approval = models.BooleanField(default=False)
    secondary_approvers = models.ManyToManyField(
        User,
        related_name='secondary_approval_workflows',
        blank=True
    )
    
    # Auto-approval settings
    auto_approve_threshold = models.DecimalField(
        max_digits=10,
        decimal_places=2,
        null=True,
        blank=True,
        help_text="Auto-approve if total hours difference is below this threshold"
    )
    
    # Workflow settings
    is_active = models.BooleanField(default=True)
    expiry_days = models.IntegerField(
        default=7,
        help_text="Number of days after which pending requests expire"
    )
    
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    
    def __str__(self):
        return f"{self.company.name} - {self.get_request_type_display()} Workflow"
    
    class Meta:
        verbose_name = "Approval Workflow"
        verbose_name_plural = "Approval Workflows"
        unique_together = ['company', 'request_type']


class BioTime(models.Model):

    company = models.OneToOneField(Company, on_delete=models.CASCADE, related_name='bio_time')
    terminals = models.JSONField(default = list,null=True,blank=True)
    strict_attendance = models.BooleanField(default=False)

    #apis for biotime
    bio_time_base_url = models.CharField(max_length=1000,null=True,blank=True)
    bio_time_username = models.CharField(max_length=100,null=True,blank=True)
    bio_time_password = models.CharField(max_length=100, null=True, blank=True)
    bio_time_auth_url = models.CharField(max_length=1000,null=True,blank=True)
    bio_time_transaction_url = models.CharField(max_length=1000,null=True,blank=True)



