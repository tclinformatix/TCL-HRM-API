from django.conf import settings
from django.db import models
from django.core.validators import FileExtensionValidator, MinValueValidator, MaxValueValidator
from django.core.exceptions import ValidationError
from django.utils import timezone
from decimal import Decimal,ROUND_HALF_UP
from business_company.models import Company
from employee.models import EmployeeBasicInformation
from .utils.utils_workhours import get_working_hours_per_month
from datetime import datetime
from business_company.models import CompanyLocation, CompanyDepartment
from django.db.models import Q
from django.db import transaction
from .utils.utils_payroll import attendance_rules
# Create your models here.

#: Derived on every payroll record save (see ``calculate_earned_amounts``), so a save
#: restricted by ``update_fields`` must still write them.
EARNED_AMOUNT_FIELDS = frozenset({'earned_base_salary', 'earned_gross'})

class PayrollSettings(models.Model):
    """Company-specific payroll settings and configurations"""
    PAYROLL_FREQUENCY_CHOICES = [
        ('WEEKLY', 'Weekly'),
        ('BI_WEEKLY', 'Bi-Weekly'),
        ('SEMI_MONTHLY', 'Semi-Monthly'),
        ('MONTHLY', 'Monthly'),
        ('QUARTERLY', 'Quarterly'),
        ('ANNUALLY', 'Annually'),
    ]
    
    CURRENCY_CHOICES = [
        ('USD', 'US Dollar'),
        ('EUR', 'Euro'),
        ('GBP', 'British Pound'),
        ('BDT', 'Bangladeshi Taka'),
        ('INR', 'Indian Rupee'),
        ('AED', 'UAE Dirham'),
        ('SAR', 'Saudi Riyal'),
        ('CAD', 'Canadian Dollar'),
        ('AUD', 'Australian Dollar'),
        ('JPY', 'Japanese Yen'),
        ('CNY', 'Chinese Yuan'),
        ('OTHER', 'Other'),
    ]

    EXEMPTION_CHOICES = [
        ('FIXED','fixed'),
        ('PERCENTAGE','percentage')
    ]
    
    company = models.OneToOneField(Company, on_delete=models.CASCADE, related_name='payroll_settings')
    payroll_frequency = models.CharField(max_length=20, choices=PAYROLL_FREQUENCY_CHOICES, default='MONTHLY')
    currency = models.CharField(max_length=10, choices=CURRENCY_CHOICES, default='USD')
    
    # Pay period settings
    pay_period_start_day = models.IntegerField(default=1, validators=[MinValueValidator(1), MaxValueValidator(31)], 
                                             help_text="Day of month when pay period starts")
    pay_period_end_day = models.IntegerField(default=31, validators=[MinValueValidator(1), MaxValueValidator(31)], 
                                           help_text="Day of month when pay period ends")
    
    # Payment settings
    default_payment_date = models.IntegerField(default=1, validators=[MinValueValidator(1), MaxValueValidator(31)], 
                                             help_text="Default day of month for salary payment")
    
    # Overtime settings
    overtime_calculation_enabled = models.BooleanField(default=True)
    standard_working_hours_per_day = models.DecimalField(max_digits=4, decimal_places=2, default=8.00)
    overtime_multiplier = models.DecimalField(max_digits=4, decimal_places=2, default=1.50, 
                                            help_text="Overtime rate multiplier (e.g., 1.5 for time and a half)")
    
    # Tax settings
    tax_calculation_enabled = models.BooleanField(default=True)
    auto_calculate_tax = models.BooleanField(default=True)
    round_tax = models.BooleanField(default=False)
    auto_calculate_statutory_deductions = models.BooleanField(default=True)

    fiscal_start = models.DateField(default=f"2024-06-01")
    fiscal_end = models.DateField(default=f"2025-07-30")
    exemption_type  = models.CharField(max_length=20, choices=EXEMPTION_CHOICES, default='FIXED')
    exemption_amount = models.BigIntegerField(default=450000)
    company_tax_percentage = models.DecimalField(max_digits=5, decimal_places=2, default=100)
    rebate_percentage = models.DecimalField(max_digits=5, decimal_places=2, default=3)
    
    # Other settings
    allow_negative_pay = models.BooleanField(default=False)
    round_to_nearest_cent = models.BooleanField(default=True)

    allow_late_penalty = models.BooleanField(default=False)
    late_days_amount = models.DecimalField(max_digits=10, decimal_places=2, default=1,validators=[MinValueValidator(1)])
    late_days_threshold = models.IntegerField(default=3, validators=[MinValueValidator(1)])
    late_penalty_percentage = models.DecimalField(max_digits=5, decimal_places=2, default=80.00,validators=[MinValueValidator(0), MaxValueValidator(100)])

    #salary calculation
    use_fixed_30_days = models.BooleanField(default=True)
    
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    def clean(self):
        
        if self.exemption_type == "PERCENTAGE":
            if not (0 < self.exemption_amount < 100):
                raise ValidationError("Exemption rate must be within 0-100 percentage")
        if self.company_tax_percentage <= 0:
            raise ValidationError("Company tax percentage must be greater than 0") 
        
        if self.allow_late_penalty: 
            if self.late_days_threshold < 1:
                raise ValidationError("Late days threshold must be at least 1")
            if not (0 <= self.late_penalty_percentage <= 100):
                raise ValidationError("Late penalty percentage must be between 0 and 100")

    def save(self, *args, **kwargs):
        """Override save to call clean validation"""
        self.clean()
        super().save(*args, **kwargs)
    
    
    class Meta:
        verbose_name = "Payroll Settings"
        verbose_name_plural = "Payroll Settings"
    
    def __str__(self):
        return f"{self.company.name} - Payroll Settings"


class AttendancePayrollRule(models.Model):
    """
    What one day of a given attendance status is worth in money.

    Attendance status is a *fact* — the sync and the regularization flow decide it,
    and ``attendance.models.AttendanceStatus`` is its single source of truth. What
    that fact costs the employee is a *policy*, and policy differs per company, per
    site, and over time. Before this model the policy was hardcoded in
    ``service_payroll.utils.utils_workhours``: absence deducted a full day, lateness
    read four columns off ``PayrollSettings``, and every other status — half day
    included — was structurally free, because ``days_present`` is computed as a
    remainder and anything without an explicit deduction falls into it.

    One row answers "for this company (optionally narrowed to a location or a
    department), from this date, a day of <status> is worth this much".

    Two modes, which between them cover every rule the business has asked for:

    ``PER_OCCURRENCE``
        The employee *keeps* ``pay_percentage`` of the daily rate for each such day::

            deduction = daily_rate x (100 - pay_percentage)/100 x count

        Half day at 50 keeps half a day's pay. Absence at 0 keeps nothing, which is
        exactly the old hardcoded behaviour. A status at 100 costs nothing, which is
        how every status the old code ignored is seeded.

    ``THRESHOLD``
        Penalise once per ``occurrence_threshold`` days::

            units     = count // occurrence_threshold
            deduction = daily_rate x penalty_days x penalty_percentage/100 x units

        This is precisely the old late rule (threshold / amount / percentage), and
        precisely "for every two half days, deduct X%".

    **Effective dating is load-bearing, not bookkeeping.** Rules are resolved against
    ``pay_period.start_date``, never against today, so recalculating a historical run
    reproduces the numbers it was originally calculated with. Editing a rule cannot
    silently rewrite a closed period.
    """

    # The statuses, the modes and the arithmetic that reads them all live in
    # `utils.utils_payroll.attendance_rules`, which is the module the calculation
    # imports. Re-declaring them here would be a second source of truth for the same
    # strings, which is the exact problem AttendanceStatus was created to end.
    STATUS_ON_LEAVE_UNPAID = attendance_rules.STATUS_ON_LEAVE_UNPAID
    STATUS_UNRECORDED = attendance_rules.STATUS_UNRECORDED
    RULE_STATUS_CHOICES = attendance_rules.RULE_STATUS_CHOICES
    MODE_PER_OCCURRENCE = attendance_rules.MODE_PER_OCCURRENCE
    MODE_THRESHOLD = attendance_rules.MODE_THRESHOLD
    MODE_CHOICES = attendance_rules.MODE_CHOICES

    company = models.ForeignKey(
        Company, on_delete=models.CASCADE, related_name='attendance_payroll_rules')
    # A rule with neither of these set is the company default. Setting one, or both,
    # narrows it — see `resolve_rules` for the precedence, which is the only place
    # allowed to decide which of several matching rules wins.
    location = models.ForeignKey(
        CompanyLocation, on_delete=models.CASCADE, related_name='attendance_payroll_rules',
        null=True, blank=True,
        help_text="Leave empty to apply to every location in the company.")
    department = models.ForeignKey(
        CompanyDepartment, on_delete=models.CASCADE, related_name='attendance_payroll_rules',
        null=True, blank=True,
        help_text="Leave empty to apply to every department in the company.")

    status = models.CharField(max_length=50, choices=RULE_STATUS_CHOICES)
    mode = models.CharField(max_length=20, choices=MODE_CHOICES, default=MODE_PER_OCCURRENCE)

    # PER_OCCURRENCE
    pay_percentage = models.DecimalField(
        max_digits=5, decimal_places=2, default=100,
        validators=[MinValueValidator(0), MaxValueValidator(100)],
        help_text="Percentage of the daily wage the employee still earns on such a day. "
                  "100 means the day costs nothing; 0 means the whole day is deducted.")

    # THRESHOLD
    occurrence_threshold = models.IntegerField(
        default=1, validators=[MinValueValidator(1)],
        help_text="Penalise once for every this many days of the status.")
    penalty_days = models.DecimalField(
        max_digits=10, decimal_places=2, default=1, validators=[MinValueValidator(0)],
        help_text="How many days of wage one penalty is worth.")
    penalty_percentage = models.DecimalField(
        max_digits=5, decimal_places=2, default=100,
        validators=[MinValueValidator(0), MaxValueValidator(100)],
        help_text="Percentage of those penalty days actually deducted.")

    effective_from = models.DateField(
        help_text="First pay period start date this rule applies to.")
    effective_to = models.DateField(
        null=True, blank=True,
        help_text="Last pay period start date this rule applies to. Empty means open-ended.")
    is_active = models.BooleanField(default=True)

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "Attendance Payroll Rule"
        verbose_name_plural = "Attendance Payroll Rules"
        ordering = ['company', 'status', '-effective_from']
        constraints = [
            # Four partial constraints rather than one over all five columns: Postgres
            # treats NULLs as distinct, so a plain UniqueConstraint would happily allow
            # two company-level rules for the same status and date — which is exactly
            # the ambiguity `resolve_rules` must never have to break.
            models.UniqueConstraint(
                fields=['company', 'status', 'effective_from'],
                condition=Q(location__isnull=True, department__isnull=True),
                name='uniq_attendance_rule_company_scope',
            ),
            models.UniqueConstraint(
                fields=['company', 'location', 'status', 'effective_from'],
                condition=Q(location__isnull=False, department__isnull=True),
                name='uniq_attendance_rule_location_scope',
            ),
            models.UniqueConstraint(
                fields=['company', 'department', 'status', 'effective_from'],
                condition=Q(location__isnull=True, department__isnull=False),
                name='uniq_attendance_rule_department_scope',
            ),
            models.UniqueConstraint(
                fields=['company', 'location', 'department', 'status', 'effective_from'],
                condition=Q(location__isnull=False, department__isnull=False),
                name='uniq_attendance_rule_both_scope',
            ),
        ]
        indexes = [
            # Resolution filters on exactly this, per employee scope, per run.
            models.Index(fields=['company', 'status', 'effective_from'],
                         name='att_rule_lookup_idx'),
        ]

    def __str__(self):
        scope = self.company.name
        if self.location_id:
            scope = f"{scope} / {self.location.name}"
        if self.department_id:
            scope = f"{scope} / {self.department.name}"
        return f"{scope} - {self.get_status_display()} from {self.effective_from}"

    def clean(self):
        super().clean()

        if self.effective_to and self.effective_from and self.effective_to < self.effective_from:
            raise ValidationError("Effective to date cannot be before the effective from date.")

        if self.mode == self.MODE_PER_OCCURRENCE:
            if not (0 <= self.pay_percentage <= 100):
                raise ValidationError("Pay percentage must be between 0 and 100.")
        elif self.mode == self.MODE_THRESHOLD:
            if self.occurrence_threshold is None or self.occurrence_threshold < 1:
                raise ValidationError("Occurrence threshold must be at least 1.")
            if self.penalty_days is None or self.penalty_days < 0:
                raise ValidationError("Penalty days cannot be negative.")
            if not (0 <= self.penalty_percentage <= 100):
                raise ValidationError("Penalty percentage must be between 0 and 100.")

        # A rule scoped to somebody else's location or department would resolve for
        # nobody, and would read as configured while doing nothing.
        if self.location_id and self.location.company_id != self.company_id:
            raise ValidationError("The selected location does not belong to this company.")
        if self.department_id and self.department.company_id != self.company_id:
            raise ValidationError("The selected department does not belong to this company.")

    def save(self, *args, **kwargs):
        self.clean()
        return super().save(*args, **kwargs)

    @property
    def deducts_anything(self):
        """False for a rule that can never cost the employee money.

        A status seeded at 100% pay exists so the settings page can show it and a
        company can change it; it must not emit a zero line item in the meantime.
        """
        if self.mode == self.MODE_PER_OCCURRENCE:
            return self.pay_percentage < 100
        return self.penalty_days > 0 and self.penalty_percentage > 0


class PayPeriod(models.Model):
    """Defines pay periods for payroll processing"""
    STATUS_CHOICES = [
        ('OPEN', 'Open'),
        ('PROCESSING', 'Processing'),
        ('CLOSED', 'Closed'),
        ('FINALIZED', 'Finalized'),
    ]
    
    company = models.ForeignKey(Company, on_delete=models.CASCADE, related_name='pay_periods')
    period_name = models.CharField(max_length=100, help_text="e.g., 'January 2025', 'Week 1 - 2025'")
    start_date = models.DateField()
    end_date = models.DateField()
    payment_date = models.DateField()
    
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default='OPEN')
    
    # Payroll processing dates
    payroll_processed_date = models.DateTimeField(null=True, blank=True)
    payroll_finalized_date = models.DateTimeField(null=True, blank=True)
    
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    
    class Meta:
        verbose_name = "Pay Period"
        verbose_name_plural = "Pay Periods"
        unique_together = ('company', 'period_name')
        ordering = ['-start_date']
    
    def clean(self):
        if self.end_date < self.start_date:
            raise ValidationError("End date cannot be before start date.")
        if self.payment_date < self.end_date:
            raise ValidationError("Payment date should be after or on the end date.")
    
    def __str__(self):
        return f"{self.company.name} - {self.period_name}"

class SalaryGrade(models.Model):
    """Salary grades/bands for organizing compensation levels"""
    company = models.ForeignKey(Company, on_delete=models.CASCADE, related_name='salary_grades')
    grade_name = models.CharField(max_length=50, help_text="e.g., 'Grade A', 'Band 1', 'Senior Level'")
    grade_code = models.CharField(max_length=20, help_text="Short code for the grade")
    
    min_salary = models.DecimalField(max_digits=15, decimal_places=2, validators=[MinValueValidator(0)])
    max_salary = models.DecimalField(max_digits=15, decimal_places=2, validators=[MinValueValidator(0)])
    
    description = models.TextField(blank=True)
    is_active = models.BooleanField(default=True)
    
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    
    class Meta:
        verbose_name = "Salary Grade"
        verbose_name_plural = "Salary Grades"
        unique_together = ('company', 'grade_code')
        ordering = ['min_salary']
    
    def clean(self):
        if self.max_salary < self.min_salary:
            raise ValidationError("Maximum salary cannot be less than minimum salary.")
    
    def __str__(self):
        return f"{self.company.name} - {self.grade_name}"


class PayrollGroup(models.Model):
    """A named set of employees ("Operators", "Drivers") to narrow payroll screens by.

    A working aid for the people running payroll, nothing more: the run's records sheet and
    the disbursement To Pay / Paid tabs can be filtered to one or more groups. Groups never
    reach a calculation, a voucher or a report - those keep following location, department
    and the run itself.
    """
    company = models.ForeignKey(Company, on_delete=models.CASCADE, related_name='payroll_groups')
    name = models.CharField(max_length=100)
    description = models.TextField(blank=True, default='')
    is_active = models.BooleanField(default=True)

    created_by = models.ForeignKey(
        EmployeeBasicInformation, on_delete=models.SET_NULL, null=True, blank=True,
        related_name='+')
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = 'Payroll Group'
        verbose_name_plural = 'Payroll Groups'
        ordering = ['name']
        constraints = [
            models.UniqueConstraint(fields=['company', 'name'], name='uniq_payroll_group_name'),
        ]

    def __str__(self):
        return f"{self.company.name} - {self.name}"


class PayrollGroupMember(models.Model):
    """An employee's one payroll group. One-to-one: an employee is in at most one group."""
    group = models.ForeignKey(PayrollGroup, on_delete=models.CASCADE, related_name='members')
    employee = models.OneToOneField(
        EmployeeBasicInformation, on_delete=models.CASCADE, related_name='payroll_group_membership')
    added_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = 'Payroll Group Member'
        verbose_name_plural = 'Payroll Group Members'

    def __str__(self):
        return f"{self.group.name}: {self.employee_id}"


class AllowanceType(models.Model):
    """Types of allowances that can be given to employees"""
    CALCULATION_TYPE_CHOICES = [
        ('FIXED', 'Fixed Amount'),
        ('PERCENTAGE', 'Percentage of Base Salary')
    ]
    
    company = models.ForeignKey(Company, on_delete=models.CASCADE, related_name='allowance_types')
    allowance_name = models.CharField(max_length=100, help_text="e.g., 'Housing Allowance', 'Transport Allowance'")
    allowance_code = models.CharField(max_length=20, help_text="Short code for the allowance")
    
    calculation_type = models.CharField(max_length=20, choices=CALCULATION_TYPE_CHOICES, default='FIXED')
    default_amount = models.DecimalField(max_digits=15, decimal_places=2, default=0, validators=[MinValueValidator(0)])
    
    is_taxable = models.BooleanField(default=True, help_text="Whether this allowance is subject to tax")
    is_mandatory = models.BooleanField(default=False, help_text="Whether this allowance is mandatory for all employees")
    is_active = models.BooleanField(default=True)
    
    description = models.TextField(blank=True)
    
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    
    class Meta:
        verbose_name = "Allowance Type"
        verbose_name_plural = "Allowance Types"
        unique_together = ('company', 'allowance_code')
        ordering = ['allowance_name']

    def clean(self):
        """Validate that exactly one of base_salary or hourly_rate is provided"""
        super().clean()
        if self.calculation_type == "PERCENTAGE" and not (0 < self.default_amount < 100 ):
            raise ValidationError("allowance amount should be in between 0-100 %")
        
        
    def save(self, *args, **kwargs):
        """Override save to call clean validation"""
        self.clean()
        super().save(*args, **kwargs)
    
    def __str__(self):
        return f"{self.company.name} - {self.allowance_name}"

class DeductionType(models.Model):
    """Types of deductions that can be applied to employees"""
    CALCULATION_TYPE_CHOICES = [
        ('FIXED', 'Fixed Amount'),
        ('PERCENTAGE', 'Percentage of Gross Salary')
    ]
    
    DEDUCTION_CATEGORY_CHOICES = [
        ('TAX', 'Tax'),
        ('STATUTORY', 'Statutory Deduction'),
        ('INSURANCE', 'Insurance'),
        ('LOAN', 'Loan Repayment'),
        ('ADVANCE', 'Salary Advance'),
        ('VOLUNTARY', 'Voluntary Deduction'),
        ('OTHER', 'Other'),
    ]
    
    company = models.ForeignKey(Company, on_delete=models.CASCADE, related_name='deduction_types')
    deduction_name = models.CharField(max_length=100, help_text="e.g., 'Income Tax', 'Provident Fund'")
    deduction_code = models.CharField(max_length=20, help_text="Short code for the deduction")
    
    category = models.CharField(max_length=20, choices=DEDUCTION_CATEGORY_CHOICES, default='OTHER')
    calculation_type = models.CharField(max_length=20, choices=CALCULATION_TYPE_CHOICES, default='FIXED')
    
    default_amount = models.DecimalField(max_digits=15, decimal_places=2, default=0, validators=[MinValueValidator(0)])
    max_deduction_amount = models.DecimalField(max_digits=15, decimal_places=2, null=True, blank=True, 
                                             help_text="Maximum amount that can be deducted")
    
    is_mandatory = models.BooleanField(default=False, help_text="Whether this deduction is mandatory for all employees")
    is_active = models.BooleanField(default=True)
    
    description = models.TextField(blank=True)
    
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    
    class Meta:
        verbose_name = "Deduction Type"
        verbose_name_plural = "Deduction Types"
        unique_together = ('company', 'deduction_code')
        ordering = ['deduction_name']

    def clean(self):
        """Validate that exactly one of base_salary or hourly_rate is provided"""
        super().clean()
        if self.calculation_type == "PERCENTAGE" and not (0 < self.default_amount < 100 ):
            raise ValidationError("deduction amount should be in between 0-100 %")
        
        
    def save(self, *args, **kwargs):
        """Override save to call clean validation"""
        self.clean()
        super().save(*args, **kwargs)
    
    def __str__(self):
        return f"{self.company.name} - {self.deduction_name}"

class SalaryStructure(models.Model):
    """Template for salary structures that can be assigned to employees"""
    company = models.ForeignKey(Company, on_delete=models.CASCADE, related_name='salary_structures')
    structure_name = models.CharField(max_length=100, help_text="e.g., 'Standard Structure', 'Executive Structure'")
    
    salary_grade = models.ForeignKey(SalaryGrade, on_delete=models.SET_NULL, null=True, blank=True)
    base_salary = models.DecimalField(max_digits=15, decimal_places=2, validators=[MinValueValidator(0)],null=True,blank=True)
    hourly_rate = models.DecimalField(max_digits=10, decimal_places=2,null=True,blank=True)
    
    allowances = models.ManyToManyField(AllowanceType, blank=True)
    deductions = models.ManyToManyField(DeductionType, blank=True)
    
    is_active = models.BooleanField(default=True)
    description = models.TextField(blank=True)
    
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    
    class Meta:
        verbose_name = "Salary Structure"
        verbose_name_plural = "Salary Structures"
        ordering = ['structure_name']
        constraints = [
            models.CheckConstraint(
                check=(
                    models.Q(base_salary__isnull=False, hourly_rate__isnull=True) |
                    models.Q(base_salary__isnull=True, hourly_rate__isnull=False)
                ),
                name='salary_structure_either_base_or_hourly'
            )
        ]
    
    def clean(self):
        """Validate that exactly one of base_salary or hourly_rate is provided"""
        super().clean()
        
        if not self.base_salary and not self.hourly_rate:
            raise ValidationError({
                '__all__': 'Either base salary or hourly rate must be provided.'
            })
        
        if self.base_salary and self.hourly_rate:
            raise ValidationError({
                '__all__': 'Cannot provide both base salary and hourly rate. Choose one.'
            })
        
        if self.salary_grade and self.base_salary:
            if not (self.salary_grade.min_salary <= self.base_salary <= self.salary_grade.max_salary):
                raise ValidationError({
                    f'Base Salary must be with in {self.salary_grade.min_salary} and {self.salary_grade.max_salary}, according to salary grade.'
            })
        elif self.salary_grade and self.hourly_rate:
            total_salary = Decimal(get_working_hours_per_month(self.company) * self.hourly_rate)
            if not (self.salary_grade.min_salary <= total_salary <= self.salary_grade.max_salary):
                raise ValidationError({
                    f'Base Salary must be with in {self.salary_grade.min_salary} and {self.salary_grade.max_salary}, according to salary grade. Lower the hour rate'
            })
        
    def save(self, *args, **kwargs):
        """Override save to call clean validation"""
        self.clean()
        super().save(*args, **kwargs)

    @property
    def salary_type(self):
        """Return the type of salary structure"""
        if self.base_salary:
            return 'BASE_SALARY'
        elif self.hourly_rate:
            return 'HOURLY_RATE'
        return 'NOT_SET'
    
    @property
    def salary_amount(self):
        """Return the salary amount regardless of type"""
        return self.base_salary or Decimal(self.hourly_rate * get_working_hours_per_month(self.company))
    
    def __str__(self):
        return f"{self.company.name} - {self.structure_name}"

def get_salary_structure_document_path(instance, filename):
    return f'employee_documents/{instance.employee_id}/salary/{filename}'

