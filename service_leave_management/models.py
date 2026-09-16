from django.db import models
from django.core.exceptions import ValidationError
from business_company.models import Company, CompanyDepartment, Holiday,CompanyLocation
from employee.models import EmployeeBasicInformation,EmployeeReportingHierarchy
from django.db.models import Q
from datetime import timedelta
import os
from .utils.utils_service_leavel_management import ServiceLeaveManagementUtils
from django.db import transaction


class CompanyLeavePolicy(models.Model):
    company = models.ForeignKey(Company, on_delete=models.CASCADE)
    is_department_lead_first_signatory = models.BooleanField(default=True, null=False, blank=False)
    is_line_manager_first_signatory = models.BooleanField(default=False, null=False, blank=False)
    skip_line_manager_if_in_signatory = models.BooleanField(default=False)
    skip_department_lead_if_in_signatory = models.BooleanField(default=False)
    leave_type = models.CharField(max_length=255, null=False, blank=False)
    leave_days_per_year = models.IntegerField(default=0)
    max_carry_forward_days = models.IntegerField(default=0, help_text="Maximum number of days that can be carried forward to the next year")
    is_paid = models.BooleanField(default=True, null=False, blank=False)
    terms_and_conditions = models.TextField(null=True, blank=True, help_text="Terms and conditions for the leave policy")
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    include_holidays = models.BooleanField(default=False, help_text="If true, weekends are counted as leave days")
    
    #earned leave
    include_earned_leave = models.BooleanField(default=False)
    employee_eligibilty = models.IntegerField(help_text="Number of months after Joining date, for leave to be effective",null=True,blank=True)
    encashment_requests_per_year = models.IntegerField(help_text="Number of requests employee can take in a year",default=2)
    number_of_days = models.IntegerField(null=True,blank=True)
    leave_earned_for_number_of_days = models.IntegerField(null=True,blank=True)
    encashment_policy = models.DecimalField(max_digits=15, decimal_places=2, default=10) 
    max_earned_leave_balance = models.IntegerField(null=True,blank=True,default=40)

    #special leave
    is_special_leave = models.BooleanField(default=False)

    allow_document_upload = models.BooleanField(default=False)
    allow_previous_date = models.BooleanField(default=False)

    #active/deactive
    is_active = models.BooleanField(default=True)

    def clean(self):
        if self.is_special_leave and self.include_earned_leave:
            raise ValidationError(f"Cannot set both earned leave and special leave together")
        if self.include_earned_leave and CompanyLeavePolicy.objects.filter(is_active=True,include_earned_leave=True,company=self.company).exclude(id=self.id).exists():
            raise ValidationError(f"Earned Leave Category Already exists")
        if self.is_special_leave and CompanyLeavePolicy.objects.filter(is_active=True,is_special_leave=True,company=self.company).exclude(id=self.id).exists():
            raise ValidationError(f"Special Leave Category Already Exists")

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
    signatories = models.ManyToManyField('employee.EmployeeBasicInformation', blank=True, 
                                         related_name='signatory_layers',
                                         help_text="Employees who are signatories for this layer")
    
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    def is_highest_layer(self):
        max_layer = CompanyLeaveSignatoryLayer.objects.filter(
            company_leave_policy=self.company_leave_policy,
            signatory_location=self.signatory_location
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
    created_by = models.ForeignKey(EmployeeBasicInformation, on_delete=models.DO_NOTHING, null=True, blank=True, related_name='employee_leave_request_created_by')

    def __str__(self):
        return f"{self.employee.employee_id} - {self.leave_policy.leave_type} - {self.status}"

    @classmethod
    def get_pending_days(cls, employee, leave_policy, year, exclude_pk=None):
        """Days already requested (and still Pending) for this employee/leave type in
        `year`, keyed on the leave's own start date rather than on today's date.

        A Pending request is treated as a hard reservation against the balance: every
        pending day in the year counts, regardless of whether it starts before or after
        the request being validated. Approved requests are excluded because they are
        already reflected in total_used_days/leave_balance.

        A request spanning a year boundary contributes only the days that fall in
        `year`, matching how its balance is actually deducted on approval.
        """
        queryset = cls.objects.select_related(
            'leave_policy', 'employee', 'employee__employee_company',
            'employee__employee_working_location',
        ).filter(
            employee=employee,
            leave_policy=leave_policy,
            status='Pending',
            leave_start_date__year__lte=year,
            leave_end_date__year__gte=year,
        )
        if exclude_pk is not None:
            queryset = queryset.exclude(pk=exclude_pk)

        total = 0
        for leave_request in queryset:
            if leave_request.leave_start_date.year == leave_request.leave_end_date.year:
                total += leave_request.leave_days
            else:
                total += leave_request.get_days_breakdown_for_year_interval().get(year, 0)
        return total

    def _get_balance_for_update(self, year):
        """Fetch the balance row for `year`, locking it when we are inside a
        transaction so two concurrent requests cannot both pass the balance check.
        `clean()` is also reachable from ModelForms/admin outside a transaction,
        where SELECT ... FOR UPDATE would raise, hence the guard."""
        queryset = EmployeeLeaveBalance.objects.filter(
            employee=self.employee,
            leave_policy=self.leave_policy,
            year=year,
        )
        if transaction.get_connection().in_atomic_block:
            queryset = queryset.select_for_update()
        return queryset.get()

    def _balance_figures_for_year(self, year, create_missing):
        """The year's balance row as reportable figures, without requiring one to exist.

        A year the employee has never touched has no row. clean() creates it because
        it is about to charge against it; a read-only caller must not, so the same
        defaults are synthesised in memory instead.
        """
        try:
            balance = self._get_balance_for_update(year)
        except EmployeeLeaveBalance.DoesNotExist:
            if create_missing:
                balance = EmployeeLeaveBalance.objects.create(
                    employee=self.employee,
                    leave_policy=self.leave_policy,
                    year=year,
                    total_used_days=0,
                    leave_balance=self.leave_policy.leave_days_per_year,
                )
            else:
                # Untouched year: full entitlement, nothing used, nothing carried.
                entitlement = self.leave_policy.leave_days_per_year or 0
                return {
                    'annual_leave_entitlement': entitlement,
                    'carry_forward_balance': 0,
                    'total_used_days': 0,
                    'current_leave_balance': entitlement,
                }

        return {
            'annual_leave_entitlement': self.leave_policy.leave_days_per_year or 0,
            'carry_forward_balance': balance.get_applied_carry_forward(),
            'total_used_days': balance.total_used_days,
            'current_leave_balance': balance.get_available_balance(),
        }

    def evaluate_year_balances(self, exclude_pk=None, create_missing=False):
        """Per balance-year: what this request charges, and whether that year covers it.

        Balances are held per year and a leave crossing a year boundary is deducted
        from each year separately on approval, so it is validated the same way: each
        year must independently cover the days this request takes in it plus the days
        already reserved by still-pending requests in that year. Pooling the years
        would let a December-to-January leave spend next year's entitlement on this
        year's days.

        Returns a row per year rather than raising, so the same arithmetic backs both
        clean() and the request preview the UI draws -- the two can never disagree
        about whether a request fits. Years the request touches but charges nothing to
        (a boundary day that lands on a holiday) are reported with days_in_year 0 and
        always fit.

        `exclude_pk` drops a request from the pending totals, so editing an existing
        request does not count its own days against itself.
        """
        rows = []
        for year, days_in_year in sorted(self.get_days_breakdown_for_year_interval().items()):
            figures = self._balance_figures_for_year(year, create_missing)
            available_balance = figures['current_leave_balance']
            pending_days = LeaveRequest.get_pending_days(
                self.employee, self.leave_policy, year, exclude_pk=exclude_pk,
            )
            usable = max(0, available_balance - pending_days)

            if days_in_year == 0:
                fits, shortfall, reason = True, 0, None
            elif days_in_year > available_balance:
                fits = False
                shortfall = days_in_year - available_balance
                reason = 'balance'
            elif days_in_year + pending_days > available_balance:
                fits = False
                shortfall = days_in_year + pending_days - available_balance
                reason = 'pending'
            else:
                fits, shortfall, reason = True, 0, None

            rows.append({
                'year': year,
                'days_in_year': days_in_year,
                **figures,
                'pending_leave_days': pending_days,
                'usable_leave_days': usable,
                'fits': fits,
                'shortfall': shortfall,
                'reason': reason,
            })
        return rows

    def _needs_balance_check(self):
        """Whether this save should be validated against the leave balance.

        Covers new requests, edits to a request that is not yet approved (including
        a Pending request whose dates or policy changed) and the transition into
        Approved. Skipped once a request is already Approved -- its days are already
        deducted -- and for Approved -> Cancelled/Rejected, which give days back.
        """
        if self.pk is None:
            return True
        old_status = LeaveRequest.objects.get(pk=self.pk).status
        return old_status != 'Approved' and self.status in ('Pending', 'Approved')

    def clean(self):
        # Validate end date is not before start date
        service_leave_management = ServiceLeaveManagementUtils()
        if self.leave_end_date < self.leave_start_date:
            raise ValidationError("Leave end date cannot be before start date.")
        service_leave_management.create_leave_balance(self.employee,self.leave_start_date.year,self.leave_policy)
        service_leave_management.create_leave_balance(self.employee,self.leave_end_date.year,self.leave_policy)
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
            status__in=['Pending', 'Approved'],
        ).exclude(pk=self.pk).filter(
            Q(leave_start_date__lte=self.leave_end_date) &
            Q(leave_end_date__gte=self.leave_start_date)
        )
        first_request = overlapping_requests.first()
        
        if overlapping_requests.exists():
            raise ValidationError(f"This leave request overlaps with an existing leave request with id: {first_request.pk}")
        
        # Check if employee has sufficient leave balance. evaluate_year_balances()
        # holds the per-year rule and is shared with the request preview the UI draws,
        # so what the employee is shown and what this check enforces cannot drift
        # apart. It is called with create_missing so the rows this request is about to
        # charge exist by the time save() deducts from them.
        if hasattr(self, 'employee') and hasattr(self, 'leave_policy'):
            year_rows = self.evaluate_year_balances(
                exclude_pk=self.pk, create_missing=True,
            )
            if self._needs_balance_check():
                # Only name the year when the request actually spans more than one,
                # so single-year messages read exactly as they did before.
                spans_years = len(year_rows) > 1
                for row in year_rows:
                    if row['fits']:
                        continue
                    year_label = f" for {row['year']}" if spans_years else ""
                    if row['reason'] == 'balance':
                        raise ValidationError(
                            f"Insufficient leave balance{year_label}. "
                            f"Available: {row['current_leave_balance']}, "
                            f"Requested: {row['days_in_year']}"
                        )
                    raise ValidationError(
                        f"Insufficient leave balance{year_label} considering other pending requests for this leave type. "
                        f"Available: {max(0,row['current_leave_balance']-row['pending_leave_days'])}, "
                        f"Already Pending: {row['pending_leave_days']}, "
                        f"Requested: {row['days_in_year']}"
                    )

    # In your LeaveRequest model's save method:
    @transaction.atomic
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
                
                # Restore balance: approved → cancelled OR approved -> Rejected
                elif old_status == 'Approved' and self.status == 'Cancelled':
                    self._update_leave_balance_with_action('Cancelled')
                
                elif old_status == 'Approved' and self.status == 'Rejected':
                    self._update_leave_balance_with_action('Rejected')
            
            elif self.status == 'Approved':
                # New request that's already approved
                self._update_leave_balance_with_action('Approved')

            # Save the object
            super().save(*args, **kwargs)
            if is_new:
                self._create_approval_records()
        else:
            super().save(*args, **kwargs)
    
    def _days_per_year(self, include_holidays):
        """Chargeable days in this request, split by the year each day falls in.

        Every year the request touches gets a key, including a fully-enclosed
        middle year in a multi-year leave. Values sum to _calculate_working_days,
        so each year's balance is charged exactly for the days taken in it.

        Resolving holidays costs a query per day, and clean()/save() need this
        several times per request, so the result is memoised on the instance and
        invalidated whenever the inputs it depends on change.
        """
        cache_key = (
            self.leave_start_date, self.leave_end_date,
            bool(include_holidays), self.employee_id,
        )
        cached = getattr(self, '_days_per_year_cache', None)
        if cached is not None and cached[0] == cache_key:
            return dict(cached[1])

        company = self.employee.employee_company if self.employee_id else None
        location = self.employee.employee_working_location if self.employee_id else None
        days_per_year = {
            year: 0
            for year in range(self.leave_start_date.year, self.leave_end_date.year + 1)
        }
        current_date = self.leave_start_date
        while current_date <= self.leave_end_date:
            # No company context means we cannot resolve holidays, so fall back to
            # charging every calendar day.
            if (company is None or include_holidays
                    or not Holiday.is_date_off(company, current_date, location)):
                days_per_year[current_date.year] += 1
            current_date += timedelta(days=1)

        self._days_per_year_cache = (cache_key, dict(days_per_year))
        return days_per_year

    def get_days_breakdown_for_year_interval(self):
        """Breakdown of the days this leave charges, keyed by balance year."""
        return self._days_per_year(self.leave_policy.include_holidays)

    def _update_leave_balance(self):
        """Update the employee's leave balance when a leave is approved"""
        # Skip if balance update is disabled for this instance
        if hasattr(self, '_balance_updated') and self._balance_updated:
            return
            
        # Charge every year the leave touches for exactly the days taken in it. For a
        # single-year leave this is one year holding all of leave_days.
        for year, days in self.get_days_breakdown_for_year_interval().items():
            if days == 0:
                continue
            try:
                balance = EmployeeLeaveBalance.objects.get(
                    employee=self.employee,
                    leave_policy=self.leave_policy,
                    year=year
                )
                balance.total_used_days += days
                balance.save()
            except EmployeeLeaveBalance.DoesNotExist:
                # Create a new balance record if one doesn't exist
                EmployeeLeaveBalance.objects.create(
                    employee=self.employee,
                    leave_policy=self.leave_policy,
                    year=year,
                    total_used_days=days,
                    leave_balance=self.leave_policy.leave_days_per_year - days
                )

        # Mark as updated for this instance
        self._balance_updated = True

    def _restore_leave_balance(self):

        for year, days in self.get_days_breakdown_for_year_interval().items():
            if days == 0:
                continue
            try:
                balance = EmployeeLeaveBalance.objects.get(
                    employee=self.employee,
                    leave_policy=self.leave_policy,
                    year=year
                )
                # Only restore if the balance would not go negative
                if balance.total_used_days >= days:
                    balance.total_used_days -= days
                    balance.save()
            except EmployeeLeaveBalance.DoesNotExist:
                print(f"Warning: No leave balance record found for {self.employee.employee_id} - {self.leave_policy.leave_type}")

    def _update_leave_balance_with_action(self, action='Approved'):
        environment = os.environ.get('PROJECT_ENVIRONMENT')
        if action == 'Approved':
            update_or_create_attendance = ServiceLeaveManagementUtils.update_attendance_record_on_approval(action,self.leave_policy,self.employee,self.leave_start_date,
                                                                                                               self.leave_end_date)
            if 'error' in update_or_create_attendance:
                raise ValidationError(f"{update_or_create_attendance['error']}")
            self._update_leave_balance()
            if environment == 'production':
                ServiceLeaveManagementUtils.employee_leave_email(self)
        elif action in ['Cancelled','Rejected']:
            update_or_create_attendance = ServiceLeaveManagementUtils.update_attendance_record_on_approval(action,self.leave_policy,self.employee,self.leave_start_date,
                                                                                                               self.leave_end_date)
            if 'error' in update_or_create_attendance:
                raise ValidationError(f"{update_or_create_attendance['error']}")
            self._restore_leave_balance()
            if environment == 'production':
                ServiceLeaveManagementUtils.employee_leave_email(self)

    def get_line_managers(self):
        if not self.employee:
            return None
        
        line_manager_relations = EmployeeReportingHierarchy.objects.filter(
            employee=self.employee,
            is_active=True,
            manager__isnull=False
        ).select_related('manager').order_by('hierarchy_level')
        
        if not line_manager_relations.exists():
            return None
        
        line_managers = [relation.manager for relation in line_manager_relations]
        
        # Filter out self
        line_managers = [manager for manager in line_managers if manager != self.employee]
        
        return line_managers if line_managers else None
    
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
        
        if self.employee in department_heads:
            return None
        
        return department_heads

    def _create_approval_records(self):
    
        created_line_manager_ids = set()
        created_dept_head_ids = set()
        
        # Check if line managers/dept heads are in signatory layers
        employee_location = self.employee.employee_working_location
        layers = CompanyLeaveSignatoryLayer.objects.filter(
            company_leave_policy=self.leave_policy,
            signatory_location=employee_location
        ).prefetch_related('signatories')
        
        if not layers.exists():
            raise ValidationError(
                "No signatory layer is configured for this leave policy."
            )
            # layers = CompanyLeaveSignatoryLayer.objects.filter(
            #     company_leave_policy=self.leave_policy,
            #     signatory_location__isnull=True
            # ).prefetch_related('signatories')
        
        # Every signatory in the workflow must be an Active employee. If any of
        # them is not, abort before creating a single approval record so the
        # whole leave request creation rolls back.
        for layer in layers:
            for signatory in layer.signatories.all():
                if signatory.employee_status != 'Active':
                    raise ValidationError(
                        f"Employee {signatory.employee_full_name()} ({signatory.employee_id}) "
                        f"is not active, please contact Administrator for modification."
                    )

        signatory_employee_ids = set()
        for layer in layers:
            signatory_employee_ids.update(layer.signatories.values_list('pk', flat=True))
        
        # 1. Create line manager approvals if enabled
        if self.leave_policy.is_line_manager_first_signatory:
            line_managers = self.get_line_managers()
            if line_managers and not self.created_by_hr:
                for line_manager in line_managers:
                    # Skip if include flag is True and manager is in signatory layer
                    if self.leave_policy.skip_line_manager_if_in_signatory and line_manager.pk in signatory_employee_ids:
                        continue
                        
                    LeaveRequestApproval.objects.create(
                        leave_request=self,
                        line_manager=line_manager,
                        status='Pending'
                    )
                    created_line_manager_ids.add(line_manager.pk)
        
        # 2. Create department head approvals if enabled
        if self.leave_policy.is_department_lead_first_signatory:
            department_heads = self.get_department_head()
            if department_heads and self.employee not in department_heads and not self.created_by_hr:
                for department_head in department_heads:
                    # Skip if include flag is True and dept head is in signatory layer
                    if self.leave_policy.skip_department_lead_if_in_signatory and department_head.pk in signatory_employee_ids:
                        continue
                        
                    LeaveRequestApproval.objects.create(
                        leave_request=self,
                        department_lead=department_head,
                        status='Pending'
                    )
                    created_dept_head_ids.add(department_head.pk)
        
        # 3. Create signatory layer approvals
        requester_is_signatory = False
        layer_number = None
        for layer in layers:
            if self.employee in layer.signatories.all():
                requester_is_signatory = True
                layer_number = layer.signatory_layer
                break
        
        if requester_is_signatory:
            for layer in layers:
                if layer.signatory_layer > layer_number:
                    for signatory in layer.signatories.all():
                        LeaveRequestApproval.objects.create(
                            leave_request=self,
                            signatory_layer=layer,
                            signatory_employee=signatory,
                            status='Pending'
                        )
        else:
            for layer in layers:
                for signatory in layer.signatories.all():
                    LeaveRequestApproval.objects.create(
                        leave_request=self,
                        signatory_layer=layer,
                        signatory_employee=signatory,
                        status='Pending'
                    )
        
        # Auto-approve if no approvals were created
        if not LeaveRequestApproval.objects.filter(leave_request=self).exists():
            raise ValidationError(
                "No signatory approval workflow is configured for this leave request. Employee has no upper management."
            )

    def _calculate_working_days(self,include_holidays):
        """Calculate working days excluding company holidays and non-working days"""
        return sum(self._days_per_year(include_holidays).values())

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
        
        # Check line manager approvals first
        if self.leave_policy.is_line_manager_first_signatory:
            pending_line_manager_approvals = self.approvals.filter(
                line_manager__isnull=False,
                status='Pending'
            )
            if pending_line_manager_approvals.exists():
                return {
                    'layer': -200,
                    'type': 'Line Manager',
                    'approvers': [approval.line_manager for approval in pending_line_manager_approvals]
                }
        
        # Check department head approvals
        if self.leave_policy.is_department_lead_first_signatory:
            pending_dept_approvals = self.approvals.filter(
                department_lead__isnull=False,
                status='Pending'
            )
            if pending_dept_approvals.exists():
                return {
                    'layer': -100,
                    'type': 'Department Head',
                    'approvers': [approval.department_lead for approval in pending_dept_approvals]
                }
        
        # Check signatory layers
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
                signatory_layer=layer,
                status='Pending'
            )
            if pending_approvals.exists():
                return {
                    'type': f"Signatory Layer {layer.signatory_layer}",
                    'layer': layer.signatory_layer,
                    'approvers': [approval.signatory_employee for approval in pending_approvals]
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
        ('Bypassed', 'Bypassed')
    ]
    
    leave_request = models.ForeignKey(LeaveRequest, on_delete=models.CASCADE, related_name='approvals')
    signatory_layer = models.ForeignKey(CompanyLeaveSignatoryLayer, on_delete=models.CASCADE, null=True, blank=True, related_name='approvals')
    signatory_employee = models.ForeignKey('employee.EmployeeBasicInformation', on_delete=models.SET_NULL, null=True, blank=True, related_name='leave_approvals')
    department_lead = models.ForeignKey(EmployeeBasicInformation, on_delete=models.SET_NULL, null=True, blank=True)
    line_manager = models.ForeignKey(EmployeeBasicInformation, on_delete=models.SET_NULL, null=True, blank=True, related_name='line_manager_approvals')
    status = models.CharField(max_length=50, default='Pending', choices=APPROVAL_STATUS_CHOICES)
    comments = models.TextField(null=True, blank=True)
    
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    action_taker = models.BooleanField(default=False)
    
    def __str__(self):
        if self.line_manager:
            return f"{self.leave_request.employee.employee_id} - {self.leave_request.leave_policy.leave_type} - Line Manager - {self.status}"
        elif self.department_lead:
            return f"{self.leave_request.employee.employee_id} - {self.leave_request.leave_policy.leave_type} - Department Head - {self.status}"
        elif self.signatory_layer:
            return f"{self.leave_request.employee.employee_id} - {self.leave_request.leave_policy.leave_type} - Layer {self.signatory_layer.signatory_layer} - {self.status}"
        else:
            return f"{self.leave_request.employee.employee_id} - {self.leave_request.leave_policy.leave_type} - Unknown Approver - {self.status}"
    
    def save(self, *args, **kwargs):
        is_new = self.pk is None
        old_status = None
        
        if not is_new:
            old_approval = LeaveRequestApproval.objects.get(pk=self.pk)
            old_status = old_approval.status
        
        if not is_new and old_status == 'Pending' and self.status in ['Approved', 'Rejected']:
            if not self._can_user_act_now():
                return
            self.action_taker = True
        
        super().save(*args, **kwargs)
        
        # Handle line manager approvals
        if self.line_manager:
            if (is_new or old_status != 'Approved') and self.status == 'Approved':
                other_line_manager_approvals = LeaveRequestApproval.objects.filter(
                    leave_request=self.leave_request,
                    line_manager__isnull=False,
                    status='Pending'
                ).exclude(id=self.id)
                
                other_line_manager_approvals.update(
                    status='Approved',
                    action_taker=False,
                    comments='Auto-approved due to line manager approval by another line manager'
                )
                
            elif (is_new or old_status != 'Rejected') and self.status == 'Rejected':
                other_line_manager_approvals = LeaveRequestApproval.objects.filter(
                    leave_request=self.leave_request,
                    line_manager__isnull=False
                ).exclude(id=self.id)
                
                other_line_manager_approvals.update(
                    status='Rejected',
                    action_taker=False,
                    comments='Auto-rejected due to line manager rejection by another line manager'
                )
                
                self.leave_request.status = 'Rejected'
                self.leave_request.save(update_fields=['status'])
        
        # Handle department head approvals (existing logic)
        if self.department_lead:
            if (is_new or old_status != 'Approved') and self.status == 'Approved':
                other_dept_approvals = LeaveRequestApproval.objects.filter(
                    leave_request=self.leave_request,
                    department_lead__isnull=False,
                    status='Pending'
                ).exclude(id=self.id)
                
                other_dept_approvals.update(
                    status='Approved',
                    action_taker=False,
                    comments='Auto-approved due to department head approval by another department head'
                )
                
            elif (is_new or old_status != 'Rejected') and self.status == 'Rejected':
                other_dept_approvals = LeaveRequestApproval.objects.filter(
                    leave_request=self.leave_request,
                    department_lead__isnull=False
                ).exclude(id=self.id)
                
                other_dept_approvals.update(
                    status='Rejected',
                    action_taker=False,
                    comments='Auto-rejected due to department head rejection by another department head'
                )
                
                self.leave_request.status = 'Rejected'
                self.leave_request.save(update_fields=['status'])
        
        # Handle signatory layer approvals (existing logic)
        if self.signatory_layer:
            current_layer_num = self.signatory_layer.signatory_layer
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
            is_highest_layer = (current_layer_num == highest_layer_num)
            
            if (is_new or old_status != 'Approved') and self.status == 'Approved':
                if is_highest_layer:
                    self._highest_layer_approve_override()
                else:
                    self._handle_layer_approval()
            
            if (is_new or old_status != 'Rejected') and self.status == 'Rejected':
                if is_highest_layer:
                    self._highest_layer_reject_override()
                else:
                    self._handle_layer_rejection()

    def _handle_layer_approval(self):

        current_layer_num = self.signatory_layer.signatory_layer
        employee_location = self.leave_request.employee.employee_working_location
        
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
        
        same_layer_approvals = LeaveRequestApproval.objects.filter(
            leave_request=self.leave_request,
            signatory_layer__in=same_layer_signatories,
            status='Pending'
        ).exclude(id=self.id)
        
        same_layer_approvals.update(
            status='Approved',
            action_taker=False,
            comments='Auto-approved due to layer approval'
        )
        
        self._check_sequential_completion()

    def _handle_layer_rejection(self):

        current_layer_num = self.signatory_layer.signatory_layer
        employee_location = self.leave_request.employee.employee_working_location
        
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
        
        same_layer_approvals = LeaveRequestApproval.objects.filter(
            leave_request=self.leave_request,
            signatory_layer__in=same_layer_signatories
        ).exclude(id=self.id)
        
        same_layer_approvals.update(
            status='Rejected',
            action_taker=False, 
            comments='Auto-rejected due to layer rejection'
        )
        
        self.leave_request.status = 'Rejected'
        self.leave_request.save(update_fields=['status'])

    def _can_user_act_now(self):
        """Check if this user can approve/reject at this time"""
        
        if LeaveRequestApproval.objects.filter(leave_request=self.leave_request, status='Rejected').exists():
            if self.signatory_layer:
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
                if not (self.signatory_layer and self.signatory_layer.signatory_layer == highest_layer_num):
                    return False
                
        if self.department_lead:
            # Check if line manager is also required
            if self.leave_request.leave_policy.is_line_manager_first_signatory:
                line_manager_approvals = LeaveRequestApproval.objects.filter(
                    leave_request=self.leave_request,
                    line_manager__isnull=False
                )
                
                # If line manager approvals exist, they must be approved first
                if line_manager_approvals.exists():
                    line_manager_approved = line_manager_approvals.filter(status='Approved').exists()
                    line_manager_rejected = line_manager_approvals.filter(status='Rejected').exists()
                    
                    if line_manager_rejected:
                        return False
                    elif not line_manager_approved:
                        return False  # Wait for line manager
            
            # Check if another dept head already decided
            existing_dept_decision = LeaveRequestApproval.objects.filter(
                leave_request=self.leave_request,
                department_lead__isnull=False,
                status__in=['Approved', 'Rejected']
            ).exclude(id=self.id if self.id else 0).exists()
            return not existing_dept_decision
        
        # Line manager approval check
        if self.line_manager:
            existing_line_manager_decision = LeaveRequestApproval.objects.filter(
                leave_request=self.leave_request,
                line_manager__isnull=False,
                status__in=['Approved', 'Rejected']
            ).exclude(id=self.id if self.id else 0).exists()
            return not existing_line_manager_decision
        
        if not self.signatory_layer:
            return False
        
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
        
        if self.signatory_layer.signatory_layer == highest_layer_num:
            return True
        
        # Check line manager approval if enabled
        if self.leave_request.leave_policy.is_line_manager_first_signatory:
            line_manager_approvals = LeaveRequestApproval.objects.filter(
                leave_request=self.leave_request,
                line_manager__isnull=False
            )
            
            if line_manager_approvals.exists():
                line_manager_approved = line_manager_approvals.filter(status='Approved').exists()
                line_manager_rejected = line_manager_approvals.filter(status='Rejected').exists()
                
                if line_manager_rejected:
                    return False
                elif not line_manager_approved:
                    return False
        
        # Check department head approval if enabled
        if self.leave_request.leave_policy.is_department_lead_first_signatory:
            dept_head_approvals = LeaveRequestApproval.objects.filter(
                leave_request=self.leave_request,
                department_lead__isnull=False
            )
            
            if dept_head_approvals.exists():
                dept_head_approved = dept_head_approvals.filter(status='Approved').exists()
                dept_head_rejected = dept_head_approvals.filter(status='Rejected').exists()
                
                if dept_head_rejected:
                    return False
                elif not dept_head_approved:
                    return False
        
        return self._is_users_turn()

    def _is_users_turn(self):
        employee_location = self.leave_request.employee.employee_working_location
        current_layer_num = self.signatory_layer.signatory_layer

        # Get only layer numbers that have actual approval records
        layers_with_approvals = LeaveRequestApproval.objects.filter(
            leave_request=self.leave_request,
            signatory_layer__isnull=False
        ).values_list('signatory_layer__signatory_layer', flat=True).distinct().order_by('signatory_layer__signatory_layer')
        
        # Get previous layers that have approvals
        previous_layer_nums = [num for num in layers_with_approvals if num < current_layer_num]
        
        # If no previous layers have approvals, this is the first layer - can act
        if not previous_layer_nums:
            return True
        
        for prev_layer_num in previous_layer_nums:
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
            
            prev_layer_approved = LeaveRequestApproval.objects.filter(
                leave_request=self.leave_request,
                signatory_layer__in=prev_layer_signatories,
                status='Approved'
            ).exists()
            
            if not prev_layer_approved:
                return False
        
        return True

    def _highest_layer_approve_override(self):
        """Highest layer approved - override all lower layers and approve request"""
        current_layer_num = self.signatory_layer.signatory_layer
        employee_location = self.leave_request.employee.employee_working_location
        
        # Find all signatories in the same highest layer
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
        
        # Auto-approve all other pending approvals in the same highest layer
        LeaveRequestApproval.objects.filter(
            leave_request=self.leave_request,
            signatory_layer__in=same_layer_signatories,
            status='Pending'
        ).exclude(id=self.id).update(
            status='Approved',
            action_taker=False,
            comments='Auto-approved due to highest layer approval by another signatory'
        )
        
        # Now approve the leave request
        if self.leave_request.status != 'Approved':
            self.leave_request.status = 'Approved'
            self.leave_request.save()

    def _highest_layer_reject_override(self):
        """Highest layer rejected - override all and reject request"""
        current_layer_num = self.signatory_layer.signatory_layer
        employee_location = self.leave_request.employee.employee_working_location
        
        # Find all signatories in the same highest layer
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
        
        # Auto-reject all other approvals in the same highest layer
        LeaveRequestApproval.objects.filter(
            leave_request=self.leave_request,
            signatory_layer__in=same_layer_signatories
        ).exclude(id=self.id).update(
            status='Rejected',
            action_taker=False,
            comments='Auto-rejected due to highest layer rejection by another signatory'
        )
        
        # Reject the leave request
        if self.leave_request.status != 'Rejected':
            self.leave_request.status = 'Rejected'
            self.leave_request.save(update_fields=['status'])

    def _check_sequential_completion(self):
        all_approvals = LeaveRequestApproval.objects.filter(
            leave_request=self.leave_request
        )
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
        highest_layer_approval = all_approvals.filter(
            signatory_layer__signatory_layer=highest_layer_num
        ).first()
    
        if highest_layer_approval and highest_layer_approval.status == 'Approved':
            if self.leave_request.status != 'Approved':
                self.leave_request.status = 'Approved'
                self.leave_request.save()
            return 
                
        elif highest_layer_approval and highest_layer_approval.status == 'Rejected':
            if self.leave_request.status != 'Rejected':
                self.leave_request.status = 'Rejected'
                self.leave_request.save(update_fields=['status'])
            return  
        
        all_approved = all(
            approval.status == 'Approved' 
            for approval in all_approvals
        )
        
        any_rejected = any(
            approval.status == 'Rejected'
            for approval in all_approvals
        )

        if any_rejected:
            if self.leave_request.status != 'Rejected':
                self.leave_request.status = 'Rejected'
                self.leave_request.save(update_fields=['status'])

        elif all_approved and all_approvals.exists():
            if self.leave_request.status != 'Approved':
                self.leave_request.status = 'Approved'
                self.leave_request.save()

    class Meta:
        verbose_name = "Leave Approval"
        verbose_name_plural = "Leave Approvals"
        ordering = ['leave_request', 'signatory_layer']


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
    
    def get_applied_carry_forward(self):
        """Carried-over days that actually count toward get_available_balance().

        Special leave is granted fresh every year and never applies a carry-over,
        so reporting the stored column for it would not reconcile with the balance.
        Kept beside get_available_balance() so the two stay in step.
        """
        if self.leave_policy.is_special_leave:
            return 0
        return self.carry_forward_balance

    def save(self, *args, **kwargs):
        # Calculate leave balance properly including carry forward
        self.leave_balance = self.get_available_balance()
        super().save(*args, **kwargs)
    
    def carry_forward_to_next_year(self):
        """Carry this year's unused days into next year's balance.

        Only carry_forward_balance is written. total_used_days on the next year's
        row records leaves already approved in that year -- employees routinely book
        January leave in December -- so resetting it would hand those days back and
        make a second run destructive. Writing the amount whether or not the row was
        just created also means the carry-forward actually lands: previously a
        freshly created row kept the 0 it was created with, which is the usual case
        when carry-forward is run at year end.
        """
        if self.leave_policy.include_earned_leave:
            return None  # will be handled by celery task

        if self.leave_policy.is_special_leave:
            # Special leave is granted fresh each year and never carries over.
            carry_forward = 0
        else:
            unused_days = self.leave_policy.leave_days_per_year - self.total_used_days
            carry_forward = max(
                0, min(unused_days, self.leave_policy.max_carry_forward_days)
            )

        next_year_balance, created = EmployeeLeaveBalance.objects.get_or_create(
            employee=self.employee,
            leave_policy=self.leave_policy,
            year=self.year + 1,
            defaults={
                'total_used_days': 0,
                'carry_forward_balance': carry_forward,
            }
        )
        if not created and next_year_balance.carry_forward_balance != carry_forward:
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
    total_amount_encashed = models.DecimalField(max_digits=15, decimal_places=2, default=0)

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
        
        # Check which layer the requester belongs to
        requester_layers = EncashmentSignatoryLayer.get_employee_signatory_layers(
            self.employee, 
            company
        )

        if requester_layers.exists():
            requester_layer_number = requester_layers.first().signatory_layer
            if EncashmentSignatoryLayer.is_employee_in_highest_layer(self.employee, company):
                # Auto-approve if requester is in highest layer
                return {'success': 'All layer created'}
            
            # Start from the next layer after requester's layer
            starting_layer_number = requester_layer_number + 1
        else:
            # Requester is not a signatory, start from layer 1
            starting_layer_number = 1
        
        existing_layers = self.approval_layers.order_by('-signatory__signatory_layer')
        
        if not existing_layers.exists():
            # No approval layers exist, create all layers at once
            all_signatory_layers = EncashmentSignatoryLayer.objects.filter(
                company=company,
                signatory_layer__gte=starting_layer_number
            ).order_by('signatory_layer')
            
            if not all_signatory_layers.exists():
                return {'error': 'No signatory layer created'}
            
            # Create all approval layers
            approval_layers_to_create = []
            for signatory_layer in all_signatory_layers:
                approval_layers_to_create.append(
                    EncashmentSignatoryApprovalLayer(
                        encashment_request=self,
                        signatory=signatory_layer,
                        status='Pending'
                    )
                )
            
            EncashmentSignatoryApprovalLayer.objects.bulk_create(approval_layers_to_create)
            
            # Return the first pending layer
            return self.approval_layers.filter(status='Pending').order_by('signatory__signatory_layer').first()
        
        # Get the highest layer that exists for this request
        highest_approval_layer = existing_layers.first()
        
        # If the highest layer is not approved, return it (it's the current layer)
        if highest_approval_layer.status != 'Approved':
            return highest_approval_layer
        
        # The highest layer is approved, check if there are more layers
        next_layer_number = highest_approval_layer.signatory.signatory_layer + 1
        next_signatory_layer = EncashmentSignatoryLayer.objects.filter(
            company=company,
            signatory_layer=next_layer_number
        ).first()
        
        if not next_signatory_layer:
            # No more layers to approve, all approvals complete
            return {'success': 'All layer created'}
        
        # Return the next pending layer (should already exist from initial creation)
        return self.approval_layers.filter(
            status='Pending',
            signatory__signatory_layer=next_layer_number
        ).first()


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
        if employee in current_approval_layer_people and employee != encashment_request.employee:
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
