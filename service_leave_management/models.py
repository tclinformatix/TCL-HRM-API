from django.db import models
from django.core.exceptions import ValidationError
from django.utils import timezone
from business_company.models import Company, CompanyDepartment
from employee.models import EmployeeBasicInformation

# Create your models here.

class CompanyLeavePolicy(models.Model):
    company = models.ForeignKey(Company, on_delete=models.CASCADE)
    is_department_lead_first_signatory = models.BooleanField(default=True, null=False, blank=False)
    leave_type = models.CharField(max_length=255, null=False, blank=False)
    leave_days_per_year = models.IntegerField(default=0)
    max_carry_forward_days = models.IntegerField(default=0, help_text="Maximum number of days that can be carried forward to the next year")
    is_paid = models.BooleanField(default=True, null=False, blank=False)
    requires_approval = models.BooleanField(default=True, null=False, blank=False)
    terms_and_conditions = models.TextField(null=True, blank=True, help_text="Terms and conditions for the leave policy")
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    def __str__(self):
        return f"{self.company.name} - {self.leave_type}"
    
    class Meta:
        verbose_name = "Company Leave Policy"
        verbose_name_plural = "Company Leave Policies"
        unique_together = ('company', 'leave_type')
        ordering = ['company', 'leave_type']


class CompanyLeaveSignatoryLayer(models.Model):
    company_leave_policy = models.ForeignKey(CompanyLeavePolicy, on_delete=models.CASCADE, related_name='signatory_layers')
    signatory_layer = models.IntegerField(default=1, help_text="Signatory layer for the leave policy. Higher numbers indicate higher layers.")
    
    # The signatory fields are must. From frontend, this must be ensured
    signatory_department = models.ForeignKey(CompanyDepartment, on_delete=models.SET_NULL, null=True, blank=True, 
                                            help_text="Department of the signatory")
    signatory = models.ForeignKey(EmployeeBasicInformation, on_delete=models.SET_NULL, null=True, blank=True, 
                                 help_text="Employee who is the signatory for this layer")
    
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    def __str__(self):
        return f"{self.company_leave_policy.company.name} - {self.company_leave_policy.leave_type} - Layer {self.signatory_layer}"
    
    class Meta:
        verbose_name = "Company Leave Signatory Layer"
        verbose_name_plural = "Company Leave Signatory Layers"
        unique_together = ('company_leave_policy', 'signatory_layer')
        ordering = ['company_leave_policy', 'signatory_layer']