class EmployeeSalaryStructure(models.Model):
    """Assigns salary structure to an employee with effective dates"""
    employee = models.ForeignKey(EmployeeBasicInformation, on_delete=models.CASCADE, related_name='salary_assignments')
    salary_structure = models.ForeignKey(SalaryStructure, on_delete=models.CASCADE)
    
    effective_from = models.DateField()
    effective_to = models.DateField(null=True, blank=True, help_text="Leave blank if currently active")
    
    # Override base salary if salary structure uses base salary
    custom_base_salary = models.DecimalField(max_digits=15, decimal_places=2, null=True, blank=True, validators=[MinValueValidator(0)])
    
    # Override hourly rate if salary structure uses hourly rate
    custom_hourly_rate = models.DecimalField(max_digits=10, decimal_places=2, null=True, blank=True, validators=[MinValueValidator(0)])
    
    is_active = models.BooleanField(default=True)
    remarks = models.TextField(blank=True)
    # Optional; uploaded with the Add Employee form.
    salary_document = models.FileField(upload_to=get_salary_structure_document_path, null=True, blank=True, max_length=255)
    
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    
    class Meta:
        verbose_name = "Employee Salary Structure"
        verbose_name_plural = "Employee Salary Structures"
        ordering = ['-effective_from']
    
    def clean(self):
        """Validate the employee salary structure assignment"""
        super().clean()
        
        # Check effective dates
        if self.effective_to and self.effective_to < self.effective_from:
            raise ValidationError("Effective to date cannot be before effective from date.")
        
        # Validate that both custom values > 0 are not provided
        if (self.custom_base_salary and self.custom_base_salary > 0 and 
            self.custom_hourly_rate and self.custom_hourly_rate > 0):
            raise ValidationError("Cannot provide both custom base salary and custom hourly rate. Choose one.")
        
        if EmployeeSalaryStructure.objects.filter(employee = self.employee).exclude(id=self.pk).exists():
            raise ValidationError("Employee is already assigned with a salary structure")
    
    def save(self, *args, **kwargs):
        """Override save to call clean validation"""
        self.clean()
        super().save(*args, **kwargs)
    
    @property  
    def salary_amount(self):
        """Returns the effective salary amount"""
        if self.custom_base_salary and self.custom_base_salary > 0:
            return Decimal(self.custom_base_salary)
        elif self.custom_hourly_rate and self.custom_hourly_rate > 0:
            working_hours_per_month = get_working_hours_per_month(self.employee.employee_company)
            return Decimal(self.custom_hourly_rate * working_hours_per_month)
        elif self.salary_structure:
            # Written as `Decimal(base_salary) or Decimal(hourly_rate * hours)`, which reads
            # like a fallback but is not one: Python evaluates the left operand before `or`
            # can short-circuit, so an hourly-only structure — where base_salary is NULL —
            # raised `conversion from NoneType to Decimal`. That made every hourly employee
            # impossible to pay, and impossible to save (the sync provider reads this
            # property from a post_save signal).
            if self.salary_structure.base_salary:
                return Decimal(self.salary_structure.base_salary)
            if self.salary_structure.hourly_rate:
                working_hours_per_month = get_working_hours_per_month(
                    self.employee.employee_company
                )
                return Decimal(self.salary_structure.hourly_rate) * working_hours_per_month
            return None
        else:
            return None
    
    def __str__(self):
        return f"{self.employee.employee_id} - {self.salary_structure.structure_name}"
    
    @property
    def salary_type(self):
        if self.custom_base_salary or self.custom_hourly_rate:
            if self.custom_base_salary:
                return "BASE_SALARY",Decimal(self.custom_base_salary)
            else:
                return  "HOURLY_RATE",Decimal(self.custom_hourly_rate)
        else:
            if self.salary_structure.base_salary:
                return "BASE_SALARY",Decimal(self.salary_structure.base_salary)
            else:
                return "HOURLY_RATE",Decimal(self.salary_structure.hourly_rate)
        

class EmployeeAllowance(models.Model):
    """Individual allowances assigned to employees"""
    employee = models.ForeignKey(EmployeeBasicInformation, on_delete=models.CASCADE, related_name='allowances')
    allowance_type = models.ForeignKey(AllowanceType, on_delete=models.CASCADE)

    #override default allowance amount
    amount = models.DecimalField(max_digits=15, decimal_places=2, default=0, validators=[MinValueValidator(0)],null=True,blank=True)
        
    effective_from = models.DateField()
    effective_to = models.DateField(null=True, blank=True)
    
    is_active = models.BooleanField(default=True)
    remarks = models.TextField(blank=True)
    
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    
    class Meta:
        verbose_name = "Employee Allowance"
        verbose_name_plural = "Employee Allowances"
        ordering = ['-effective_from']
    
    def clean(self):
        if self.effective_to and self.effective_to < self.effective_from:
            raise ValidationError("Effective to date cannot be before effective from date.")
        
    def get_amount(self):
        if self.amount and self.amount>0:
            return self.amount
        else:
            if self.allowance_type:
                return self.allowance_type.default_amount
    
    def __str__(self):
        return f"{self.employee.employee_id} - {self.allowance_type.allowance_name}"

class EmployeeDeduction(models.Model):
    """Individual deductions assigned to employees"""
    employee = models.ForeignKey(EmployeeBasicInformation, on_delete=models.CASCADE, related_name='deductions')
    deduction_type = models.ForeignKey(DeductionType, on_delete=models.CASCADE)
        
    effective_from = models.DateField()
    effective_to = models.DateField(null=True, blank=True)

    # Override default deduction amount 
    amount = models.DecimalField(max_digits=15, decimal_places=2, default=0, validators=[MinValueValidator(0)],null=True,blank=True)
    max_deduction_amount = models.DecimalField(max_digits=15, decimal_places=2, null=True, blank=True,help_text="Override maximum deduction amount")
    
    is_active = models.BooleanField(default=True)
    remarks = models.TextField(blank=True)
    
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    
    class Meta:
        verbose_name = "Employee Deduction"
        verbose_name_plural = "Employee Deductions"
        ordering = ['-effective_from']
    
    def clean(self):
        if self.effective_to and self.effective_to < self.effective_from:
            raise ValidationError("Effective to date cannot be before effective from date.")
            
        # Get effective amounts for validation
        effective_amount = self.get_amount()
        effective_max_amount = self.get_max_deduction_amount()
        
        if effective_max_amount and effective_amount > effective_max_amount:
            raise ValidationError("Deduction amount cannot exceed maximum deduction amount.")
    
    def get_amount(self):
        """Returns the effective deduction amount (override or default)"""
        if self.amount and self.amount > 0:
            return self.amount
        return self.deduction_type.default_amount
    
    def get_max_deduction_amount(self):
        """Returns the effective max deduction amount (override or default)"""
        if self.max_deduction_amount and self.max_deduction_amount > 0:
            return self.max_deduction_amount
        return self.deduction_type.max_deduction_amount
    
    def __str__(self):
        return f"{self.employee.employee_id} - {self.deduction_type.deduction_name}"


class TaxBracket(models.Model):
    """Tax brackets for progressive tax calculation"""
    company = models.ForeignKey(Company, on_delete=models.CASCADE, related_name='tax_brackets')
    bracket_name = models.CharField(max_length=100, help_text="e.g., 'Standard Tax Bracket 2025'")
    gender = models.CharField(max_length=50, choices=[('male', 'Male'), ('female', 'Female'), ('other', 'Other'),('prefer_not_to_say', 'Prefer Not to Say')], default = 'male')
    min_amount = models.DecimalField(max_digits=15, decimal_places=2, validators=[MinValueValidator(0)])
    max_amount = models.DecimalField(max_digits=15, decimal_places=2, null=True, blank=True, 
                                   help_text="Leave blank for highest bracket")
    
    tax_rate = models.DecimalField(max_digits=5, decimal_places=2, validators=[MinValueValidator(0), MaxValueValidator(100)], 
                                 help_text="Tax rate as percentage")
    
    effective_from = models.DateField()
    effective_to = models.DateField(null=True, blank=True)
    
    is_active = models.BooleanField(default=True)
    
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    
    class Meta:
        verbose_name = "Tax Bracket"
        verbose_name_plural = "Tax Brackets"
        ordering = ['min_amount']
    
    def clean(self):
        if self.max_amount and self.max_amount < self.min_amount:
            raise ValidationError("Maximum amount cannot be less than minimum amount.")
        if self.effective_to and self.effective_to < self.effective_from:
            raise ValidationError("Effective to date cannot be before effective from date.")
    
    def __str__(self):
        return f"{self.company.name} - {self.bracket_name}"

class EmployeeTax(models.Model):

    company = models.ForeignKey(Company, on_delete=models.CASCADE, related_name='employee_tax_brackets')
    employee = models.ForeignKey(EmployeeBasicInformation, on_delete=models.CASCADE, related_name='employee_tax_brackets')
    amount = models.DecimalField(max_digits=15, decimal_places=2, validators=[MinValueValidator(0)],help_text="Fixed tax amount for this employee")

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "Employee Tax Bracket"
        verbose_name_plural = "Employee Tax Brackets"

    def __str__(self):
        return f"{self.company.name} - {self.employee.employee_id} - {self.amount}"

def generate_overtime_type_code(overtime_name):
    """Generate the base overtime type code prefix from the overtime name"""
    return ''.join(filter(str.isalnum, overtime_name))[:3].upper() or 'OT'

class OvertimeType(models.Model):
    """Types of overtime work"""
    CALCULATION_TYPE_CHOICES = [
        ('HOURLY', 'Hourly Rate'),
        ('DAILY', 'Daily Rate'),
        ('MULTIPLIER', 'Salary Multiplier'),
    ]
    
    company = models.ForeignKey(Company, on_delete=models.CASCADE, related_name='overtime_types')
    overtime_name = models.CharField(max_length=100, help_text="e.g., 'Regular Overtime', 'Holiday Overtime'")
    # Scoped by `unique_together = ('company', 'overtime_code')` below, like every other
    # code field on this module (grade_code, allowance_code, deduction_code, bonus_code,
    # loan_code). It also carried a global `unique=True`, which contradicted that: the
    # generator below only checks for collisions *within* a company, so the moment a
    # second company created an overtime type with a name the first one already used —
    # "Regular Overtime" being the obvious one — the insert died on the global constraint
    # with an unhandled IntegrityError.
    overtime_code = models.CharField(max_length=20, blank=True)

    calculation_type = models.CharField(max_length=20, choices=CALCULATION_TYPE_CHOICES, default='HOURLY')
    rate_multiplier = models.DecimalField(max_digits=4, decimal_places=2, default=1.50,  # type: ignore
                                        help_text="Multiplier for overtime rate")
    
    is_active = models.BooleanField(default=True)
    is_taxable = models.BooleanField(default=True)
    description = models.TextField(blank=True)

    created_by = models.ForeignKey(EmployeeBasicInformation,blank=True,null=True,on_delete=models.DO_NOTHING,related_name='created_by')
    created_at = models.DateTimeField(auto_now_add=True)
    updated_by = models.ForeignKey(EmployeeBasicInformation,blank=True,null=True,on_delete=models.DO_NOTHING,related_name='updated_by')
    updated_at = models.DateTimeField(auto_now=True)
    
    class Meta:
        verbose_name = "Overtime Type"
        verbose_name_plural = "Overtime Types"
        unique_together = ('company', 'overtime_code')
        ordering = ['overtime_name']

    def _generate_unique_overtime_code(self, max_attempts=1000):
        """
        Generate a unique (per company) overtime code based on the overtime name.
        If the base code is taken, appends a zero-padded sequence suffix
        (e.g. 'REG', then 'REG-001', 'REG-002', ...).

        Args:
            max_attempts (int): Maximum number of suffixed codes to try

        Returns:
            str: Unique overtime code

        Raises:
            ValidationError: If unable to generate unique code after max attempts
        """
        if not self.company_id:
            raise ValidationError("Company must be set before generating overtime code")
        if not self.overtime_name:
            raise ValidationError("Overtime name must be set before generating overtime code")

        base_code = generate_overtime_type_code(self.overtime_name)

        def is_taken(code):
            existing_query = OvertimeType.objects.filter(company_id=self.company_id, overtime_code=code)
            if self.pk:  # If updating existing record, exclude self
                existing_query = existing_query.exclude(pk=self.pk)
            return existing_query.exists()

        if not is_taken(base_code):
            return base_code

        for seq in range(1, max_attempts + 1):
            potential_code = f"{base_code}-{seq:03d}"
            if not is_taken(potential_code):
                return potential_code

        raise ValidationError(
            f"Unable to generate unique overtime code after {max_attempts} attempts for base code '{base_code}'."
        )

    def save(self, *args, **kwargs):
        if not self.overtime_code:
            self.overtime_code = self._generate_unique_overtime_code()
        elif self.pk:
            original_name = OvertimeType.objects.filter(pk=self.pk).values_list('overtime_name', flat=True).first()
            if original_name is not None and original_name != self.overtime_name:
                self.overtime_code = self._generate_unique_overtime_code()
        super().save(*args, **kwargs)

    def __str__(self):
        return f"{self.company.name} - {self.overtime_name}"

class OvertimeRecord(models.Model):
    """Records of overtime work by employees"""
    STATUS_CHOICES = [
        ('PENDING', 'Pending Approval'),
        ('APPROVED', 'Approved'),
        ('REJECTED', 'Rejected'),
        ('PAID', 'Paid'),
    ]
    
    employee = models.ForeignKey(EmployeeBasicInformation, on_delete=models.CASCADE, related_name='overtime_records')
    overtime_type = models.ForeignKey(OvertimeType, on_delete=models.CASCADE)
    pay_period = models.ForeignKey(PayPeriod, on_delete=models.CASCADE)
    
    overtime_date = models.DateField()
    hours_worked = models.DecimalField(max_digits=6, decimal_places=2, validators=[MinValueValidator(0)])
    
    hourly_rate = models.DecimalField(max_digits=10, decimal_places=2, validators=[MinValueValidator(0)])
    total_amount = models.DecimalField(max_digits=15, decimal_places=2, validators=[MinValueValidator(0)])
    
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default='PENDING')
    
    approved_by = models.ForeignKey(EmployeeBasicInformation, on_delete=models.SET_NULL, null=True, blank=True, 
                                   related_name='approved_overtimes')
    approved_at = models.DateTimeField(null=True, blank=True)
    
    remarks = models.TextField(blank=True)
    
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    
    class Meta:
        verbose_name = "Overtime Record"
        verbose_name_plural = "Overtime Records"
        ordering = ['-overtime_date']

        constraints = [
            models.UniqueConstraint(
                fields=['employee', 'overtime_type', 'overtime_date'],
                name='unique_employee_overtime_date'
            )
        ]
    
    def save(self, *args, **kwargs):
        # Calculate total amount
        self.total_amount = Decimal(self.hours_worked) * Decimal(self.hourly_rate) * Decimal(self.overtime_type.rate_multiplier)
        super().save(*args, **kwargs)
    
    def __str__(self):
        return f"{self.employee.employee_id} - {self.overtime_type.overtime_name} - {self.overtime_date}"

class BonusType(models.Model):

    CALCULATION_TYPE_CHOICES = [
        ('FIXED', 'Fixed Amount'),
        ('PERCENTAGE', 'Percentage of Salary'),
        ('PERFORMANCE', 'Performance Based')
    ]
    
    company = models.ForeignKey(Company, on_delete=models.CASCADE, related_name='bonus_types')
    bonus_name = models.CharField(max_length=100, help_text="e.g., 'Annual Bonus', 'Performance Bonus'")
    bonus_code = models.CharField(max_length=20)
    
    calculation_type = models.CharField(max_length=20, choices=CALCULATION_TYPE_CHOICES, default='FIXED')
    
    default_amount = models.DecimalField(
        max_digits=15, 
        decimal_places=2, 
        null=True, 
        blank=True,
        validators=[MinValueValidator(Decimal('0.00'))],
        help_text="For FIXED: Required amount. For PERFORMANCE: Optional base amount."
    )
    
    # For PERCENTAGE type
    percentage = models.DecimalField(
        max_digits=5,
        decimal_places=2,
        null=True,
        blank=True,
        validators=[MinValueValidator(Decimal('0.00')), MaxValueValidator(Decimal('100.00'))],
        help_text="Percentage of salary (0-100). Only used for PERCENTAGE calculation type."
    )
    
    is_taxable = models.BooleanField(default=True)
    is_active = models.BooleanField(default=True)
    is_recurring = models.BooleanField(default=False, help_text="Whether this bonus will be given every year")
    description = models.TextField(blank=True)
    
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    
    class Meta:
        verbose_name = "Bonus Type"
        verbose_name_plural = "Bonus Types"
        unique_together = ('company', 'bonus_code')
        ordering = ['bonus_name']
    
    def clean(self):
        super().clean()
        
        if self.calculation_type == 'FIXED':
            if self.default_amount is None:
                raise ValidationError({
                    'default_amount': 'Default amount is required for FIXED calculation type.'
                })
            if self.default_amount <= 0:
                raise ValidationError({
                    'default_amount': 'Default amount must be greater than 0 for FIXED calculation type.'
                })
            # Clear percentage field for FIXED type
            if self.percentage is not None:
                raise ValidationError({
                    'percentage': 'Percentage should not be set for FIXED calculation type.'
                })
                
        elif self.calculation_type == 'PERCENTAGE':
            if self.percentage is None:
                raise ValidationError({
                    'percentage': 'Percentage is required for PERCENTAGE calculation type.'
                })
            if self.percentage <= 0:
                raise ValidationError({
                    'percentage': 'Percentage must be greater than 0 for PERCENTAGE calculation type.'
                })
            # Clear default_amount field for PERCENTAGE type
            if self.default_amount is not None:
                raise ValidationError({
                    'default_amount': 'Default amount should not be set for PERCENTAGE calculation type.'
                })
                    
        elif self.calculation_type == 'PERFORMANCE':
            if self.default_amount is not None and self.default_amount < 0:
                raise ValidationError({
                    'default_amount': 'Default amount cannot be negative for PERFORMANCE calculation type.'
                })
            # Clear percentage field for PERFORMANCE type
            if self.percentage is not None:
                raise ValidationError({
                    'percentage': 'Percentage should not be set for PERFORMANCE calculation type.'
                })

    def save(self, *args, **kwargs):

        self.full_clean()
        super().save(*args, **kwargs)
    
    def __str__(self):
        return f"{self.company.name} - {self.bonus_name}"
        
    @property
    def amount_display(self):

        if self.calculation_type == 'PERCENTAGE' and self.percentage:
            return f"{self.percentage}"
        elif self.calculation_type == 'FIXED' and self.default_amount:
            return f"{self.default_amount:,.2f}"
        elif self.calculation_type == 'PERFORMANCE' and self.default_amount:
            return f"{self.default_amount:,.2f}"
        else:
            return "Variable"
            
    @property
    def calculation_value(self):
        """
        Get the relevant calculation value based on type
        """
        if self.calculation_type == 'PERCENTAGE':
            return self.percentage
        else:
            return self.default_amount

class BonusRecord(models.Model):
    """Records of bonuses given to employees"""
    STATUS_CHOICES = [
        ('PENDING', 'Pending Approval'),
        ('APPROVED', 'Approved'),
        ('REJECTED', 'Rejected'),
        ('PAID', 'Paid'),
    ]
    
    employee = models.ForeignKey(EmployeeBasicInformation, on_delete=models.CASCADE, related_name='bonus_records')
    bonus_type = models.ForeignKey(BonusType, on_delete=models.CASCADE)
    pay_period = models.ForeignKey(PayPeriod, on_delete=models.SET_NULL, null=True, blank=True)
    
    bonus_amount = models.DecimalField(max_digits=15, decimal_places=2, validators=[MinValueValidator(0)], null=True, blank=True)
    bonus_date = models.DateField()
    
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default='PENDING')
    
    approved_by = models.ForeignKey(EmployeeBasicInformation, on_delete=models.SET_NULL, null=True, blank=True, 
                                   related_name='approved_bonuses')
    approved_at = models.DateTimeField(null=True, blank=True)
    
    remarks = models.TextField(blank=True)
    
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    
    class Meta:
        verbose_name = "Bonus Record"
        verbose_name_plural = "Bonus Records"
        ordering = ['-bonus_date']

    def calculate_bonus_amount(self, employee_salary=None):
        """
        What the bonus type works out to for this employee — FIXED is the type's
        amount, PERCENTAGE is that share of the employee's salary. Ignores
        `bonus_amount`, the figure the user entered: this is the reference shown
        next to it, not what gets paid (see `get_bonus_amount`).
        """
        calculation_type = self.bonus_type.calculation_type

        if calculation_type == 'PERCENTAGE':
            if employee_salary is None:
                assignment = EmployeeSalaryStructure.objects.filter(
                    employee=self.employee, is_active=True
                ).select_related('salary_structure').first()
                employee_salary = assignment.salary_amount if assignment else None
            if not employee_salary:
                raise ValueError("Employee salary required for percentage-based bonus calculation")
            percentage_amount = (Decimal(employee_salary) * Decimal(self.bonus_type.percentage or 0)) / 100
            return percentage_amount.quantize(Decimal('1'), rounding=ROUND_HALF_UP)

        # FIXED, and PERFORMANCE with its optional base amount.
        if self.bonus_type.default_amount:
            return Decimal(self.bonus_type.default_amount).quantize(Decimal('1'), rounding=ROUND_HALF_UP)
        return Decimal('0')

    def get_bonus_amount(self):
        """The amount payroll pays: the user's bonus amount, else what the bonus type works out to."""
        if self.bonus_amount:
            return Decimal(self.bonus_amount).quantize(Decimal('1'), rounding=ROUND_HALF_UP)
        return self.calculate_bonus_amount()
    
    def __str__(self):
        return f"{self.employee.employee_id} - {self.bonus_type.bonus_name} - {self.get_bonus_amount()}"
    
class LoanSettings(models.Model):
    """
    Per-company loan document settings.

    Approval routing is *not* configured here. Who signs a loan, and in what
    order, is decided entirely by ERP's signatory engine
    (``system_manager.signatory_layer.SignatoryEngine``); HRM's only part is
    resolving *which* employees are the applicant's line managers and
    department heads and passing them as candidates — see
    ``_utils_loan.utils_loan_creation_workflow._push_erp_signatory``.

    This model used to carry ``allow_line_manager_first_signatory`` and
    ``allow_department_head_first_signatory``, duplicating the engine's field
    names. Nothing ever read them: the live flags of those names are the
    engine's own. They were dropped in migration 0097 rather than left to imply
    that loan approvals are configurable from here.
    """

    company = models.ForeignKey(Company,on_delete=models.CASCADE)
    # When on, users cannot pick a non-default application template — this is
    # the lever by which a company enforces how its loan application looks.
    enforce_default_template = models.BooleanField(default=True)

    # Interest is off until a company deliberately turns it on, and the default is what
    # makes this safe to ship: with the flag off, no schedule drives any deduction, every
    # LoanRepayment keeps interest_amount = 0, and payroll produces exactly the numbers it
    # produced before interest existed. Turning it on changes payroll arithmetic, which is
    # why it is a decision rather than a consequence of deploying.
    enable_interest = models.BooleanField(
        default=False,
        help_text=(
            'Charge interest on loans. When off, loans are repaid as pure principal and '
            'every amount stays exactly as it is today.'
        ),
    )

    # What an employee owes in interest when they settle early. Read only when interest is
    # on. Installments already overdue owe their interest under every one of these.
    INTEREST_ACCRUED = 'ACCRUED'
    INTEREST_SCHEDULED = 'SCHEDULED'
    INTEREST_NONE = 'NONE'
    SETTLEMENT_INTEREST_CHOICES = [
        (INTEREST_ACCRUED, 'Interest accrued to the settlement date'),
        (INTEREST_SCHEDULED, 'All interest left on the schedule'),
        (INTEREST_NONE, 'No further interest'),
    ]
    settlement_interest_method = models.CharField(
        max_length=20, choices=SETTLEMENT_INTEREST_CHOICES, default=INTEREST_ACCRUED,
        help_text='How much interest is due when a loan is settled early.',
    )

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    class Meta:
        verbose_name = 'Loan Settings'

    @classmethod
    def interest_enabled_for(cls, company):
        """
        Whether this company charges loan interest. False when nothing is configured.

        Every interest code path asks this first, so a company with no LoanSettings row
        behaves exactly like one that has never turned interest on.
        """
        if company is None:
            return False
        return cls.objects.filter(company=company, enable_interest=True).exists()

    @classmethod
    def settlement_interest_method_for(cls, company):
        """The company's early-settlement interest method; accrued when nothing is set."""
        if company is None:
            return cls.INTEREST_ACCRUED
        return (cls.objects.filter(company=company).order_by('pk')
                .values_list('settlement_interest_method', flat=True).first()
                or cls.INTEREST_ACCRUED)

class LoanType(models.Model):
    """Types of loans that can be given to employees"""
    REPAYMENT_TYPE_CHOICES = [
        ('MONTHLY', 'Monthly Installments'),
        ('QUARTERLY', 'Quarterly Installments'),
        ('LUMP_SUM', 'Lump Sum'),
        ('DEDUCTION', 'Salary Deduction'),
    ]

    MAX_LOAN_CALCULATION_CHOICES = [
        ('FIXED', 'Fixed Amount'),
        ('PERCENTAGE', 'Percentage of Salary')
    ]

    INTEREST_METHOD_CHOICES = [
        # Interest on the original principal for the whole term, split evenly across
        # installments. Simple to explain and the common choice for staff loans.
        ('FLAT', 'Flat Rate'),
        # Interest on what is still owed, so it falls as the loan is repaid. The
        # installment is level; its split shifts from interest towards principal.
        ('REDUCING_BALANCE', 'Reducing Balance'),
    ]

    company = models.ForeignKey(Company, on_delete=models.CASCADE, related_name='loan_types')
    loan_name = models.CharField(max_length=100, help_text="e.g., 'Personal Loan', 'Emergency Loan'")
    loan_code = models.CharField(max_length=20)
    
    max_loan_amount = models.DecimalField(max_digits=15, decimal_places=2, validators=[MinValueValidator(0)], null=True, blank=True)

    max_loan_calculation_type = models.CharField(max_length=20, choices=MAX_LOAN_CALCULATION_CHOICES, default='FIXED')
    max_loan_percentage = models.DecimalField(max_digits=5, decimal_places=2, null=True, blank=True,validators=[MinValueValidator(0)],help_text="Percentage of employee salary (e.g., 200 for 200%)")
    interest_rate = models.DecimalField(max_digits=5, decimal_places=2, default=0, validators=[MinValueValidator(0)],
                                      help_text="Annual interest rate as percentage")
    # FLAT with interest_rate = 0 reproduces the pre-interest behaviour exactly, which is
    # why it is the default: an existing loan type keeps working without being touched.
    interest_method = models.CharField(
        max_length=20, choices=INTEREST_METHOD_CHOICES, default='FLAT',
        help_text='How interest is computed. Only used when the company has interest enabled.',
    )

    max_repayment_period_months = models.IntegerField(default=12, validators=[MinValueValidator(1)])
    repayment_type = models.CharField(max_length=20, choices=REPAYMENT_TYPE_CHOICES, default='MONTHLY')
    allow_multiple = models.BooleanField(default=False)
    
    is_active = models.BooleanField(default=True)
    description = models.TextField(blank=True)
    
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    
    class Meta:
        verbose_name = "Loan Type"
        verbose_name_plural = "Loan Types"
        unique_together = ('company', 'loan_code')
        ordering = ['loan_name']
    
    def __str__(self):
        return f"{self.company.name} - {self.loan_name}"
    
    def clean(self):
        super().clean()
        
        if self.max_loan_calculation_type == 'FIXED':
            if not self.max_loan_amount:
                raise ValidationError("Max loan amount is required when using fixed calculation type.")
        elif self.max_loan_calculation_type == 'PERCENTAGE':
            if not self.max_loan_percentage:
                raise ValidationError("Max loan percentage is required when using percentage calculation type.")
            
    def get_max_loan_amount_for_employee(self, employee):
        """Calculate maximum loan amount for a specific employee"""
        if self.max_loan_calculation_type == 'FIXED':
            return self.max_loan_amount
        elif self.max_loan_calculation_type == 'PERCENTAGE':
            try:
                salary_assignment = EmployeeSalaryStructure.objects.filter(employee=employee,is_active=True).first()
                if not salary_assignment:
                    return Decimal('0')
                
                employee_salary = salary_assignment.salary_amount
                return (employee_salary * self.max_loan_percentage / 100).quantize(Decimal('0.01'))
                
            except Exception:
                return Decimal('0')
        
        return self.max_loan_amount or Decimal('0')

