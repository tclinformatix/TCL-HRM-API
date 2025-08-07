from django.db import models
from django.core.exceptions import ValidationError
from django.utils import timezone
from business_company.models import Company, CompanyDepartment, Holiday
from employee.models import EmployeeBasicInformation
from django.db.models import Q
from datetime import timedelta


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

    def is_highest_layer(self):
        max_layer = CompanyLeaveSignatoryLayer.objects.filter(
            company_leave_policy=self.company_leave_policy
        ).aggregate(models.Max('signatory_layer'))['signatory_layer__max']
        
        return self.signatory_layer == max_layer
    
    def clean(self):
        """Custom validation for signatory layers"""
        super().clean()
        
        # Ensure signatory layers start from appropriate number
        if (self.company_leave_policy and 
            self.company_leave_policy.is_department_lead_first_signatory and 
            self.signatory_layer <= 1):
            
            raise ValidationError(
                "Signatory layer must be more than 1 or higher when department head approval is required. "
                "Layer 1 is reserved for department head."
            )
        
        elif (self.company_leave_policy and 
              not self.company_leave_policy.is_department_lead_first_signatory and 
              self.signatory_layer < 1):
            
            raise ValidationError("Signatory layer must be 1 or higher.")
        
    def save(self, *args, **kwargs):
        self.clean()
        super().save(*args, **kwargs)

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
        
        working_days = self._calculate_working_days()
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
        # Check if this is a new object being created
        is_new = self.pk is None
        
        # Ensure dates are valid before calculating
        self.clean()
        
        self.leave_days = self._calculate_working_days()
        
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
        
        # Find the employee with highest designation weight (department head)
        department_head = department_employees.filter(employee_designation__is_management=True).order_by('-employee_designation__designation_weight').first()
        
        # Don't return the same employee as department head of themselves
        if department_head == self.employee:
            return None
        
        return department_head

    def _create_approval_records(self):
        """Create approval records with department head as layer 1 if needed"""
        
        # Get all layers for this policy
        layers = CompanyLeaveSignatoryLayer.objects.filter(
            company_leave_policy=self.leave_policy
        ).order_by('signatory_layer')

        # Fallback: if there are none, use layers from the same company
        if not layers.exists():
            layers = CompanyLeaveSignatoryLayer.objects.filter(
                company_leave_policy__company=self.leave_policy.company
            ).order_by('signatory_layer')

        # If department head approval is required
        if self.leave_policy.is_department_lead_first_signatory:
            department_head = self.get_department_head()
            
            if department_head:
                # Check if department head is already defined as layer 1
                layer_1_exists = layers.filter(signatory_layer=1).exists()
                
                if not layer_1_exists:
                    # Create layer 1 for department head
                    dept_head_layer = CompanyLeaveSignatoryLayer.objects.create(
                        company_leave_policy=self.leave_policy,
                        signatory_layer=1,
                        signatory=department_head
                    )
                    # Refresh layers queryset to include the new layer
                    layers = CompanyLeaveSignatoryLayer.objects.filter(
                        company_leave_policy=self.leave_policy
                    ).order_by('signatory_layer')
                else:
                    # Update existing layer 1 to be department head
                    layer_1 = layers.get(signatory_layer=1)
                    layer_1.signatory = department_head
                    layer_1.save()

        # Create approval records for ALL layers, but skip if employee is the signatory
        for layer in layers:
            # Skip creating approval for department head's own request
            if layer.signatory == self.employee:
                continue
                
            LeaveRequestApproval.objects.create(
                leave_request=self,
                signatory=layer,
                status='Pending'
            )

    def _calculate_working_days(self):
        """Calculate working days excluding company holidays and non-working days"""
        if not self.employee or not self.employee.employee_company:
            # Fallback to simple calculation if no company context
            delta = self.leave_end_date - self.leave_start_date
            return delta.days + 1
        
        company = self.employee.employee_company
        working_days = 0
        current_date = self.leave_start_date
        
        while current_date <= self.leave_end_date:
            if not Holiday.is_date_off(company, current_date):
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
            if Holiday.is_date_off(company, current_date):
                non_working_dates.append(current_date)
            current_date += timedelta(days=1)
        
        return non_working_dates

    def get_excluded_days_info(self):
        """Get information about excluded non-working days for user notification"""
        non_working_dates = self._get_non_working_dates_in_range()
        calendar_days = (self.leave_end_date - self.leave_start_date).days + 1
        working_days = self._calculate_working_days()
        
        return {
            'total_calendar_days': calendar_days,
            'working_days_applied': working_days,
            'excluded_days_count': len(non_working_dates),
            'excluded_dates': non_working_dates,
            'excluded_dates_formatted': [date.strftime('%Y-%m-%d (%A)') for date in non_working_dates]
        }
       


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
        
        # Check if this user can actually approve at this time
        if not is_new and old_status == 'Pending' and self.status in ['Approved', 'Rejected']:
            if not self._can_user_act_now():
                # Prevent the save if it's not their turn (except for highest layer)
                return
        
        super().save(*args, **kwargs)
        
        # Get all layers for this leave request's policy
        all_layers = CompanyLeaveSignatoryLayer.objects.filter(
            company_leave_policy=self.leave_request.leave_policy
        ).order_by('signatory_layer')
        
        highest_layer = all_layers.last() if all_layers.exists() else None
        is_highest_layer = (highest_layer and self.signatory == highest_layer)
        
        # If this approval was changed to 'Approved'
        if (is_new or old_status != 'Approved') and self.status == 'Approved':
            if is_highest_layer:
                # Highest layer approval - approve entire request and all lower layers
                self._highest_layer_approve_override()
            else:
                # Lower layer approval - notify next layer and check completion
                self._notify_next_layer_if_needed()
                self._check_sequential_completion()
        
        # If this approval was changed to 'Rejected'
        if (is_new or old_status != 'Rejected') and self.status == 'Rejected':
            if is_highest_layer:
                # Highest layer rejection - reject entire request and all layers
                self._highest_layer_reject_override()
            else:
                # Lower layer rejection - reject the request
                self.leave_request.status = 'Rejected'
                self.leave_request.save(update_fields=['status'])


    def _can_user_act_now(self):
        """Check if this user can approve/reject at this time"""
        all_layers = CompanyLeaveSignatoryLayer.objects.filter(
            company_leave_policy=self.leave_request.leave_policy
        ).order_by('signatory_layer')
        
        highest_layer = all_layers.last()
        
        # Check if this is the highest layer (can always act)
        if highest_layer and self.signatory == highest_layer:
            return True
        
        # For lower layers, check if it's their turn
        return self._is_users_turn()

    def _is_users_turn(self):
        """Check if it's this user's turn in the sequence"""
        all_layers = CompanyLeaveSignatoryLayer.objects.filter(
            company_leave_policy=self.leave_request.leave_policy
        ).order_by('signatory_layer')
        
        current_layer_num = self.signatory.signatory_layer
        
        # Check if all previous layers have been approved
        previous_layers = all_layers.filter(
            signatory_layer__lt=current_layer_num
        )
        
        for prev_layer in previous_layers:
            try:
                prev_approval = LeaveRequestApproval.objects.get(
                    leave_request=self.leave_request,
                    signatory=prev_layer
                )
                if prev_approval.status != 'Approved':
                    return False  # Previous layer hasn't approved yet
            except LeaveRequestApproval.DoesNotExist:
                continue
        
        return True

    def _notify_next_layer_if_needed(self):
        """Notify the next layer that it's now their turn"""
        all_layers = CompanyLeaveSignatoryLayer.objects.filter(
            company_leave_policy=self.leave_request.leave_policy
        ).order_by('signatory_layer')
        
        current_layer_num = self.signatory.signatory_layer
        
        # Find the IMMEDIATE next layer in sequence (don't exclude highest layer)
        next_layer = all_layers.filter(
            signatory_layer__gt=current_layer_num
        ).first()  # Get the very next layer
        
        print(f"Current layer: {current_layer_num}")
        print(f"Next layer found: {next_layer.signatory_layer if next_layer else 'None'}")
        
        if next_layer:
            print(f"Notifying layer {next_layer.signatory_layer}")
            # Notify the next layer signatory (could be highest or intermediate)
            self._send_notification_to_layer(next_layer)
        else:
            print("No next layer found to notify")

    def _send_notification_to_layer(self, layer):
        """Send notification to the next layer signatory - PROTOTYPE"""
        print("herer123123213")
        if layer.signatory:
            print("here454545")
            self._send_notification_to_employee(
                employee=layer.signatory,
                leave_request=self.leave_request,
                notification_type='LEAVE_APPROVAL_TURN'
            )
        elif layer.signatory_department:
            self._send_notification_to_department(
                department=layer.signatory_department,
                leave_request=self.leave_request,
                notification_type='LEAVE_APPROVAL_TURN'
            )

    def _send_notification_to_employee(self, employee, leave_request, notification_type):
        # if os.environ.get('PROJECT_ENVIRONMENT') == 'development':
        #     link = 'http://localhost:3000/leave-management/leave-approval'
        # else:
        #     link = 'https://hrm.tclinformatix.com/leave-management/leave-approval'
        # notification = notification_service.create_notification(title=f"Approve/Decline Leave Request",description="An Employee requested for leave.",
        #                                                             link=link,company=employee.employee_company)
        # notification_service.send_to_user(notification,employee.employee_id)
        pass
        

    def _send_notification_to_department(self, department, leave_request, notification_type):
        """Send notification to department - PROTOTYPE"""
        # TODO: Implement department notification
        pass

    def _highest_layer_approve_override(self):
        """Highest layer approved - override all lower layers and approve request"""
        # Mark all other pending approvals as approved
        LeaveRequestApproval.objects.filter(
            leave_request=self.leave_request,
            status='Pending'
        ).exclude(id=self.id).update(  # Exclude current approval to avoid updating itself
            status='Approved',
            comments='Auto-approved due to highest layer override'
        )
        
        # Approve the leave request
        if self.leave_request.status != 'Approved':
            self.leave_request.status = 'Approved'
            self.leave_request.save()
            self._update_leave_balance_for_approval()

        # employee = self.leave_request.employee
        # if os.environ.get('PROJECT_ENVIRONMENT') == 'development':
        #     link = 'http://localhost:3000/leave-management/employee-leave'
        # else:
        #     link = 'https://hrm.tclinformatix.com/leave-management/employee-leave'
        # notification = notification_service.create_notification(title=f"Leave Request Approved",description="Your leave request has been approved.",
        #                                                             link=link,company=employee.employee_company)
        # notification_service.send_to_user(notification,employee.employee_id)

    def _highest_layer_reject_override(self):
        """Highest layer rejected - override all and reject request"""
        # Mark all other pending approvals as rejected
        LeaveRequestApproval.objects.filter(
            leave_request=self.leave_request,
            status='Pending'
        ).exclude(id=self.id).update(  # Exclude current approval to avoid updating itself
            status='Rejected',
            comments='Auto-rejected due to highest layer override'
        )
        
        # Reject the leave request
        self.leave_request.status = 'Rejected'
        self.leave_request.save(update_fields=['status'])
        # employee = self.leave_request.employee
        # if os.environ.get('PROJECT_ENVIRONMENT') == 'development':
        #     link = 'http://localhost:3000/leave-management/employee-leave'
        # else:
        #     link = 'https://hrm.tclinformatix.com/leave-management/employee-leave'
        # notification = notification_service.create_notification(title=f"Leave Request Rejected",description="Your leave request has been rejected.",
        #                                                             link=link,company=employee.employee_company)
        # notification_service.send_to_user(notification,employee.employee_id)

    def _check_sequential_completion(self):
        """
        Check if all sequential layers are complete.
        Only approve the request if ALL layers (including highest) have approved.
        The highest layer gets override powers through _highest_layer_approve_override(), not here.
        """
        # Get ALL approvals for this request (including highest layer)
        all_approvals = LeaveRequestApproval.objects.filter(
            leave_request=self.leave_request
        )
        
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
        # employee = self.leave_request.employee
        # if os.environ.get('PROJECT_ENVIRONMENT') == 'development':
        #     link = 'http://localhost:3000/leave-management/employee-leave'
        # else:
        #     link = 'https://hrm.tclinformatix.com/leave-management/employee-leave'
        if any_rejected:
            # If any layer rejected, ensure request is rejected
            if self.leave_request.status != 'Rejected':
                self.leave_request.status = 'Rejected'
                self.leave_request.save(update_fields=['status'])
                # notification = notification_service.create_notification(title=f"Leave Request Rejected",description="Your leave request has been rejected.",
                #                                                     link=link,company=employee.employee_company)
                # notification_service.send_to_user(notification,employee.employee_id)

        elif all_approved and all_approvals.exists():
            # Only approve if ALL layers (including highest) have approved
            if self.leave_request.status != 'Approved':
                self.leave_request.status = 'Approved'
                self.leave_request.save()
                self._update_leave_balance_for_approval()
                # notification = notification_service.create_notification(title=f"Leave Request Approved",description="Your leave request has been approved.",
                #                                                     link=link,company=employee.employee_company)
                # notification_service.send_to_user(notification,employee.employee_id)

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
