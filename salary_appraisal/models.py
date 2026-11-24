from django.db import models
from django.core.exceptions import ValidationError
from business_company.models import Company,Designation,CompanyLocation,CompanyDepartment
from employee.models import EmployeeBasicInformation
from service_payroll.models import SalaryStructure
from service_payroll.models import PayrollSettings
from django.core.validators import MinValueValidator
from django.db.models import Max
from decimal import Decimal


# Create your models here.

APPRAISAL_ACTION_TYPES = [
    ('promotion', 'Promotion'),
    ('demotion', 'Demotion'),
    ('salary_change', 'Salary Change'),
]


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

    is_applied = models.BooleanField(default=False, help_text="Whether the appraisal has been applied when hr approved it")
    applied_at = models.DateTimeField(null=True, blank=True, help_text="When the appraisal was applied, when hr approved it")

    auto_created = models.BooleanField(default=False,help_text="For system generated appraisal, which is auto")
    auto_created_approval_status = models.CharField(max_length=100,default='Pending',choices=STATUS_CHOICES)

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = 'Salary Appraisal'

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

    salary_increment_settings = models.ForeignKey(CompanySalaryAppraisalSettings,on_delete=models.CASCADE,null=False,blank=False)

    company = models.ForeignKey(Company, on_delete=models.CASCADE, related_name='salary_increment_request')
    employee = models.ForeignKey(EmployeeBasicInformation,on_delete=models.CASCADE,related_name='salary_increment_request')
    status = models.CharField(max_length=50,default='draft',choices=STATUS_CHOICES,)
    created_by_hr = models.BooleanField(default=False)

    current_salary = models.DecimalField(max_digits=15, decimal_places=2, default=0, validators=[MinValueValidator(0)],null=True,blank=True)
    increment_percentage = models.DecimalField(max_digits=15, decimal_places=2, default=0, validators=[MinValueValidator(0)])

    final_salary_structure = models.ForeignKey(SalaryStructure,on_delete=models.DO_NOTHING,null=True,blank=True,related_name='salary_increment_request_final_salary_structure')
    final_designation = models.ForeignKey(Designation,on_delete=models.DO_NOTHING,null=True,blank=True,related_name='salary_increment_request_final_designation')
    
    final_increment = models.DecimalField(max_digits=15, decimal_places=2, default=0, validators=[MinValueValidator(0)],null=True,blank=True)
    final_salary = models.DecimalField(max_digits=15, decimal_places=2, default=0, validators=[MinValueValidator(0)],null=True,blank=True)

    final_working_location = models.ForeignKey(CompanyLocation,null=True,blank=True,on_delete=models.DO_NOTHING,related_name='salary_increment_request_final_working_location')
    final_department = models.ForeignKey(CompanyDepartment,null=True,blank=True,on_delete=models.DO_NOTHING,related_name='salary_increment_request_final_department')

    effective_from = models.DateField(blank=True,null=True)
    effective_to = models.DateField(blank=True,null=True)
    remarks = models.TextField(blank=True,null=True)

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
            kwargs['update_fields'] = set(update_fields) | {'final_increment', 'final_salary', 'updated_at'}
        super().save(*args, **kwargs)

    def calculate_final_salary(self):
        current_salary = self.current_salary or Decimal('0')
        self.final_increment = current_salary * (self.increment_percentage or Decimal('0')) / Decimal('100')
        self.final_salary = current_salary + self.final_increment

    class Meta:
        verbose_name = 'Salary Increment Request'

    @property
    def employee_requested_final_salary(self): 
        increment_percentage = self.increment_percentage
        final_salary =  self.current_salary + (self.current_salary * Decimal((increment_percentage/100)))
        return final_salary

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