#: Why the money is being asked for. Shared by EmployeeLoan and SalaryAdvance so
#: "what are people borrowing for" is answerable across both modules with one
#: vocabulary — free text alone is never reportable.
BORROWING_PURPOSE_CHOICES = [
    ('MEDICAL', 'Medical'),
    ('EDUCATION', 'Education'),
    ('HOUSING', 'Housing'),
    ('FAMILY', 'Family'),
    ('VEHICLE', 'Vehicle'),
    ('EMERGENCY', 'Emergency'),
    ('OTHER', 'Other'),
]


class EmployeeLoan(models.Model):
    """Loans given to employees"""
    STATUS_CHOICES = [
        ('DRAFT','Draft'),
        ('PENDING', 'Pending Approval'),
        ('APPROVED', 'Approved'),
        ('DISBURSED', 'Disbursed'),
        ('ACTIVE', 'Active'),
        ('COMPLETED', 'Completed'),
        ('REJECTED', 'Rejected'),
        ('CANCELLED', 'Cancelled'),
    ]

    # Statuses payroll may recover an installment from.
    #
    # APPROVED is deliberately absent. Approving a loan authorises paying it; it does not pay
    # it. Recovering from an approved-but-undisbursed loan takes money off someone who never
    # received any, and in the ledger it credits a receivable that was never debited — the
    # accrual voucher would not balance against anything. Recovery starts when the money
    # actually leaves, which is what LoanDisbursement records.
    #
    # Defined once and read by every caller, because the same filter is written in four
    # places across payroll and a fifth would otherwise be easy to add without noticing.
    RECOVERABLE_STATUSES = ('DISBURSED', 'ACTIVE')

    # A loan that exists and is not finished — approved but unpaid, paid out, or being
    # recovered. This is the "does this employee already have a loan" question, and it is a
    # different question from "is it being recovered": an approved loan awaiting
    # disbursement still commits the company and still blocks a second loan of a type that
    # does not allow multiples.
    #
    # Statistics and eligibility checks want this one. Deduction wants RECOVERABLE_STATUSES.
    # Adding DISBURSED to the status vocabulary silently narrowed every filter written as
    # ['APPROVED', 'ACTIVE'], which is why both are named constants now rather than literals.
    LIVE_STATUSES = ('APPROVED', 'DISBURSED', 'ACTIVE')

    # The "approved" bucket in a status breakdown, kept disjoint from the ACTIVE and
    # COMPLETED buckets it sits beside. A loan that has been paid out is still an approved
    # loan; before DISBURSED existed these rows counted as APPROVED, and a dashboard tile
    # that dropped to zero the day the migration ran would be reporting a fiction.
    APPROVED_STATUSES = ('APPROVED', 'DISBURSED')

    PURPOSE_CHOICES = BORROWING_PURPOSE_CHOICES

    employee = models.ForeignKey(EmployeeBasicInformation, on_delete=models.CASCADE, related_name='loans')
    loan_type = models.ForeignKey(LoanType, on_delete=models.CASCADE)
    
    loan_amount = models.DecimalField(max_digits=15, decimal_places=2, validators=[MinValueValidator(0)])
    interest_rate = models.DecimalField(max_digits=5, decimal_places=2, validators=[MinValueValidator(0)])
    
    loan_date = models.DateField()
    repayment_start_date = models.DateField(null=True,blank=True)
    
    total_installments = models.IntegerField(validators=[MinValueValidator(1)])
    installment_amount = models.DecimalField(max_digits=15, decimal_places=2, validators=[MinValueValidator(0)])
    
    # Principal only, both of them. `remaining_balance` is read by loan_analytics,
    # loan_reporting, the admin's _recalculate_loan_totals and every export; widening it to
    # include interest would silently change what all of those report, so interest is
    # carried separately below instead.
    total_paid = models.DecimalField(max_digits=15, decimal_places=2, default=0, validators=[MinValueValidator(0)]) # type: ignore
    remaining_balance = models.DecimalField(max_digits=15, decimal_places=2, validators=[MinValueValidator(0)])

    # Principal + interest over the whole term. Equal to loan_amount when there is no
    # interest, which is what makes it safe to populate for every loan.
    total_payable = models.DecimalField(max_digits=15, decimal_places=2, default=0,
                                        validators=[MinValueValidator(0)])
    # Interest not yet charged through payroll. Falls as installments are recovered.
    interest_outstanding = models.DecimalField(max_digits=15, decimal_places=2, default=0,
                                               validators=[MinValueValidator(0)])

    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default='DRAFT')
    
    approved_by = models.ForeignKey(EmployeeBasicInformation, on_delete=models.SET_NULL, null=True, blank=True, 
                                   related_name='approved_loans')
    approved_at = models.DateTimeField(null=True, blank=True)

    # The applicant's own words, and the reportable category for them. Both are
    # surfaced on the loan application document an approver reads; `remarks`
    # below stays what it always was — notes added *about* the loan by staff.
    reason = models.TextField(blank=True, help_text="The applicant's stated reason for the loan")
    purpose = models.CharField(max_length=30, blank=True, choices=PURPOSE_CHOICES)

    remarks = models.TextField(blank=True)

    created_by = models.ForeignKey(EmployeeBasicInformation,on_delete=models.DO_NOTHING,null=True,blank=True,related_name='employee_loan_created_by')
    updated_by = models.ForeignKey(EmployeeBasicInformation,on_delete=models.DO_NOTHING,null=True,blank=True,related_name='employee_loan_updated_by')
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    
    class Meta:
        verbose_name = "Employee Loan"
        verbose_name_plural = "Employee Loans"
        ordering = ['-loan_date']
    
    def clean(self):
        """The loan type's ceilings, enforced below the serializer.

        `save()` does not call `full_clean()`, so this is a backstop for writes
        that bypass the API — admin, shell, management commands, data fixes —
        rather than a replacement for the serializer check. Both are needed:
        without this, the only guard on tenure lived in a `validate_<field>` hook
        that a partial update skipped entirely.
        """
        super().clean()

        if not self.loan_type_id:
            return

        if (self.total_installments is not None
                and self.total_installments > self.loan_type.max_repayment_period_months):
            raise ValidationError({
                'total_installments': (
                    f"Total installments cannot exceed "
                    f"{self.loan_type.max_repayment_period_months} months for "
                    f"{self.loan_type.loan_name}."
                )
            })

        if self.loan_amount is None or not self.employee_id:
            return

        max_amount = self.loan_type.get_max_loan_amount_for_employee(self.employee)
        # Falsy means the ceiling is unknown (a PERCENTAGE type with no active
        # salary structure), not that nothing is allowed — see the matching note
        # in serializers.validate_loan_type_limits.
        if max_amount and self.loan_amount > max_amount:
            raise ValidationError({
                'loan_amount': (
                    f"Loan amount cannot exceed maximum limit of {max_amount} "
                    f"for {self.loan_type.loan_name}."
                )
            })

    @property
    def principal_outstanding(self):
        """
        Principal still owed.

        A name, not a second column. It is exactly ``remaining_balance``, and storing the
        same number twice would only create the possibility of the two disagreeing — the
        failure mode that is hardest to notice and worst to unpick in a money model.
        """
        return self.remaining_balance

    @property
    def installments_paid(self):
        """Installments collected so far. A payment made directly is not one of them: it can
        cover several, or part of one."""
        return self.repayments.exclude(source='SETTLEMENT').count()

    def save(self, *args, **kwargs):
        # Calculate remaining balance
        self.remaining_balance = self.loan_amount - self.total_paid
        if not self.total_payable:
            # No schedule has priced this loan, so there is no interest on it.
            self.total_payable = self.loan_amount
        super().save(*args, **kwargs)

    def __str__(self):
        return f"{self.employee.employee_id} - {self.loan_type.loan_name} - {self.loan_amount}"
    
    def _get_line_managers(self, employee):
        from employee.models import EmployeeReportingHierarchy
        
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

    def _get_project_managers(self, employee):
        """
        Employees at `employee`'s working location holding the
        Project Manager designation. Returns a list of
        EmployeeBasicInformation instances (excluding `employee`
        themself), or None if none found.
        """
        # TODO: implement lookup by employee.employee_working_location + Project Manager designation
        return None

class LoanInstallmentSchedule(models.Model):
    """
    What each installment of a loan is made of, decided once at disbursement.

    Before this, an installment was ``min(installment_amount, remaining_balance)`` computed
    fresh every month, and interest was structurally impossible: there was nowhere to say
    that this month's 5,000 is 4,200 of principal and 800 of interest. That split is the
    whole reason the table exists — the ledger needs it, because principal repayment settles
    a receivable while interest is income, and they credit different accounts.

    Generated by ``_utils_loan/utils_loan_amortization.generate_schedule``. Rows are only
    consulted when the company has interest enabled; with the flag off a loan may carry a
    schedule and still be recovered the old way, so turning the flag on is what changes
    behaviour, not the presence of these rows.
    """

    loan = models.ForeignKey(EmployeeLoan, on_delete=models.CASCADE, related_name='schedule')

    installment_no = models.PositiveIntegerField()
    due_date = models.DateField()

    principal_component = models.DecimalField(max_digits=15, decimal_places=2, default=0)
    interest_component = models.DecimalField(max_digits=15, decimal_places=2, default=0)
    total_amount = models.DecimalField(max_digits=15, decimal_places=2, default=0)

    is_paid = models.BooleanField(default=False)
    paid_in_pay_period = models.ForeignKey(
        PayPeriod, on_delete=models.SET_NULL, null=True, blank=True, related_name='+')
    paid_amount = models.DecimalField(max_digits=15, decimal_places=2, default=0)

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = 'Loan Installment Schedule'
        verbose_name_plural = 'Loan Installment Schedules'
        unique_together = ('loan', 'installment_no')
        indexes = [models.Index(fields=['loan', 'is_paid'])]
        ordering = ['loan', 'installment_no']

    def __str__(self):
        return (f"{self.loan.employee_id} #{self.installment_no} "
                f"{self.total_amount} ({self.principal_component}+{self.interest_component})")


class DisbursementBase(models.Model):
    """
    The act of actually handing over the money, for a loan or an advance.

    Neither existed before: a loan went APPROVED → deducted from payroll, so it was repaid
    without ever having been paid out, and there was no date, amount or account to post
    against. This is that record, and it is what the ERP voucher is built from.

    Multiple rows per parent are allowed so partial disbursement works; ``clean()`` keeps the
    running total at or below what was approved.
    """

    PAYMENT_METHOD_CHOICES = [
        ('BANK', 'Bank Transfer'),
        ('CASH', 'Cash'),
        ('CHEQUE', 'Cheque'),
    ]

    STATUS_POSTED = 'POSTED'
    STATUS_VOIDED = 'VOIDED'
    STATUS_CHOICES = [
        (STATUS_POSTED, 'Posted'),
        (STATUS_VOIDED, 'Voided'),
    ]

    disbursed_amount = models.DecimalField(
        max_digits=15, decimal_places=2, validators=[MinValueValidator(0)])
    disbursement_date = models.DateField()

    # ERP BankAccount uuid. Blank means the company default on ERP's payroll config — which
    # is the normal case, so this is not required.
    erp_bank_account_id = models.CharField(max_length=64, blank=True, default='')
    payment_method = models.CharField(
        max_length=20, choices=PAYMENT_METHOD_CHOICES, default='BANK')
    reference_no = models.CharField(max_length=100, blank=True, default='')
    remarks = models.TextField(blank=True, default='')

    # ── What each method actually needs ──────────────────────────────────────
    # The method used to be a label that chose between two GL accounts; CHEQUE quietly
    # posted as a bank transfer and left no cheque behind. These carry what it takes to
    # actually perform each one, which is why they are per-disbursement rather than settings:
    # the same loan can be paid out twice, from different places, by different means.

    # ERP Account uuid for CASH. Blank means the company's default cash account. Named
    # because a company can hold several floats — a site office's cash is not head office's,
    # and posting both to one account makes neither countable.
    erp_cash_account_id = models.CharField(max_length=64, blank=True, default='')
    # ERP CostCenter uuid. Blank means "derive it from the employee", which is what payroll
    # does everywhere else. Named when the cost belongs somewhere the employee record does
    # not say — a loan to someone on secondment.
    erp_cost_center_id = models.CharField(max_length=64, blank=True, default='')
    # ERP Project uuid. Cheques require one; blank derives it from the cost center.
    erp_project_id = models.CharField(max_length=64, blank=True, default='')

    # ── Cheque ───────────────────────────────────────────────────────────────
    cheque_book_id = models.CharField(max_length=64, blank=True, default='')
    # Blank means the next free leaf of the book, which is what a cheque number normally is.
    cheque_number = models.CharField(max_length=32, blank=True, default='')
    cheque_date = models.DateField(null=True, blank=True)
    payee_name = models.CharField(max_length=255, blank=True, default='')
    is_post_dated = models.BooleanField(default=False)

    # ── What ERP created, so HRM can link straight to it ─────────────────────
    erp_cheque_id = models.CharField(max_length=64, blank=True, default='')
    erp_bank_transaction_id = models.CharField(max_length=64, blank=True, default='')

    disbursed_by = models.ForeignKey(
        EmployeeBasicInformation, on_delete=models.SET_NULL, null=True, blank=True,
        related_name='+',
    )
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default=STATUS_POSTED)

    # Rows created by the migration for money that was already handed over before this
    # module existed. No voucher was posted for these — they predate the integration, and
    # posting them would fabricate bank movements that never happened. The flag is what lets
    # a reconciliation tell the two apart.
    is_legacy_backfill = models.BooleanField(default=False)

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        abstract = True
        ordering = ['-disbursement_date', '-created_at']

    def clean(self):
        """
        Refuse a disbursement that names a method it has not been given the means to carry
        out.

        Checked here rather than in the view because it is a fact about the record, not
        about one request: a CHEQUE row with no cheque book cannot become a cheque no matter
        who saved it. ERP would refuse it too, but a paisa later and over the wire — and by
        then the user has left the modal.

        Legacy backfills are exempt. They record money handed over before any of this
        existed, with no account behind it by definition, and demanding one would make the
        history unrepresentable.
        """
        super().clean()
        if self.is_legacy_backfill:
            return

        method = (self.payment_method or '').upper()
        errors = {}

        if method == 'CASH':
            # Blank is fine — it means the company's default cash account.
            pass
        elif method == 'CHEQUE':
            if not self.cheque_book_id:
                errors['cheque_book_id'] = (
                    "A cheque needs a cheque book — the cheque number comes off its next "
                    "free leaf."
                )
            if not self.cheque_date:
                errors['cheque_date'] = "A cheque needs a date written on it."

        if self.is_post_dated and method != 'CHEQUE':
            errors['is_post_dated'] = "Only a cheque can be post-dated."

        if errors:
            raise ValidationError(errors)


class LoanDisbursement(DisbursementBase):
    """Money paid out against an approved loan. See :class:`DisbursementBase`."""

    loan = models.ForeignKey(
        EmployeeLoan, on_delete=models.PROTECT, related_name='disbursements')

    class Meta(DisbursementBase.Meta):
        abstract = False
        verbose_name = 'Loan Disbursement'
        verbose_name_plural = 'Loan Disbursements'
        indexes = [models.Index(fields=['loan', 'status'])]

    def clean(self):
        super().clean()
        if not self.loan_id or self.disbursed_amount is None:
            return
        already = (
            LoanDisbursement.objects
            .filter(loan=self.loan, status=self.STATUS_POSTED)
            .exclude(pk=self.pk)
            .aggregate(total=models.Sum('disbursed_amount'))['total'] or Decimal('0.00')
        )
        if already + self.disbursed_amount > self.loan.loan_amount:
            raise ValidationError({
                'disbursed_amount': (
                    f"Disbursing {self.disbursed_amount} would take the total paid out to "
                    f"{already + self.disbursed_amount}, more than the approved loan amount "
                    f"of {self.loan.loan_amount}."
                )
            })

    def __str__(self):
        return f"{self.loan.employee_id} - loan disbursement {self.disbursed_amount}"


class AdvanceDisbursement(DisbursementBase):
    """Money paid out against an approved salary advance. See :class:`DisbursementBase`."""

    advance = models.ForeignKey(
        'SalaryAdvance', on_delete=models.PROTECT, related_name='disbursements')

    class Meta(DisbursementBase.Meta):
        abstract = False
        verbose_name = 'Advance Disbursement'
        verbose_name_plural = 'Advance Disbursements'
        indexes = [models.Index(fields=['advance', 'status'])]

    def clean(self):
        super().clean()
        if not self.advance_id or self.disbursed_amount is None:
            return
        already = (
            AdvanceDisbursement.objects
            .filter(advance=self.advance, status=self.STATUS_POSTED)
            .exclude(pk=self.pk)
            .aggregate(total=models.Sum('disbursed_amount'))['total'] or Decimal('0.00')
        )
        if already + self.disbursed_amount > self.advance.advance_amount:
            raise ValidationError({
                'disbursed_amount': (
                    f"Disbursing {self.disbursed_amount} would take the total paid out to "
                    f"{already + self.disbursed_amount}, more than the approved advance "
                    f"amount of {self.advance.advance_amount}."
                )
            })

    def __str__(self):
        return f"{self.advance.employee_id} - advance disbursement {self.disbursed_amount}"


class SalaryAdvanceSettings(models.Model):
    """Per-company advance document settings. See :class:`LoanSettings` — the
    same applies here, including why the two signatory booleans were dropped."""

    company = models.ForeignKey(Company,on_delete=models.CASCADE)
    # See LoanSettings.enforce_default_template.
    enforce_default_template = models.BooleanField(default=True)

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    class Meta:
        verbose_name = 'Salary Advance Settings'

class SalaryAdvance(models.Model):
    """Salary advances given to employees"""
    STATUS_CHOICES = [
        ('DRAFT','Draft'),
        ('PENDING', 'Pending Approval'),
        ('APPROVED', 'Approved'),
        # Some of the approved amount has been paid out, not all of it.
        ('PARTIALLY_DISBURSED', 'Partially Disbursed'),
        ('DISBURSED', 'Disbursed'),
        # Legacy. Everything that held it was migrated to DISBURSED (migration 0099); it
        # stays in the choices so historical audit rows still render a label, and is never
        # written again. New code uses DISBURSED, which carries an AdvanceDisbursement row.
        ('PAID', 'Paid'),
        ('RECOVERED', 'Recovered'),
        ('REJECTED', 'Rejected'),
        ('CANCELLED', 'Cancelled'),
        # Its period's payroll was approved before it was paid out, so the money went to the
        # employee as part of that salary instead (utils_advance_conversion). Nothing to
        # recover: the payroll already counts it as salary paid.
        ('CONVERTED', 'Converted to Salary Payment'),
    ]

    # See EmployeeLoan.RECOVERABLE_STATUSES — same reasoning, same reason it is a constant.
    #
    # APPROVED used to be here, with a TODO to remove it. Approving an advance authorises
    # handing the money over; it does not hand it over. Recovering from an approved but
    # undisbursed advance takes an installment out of the salary of somebody who has received
    # nothing — the employee is repaying a loan they never got. Recovery starts when the money
    # actually leaves, which is what AdvanceDisbursement records and what sets DISBURSED.
    # PARTIALLY_DISBURSED recovers too, but only what has been paid out so far: its
    # remaining_balance is capped at disbursed_amount (see save()).
    #
    # Run `manage.py audit_advance_recovery` to see advances that were recovered against under
    # the old rule before relying on this.
    RECOVERABLE_STATUSES = ('PARTIALLY_DISBURSED', 'DISBURSED')

    # Exists and is not finished. PAID is included because historical rows may still carry
    # it: it is the retired value DISBURSED replaced, and a statistic that dropped it would
    # under-report every advance paid out before this module existed.
    LIVE_STATUSES = ('APPROVED', 'PARTIALLY_DISBURSED', 'DISBURSED', 'PAID')

    # The "paid out" bucket in a status breakdown. See EmployeeLoan.APPROVED_STATUSES —
    # same reasoning: DISBURSED is what PAID became, and a count of one without the other
    # reports zero for advances that plainly were paid.
    PAID_STATUSES = ('PARTIALLY_DISBURSED', 'DISBURSED', 'PAID')

    employee = models.ForeignKey(EmployeeBasicInformation, on_delete=models.CASCADE, related_name='salary_advances')
    advance_amount = models.DecimalField(max_digits=15, decimal_places=2, validators=[MinValueValidator(0)])
    
    advance_date = models.DateField()
    recovery_start_period = models.ForeignKey(PayPeriod, on_delete=models.CASCADE, 
                                            help_text="Pay period from which recovery will start")
    
    recovery_installments = models.IntegerField(default=1, validators=[MinValueValidator(1)], 
                                              help_text="Number of installments for recovery")
    installment_amount = models.DecimalField(max_digits=15, decimal_places=2, validators=[MinValueValidator(0)])
    
    total_recovered = models.DecimalField(max_digits=15, decimal_places=2, default=0, validators=[MinValueValidator(0)])
    remaining_balance = models.DecimalField(max_digits=15, decimal_places=2, validators=[MinValueValidator(0)])
    #: Posted AdvanceDisbursement total, kept by the disbursement utils. Payroll recovers a
    #: PARTIALLY_DISBURSED advance only up to this.
    disbursed_amount = models.DecimalField(max_digits=15, decimal_places=2, default=0,
                                           validators=[MinValueValidator(0)])

    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default='DRAFT')
    
    approved_by = models.ForeignKey(EmployeeBasicInformation, on_delete=models.SET_NULL, null=True, blank=True, 
                                   related_name='approved_advances')
    approved_at = models.DateTimeField(null=True, blank=True)
    
    reason = models.TextField(blank=True)
    # Matches EmployeeLoan.purpose so both modules report purpose the same way.
    purpose = models.CharField(max_length=30, blank=True, choices=BORROWING_PURPOSE_CHOICES)
    remarks = models.TextField(blank=True)
    #: ``[{run, key, source}]``: arrears HR left out of this advance's limit check. Payroll
    #: is unaffected. See ``utils_salary_advance/outstanding_skips.py``.
    skipped_outstandings = models.JSONField(default=list, blank=True)

    # ── Converted to a salary payment (utils_advance_conversion) ─────────────
    # The salary payment that paid out what was left of this advance once its period's payroll
    # had been approved, and how much that was. Kept so a reversal of that payment can put the
    # advance back exactly as it was.
    converted_payment = models.ForeignKey(
        'PayrollRecordPayment', on_delete=models.SET_NULL, null=True, blank=True,
        related_name='converted_advances')
    converted_amount = models.DecimalField(max_digits=15, decimal_places=2, default=0)
    converted_at = models.DateTimeField(null=True, blank=True)
    converted_by = models.ForeignKey(EmployeeBasicInformation, on_delete=models.SET_NULL,
                                     null=True, blank=True, related_name='+')

    created_by = models.ForeignKey(EmployeeBasicInformation,on_delete=models.DO_NOTHING,null=True,blank=True,related_name='salary_advance_created_by')
    updated_by = models.ForeignKey(EmployeeBasicInformation,on_delete=models.DO_NOTHING,null=True,blank=True,related_name='salary_advance_updated_by')
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    
    class Meta:
        verbose_name = "Salary Advance"
        verbose_name_plural = "Salary Advances"
        ordering = ['-advance_date']
    
    def save(self, *args, **kwargs):
        self.installment_amount = self.advance_amount / self.recovery_installments
        self.remaining_balance = self.recoverable_base() - self.total_recovered
        if self.status == 'PARTIALLY_DISBURSED' and self.remaining_balance < 0:
            self.remaining_balance = 0
        super().save(*args, **kwargs)

    def recoverable_base(self):
        """What the employee can owe right now: only what has been paid out while the
        advance is part-paid, the whole approved amount otherwise. Legacy DISBURSED rows
        carry no disbursement total, which is why the full amount is the default."""
        if self.status in ('PARTIALLY_DISBURSED', 'CONVERTED'):
            # A converted advance owes nothing: what was left was paid as salary.
            return self.disbursed_amount
        return self.advance_amount

    def __str__(self):
        return f"{self.employee.employee_id} - Advance - {self.advance_amount}"
    
    
    def _get_line_managers(self, employee):
        from employee.models import EmployeeReportingHierarchy
        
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

    def _get_project_managers(self, employee):
        """
        Employees at `employee`'s working location holding the
        Project Manager designation. Returns a list of
        EmployeeBasicInformation instances (excluding `employee`
        themself), or None if none found.
        """
        # TODO: implement lookup by employee.employee_working_location + Project Manager designation
        return None


