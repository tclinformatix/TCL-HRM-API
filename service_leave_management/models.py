from django.db import models
from decimal import Decimal, ROUND_HALF_UP
from django.core.exceptions import ValidationError
from django.core.validators import MinValueValidator, MaxValueValidator
from business_company.models import Company, CompanyDepartment, Holiday,CompanyLocation
from employee.models import EmployeeBasicInformation,EmployeeReportingHierarchy
from django.db.models import Q
from datetime import timedelta
import logging
import os
from .utils.utils_service_leavel_management import ServiceLeaveManagementUtils
from django.db import transaction
from django.utils import timezone
from utils.storage_helpers import delete_field_file

logger = logging.getLogger(__name__)


class CompanyLeavePolicy(models.Model):
    company = models.ForeignKey(Company, on_delete=models.CASCADE)
    is_department_lead_first_signatory = models.BooleanField(default=True, null=False, blank=False)
    is_line_manager_first_signatory = models.BooleanField(default=False, null=False, blank=False)
    skip_line_manager_if_in_signatory = models.BooleanField(default=False)
    skip_department_lead_if_in_signatory = models.BooleanField(default=False)
    leave_type = models.CharField(max_length=255, null=False, blank=False)
    leave_days_per_year = models.IntegerField(default=0)
    max_carry_forward_percentage = models.PositiveSmallIntegerField(
        default=0,
        validators=[MinValueValidator(0), MaxValueValidator(100)],
        help_text="Percentage of the unused days (available less pending) carried into next year, "
                  "rounded to the nearest whole day. 0 = nothing carries. Earned leave is also "
                  "held to max_earned_leave_balance.",
    )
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

        if self.max_carry_forward_percentage is None:
            self.max_carry_forward_percentage = 0
        if not 0 <= self.max_carry_forward_percentage <= 100:
            raise ValidationError("Max carry forward percentage must be between 0 and 100")
        if self.is_special_leave:
            # Special leave is granted fresh every year and never carries over.
            self.max_carry_forward_percentage = 0

        super().clean()

    @property
    def carries_forward(self):
        """Whether any unused days of this policy can move into the next year."""
        return not self.is_special_leave and (self.max_carry_forward_percentage or 0) > 0

    def carry_forward_days(self, unused_days):
        """Days carried out of `unused_days`: the policy's percentage of them, rounded
        to the nearest whole day (half up: 50% of 7 -> 4), never below 0, and for
        earned leave never above the balance cap."""
        if not self.carries_forward or unused_days <= 0:
            return 0
        days = int(
            (Decimal(unused_days) * self.max_carry_forward_percentage / 100)
            .quantize(Decimal('1'), rounding=ROUND_HALF_UP)
        )
        if self.include_earned_leave and self.max_earned_leave_balance and self.max_earned_leave_balance > 0:
            days = min(days, self.max_earned_leave_balance)
        return days

    def save(self, *args, **kwargs):
        self.clean()
        super().save(*args, **kwargs)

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

    def _sibling_layers(self):
        """Layers of the same policy that share this layer's location scope."""
        return CompanyLeaveSignatoryLayer.objects.filter(
            company_leave_policy=self.company_leave_policy,
            signatory_location=self.signatory_location,
        )

    def is_highest_layer(self):
        max_layer = self._sibling_layers().aggregate(models.Max('signatory_layer'))['signatory_layer__max']
        return self.signatory_layer == max_layer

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
    charged_days_by_year = models.JSONField(
        null=True, blank=True, editable=False,
        help_text="Days charged to each balance year when the request was approved, e.g. {'2026': 3}. "
                  "Cancel/reject restores exactly these, whatever the holiday calendar says by then.",
    )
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
        breakdown = self.get_days_breakdown_for_year_interval()
        current_year = timezone.localdate().year
        for year, days_in_year in sorted(breakdown.items()):
            figures = self._balance_figures_for_year(year, create_missing)
            if year == current_year + 1:
                # Next year has not received this year's carry yet (that happens at
                # 23:59 on 31 December), so a December-to-January leave would find
                # nothing there -- earned leave starts next year at 0. Count what this
                # year is expected to carry, after this request's own days in it.
                expected = self._expected_carry_forward(
                    current_year, breakdown.get(current_year, 0), exclude_pk,
                )
                figures['expected_carry_forward'] = expected
                figures['current_leave_balance'] += expected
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

            if fits and days_in_year and year == current_year and (current_year + 1) not in breakdown:
                # Days taken now shrink what carries into next year. If next year has
                # already promised those days to approved or pending leave, taking them
                # here would leave next year short once the carry lands.
                shortfall = self._next_year_commitment_shortfall(current_year, days_in_year, exclude_pk)
                if shortfall:
                    fits, reason = False, 'next_year_commitment'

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

    def _expected_carry_forward(self, year, own_days_in_year, exclude_pk):
        """Change to `year + 1`'s balance once `year` carries over: the carry it will
        receive, less any already recorded on it (e.g. an early manual carry)."""
        if not self.leave_policy.carries_forward:
            return 0
        previous = EmployeeLeaveBalance.balance_or_default(self.employee, self.leave_policy, year)
        extra = 0 if self.charged_days_by_year else own_days_in_year
        expected = previous.carry_forward_amount(extra_pending=extra, exclude_pk=exclude_pk)
        next_year = EmployeeLeaveBalance.objects.filter(
            employee=self.employee, leave_policy=self.leave_policy, year=year + 1,
        ).first()
        already_carried = next_year.carry_forward_balance if next_year else 0
        return expected - already_carried

    def _next_year_commitment_shortfall(self, year, days_in_year, exclude_pk):
        """Days of next year's approved/pending leave this request would leave
        uncovered by shrinking `year`'s carry. 0 when it fits."""
        if not self.leave_policy.carries_forward or self.charged_days_by_year:
            return 0
        next_year = EmployeeLeaveBalance.objects.filter(
            employee=self.employee, leave_policy=self.leave_policy, year=year + 1,
        ).first()
        if next_year is None:
            return 0  # nothing booked in next year yet
        previous = EmployeeLeaveBalance.balance_or_default(self.employee, self.leave_policy, year)
        carry_without = previous.carry_forward_amount(exclude_pk=exclude_pk)
        carry_with = previous.carry_forward_amount(extra_pending=days_in_year, exclude_pk=exclude_pk)
        if carry_with >= carry_without:
            return 0  # leftover stays above the carry limit: next year gets the same
        own_balance = next_year.get_available_balance() - next_year.carry_forward_balance
        pending = LeaveRequest.get_pending_days(
            self.employee, self.leave_policy, year + 1, exclude_pk=exclude_pk,
        )
        deficit = pending - (own_balance + carry_with)
        return max(0, min(deficit, carry_without - carry_with))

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
                spans_years = len(year_rows) > 1
                for row in year_rows:
                    if not row['fits']:
                        raise ValidationError(self.balance_shortfall_message(row, spans_years))

    @staticmethod
    def balance_shortfall_message(row, spans_years):
        """Why an evaluate_year_balances() row does not fit. Shared by clean() and the
        request preview, so what the employee is shown is exactly what submit raises.

        The year is only named when the request spans more than one, so single-year
        messages read as they always have.
        """
        year_label = f" for {row['year']}" if spans_years else ""
        if row['reason'] == 'next_year_commitment':
            return (
                f"Insufficient leave balance{year_label}: {row['shortfall']} of these days are already "
                f"promised to leave booked in {row['year'] + 1}, which relies on them being carried "
                f"forward. Requested: {row['days_in_year']}"
            )
        if row['reason'] == 'balance':
            return (
                f"Insufficient leave balance{year_label}. "
                f"Available: {row['current_leave_balance']}, "
                f"Requested: {row['days_in_year']}"
            )
        return (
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

            if self.charged_days_by_year:
                # Approved: the days that were charged are fixed, a later change to the
                # holiday calendar must not move them.
                self.leave_days = sum(self.charged_days_by_year.values())
            else:
                self.leave_days = self._calculate_working_days(self.leave_policy.include_holidays)

            old_status = None
            # Detect status change from non-approved to approved
            if not is_new:
                old_request = LeaveRequest.objects.get(pk=self.pk)
                old_status = old_request.status

                # Deduct balance: non-approved → approved
                if old_status != 'Approved' and self.status == 'Approved':
                    self._update_leave_balance_with_action('Approved')
                
                # Restore balance: approved → cancelled OR approved -> Rejected
                elif old_status == 'Approved' and self.status in ('Cancelled', 'Rejected') and (
                        locked := ServiceLeaveManagementUtils.locked_attendance_dates(
                            self.employee, self.leave_start_date, self.leave_end_date)):
                    # Payroll has already used these days; reversing the leave would
                    # leave the payslip and the balance disagreeing.
                    raise ValidationError(
                        "This leave cannot be reversed: attendance is locked (payroll has run) for "
                        + ", ".join(locked) + ". Ask payroll to reopen the period first."
                    )

                elif old_status == 'Approved' and self.status == 'Cancelled':
                    self._update_leave_balance_with_action('Cancelled')
                
                elif old_status == 'Approved' and self.status == 'Rejected':
                    self._update_leave_balance_with_action('Rejected')
            
            elif self.status == 'Approved':
                # New request that's already approved
                self._update_leave_balance_with_action('Approved')

            # Callers cancel with save(update_fields=['status']); the fields the logic
            # above just changed must be written with it.
            if kwargs.get('update_fields') is not None:
                kwargs['update_fields'] = list({*kwargs['update_fields'], 'leave_days', 'charged_days_by_year'})

            # Save the object
            super().save(*args, **kwargs)
            if is_new:
                self._create_approval_records()
            if is_new or old_status != self.status:
                self._resync_closed_year_carry_forward()
        else:
            super().save(*args, **kwargs)
    
    def _resync_closed_year_carry_forward(self):
        """A decision on a request in a year that has already closed changes what that
        year should have carried: re-run its carry once this transaction commits."""
        current_year = timezone.localdate().year
        closed_years = [
            year for year in range(self.leave_start_date.year, self.leave_end_date.year + 1)
            if year < current_year
        ]
        if not closed_years or not self.leave_policy.carries_forward:
            return
        employee, leave_policy = self.employee, self.leave_policy

        def resync():
            for year in closed_years:
                try:
                    sync_carry_forward(employee, leave_policy, year)
                except Exception:
                    logger.exception(
                        "Could not re-sync the %s carry forward of %s's %s leave",
                        year, employee.employee_id, leave_policy.leave_type,
                    )

        transaction.on_commit(resync)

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
        breakdown = self.get_days_breakdown_for_year_interval()
        self.charged_days_by_year = {str(year): days for year, days in breakdown.items() if days}
        self.leave_days = sum(self.charged_days_by_year.values())
        for year, days in breakdown.items():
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
        """Give back exactly what approval charged. Requests approved before the
        snapshot existed fall back to the current calendar."""
        if self.charged_days_by_year:
            breakdown = {int(year): days for year, days in self.charged_days_by_year.items()}
        else:
            breakdown = self.get_days_breakdown_for_year_interval()
        for year, days in breakdown.items():
            if days == 0:
                continue
            try:
                balance = EmployeeLeaveBalance.objects.get(
                    employee=self.employee,
                    leave_policy=self.leave_policy,
                    year=year
                )
            except EmployeeLeaveBalance.DoesNotExist:
                logger.warning(
                    "No %s balance for %s in %s to restore %s days to",
                    self.leave_policy.leave_type, self.employee.employee_id, year, days,
                )
                continue
            if balance.total_used_days < days:
                # Never go below zero, but say so: the balance had already drifted.
                logger.warning(
                    "Restoring %s days to %s's %s %s balance, but only %s were recorded as used",
                    days, self.employee.employee_id, self.leave_policy.leave_type, year, balance.total_used_days,
                )
            balance.total_used_days = max(0, balance.total_used_days - days)
            balance.save()
        self.charged_days_by_year = None
        self._balance_updated = False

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
        
        # Filter out self and anyone who is no longer Active (a departed manager would block the request)
        line_managers = [
            manager for manager in line_managers
            if manager != self.employee and manager.employee_status == 'Active'
        ]
        
        return line_managers if line_managers else None
    
    def get_department_head(self):

        if not self.employee.employee_department:
            return None
        
        # Find employees in the same department with designations
        department_employees = EmployeeBasicInformation.objects.filter(
            employee_department=self.employee.employee_department,
            employee_status='Active',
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

    def rebuild_approval_records(self):
        """Throw away the current approval chain and build the one the request's
        (possibly changed) policy requires. Used when a Pending request moves to a
        different policy, whose layers the old rows do not belong to."""
        self.approvals.all().delete()
        self._create_approval_records()

    def owner_cancel_deadline(self):
        """Last moment the owner may cancel an Approved request: 23:59:59 the day
        before it starts, in the company's time zone."""
        import datetime as dt
        return timezone.make_aware(
            dt.datetime.combine(self.leave_start_date - dt.timedelta(days=1), dt.time(23, 59, 59))
        )

    def can_be_cancelled_by_owner(self):
        if self.status == 'Pending':
            return True
        if self.status == 'Approved':
            return timezone.now() <= self.owner_cancel_deadline()
        return False

    def layers_for_request(self):
        """The signatory layers that govern this request: the ones configured for the
        employee's working location, else the all-locations ones. Single source of
        truth for every approval-chain decision."""
        layers = CompanyLeaveSignatoryLayer.objects.filter(
            company_leave_policy=self.leave_policy,
            signatory_location=self.employee.employee_working_location,
        )
        if not layers.exists():
            layers = CompanyLeaveSignatoryLayer.objects.filter(
                company_leave_policy=self.leave_policy,
                signatory_location__isnull=True,
            )
        return layers.order_by('signatory_layer')

    def highest_layer_number(self):
        return self.layers_for_request().aggregate(models.Max('signatory_layer'))['signatory_layer__max']

    def is_highest_signatory(self, employee):
        """True when `employee` sits in the top layer of THIS request's chain."""
        top = self.highest_layer_number()
        if top is None:
            return False
        return self.layers_for_request().filter(signatory_layer=top, signatories=employee).exists()

    def finalize_if_complete(self):
        """Move a Pending request to its final status once the approval rows decide it.
        Called after any approval row (line manager, department head or layer) changes."""
        if self.status != 'Pending':
            return
        rows = LeaveRequestApproval.objects.filter(leave_request=self)
        if not rows.exists():
            return
        if rows.filter(status='Rejected').exists():
            self.status = 'Rejected'
            self.save(update_fields=['status'])
        elif not rows.filter(status='Pending').exists():
            self.status = 'Approved'
            self.save()

    def _create_approval_records(self):
    
        created_line_manager_ids = set()
        created_dept_head_ids = set()
        
        # Check if line managers/dept heads are in signatory layers
        layers = self.layers_for_request().prefetch_related('signatories')
        
        if not layers.exists():
            raise ValidationError(
                "No signatory layer is configured for this leave policy."
            )
        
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
        delete_field_file(self.document)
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
                raise ValidationError(
                    "It is not your turn to act on this leave request, or another approver already decided it."
                )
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
                self.leave_request.finalize_if_complete()
                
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
                self.leave_request.finalize_if_complete()
                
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
            
            all_layers = self.leave_request.layers_for_request()
            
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
        
        same_layer_signatories = self.leave_request.layers_for_request().filter(signatory_layer=current_layer_num)
        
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
        
        same_layer_signatories = self.leave_request.layers_for_request().filter(signatory_layer=current_layer_num)
        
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
                
                all_layers = self.leave_request.layers_for_request()
                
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
        
        all_layers = self.leave_request.layers_for_request()
        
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
            prev_layer_signatories = self.leave_request.layers_for_request().filter(signatory_layer=prev_layer_num)
            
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
        same_layer_signatories = self.leave_request.layers_for_request().filter(signatory_layer=current_layer_num)
        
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
        same_layer_signatories = self.leave_request.layers_for_request().filter(signatory_layer=current_layer_num)
        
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
        
        all_layers = self.leave_request.layers_for_request()
        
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
    earned_days = models.IntegerField(default=0, help_text="Earned leave: days earned from attendance so far this year, before the cap. The accrual credits only the increase over this.")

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
        if self.leave_policy.include_earned_leave:
            # The accrual task only adds newly earned days to an earned leave_balance,
            # so days charged or released (approval, cancellation, manual attendance,
            # regularization) must move it here. Without this a used day leaves the
            # balance untouched and the employee can exceed what they earned.
            if self.pk:
                previous_used = EmployeeLeaveBalance.objects.filter(pk=self.pk).values_list(
                    'total_used_days', flat=True
                ).first()
                if previous_used is not None:
                    self.leave_balance -= self.total_used_days - previous_used
        else:
            # Calculate leave balance properly including carry forward
            self.leave_balance = self.get_available_balance()
        super().save(*args, **kwargs)
    
    def carry_forward_amount(self, extra_pending=0, exclude_pk=None):
        """Days this year hands to the next.

        What is still available, less what pending requests have reserved in this
        year (20 entitled, 10 approved, 2 pending -> 8 unused), times the policy's
        carry-forward percentage (50% -> 4). A pending request that is later approved would have taken those days
        anyway; one that is rejected after year end re-syncs the carry
        (sync_carry_forward), so reserving them here never loses days for good.

        `extra_pending` reserves days not yet saved as a request (a request being
        validated); `exclude_pk` leaves one out of the pending total.
        """
        if not self.leave_policy.carries_forward:
            return 0
        pending = LeaveRequest.get_pending_days(
            self.employee, self.leave_policy, self.year, exclude_pk=exclude_pk,
        )
        leftover = self.get_available_balance() - pending - extra_pending
        return self.leave_policy.carry_forward_days(leftover)

    @classmethod
    def balance_or_default(cls, employee, leave_policy, year):
        """The saved row, or an unsaved one holding what an untouched year has:
        the full entitlement, nothing used, nothing carried."""
        balance = cls.objects.filter(employee=employee, leave_policy=leave_policy, year=year).first()
        if balance is None:
            balance = cls(
                employee=employee, leave_policy=leave_policy, year=year,
                total_used_days=0, carry_forward_balance=0,
                leave_balance=0 if leave_policy.include_earned_leave else (leave_policy.leave_days_per_year or 0),
            )
        return balance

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

        carry_forward = self.carry_forward_amount()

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


def sync_carry_forward(employee, leave_policy, year):
    """Bring `year`'s carry into `year + 1` up to date.

    The year-end run carries what was left on 31 December, but requests from that
    year can still be decided afterwards: a pending December leave rejected in
    January frees days, an approved one cancelled hands them back. Re-running the
    carry for the closed year keeps next year in step. Idempotent: only
    carry_forward_balance moves, and only by the difference.
    """
    from .tasks import BALANCE_FIELDS, balance_cap, carry_into, locked_balance

    with transaction.atomic():
        balance = EmployeeLeaveBalance.objects.select_for_update().filter(
            employee=employee, leave_policy=leave_policy, year=year,
        ).first()
        if balance is None:
            return None
        next_year = EmployeeLeaveBalance.objects.filter(
            employee=employee, leave_policy=leave_policy, year=year + 1,
        ).first()
        # Nothing carries and nothing was carried: no row to open or fix.
        if not leave_policy.carries_forward and not (next_year and next_year.carry_forward_balance):
            return next_year

        if leave_policy.include_earned_leave:
            next_year = locked_balance(employee, leave_policy, year + 1)
            carry_into(balance, next_year, balance_cap(leave_policy))
            next_year.save(update_fields=BALANCE_FIELDS)
            return next_year
        return balance.carry_forward_to_next_year()

class EncashmentRequest(models.Model):
    """
    An earned-leave encashment. The approval chain runs on the ERP signatory engine
    (task type ``leave_encashment``); see utils/utils_encashment/utils_signatory_handler.py.
    """

    STATUS_CHOICES = [
        ('Draft', 'Draft'),
        ('Pending', 'Pending'),
        ('Approved', 'Approved'),
        ('Rejected', 'Rejected'),
        ('Cancelled', 'Cancelled'),
    ]

    employee  = models.ForeignKey(EmployeeBasicInformation,on_delete=models.CASCADE)
    number_of_days_requested = models.IntegerField()
    status = models.CharField(max_length=50,default='Draft',choices=STATUS_CHOICES)
    total_amount_encashed = models.DecimalField(max_digits=15, decimal_places=2, default=0)
    employee_comments = models.TextField(null=True,blank=True)
    created_by_hr = models.BooleanField(default=False)

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    balance_year = models.IntegerField(
        null=True, blank=True, editable=False,
        help_text="The earned-leave balance year the days come out of: the year the request was raised, "
                  "even if it is approved after the new year starts.",
    )

    def save(self, *args, **kwargs):
        if self.balance_year is None:
            self.balance_year = timezone.localdate().year
        super().save(*args, **kwargs)

    class Meta:
        verbose_name = 'Encashment Requests'

    def __str__(self):
        return f"Encashment request by {self.employee.employee_full_name()}({self.employee.employee_id}) - Days requested: {self.number_of_days_requested}"

    def _get_line_managers(self, employee):
        line_manager_relations = EmployeeReportingHierarchy.objects.filter(
            employee=employee,
            is_active=True,
            manager__isnull=False
        ).select_related('manager').order_by('hierarchy_level')

        if not line_manager_relations.exists():
            return None

        line_managers = [relation.manager for relation in line_manager_relations]
        line_managers = [manager for manager in line_managers if (manager != employee and manager.employee_status == 'Active')]

        return line_managers if line_managers else None

    def _get_department_heads(self, employee):
        from django.db.models import Max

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
