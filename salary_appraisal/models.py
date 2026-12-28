from django.db import models
from django.core.exceptions import ValidationError
from business_company.models import Company,Designation,CompanyLocation,CompanyDepartment
from employee.models import EmployeeBasicInformation
from service_payroll.models import SalaryStructure
from service_payroll.models import PayrollSettings
from django.core.validators import MinValueValidator
from decimal import Decimal, ROUND_HALF_UP


# Create your models here.

APPRAISAL_ACTION_TYPES = [
    ('promotion', 'Promotion'),
    ('demotion', 'Demotion'),
    ('salary_change', 'Salary Change'),
]


def salary_appraisal_document_path(instance, filename):
    return f'salary_appraisal/appraisals/{instance.employee.employee_id}/{filename}'


def salary_increment_document_path(instance, filename):
    return f'salary_appraisal/increment_requests/{instance.employee.employee_id}/{filename}'


class CompanySalaryAppraisalSettings(models.Model):

    company = models.OneToOneField(Company,on_delete=models.CASCADE,related_name='salary_appraisal_settings')
    policy = models.DecimalField(max_digits=15, decimal_places=2, default=0, validators=[MinValueValidator(0)])
    date = models.IntegerField(default=1)
    month = models.IntegerField(default=1)

    skip_employees = models.ManyToManyField(EmployeeBasicInformation)

    class Meta:
        verbose_name = 'Company Salary Appraisal Settings'

    def __str__(self):
        return f"Salary increment settings for the company: {self.company.name}"


class SalaryAppraisal(models.Model):

    CATEGORY = [
        ('increment', 'INCREMENT'),
        ('decrement', 'DECREMENT'),
        ('no_change', 'NO CHANGE'),
    ]

    ACTION_TYPES = APPRAISAL_ACTION_TYPES

    STATUS_CHOICES = [
        ('Pending', 'Pending'),
        ('Approved', 'Approved'),
        ('Rejected', 'Rejected'),
    ]

    APPROVAL_STATUS_CHOICES = [
        ('draft', 'Draft'),
        ('pending', 'Pending'),
        ('approved', 'Approved'),
        ('rejected', 'Rejected'),
    ]

    company = models.ForeignKey(Company, on_delete=models.CASCADE,null=True,blank=True)
    employee = models.ForeignKey(EmployeeBasicInformation,on_delete=models.CASCADE,related_name='employee_salary_appraisal',null=True,blank=True)
    action_type = models.CharField(max_length=30,default='salary_change',choices=APPRAISAL_ACTION_TYPES,
                                   help_text="What is applied: a promotion, a demotion, or only a salary change")
    appraisal_type = models.CharField(max_length=50,default='increment',choices=CATEGORY,
                                      help_text="Direction of the salary change")

    current_designation = models.ForeignKey(Designation,on_delete=models.DO_NOTHING,null=True,blank=True,related_name='salary_appraisal_current_designation')
    current_salary_structure = models.ForeignKey(SalaryStructure,on_delete=models.DO_NOTHING,null=True,blank=True,related_name='salary_appraisal_current_salary_structure')
    current_salary = models.DecimalField(max_digits=15, decimal_places=2, default=0, validators=[MinValueValidator(0)],null=True,blank=True)
    current_working_location = models.ForeignKey(CompanyLocation,on_delete=models.DO_NOTHING,null=True,blank=True,related_name='salary_appraisal_current_working_location')
    current_department = models.ForeignKey(CompanyDepartment,on_delete=models.DO_NOTHING,null=True,blank=True,related_name='salary_appraisal_current_department')
    
    change_by = models.DecimalField(max_digits=15, decimal_places=2, default=0, validators=[MinValueValidator(0)])

    final_salary = models.DecimalField(max_digits=15, decimal_places=2, default=0, validators=[MinValueValidator(0)],null=True,blank=True)
    final_designation = models.ForeignKey(Designation,on_delete=models.DO_NOTHING,null=True,blank=True,related_name='salary_appraisal_final_designation')
    final_salary_structure = models.ForeignKey(SalaryStructure,on_delete=models.DO_NOTHING,null=True,blank=True,related_name='salary_appraisal_final_salary_structure')
    final_working_location = models.ForeignKey(CompanyLocation,on_delete=models.DO_NOTHING,null=True,blank=True,related_name='salary_appraisal_final_working_location')
    final_department = models.ForeignKey(CompanyDepartment,on_delete=models.DO_NOTHING,null=True,blank=True,related_name='salary_appraisal_final_department')

    effective_from = models.DateField(blank=True,null=True)
    effective_to = models.DateField(blank=True,null=True)

    document = models.FileField(upload_to=salary_appraisal_document_path,max_length=255,null=True,blank=True,
                                help_text="Supporting document HR attached")

    is_applied = models.BooleanField(default=False, help_text="Whether the appraisal has been applied when hr approved it")
    applied_at = models.DateTimeField(null=True, blank=True, help_text="When the appraisal was applied, when hr approved it")

    approval_status = models.CharField(max_length=20,null=True,blank=True,choices=APPROVAL_STATUS_CHOICES,
                                       help_text="Where the ERP signatory chain stands. Empty for automated appraisals and those made before approval existed")
    exclude_from_policy = models.BooleanField(null=True,blank=True,
                                              help_text="Whether approval adds the employee to (or removes them from) the yearly policy's skip list")

    auto_created = models.BooleanField(default=False,help_text="For system generated appraisal, which is auto")
    auto_created_approval_status = models.CharField(max_length=100,default='Pending',choices=STATUS_CHOICES)

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = 'Salary Appraisal'

    @property
    def may_be_applied(self):
        """False while a signatory chain has yet to approve it, or has rejected it."""
        return self.approval_status in (None, 'approved')

    @property
    def workflow_status(self):
        if self.is_applied:
            return 'applied'
        return 'scheduled' if self.may_be_applied else None

    def get_final_salary(self):
        change_by = self.change_by
        if self.appraisal_type == 'no_change':
            return self.current_salary
        if self.appraisal_type == 'increment' or self.appraisal_type == 'INCREMENT':
            return self.current_salary + (self.current_salary * Decimal((change_by)/100))
        else:
            return max(0,self.current_salary - (self.current_salary * Decimal((change_by)/100)))
        
    def __str__(self):
        return f"Employee {self.employee.employee_full_name()}({self.employee.employee_id}): Appraisal Type: {self.appraisal_type}. Change: {self.change_by}%. Final salary: {self.final_salary}"
    