class SalaryAdvanceLoanAdjustment(models.Model):
    """A loan installment HR agreed to skip (``amount`` 0) or reduce in the period an advance
    is repaid from, so the advance fits that salary. Honoured by payroll once the advance is
    approved. See ``utils_salary_advance/loan_adjustments.py``."""
    advance = models.ForeignKey(SalaryAdvance, on_delete=models.CASCADE, related_name='loan_adjustments')
    loan = models.ForeignKey('EmployeeLoan', on_delete=models.CASCADE, related_name='advance_adjustments')
    amount = models.DecimalField(max_digits=15, decimal_places=2, validators=[MinValueValidator(0)])
    #: The installment payroll would have taken, when the adjustment was made.
    scheduled_amount = models.DecimalField(max_digits=15, decimal_places=2, default=0)
    created_by = models.ForeignKey(EmployeeBasicInformation, on_delete=models.SET_NULL, null=True, blank=True,
                                   related_name='salary_advance_loan_adjustments')
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "Salary Advance Loan Adjustment"
        verbose_name_plural = "Salary Advance Loan Adjustments"
        constraints = [
            models.UniqueConstraint(fields=['advance', 'loan'], name='unique_advance_loan_adjustment'),
        ]

    def __str__(self):
        return f"Advance #{self.advance_id} - Loan #{self.loan_id} - {self.amount}"


class PayrollRun(models.Model):
    """Payroll processing run for a specific pay period"""
    STATUS_CHOICES = [
        ('DRAFT', 'Draft'),
        ('CALCULATED', 'Calculated'),
        ('FINALIZED', 'Finalized'),
        ('APPROVED', 'Approved'),
        ('PAID', 'Paid'),
        ('CANCELLED', 'Cancelled'),
    ]
    
    company = models.ForeignKey(Company, on_delete=models.CASCADE, related_name='payroll_runs')
    location = models.ManyToManyField(CompanyLocation)
    employees = models.ManyToManyField(EmployeeBasicInformation, blank=True, related_name='payroll_runs')
    
    pay_period = models.ForeignKey(PayPeriod, on_delete=models.CASCADE)
    fiscal_start_year = models.DateField(null=True,blank=True)
    fiscal_end_year = models.DateField(null=True,blank=True)
    
    run_name = models.CharField(max_length=100, help_text="e.g., 'Regular Payroll - Jan 2025'")
    
    total_employees = models.IntegerField(default=0)
    total_gross_pay = models.DecimalField(max_digits=18, decimal_places=2, default=0) 
    total_deductions = models.DecimalField(max_digits=18, decimal_places=2, default=0) 
    total_net_pay = models.DecimalField(max_digits=18, decimal_places=2, default=0) 

    total_employees_system_generated = models.IntegerField(default=0)
    total_gross_pay_system_generated = models.DecimalField(max_digits=18, decimal_places=2, default=0) 
    total_deductions_system_generated = models.DecimalField(max_digits=18, decimal_places=2, default=0) 
    total_net_pay_system_generated = models.DecimalField(max_digits=18, decimal_places=2, default=0) 

    # Sums of the records' ``earned_gross`` - gross pay less the unearned attendance
    # deductions. ``total_gross_pay`` stays the entitlement the sheet reconciles against.
    total_earned_gross = models.DecimalField(max_digits=18, decimal_places=2, default=0)
    total_earned_gross_system_generated = models.DecimalField(max_digits=18, decimal_places=2, default=0)

    include_overtime = models.BooleanField(default=False)
    include_bonuses = models.BooleanField(default=False)
    include_loans = models.BooleanField(default=False)
    include_advances = models.BooleanField(default=False)

    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default='DRAFT')

    #rebate requirements
    override_rebate_requirement = models.BooleanField(default=False)
    apply_rebate_for_employees = models.ManyToManyField(EmployeeBasicInformation, blank=True)

    #skipping
    skip_loan_for_employee = models.BooleanField(default=False)
    skip_loan_for_employees = models.ManyToManyField(EmployeeBasicInformation,related_name='skip_loan_for_employees', blank=True)
    
    # Processing timestamps
    calculation_started_at = models.DateTimeField(null=True, blank=True)
    calculation_completed_at = models.DateTimeField(null=True, blank=True)
    approved_at = models.DateTimeField(null=True, blank=True)
    finalized_at = models.DateTimeField(null=True, blank=True)
    
    # Approver information
    approved_by = models.ForeignKey(EmployeeBasicInformation, on_delete=models.SET_NULL, null=True, blank=True, 
                                   related_name='approved_payroll_runs')
    
    notes = models.TextField(blank=True)

    #: Which deduction waterfall the run was calculated under — see
    #: ``utils_payroll.calculation.waterfall.STAGE_PLANS``. ``1`` is the original order
    #: (attendance, regular, tax, loan, advance, then every carried arrear last); ``2``
    #: collects TDS first and each family's carried arrears just before its current amount.
    #: Runs that existed before v2 keep ``1`` so editing one never re-orders who was paid;
    #: a full calculate or recalculate moves a run onto the current version.
    deduction_policy_version = models.PositiveSmallIntegerField(default=2)

    created_by = models.ForeignKey(EmployeeBasicInformation, on_delete=models.SET_NULL, null=True, blank=True, related_name='created_by_payroll_runs')
    updated_by = models.ForeignKey(EmployeeBasicInformation, on_delete=models.SET_NULL, null=True, blank=True, related_name='updated_by_payroll_runs')
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    
    class Meta:
        verbose_name = "Payroll Run"
        verbose_name_plural = "Payroll Runs"
        ordering = ['-created_at']
    
    def __str__(self):
        return f"{self.company.name} - {self.run_name}"
    
def snapshot_employee_on_insert(record):
    """
    Fill a new payroll record's employee snapshot from the employee, where it was not given.

    The calculation writes the snapshot itself (``payroll_location.snapshot_fields``); this is
    for every other way a record comes into being — the admin, a script, a fixture — so none
    of them can leave a record that reads as unplaced. Only on insert: after that the
    snapshot changes only through a recalculation, never because the employee did.
    """
    if not record._state.adding or not record.employee_id:
        return
    from .utils.utils_payroll.payroll_location import snapshot_fields
    for field, value in snapshot_fields(record.employee).items():
        if getattr(record, f'{field}_id') is None:
            setattr(record, field, value)


class PayrollRecordSystemGenerated(models.Model):
    """Individual employee payroll record for a pay period"""
    payroll_run = models.ForeignKey(PayrollRun, on_delete=models.CASCADE, related_name='payroll_records_system_generated')
    employee = models.ForeignKey(EmployeeBasicInformation, on_delete=models.CASCADE, related_name='payroll_records_systen_generated')

    # ── Who the employee was, as of this calculation ─────────────────────────
    # Snapshotted from the employee when the record is calculated, and rewritten only by a
    # recalculation. Every payroll surface used to read these off the employee instead, so
    # moving someone to another salary location, department or designation silently rewrote
    # every run they had ever been paid in. ``payroll_location`` is the resolved location —
    # salary location, else working location — see ``payroll_location.payroll_location``.
    payroll_location = models.ForeignKey(
        CompanyLocation, on_delete=models.SET_NULL, null=True, blank=True, editable=False,
        related_name='+')
    #: Where the employee worked, as of this calculation. Display only - every payroll
    #: grouping and filter uses ``payroll_location`` - but frozen like the rest, so moving
    #: someone to another site does not rewrite the runs they were paid in.
    working_location = models.ForeignKey(
        CompanyLocation, on_delete=models.SET_NULL, null=True, blank=True, editable=False,
        related_name='+')
    department = models.ForeignKey(
        CompanyDepartment, on_delete=models.SET_NULL, null=True, blank=True, editable=False,
        related_name='+')
    designation = models.ForeignKey(
        'business_company.Designation', on_delete=models.SET_NULL, null=True, blank=True,
        editable=False, related_name='+')
    
    # Salary components
    base_salary = models.DecimalField(max_digits=15, decimal_places=2, default=0)

    allowances = models.JSONField(default=dict,null=True,blank=True)
    overtime = models.JSONField(default=dict,null=True,blank=True)
    bonuses = models.JSONField(default=dict,null=True,blank=True)
    remaining_amount_after_company_tax_policy = models.JSONField(default=dict,null=True,blank=True)
    total_allowances = models.DecimalField(max_digits=15, decimal_places=2, default=0)
    
    gross_salary = models.DecimalField(max_digits=15, decimal_places=2, default=0)

    # What the period's attendance actually earned. ``gross_salary`` is the entitlement -
    # the full contract base plus allowances - and stays that way because the record sheet
    # and the payslip net the attendance deductions off it. These two take the unearned part
    # of those deductions (absence, half days, unpaid leave, unrecorded and not-employed
    # days; not the late penalty) off up front. Derived on every save; never written directly.
    earned_base_salary = models.DecimalField(max_digits=15, decimal_places=2, default=0, editable=False)
    earned_gross = models.DecimalField(max_digits=15, decimal_places=2, default=0, editable=False)

    # How `gross_salary` was built - see attendance_rules.SALARY_BASIS_*. FULL is every
    # record calculated before earned pay existed (full salary, absence deducted), so they
    # keep reading exactly as they were finalised. EARNED records pay rate x paid days
    # (`earned_base_salary`), and their unpaid days live in `unpaid_attendance`.
    salary_basis = models.CharField(
        max_length=10, default=attendance_rules.SALARY_BASIS_FULL,
        choices=[(attendance_rules.SALARY_BASIS_FULL, 'Full salary less attendance'),
                 (attendance_rules.SALARY_BASIS_EARNED, 'Earned (rate x paid days)')])
    #: The daily wage the record was priced at, whole taka.
    per_day_rate = models.DecimalField(max_digits=15, decimal_places=2, default=0)
    #: `{status: pay%}` as applied, so the record sheet recomputes earned pay live with the
    #: same rules the calculation used.
    attendance_pay_rates = models.JSONField(default=dict, null=True, blank=True)
    #: EARNED only. `{description: amount}` of the days not paid - Absent Deduction, Unpaid
    #: Days (Not Employed), ... Display only: never summed into any deduction or total.
    unpaid_attendance = models.JSONField(default=dict, null=True, blank=True)
    
    # Deductions
    regular_deductions = models.JSONField(default=dict,null=True,blank=True)
    tax_deductions = models.JSONField(default=dict,null=True,blank=True)
    loan_deductions = models.JSONField(default=dict,null=True,blank=True)
    advance_deductions = models.JSONField(default=dict,null=True,blank=True)
    outstanding_deductions = models.JSONField(default=dict,null=True,blank=True)
    outstanding_deductions_for_current_month = models.JSONField(default=dict,null=True,blank=True)
    #: Arrears owed at the start of the period, read from
    #: ``OutstandingDeductionsSystemGenerated`` — so this legitimately differs from the live
    #: record's once anyone edits the sheet. See
    #: ``PayrollRecord.arrears_owed_at_period_start``.
    arrears_owed_at_period_start = models.JSONField(default=dict, null=True, blank=True)
    attendance_deductions =models.JSONField(default=dict,null=True,blank=True)

    total_deductions = models.DecimalField(max_digits=15, decimal_places=2, default=0) 


    original_regular_deductions = models.JSONField(default=dict, null=True, blank=True)
    original_loan_deductions = models.JSONField(default=dict, null=True, blank=True) 
    original_advance_deductions = models.JSONField(default=dict, null=True, blank=True)
    original_attendance_deductions = models.JSONField(default=dict, null=True, blank=True)
    original_tax_deductions = models.JSONField(default=dict, null=True, blank=True)
    original_outstanding_deductions_for_current_month = models.JSONField(default=dict, null=True, blank=True)

    net_salary = models.DecimalField(max_digits=15, decimal_places=2, default=0) 
    
    # Working days information
    total_working_days = models.IntegerField(default=0)
    total_days_in_the_month = models.IntegerField(default=0)
    weekly_holidays = models.IntegerField(default=0)
    special_holidays = models.IntegerField(default=0)
    days_worked = models.IntegerField(default=0)
    days_present = models.IntegerField(default=0)
    days_absent = models.IntegerField(default=0)
    days_late = models.IntegerField(default=0)
    days_half_day = models.IntegerField(default=0)
    days_on_leave = models.IntegerField(default=0)
    # Working days no attendance record covers at all. Neither present nor absent: nobody
    # said the employee was there, and deducting pay needs positive evidence, so no
    # attendance rule prices these. They were folded into `days_present` until this field
    # existed, which is how a month the attendance sync never ran for reported every
    # employee present for every working day.
    days_unrecorded = models.IntegerField(default=0)
    # Working days in the period the employee was not employed for - before joining or
    # after exit. Prorated off the salary, deliberately NOT counted as absence.
    unpaid_days = models.IntegerField(default=0)
    leave_breakdown = models.JSONField(default=dict, null=True, blank=True)

    # Overtime information
    overtime_hours = models.DecimalField(max_digits=6, decimal_places=2, default=0)

    # Status and notes
    is_paid = models.BooleanField(default=False)
    payment_date = models.DateField(null=True, blank=True)

    remarks = models.TextField(blank=True)

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "Payroll Record System Generated"
        verbose_name_plural = "Payroll Records System Generated"
        unique_together = ('payroll_run', 'employee')
        ordering = ['employee']

    def calculate_total_allowances(self):

        total_allowance = Decimal('0.00')

        for field in [
            self.allowances,
            self.overtime,
            self.bonuses,
            self.remaining_amount_after_company_tax_policy
        ]:
            for key, value in (field or {}).items():
                try:
                    total_allowance += Decimal(str(value))
                except (ValueError, TypeError):
                    continue  # skip invalid values

        self.total_allowances = total_allowance

    def calculate_total_deductions(self):
        """Gross-based: every deduction actually taken, attendance included.

        The list is explicit, and the two JSON blobs left out of it are left out
        deliberately. ``outstanding_deductions_for_current_month`` is this month's
        carry-forward — owed, not deducted — and ``arrears_owed_at_period_start`` is an
        opening balance. Adding either would inflate ``total_deductions`` and then, through
        ``calculate_net_salary``, wipe out the net pay: 150,000 of gross with a 555,555
        advance owed would come out negative and clamp to zero. This runs from ``save()``
        on any write that does not pass ``skip_recalculate=True`` — including
        ``PayrollRecordSerializer.update`` — so a new blob added to the list is felt
        immediately and silently.
        """
        total_deductions = Decimal('0.00')

        for field in [
            self.tax_deductions,
            self.loan_deductions,
            self.advance_deductions,
            self.attendance_deductions,
            self.regular_deductions,
            self.outstanding_deductions
        ]:
            for key, value in (field or {}).items():
                try:
                    total_deductions += Decimal(str(value))
                except (ValueError, TypeError):
                    continue  # skip invalid values

        self.total_deductions = total_deductions


    @property
    def is_earned_basis(self):
        return self.salary_basis == attendance_rules.SALARY_BASIS_EARNED

    def calculate_gross_salary(self):
        # EARNED: the salary the attendance earned, never the full contract salary - a
        # re-save must not quietly pay the unpaid days back.
        base = self.earned_base_salary if self.is_earned_basis else self.base_salary
        self.gross_salary = max(0,Decimal(self.total_allowances + Decimal(str(base or 0))).quantize(Decimal('1'), rounding=ROUND_HALF_UP))
    
    def calculate_net_salary(self):
        """Calculate net salary after deductions"""
        self.net_salary = max(0,Decimal(self.gross_salary - self.total_deductions ).quantize(Decimal('1'), rounding=ROUND_HALF_UP))
    
    def recalculate_totals(self):
        """Recalculate gross and net salary"""
        self.calculate_total_allowances()
        self.calculate_total_deductions()
        self.calculate_gross_salary()
        self.calculate_net_salary()

    def calculate_earned_amounts(self):
        """Derive ``earned_base_salary`` and ``earned_gross`` from the stored fields.

        Reads only - it never touches gross, deductions or net - so it is safe on the
        ``skip_recalculate`` path, where those are the waterfall's and must stay as written.
        """
        if self.is_earned_basis:
            # Priced by the calculation (rate x paid days); nothing to derive.
            earned_base = Decimal(str(self.earned_base_salary or 0))
        else:
            unearned = attendance_rules.unearned_amount(self.attendance_deductions)
            earned_base = max(Decimal('0'), Decimal(str(self.base_salary or 0)) - unearned)
            self.earned_base_salary = earned_base.quantize(Decimal('1'), rounding=ROUND_HALF_UP)
        self.earned_gross = max(
            Decimal('0'), earned_base + Decimal(str(self.total_allowances or 0)),
        ).quantize(Decimal('1'), rounding=ROUND_HALF_UP)

    def save(self, *args, **kwargs):
        if not kwargs.pop('skip_recalculate', False):
            self.recalculate_totals()
        self.calculate_earned_amounts()
        update_fields = kwargs.get('update_fields')
        if update_fields is not None:
            kwargs['update_fields'] = set(update_fields) | EARNED_AMOUNT_FIELDS
        snapshot_employee_on_insert(self)
        super().save(*args, **kwargs)
    
    def __str__(self):
        return f"{self.employee.employee_id} - {self.payroll_run.run_name}"

class PayrollRecord(models.Model):
    """Individual employee payroll record for a pay period"""
    payroll_run = models.ForeignKey(PayrollRun, on_delete=models.CASCADE, related_name='payroll_records')
    employee = models.ForeignKey(EmployeeBasicInformation, on_delete=models.CASCADE, related_name='payroll_records')

    # ── Who the employee was, as of this calculation ─────────────────────────
    # Snapshotted from the employee when the record is calculated, and rewritten only by a
    # recalculation. Every payroll surface used to read these off the employee instead, so
    # moving someone to another salary location, department or designation silently rewrote
    # every run they had ever been paid in. ``payroll_location`` is the resolved location —
    # salary location, else working location — see ``payroll_location.payroll_location``.
    payroll_location = models.ForeignKey(
        CompanyLocation, on_delete=models.SET_NULL, null=True, blank=True, editable=False,
        related_name='+')
    #: Where the employee worked, as of this calculation. Display only - every payroll
    #: grouping and filter uses ``payroll_location`` - but frozen like the rest, so moving
    #: someone to another site does not rewrite the runs they were paid in.
    working_location = models.ForeignKey(
        CompanyLocation, on_delete=models.SET_NULL, null=True, blank=True, editable=False,
        related_name='+')
    department = models.ForeignKey(
        CompanyDepartment, on_delete=models.SET_NULL, null=True, blank=True, editable=False,
        related_name='+')
    designation = models.ForeignKey(
        'business_company.Designation', on_delete=models.SET_NULL, null=True, blank=True,
        editable=False, related_name='+')
    
    # Salary components
    base_salary = models.DecimalField(max_digits=15, decimal_places=2, default=0)

    allowances = models.JSONField(default=dict,null=True,blank=True)
    overtime = models.JSONField(default=dict,null=True,blank=True)
    bonuses = models.JSONField(default=dict,null=True,blank=True)
    remaining_amount_after_company_tax_policy = models.JSONField(default=dict,null=True,blank=True)
    total_allowances = models.DecimalField(max_digits=15, decimal_places=2, default=0)
    
    gross_salary = models.DecimalField(max_digits=15, decimal_places=2, default=0)

    # What the period's attendance actually earned. ``gross_salary`` is the entitlement -
    # the full contract base plus allowances - and stays that way because the record sheet
    # and the payslip net the attendance deductions off it. These two take the unearned part
    # of those deductions (absence, half days, unpaid leave, unrecorded and not-employed
    # days; not the late penalty) off up front. Derived on every save; never written directly.
    earned_base_salary = models.DecimalField(max_digits=15, decimal_places=2, default=0, editable=False)
    earned_gross = models.DecimalField(max_digits=15, decimal_places=2, default=0, editable=False)

    # How `gross_salary` was built - see attendance_rules.SALARY_BASIS_*. FULL is every
    # record calculated before earned pay existed (full salary, absence deducted), so they
    # keep reading exactly as they were finalised. EARNED records pay rate x paid days
    # (`earned_base_salary`), and their unpaid days live in `unpaid_attendance`.
    salary_basis = models.CharField(
        max_length=10, default=attendance_rules.SALARY_BASIS_FULL,
        choices=[(attendance_rules.SALARY_BASIS_FULL, 'Full salary less attendance'),
                 (attendance_rules.SALARY_BASIS_EARNED, 'Earned (rate x paid days)')])
    #: The daily wage the record was priced at, whole taka.
    per_day_rate = models.DecimalField(max_digits=15, decimal_places=2, default=0)
    #: `{status: pay%}` as applied, so the record sheet recomputes earned pay live with the
    #: same rules the calculation used.
    attendance_pay_rates = models.JSONField(default=dict, null=True, blank=True)
    #: EARNED only. `{description: amount}` of the days not paid - Absent Deduction, Unpaid
    #: Days (Not Employed), ... Display only: never summed into any deduction or total.
    unpaid_attendance = models.JSONField(default=dict, null=True, blank=True)
    
    # Deductions
    regular_deductions = models.JSONField(default=dict,null=True,blank=True)
    tax_deductions = models.JSONField(default=dict,null=True,blank=True)
    loan_deductions = models.JSONField(default=dict,null=True,blank=True)
    advance_deductions = models.JSONField(default=dict,null=True,blank=True)
    outstanding_deductions = models.JSONField(default=dict,null=True,blank=True)
    outstanding_deductions_for_current_month = models.JSONField(default=dict,null=True,blank=True)
    #: ``{"Outstanding Advance Recovery": 670555.0}`` — what this employee owed as arrears at
    #: the *start* of this pay period, snapshotted before the recovery drew it down.
    #:
    #: A balance, not a deduction, and never part of ``total_deductions``. It exists because
    #: the debt was otherwise invisible in the month it was owed: the other outstanding
    #: columns are either what a record *raised* (``outstanding_deductions_for_current_month``,
    #: which is the carry *out* of this month) or what it *paid* ("Paid Outstanding ..."), and
    #: ``consume`` returns early when there is no salary left to pay with. So an employee
    #: whose salary was already exhausted showed a 555,555 advance nowhere at all — not on
    #: the month that billed it, and not on the month that owed it.
    #:
    #: Keys mirror ``OutstandingDeductions.outstanding``. Records calculated before this
    #: field existed carry ``{}``: once the recovery has drawn those rows down the opening
    #: balance cannot be reconstructed. Written from
    #: ``calculation.outstanding.arrears_owed``.
    arrears_owed_at_period_start = models.JSONField(default=dict, null=True, blank=True)
    attendance_deductions =models.JSONField(default=dict,null=True,blank=True)

    total_deductions = models.DecimalField(max_digits=15, decimal_places=2, default=0) 


    original_regular_deductions = models.JSONField(default=dict, null=True, blank=True)
    original_loan_deductions = models.JSONField(default=dict, null=True, blank=True) 
    original_advance_deductions = models.JSONField(default=dict, null=True, blank=True)
    original_attendance_deductions = models.JSONField(default=dict, null=True, blank=True)
    original_tax_deductions = models.JSONField(default=dict, null=True, blank=True)
    original_outstanding_deductions_for_current_month = models.JSONField(default=dict, null=True, blank=True)

    net_salary = models.DecimalField(max_digits=15, decimal_places=2, default=0) 
    
    # Working days information
    total_working_days = models.IntegerField(default=0)
    total_days_in_the_month = models.IntegerField(default=0)
    weekly_holidays = models.IntegerField(default=0)
    special_holidays = models.IntegerField(default=0)
    days_worked = models.IntegerField(default=0)
    days_present = models.IntegerField(default=0)
    days_absent = models.IntegerField(default=0)
    days_late = models.IntegerField(default=0)
    days_half_day = models.IntegerField(default=0)
    days_on_leave = models.IntegerField(default=0)
    # Working days no attendance record covers at all. Neither present nor absent: nobody
    # said the employee was there, and deducting pay needs positive evidence, so no
    # attendance rule prices these. They were folded into `days_present` until this field
    # existed, which is how a month the attendance sync never ran for reported every
    # employee present for every working day.
    days_unrecorded = models.IntegerField(default=0)
    # Working days in the period the employee was not employed for - before joining or
    # after exit. Prorated off the salary, deliberately NOT counted as absence.
    unpaid_days = models.IntegerField(default=0)
    leave_breakdown = models.JSONField(default=dict, null=True, blank=True)

    # Overtime information
    overtime_hours = models.DecimalField(max_digits=6, decimal_places=2, default=0)

    # Status and notes
    is_paid = models.BooleanField(default=False)
    payment_date = models.DateField(null=True, blank=True)

    # ── How this person was actually paid ────────────────────────────────────
    # Written by mark_as_paid at the moment of disbursement. Every report that wanted to say
    # how salary was paid read the employee's PaymentMethod instead — a standing preference,
    # not a record of an event. It says what the employee would like; it does not know that
    # this month's batch went out by cheque because the account was frozen, and it changes
    # retroactively when somebody edits the employee. These fields are what happened.
    #
    # Blank on every record paid before this existed, which is honest: nothing recorded it.
    payment_method = models.CharField(
        max_length=20, blank=True, default='',
        help_text='How this salary was actually disbursed. Blank for records paid before '
                  'the method was recorded.')
    # ERP BankAccount / Account uuid the money actually left from.
    paid_from_account_id = models.CharField(max_length=64, blank=True, default='')

    # ── Payment classification frozen at run approval ────────────────────────
    # The run statement's Summary (Particulars, Salary Payment) splits net pay into bank and
    # cash rows. That split used to be read from the employee's bank details every time the
    # PDF was downloaded, so a July statement the MD approved changed when a new joiner got
    # a bank account in August. Written by run_summary.snapshot_payment_details on approval,
    # cleared when the run is reversed out of APPROVED. Blank = not approved (read live).
    approved_payment_type = models.CharField(
        max_length=10, blank=True, default='', editable=False,
        choices=[('BANK', 'Bank'), ('CASH', 'Cash')])
    approved_bank_name = models.CharField(max_length=255, blank=True, default='', editable=False)
    approved_account_number = models.CharField(max_length=100, blank=True, default='', editable=False)
    # Ties the record to its ERPVoucherReference, and so to the disbursement voucher.
    disbursement_batch_seq = models.CharField(max_length=32, blank=True, default='')

    # ── Partial disbursement ─────────────────────────────────────────────────
    # How much of ``net_salary`` has actually been paid out, across every batch. A cache of
    # the POSTED ``PayrollRecordPayment`` rows, kept in step by the disbursement engine so
    # that lists and totals do not have to aggregate the ledger for every row.
    #
    # ``is_paid`` keeps its old meaning — paid *in full* — and only flips once this reaches
    # ``net_salary``. So everything written before partial payment existed, which asks
    # "is this person paid?", still gets the answer it meant. The four payment fields above
    # describe the *latest* payment; the ledger holds every one.
    amount_paid = models.DecimalField(max_digits=15, decimal_places=2, default=0)

    remarks = models.TextField(blank=True)

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "Payroll Record"
        verbose_name_plural = "Payroll Records"
        unique_together = ('payroll_run', 'employee')
        permissions = [
            ('change_payroll_record_location',
             'Can correct the salary location of a calculated payroll record'),
        ]
        ordering = ['employee']
        indexes = [
            # The disbursement report groups by batch, and the run page counts by method.
            models.Index(fields=['payroll_run', 'disbursement_batch_seq']),
        ]

    def calculate_total_allowances(self):

        total_allowance = Decimal('0.00')

        for field in [
            self.allowances,
            self.overtime,
            self.bonuses,
            self.remaining_amount_after_company_tax_policy
        ]:
            for key, value in (field or {}).items():
                try:
                    total_allowance += Decimal(str(value))
                except (ValueError, TypeError):
                    continue  # skip invalid values

        self.total_allowances = total_allowance

    def calculate_total_deductions(self):
        """Gross-based: every deduction actually taken, attendance included.

        The list is explicit, and the two JSON blobs left out of it are left out
        deliberately. ``outstanding_deductions_for_current_month`` is this month's
        carry-forward — owed, not deducted — and ``arrears_owed_at_period_start`` is an
        opening balance. Adding either would inflate ``total_deductions`` and then, through
        ``calculate_net_salary``, wipe out the net pay: 150,000 of gross with a 555,555
        advance owed would come out negative and clamp to zero. This runs from ``save()``
        on any write that does not pass ``skip_recalculate=True`` — including
        ``PayrollRecordSerializer.update`` — so a new blob added to the list is felt
        immediately and silently.
        """
        total_deductions = Decimal('0.00')

        for field in [
            self.tax_deductions,
            self.loan_deductions,
            self.advance_deductions,
            self.attendance_deductions,
            self.regular_deductions,
            self.outstanding_deductions
        ]:
            for key, value in (field or {}).items():
                try:
                    total_deductions += Decimal(str(value))
                except (ValueError, TypeError):
                    continue  # skip invalid values

        self.total_deductions = total_deductions


    @property
    def is_earned_basis(self):
        return self.salary_basis == attendance_rules.SALARY_BASIS_EARNED

    def calculate_gross_salary(self):
        # EARNED: the salary the attendance earned, never the full contract salary - a
        # re-save must not quietly pay the unpaid days back.
        base = self.earned_base_salary if self.is_earned_basis else self.base_salary
        self.gross_salary = max(0,Decimal(self.total_allowances + Decimal(str(base or 0))).quantize(Decimal('1'), rounding=ROUND_HALF_UP))
    
    def calculate_net_salary(self):
        """Calculate net salary after deductions"""
        self.net_salary = max(0,Decimal(self.gross_salary - self.total_deductions ).quantize(Decimal('1'), rounding=ROUND_HALF_UP))
    
    def recalculate_totals(self):
        """Recalculate gross and net salary"""
        self.calculate_total_allowances()
        self.calculate_total_deductions()
        self.calculate_gross_salary()
        self.calculate_net_salary()

    def calculate_earned_amounts(self):
        """Derive ``earned_base_salary`` and ``earned_gross`` from the stored fields.

        Reads only - it never touches gross, deductions or net - so it is safe on the
        ``skip_recalculate`` path, where those are the waterfall's and must stay as written.
        """
        if self.is_earned_basis:
            # Priced by the calculation (rate x paid days); nothing to derive.
            earned_base = Decimal(str(self.earned_base_salary or 0))
        else:
            unearned = attendance_rules.unearned_amount(self.attendance_deductions)
            earned_base = max(Decimal('0'), Decimal(str(self.base_salary or 0)) - unearned)
            self.earned_base_salary = earned_base.quantize(Decimal('1'), rounding=ROUND_HALF_UP)
        self.earned_gross = max(
            Decimal('0'), earned_base + Decimal(str(self.total_allowances or 0)),
        ).quantize(Decimal('1'), rounding=ROUND_HALF_UP)

    def save(self, *args, **kwargs):
        if not kwargs.pop('skip_recalculate', False):
            self.recalculate_totals()
        self.calculate_earned_amounts()
        update_fields = kwargs.get('update_fields')
        if update_fields is not None:
            kwargs['update_fields'] = set(update_fields) | EARNED_AMOUNT_FIELDS
        snapshot_employee_on_insert(self)
        super().save(*args, **kwargs)

    PAYMENT_UNPAID = 'UNPAID'
    PAYMENT_PARTIAL = 'PARTIAL'
    PAYMENT_PAID = 'PAID'

    @property
    def paid_to_date(self):
        """
        How much of the net salary has been paid. The whole of it once ``is_paid``.

        Read from ``is_paid`` first rather than ``amount_paid`` alone, so a record marked
        paid by any route that predates the payment ledger still reads as paid in full.
        """
        if self.is_paid:
            return Decimal(self.net_salary or 0)
        return Decimal(self.amount_paid or 0)

    @property
    def outstanding(self):
        """What is still to be paid of this record's net salary. Never negative."""
        remaining = Decimal(self.net_salary or 0) - self.paid_to_date
        return remaining if remaining > 0 else Decimal('0.00')

    @property
    def payment_status(self):
        """UNPAID, PARTIAL or PAID — how far disbursement has got, ignoring any hold."""
        if self.is_paid:
            return self.PAYMENT_PAID
        if Decimal(self.amount_paid or 0) > 0:
            return self.PAYMENT_PARTIAL
        return self.PAYMENT_UNPAID

    def __str__(self):
        return f"{self.employee.employee_id} - {self.payroll_run.run_name}"


