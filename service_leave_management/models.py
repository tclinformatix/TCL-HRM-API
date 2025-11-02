from django.db import models
from django.core.exceptions import ValidationError
from django.utils import timezone
from business_company.models import Company, CompanyDepartment, Holiday,CompanyLocation
from employee.models import EmployeeBasicInformation
from django.db.models import Q
from datetime import timedelta
import os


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
    include_holidays = models.BooleanField(default=False, help_text="If true, weekends are counted as leave days")
    
    #earned leave
    include_earned_leave = models.BooleanField(default=False)
    earned_leave_start_date = models.DateField(null=True,blank=True)
    earned_leave_end_date = models.DateField(null=True,blank=True)
    employee_eligibilty = models.IntegerField(help_text="Number of years after Joining date, for leave to be effective",null=True,blank=True)
    number_of_days = models.IntegerField(null=True,blank=True)
    leave_earned_for_number_of_days = models.IntegerField(null=True,blank=True)
    encashment_policy = models.IntegerField(default=10) #max number of encashment days that can be requested
    max_earned_leave_balance = models.IntegerField(null=True,blank=True,default=40)

    #special leave
    is_special_leave = models.BooleanField(default=False)

    allow_document_upload = models.BooleanField(default=False)
    allow_previous_date = models.BooleanField(default=False)

    def clean(self):
        if self.is_special_leave and self.include_earned_leave:
            raise ValidationError(f"Cannot set both earned leave and special leave together")
        if self.include_earned_leave and CompanyLeavePolicy.objects.filter(include_earned_leave=True).exclude(id=self.id).exists():
            raise ValidationError(f"Earned Leave Category Already exists")
        if self.is_special_leave and CompanyLeavePolicy.objects.filter(is_special_leave=True).exclude(id=self.id).exists():
            raise ValidationError(f"Special Leave Category Already Exists")
        if self.include_earned_leave:
            if not self.earned_leave_start_date or not self.earned_leave_end_date:
                raise ValidationError("Earned leave start and end dates are required.")

        super().clean()

    def save(self, *args, **kwargs):
        self.clean()
        super().save(*args, **kwargs)

    allow_document_upload = models.BooleanField(default=False)
    allow_previous_date = models.BooleanField(default=False)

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
    signatory_location = models.ForeignKey(CompanyLocation, on_delete=models.CASCADE, null=True, blank=True, help_text="Location for this signatory layer")
    # The signatory fields are must. From frontend, this must be ensured
    signatory_department = models.ForeignKey(CompanyDepartment, on_delete=models.SET_NULL, null=True, blank=True, 
                                            help_text="Department of the signatory")
    signatory = models.ForeignKey('employee.EmployeeBasicInformation', on_delete=models.SET_NULL, null=True, blank=True, 
                                 help_text="Employee who is the signatory for this layer")
    
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    def is_highest_layer(self):
        max_layer = CompanyLeaveSignatoryLayer.objects.filter(
            company_leave_policy=self.company_leave_policy
        ).aggregate(models.Max('signatory_layer'))['signatory_layer__max']
        
        return self.signatory_layer == max_layer
    
    def get_next_layer(self):
        
        return (
            CompanyLeaveSignatoryLayer.objects
            .filter(
                company_leave_policy=self.company_leave_policy,
                signatory_layer__gt=self.signatory_layer
            )
            .order_by('signatory_layer')
            .first()
        )
    
    def clean(self):
        """Custom validation for signatory layers"""
        super().clean()
        
        # Ensure signatory layers start from appropriate number
        if (self.signatory_layer < 0):
            raise ValidationError(
                "Signatory layer must be more than 0"
            )
        
        if CompanyLeaveSignatoryLayer.objects.filter(
            company_leave_policy=self.company_leave_policy,
            signatory_layer=self.signatory_layer,
            signatory_location=self.signatory_location
        ).exclude(pk=self.pk).exists():
            raise ValidationError(
                f"A signatory layer with number {self.signatory_layer} already exists for this policy and location."
            )
        
    def save(self, *args, **kwargs):
        self.clean()
        super().save(*args, **kwargs)

    def __str__(self):
        return f"{self.company_leave_policy.company.name} - {self.company_leave_policy.leave_type} - Layer {self.signatory_layer}"
    
    class Meta:
        verbose_name = "Company Leave Signatory Layer"
        verbose_name_plural = "Company Leave Signatory Layers"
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
        editable=True,  # makes it read‑only in ModelForms/admin
    )
    leave_reason = models.TextField(null=True, blank=True)
    status = models.CharField(
        max_length=50,
        default='Pending',
        choices=STATUS_CHOICES,
    )
    replacement_employee = models.ForeignKey(EmployeeBasicInformation, on_delete=models.DO_NOTHING, null=True, blank=True, related_name='replacement_for')
    return_date = models.DateField(null=True, blank=True, help_text="Date the employee is expected to return to work")
    balance_already_updated = models.BooleanField(default=False, editable=False)
    created_by_hr = models.BooleanField(default=False, help_text="Indicates if this leave request was created by HR")
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    def __str__(self):
        return f"{self.employee.employee_id} - {self.leave_policy.leave_type} - {self.status}"

    def clean(self):
        # Validate end date is not before start date
        if self.leave_end_date < self.leave_start_date:
            raise ValidationError("Leave end date cannot be before start date.")
        
        working_days = self._calculate_working_days(self.leave_policy.include_holidays)
        if working_days == 0:
            non_working_dates = self._get_non_working_dates_in_range()
            non_working_dates_str = ", ".join([date.strftime('%Y-%m-%d (%A)') for date in non_working_dates])
            raise ValidationError(
                f"Your selected date range contains only company holidays or non-working days: {non_working_dates_str}. "
                f"Please select dates that include at least one working day."
            )
        
        overlapping_requests = LeaveRequest.objects.filter(
            employee=self.employee,
            status__in=['Pending', 'Approved'],  # Only consider active leave requests
        ).exclude(pk=self.pk).filter(
            Q(leave_start_date__lte=self.leave_end_date) &
            Q(leave_end_date__gte=self.leave_start_date)
        )
        
        if overlapping_requests.exists():
            raise ValidationError("This leave request overlaps with an existing leave request.")
        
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
                    
                    
                    if working_days > balance.get_available_balance():
                        raise ValidationError(f"Insufficient leave balance. Available: {balance.get_available_balance()}, Requested: {working_days}")
            except EmployeeLeaveBalance.DoesNotExist:
                # If no balance record exists, we might want to create one or raise an error
                raise ValidationError("No leave balance record exists for this employee and leave type.")

    # In your LeaveRequest model's save method:
    def save(self, *args, **kwargs):

        skip_custom_logic = kwargs.pop('skip_custom_logic', False)

        if not skip_custom_logic:
            # Check if this is a new object being created
            is_new = self.pk is None
            
            # Ensure dates are valid before calculating
            self.clean()

            self.leave_days = self._calculate_working_days(self.leave_policy.include_holidays)

            # Detect status change from non-approved to approved
            if not is_new:
                old_request = LeaveRequest.objects.get(pk=self.pk)
                old_status = old_request.status
                
                # Deduct balance: non-approved → approved
                if old_status != 'Approved' and self.status == 'Approved':
                    self._update_leave_balance_with_action('Approved')
                
                # Restore balance: approved → cancelled
                elif old_status == 'Approved' and self.status == 'Cancelled':
                    self._update_leave_balance_with_action('Cancelled')
            
            elif self.status == 'Approved':
                # New request that's already approved
                self._update_leave_balance_with_action('Approved')

            # Save the object
            super().save(*args, **kwargs)
        else:
            super().save(*args, **kwargs)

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

    def _restore_leave_balance(self):

        current_year = timezone.now().year
        try:
            balance = EmployeeLeaveBalance.objects.get(
                employee=self.employee,
                leave_policy=self.leave_policy,
                year=current_year
            )
            # Only restore if the balance would not go negative
            if balance.total_used_days >= self.leave_days:
                balance.total_used_days -= self.leave_days
                balance.save()
                print(f"Restored {self.leave_days} days to {self.employee.employee_id}'s {self.leave_policy.leave_type} balance")
            else:
                print(f"Warning: Cannot restore {self.leave_days} days - would result in negative used days for {self.employee.employee_id}")
        except EmployeeLeaveBalance.DoesNotExist:
            print(f"Warning: No leave balance record found for {self.employee.employee_id} - {self.leave_policy.leave_type}")

    def _update_leave_balance_with_action(self, action='Approved'):

        if action == 'Approved':
            self._update_leave_balance()
        elif action == 'Cancelled':
            self._restore_leave_balance()

    def get_department_head(self):

        if not self.employee.employee_department:
            return None
        
        # Find employees in the same department with designations
        department_employees = EmployeeBasicInformation.objects.filter(
            employee_department=self.employee.employee_department,
            employee_designation__isnull=False
        ).select_related('employee_designation')
        
        if not department_employees.exists():
            return None
        
        highest_weight = department_employees.filter(
            employee_designation__is_management=True
        ).aggregate(models.Max('employee_designation__designation_weight'))['employee_designation__designation_weight__max']
        
        if highest_weight is None:
            return None
        
        department_heads = department_employees.filter(
            employee_designation__is_management=True,
            employee_designation__designation_weight=highest_weight
        )
        
        return department_heads

    def _create_approval_records(self):
        """Create approval records with department head as layer 1 if needed"""
        

        # If department head approval is required
        if self.leave_policy.is_department_lead_first_signatory:
            department_heads = self.get_department_head()
            
            if department_heads and self.employee not in department_heads and not self.created_by_hr:
                for department_head in department_heads:
                    LeaveRequestApproval.objects.create(
                        leave_request=self,
                        department_lead=department_head,
                        status='Pending'
                    )

        employee_location = self.employee.employee_working_location

        layers = CompanyLeaveSignatoryLayer.objects.filter(
            company_leave_policy=self.leave_policy,
            signatory_location=employee_location
        ).order_by('signatory_layer')

        if not layers.exists():
            layers = CompanyLeaveSignatoryLayer.objects.filter(
                company_leave_policy=self.leave_policy,
                signatory_location__isnull=True
            ).order_by('signatory_layer')

        requester_is_signatory = False
        layer_number = None
        for layer in layers:
            if layer.signatory == self.employee:
                requester_is_signatory = True
                layer_number = layer.signatory_layer
                break

        if requester_is_signatory:
            for layer in layers:
                if layer.signatory_layer > layer_number:
                    LeaveRequestApproval.objects.create(
                        leave_request=self,
                        signatory=layer,
                        status='Pending'
                    )
        else:
            for layer in layers:
                LeaveRequestApproval.objects.create(
                    leave_request=self,
                    signatory=layer,
                    status='Pending'
                )

    def _calculate_working_days(self,include_holidays):
        """Calculate working days excluding company holidays and non-working days"""
        if not self.employee or not self.employee.employee_company:
            # Fallback to simple calculation if no company context
            delta = self.leave_end_date - self.leave_start_date
            return delta.days + 1
        
        company = self.employee.employee_company
        working_days = 0
        current_date = self.leave_start_date
        
        while current_date <= self.leave_end_date:
            if include_holidays:
                working_days += 1
            elif not Holiday.is_date_off(company, current_date,self.employee.employee_working_location):
                working_days += 1
            current_date += timedelta(days=1)
        
        return working_days

    def _get_non_working_dates_in_range(self):
        """Get list of non-working dates in the leave request range"""
        if not self.employee or not self.employee.employee_company:
            return []
        
        company = self.employee.employee_company
        non_working_dates = []
        current_date = self.leave_start_date
        
        while current_date <= self.leave_end_date:
            if Holiday.is_date_off(company, current_date,self.employee.employee_working_location):
                non_working_dates.append(current_date)
            current_date += timedelta(days=1)
        
        return non_working_dates

    def get_excluded_days_info(self):
        """Get information about excluded non-working days for user notification"""
        non_working_dates = self._get_non_working_dates_in_range()
        calendar_days = (self.leave_end_date - self.leave_start_date).days + 1
        working_days = self._calculate_working_days(self.leave_policy.include_holidays)
        
        return {
            'total_calendar_days': calendar_days,
            'working_days_applied': working_days,
            'excluded_days_count': len(non_working_dates),
            'excluded_dates': non_working_dates,
            'excluded_dates_formatted': [date.strftime('%Y-%m-%d (%A)') for date in non_working_dates]
        }
       
    def get_current_approval_layer(self):

        if self.status in ['Approved', 'Rejected', 'Cancelled']:
            return None

        if self.leave_policy.is_department_lead_first_signatory:
            pending_dept_approvals = self.approvals.filter(
                department_lead__isnull=False,
                status='Pending'
            )
            if pending_dept_approvals.exists():
                return {
                    'layer':-100, #flag for identifying department layer
                    'type': 'Department Head',
                    'approvers': [
                        approval.department_lead for approval in pending_dept_approvals
                    ]
                }

        employee_location = self.employee.employee_working_location

        layers = CompanyLeaveSignatoryLayer.objects.filter(
            company_leave_policy=self.leave_policy,
            signatory_location=employee_location
        ).order_by('signatory_layer')

        if not layers.exists():
            layers = CompanyLeaveSignatoryLayer.objects.filter(
                company_leave_policy=self.leave_policy,
                signatory_location__isnull=True
            ).order_by('signatory_layer')

        for layer in layers:
            pending_approvals = self.approvals.filter(
                signatory=layer,
                status='Pending'
            )
            if pending_approvals.exists():
                return {
                    'type': f"Signatory Layer {layer.signatory_layer}",
                    'layer': layer.signatory_layer,
                    'approvers': [
                        approval.signatory.signatory for approval in pending_approvals
                    ]
                }
        return None

    class Meta:
        verbose_name = "Leave Request"
        verbose_name_plural = "Leave Requests"
        ordering = ['employee', 'leave_start_date']