SALARY_INCREMENT_STATUS_CHOICES = [
    ('draft', 'Draft'),
    ('pending', 'Pending'),
    ('approved', 'Approved'),
    ('rejected', 'Rejected'),
    ('cancelled', 'Cancelled'),
]

# An employee may hold only one request in any of these states at a time.
OPEN_SALARY_INCREMENT_STATUSES = ('draft', 'pending')


class SalaryIncrementRequest(models.Model):
    """
    A salary increment for one employee, raised by the employee or by HR on their behalf.

    Every final value is set while the request is a draft. Submitting routes it through
    the ERP signatory engine (task type ``salary_increment_request``); once the chain
    approves it, the increment is applied on ``effective_from``.
    """

    STATUS_CHOICES = SALARY_INCREMENT_STATUS_CHOICES

    # Set only on older requests; a request no longer depends on the company's settings.
    salary_increment_settings = models.ForeignKey(CompanySalaryAppraisalSettings,on_delete=models.SET_NULL,null=True,blank=True)

    company = models.ForeignKey(Company, on_delete=models.CASCADE, related_name='salary_increment_request')
    employee = models.ForeignKey(EmployeeBasicInformation,on_delete=models.CASCADE,related_name='salary_increment_request')
    status = models.CharField(max_length=50,default='draft',choices=STATUS_CHOICES,)
    created_by_hr = models.BooleanField(default=False)

    current_salary = models.DecimalField(max_digits=15, decimal_places=2, default=0, validators=[MinValueValidator(0)],null=True,blank=True)
    increment_percentage = models.DecimalField(max_digits=15, decimal_places=2, default=0, validators=[MinValueValidator(0)])

    is_final_salary_fixed = models.BooleanField(
        default=False,
        help_text="The final salary was entered directly: keep it exactly and work the percentage out from it",
    )

    final_salary_structure = models.ForeignKey(SalaryStructure,on_delete=models.DO_NOTHING,null=True,blank=True,related_name='salary_increment_request_final_salary_structure')
    final_designation = models.ForeignKey(Designation,on_delete=models.DO_NOTHING,null=True,blank=True,related_name='salary_increment_request_final_designation')
    
    final_increment = models.DecimalField(max_digits=15, decimal_places=2, default=0, validators=[MinValueValidator(0)],null=True,blank=True)
    final_salary = models.DecimalField(max_digits=15, decimal_places=2, default=0, validators=[MinValueValidator(0)],null=True,blank=True)

    final_working_location = models.ForeignKey(CompanyLocation,null=True,blank=True,on_delete=models.DO_NOTHING,related_name='salary_increment_request_final_working_location')
    final_department = models.ForeignKey(CompanyDepartment,null=True,blank=True,on_delete=models.DO_NOTHING,related_name='salary_increment_request_final_department')

    effective_from = models.DateField(blank=True,null=True)
    effective_to = models.DateField(blank=True,null=True)
    remarks = models.TextField(blank=True,null=True)
    document = models.FileField(upload_to=salary_increment_document_path,max_length=255,null=True,blank=True,
                                help_text="Supporting document HR attached. Never shown to the employee")

    is_applied = models.BooleanField( default=False,)
    applied_at = models.DateTimeField(null=True,blank=True)

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    def clean(self):
        super().clean()
        if self.status in OPEN_SALARY_INCREMENT_STATUSES and SalaryIncrementRequest.objects.filter(
            employee=self.employee, status__in=OPEN_SALARY_INCREMENT_STATUSES
        ).exclude(pk=self.pk).exists():
            raise ValidationError("Employee already has an open salary increment request")

    def save(self,*args, **kwargs):
        self.clean()
        self.calculate_final_salary()
        update_fields = kwargs.get('update_fields')
        if update_fields is not None:
            kwargs['update_fields'] = set(update_fields) | {
                'increment_percentage', 'final_increment', 'final_salary', 'updated_at',
            }
        super().save(*args, **kwargs)

    def calculate_final_salary(self):
        current_salary = self.current_salary or Decimal('0')
        if self.is_final_salary_fixed:
            self.final_increment = self.final_salary - current_salary
            self.increment_percentage = self.percentage_for(current_salary, self.final_salary)
            return
        self.final_increment = current_salary * (self.increment_percentage or Decimal('0')) / Decimal('100')
        self.final_salary = current_salary + self.final_increment

    @staticmethod
    def percentage_for(current_salary, final_salary):
        if not current_salary:
            return Decimal('0')
        percentage = (final_salary - current_salary) * Decimal('100') / current_salary
        return percentage.quantize(Decimal('0.01'), rounding=ROUND_HALF_UP)

    class Meta:
        verbose_name = 'Salary Increment Request'

    @property
    def employee_requested_final_salary(self): 
        if self.is_final_salary_fixed:
            return self.final_salary
        increment_percentage = self.increment_percentage
        final_salary =  self.current_salary + (self.current_salary * Decimal((increment_percentage/100)))
        return final_salary

    def __str__(self):
        return f"Employee: {self.employee.employee_full_name()} requested for a salary increment of {self.increment_percentage}%. Current Salary: {self.current_salary}. Salary After Increment: {self.employee_requested_final_salary}. Status: {self.status}"