class LeaveRequest(models.Model):
    STATUS_CHOICES = [
        ('Pending', 'Pending'),
        ('Approved', 'Approved'),
        ('Rejected', 'Rejected'),
        ('Cancelled', 'Cancelled'),
    ]
    
    employee = models.ForeignKey(EmployeeBasicInformation, on_delete=models.CASCADE, related_name='leave_requests')
    leave_policy = models.ForeignKey(CompanyLeavePolicy, on_delete=models.CASCADE)
    leave_start_date = models.DateField()
    leave_end_date = models.DateField()
    leave_days = models.IntegerField(
        help_text="Number of leave days requested",
        editable=False,  # makes it read‑only in ModelForms/admin
    )
    leave_reason = models.TextField(null=True, blank=True)
    status = models.CharField(
        max_length=50,
        default='Pending',
        choices=STATUS_CHOICES,
    )
    balance_already_updated = models.BooleanField(default=False, editable=False)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    def __str__(self):
        return f"{self.employee.employee_id} - {self.leave_policy.leave_type} - {self.status}"

    def clean(self):
        # Validate end date is not before start date
        if self.leave_end_date < self.leave_start_date:
            raise ValidationError("Leave end date cannot be before start date.")
        
        # Check if employee has sufficient leave balance
        if hasattr(self, 'employee') and hasattr(self, 'leave_policy'):
            current_year = timezone.now().year
            try:
                balance = EmployeeLeaveBalance.objects.get(
                    employee=self.employee,
                    leave_policy=self.leave_policy,
                    year=current_year
                )
                
                # For new leave requests or status changes to 'Approved'
                if self.pk is None or (self.status == 'Approved' and 
                                      LeaveRequest.objects.get(pk=self.pk).status != 'Approved'):
                    
                    # Calculate days 
                    delta = self.leave_end_date - self.leave_start_date
                    days = delta.days + 1
                    
                    if days > balance.get_available_balance():
                        raise ValidationError(f"Insufficient leave balance. Available: {balance.get_available_balance()}, Requested: {days}")
            except EmployeeLeaveBalance.DoesNotExist:
                # If no balance record exists, we might want to create one or raise an error
                raise ValidationError("No leave balance record exists for this employee and leave type.")

    # In your LeaveRequest model's save method:
    def save(self, *args, **kwargs):
        # Check if this is a new object being created
        is_new = self.pk is None
        
        # Ensure dates are valid before calculating
        self.clean()
        
        # Calculate inclusive days
        delta = self.leave_end_date - self.leave_start_date
        self.leave_days = delta.days + 1
        
        # Detect status change from non-approved to approved
        if not is_new:
            old_request = LeaveRequest.objects.get(pk=self.pk)
            if old_request.status != 'Approved' and self.status == 'Approved':
                # Update employee leave balance
                self._update_leave_balance()
        elif self.status == 'Approved':
            # New request that's already approved
            self._update_leave_balance()
        
        # Save the object
        super().save(*args, **kwargs)
        
        # Create approval records for all signatory layers if this is a new request
        if is_new:
            self._create_approval_records()

    def _update_leave_balance(self):
        """Update the employee's leave balance when a leave is approved"""
        # Skip if balance update is disabled for this instance
        if hasattr(self, '_balance_updated') and self._balance_updated:
            return
            
        current_year = timezone.now().year
        try:
            balance = EmployeeLeaveBalance.objects.get(
                employee=self.employee,
                leave_policy=self.leave_policy,
                year=current_year
            )
            balance.total_used_days += self.leave_days
            balance.save()
        except EmployeeLeaveBalance.DoesNotExist:
            # Create a new balance record if one doesn't exist
            EmployeeLeaveBalance.objects.create(
                employee=self.employee,
                leave_policy=self.leave_policy,
                year=current_year,
                total_used_days=self.leave_days,
                leave_balance=self.leave_policy.leave_days_per_year - self.leave_days
            )
        
        # Mark as updated for this instance
        self._balance_updated = True

    def _create_approval_records(self):
        """Create approval records for all signatory layers"""
        # first try the layers on this specific policy
        layers = CompanyLeaveSignatoryLayer.objects.filter(
            company_leave_policy=self.leave_policy
        ).order_by('signatory_layer')

        # fallback: if there are none, use the first‐layer(s) defined on the same company
        if not layers.exists():
            layers = CompanyLeaveSignatoryLayer.objects.filter(
                company_leave_policy__company=self.leave_policy.company
            ).order_by('signatory_layer')

        # now create one approval per layer
        for layer in layers:
            LeaveRequestApproval.objects.create(
                leave_request=self,
                signatory=layer,
                status='Pending'
            )


    class Meta:
        verbose_name = "Leave Request"
        verbose_name_plural = "Leave Requests"
        ordering = ['employee', 'leave_start_date']