def getEmployeeLeaveRequestPicture(instance, filename):
    return f'employee_leave_request/{instance.leave_request.employee.employee_id}/{instance.leave_request.leave_policy.leave_type}/({instance.leave_request.leave_start_date}_{instance.leave_request.leave_end_date})/{filename}'
class LeaveRequestDocuments(models.Model):

    leave_request = models.ForeignKey(LeaveRequest,on_delete=models.CASCADE)
    document = models.FileField(upload_to=getEmployeeLeaveRequestPicture)
    uploaded_at = models.DateTimeField(auto_now_add=True)
    
    class Meta:
        verbose_name = "Leave Request Document"
        verbose_name_plural = "Leave Request Documents"

    def delete(self,*args, **kwargs):
        
        if os.path.isfile(self.document.path):
            os.remove(self.document.path)
        super().delete()


class LeaveRequestApproval(models.Model):
    APPROVAL_STATUS_CHOICES = [
        ('Pending', 'Pending'),
        ('Approved', 'Approved'),
        ('Rejected', 'Rejected'),
    ]
    
    leave_request = models.ForeignKey(LeaveRequest, on_delete=models.CASCADE, related_name='approvals')
    signatory = models.ForeignKey(CompanyLeaveSignatoryLayer, on_delete=models.CASCADE,null=True, blank=True)
    department_lead = models.ForeignKey(EmployeeBasicInformation, on_delete=models.SET_NULL, null=True, blank=True)
    status = models.CharField(max_length=50, default='Pending', choices=APPROVAL_STATUS_CHOICES)
    comments = models.TextField(null=True, blank=True)
    
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    
    def __str__(self):
        if self.department_lead:
            return f"{self.leave_request.employee.employee_id} - {self.leave_request.leave_policy.leave_type} - Department Head - {self.status}"
        elif self.signatory:
            return f"{self.leave_request.employee.employee_id} - {self.leave_request.leave_policy.leave_type} - Layer {self.signatory.signatory_layer} - {self.status}"
        else:
            return f"{self.leave_request.employee.employee_id} - {self.leave_request.leave_policy.leave_type} - Unknown Approver - {self.status}"
    
    def save(self, *args, **kwargs):
        is_new = self.pk is None
        old_status = None
        
        if not is_new:
            old_approval = LeaveRequestApproval.objects.get(pk=self.pk)
            old_status = old_approval.status
        
        # Check if this user can actually approve at this time
        if not is_new and old_status == 'Pending' and self.status in ['Approved', 'Rejected']:
            if not self._can_user_act_now():
                # Prevent the save if it's not their turn (except for highest layer)
                return
            
        super().save(*args, **kwargs)

        if self.department_lead:
            if (is_new or old_status != 'Approved') and self.status == 'Approved':
                # Auto-approve all other pending department head approvals for same request
                other_dept_approvals = LeaveRequestApproval.objects.filter(
                    leave_request=self.leave_request,
                    department_lead__isnull=False,
                    status='Pending'
                ).exclude(id=self.id)
                
                other_dept_approvals.update(
                    status='Approved',
                    comments='Auto-approved due to department head approval by another department head'
                )
                
            elif (is_new or old_status != 'Rejected') and self.status == 'Rejected':
                # Auto-reject all other department head approvals for same request
                other_dept_approvals = LeaveRequestApproval.objects.filter(
                    leave_request=self.leave_request,
                    department_lead__isnull=False
                ).exclude(id=self.id)
                
                other_dept_approvals.update(
                    status='Rejected',
                    comments='Auto-rejected due to department head rejection by another department head'
                )
                
                # Reject the entire leave request
                self.leave_request.status = 'Rejected'
                self.leave_request.save(update_fields=['status'])

        if self.signatory:
            current_layer_num = self.signatory.signatory_layer
            employee_location = self.leave_request.employee.employee_working_location

            # Get all layers for this leave request's policy
            all_layers = CompanyLeaveSignatoryLayer.objects.filter(
                company_leave_policy=self.leave_request.leave_policy,
                signatory_location=employee_location
            ).order_by('signatory_layer')

            if not all_layers.exists():
                all_layers = CompanyLeaveSignatoryLayer.objects.filter(
                    company_leave_policy=self.leave_request.leave_policy,
                    signatory_location__isnull=True
                ).order_by('signatory_layer')
            
            highest_layer_num = all_layers.aggregate(models.Max('signatory_layer'))['signatory_layer__max']
            is_highest_layer = (current_layer_num == highest_layer_num)
            
            # If this approval was changed to 'Approved'
            if (is_new or old_status != 'Approved') and self.status == 'Approved':
                if is_highest_layer:
                    # Highest layer approval - approve entire request and all lower layers
                    self._highest_layer_approve_override()

                else:
                    self._handle_layer_approval()

            # If this approval was changed to 'Rejected'
            if (is_new or old_status != 'Rejected') and self.status == 'Rejected':
                if is_highest_layer:
                    # Highest layer rejection - reject entire request and all layers
                    self._highest_layer_reject_override()
                else:
                    self._handle_layer_rejection()

    def _handle_layer_approval(self):

        current_layer_num = self.signatory.signatory_layer
        employee_location = self.leave_request.employee.employee_working_location
        
        # Get all signatories in the same layer for this location
        same_layer_signatories = CompanyLeaveSignatoryLayer.objects.filter(
            company_leave_policy=self.leave_request.leave_policy,
            signatory_location=employee_location,
            signatory_layer=current_layer_num
        )
        
        if not same_layer_signatories.exists():
            same_layer_signatories = CompanyLeaveSignatoryLayer.objects.filter(
                company_leave_policy=self.leave_request.leave_policy,
                signatory_location__isnull=True,
                signatory_layer=current_layer_num
            )
        
        # Auto-approve all other pending approvals in the same layer
        same_layer_approvals = LeaveRequestApproval.objects.filter(
            leave_request=self.leave_request,
            signatory__in=same_layer_signatories,
            status='Pending'
        ).exclude(id=self.id)
        
        same_layer_approvals.update(
            status='Approved',
            comments='Auto-approved due to layer approval'
        )
        
        # Check if we can move to next layer or complete
        self._check_sequential_completion()

    def _handle_layer_rejection(self):

        current_layer_num = self.signatory.signatory_layer
        employee_location = self.leave_request.employee.employee_working_location
        
        # Get all signatories in the same layer for this location
        same_layer_signatories = CompanyLeaveSignatoryLayer.objects.filter(
            company_leave_policy=self.leave_request.leave_policy,
            signatory_location=employee_location,
            signatory_layer=current_layer_num
        )
        
        if not same_layer_signatories.exists():
            same_layer_signatories = CompanyLeaveSignatoryLayer.objects.filter(
                company_leave_policy=self.leave_request.leave_policy,
                signatory_location__isnull=True,
                signatory_layer=current_layer_num
            )
        
        # Auto-reject all other approvals in the same layer
        same_layer_approvals = LeaveRequestApproval.objects.filter(
            leave_request=self.leave_request,
            signatory__in=same_layer_signatories
        ).exclude(id=self.id)
        
        same_layer_approvals.update(
            status='Rejected',
            comments='Auto-rejected due to layer rejection'
        )
        
        # Reject the entire leave request
        self.leave_request.status = 'Rejected'
        self.leave_request.save(update_fields=['status'])

    def _can_user_act_now(self):
        """Check if this user can approve/reject at this time"""
        
        # Check if request already rejected
        if LeaveRequestApproval.objects.filter(leave_request=self.leave_request, status='Rejected').exists():
            # If the request is rejected, only the highest layer can act
            if self.signatory:
                employee_location = self.leave_request.employee.employee_working_location
                
                all_layers = CompanyLeaveSignatoryLayer.objects.filter(
                    company_leave_policy=self.leave_request.leave_policy,
                    signatory_location=employee_location
                ).order_by('signatory_layer')
                
                if not all_layers.exists():
                    all_layers = CompanyLeaveSignatoryLayer.objects.filter(
                        company_leave_policy=self.leave_request.leave_policy,
                        signatory_location__isnull=True
                    ).order_by('signatory_layer')
                
                highest_layer_num = all_layers.aggregate(models.Max('signatory_layer'))['signatory_layer__max']
                if not (self.signatory and self.signatory.signatory_layer == highest_layer_num):
                    return False
        
        # Department head logic
        if self.department_lead:
            # Check if another department head has already decided
            existing_dept_decision = LeaveRequestApproval.objects.filter(
                leave_request=self.leave_request,
                department_lead__isnull=False,
                status__in=['Approved', 'Rejected']
            ).exclude(id=self.id if self.id else 0).exists()
            return not existing_dept_decision
        
        # Signatory logic
        if not self.signatory:
            return False
        
        employee_location = self.leave_request.employee.employee_working_location
        
        # Get all layers
        all_layers = CompanyLeaveSignatoryLayer.objects.filter(
            company_leave_policy=self.leave_request.leave_policy,
            signatory_location=employee_location
        ).order_by('signatory_layer')
        
        if not all_layers.exists():
            all_layers = CompanyLeaveSignatoryLayer.objects.filter(
                company_leave_policy=self.leave_request.leave_policy,
                signatory_location__isnull=True
            ).order_by('signatory_layer')
        
        highest_layer_num = all_layers.aggregate(models.Max('signatory_layer'))['signatory_layer__max']
        
        # Highest layer can always act (override capability)
        if self.signatory.signatory_layer == highest_layer_num:
            return True
        
        # For non-highest layers, check department head requirement
        if self.leave_request.leave_policy.is_department_lead_first_signatory:
            # Check if department head approvals exist for this request
            dept_head_approvals = LeaveRequestApproval.objects.filter(
                leave_request=self.leave_request,
                department_lead__isnull=False
            )
            
            if dept_head_approvals.exists():
                # Department head approval required and exists in workflow
                dept_head_approved = dept_head_approvals.filter(status='Approved').exists()
                dept_head_rejected = dept_head_approvals.filter(status='Rejected').exists()
                
                if dept_head_rejected:
                    # If department head rejected, signatories cannot act (except highest layer)
                    return False
                elif not dept_head_approved:
                    # Department head hasn't approved yet, signatories must wait
                    return False
                # If department head approved, continue to check turn-based logic
            # If no department head approvals exist, it means the employee is their own department head
            # or no department head was found, so continue with normal flow
        
        # Check if it's this signatory's turn in the sequence
        return self._is_users_turn()

    def _is_users_turn(self):
        """Check if it's this user's turn in the sequence"""
        if not self.signatory:
            return False
        
        employee_location = self.leave_request.employee.employee_working_location
        current_layer_num = self.signatory.signatory_layer

        all_layer_nums = CompanyLeaveSignatoryLayer.objects.filter(
            company_leave_policy=self.leave_request.leave_policy,
            signatory_location=employee_location
        ).values_list('signatory_layer', flat=True).distinct().order_by('signatory_layer')

        if not all_layer_nums:
            all_layer_nums = CompanyLeaveSignatoryLayer.objects.filter(
                company_leave_policy=self.leave_request.leave_policy,
                signatory_location__isnull=True
            ).values_list('signatory_layer', flat=True).distinct().order_by('signatory_layer')
        
        previous_layer_nums = [num for num in all_layer_nums if num < current_layer_num]
        
        for prev_layer_num in previous_layer_nums:
            # Get all signatories in the previous layer
            prev_layer_signatories = CompanyLeaveSignatoryLayer.objects.filter(
                company_leave_policy=self.leave_request.leave_policy,
                signatory_location=employee_location,
                signatory_layer=prev_layer_num
            )
            
            if not prev_layer_signatories.exists():
                prev_layer_signatories = CompanyLeaveSignatoryLayer.objects.filter(
                    company_leave_policy=self.leave_request.leave_policy,
                    signatory_location__isnull=True,
                    signatory_layer=prev_layer_num
                )
            
            # Check if any signatory in previous layer has approved
            prev_layer_approved = LeaveRequestApproval.objects.filter(
                leave_request=self.leave_request,
                signatory__in=prev_layer_signatories,
                status='Approved'
            ).exists()
            
            if not prev_layer_approved:
                return False
        
        return True

    def _highest_layer_approve_override(self):
        """Highest layer approved - override all lower layers and approve request"""
        # Mark all other pending approvals as approved
        # LeaveRequestApproval.objects.filter(
        #     leave_request=self.leave_request,
        #     status__in=['Pending','Rejected']
        # ).exclude(id=self.id).update(  # Exclude current approval to avoid updating itself
        #     status='Approved',
        #     comments='Auto-approved due to highest layer override'
        # )
        # Approve the leave request
        if self.leave_request.status != 'Approved':
            self.leave_request.status = 'Approved'
            self.leave_request.save()
            # self._update_leave_balance_for_approval()

    def _highest_layer_reject_override(self):
        """Highest layer rejected - override all and reject request"""
        # Mark all other pending approvals as rejected
        # LeaveRequestApproval.objects.filter(
        #     leave_request=self.leave_request,
        #     status__in=['Pending','Approved']
        # ).exclude(id=self.id).update(  # Exclude current approval to avoid updating itself
        #     status='Rejected',
        #     comments='Auto-rejected due to highest layer override'
        # )
        
        # Reject the leave request
        if self.leave_request.status != 'Rejected':

            self.leave_request.status = 'Rejected'
            self.leave_request.save(update_fields=['status'])

    def _check_sequential_completion(self):

        """"
        Saifee updated
        """
        # Get ALL approvals for this request (including highest layer)
        all_approvals = LeaveRequestApproval.objects.filter(
            leave_request=self.leave_request
        )
        
        # Get highest layer info for override logic
        employee_location = self.leave_request.employee.employee_working_location
        
        all_layers = CompanyLeaveSignatoryLayer.objects.filter(
            company_leave_policy=self.leave_request.leave_policy,
            signatory_location=employee_location
        )
        if not all_layers.exists():
            all_layers = CompanyLeaveSignatoryLayer.objects.filter(
                company_leave_policy=self.leave_request.leave_policy,
                signatory_location__isnull=True
            )
        
        highest_layer_num = all_layers.aggregate(models.Max('signatory_layer'))['signatory_layer__max']
        
        # Check if highest layer has made a decision
        highest_layer_approval = all_approvals.filter(
            signatory__signatory_layer=highest_layer_num
        ).first()
        
        # HIGHEST LAYER OVERRIDE LOGIC
        if highest_layer_approval and highest_layer_approval.status == 'Approved':
            # If highest layer approved, approve the request regardless of other layers' decisions
            if self.leave_request.status != 'Approved':
                self.leave_request.status = 'Approved'
                self.leave_request.save()
            return  # Exit early - highest layer override takes precedence
                
        elif highest_layer_approval and highest_layer_approval.status == 'Rejected':
            # If highest layer rejected, reject the request regardless of other layers' decisions
            if self.leave_request.status != 'Rejected':
                self.leave_request.status = 'Rejected'
                self.leave_request.save(update_fields=['status'])
            return  # Exit early - highest layer override takes precedence
        
        # NORMAL SEQUENTIAL FLOW (when highest layer hasn't decided yet)
        # Check if ALL layers are approved (including highest layer)
        all_approved = all(
            approval.status == 'Approved' 
            for approval in all_approvals
        )
        
        # Check if any layer has rejected
        any_rejected = any(
            approval.status == 'Rejected'
            for approval in all_approvals
        )

        if any_rejected:
            # If any layer rejected and highest hasn't overridden, reject request
            if self.leave_request.status != 'Rejected':
                self.leave_request.status = 'Rejected'
                self.leave_request.save(update_fields=['status'])

        elif all_approved and all_approvals.exists():
            # Only approve if ALL layers (including highest) have approved
            if self.leave_request.status != 'Approved':
                self.leave_request.status = 'Approved'
                self.leave_request.save()
                # self._update_leave_balance_for_approval()


        def _update_leave_balance_for_approval(self):
            """Update employee leave balance when request is approved"""
            current_year = timezone.now().year
            try:
                balance = EmployeeLeaveBalance.objects.get(
                    employee=self.leave_request.employee,
                    leave_policy=self.leave_request.leave_policy,
                    year=current_year
                )
                balance.total_used_days += self.leave_request.leave_days
                balance.save()
            except EmployeeLeaveBalance.DoesNotExist:
                EmployeeLeaveBalance.objects.create(
                    employee=self.leave_request.employee,
                    leave_policy=self.leave_request.leave_policy,
                    year=current_year,
                    total_used_days=self.leave_request.leave_days,
                    leave_balance=self.leave_request.leave_policy.leave_days_per_year - self.leave_request.leave_days
                )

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
        if self.leave_policy.include_earned_leave:
            return self.leave_balance
        elif self.leave_policy.is_special_leave:
            return self.leave_policy.leave_days_per_year - self.total_used_days
        else:
            return self.leave_policy.leave_days_per_year + self.carry_forward_balance - self.total_used_days
    
    def save(self, *args, **kwargs):
        # Calculate leave balance properly including carry forward
        self.leave_balance = self.get_available_balance()
        super().save(*args, **kwargs)
    
    def carry_forward_to_next_year(self):
        """Carry forward unused leave days to the next year"""
        if self.leave_policy.is_special_leave:
            next_year = self.year + 1
            next_year_balance, created = EmployeeLeaveBalance.objects.get_or_create(
                employee=self.employee,
                leave_policy=self.leave_policy,
                year=next_year,
                defaults={
                    'carry_forward_balance': 0,
                    'total_used_days': 0,
                    'leave_balance':self.leave_policy.leave_days_per_year
                }
            )
            if not created:
                next_year_balance.carry_forward_balance = 0
                next_year_balance.total_used_days = 0
                next_year_balance.leave_balance = self.leave_policy.leave_days_per_year
                next_year_balance.save()

            return next_year_balance
        elif self.leave_policy.include_earned_leave:
            return None#will be handeled by celery task
        else:
            unused_days = self.leave_policy.leave_days_per_year - self.total_used_days
            carry_forward = min(unused_days, self.leave_policy.max_carry_forward_days)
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