class SalaryChangeHistory(models.Model):

    employee = models.ForeignKey(EmployeeBasicInformation,on_delete=models.CASCADE,related_name='salary_change_history')
    change_type = models.CharField(max_length=30,default='salary_change',choices=APPRAISAL_ACTION_TYPES,
                                   help_text="What was applied: a promotion, a demotion, or only a salary change")

    current_salary = models.DecimalField(max_digits=15, decimal_places=2, default=0, validators=[MinValueValidator(0)],null=True,blank=True)
    current_designation = models.ForeignKey(Designation,on_delete=models.DO_NOTHING,null=True,blank=True,related_name='salary_history_current_designation')
    current_working_location = models.ForeignKey(CompanyLocation,on_delete=models.DO_NOTHING,null=True,blank=True,related_name='salary_history_current_working_location')
    current_department = models.ForeignKey(CompanyDepartment,on_delete=models.DO_NOTHING,null=True,blank=True,related_name='salary_history_current_department')
    current_salary_structure = models.ForeignKey(SalaryStructure,on_delete=models.DO_NOTHING,null=True,blank=True,related_name='salary_history_current_salary_structure')

    final_salary = models.DecimalField(max_digits=15, decimal_places=2, default=0, validators=[MinValueValidator(0)],null=True,blank=True)
    final_designation = models.ForeignKey(Designation,on_delete=models.DO_NOTHING,null=True,blank=True,related_name='salary_history_final_designation')
    final_working_location = models.ForeignKey(CompanyLocation,on_delete=models.DO_NOTHING,null=True,blank=True,related_name='salary_history_final_working_location')
    final_department = models.ForeignKey(CompanyDepartment,on_delete=models.DO_NOTHING,null=True,blank=True,related_name='salary_history_final_department')
    final_salary_structure = models.ForeignKey(SalaryStructure,on_delete=models.DO_NOTHING,null=True,blank=True,related_name='salary_history_final_salary_structure')

    fiscal_start_year = models.IntegerField(null=True, blank=True)
    fiscal_end_year = models.IntegerField(null=True, blank=True)

    effective_from = models.DateField(blank=True,null=True)
    effective_to = models.DateField(blank=True,null=True)

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    def save(self, *args, **kwargs):

        #set fiscal start and end year
        employee_company = self.employee.employee_company
        payroll_settings = PayrollSettings.objects.get(company=employee_company)

        self.fiscal_start_year = payroll_settings.fiscal_start.year
        self.fiscal_end_year = payroll_settings.fiscal_end.year
        super().save()

    class Meta:
        verbose_name = 'Salary Change History'

    def __str__(self):
        return f"Employee: {self.employee.employee_full_name()}({self.employee.employee_id}) -> final salary: {self.final_salary}, salary before increment/decrement: {self.current_salary}"
