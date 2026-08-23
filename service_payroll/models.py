from django.db import models
from django.core.validators import MinValueValidator, MaxValueValidator
from django.core.exceptions import ValidationError
from django.utils import timezone
from decimal import Decimal,ROUND_HALF_UP
from business_company.models import Company
from employee.models import EmployeeBasicInformation
from .utils.utils_workhours import get_working_hours_per_month
from datetime import datetime
from business_company.models import CompanyLocation
from django.db.models import Q
from django.db import transaction
# Create your models here.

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
        """Calculate bonus amount based on bonus type"""
        if self.bonus_amount:
            return Decimal(self.bonus_amount).quantize(Decimal('1'), rounding=ROUND_HALF_UP)
        
        if self.bonus_type.calculation_type == 'FIXED':
            return Decimal(self.bonus_type.default_amount).quantize(Decimal('1'), rounding=ROUND_HALF_UP)
        
        elif self.bonus_type.calculation_type == 'PERCENTAGE':
            if employee_salary is None:
                # Try to get from employee's salary record
                try:
                    employee_salary = EmployeeSalaryStructure.objects.filter(employee=self.employee,is_active=True).first().salary_amount
                except:
                    raise ValueError("Employee salary required for percentage-based bonus calculation")
            
            percentage_amount = (Decimal(employee_salary) * Decimal(self.bonus_type.percentage)) / 100
            return percentage_amount.quantize(Decimal('1'), rounding=ROUND_HALF_UP)
        
        elif self.bonus_type.calculation_type == 'PERFORMANCE':
            if self.bonus_type.default_amount:
                return Decimal(self.bonus_type.default_amount).quantize(Decimal('1'), rounding=ROUND_HALF_UP)
            return Decimal('0.00')

    def get_bonus_amount(self):
        """Get the final bonus amount"""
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
        ('DISBURSED', 'Disbursed'),
        # Legacy. Everything that held it was migrated to DISBURSED (migration 0099); it
        # stays in the choices so historical audit rows still render a label, and is never
        # written again. New code uses DISBURSED, which carries an AdvanceDisbursement row.
        ('PAID', 'Paid'),
        ('RECOVERED', 'Recovered'),
        ('REJECTED', 'Rejected'),
        ('CANCELLED', 'Cancelled'),
    ]

    # See EmployeeLoan.RECOVERABLE_STATUSES — same reasoning, same reason it is a constant.
    #
    # APPROVED used to be here, with a TODO to remove it. Approving an advance authorises
    # handing the money over; it does not hand it over. Recovering from an approved but
    # undisbursed advance takes an installment out of the salary of somebody who has received
    # nothing — the employee is repaying a loan they never got. Recovery starts when the money
    # actually leaves, which is what AdvanceDisbursement records and what sets DISBURSED.
    #
    # Run `manage.py audit_advance_recovery` to see advances that were recovered against under
    # the old rule before relying on this.
    RECOVERABLE_STATUSES = ('DISBURSED',)

    # Exists and is not finished. PAID is included because historical rows may still carry
    # it: it is the retired value DISBURSED replaced, and a statistic that dropped it would
    # under-report every advance paid out before this module existed.
    LIVE_STATUSES = ('APPROVED', 'DISBURSED', 'PAID')

    # The "paid out" bucket in a status breakdown. See EmployeeLoan.APPROVED_STATUSES —
    # same reasoning: DISBURSED is what PAID became, and a count of one without the other
    # reports zero for advances that plainly were paid.
    PAID_STATUSES = ('DISBURSED', 'PAID')
    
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
    
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default='DRAFT')
    
    approved_by = models.ForeignKey(EmployeeBasicInformation, on_delete=models.SET_NULL, null=True, blank=True, 
                                   related_name='approved_advances')
    approved_at = models.DateTimeField(null=True, blank=True)
    
    reason = models.TextField(blank=True)
    # Matches EmployeeLoan.purpose so both modules report purpose the same way.
    purpose = models.CharField(max_length=30, blank=True, choices=BORROWING_PURPOSE_CHOICES)
    remarks = models.TextField(blank=True)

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
        self.remaining_balance = self.advance_amount - self.total_recovered
        super().save(*args, **kwargs)
    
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
    