class PayrollRecordPayment(models.Model):
    """
    One payment against one payroll record: this employee's share of one disbursement batch.

    Before partial disbursement a record was paid once, in full, so the payment could live
    on the record itself (``payment_date``, ``payment_method``, ``disbursement_batch_seq``).
    Paying a salary in parts needs somewhere to say *each* part — how much, when, how, and
    on which voucher — so this is that ledger. A record paid in one go has exactly one row.

    Keyed on the run and the employee as well as the record, with the record link nullable.
    A rejected run is reversed and recalculated, and recalculation deletes and rebuilds the
    records; the history of what was paid and then reversed must survive that, and a plain
    cascade from the record would take it with it.

    ``batch_seq`` is the batch key ERP keyed the voucher on, so ``(payroll_run, batch_seq)``
    reaches the ``ERPVoucherReference`` exactly as the record's own field does.
    """

    STATUS_POSTED = 'POSTED'
    STATUS_REVERSED = 'REVERSED'
    STATUS_CHOICES = [
        (STATUS_POSTED, 'Posted'),
        (STATUS_REVERSED, 'Reversed'),
    ]

    payroll_run = models.ForeignKey(
        PayrollRun, on_delete=models.CASCADE, related_name='record_payments')
    employee = models.ForeignKey(
        EmployeeBasicInformation, on_delete=models.CASCADE,
        related_name='payroll_record_payments')
    payroll_record = models.ForeignKey(
        PayrollRecord, on_delete=models.SET_NULL, null=True, blank=True,
        related_name='payments')

    #: A record whose net salary is zero - every taka went to TDS, mess, a loan or an
    #: advance recovery - is paid by those deductions, not by cash. It is settled with a
    #: zero payment under this method so the run can reach PAID; no ERP voucher is raised.
    METHOD_SETTLED = 'SETTLED'

    amount = models.DecimalField(max_digits=15, decimal_places=2)
    payment_date = models.DateField()
    payment_method = models.CharField(max_length=20, blank=True, default='')
    paid_from_account_id = models.CharField(max_length=64, blank=True, default='')
    batch_seq = models.CharField(max_length=32, blank=True, default='')
    # The letter this part was paid under, when it was. SET_NULL: cancelling or deleting an
    # advice must not erase the record that money moved.
    bank_advice = models.ForeignKey(
        'BankAdvice', on_delete=models.SET_NULL, null=True, blank=True,
        related_name='record_payments')
    # True on the payment that completed the record. Partial payments before it are False.
    is_final = models.BooleanField(default=False)

    status = models.CharField(max_length=10, choices=STATUS_CHOICES, default=STATUS_POSTED)
    paid_by = models.ForeignKey(
        EmployeeBasicInformation, on_delete=models.SET_NULL, null=True, blank=True,
        related_name='+')
    reversed_at = models.DateTimeField(null=True, blank=True)
    #: True for rows written by the backfill for payments made before this ledger existed.
    is_backfilled = models.BooleanField(default=False)

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = 'Payroll Record Payment'
        verbose_name_plural = 'Payroll Record Payments'
        ordering = ['payroll_run', 'employee', 'created_at']
        indexes = [
            models.Index(fields=['payroll_run', 'batch_seq']),
            models.Index(fields=['payroll_run', 'employee']),
        ]

    def __str__(self):
        return f"{self.employee_id} {self.amount} on {self.payment_date} ({self.status})"


class PayrollRecordHold(models.Model):
    """
    HR has stopped one employee's salary in one payroll run from being paid.

    The salary is still calculated, accrued and shown; only disbursement is refused, until
    somebody allowed to release it does so with a note. Every hold and release is kept, so
    "why was this person paid three weeks late?" has an answer with names and dates on it.

    Keyed on ``(payroll_run, employee)`` rather than the record for the same reason as
    :class:`PayrollRecordPayment`: recalculating a run deletes and rebuilds its records, and
    a hold placed while the run was being calculated must not quietly vanish with the old
    record. At most one ACTIVE hold per employee per run; the constraint makes that a
    database fact rather than a hope.
    """

    STATUS_ACTIVE = 'ACTIVE'
    STATUS_RELEASED = 'RELEASED'
    STATUS_CHOICES = [
        (STATUS_ACTIVE, 'Active'),
        (STATUS_RELEASED, 'Released'),
    ]

    CATEGORY_CHOICES = [
        ('DISCIPLINARY', 'Disciplinary action'),
        ('CLEARANCE_PENDING', 'Clearance pending'),
        ('DOCUMENTATION', 'Documentation pending'),
        ('ABSCONDING', 'Absconding / unreachable'),
        ('INVESTIGATION', 'Under investigation'),
        ('OTHER', 'Other'),
    ]

    payroll_run = models.ForeignKey(
        PayrollRun, on_delete=models.CASCADE, related_name='salary_holds')
    employee = models.ForeignKey(
        EmployeeBasicInformation, on_delete=models.CASCADE, related_name='salary_holds')
    payroll_record = models.ForeignKey(
        PayrollRecord, on_delete=models.SET_NULL, null=True, blank=True, related_name='holds')

    status = models.CharField(max_length=10, choices=STATUS_CHOICES, default=STATUS_ACTIVE)
    category = models.CharField(max_length=30, choices=CATEGORY_CHOICES, default='OTHER')
    reason = models.TextField()

    held_by = models.ForeignKey(
        EmployeeBasicInformation, on_delete=models.SET_NULL, null=True, blank=True,
        related_name='+')
    held_at = models.DateTimeField(default=timezone.now)
    released_by = models.ForeignKey(
        EmployeeBasicInformation, on_delete=models.SET_NULL, null=True, blank=True,
        related_name='+')
    released_at = models.DateTimeField(null=True, blank=True)
    release_note = models.TextField(blank=True, default='')

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = 'Payroll Salary Hold'
        verbose_name_plural = 'Payroll Salary Holds'
        ordering = ['-held_at']
        constraints = [
            models.UniqueConstraint(
                fields=['payroll_run', 'employee'],
                condition=Q(status='ACTIVE'),
                name='one_active_salary_hold_per_run_employee',
            ),
        ]
        indexes = [
            models.Index(fields=['payroll_run', 'status']),
        ]

    def __str__(self):
        return f"Hold {self.employee_id} in run {self.payroll_run_id} ({self.status})"


class LoanRepayment(models.Model):
    """Loan repayment records"""
    SOURCE_PAYROLL = 'PAYROLL'
    SOURCE_SETTLEMENT = 'SETTLEMENT'
    # Typed in by hand, in the admin or on the old Loan Repayments page. No voucher.
    SOURCE_MANUAL = 'MANUAL'
    SOURCE_CHOICES = [
        (SOURCE_PAYROLL, 'Payroll'),
        (SOURCE_SETTLEMENT, 'Settlement'),
        (SOURCE_MANUAL, 'Manual'),
    ]

    loan = models.ForeignKey(EmployeeLoan, on_delete=models.CASCADE, related_name='repayments')
    pay_period = models.ForeignKey(PayPeriod, on_delete=models.SET_NULL, null=True, blank=True)
    payroll_record = models.ForeignKey(PayrollRecord, on_delete=models.CASCADE, null=True, blank=True)
    
    repayment_date = models.DateField()
    amount_paid = models.DecimalField(max_digits=15, decimal_places=2, validators=[MinValueValidator(0)])
    
    principal_amount = models.DecimalField(max_digits=15, decimal_places=2, validators=[MinValueValidator(0)])
    interest_amount = models.DecimalField(max_digits=15, decimal_places=2, default=0, validators=[MinValueValidator(0)]) # type: ignore
    source = models.CharField(max_length=12, choices=SOURCE_CHOICES, default=SOURCE_MANUAL, db_index=True)
    
    remarks = models.TextField(blank=True)
    
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    
    class Meta:
        verbose_name = "Loan Repayment"
        verbose_name_plural = "Loan Repayments"
        ordering = ['-repayment_date']
    
    def __str__(self):
        return f"{self.loan.employee.employee_id} - {self.repayment_date} - {self.amount_paid}"


class LoanSettlement(models.Model):
    """
    A request to pay off all or part of a loan outside payroll.

    Approved through ERP's signatory engine like a loan is, but **approval moves nothing**:
    the balance falls and the voucher is raised only when Finance confirms money has
    arrived, which is what a :class:`LoanSettlementReceipt` records. One settlement may be
    met by several receipts. Payroll keeps deducting in the meantime, so what is still owed
    is always worked out on the day money arrives rather than trusted from the request.
    """

    TYPE_FULL = 'FULL'
    TYPE_PARTIAL = 'PARTIAL'
    TYPE_CHOICES = [
        (TYPE_FULL, 'Settle in Full'),
        (TYPE_PARTIAL, 'Part Payment'),
    ]

    STATUS_DRAFT = 'DRAFT'
    STATUS_PENDING = 'PENDING'
    STATUS_APPROVED = 'APPROVED'
    STATUS_PARTIALLY_RECEIVED = 'PARTIALLY_RECEIVED'
    STATUS_COMPLETED = 'COMPLETED'
    STATUS_REJECTED = 'REJECTED'
    STATUS_CANCELLED = 'CANCELLED'
    STATUS_CHOICES = [
        (STATUS_DRAFT, 'Draft'),
        (STATUS_PENDING, 'Pending Approval'),
        (STATUS_APPROVED, 'Awaiting Payment'),
        (STATUS_PARTIALLY_RECEIVED, 'Partly Received'),
        (STATUS_COMPLETED, 'Completed'),
        (STATUS_REJECTED, 'Rejected'),
        (STATUS_CANCELLED, 'Cancelled'),
    ]
    #: Still in play. A loan may have only one of these at a time.
    OPEN_STATUSES = (STATUS_DRAFT, STATUS_PENDING, STATUS_APPROVED, STATUS_PARTIALLY_RECEIVED)
    #: Finance may record money against these.
    RECEIVABLE_STATUSES = (STATUS_APPROVED, STATUS_PARTIALLY_RECEIVED)

    # What a part payment does to the installments that are left.
    FINISH_SOONER = 'FINISH_SOONER'
    PAY_LESS = 'PAY_LESS'
    RESCHEDULE_CHOICES = [
        (FINISH_SOONER, 'Finish sooner, same installment'),
        (PAY_LESS, 'Same end date, smaller installment'),
    ]

    PAYMENT_METHOD_CHOICES = [
        ('BANK', 'Bank Transfer'),
        ('CASH', 'Cash'),
        ('CHEQUE', 'Cheque'),
    ]

    loan = models.ForeignKey(EmployeeLoan, on_delete=models.CASCADE, related_name='settlements')
    settlement_type = models.CharField(max_length=10, choices=TYPE_CHOICES, default=TYPE_FULL)
    # What was asked for. For FULL this is the payoff quoted at submission, for the record:
    # what is collected is the payoff on the day the money arrives.
    amount = models.DecimalField(max_digits=15, decimal_places=2, default=0,
                                 validators=[MinValueValidator(0)])
    settlement_date = models.DateField(help_text='When the employee intends to pay')
    preferred_payment_method = models.CharField(
        max_length=10, choices=PAYMENT_METHOD_CHOICES, blank=True, default='')
    reschedule_option = models.CharField(
        max_length=20, choices=RESCHEDULE_CHOICES, default=FINISH_SOONER)

    # The company's method when this was submitted, so a later change of policy does not
    # re-price a settlement already approved.
    interest_method = models.CharField(
        max_length=20, choices=LoanSettings.SETTLEMENT_INTEREST_CHOICES,
        default=LoanSettings.INTEREST_ACCRUED)
    waive_interest = models.BooleanField(default=False)
    waiver_reason = models.TextField(blank=True, default='')

    reason = models.TextField(blank=True, default='')
    remarks = models.TextField(blank=True, default='')
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default=STATUS_DRAFT)

    # Sums of the live receipts, kept here so lists do not have to aggregate.
    amount_received = models.DecimalField(max_digits=15, decimal_places=2, default=0)
    principal_received = models.DecimalField(max_digits=15, decimal_places=2, default=0)
    interest_received = models.DecimalField(max_digits=15, decimal_places=2, default=0)

    # Closed with less than was asked for: the rest stays with payroll.
    closed_short = models.BooleanField(default=False)
    close_reason = models.TextField(blank=True, default='')
    closed_at = models.DateTimeField(null=True, blank=True)
    closed_by = models.ForeignKey(EmployeeBasicInformation, on_delete=models.SET_NULL,
                                  null=True, blank=True, related_name='+')
    # Set when payroll cleared the loan first and that closed this. Holds the status it was
    # closed from, so reversing the payroll run can put it back.
    auto_closed_from = models.CharField(max_length=20, blank=True, default='')

    approved_by = models.ForeignKey(EmployeeBasicInformation, on_delete=models.SET_NULL,
                                    null=True, blank=True, related_name='+')
    approved_at = models.DateTimeField(null=True, blank=True)
    submitted_at = models.DateTimeField(null=True, blank=True)
    created_by = models.ForeignKey(EmployeeBasicInformation, on_delete=models.SET_NULL,
                                   null=True, blank=True, related_name='loan_settlements_created')
    updated_by = models.ForeignKey(EmployeeBasicInformation, on_delete=models.SET_NULL,
                                   null=True, blank=True, related_name='+')
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = 'Loan Settlement'
        verbose_name_plural = 'Loan Settlements'
        ordering = ['-created_at', '-pk']
        indexes = [models.Index(fields=['status', 'settlement_date'])]
        constraints = [
            models.UniqueConstraint(
                fields=['loan'],
                condition=models.Q(status__in=[
                    'DRAFT', 'PENDING', 'APPROVED', 'PARTIALLY_RECEIVED']),
                name='uniq_open_settlement_per_loan',
            ),
        ]

    def __str__(self):
        return f'Settlement #{self.pk} of loan {self.loan_id} ({self.status})'

    @property
    def employee(self):
        return self.loan.employee

    @property
    def is_full(self):
        return self.settlement_type == self.TYPE_FULL


class LoanSettlementReceipt(models.Model):
    """
    Money that arrived against a settlement: the balance, the schedule and the ledger all
    moved when this was written.

    Never edited. A wrong or bounced payment is voided, which reverses the voucher and puts
    everything back from what is recorded here.
    """

    STATUS_RECEIVED = 'RECEIVED'
    STATUS_VOIDED = 'VOIDED'
    STATUS_CHOICES = [(STATUS_RECEIVED, 'Received'), (STATUS_VOIDED, 'Voided')]

    settlement = models.ForeignKey(LoanSettlement, on_delete=models.PROTECT, related_name='receipts')
    # Gone once voided, so every report that sums repayments is right without knowing about
    # settlements. This row is what remembers it.
    repayment = models.OneToOneField(LoanRepayment, on_delete=models.SET_NULL,
                                     null=True, blank=True, related_name='settlement_receipt')

    amount = models.DecimalField(max_digits=15, decimal_places=2, validators=[MinValueValidator(0)])
    principal_amount = models.DecimalField(max_digits=15, decimal_places=2, default=0)
    interest_amount = models.DecimalField(max_digits=15, decimal_places=2, default=0)
    receipt_date = models.DateField()

    payment_method = models.CharField(max_length=10, choices=LoanSettlement.PAYMENT_METHOD_CHOICES)
    erp_bank_account_id = models.CharField(max_length=64, blank=True, default='')
    erp_cash_account_id = models.CharField(max_length=64, blank=True, default='')
    erp_cost_center_id = models.CharField(max_length=64, blank=True, default='')
    cheque_number = models.CharField(max_length=50, blank=True, default='')
    reference_no = models.CharField(max_length=100, blank=True, default='')
    remarks = models.TextField(blank=True, default='')
    erp_bank_transaction_id = models.CharField(max_length=64, blank=True, default='')

    status = models.CharField(max_length=10, choices=STATUS_CHOICES, default=STATUS_RECEIVED)

    # What this receipt changed, so a void can undo exactly that.
    arrears_applied = models.JSONField(default=list, blank=True)
    schedule_change = models.JSONField(default=dict, blank=True)
    previous_installment = models.DecimalField(max_digits=15, decimal_places=2, null=True, blank=True)
    new_installment = models.DecimalField(max_digits=15, decimal_places=2, null=True, blank=True)

    received_by = models.ForeignKey(EmployeeBasicInformation, on_delete=models.SET_NULL,
                                    null=True, blank=True, related_name='+')
    void_reason = models.TextField(blank=True, default='')
    voided_by = models.ForeignKey(EmployeeBasicInformation, on_delete=models.SET_NULL,
                                  null=True, blank=True, related_name='+')
    voided_at = models.DateTimeField(null=True, blank=True)
    # Raised by ``backfill_loan_settlement_vouchers`` for a repayment recorded by hand before
    # settlements existed. Its balance had already moved, so voiding it is refused.
    is_legacy_backfill = models.BooleanField(default=False)

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = 'Loan Settlement Receipt'
        verbose_name_plural = 'Loan Settlement Receipts'
        ordering = ['-pk']

    def __str__(self):
        return f'Receipt #{self.pk} of {self.amount} on settlement {self.settlement_id}'


def loan_settlement_attachment_path(instance, filename):
    loan = instance.settlement.loan
    return (f'loan_settlement/{loan.employee.employee_company_id}/'
            f'{instance.settlement_id}/{filename}')


class LoanSettlementAttachment(models.Model):
    """Proof of payment: a deposit slip, a transfer screenshot, a cheque copy."""

    ALLOWED_EXTENSIONS = ['pdf', 'jpg', 'jpeg', 'png']
    MAX_BYTES = 10 * 1024 * 1024
    MAX_FILES = 10

    settlement = models.ForeignKey(LoanSettlement, on_delete=models.CASCADE, related_name='attachments')
    file = models.FileField(
        upload_to=loan_settlement_attachment_path, max_length=255,
        validators=[FileExtensionValidator(allowed_extensions=ALLOWED_EXTENSIONS)])
    original_filename = models.CharField(max_length=255)
    file_size = models.PositiveBigIntegerField(default=0)
    uploaded_by = models.ForeignKey(EmployeeBasicInformation, on_delete=models.SET_NULL,
                                    null=True, blank=True, related_name='+')
    uploaded_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = 'Loan Settlement Attachment'
        verbose_name_plural = 'Loan Settlement Attachments'
        ordering = ['uploaded_at', 'pk']

    def __str__(self):
        return f'{self.original_filename} on settlement {self.settlement_id}'


class PayrollLineItemSystemGenerated(models.Model):
    """Detailed line items for payroll records"""
    LINE_ITEM_TYPE_CHOICES = [
        ('ALLOWANCE', 'Allowance'),
        ('DEDUCTION', 'Deduction'),
        ('OVERTIME', 'Overtime'),
        ('BONUS', 'Bonus'),
        ('LOAN', 'Loan Repayment'),
        ('ADVANCE', 'Advance Recovery'),
        ('TAX', 'Tax'),
        ('OTHER', 'Other'),
    ]
    
    payroll_record = models.ForeignKey(PayrollRecordSystemGenerated, on_delete=models.CASCADE, related_name='line_items_system_generated')
    
    line_item_type = models.CharField(max_length=1000, choices=LINE_ITEM_TYPE_CHOICES)
    description = models.CharField(max_length=2000)
    
    amount = models.DecimalField(max_digits=15, decimal_places=2)
    
    # References to related objects
    allowance_type = models.ForeignKey(AllowanceType, on_delete=models.SET_NULL, null=True, blank=True)
    deduction_type = models.ForeignKey(DeductionType, on_delete=models.SET_NULL, null=True, blank=True)
    overtime_record = models.ForeignKey(OvertimeRecord, on_delete=models.SET_NULL, null=True, blank=True)
    bonus_record = models.ForeignKey(BonusRecord, on_delete=models.SET_NULL, null=True, blank=True)
    loan = models.ForeignKey(EmployeeLoan, on_delete=models.SET_NULL, null=True, blank=True)
    advance = models.ForeignKey(SalaryAdvance, on_delete=models.SET_NULL, null=True, blank=True)

    explanation = models.CharField(max_length=2000,null=True,blank=True,help_text="Additional details about this line item")
    formula = models.CharField(max_length=2000,null=True,blank=True,help_text="Formula used to calculate this line item")
    
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    
    class Meta:
        verbose_name = "Payroll Line Item System Generated"
        verbose_name_plural = "Payroll Line Items"
        ordering = ['line_item_type', 'description']
    
    def __str__(self):
        return f"{self.payroll_record.employee.employee_id} - {self.description} - {self.amount}"

