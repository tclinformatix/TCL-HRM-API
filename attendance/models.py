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
    # grace_period_minutes = models.IntegerField(
    #     validators=[MinValueValidator(0), MaxValueValidator(120)]
    # )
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
    # reviewed_by (HRMuser (FK))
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

class AttendanceRegularizationApprovalWorkflow(models.Model):
    """
    Simple workflow configuration for attendance regularization
    """
    WORKFLOW_TYPES = [
        ('attendance_regularization', 'Attendance Regularization'),
    ]
    
    company = models.ForeignKey('business_company.Company', on_delete=models.CASCADE)
    workflow_type = models.CharField(max_length=50, choices=WORKFLOW_TYPES)
    name = models.CharField(max_length=255)
    
    # Simple approval chain
    requires_dept_head_approval = models.BooleanField(default=False)
    requires_hr_approval = models.BooleanField(default=False)
    
    # Escalation
    escalation_hours = models.IntegerField(default=24, help_text="Hours before escalation")
    
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    
    class Meta:
        unique_together = ['company', 'workflow_type']
    
    def __str__(self):
        return f"{self.name} - {self.company.name}"


class ApprovalRequest(models.Model):
    """
    Tracks approval process for any request
    """
    STATUS_CHOICES = [
        ('pending', 'Pending'),
        ('dept_head_approved', 'Dept Head Approved'),
        ('approved', 'Approved'),
        ('rejected', 'Rejected'),
    ]
    
    workflow = models.ForeignKey(AttendanceRegularizationApprovalWorkflow, on_delete=models.CASCADE)
    
    requester = models.ForeignKey('employee.EmployeeBasicInformation', on_delete=models.CASCADE)
    current_status = models.CharField(max_length=20, choices=STATUS_CHOICES, default='pending')
    
    # Approval tracking - Fixed to point to ApprovalAction
    dept_head_approval = models.ForeignKey(
        'ApprovalAction', 
        on_delete=models.SET_NULL, 
        null=True, 
        blank=True, 
        related_name='dept_head_approvals'
    )
    hr_approval = models.ForeignKey(
        'ApprovalAction', 
        on_delete=models.SET_NULL, 
        null=True, 
        blank=True, 
        related_name='hr_approvals'
    )
    
    submitted_at = models.DateTimeField(auto_now_add=True)
    completed_at = models.DateTimeField(null=True, blank=True)
    escalation_due = models.DateTimeField(null=True, blank=True)
    
    def __str__(self):
        return f"Approval for {self.regularization_request} - {self.current_status}"
    
    def get_next_approvers(self):
        """Get list of next approvers"""
        approvers = []
        
        if self.workflow.requires_dept_head_approval and not self.dept_head_approval:
            # Get employee's dept head
            dept_head = self._get_employee_dept_head(self.requester)
            if dept_head:
                approvers.append(('dept_head', dept_head))
        
        elif self.workflow.requires_hr_approval and not self.hr_approval:
            # Get HR managers
            hr_managers = self._get_hr_managers()
            for hr_manager in hr_managers:
                approvers.append(('hr', hr_manager))
        
        return approvers
    
    def _get_employee_dept_head(self, employee):
        """Get employee's department head"""
        try:
            from employee.models import EmployeeBasicInformation
            dept_head = EmployeeBasicInformation.objects.filter(
                employee_company=employee.employee_company,
                employee_department=employee.employee_department,
                employee_designation__is_management=True
            ).first()
            return dept_head.user if dept_head and hasattr(dept_head, 'user') else None
        except:
            return None
    
    def _get_hr_managers(self):
        """Get HR managers for the company"""
        try:
            from employee.models import EmployeeBasicInformation
            hr_managers = EmployeeBasicInformation.objects.filter(
                employee_company=self.requester.employee_company,
                employee_department__name__icontains='HR',
                employee_designation__is_management=True
            )
            return [emp.user for emp in hr_managers if hasattr(emp, 'user')]
        except:
            return []
    
    def advance_workflow(self):
        """Move to next stage or complete workflow"""
        if self.workflow.requires_dept_head_approval and not self.dept_head_approval:
            # Still waiting for dept head approval
            return False
        
        if self.workflow.requires_hr_approval and not self.hr_approval:
            # Dept head approved, now needs HR
            self.current_status = 'dept_head_approved'
            self.save()
            return True
        
        # All approvals complete
        self.current_status = 'approved'
        self.completed_at = timezone.now()
        
        # Update the original regularization request
        self.regularization_request.status = 'approved'
        self.regularization_request.save()
        
        self.save()
        return True


class ApprovalAction(models.Model):
    """
    Individual approval actions
    """
    ACTION_CHOICES = [
        ('approved', 'Approved'),
        ('rejected', 'Rejected'),
    ]
    
    APPROVER_TYPES = [
        ('dept_head', 'Department Head'),
        ('hr', 'HR'),
    ]
    
    approval_request = models.ForeignKey(ApprovalRequest, on_delete=models.CASCADE, related_name='actions')
    
    approver = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE)
    approver_type = models.CharField(max_length=20, choices=APPROVER_TYPES)
    action = models.CharField(max_length=20, choices=ACTION_CHOICES)
    
    comments = models.TextField(blank=True)
    action_date = models.DateTimeField(auto_now_add=True)
    
    def __str__(self):
        return f"{self.approver.username} - {self.action} - {self.approval_request}"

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