class PayrollRecordSystemGenerated(models.Model):
    """Individual employee payroll record for a pay period"""
    payroll_run = models.ForeignKey(PayrollRun, on_delete=models.CASCADE, related_name='payroll_records_system_generated')
    employee = models.ForeignKey(EmployeeBasicInformation, on_delete=models.CASCADE, related_name='payroll_records_systen_generated')
    
    # Salary components
    base_salary = models.DecimalField(max_digits=15, decimal_places=2, default=0)

    allowances = models.JSONField(default=dict,null=True,blank=True)
    overtime = models.JSONField(default=dict,null=True,blank=True)
    bonuses = models.JSONField(default=dict,null=True,blank=True)
    remaining_amount_after_company_tax_policy = models.JSONField(default=dict,null=True,blank=True)
    total_allowances = models.DecimalField(max_digits=15, decimal_places=2, default=0)
    
    gross_salary = models.DecimalField(max_digits=15, decimal_places=2, default=0) 
    
    # Deductions
    regular_deductions = models.JSONField(default=dict,null=True,blank=True)
    tax_deductions = models.JSONField(default=dict,null=True,blank=True)
    loan_deductions = models.JSONField(default=dict,null=True,blank=True)
    advance_deductions = models.JSONField(default=dict,null=True,blank=True)
    outstanding_deductions = models.JSONField(default=dict,null=True,blank=True)
    outstanding_deductions_for_current_month = models.JSONField(default=dict,null=True,blank=True)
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


    def calculate_gross_salary(self):
        self.gross_salary = max(0,Decimal(self.total_allowances + self.base_salary ).quantize(Decimal('1'), rounding=ROUND_HALF_UP))
    
    def calculate_net_salary(self):
        """Calculate net salary after deductions"""
        self.net_salary = max(0,Decimal(self.gross_salary - self.total_deductions ).quantize(Decimal('1'), rounding=ROUND_HALF_UP))
    
    def recalculate_totals(self):
        """Recalculate gross and net salary"""
        self.calculate_total_allowances()
        self.calculate_total_deductions()
        self.calculate_gross_salary()
        self.calculate_net_salary()
    
    def save(self, *args, **kwargs):
        if not kwargs.pop('skip_recalculate', False):
            self.recalculate_totals()
        super().save(*args, **kwargs)
    
    def __str__(self):
        return f"{self.employee.employee_id} - {self.payroll_run.run_name}"