class LeaveRequestApproval(models.Model):
    APPROVAL_STATUS_CHOICES = [
        ('Pending', 'Pending'),
        ('Approved', 'Approved'),
        ('Rejected', 'Rejected'),
    ]
    
    leave_request = models.ForeignKey(LeaveRequest, on_delete=models.CASCADE, related_name='approvals')
    signatory = models.ForeignKey(CompanyLeaveSignatoryLayer, on_delete=models.CASCADE)
    status = models.CharField(max_length=50, default='Pending', choices=APPROVAL_STATUS_CHOICES)
    comments = models.TextField(null=True, blank=True)
    
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    
    def __str__(self):
        return f"{self.leave_request.employee.employee_id} - {self.leave_request.leave_policy.leave_type} - {self.signatory.signatory_layer} - {self.status}"
    
    def save(self, *args, **kwargs):
        is_new = self.pk is None
        old_status = None
        
        if not is_new:
            old_approval = LeaveRequestApproval.objects.get(pk=self.pk)
            old_status = old_approval.status
        
        super().save(*args, **kwargs)
        
        # If this approval was changed to 'Approved' and is the last layer
        if (is_new or old_status != 'Approved') and self.status == 'Approved':
            self._check_all_approvals()
        
        # If this approval was changed to 'Rejected'
        if (is_new or old_status != 'Rejected') and self.status == 'Rejected':
            # Update the leave request status to rejected
            self.leave_request.status = 'Rejected'
            self.leave_request.save(update_fields=['status'])

    def _check_all_approvals(self):
        """Check if all approvals are completed and update the leave request status"""
        # Skip if flagged to disable balance updates
        if hasattr(self.leave_request, '_balance_updated') and self.leave_request._balance_updated:
            # Just update status if balance already updated
            if self.leave_request.status != 'Approved':
                self.leave_request.status = 'Approved'
                self.leave_request.save(update_fields=['status'])
            return
            
        # Get all approvals for this request
        all_approvals = LeaveRequestApproval.objects.filter(leave_request=self.leave_request)
        
        # Check if all are approved
        all_approved = all(approval.status == 'Approved' for approval in all_approvals)
        
        if all_approved:
            # Update the leave request status
            leave_request = self.leave_request
            
            # Only update leave balance if transitioning to Approved
            if leave_request.status != 'Approved':
                leave_request.status = 'Approved'
                leave_request.save()
                
                # Update the employee's leave balance
                try:
                    current_year = timezone.now().year
                    balance = EmployeeLeaveBalance.objects.get(
                        employee=leave_request.employee,
                        leave_policy=leave_request.leave_policy,
                        year=current_year
                    )
                    balance.total_used_days += leave_request.leave_days
                    balance.save()
                except EmployeeLeaveBalance.DoesNotExist:
                    # Create a new balance record if one doesn't exist
                    EmployeeLeaveBalance.objects.create(
                        employee=leave_request.employee,
                        leave_policy=leave_request.leave_policy,
                        year=current_year,
                        total_used_days=leave_request.leave_days,
                        leave_balance=leave_request.leave_policy.leave_days_per_year - leave_request.leave_days
                    )
                
                # Mark the request as having its balance updated
                leave_request._balance_updated = True

    class Meta:
        verbose_name = "Leave Approval"
        verbose_name_plural = "Leave Approvals"
        ordering = ['leave_request', 'signatory']
        unique_together = ('leave_request', 'signatory')


class EmployeeLeaveBalance(models.Model):
    employee = models.ForeignKey(EmployeeBasicInformation, on_delete=models.CASCADE, related_name='leave_balances')
    year = models.IntegerField(help_text="Year for which the leave balance is maintained")
    leave_policy = models.ForeignKey(CompanyLeavePolicy, on_delete=models.CASCADE)
    
    total_used_days = models.IntegerField(default=0, help_text="Total number of leave days used in the year from the leave policy")
    leave_balance = models.IntegerField(default=0, help_text="Number of leave days remaining")
    
    carry_forward_balance = models.IntegerField(default=0, help_text="Number of leave days carried forward from the previous year")
    
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    def __str__(self):
        return f"{self.employee.employee_id} - {self.leave_policy.leave_type} - {self.leave_balance} days"
    
    def get_available_balance(self):
        """Get the total available leave balance including carried forward days"""
        return self.leave_policy.leave_days_per_year + self.carry_forward_balance - self.total_used_days
    
    def save(self, *args, **kwargs):
        # Calculate leave balance properly including carry forward
        self.leave_balance = self.get_available_balance()
        super().save(*args, **kwargs)
    
    def carry_forward_to_next_year(self):
        """Carry forward unused leave days to the next year"""
        unused_days = self.leave_policy.leave_days_per_year - self.total_used_days
        
        # Apply maximum carry forward limit
        carry_forward = min(unused_days, self.leave_policy.max_carry_forward_days)
        
        # Create or update balance for next year
        next_year = self.year + 1
        
        next_year_balance, created = EmployeeLeaveBalance.objects.get_or_create(
            employee=self.employee,
            leave_policy=self.leave_policy,
            year=next_year,
            defaults={
                'carry_forward_balance': carry_forward,
                'total_used_days': 0,
            }
        )
        
        if not created:
            next_year_balance.carry_forward_balance = carry_forward
            next_year_balance.save()
        
        return next_year_balance

    class Meta:
        verbose_name = "Employee Leave Balance"
        verbose_name_plural = "Employee Leave Balances"
        unique_together = ('employee', 'leave_policy', 'year')
        ordering = ['employee', 'leave_policy']