class PayrollLineItem(models.Model):
    """Detailed line items for payroll records"""
    LINE_ITEM_TYPE_CHOICES = [
        ('ALLOWANCE', 'Allowance'),
        ('DEDUCTION', 'Deduction'),
        ('OVERTIME', 'Overtime'),
        ('BONUS', 'Bonus'),
        ('LOAN', 'Loan Repayment'),
        ('ADVANCE', 'Advance Recovery'),
        ('TAX', 'Tax'),
        ('OTHER', 'Other'),
    ]
    
    payroll_record = models.ForeignKey(PayrollRecord, on_delete=models.CASCADE, related_name='line_items')
    
    line_item_type = models.CharField(max_length=1000, choices=LINE_ITEM_TYPE_CHOICES)
    description = models.CharField(max_length=2000)
    
    amount = models.DecimalField(max_digits=15, decimal_places=2)
    
    # References to related objects
    allowance_type = models.ForeignKey(AllowanceType, on_delete=models.SET_NULL, null=True, blank=True)
    deduction_type = models.ForeignKey(DeductionType, on_delete=models.SET_NULL, null=True, blank=True)
    overtime_record = models.ForeignKey(OvertimeRecord, on_delete=models.SET_NULL, null=True, blank=True)
    bonus_record = models.ForeignKey(BonusRecord, on_delete=models.SET_NULL, null=True, blank=True)
    loan = models.ForeignKey(EmployeeLoan, on_delete=models.SET_NULL, null=True, blank=True)
    advance = models.ForeignKey(SalaryAdvance, on_delete=models.SET_NULL, null=True, blank=True)

    explanation = models.CharField(max_length=2000,null=True,blank=True,help_text="Additional details about this line item")
    formula = models.CharField(max_length=2000,null=True,blank=True,help_text="Formula used to calculate this line item")
    
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    
    class Meta:
        verbose_name = "Payroll Line Item"
        verbose_name_plural = "Payroll Line Items"
        ordering = ['line_item_type', 'description']
    
    def __str__(self):
        return f"{self.payroll_record.employee.employee_id} - {self.description} - {self.amount}"
    
class AdvanceRecovery(models.Model):
    """Salary advance recovery records"""
    advance = models.ForeignKey(SalaryAdvance, on_delete=models.CASCADE, related_name='recoveries')
    pay_period = models.ForeignKey(PayPeriod, on_delete=models.SET_NULL, null=True, blank=True)
    payroll_record = models.ForeignKey(PayrollRecord, on_delete=models.CASCADE, null=True, blank=True)
    
    recovery_date = models.DateField()
    amount_recovered = models.DecimalField(max_digits=15, decimal_places=2, validators=[MinValueValidator(0)])
    
    remarks = models.TextField(blank=True)
    
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    
    class Meta:
        verbose_name = "Advance Recovery"
        verbose_name_plural = "Advance Recoveries"
        ordering = ['-recovery_date']
    
    def __str__(self):
        return f"{self.advance.employee.employee_id} - {self.recovery_date} - {self.amount_recovered}"

class PaymentMethod(models.Model):
    """Payment methods for employee salaries"""
    class MethodType(models.TextChoices):
        BANK        = "BANK",  "Bank Transfer"
        CASH        = "CASH",  "Cash"
        CHEQUE      = "CHEQUE","Cheque"
        MOBILE      = "MOBILE","Mobile Money"
        E_WALLET    = "EWALLET","Digital Wallet"
        OTHER       = "OTHER", "Other"
    
    employee       = models.ForeignKey(EmployeeBasicInformation,on_delete=models.CASCADE,related_name="payment_methods")
    
    method_type=models.CharField(
        max_length=20,
        choices=MethodType.choices,
        default=MethodType.BANK,
        help_text="Method of payment for salary"
    )
    credentials = models.JSONField(default=dict, blank=True,help_text="Store method-specific fields as JSON")
    
    is_primary     = models.BooleanField(default=True if MethodType.BANK else False, help_text="Whether this is the primary payment method for the employee")
    is_active      = models.BooleanField(default=True)
    created_at     = models.DateTimeField(auto_now_add=True)
    updated_at     = models.DateTimeField(auto_now=True)
    
    class Meta:
        #unique_together = [("employee", "is_primary")]
        ordering        = ["-is_primary", "method_type"]
    
    def clean(self):
        super().clean()

        # define required keys per type
        mapping = {
          self.MethodType.BANK:     {"bank_name","branch_name","account_number","routing_number","swift_code"},
          self.MethodType.MOBILE:   {"mobile_number","mobile_money_provider"},
          self.MethodType.CHEQUE:   {"cheque_number","bank_name"},
          self.MethodType.E_WALLET: {"wallet_id","provider_name"},
          # CASH and OTHER: no required keys
        }
        required = mapping.get(self.method_type, set()) # type: ignore
        provided = set(self.credentials.keys())

        missing = required - provided
        if missing:
            raise ValidationError({
              "credentials":
                f"For {self.get_method_type_display()}, you must provide: {', '.join(sorted(missing))}" # type: ignore
            })

    def save(self, *args, **kwargs):
        # auto-demote any existing primary for this employee
        if self.is_primary:
            (PaymentMethod.objects
             .filter(employee=self.employee, is_primary=True)
             .exclude(pk=self.pk)
             .update(is_primary=False))
        return super().save(*args, **kwargs)

    def __str__(self):
        return f"{self.employee.employee_id} → {self.get_method_type_display()}" # type: ignore
    