class PayrollRecord(models.Model):
    """Individual employee payroll record for a pay period"""
    payroll_run = models.ForeignKey(PayrollRun, on_delete=models.CASCADE, related_name='payroll_records')
    employee = models.ForeignKey(EmployeeBasicInformation, on_delete=models.CASCADE, related_name='payroll_records')
    
    # Salary components
    base_salary = models.DecimalField(max_digits=15, decimal_places=2, default=0)

    allowances = models.JSONField(default=dict,null=True,blank=True)
    overtime = models.JSONField(default=dict,null=True,blank=True)
    bonuses = models.JSONField(default=dict,null=True,blank=True)
    remaining_amount_after_company_tax_policy = models.JSONField(default=dict,null=True,blank=True)
    total_allowances = models.DecimalField(max_digits=15, decimal_places=2, default=0)
    
    gross_salary = models.DecimalField(max_digits=15, decimal_places=2, default=0) 
    
    # Deductions
    regular_deductions = models.JSONField(default=dict,null=True,blank=True)
    tax_deductions = models.JSONField(default=dict,null=True,blank=True)
    loan_deductions = models.JSONField(default=dict,null=True,blank=True)
    advance_deductions = models.JSONField(default=dict,null=True,blank=True)
    outstanding_deductions = models.JSONField(default=dict,null=True,blank=True)
    outstanding_deductions_for_current_month = models.JSONField(default=dict,null=True,blank=True)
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
        verbose_name = "Payroll Record"
        verbose_name_plural = "Payroll Records"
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


    def calculate_gross_salary(self):
        self.gross_salary = max(0,Decimal(self.total_allowances + self.base_salary ).quantize(Decimal('1'), rounding=ROUND_HALF_UP))
    
    def calculate_net_salary(self):
        """Calculate net salary after deductions"""
        self.net_salary = max(0,Decimal(self.gross_salary - self.total_deductions ).quantize(Decimal('1'), rounding=ROUND_HALF_UP))
    
    def recalculate_totals(self):
        """Recalculate gross and net salary"""
        self.calculate_total_allowances()
        self.calculate_total_deductions()
        self.calculate_gross_salary()
        self.calculate_net_salary()
    
    def save(self, *args, **kwargs):
        if not kwargs.pop('skip_recalculate', False):
            self.recalculate_totals()
        super().save(*args, **kwargs)
    
    def __str__(self):
        return f"{self.employee.employee_id} - {self.payroll_run.run_name}"
    
class LoanRepayment(models.Model):
    """Loan repayment records"""
    loan = models.ForeignKey(EmployeeLoan, on_delete=models.CASCADE, related_name='repayments')
    pay_period = models.ForeignKey(PayPeriod, on_delete=models.SET_NULL, null=True, blank=True)
    payroll_record = models.ForeignKey(PayrollRecord, on_delete=models.CASCADE, null=True, blank=True)
    
    repayment_date = models.DateField()
    amount_paid = models.DecimalField(max_digits=15, decimal_places=2, validators=[MinValueValidator(0)])
    
    principal_amount = models.DecimalField(max_digits=15, decimal_places=2, validators=[MinValueValidator(0)])
    interest_amount = models.DecimalField(max_digits=15, decimal_places=2, default=0, validators=[MinValueValidator(0)]) # type: ignore
    
    remarks = models.TextField(blank=True)
    
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    
    class Meta:
        verbose_name = "Loan Repayment"
        verbose_name_plural = "Loan Repayments"
        ordering = ['-repayment_date']
    
    def __str__(self):
        return f"{self.loan.employee.employee_id} - {self.repayment_date} - {self.amount_paid}"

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
    MODULE_CHOICES = [
        (MODULE_LOAN, 'Loan'),
        (MODULE_SALARY_ADVANCE, 'Salary Advance'),
    ]

    company = models.ForeignKey(Company, on_delete=models.CASCADE,
                                related_name='application_templates')
    module = models.CharField(max_length=20, choices=MODULE_CHOICES)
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
    """

    SOURCE_PAYROLL_ACCRUAL = 'PAYROLL_ACCRUAL'
    SOURCE_PAYROLL_DISB = 'PAYROLL_DISB'
    SOURCE_EMP_LOAN_DISB = 'EMP_LOAN_DISB'
    SOURCE_EMP_ADV_DISB = 'EMP_ADV_DISB'

    SOURCE_TYPE_CHOICES = [
        (SOURCE_PAYROLL_ACCRUAL, 'Payroll Accrual'),
        (SOURCE_PAYROLL_DISB, 'Payroll Disbursement'),
        (SOURCE_EMP_LOAN_DISB, 'Employee Loan Disbursement'),
        (SOURCE_EMP_ADV_DISB, 'Employee Advance Disbursement'),
    ]

    STATUS_POSTED = 'POSTED'
    STATUS_REVERSED = 'REVERSED'
    STATUS_FAILED = 'FAILED'

    STATUS_CHOICES = [
        (STATUS_POSTED, 'Posted'),
        (STATUS_REVERSED, 'Reversed'),
        (STATUS_FAILED, 'Failed'),
    ]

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
