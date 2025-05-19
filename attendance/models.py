from django.db import models
from django.core.validators import MinValueValidator, MaxValueValidator
from django.contrib.postgres.fields import ArrayField
from business_company.models import Company,CompanyDepartment,CompanyLocation
from multiselectfield import MultiSelectField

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
    
    tracking_methods = (
        MultiSelectField(max_length=255, choices=TRACKING_METHOD_CHOICES)
    )
    
    working_days = (
        MultiSelectField(max_length=20, choices=DAY_CHOICES)
    )
    
    standard_work_hours = models.DecimalField(
        max_digits=4, 
        decimal_places=2,
        validators=[MinValueValidator(1), MaxValueValidator(24)]
    )
    grace_period_minutes = models.IntegerField(
        validators=[MinValueValidator(0), MaxValueValidator(120)]
    )
    overtime_enabled = models.BooleanField(default=False)
    geolocation_required = models.BooleanField(default=False)
    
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
    flexible_hours=models.BooleanField()
    grace_period_minutes=models.IntegerField(
        validators=[MinValueValidator(0), MaxValueValidator(120)])
    
    is_night_shift=models.BooleanField()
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