class EncashmentRequest(models.Model):

    STATUS_CHOICES = [
        ('Pending', 'Pending'),
        ('Approved', 'Approved'),
        ('Rejected', 'Rejected'),
        ('Cancelled', 'Cancelled'),
    ]

    employee  = models.ForeignKey(EmployeeBasicInformation,on_delete=models.CASCADE)
    number_of_days_requested = models.IntegerField()
    status = models.CharField(max_length=50,default='Pending',choices=STATUS_CHOICES)

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = 'Encashment Requests'

    def __str__(self):
        return f"Encashment request by {self.employee.employee_full_name()}({self.employee.employee_id}) - Days requested: {self.number_of_days_requested}"

    def get_current_pending_approval_layer(self):
        return self.approval_layers.filter(
            status='Pending'
        ).order_by('signatory__signatory_layer').first()
    
    def get_next_approval_layer(self, current_layer):

        if not current_layer:
            return None
        
        current_layer_number = current_layer.signatory.signatory_layer
        next_layer_number = current_layer_number + 1
        
        try:
            next_layer = self.approval_layers.get(
                signatory__signatory_layer=next_layer_number
            )
            return next_layer
        except EncashmentSignatoryApprovalLayer.DoesNotExist:
            return None
        
    def get_or_create_current_approval_layer(self):

        company = self.employee.employee_company
        existing_layers = self.approval_layers.order_by('-signatory__signatory_layer')
        if not existing_layers.exists():
            # No approval layers exist, create the first one (layer 1)
            first_signatory_layer = EncashmentSignatoryLayer.objects.filter(
                company=company,
                signatory_layer=1
            ).first()
            
            if not first_signatory_layer:
                return {'error':'No signatory layer created'}
            
            approval_layer = EncashmentSignatoryApprovalLayer.objects.create(
                encashment_request=self,
                signatory=first_signatory_layer,
                status='Pending'
            )
            return approval_layer
        
        # Get the highest layer that exists for this request
        highest_approval_layer = existing_layers.first()
        
        # If the highest layer is not approved, return it (it's the current layer)
        if highest_approval_layer.status != 'Approved':
            return highest_approval_layer
        
        # The highest layer is approved, so we need to create the next layer
        next_layer_number = highest_approval_layer.signatory.signatory_layer + 1
        
        # Check if the next signatory layer exists in the system
        next_signatory_layer = EncashmentSignatoryLayer.objects.filter(
            company=company,
            signatory_layer=next_layer_number
        ).first()
        
        if not next_signatory_layer:
            # No more layers to approve, all approvals complete
            return {'success':'All layer created'}
        
        # Create the next approval layer
        approval_layer = EncashmentSignatoryApprovalLayer.objects.create(
            encashment_request=self,
            signatory=next_signatory_layer,
            status='Pending'
        )
        return approval_layer


