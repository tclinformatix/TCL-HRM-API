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
from datetime import datetime, timedelta
from django.core.exceptions import ValidationError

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
    strict_attendance = models.BooleanField(default=False)

    auto_lock_enabled = models.BooleanField(default=True, help_text="Enable automatic monthly attendance locking")
    lock_day_of_month = models.IntegerField(
        default=5,
        validators=[MinValueValidator(1), MaxValueValidator(31)],
        help_text="Day of the month when previous month's attendance gets locked (e.g., 5 means lock on 5th of each month)"
    )
    time_zone = models.CharField(max_length=100,null=True,blank=True,default="Asia/Dhaka")
    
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

    def __str__(self):
        company_names = self.company.all().values_list('name', flat=True)
        company_display = ', '.join(company_names) if company_names else 'No Company'
        
        department_names = self.department.all().values_list('name', flat=True)
        department_display = ', '.join(department_names) if department_names else 'No Department'
        
        return f"WorkShift: {self.name} - {company_display} - {department_display}"
    
    def clean(self):
        """
        Validate:
        - That work shift duration (minus break) matches the company's standard work hours
        """
        super().clean()
        
        for company in self.company.all():
            try:
                attendance_settings = company.attendance_settings
            except AttendanceSettings.DoesNotExist:
                raise ValidationError(f"AttendanceSettings not found for company: {company.name}")

            # Calculate shift duration in hours
            start_dt = datetime.combine(datetime.today(), self.start_time)
            end_dt = datetime.combine(datetime.today(), self.end_time)

            # Handle overnight shifts
            if self.end_time <= self.start_time:
                end_dt += timedelta(days=1)

            total_duration = (end_dt - start_dt).total_seconds() / 3600  # in hours
            total_duration -= self.break_duration_minutes / 60.0  # subtract break

            # Compare with standard work hours
            standard_hours = float(attendance_settings.standard_work_hours)

            if round(total_duration, 2) != round(standard_hours, 2):
                raise ValidationError(
                    f"Shift duration for company '{company.name}' is {round(total_duration, 2)} hours, "
                    f"but standard working hours in AttendanceSettings is {standard_hours} hours."
            )

        
    def save(self, *args, **kwargs):
        """Override save to call clean validation"""
        self.clean()
        super().save(*args, **kwargs)
    
    class Meta:
        verbose_name="WorkShift"
        verbose_name_plural="WorkShifts"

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
    locked_at = models.DateTimeField(null=True,blank=True)
    locked_by = models.ForeignKey(
        User, 
        on_delete=models.DO_NOTHING, 
        related_name='attendance_locked_records', 
        null=True, 
        blank=True,
    )
    
    created_at=models.DateTimeField(auto_now_add=True)
    updated_at=models.DateTimeField(auto_now=True)

    def __str__(self):
        status_display = dict(self.ATTENDANCE_STATUS).get(self.status, self.status)
        return f"{self.employee} - {self.date.strftime('%Y-%m-%d')} - {status_display}"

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

class BioTime(models.Model):

    company = models.OneToOneField(Company, on_delete=models.CASCADE, related_name='bio_time')
    terminals = models.JSONField(default = list,null=True,blank=True)

    #apis for biotime
    bio_time_base_url = models.CharField(max_length=1000,null=True,blank=True)
    bio_time_username = models.CharField(max_length=100,null=True,blank=True)
    bio_time_password = models.CharField(max_length=100, null=True, blank=True)
    bio_time_auth_url = models.CharField(max_length=1000,null=True,blank=True)
    bio_time_transaction_url = models.CharField(max_length=1000,null=True,blank=True)