class PayrollSignatoryLayer(models.Model):

    company = models.ForeignKey(Company, on_delete=models.CASCADE, related_name='payroll_signatory_layers')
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
        
        if PayrollSignatoryLayer.objects.filter(
            company=self.company,
            signatory_layer=self.signatory_layer
        ).exclude(pk=self.pk).exists():
            raise ValidationError(
                f"A signatory layer with number {self.signatory_layer} already exists for this company."
            )
        
        existing_layers = PayrollSignatoryLayer.objects.filter(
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
                existing_layers = PayrollSignatoryLayer.objects.filter(
                    company=self.company,
                    signatory=employee
                ).exclude(pk=self.pk)
                
                if existing_layers.exists():
                    raise ValidationError(
                        f"Employee {employee} is already assigned to another signatory layer for this company."
                    )
                
    def validate_employees_not_in_other_layers(self, employees):

        for employee in employees:
            existing_layers = PayrollSignatoryLayer.objects.filter(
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
        lowest_layer = PayrollSignatoryLayer.objects.filter(company=self.company).order_by('signatory_layer').first()
        return lowest_layer
    
    def _get_highest_layer(self):
        highest_layer = PayrollSignatoryLayer.objects.filter(company=self.company).order_by('-signatory_layer').first()
        return highest_layer

    @staticmethod
    def get_employee_signatory_layers(employee, company):
        return PayrollSignatoryLayer.objects.filter(company=company,signatory__in=[employee])
    
    @staticmethod
    def is_employee_in_highest_layer(employee, company):
        highest_layer = PayrollSignatoryLayer.objects.filter(company=company).order_by('-signatory_layer').first()
        if highest_layer:
            return highest_layer.signatory.filter(employee_id=employee.employee_id).exists()
        return False

    class Meta:
        verbose_name = "Payroll Signatory Layer"
        verbose_name_plural = "Payroll Signatory Layers"
        ordering = ['company', 'signatory_layer']

class PayrollSignatoryApprovalLayer(models.Model):

    APPROVAL_STATUS_CHOICES = [
        ('Pending', 'Pending'),
        ('Approved', 'Approved'),
        ('Rejected', 'Rejected')
    ]

    payroll_run = models.ForeignKey(PayrollRun, on_delete=models.CASCADE, related_name='approval_layers')
    signatory = models.ForeignKey(PayrollSignatoryLayer, on_delete=models.CASCADE)
    status = models.CharField(max_length=50, default='Pending', choices=APPROVAL_STATUS_CHOICES)
    comments = models.JSONField(default=dict,blank=True,help_text="Store method-specific fields as JSON")

    action_by = models.ForeignKey(EmployeeBasicInformation,null=True,blank=True,on_delete=models.SET_NULL)

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    def __str__(self):
        return f"Approval Layer for {self.payroll_run} - {self.signatory}"
    
    @staticmethod
    def get_current_approval_layer(payroll_run):
        return PayrollSignatoryApprovalLayer.objects.filter(payroll_run=payroll_run, status='Pending').order_by('signatory__signatory_layer').first()
    
    @staticmethod
    def get_current_approval_layer_people(payroll_run):
        current_layer = PayrollSignatoryApprovalLayer.get_current_approval_layer(payroll_run)
        if current_layer:
            return current_layer.signatory.signatory.all()
        return EmployeeBasicInformation.objects.none()
    
    def is_previous_layer_approved(self):
    
        current_layer_number = self.signatory.signatory_layer
        
        # Get the previous layer (one level lower)
        previous_layer_number = current_layer_number - 1
        
        if previous_layer_number < 1:
            # No previous layer exists, so return True
            return True
        
        try:
            previous_approval_layer = PayrollSignatoryApprovalLayer.objects.get(
                payroll_run=self.payroll_run,
                signatory__signatory_layer=previous_layer_number
            )
            return previous_approval_layer.status == 'Approved'
        except PayrollSignatoryApprovalLayer.DoesNotExist:
            return True
        
class OutstandingDeductionsSystemGenerated(models.Model):

    employee = models.ForeignKey(EmployeeBasicInformation,on_delete=models.CASCADE)
    payroll_run = models.ForeignKey(PayrollRun,on_delete=models.CASCADE)
    payroll_record = models.ForeignKey(PayrollRecordSystemGenerated,on_delete=models.CASCADE)

    total_outstanding =  models.DecimalField(max_digits=15, decimal_places=2, default=0)
    outstanding = models.JSONField(default=dict,null=True,blank=True)
    outstanding_sources = models.JSONField(
        default=dict, null=True, blank=True,
        help_text="Which advance or loan each carried amount came out of. See "
                  "OutstandingDeductions.outstanding_sources.")
    outstanding_families = models.JSONField(
        default=dict, null=True, blank=True,
        help_text="The deduction family each carried key was raised from. See "
                  "OutstandingDeductions.outstanding_families.")
    payment_history = models.JSONField(default=list,null=True,blank=True)

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = 'Outstanding Deduction System Generated'

class OutstandingDeductions(models.Model):

    employee = models.ForeignKey(EmployeeBasicInformation,on_delete=models.CASCADE)
    payroll_run = models.ForeignKey(PayrollRun,on_delete=models.CASCADE)
    payroll_record = models.ForeignKey(PayrollRecord,on_delete=models.CASCADE)

    total_outstanding =  models.DecimalField(max_digits=15, decimal_places=2, default=0)
    outstanding = models.JSONField(default=dict,null=True,blank=True)
    #: ``{"Outstanding Advance Recovery": [{"source_type": "ADVANCE", "source_id": 59,
    #:   "amount": 5000.0}]}`` — which recorded balance each carried amount came out of.
    #:
    #: An arrear against a salary advance or a loan is the *same debt* as the balance still
    #: sitting on that advance, and this is what says so. Without it the two ledgers could
    #: not be reconciled and were not: the balance only moves at approval and only for a
    #: deduction that was collected, so a shortfall stayed in ``remaining_balance`` as well
    #: as in ``outstanding`` here, and the next run billed a fresh installment for money it
    #: was already owed as arrears. The employee then paid it twice whenever the salary
    #: could cover both, and the arrears half was invisible because it arrived in the
    #: current month's "Advance Recovery" column.
    #:
    #: Keys mirror ``outstanding``. Only keys with a balance behind them appear — mess
    #: fooding and tax arrears have no source, because this row *is* their ledger. Rows
    #: written before this field existed have ``{}`` and behave as they always did.
    outstanding_sources = models.JSONField(default=dict, null=True, blank=True)
    #: ``{"Outstanding Mess Fooding": "MESS"}`` — the deduction family each carried key was
    #: raised from (``calculation.families``). The v2 waterfall collects an arrear in its own
    #: family's slot, so it has to know the family without guessing from the name. Rows
    #: written before this field existed are classified by ``families.family_for_arrears_key``.
    outstanding_families = models.JSONField(default=dict, null=True, blank=True)
    payment_history = models.JSONField(default=list,null=True,blank=True)

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = 'Outstanding Deduction'

class TaxDetails(models.Model):

    payroll_run = models.ForeignKey(PayrollRun,on_delete=models.CASCADE)
    employee = models.ForeignKey(EmployeeBasicInformation,on_delete=models.CASCADE)
    tax_details = models.JSONField(default=list,null=True,blank=True)

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = 'Tax Details'

class SalaryAdvanceSignatoryLayer(models.Model):

    company = models.ForeignKey(Company, on_delete=models.CASCADE, related_name='employee_salary_advance_signatory_layers')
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
        
        if SalaryAdvanceSignatoryLayer.objects.filter(
            company=self.company,
            signatory_layer=self.signatory_layer
        ).exclude(pk=self.pk).exists():
            raise ValidationError(
                f"A signatory layer with number {self.signatory_layer} already exists for this company."
            )
        
        existing_layers = SalaryAdvanceSignatoryLayer.objects.filter(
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
                existing_layers = SalaryAdvanceSignatoryLayer.objects.filter(
                    company=self.company,
                    signatory=employee
                ).exclude(pk=self.pk)
                
                if existing_layers.exists():
                    raise ValidationError(
                        f"Employee {employee} is already assigned to another signatory layer for this company."
                    )
                
    def validate_employees_not_in_other_layers(self, employees):

        for employee in employees:
            existing_layers = SalaryAdvanceSignatoryLayer.objects.filter(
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
        lowest_layer = SalaryAdvanceSignatoryLayer.objects.filter(company=self.company).order_by('signatory_layer').first()
        return lowest_layer
    
    def _get_highest_layer(self):
        highest_layer = SalaryAdvanceSignatoryLayer.objects.filter(company=self.company).order_by('-signatory_layer').first()
        return highest_layer

    @staticmethod
    def get_employee_signatory_layers(employee, company):
        return SalaryAdvanceSignatoryLayer.objects.filter(company=company,signatory__in=[employee])
    
    @staticmethod
    def is_employee_in_highest_layer(employee, company):
        highest_layer = SalaryAdvanceSignatoryLayer.objects.filter(company=company).order_by('-signatory_layer').first()
        if highest_layer:
            return highest_layer.signatory.filter(employee_id=employee.employee_id).exists()
        return False

    class Meta:
        verbose_name = "Salary Advance Signatory Layer"
        verbose_name_plural = "Salary Advance Signatory Layers"
        ordering = ['company', 'signatory_layer']

class SalaryAdvanceSignatoryApprovalLayer(models.Model):

    APPROVAL_STATUS_CHOICES = [
        ('Pending', 'Pending'),
        ('Approved', 'Approved'),
        ('Rejected', 'Rejected'),
        ('Bypassed','Bypassed')
    ]

    LAYER_TYPE_CHOICES = [
        ('LINE_MANAGER', 'Line Manager'),
        ('DEPARTMENT_HEAD', 'Department Head'),
        ('SIGNATORY', 'Signatory'),
    ]

    salary_advance = models.ForeignKey(SalaryAdvance, on_delete=models.CASCADE, related_name='approval_layers')
    signatory = models.ForeignKey(SalaryAdvanceSignatoryLayer, on_delete=models.CASCADE, null=True, blank=True)
    line_manager_lead = models.ForeignKey(EmployeeBasicInformation, on_delete=models.SET_NULL, null=True, blank=True, related_name='line_manager_approval_layers')
    department_lead = models.ForeignKey(EmployeeBasicInformation, on_delete=models.SET_NULL, null=True, blank=True, related_name='department_lead_approval_layers')
    
    layer_type = models.CharField(max_length=20, choices=LAYER_TYPE_CHOICES, default='SIGNATORY')
    layer_order = models.IntegerField(default=0)
    
    status = models.CharField(max_length=50, default='Pending', choices=APPROVAL_STATUS_CHOICES)
    comments = models.JSONField(default=dict, blank=True, help_text="Store method-specific fields as JSON")

    action_by = models.ForeignKey(EmployeeBasicInformation, null=True, blank=True, on_delete=models.DO_NOTHING, related_name='salary_advance_actions')

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    def __str__(self):
        if self.layer_type == 'LINE_MANAGER':
            return f"Approval Layer for {self.salary_advance.employee.employee_full_name()}({self.salary_advance.employee.employee_id}) - Line Manager: {self.line_manager_lead}"
        elif self.layer_type == 'DEPARTMENT_HEAD':
            return f"Approval Layer for {self.salary_advance.employee.employee_full_name()}({self.salary_advance.employee.employee_id}) - Dept Head: {self.department_lead}"
        return f"Approval Layer for {self.salary_advance.employee.employee_full_name()}({self.salary_advance.employee.employee_id}) - {self.signatory}"
    
    @staticmethod
    def get_current_approval_layer(salary_advance):
        return SalaryAdvanceSignatoryApprovalLayer.objects.filter(
            salary_advance=salary_advance, 
            status='Pending'
        ).order_by('layer_order', 'pk').first()
    
    @staticmethod
    def get_current_approval_layer_people(salary_advance):
        current_layers = SalaryAdvanceSignatoryApprovalLayer.objects.filter(
            salary_advance=salary_advance, 
            status='Pending'
        ).order_by('layer_order', 'pk')
        
        if not current_layers.exists():
            return EmployeeBasicInformation.objects.none()
        
        first_layer = current_layers.first()
        current_order = first_layer.layer_order
        current_type = first_layer.layer_type
        
        same_level_layers = current_layers.filter(layer_order=current_order, layer_type=current_type)
        
        if current_type == 'LINE_MANAGER':
            employee_ids = same_level_layers.exclude(
                line_manager_lead__isnull=True
            ).values_list('line_manager_lead', flat=True)
            return EmployeeBasicInformation.objects.filter(pk__in=employee_ids)
        elif current_type == 'DEPARTMENT_HEAD':
            employee_ids = same_level_layers.exclude(
                department_lead__isnull=True
            ).values_list('department_lead', flat=True)
            return EmployeeBasicInformation.objects.filter(pk__in=employee_ids)
        else:
            if first_layer.signatory:
                return first_layer.signatory.signatory.all()
            return EmployeeBasicInformation.objects.none()
    
    @staticmethod
    def can_approve_or_reject(employee, salary_advance):
        current_layers = SalaryAdvanceSignatoryApprovalLayer.objects.filter(
            salary_advance=salary_advance, 
            status='Pending'
        ).order_by('layer_order', 'pk')
        
        if not current_layers.exists():
            return False
        
        first_layer = current_layers.first()
        current_order = first_layer.layer_order
        current_type = first_layer.layer_type
        
        if employee == salary_advance.employee:
            return False
        
        same_level_layers = current_layers.filter(layer_order=current_order, layer_type=current_type)
        
        if current_type == 'LINE_MANAGER':
            return same_level_layers.filter(line_manager_lead=employee).exists()
        elif current_type == 'DEPARTMENT_HEAD':
            return same_level_layers.filter(department_lead=employee).exists()
        else:
            for layer in same_level_layers:
                if layer.signatory and layer.signatory.signatory.filter(pk=employee.pk).exists():
                    return True
            return False
    
    def is_previous_layer_approved(self):
        if self.layer_order == 0:
            return True
        
        previous_layers = SalaryAdvanceSignatoryApprovalLayer.objects.filter(
            salary_advance=self.salary_advance,
            layer_order__lt=self.layer_order
        )
        
        if not previous_layers.exists():
            return True
        
        max_previous_order = previous_layers.aggregate(models.Max('layer_order'))['layer_order__max']
        previous_same_level = previous_layers.filter(layer_order=max_previous_order)
        
        return previous_same_level.filter(status='Approved').exists() or \
               not previous_same_level.filter(status='Pending').exists()
        
    @staticmethod
    def get_all_action_taken_employees(salary_advance):
        return EmployeeBasicInformation.objects.filter(
            salary_advance_actions__salary_advance=salary_advance
        ).exclude(
            salary_advance_actions__action_by=None
        ).distinct().order_by(
            'salary_advance_actions__layer_order'
        )
    
class LoanSignatoryLayer(models.Model):

    company = models.ForeignKey(Company, on_delete=models.CASCADE, related_name='employee_loan_signatory_layers')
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
        
        if LoanSignatoryLayer.objects.filter(
            company=self.company,
            signatory_layer=self.signatory_layer
        ).exclude(pk=self.pk).exists():
            raise ValidationError(
                f"A signatory layer with number {self.signatory_layer} already exists for this company."
            )
        
        existing_layers = LoanSignatoryLayer.objects.filter(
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
                existing_layers = LoanSignatoryLayer.objects.filter(
                    company=self.company,
                    signatory=employee
                ).exclude(pk=self.pk)
                
                if existing_layers.exists():
                    raise ValidationError(
                        f"Employee {employee} is already assigned to another signatory layer for this company."
                    )
                
    def validate_employees_not_in_other_layers(self, employees):

        for employee in employees:
            existing_layers = LoanSignatoryLayer.objects.filter(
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
        lowest_layer = LoanSignatoryLayer.objects.filter(company=self.company).order_by('signatory_layer').first()
        return lowest_layer
    
    def _get_highest_layer(self):
        highest_layer = LoanSignatoryLayer.objects.filter(company=self.company).order_by('-signatory_layer').first()
        return highest_layer

    @staticmethod
    def get_employee_signatory_layers(employee, company):
        return LoanSignatoryLayer.objects.filter(company=company,signatory__in=[employee])
    
    @staticmethod
    def is_employee_in_highest_layer(employee, company):
        highest_layer = LoanSignatoryLayer.objects.filter(company=company).order_by('-signatory_layer').first()
        if highest_layer:
            return highest_layer.signatory.filter(employee_id=employee.employee_id).exists()
        return False

    class Meta:
        verbose_name = "Loan Signatory Layer"
        verbose_name_plural = "Loan Signatory Layers"
        ordering = ['company', 'signatory_layer']

class LoanSignatoryApprovalLayer(models.Model):

    APPROVAL_STATUS_CHOICES = [
        ('Pending', 'Pending'),
        ('Approved', 'Approved'),
        ('Rejected', 'Rejected'),
        ('Bypassed','Bypassed')
    ]

    LAYER_TYPE_CHOICES = [
        ('LINE_MANAGER', 'Line Manager'),
        ('DEPARTMENT_HEAD', 'Department Head'),
        ('SIGNATORY', 'Signatory'),
    ]

    loan = models.ForeignKey(EmployeeLoan, on_delete=models.CASCADE, related_name='loan_approval_layers')
    signatory = models.ForeignKey(LoanSignatoryLayer, on_delete=models.CASCADE, null=True, blank=True)
    line_manager_lead = models.ForeignKey(EmployeeBasicInformation, on_delete=models.SET_NULL, null=True, blank=True, related_name='loan_line_manager_approval_layers')
    department_lead = models.ForeignKey(EmployeeBasicInformation, on_delete=models.SET_NULL, null=True, blank=True, related_name='loan_department_lead_approval_layers')
    
    layer_type = models.CharField(max_length=20, choices=LAYER_TYPE_CHOICES, default='SIGNATORY')
    layer_order = models.IntegerField(default=0)
    
    status = models.CharField(max_length=50, default='Pending', choices=APPROVAL_STATUS_CHOICES)
    comments = models.JSONField(default=dict, blank=True, help_text="Store method-specific fields as JSON")

    action_by = models.ForeignKey(EmployeeBasicInformation, null=True, blank=True, on_delete=models.DO_NOTHING, related_name='loan_actions')

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    def __str__(self):
        if self.layer_type == 'LINE_MANAGER':
            return f"Approval Layer for {self.loan.employee.employee_full_name()}({self.loan.employee.employee_id}) - Line Manager: {self.line_manager_lead}"
        elif self.layer_type == 'DEPARTMENT_HEAD':
            return f"Approval Layer for {self.loan.employee.employee_full_name()}({self.loan.employee.employee_id}) - Dept Head: {self.department_lead}"
        return f"Approval Layer for {self.loan.employee.employee_full_name()}({self.loan.employee.employee_id}) - {self.signatory}"
    
    @staticmethod
    def get_current_approval_layer(loan):
        return LoanSignatoryApprovalLayer.objects.filter(
            loan=loan, 
            status='Pending'
        ).order_by('layer_order', 'pk').first()
    
    @staticmethod
    def get_current_approval_layer_people(loan):
        current_layers = LoanSignatoryApprovalLayer.objects.filter(
            loan=loan, 
            status='Pending'
        ).order_by('layer_order', 'pk')
        
        if not current_layers.exists():
            return EmployeeBasicInformation.objects.none()
        
        first_layer = current_layers.first()
        current_order = first_layer.layer_order
        current_type = first_layer.layer_type
        
        same_level_layers = current_layers.filter(layer_order=current_order, layer_type=current_type)
        
        if current_type == 'LINE_MANAGER':
            employee_ids = same_level_layers.exclude(
                line_manager_lead__isnull=True
            ).values_list('line_manager_lead', flat=True)
            return EmployeeBasicInformation.objects.filter(pk__in=employee_ids)
        elif current_type == 'DEPARTMENT_HEAD':
            employee_ids = same_level_layers.exclude(
                department_lead__isnull=True
            ).values_list('department_lead', flat=True)
            return EmployeeBasicInformation.objects.filter(pk__in=employee_ids)
        else:
            if first_layer.signatory:
                return first_layer.signatory.signatory.all()
            return EmployeeBasicInformation.objects.none()
    
    @staticmethod
    def can_approve_or_reject(employee, loan):
        current_layers = LoanSignatoryApprovalLayer.objects.filter(
            loan=loan, 
            status='Pending'
        ).order_by('layer_order', 'pk')
        
        if not current_layers.exists():
            return False
        
        first_layer = current_layers.first()
        current_order = first_layer.layer_order
        current_type = first_layer.layer_type
        
        if employee == loan.employee:
            return False
        
        same_level_layers = current_layers.filter(layer_order=current_order, layer_type=current_type)
        
        if current_type == 'LINE_MANAGER':
            return same_level_layers.filter(line_manager_lead=employee).exists()
        elif current_type == 'DEPARTMENT_HEAD':
            return same_level_layers.filter(department_lead=employee).exists()
        else:
            for layer in same_level_layers:
                if layer.signatory and layer.signatory.signatory.filter(pk=employee.pk).exists():
                    return True
            return False
    
    def is_previous_layer_approved(self):
        if self.layer_order == 0:
            return True
        
        previous_layers = LoanSignatoryApprovalLayer.objects.filter(
            loan=self.loan,
            layer_order__lt=self.layer_order
        )
        
        if not previous_layers.exists():
            return True
        
        max_previous_order = previous_layers.aggregate(models.Max('layer_order'))['layer_order__max']
        previous_same_level = previous_layers.filter(layer_order=max_previous_order)
        
        return previous_same_level.filter(status='Approved').exists() or \
               not previous_same_level.filter(status='Pending').exists()
        
    @staticmethod
    def get_all_action_taken_employees(loan):
        return EmployeeBasicInformation.objects.filter(
            loan_actions__loan=loan
        ).exclude(
            loan_actions__action_by=None
        ).distinct().order_by(
            'loan_actions__layer_order'
        )

class ApplicationTemplate(models.Model):
    """
    A company's chosen layout for a loan or salary-advance *application*.

    A loan or advance is raised as an application by an employee or by HR, and
    the printed document is what an approver reads and what the employee keeps.
    Companies want that document to look the way they have decided it should, so
    the layout is data rather than code: an ordered list of toggleable blocks
    (`blocks`), each with its own small payload, rendered by
    ``service_payroll.utils.application_templates.renderer``.

    Deliberately *not* reusing ``core_hr.DocumentTemplate``: that model is keyed
    to ``EmployeeDocumentType``, stores raw HTML, and its actual download path
    ignores the stored template entirely in favour of hardcoded python-docx
    (``core_hr/views/document_generation_viewset.py``). Bending it to blocks
    would break the appointment-letter flow it exists for.

    Why blocks rather than free HTML: the template is authored by a company user
    and rendered on the server. Free HTML would mean either trusting that input
    or sanitising it forever; a closed set of block types with validated payloads
    removes the question. Placeholders inside a block's text are substituted by a
    strict closed-key regex pass, never by a template engine — see
    ``placeholders.py`` for why that distinction matters.
    """

    MODULE_LOAN = 'LOAN'
    MODULE_SALARY_ADVANCE = 'SALARY_ADVANCE'
    MODULE_PAYROLL_PAYMENT_COLLECTION = 'PAYROLL_PAYMENT_COLLECTION'
    MODULE_CHOICES = [
        (MODULE_LOAN, 'Loan'),
        (MODULE_SALARY_ADVANCE, 'Salary Advance'),
        (MODULE_PAYROLL_PAYMENT_COLLECTION, 'Payroll Payment Collection'),
    ]

    company = models.ForeignKey(Company, on_delete=models.CASCADE,
                                related_name='application_templates')
    module = models.CharField(max_length=30, choices=MODULE_CHOICES)
    name = models.CharField(max_length=150)
    description = models.TextField(blank=True)

    is_default = models.BooleanField(default=False)
    is_active = models.BooleanField(default=True)

    # Presentation options that apply to the whole document rather than to one
    # block, so a company can restyle without editing every block.
    show_company_logo = models.BooleanField(default=True)
    show_letterhead = models.BooleanField(default=True)
    accent_color = models.CharField(max_length=7, default='#4f46e5')
    body_font_size = models.DecimalField(max_digits=3, decimal_places=1, default=10.0)

    #: Ordered list of ``{'type': ..., ...}``. Validated by
    #: ``ApplicationTemplateSerializer`` against ``blocks.BLOCK_SCHEMA`` — unknown
    #: types and unknown keys are rejected on save, so a malformed template can
    #: never reach the renderer.
    blocks = models.JSONField(default=list, blank=True)

    created_by = models.ForeignKey(EmployeeBasicInformation, on_delete=models.DO_NOTHING,
                                   null=True, blank=True,
                                   related_name='application_templates_created')
    updated_by = models.ForeignKey(EmployeeBasicInformation, on_delete=models.DO_NOTHING,
                                   null=True, blank=True,
                                   related_name='application_templates_updated')
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = 'Application Template'
        verbose_name_plural = 'Application Templates'
        unique_together = ('company', 'module', 'name')
        ordering = ['module', '-is_default', 'name']

    def __str__(self):
        return f'{self.company.name} - {self.get_module_display()} - {self.name}'

    def clean(self):
        super().clean()
        if self.is_default:
            clash = ApplicationTemplate.objects.filter(
                company=self.company, module=self.module, is_default=True
            ).exclude(pk=self.pk)
            if clash.exists():
                raise ValidationError(
                    f'{self.get_module_display()} already has a default application '
                    f'template for this company. Unset the existing default first.')

    def save(self, *args, **kwargs):
        # An inactive template can never be the default: `enforce_default_template`
        # would otherwise pin every user to a template nobody can select.
        if not self.is_active:
            self.is_default = False
        super().save(*args, **kwargs)


class ERPVoucherReference(models.Model):
    """
    What HRM knows about a voucher ERP posted for it.

    One generic table rather than voucher columns bolted onto PayrollRun, EmployeeLoan and
    SalaryAdvance: the four kinds of posting carry identical facts, and a fifth kind should
    cost a row here rather than a migration on another model.

    The FAILED state is the reason this exists at all. The salary accrual posts from a
    Celery task, so nobody is watching when it fails — without a row recording the attempt
    and ERP's own message, an approved payroll run would simply never reach the ledger and
    the first anyone knew of it would be a month-end that did not reconcile.

    ``status`` mirrors what ERP says about the voucher, and SUBMITTED is now the normal
    resting state rather than a transient one: payroll vouchers are raised for finance to
    post deliberately, and a SUBMITTED voucher moves no GL balance. HRM has to be able to
    show that difference — "raised, awaiting posting" and "posted" look identical if the
    only thing recorded is that a voucher exists.
    """

    SOURCE_PAYROLL_ACCRUAL = 'PAYROLL_ACCRUAL'
    SOURCE_PAYROLL_DISB = 'PAYROLL_DISB'
    SOURCE_EMP_LOAN_DISB = 'EMP_LOAN_DISB'
    SOURCE_EMP_ADV_DISB = 'EMP_ADV_DISB'
    # Legacy debt brought onto the ledger by ``backfill_employee_opening_balances``. Keyed on
    # the loan or advance itself rather than a disbursement, because a legacy row's whole
    # point is that no disbursement was ever recorded for it.
    SOURCE_EMP_LOAN_OPENING = 'EMP_LOAN_OPENING'
    SOURCE_EMP_ADV_OPENING = 'EMP_ADV_OPENING'
    # A payroll record moved to another salary location after its run was accrued: the
    # voucher that moves that employee's lines between cost centres. Keyed
    # "<run_id>:<record_id>:<change_id>", one per PayrollRecordLocationChange.
    SOURCE_PAYROLL_CC_RECLASS = 'PAYROLL_CC_RECLASS'
    # Money an employee paid in against their loan. Keyed on the LoanSettlementReceipt.
    SOURCE_EMP_LOAN_SETTLE = 'EMP_LOAN_SETTLE'

    SOURCE_TYPE_CHOICES = [
        (SOURCE_PAYROLL_ACCRUAL, 'Payroll Accrual'),
        (SOURCE_PAYROLL_DISB, 'Payroll Disbursement'),
        (SOURCE_EMP_LOAN_DISB, 'Employee Loan Disbursement'),
        (SOURCE_EMP_ADV_DISB, 'Employee Advance Disbursement'),
        (SOURCE_EMP_LOAN_OPENING, 'Employee Loan Opening Balance'),
        (SOURCE_EMP_ADV_OPENING, 'Employee Advance Opening Balance'),
        (SOURCE_PAYROLL_CC_RECLASS, 'Payroll Cost Centre Reclass'),
        (SOURCE_EMP_LOAN_SETTLE, 'Employee Loan Settlement'),
    ]

    # Raised in ERP and balanced, but outside ERP's BALANCE_STATUSES until a human posts
    # it. This is where a payroll voucher sits for most of its life.
    STATUS_SUBMITTED = 'SUBMITTED'
    STATUS_POSTED = 'POSTED'
    STATUS_REVERSED = 'REVERSED'
    # Undone before it was ever posted: archived in ERP, no mirror voucher, no GL effect.
    STATUS_CANCELLED = 'CANCELLED'
    STATUS_FAILED = 'FAILED'
    # ERP, asked directly, does not have this voucher: it was posted into some other ERP
    # database, or deleted there. Kept for the audit trail, never treated as standing - see
    # ``utils_voucher_reconcile``.
    STATUS_MISSING = 'MISSING'

    STATUS_CHOICES = [
        (STATUS_SUBMITTED, 'Submitted'),
        (STATUS_POSTED, 'Posted'),
        (STATUS_REVERSED, 'Reversed'),
        (STATUS_CANCELLED, 'Cancelled'),
        (STATUS_FAILED, 'Failed'),
        (STATUS_MISSING, 'Missing in ERP'),
    ]

    #: Statuses meaning "this voucher stands in ERP" — it exists and has not been undone,
    #: whether or not finance has posted it yet. What a re-post guard must check.
    LIVE_STATUSES = (STATUS_SUBMITTED, STATUS_POSTED)

    source_type = models.CharField(max_length=30, choices=SOURCE_TYPE_CHOICES)
    # The HRM object this voucher was posted for. Composite for disbursements
    # ("<run_id>:<batch_seq>"), since a run paid in several batches has a voucher per batch.
    source_id = models.CharField(max_length=64)

    company = models.ForeignKey(
        Company, on_delete=models.CASCADE, null=True, blank=True,
        related_name='erp_voucher_references',
    )

    voucher_no = models.CharField(max_length=50, blank=True, default='')
    journal_entry_id = models.CharField(max_length=64, blank=True, default='')
    amount = models.DecimalField(max_digits=18, decimal_places=2, default=0)
    posted_at = models.DateTimeField(null=True, blank=True)

    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default=STATUS_POSTED)
    # ERP's own flattened message, kept verbatim: it names the account to set or the
    # employees to assign, and rewording it would lose the only actionable part.
    last_error = models.TextField(blank=True, default='')
    attempts = models.PositiveIntegerField(default=0)

    reversed_by_voucher_no = models.CharField(max_length=50, blank=True, default='')
    reversal_reason = models.TextField(blank=True, default='')
    reversed_at = models.DateTimeField(null=True, blank=True)

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = 'ERP Voucher Reference'
        verbose_name_plural = 'ERP Voucher References'
        unique_together = ('source_type', 'source_id')
        indexes = [
            models.Index(fields=['source_type', 'status']),
            models.Index(fields=['company', 'status']),
        ]
        ordering = ['-created_at']

    def __str__(self):
        return f"{self.source_type}:{self.source_id} -> {self.voucher_no or self.status}"


class PayrollRecordLocationChange(models.Model):
    """
    An admin's correction of a payroll record's salary location, and what it did to ERP.

    The record's location is a snapshot taken at calculation and normally changes only by
    recalculating - which an approved or paid run can no longer do. When the snapshot itself
    was wrong (July 2026's salary locations were), it is corrected in place through the
    admin, and this row is the audit trail: who moved whom, from where to where, why, and
    whether the ledger followed.

    ``erp_status`` says what happened to the accrual already posted for the run:
    NOT_REQUIRED (nothing was posted yet - the accrual will use the new location), PENDING
    (a reclass voucher is queued), POSTED, NO_CHANGE (both locations resolve to the same cost
    centre) or FAILED (``last_error`` carries ERP's message; the admin can retry).
    """

    ERP_NOT_REQUIRED = 'NOT_REQUIRED'
    ERP_PENDING = 'PENDING'
    ERP_POSTED = 'POSTED'
    ERP_NO_CHANGE = 'NO_CHANGE'
    ERP_FAILED = 'FAILED'
    ERP_STATUS_CHOICES = [
        (ERP_NOT_REQUIRED, 'Not required'),
        (ERP_PENDING, 'Pending'),
        (ERP_POSTED, 'Reclass posted'),
        (ERP_NO_CHANGE, 'Same cost centre'),
        (ERP_FAILED, 'Failed'),
    ]

    payroll_record = models.ForeignKey(
        PayrollRecord, on_delete=models.CASCADE, related_name='location_changes')
    payroll_run = models.ForeignKey(
        PayrollRun, on_delete=models.CASCADE, related_name='record_location_changes')
    employee = models.ForeignKey(
        EmployeeBasicInformation, on_delete=models.CASCADE, related_name='+')
    old_location = models.ForeignKey(
        CompanyLocation, on_delete=models.SET_NULL, null=True, blank=True, related_name='+')
    new_location = models.ForeignKey(
        CompanyLocation, on_delete=models.SET_NULL, null=True, blank=True, related_name='+')
    reason = models.TextField()
    changed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
        related_name='+')
    changed_at = models.DateTimeField(auto_now_add=True)

    reclass_date = models.DateField(null=True, blank=True)
    erp_status = models.CharField(max_length=20, choices=ERP_STATUS_CHOICES,
                                  default=ERP_NOT_REQUIRED)
    erp_voucher_no = models.CharField(max_length=50, blank=True, default='')
    last_error = models.TextField(blank=True, default='')
    attempts = models.PositiveIntegerField(default=0)

    class Meta:
        verbose_name = 'Payroll Record Location Change'
        verbose_name_plural = 'Payroll Record Location Changes'
        ordering = ['-changed_at', '-pk']

    def __str__(self):
        return (f"{self.employee.employee_id}: {self.old_location} -> {self.new_location} "
                f"({self.payroll_run.run_name})")

    @property
    def erp_source_id(self):
        return f"{self.payroll_run_id}:{self.payroll_record_id}:{self.pk}"


class PayrollDisbursementSettings(models.Model):
    """
    How a company pays its people, by default.

    Disbursement used to have no settings because it had no choices: an employee with
    bank details was paid by bank and that was the whole of it. Now that the method is a
    real decision made per batch — with a bank account, a cash float or a cheque book
    behind it — somebody has to say what the modal opens on. This is that, and only that.

    **These are defaults, not rules.** Every field here is overridable in the disbursement
    modal, with the single exception of ``allow_method_override``, which is the company
    saying whether the override is offered at all. A company that pays everyone from one
    account sets it once and never looks again; a company that pays each site from its own
    account leaves the override on and chooses per batch.

    Absent row means the model defaults, exactly as with :class:`LoanSettings` — every
    reader falls back to these values, so a company that has never opened the page behaves
    identically to one that saved the form untouched.
    """

    METHOD_BANK = 'BANK'
    METHOD_CASH = 'CASH'
    METHOD_CHEQUE = 'CHEQUE'
    # Not a payment method — the absence of a batch-wide one. Each employee is paid by
    # whatever their own PaymentMethod records, which is exactly what payroll did before
    # this model existed. It is the default for that reason: a company that never opens
    # this page must keep paying people the way it pays them today, and anything else here
    # would mean deploying a settings screen quietly re-routed everyone's salary.
    METHOD_PER_EMPLOYEE = 'PER_EMPLOYEE'
    PAYMENT_METHOD_CHOICES = [
        (METHOD_PER_EMPLOYEE, "Each employee's recorded method"),
        (METHOD_BANK, 'Bank Transfer'),
        (METHOD_CASH, 'Cash'),
        (METHOD_CHEQUE, 'Cheque'),
    ]

    # The pattern a bank advice reference number is built from. Deliberately a stored
    # string rather than code: every company writes these differently, and the one thing
    # the bank matches on is the format it has been receiving for years.
    DEFAULT_REF_PATTERN = '{company_short}/{bank_short}/SALARY/{fiscal_year}/{serial:04d}'

    company = models.ForeignKey(Company, on_delete=models.CASCADE)

    default_payment_method = models.CharField(
        max_length=20, choices=PAYMENT_METHOD_CHOICES, default=METHOD_PER_EMPLOYEE,
        help_text='What the disbursement modal opens on. Always changeable there.')

    # ERP BankAccount / Account uuids. Blank means ERP's payroll accounting config decides,
    # which is where the accounts were configured before this page existed — so blank is
    # not "unset", it is "whatever accounting already says".
    default_erp_bank_account_id = models.CharField(
        max_length=64, blank=True, default='',
        help_text='Blank uses the bank account on the ERP payroll accounting config.')
    default_cash_account_id = models.CharField(
        max_length=64, blank=True, default='',
        help_text='Blank uses the default cash account on the ERP payroll accounting config.')

    allow_method_override = models.BooleanField(
        default=True,
        help_text=(
            'Let a disburser change the method and account for a batch, or for individual '
            'employees within it. Turn off to force every payment through the defaults above.'
        ))

    # Off is how advices always worked: whoever has an account number today can go on one.
    # On holds them to the split frozen at approval (PayrollRecord.approved_payment_type), so
    # an advice cannot exceed the bank total on the approved payroll statement.
    bank_advice_follows_approval = models.BooleanField(
        default=False,
        help_text=(
            'Bank advices cover only employees who were approved as bank-paid with the '
            'payroll run. Someone approved as cash stays off, even if bank details are '
            'added later.'
        ))

    bank_advice_ref_pattern = models.CharField(
        max_length=200, blank=True, default=DEFAULT_REF_PATTERN,
        help_text=(
            'Placeholders: {company_short} {bank_short} {fiscal_year} {year} {month} '
            '{serial}. Blank falls back to the standard pattern.'
        ))
    # Which layout a generated advice starts from. Null means "the company's default
    # template", resolved at generation time — pinning one here is for a company that
    # keeps several layouts and wants payroll to use a specific one.
    default_advice_template = models.ForeignKey(
        'BankAdviceTemplate', on_delete=models.SET_NULL, null=True, blank=True,
        related_name='disbursement_settings',
        help_text='Blank uses the company default bank advice template.')
    # Last number issued, not the next one — so a fresh row starting at 0 issues 1, and the
    # column reads as a count of advices ever raised.
    bank_advice_serial = models.PositiveIntegerField(
        default=0,
        help_text='Last bank advice serial issued. Editing this changes where numbering resumes.')

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = 'Payroll Disbursement Settings'
        verbose_name_plural = 'Payroll Disbursement Settings'

    def __str__(self):
        return f"Disbursement settings — {self.company}"

    @classmethod
    def for_company(cls, company):
        """
        The company's settings, or an unsaved row carrying the model defaults.

        Returning an unsaved instance rather than ``None`` is what lets every caller read
        ``settings.default_payment_method`` without first asking whether a row exists. The
        instance has no pk, so nothing can accidentally persist it.
        """
        if company is None:
            return cls()
        company_id = getattr(company, 'pk', company)
        return cls.objects.filter(company_id=company_id).first() or cls()

    @classmethod
    def allocate_advice_serial(cls, company):
        """
        Reserve the next bank advice serial for ``company``, atomically.

        Two people generating an advice at the same moment must not be handed the same
        reference number — the bank would see one letter twice. ``select_for_update`` holds
        the row for the rest of the transaction, so the second caller waits and gets the
        next number. A company with no settings row gets one created here: the counter has
        to live somewhere before it can be incremented.

        Must be called inside a transaction; the caller is generating an advice, so it
        already is.
        """
        company_id = getattr(company, 'pk', company)
        row = cls.objects.select_for_update().filter(company_id=company_id).first()
        if row is None:
            row = cls.objects.create(company_id=company_id)
            row = cls.objects.select_for_update().get(pk=row.pk)
        row.bank_advice_serial = (row.bank_advice_serial or 0) + 1
        row.save(update_fields=['bank_advice_serial', 'updated_at'])
        return row.bank_advice_serial


class BankAdviceTemplate(models.Model):
    """
    A company's chosen layout for the salary advice letter it sends its bank.

    The letter is a standing arrangement between one company and one bank: the wording,
    the columns, the way the schedule is broken up and the person it is addressed to are
    all things the bank has been receiving unchanged for years, and a change to any of
    them is the company's decision rather than ours. So the layout is data — an ordered
    list of validated blocks — exactly as :class:`ApplicationTemplate` is, and for the
    same reasons. See ``service_payroll.utils.bank_advice_templates`` for the block
    schema and the strict closed-key placeholder pass that renders it.

    ``show_letterhead`` defaults **False**, which is the one deliberate difference from
    ``ApplicationTemplate``. An advice is printed on the company's own letterhead paper
    and hand-delivered to the branch; drawing a letterhead would print a second one on
    top of the pre-printed stationery.
    """

    company = models.ForeignKey(Company, on_delete=models.CASCADE,
                                related_name='bank_advice_templates')
    name = models.CharField(max_length=150)
    description = models.TextField(blank=True)

    is_default = models.BooleanField(default=False)
    is_active = models.BooleanField(default=True)

    # Presentation that applies to the whole letter rather than to one block.
    show_letterhead = models.BooleanField(
        default=False,
        help_text='Off by default: these letters print on company letterhead paper.')
    accent_color = models.CharField(max_length=7, default='#1f4e79')
    body_font_size = models.DecimalField(max_digits=3, decimal_places=1, default=10.0)
    number_format = models.CharField(
        max_length=20, choices=[('SOUTH_ASIAN', 'Lakh / Crore (20,83,301)'),
                                ('INTERNATIONAL', 'Thousands (2,083,301)')],
        default='SOUTH_ASIAN',
        help_text='How figures are grouped. The bank checks the shape it is used to.')

    #: Ordered list of ``{'type': ..., ...}``, validated on save against
    #: ``bank_advice_templates.blocks.BLOCK_SCHEMA``.
    blocks = models.JSONField(default=list, blank=True)

    created_by = models.ForeignKey(EmployeeBasicInformation, on_delete=models.DO_NOTHING,
                                   null=True, blank=True,
                                   related_name='bank_advice_templates_created')
    updated_by = models.ForeignKey(EmployeeBasicInformation, on_delete=models.DO_NOTHING,
                                   null=True, blank=True,
                                   related_name='bank_advice_templates_updated')
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = 'Bank Advice Template'
        verbose_name_plural = 'Bank Advice Templates'
        unique_together = ('company', 'name')
        ordering = ['-is_default', 'name']

    def __str__(self):
        return f'{self.company.name} - Bank Advice - {self.name}'

    def clean(self):
        super().clean()
        if self.is_default:
            clash = BankAdviceTemplate.objects.filter(
                company=self.company, is_default=True).exclude(pk=self.pk)
            if clash.exists():
                raise ValidationError(
                    'This company already has a default bank advice template. '
                    'Unset the existing default first.')

    def save(self, *args, **kwargs):
        # An inactive template can never be the default — it would pin generation to a
        # layout nobody is allowed to select.
        if not self.is_active:
            self.is_default = False
        super().save(*args, **kwargs)


class BankAdvice(models.Model):
    """
    One salary advice letter: the instruction a company gives its bank to credit a
    named list of employee accounts from the company's own.

    **This stores the data, never the PDF.** The letter is regenerated from these rows
    and the template every time it is opened, which is what lets a company fix a typo in
    its template and have every advice reprint correctly — and what keeps a payroll
    run's storage from growing by a megabyte per location per month. It also means the
    figures on a reprinted advice are the figures HRM holds, so an advice can never
    quietly disagree with the payroll record it was raised from.

    An advice is scoped to a payroll run and a *selection* within it — usually one
    location, because that is how a bank wants them broken up, but a free selection of
    employees is equally valid. ``locations`` records which locations the selection
    covered, so the cover page can name them; the authoritative list of who is paid is
    :class:`BankAdviceLine`.
    """

    STATUS_DRAFT = 'DRAFT'
    STATUS_ISSUED = 'ISSUED'
    STATUS_DISBURSED = 'DISBURSED'
    STATUS_CANCELLED = 'CANCELLED'
    STATUS_CHOICES = [
        # Raised and editable. Nothing has been sent to the bank.
        (STATUS_DRAFT, 'Draft'),
        # Printed and handed to the bank; the figures are now on somebody's desk and
        # must not change underneath them.
        (STATUS_ISSUED, 'Issued'),
        # The payroll batch this advice covers has been marked paid.
        (STATUS_DISBURSED, 'Disbursed'),
        (STATUS_CANCELLED, 'Cancelled'),
    ]
    #: Statuses whose figures are fixed: the bank has seen them.
    LOCKED_STATUSES = (STATUS_ISSUED, STATUS_DISBURSED)

    company = models.ForeignKey(Company, on_delete=models.CASCADE,
                                related_name='bank_advices')
    payroll_run = models.ForeignKey(PayrollRun, on_delete=models.CASCADE,
                                    related_name='bank_advices')
    template = models.ForeignKey(BankAdviceTemplate, on_delete=models.SET_NULL,
                                 null=True, blank=True, related_name='advices')

    # Allocated from PayrollDisbursementSettings.bank_advice_ref_pattern, then
    # overridable — a company that has been numbering these by hand for years needs to
    # be able to keep its own sequence.
    reference_no = models.CharField(max_length=120)
    advice_date = models.DateField()

    # The bank as the letter addresses it. Captured onto the advice rather than read
    # from the ERP bank account at print time: the account can be renamed or retired,
    # and a reprint of a letter the bank already holds must still match it word for word.
    bank_name = models.CharField(max_length=200)
    #: Used by the reference-number pattern — 'TBL' for Trust Bank Ltd. Derived from
    #: the bank name when the generator is not told otherwise.
    bank_short = models.CharField(max_length=20, blank=True, default='')
    branch_name = models.CharField(max_length=200, blank=True)
    branch_city = models.CharField(max_length=100, blank=True)
    recipient_designation = models.CharField(
        max_length=200, blank=True, default='The Manager')
    company_account_no = models.CharField(max_length=64, blank=True)
    #: The ERP BankAccount the salary is debited from, when one was chosen.
    erp_bank_account_id = models.CharField(max_length=64, blank=True, default='')

    # Who signs the letter. Captured on the advice rather than looked up: the
    # authorised signatory on a bank mandate is a specific named person, is not an HRM
    # concept, and changes without anything in payroll changing.
    signatory_name = models.CharField(max_length=200, blank=True)
    signatory_designation = models.CharField(max_length=200, blank=True)
    #: What the money is for. 'Salary' almost always, but the same letter carries
    #: festival bonus and arrears payments, and the bank files them separately.
    purpose = models.CharField(max_length=120, blank=True, default='Salary')

    locations = models.ManyToManyField(CompanyLocation, blank=True,
                                       related_name='bank_advices')

    total_amount = models.DecimalField(max_digits=18, decimal_places=2, default=0)
    #: Rendered at generation and stored, because this is what the bank pays against
    #: when the digits are disputed. Recomputing it at print time would let a change to
    #: the words helper alter a letter the bank already holds.
    amount_in_words = models.TextField(blank=True)

    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default=STATUS_DRAFT)
    notes = models.TextField(blank=True)

    #: Set when the payroll batch this advice covers is disbursed, so the advice and the
    #: payment batch can be shown against each other on the run page.
    disbursement_batch_seq = models.CharField(max_length=32, blank=True, default='')

    created_by = models.ForeignKey(EmployeeBasicInformation, on_delete=models.DO_NOTHING,
                                   null=True, blank=True,
                                   related_name='bank_advices_created')
    issued_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = 'Bank Advice'
        verbose_name_plural = 'Bank Advices'
        unique_together = ('company', 'reference_no')
        ordering = ['-advice_date', '-pk']
        indexes = [
            models.Index(fields=['payroll_run', 'status']),
            models.Index(fields=['company', 'advice_date']),
        ]

    def __str__(self):
        return f'{self.reference_no} — {self.bank_name} ({self.total_amount})'

    @property
    def employee_count(self):
        return self.lines.count()

    @property
    def is_locked(self):
        """Whether the bank has already seen these figures."""
        return self.status in self.LOCKED_STATUSES

    def location_names(self):
        """Full location names for the cover page — 'Head Office', not 'HO'.

        The schedule's Project column uses the short name; the letter's subject and
        body use this. A bank clerk filing the letter needs the name the account
        mandate carries, which is never the three-letter internal code.
        """
        return [location.name for location in self.locations.all()]


class BankAdviceLine(models.Model):
    """
    One employee's row in the schedule attached to a bank advice.

    Snapshotted rather than joined at print time. The account number in particular is
    the number the bank was told to credit — if the employee later updates their bank
    details, a reprint of an advice that has already been actioned must still show what
    the bank acted on, or the two records cannot be reconciled against each other.
    """

    advice = models.ForeignKey(BankAdvice, on_delete=models.CASCADE, related_name='lines')
    employee = models.ForeignKey(EmployeeBasicInformation, on_delete=models.DO_NOTHING,
                                 related_name='bank_advice_lines')

    serial = models.PositiveIntegerField(default=0)
    employee_name = models.CharField(max_length=255, blank=True)
    employee_code = models.CharField(max_length=64, blank=True)
    designation = models.CharField(max_length=255, blank=True)
    account_number = models.CharField(max_length=64, blank=True)
    #: The location's short name — the schedule's Project column.
    project_code = models.CharField(max_length=32, blank=True)
    amount = models.DecimalField(max_digits=18, decimal_places=2, default=0)
    purpose = models.CharField(max_length=120, blank=True, default='Salary')
    remarks = models.CharField(max_length=255, blank=True)

    class Meta:
        verbose_name = 'Bank Advice Line'
        verbose_name_plural = 'Bank Advice Lines'
        ordering = ['serial', 'pk']
        unique_together = ('advice', 'employee')

    def __str__(self):
        return f'{self.advice.reference_no} #{self.serial} — {self.employee_name}'
    

class PayrollPaymentCollection(models.Model):
    STATUS_CHOICES = [
        ('DRAFT','Draft'),
        ('PENDING', 'Pending Approval'),
        ('APPROVED', 'Approved'),
        ('REJECTED','Rejected'),
        ('PAID','Paid'),
        # The salary was paid in full through payroll disbursement while the request was
        # still a draft or awaiting approval, so there is nothing left for it to collect.
        ('CANCELLED', 'Cancelled'),
    ]

    payroll_run = models.ForeignKey(PayrollRun, on_delete=models.PROTECT, related_name='payment_collection_request')
    employee = models.ForeignKey(EmployeeBasicInformation, on_delete=models.PROTECT, related_name='payment_collection_request')
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default='DRAFT')

    # The net wage the employee is asking to collect. This is NEVER accepted from
    # the client - it is copied from the employee's PayrollRecord.net_salary for
    # `payroll_run` every time the request is saved, so it always reflects the
    # actual payroll figure and is re-snapshotted if the run is reprocessed
    # before approval.
    amount = models.DecimalField(max_digits=15, decimal_places=2, default=0)
    reason = models.TextField(blank=True)
    remarks = models.TextField(blank=True)

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    created_by = models.ForeignKey(EmployeeBasicInformation, on_delete=models.DO_NOTHING,
                                   null=True, blank=True,
                                   related_name='payment_collection_requests_created')
    updated_by = models.ForeignKey(EmployeeBasicInformation, on_delete=models.DO_NOTHING,
                                   null=True, blank=True,
                                   related_name='payment_collection_requests_updated')

    approved_at = models.DateTimeField(null=True, blank=True)
    approved_by = models.ForeignKey(EmployeeBasicInformation, on_delete=models.DO_NOTHING,
                                   null=True, blank=True,
                                   related_name='payment_collection_requests_approved')

    # Set when the salary was paid in full *outside* this request (Payroll Disbursement,
    # an emergency record, ...) and that closed it: APPROVED -> PAID, DRAFT/PENDING ->
    # CANCELLED. Holds the status it was closed from, so a payroll reversal can put it
    # back. Null for a request paid through its own mark-as-paid. See
    # utils_payroll_payment_collection.resolution.
    auto_closed_from = models.CharField(max_length=20, null=True, blank=True)
    auto_closed_at = models.DateTimeField(null=True, blank=True)
    # The emergency record whose payment closed it, when that is what paid the salary.
    # Cleared with ``auto_closed_from`` when the payment is reversed.
    closed_by_emergency_record = models.ForeignKey(
        'EmergencyAdvancePayout', on_delete=models.SET_NULL, null=True, blank=True,
        related_name='closed_early_payout_requests')

    class Meta:
        verbose_name = 'Payroll Payment Collection Request'
        verbose_name_plural = 'Payroll Payment Collection Requests'
        ordering = ['-created_at']
        constraints = [
            # An employee may raise at most one live (not rejected) request per run.
            models.UniqueConstraint(
                fields=['payroll_run', 'employee'],
                condition=~models.Q(status='REJECTED'),
                name='uniq_live_payment_collection_per_run_employee',
            )
        ]

    def __str__(self):
        return f'Payment Collection Request for {self.payroll_run.run_name} by {self.employee.employee_full_name()}({self.employee.employee_id})'

    def payroll_record(self):
        """The employee's PayrollRecord for this run, or None."""
        from service_payroll.models import PayrollRecord
        return PayrollRecord.objects.filter(
            payroll_run=self.payroll_run, employee=self.employee
        ).first()

    def _get_line_managers(self, employee):
        from employee.models import EmployeeReportingHierarchy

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
            employee_status='Active',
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

    def _get_project_managers(self, employee):
        # TODO: implement lookup by employee.employee_working_location + Project Manager designation
        return None


class PayrollPaymentCollectionSettings(models.Model):
    """Per-company payroll payment collection document settings. See
    :class:`LoanSettings` — the same applies here."""

    company = models.ForeignKey(Company, on_delete=models.CASCADE)
    # See LoanSettings.enforce_default_template.
    enforce_default_template = models.BooleanField(default=True)

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = 'Payroll Payment Collection Settings'

class EmergencyAdvancePayout(models.Model):
    """An employee needed money before payday: the record of it, and of how it was met.

    Creating one moves no money and posts nothing. It is a request that stays **Unresolved**
    until one of the two real payment flows meets it, and its status follows from what it is
    linked to (see ``utils_emergency_advance_payout.resolution``):

    * **Payroll** — the employee's payroll for the period is APPROVED: the salary is paid from
      it through payroll disbursement, from the record's own page or from anywhere else.
    * **Advance** — the payroll is not approved yet: a salary advance is raised from the
      record, approved, and disbursed. In progress until the advance is disbursed.

    ``events`` keeps the trail of how it got there.
    """

    STATUS_UNRESOLVED = 'UNRESOLVED'
    STATUS_IN_PROGRESS = 'IN_PROGRESS'
    STATUS_RESOLVED = 'RESOLVED'
    STATUS_CHOICES = [
        (STATUS_UNRESOLVED, 'Unresolved'),
        (STATUS_IN_PROGRESS, 'In Progress'),
        (STATUS_RESOLVED, 'Resolved'),
    ]
    OPEN_STATUSES = (STATUS_UNRESOLVED, STATUS_IN_PROGRESS)

    ROUTE_PAYROLL = 'PAYROLL'
    ROUTE_ADVANCE = 'ADVANCE'
    ROUTE_CHOICES = [
        (ROUTE_PAYROLL, 'Payroll Disbursement'),
        (ROUTE_ADVANCE, 'Salary Advance'),
    ]

    #: What actually met the need.
    SOURCE_RECORD = 'RECORD'
    SOURCE_PAYROLL_EXTERNAL = 'PAYROLL_EXTERNAL'
    SOURCE_EARLY_PAYOUT_REQUEST = 'EARLY_PAYOUT_REQUEST'
    SOURCE_ADVANCE = 'ADVANCE'
    SOURCE_CHOICES = [
        (SOURCE_RECORD, 'Paid from payroll on this record'),
        (SOURCE_PAYROLL_EXTERNAL, 'Payroll disbursement (outside this record)'),
        (SOURCE_EARLY_PAYOUT_REQUEST, 'Early payout request'),
        (SOURCE_ADVANCE, 'Salary advance disbursed'),
    ]

    #: Where ``suggested_amount`` came from. SALARY_DEFAULT only on records made before
    #: amounts were held to what the resolving flow can pay.
    AMOUNT_BASIS_PAYROLL_OUTSTANDING = 'PAYROLL_OUTSTANDING'
    AMOUNT_BASIS_ADVANCE_HEADROOM = 'ADVANCE_HEADROOM'
    AMOUNT_BASIS_SALARY_DEFAULT = 'SALARY_DEFAULT'
    AMOUNT_BASIS_CHOICES = [
        (AMOUNT_BASIS_PAYROLL_OUTSTANDING, 'Outstanding net salary'),
        (AMOUNT_BASIS_ADVANCE_HEADROOM, 'Advance limit'),
        (AMOUNT_BASIS_SALARY_DEFAULT, 'Salary structure default'),
    ]

    employee = models.ForeignKey(EmployeeBasicInformation, on_delete=models.PROTECT,
                                 related_name='emergency_advance_payouts')
    pay_period = models.ForeignKey(PayPeriod, on_delete=models.PROTECT,
                                   related_name='emergency_advance_payouts')
    #: The employee's run for the period when the record was made, if there was one.
    payroll_run = models.ForeignKey(PayrollRun, on_delete=models.SET_NULL, null=True, blank=True,
                                    related_name='emergency_advance_payouts')

    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default=STATUS_UNRESOLVED)
    resolution_route = models.CharField(max_length=20, choices=ROUTE_CHOICES, null=True, blank=True)
    resolution_source = models.CharField(max_length=30, choices=SOURCE_CHOICES, null=True, blank=True)

    amount = models.DecimalField(max_digits=15, decimal_places=2, validators=[MinValueValidator(0)])
    suggested_amount = models.DecimalField(max_digits=15, decimal_places=2, null=True, blank=True)
    amount_basis = models.CharField(max_length=30, choices=AMOUNT_BASIS_CHOICES, null=True, blank=True)

    reason = models.TextField(blank=True)
    remarks = models.TextField(blank=True)

    salary_advance = models.OneToOneField(SalaryAdvance, on_delete=models.SET_NULL,
                                          null=True, blank=True, related_name='emergency_source')
    payroll_record = models.ForeignKey(PayrollRecord, on_delete=models.SET_NULL, null=True, blank=True,
                                       related_name='emergency_advance_payouts')
    payroll_payment = models.ForeignKey(PayrollRecordPayment, on_delete=models.SET_NULL,
                                        null=True, blank=True, related_name='emergency_advance_payouts')
    # The amount was deliberately set above what the system predicts can be paid (the advance
    # headroom, or the salary still owed). Allowed for emergencies: payroll recovers the excess
    # and carries any shortfall forward, month after month.
    over_cap_acknowledged = models.BooleanField(default=False)
    # Payroll route, amount above the salary still owed: the salary is paid in full and the
    # rest goes out as this advance, recovered from the next period. The record is resolved
    # only once both have been paid.
    excess_advance = models.OneToOneField(SalaryAdvance, on_delete=models.SET_NULL,
                                          null=True, blank=True, related_name='emergency_excess_source')

    route_started_at = models.DateTimeField(null=True, blank=True)
    route_started_by = models.ForeignKey(EmployeeBasicInformation, on_delete=models.SET_NULL,
                                         null=True, blank=True,
                                         related_name='emergency_advance_payouts_routed')
    resolved_at = models.DateTimeField(null=True, blank=True)
    resolved_by = models.ForeignKey(EmployeeBasicInformation, on_delete=models.SET_NULL,
                                    null=True, blank=True,
                                    related_name='emergency_advance_payouts_resolved')

    created_by = models.ForeignKey(EmployeeBasicInformation, on_delete=models.DO_NOTHING,
                                   null=True, blank=True,
                                   related_name='emergency_advance_payouts_created')
    updated_by = models.ForeignKey(EmployeeBasicInformation, on_delete=models.DO_NOTHING,
                                   null=True, blank=True,
                                   related_name='emergency_advance_payouts_updated')
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = 'Emergency Advance / Early Payout'
        verbose_name_plural = 'Emergency Advances & Early Payouts'
        ordering = ['-created_at']
        indexes = [
            models.Index(fields=['status', 'pay_period']),
            models.Index(fields=['employee', 'pay_period']),
        ]
        constraints = [
            # One open record per employee and period: two would be paid out twice.
            models.UniqueConstraint(
                fields=['employee', 'pay_period'],
                condition=Q(status__in=['UNRESOLVED', 'IN_PROGRESS']),
                name='uniq_open_emergency_record_per_period',
            ),
        ]

    @property
    def is_open(self):
        return self.status in self.OPEN_STATUSES

    def __str__(self):
        return f'Emergency {self.amount} - {self.employee.employee_id} ({self.pay_period}) {self.status}'


class EmergencyAdvancePayoutEvent(models.Model):
    """One line in an emergency record's trail: what happened to it, when, and by whom."""

    CREATED = 'CREATED'
    EDITED = 'EDITED'
    PAYROLL_PAID = 'PAYROLL_PAID'
    PAYROLL_REVERSED = 'PAYROLL_REVERSED'
    ADVANCE_CREATED = 'ADVANCE_CREATED'
    ADVANCE_SUBMITTED = 'ADVANCE_SUBMITTED'
    ADVANCE_APPROVED = 'ADVANCE_APPROVED'
    ADVANCE_REJECTED = 'ADVANCE_REJECTED'
    ADVANCE_DISBURSED = 'ADVANCE_DISBURSED'
    ADVANCE_VOIDED = 'ADVANCE_VOIDED'
    ADVANCE_RECOVERED = 'ADVANCE_RECOVERED'
    ADVANCE_UPDATED = 'ADVANCE_UPDATED'
    ADVANCE_REMOVED = 'ADVANCE_REMOVED'
    RESOLVED = 'RESOLVED'
    AUTO_RESOLVED = 'AUTO_RESOLVED'
    REOPENED = 'REOPENED'
    MIGRATED = 'MIGRATED'
    ADVANCE_ADOPTED = 'ADVANCE_ADOPTED'
    APPROVAL_SKIPPED = 'APPROVAL_SKIPPED'
    EXCESS_ADVANCE = 'EXCESS_ADVANCE'
    EVENT_CHOICES = [
        (CREATED, 'Recorded'),
        (EDITED, 'Edited'),
        (PAYROLL_PAID, 'Paid from payroll'),
        (PAYROLL_REVERSED, 'Payroll payment reversed'),
        (ADVANCE_CREATED, 'Advance raised'),
        (ADVANCE_SUBMITTED, 'Advance submitted'),
        (ADVANCE_APPROVED, 'Advance approved'),
        (ADVANCE_REJECTED, 'Advance rejected'),
        (ADVANCE_DISBURSED, 'Advance disbursed'),
        (ADVANCE_VOIDED, 'Advance disbursement voided'),
        (ADVANCE_RECOVERED, 'Advance recovered'),
        (ADVANCE_UPDATED, 'Advance updated'),
        (ADVANCE_REMOVED, 'Advance deleted'),
        (RESOLVED, 'Resolved'),
        (AUTO_RESOLVED, 'Resolved automatically'),
        (REOPENED, 'Reopened'),
        (MIGRATED, 'Carried over'),
        (ADVANCE_ADOPTED, 'Existing advance linked'),
        (APPROVAL_SKIPPED, 'Approved without workflow (emergency)'),
        (EXCESS_ADVANCE, 'Excess raised as advance'),
    ]

    record = models.ForeignKey(EmergencyAdvancePayout, on_delete=models.CASCADE, related_name='events')
    event = models.CharField(max_length=30, choices=EVENT_CHOICES)
    message = models.CharField(max_length=255)
    actor = models.ForeignKey(EmployeeBasicInformation, on_delete=models.SET_NULL, null=True, blank=True,
                              related_name='+')
    payload = models.JSONField(default=dict, blank=True)
    created_at = models.DateTimeField(default=timezone.now)

    class Meta:
        verbose_name = 'Emergency Record Event'
        verbose_name_plural = 'Emergency Record Events'
        ordering = ['created_at', 'pk']
        indexes = [models.Index(fields=['record', 'created_at'])]

    def __str__(self):
        return f'#{self.record_id} {self.event}'


class PayrollSyncIssue(models.Model):
    """A change to a payroll input made after the employee's payroll was calculated.

    Written by ``service_payroll.payroll_sync`` when something payroll reads — an advance, a
    loan, an allowance, a mess fooding sheet, … — changes for an employee who already has a
    record in a CALCULATED or FINALIZED run for the affected period. The record no longer
    reflects its inputs until it is recalculated, and recalculating it (the whole run, or the
    one employee) resolves every open issue for that employee in that run.

    A user can dismiss an open issue — snoozed for a while, or until it is next detected.
    Either way the next change to the same object clears the dismissal and shows it again.
    """

    CHANGE_CREATED = 'CREATED'
    CHANGE_UPDATED = 'UPDATED'
    CHANGE_DELETED = 'DELETED'
    CHANGE_CHOICES = [
        (CHANGE_CREATED, 'Created'),
        (CHANGE_UPDATED, 'Updated'),
        (CHANGE_DELETED, 'Deleted'),
    ]

    DISMISS_SNOOZED = 'SNOOZED'
    DISMISS_PERMANENT = 'DISMISSED'
    DISMISS_CHOICES = [
        (DISMISS_SNOOZED, 'Snoozed'),
        (DISMISS_PERMANENT, 'Dismissed'),
    ]

    payroll_run = models.ForeignKey(PayrollRun, on_delete=models.CASCADE, related_name='sync_issues')
    employee = models.ForeignKey(EmployeeBasicInformation, on_delete=models.CASCADE,
                                 related_name='payroll_sync_issues')
    pay_period = models.ForeignKey(PayPeriod, on_delete=models.CASCADE, related_name='payroll_sync_issues')

    #: Registry key of the input, e.g. ``salary_advance``; ``source_label`` is its display name.
    source = models.CharField(max_length=50)
    source_label = models.CharField(max_length=100)
    object_id = models.CharField(max_length=64)
    change_type = models.CharField(max_length=10, choices=CHANGE_CHOICES)
    summary = models.CharField(max_length=255, blank=True)

    changed_by = models.ForeignKey(EmployeeBasicInformation, on_delete=models.SET_NULL,
                                   null=True, blank=True, related_name='+')
    first_detected_at = models.DateTimeField(default=timezone.now)
    last_detected_at = models.DateTimeField(default=timezone.now)
    resolved_at = models.DateTimeField(null=True, blank=True)

    #: Hidden from the run's warning until ``dismissed_until`` (snoozed) or the next change
    #: to the object (dismissed). Blank when visible.
    dismissal = models.CharField(max_length=10, choices=DISMISS_CHOICES, blank=True, default='')
    dismissed_at = models.DateTimeField(null=True, blank=True)
    dismissed_until = models.DateTimeField(null=True, blank=True)
    dismissed_by = models.ForeignKey(EmployeeBasicInformation, on_delete=models.SET_NULL,
                                     null=True, blank=True, related_name='+')

    class Meta:
        verbose_name = 'Payroll Sync Issue'
        verbose_name_plural = 'Payroll Sync Issues'
        ordering = ['-last_detected_at']
        indexes = [
            models.Index(fields=['payroll_run', 'resolved_at']),
            models.Index(fields=['payroll_run', 'employee', 'resolved_at']),
        ]
        constraints = [
            # Repeated edits to the same object refresh one open issue rather than piling up.
            models.UniqueConstraint(
                fields=['payroll_run', 'employee', 'source', 'object_id'],
                condition=Q(resolved_at__isnull=True),
                name='uniq_open_payroll_sync_issue',
            ),
        ]

    def __str__(self):
        return f'{self.source_label} #{self.object_id} — {self.employee_id} in run {self.payroll_run_id}'


class PayrollRunCalculationSkip(models.Model):
    """An employee in a run that the last whole-run calculation could not pay.

    Rewritten by every whole-run calculate (``utils_payroll.calculation_skips``): an employee
    no longer skipped loses their row, and every snooze or dismissal is cleared so each skip
    shows again.
    """

    DISMISS_SNOOZED = 'SNOOZED'
    DISMISS_PERMANENT = 'DISMISSED'
    DISMISS_CHOICES = [
        (DISMISS_SNOOZED, 'Snoozed'),
        (DISMISS_PERMANENT, 'Dismissed'),
    ]

    payroll_run = models.ForeignKey(PayrollRun, on_delete=models.CASCADE, related_name='calculation_skips')
    employee = models.ForeignKey(EmployeeBasicInformation, on_delete=models.CASCADE,
                                 related_name='payroll_calculation_skips')
    reason = models.CharField(max_length=500)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    dismissal = models.CharField(max_length=10, choices=DISMISS_CHOICES, blank=True, default='')
    dismissed_at = models.DateTimeField(null=True, blank=True)
    dismissed_until = models.DateTimeField(null=True, blank=True)
    dismissed_by = models.ForeignKey(EmployeeBasicInformation, on_delete=models.SET_NULL,
                                     null=True, blank=True, related_name='+')

    class Meta:
        verbose_name = 'Payroll Run Calculation Skip'
        verbose_name_plural = 'Payroll Run Calculation Skips'
        ordering = ['employee__employee_id']
        constraints = [
            models.UniqueConstraint(fields=['payroll_run', 'employee'],
                                    name='uniq_payroll_run_calculation_skip'),
        ]

    def __str__(self):
        return f'{self.employee_id} skipped in run {self.payroll_run_id}: {self.reason}'


class PayrollRunSimulation(models.Model):
    """
    A saved "what would this run pay" preview. Never a payroll.

    A simulation is calculated by the real payroll calculation inside a transaction that is
    always rolled back (see ``utils_payroll.simulation``), so producing one writes nothing to
    ``PayrollRun``, ``PayrollRecord`` or any table they read. Saving one writes only here and to
    ``PayrollRunSimulationRecord`` — nothing in the payroll pipeline reads either table, so a
    saved simulation cannot be finalized, paid, posted or reported as payroll.

    The figures are frozen at the moment of saving; later changes to salaries, attendance or
    loans do not update them.
    """
    company = models.ForeignKey(Company, on_delete=models.CASCADE, related_name='payroll_run_simulations')
    pay_period = models.ForeignKey(PayPeriod, on_delete=models.CASCADE, related_name='payroll_run_simulations')
    location = models.ManyToManyField(CompanyLocation, blank=True, related_name='+')

    name = models.CharField(max_length=100)
    notes = models.TextField(blank=True)

    #: The calculation options it was run with (include_overtime, the taxable flags, ...).
    options = models.JSONField(default=dict, blank=True)
    #: The employees selected for it, by employee_id — including any that failed to calculate.
    employee_ids = models.JSONField(default=list, blank=True)

    total_employees = models.IntegerField(default=0)
    total_gross_pay = models.DecimalField(max_digits=18, decimal_places=2, default=0)
    total_earned_gross = models.DecimalField(max_digits=18, decimal_places=2, default=0)
    total_deductions = models.DecimalField(max_digits=18, decimal_places=2, default=0)
    total_net_pay = models.DecimalField(max_digits=18, decimal_places=2, default=0)

    errors = models.JSONField(default=list, blank=True)
    warnings = models.JSONField(default=list, blank=True)

    created_by = models.ForeignKey(EmployeeBasicInformation, on_delete=models.SET_NULL, null=True, blank=True,
                                   related_name='+')
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = 'Payroll Run Simulation'
        verbose_name_plural = 'Payroll Run Simulations'
        ordering = ['-created_at']
        constraints = [
            models.UniqueConstraint(
                fields=['company', 'pay_period', 'name'],
                name='uniq_payroll_run_simulation_name',
            ),
        ]

    def __str__(self):
        return f'{self.name} ({self.pay_period_id})'


class PayrollRunSimulationRecord(models.Model):
    """One employee's simulated pay, stored as the payroll record sheet's own row shape."""
    simulation = models.ForeignKey(PayrollRunSimulation, on_delete=models.CASCADE, related_name='records')
    employee = models.ForeignKey(EmployeeBasicInformation, on_delete=models.SET_NULL, null=True, blank=True,
                                 related_name='+')

    gross_salary = models.DecimalField(max_digits=15, decimal_places=2, default=0)
    total_deductions = models.DecimalField(max_digits=15, decimal_places=2, default=0)
    net_salary = models.DecimalField(max_digits=15, decimal_places=2, default=0)

    #: ``PayrollRecordSerializer`` output as it was at calculation time.
    data = models.JSONField(default=dict)

    class Meta:
        verbose_name = 'Payroll Run Simulation Record'
        verbose_name_plural = 'Payroll Run Simulation Records'
        ordering = ['id']