class EncashmentSignatoryLayer(models.Model):

    company = models.ForeignKey(Company, on_delete=models.CASCADE, related_name='encashment_signatory_layers')
    signatory_layer = models.IntegerField(default=1)
    signatory = models.ManyToManyField(EmployeeBasicInformation)
    
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    
    def clean(self):
        super().clean()

        if (self.signatory_layer < 0):
            raise ValidationError(
                "Signatory layer must be more than 0"
            )
        
        if EncashmentSignatoryLayer.objects.filter(
            company=self.company,
            signatory_layer=self.signatory_layer
        ).exclude(pk=self.pk).exists():
            raise ValidationError(
                f"A signatory layer with number {self.signatory_layer} already exists for this company."
            )
        
        existing_layers = EncashmentSignatoryLayer.objects.filter(
            company=self.company
        ).exclude(pk=self.pk).order_by('signatory_layer')

        if existing_layers.exists():
            existing_layer_numbers = list(existing_layers.values_list('signatory_layer', flat=True))
            
            # If this is not the first layer, check sequential order
            if self.signatory_layer != 1:
                expected_layer = max(existing_layer_numbers) + 1
                if self.signatory_layer != expected_layer and self.signatory_layer not in existing_layer_numbers:
                    raise ValidationError(
                        f"Signatory layer must be sequential. Expected layer {expected_layer}, but got {self.signatory_layer}."
                    )
        
        if self.pk:
            current_employees = self.signatory.all()
            for employee in current_employees:
                existing_layers = EncashmentSignatoryLayer.objects.filter(
                    company=self.company,
                    signatory=employee
                ).exclude(pk=self.pk)
                
                if existing_layers.exists():
                    raise ValidationError(
                        f"Employee {employee} is already assigned to another signatory layer for this company."
                    )
                
    def validate_employees_not_in_other_layers(self, employees):

        for employee in employees:
            existing_layers = EncashmentSignatoryLayer.objects.filter(
                company=self.company,
                signatory=employee
            ).exclude(pk=self.pk)
            
            if existing_layers.exists():
                raise ValidationError(
                    f"Employee {employee} is already assigned to another signatory layer for this company."
                )
    
    def add_signatories(self, *employees):

        self.validate_employees_not_in_other_layers(employees)
        self.signatory.add(*employees)
        
    def set_signatories(self, employees):

        self.validate_employees_not_in_other_layers(employees)
        self.signatory.set(employees)

    def save(self, *args, **kwargs):
        self.clean()
        super().save(*args, **kwargs)

    def __str__(self):
        return f"{self.company.name} - Layer {self.signatory_layer}"

    def _get_lowest_layer(self):
        lowest_layer = EncashmentSignatoryLayer.objects.filter(company=self.company).order_by('signatory_layer').first()
        return lowest_layer
    
    def _get_highest_layer(self):
        highest_layer = EncashmentSignatoryLayer.objects.filter(company=self.company).order_by('-signatory_layer').first()
        return highest_layer

    @staticmethod
    def get_employee_signatory_layers(employee, company):
        return EncashmentSignatoryLayer.objects.filter(company=company,signatory__in=[employee])
    
    @staticmethod
    def is_employee_in_highest_layer(employee, company):
        highest_layer = EncashmentSignatoryLayer.objects.filter(company=company).order_by('-signatory_layer').first()
        if highest_layer:
            return highest_layer.signatory.filter(employee_id=employee.employee_id).exists()
        return False

    class Meta:
        verbose_name = "Encashment Signatory Layer"
        verbose_name_plural = "Encashment Signatory Layers"
        ordering = ['company', 'signatory_layer']

class EncashmentSignatoryApprovalLayer(models.Model):

    APPROVAL_STATUS_CHOICES = [
        ('Pending', 'Pending'),
        ('Approved', 'Approved'),
        ('Rejected', 'Rejected'),
    ]

    encashment_request = models.ForeignKey(EncashmentRequest, on_delete=models.CASCADE, related_name='approval_layers')
    signatory = models.ForeignKey(EncashmentSignatoryLayer, on_delete=models.CASCADE)
    status = models.CharField(max_length=50, default='Pending', choices=APPROVAL_STATUS_CHOICES)
    comments = models.JSONField(default=dict,blank=True,help_text="Store method-specific fields as JSON")

    action_by = models.ForeignKey(EmployeeBasicInformation,null=True,blank=True,on_delete=models.SET_NULL)

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    def __str__(self):
        return f"Approval Layer for {self.encashment_request} - {self.signatory}"
    
    @staticmethod
    def get_current_approval_layer(encashment_request):
        return EncashmentSignatoryApprovalLayer.objects.filter(encashment_request=encashment_request, status='Pending').order_by('signatory__signatory_layer').first()
    
    @staticmethod
    def get_current_approval_layer_people(encashment_request):
        current_layer = EncashmentSignatoryApprovalLayer.get_current_approval_layer(encashment_request)
        if current_layer:
            return current_layer.signatory.signatory.all()
        return EmployeeBasicInformation.objects.none()
    
    @staticmethod
    def can_approve_or_reject(employee,encashment_request):
        current_approval_layer_people = EncashmentSignatoryApprovalLayer.get_current_approval_layer_people(encashment_request)
        if employee in current_approval_layer_people:
            return True
        else:
            return False
    
    def is_previous_layer_approved(self):
    
        current_layer_number = self.signatory.signatory_layer
        
        # Get the previous layer (one level lower)
        previous_layer_number = current_layer_number - 1
        
        if previous_layer_number < 1:
            # No previous layer exists, so return True
            return True
        
        try:
            previous_approval_layer = EncashmentSignatoryApprovalLayer.objects.get(
                encashment_request=self.encashment_request,
                signatory__signatory_layer=previous_layer_number
            )
            return previous_approval_layer.status == 'Approved'
        except EncashmentSignatoryApprovalLayer.DoesNotExist:
            return True
