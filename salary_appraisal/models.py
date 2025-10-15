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

class CompanySalaryAppraisalSettings(models.Model):

    company = models.OneToOneField(Company,on_delete=models.CASCADE,related_name='salary_appraisal_settings')
    policy = models.IntegerField(default=0)
    date = models.DateField(null=True,blank=True,default='2025-07-01')
    is_department_lead_first_signatory = models.BooleanField(default=True)

    class Meta:
        verbose_name = 'Company Salary Appraisal Settings'

    def __str__(self):
        return f"Salary increment settings for the company: {self.company.name} with department lead first signatory: {self.is_department_lead_first_signatory}"


class SalaryAppraisal(models.Model):

    CATEGORY = [
        ('increment', 'INCREMENT'),
        ('decrement', 'DECREMENT')
    ]
    company = models.ForeignKey(Company, on_delete=models.CASCADE,null=True,blank=True)
    employee = models.ForeignKey(EmployeeBasicInformation,on_delete=models.CASCADE,related_name='employee_salary_appraisal',null=True,blank=True)
    appraisal_type = models.CharField(max_length=50,default='increment',choices=CATEGORY)

    current_designation = models.ForeignKey(Designation,on_delete=models.DO_NOTHING,null=True,blank=True,related_name='salary_appraisal_current_designation')
    current_salary_structure = models.ForeignKey(SalaryStructure,on_delete=models.DO_NOTHING,null=True,blank=True,related_name='salary_appraisal_current_salary_structure')
    current_salary = models.DecimalField(max_digits=15, decimal_places=2, default=0, validators=[MinValueValidator(0)],null=True,blank=True)
    current_working_location = models.ForeignKey(CompanyLocation,on_delete=models.DO_NOTHING,null=True,blank=True,related_name='salary_appraisal_current_working_location')
    current_department = models.ForeignKey(CompanyDepartment,on_delete=models.DO_NOTHING,null=True,blank=True,related_name='salary_appraisal_current_department')
    
    change_by = models.IntegerField(default=0)
    change_amount = models.DecimalField(max_digits=15, decimal_places=2, default=0, validators=[MinValueValidator(0)],null=True,blank=True)

    final_salary = models.DecimalField(max_digits=15, decimal_places=2, default=0, validators=[MinValueValidator(0)],null=True,blank=True)
    final_designation = models.ForeignKey(Designation,on_delete=models.DO_NOTHING,null=True,blank=True,related_name='salary_appraisal_final_designation')
    final_salary_structure = models.ForeignKey(SalaryStructure,on_delete=models.DO_NOTHING,null=True,blank=True,related_name='salary_appraisal_final_salary_structure')
    final_working_location = models.ForeignKey(CompanyLocation,on_delete=models.DO_NOTHING,null=True,blank=True,related_name='salary_appraisal_final_working_location')
    final_department = models.ForeignKey(CompanyDepartment,on_delete=models.DO_NOTHING,null=True,blank=True,related_name='salary_appraisal_final_department')

    effective_from = models.DateField(blank=True,null=True)
    effective_to = models.DateField(blank=True,null=True)

    is_applied = models.BooleanField(default=False, help_text="Whether the appraisal has been applied")
    applied_at = models.DateTimeField(null=True, blank=True, help_text="When the appraisal was applied")

    class Meta:
        verbose_name = 'Salary Appraisal'

    def get_final_salary(self):
        if self.appraisal_type == 'increment' or self.appraisal_type == 'INCREMENT':
            change_by = self.change_by
            return self.current_salary + (self.current_salary * Decimal((change_by)/100))
        else:
            return max(0,self.current_salary - (self.current_salary * Decimal((change_by)/100)))
        
    def __str__(self):
        return f"Employee {self.employee.employee_full_name()}({self.employee.employee_id}): Appraisal Type: {self.appraisal_type}. Change: {self.change_by}%, (amount: {self.change_amount}). Final salary: {self.final_salary}"
    

class SalaryIncrementRequest(models.Model):

    '''Employee always will requests for increment.'''

    STATUS_CHOICES = [
        ('Pending', 'Pending'),
        ('Approved', 'Approved'),
        ('Rejected', 'Rejected'),
        ('Cancelled', 'Cancelled'),
    ]

    salary_increment_settings = models.ForeignKey(CompanySalaryAppraisalSettings,on_delete=models.CASCADE,null=False,blank=False)

    company = models.ForeignKey(Company, on_delete=models.CASCADE, related_name='salary_increment_request')
    employee = models.ForeignKey(EmployeeBasicInformation,on_delete=models.CASCADE,related_name='salary_increment_request')
    status = models.CharField(max_length=50,default='Pending',choices=STATUS_CHOICES,)

    current_salary = models.DecimalField(max_digits=15, decimal_places=2, default=0, validators=[MinValueValidator(0)],null=True,blank=True)
    increment_percentage = models.IntegerField(default=0)
    increment_amount = models.DecimalField(max_digits=15, decimal_places=2, default=0, validators=[MinValueValidator(0)],null=True,blank=True)

    final_salary_structure = models.ForeignKey(SalaryStructure,on_delete=models.DO_NOTHING,null=True,blank=True,related_name='salary_increment_request_final_salary_structure')
    final_designation = models.ForeignKey(Designation,on_delete=models.DO_NOTHING,null=True,blank=True,related_name='salary_increment_request_final_designation')
    
    final_increment = models.DecimalField(max_digits=15, decimal_places=2, default=0, validators=[MinValueValidator(0)],null=True,blank=True)
    final_salary = models.DecimalField(max_digits=15, decimal_places=2, default=0, validators=[MinValueValidator(0)],null=True,blank=True)

    final_working_location = models.ForeignKey(CompanyLocation,null=True,blank=True,on_delete=models.DO_NOTHING,related_name='salary_increment_request_final_working_location')
    final_department = models.ForeignKey(CompanyDepartment,null=True,blank=True,on_delete=models.DO_NOTHING,related_name='salary_increment_request_final_department')

    hr_approved = models.BooleanField(default=False)
    effective_from = models.DateField(blank=True,null=True)
    effective_to = models.DateField(blank=True,null=True)

    is_applied = models.BooleanField( default=False,)
    applied_at = models.DateTimeField(null=True,blank=True)

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    def clean(self):
        super().clean()
        if SalaryIncrementRequest.objects.filter(employee=self.employee,status='Pending').exclude(pk=self.pk).exists():
            raise ValidationError("Employee already has a pending request")
        
    def save(self,*args, **kwargs):
        self.clean()
        super().save()

    class Meta:
        verbose_name = 'Salary Increment Request'

    @property
    def employee_requested_final_salary(self): 
        increment_percentage = self.increment_percentage
        final_salary =  self.current_salary + (self.current_salary * Decimal((increment_percentage/100)))
        return final_salary
    
    def __str__(self):
        return f"Employee: {self.employee.employee_full_name()} requested for a salary increment of {self.increment_percentage}%. Current Salary: {self.current_salary}. Salary After Increment: {self.employee_requested_final_salary}. Status: {self.status}"

class SalaryChangeHistory(models.Model):

    employee = models.ForeignKey(EmployeeBasicInformation,on_delete=models.CASCADE,related_name='salary_change_history')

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


class SalaryIncrementSignatoryLayer(models.Model):

    company = models.ForeignKey(Company, on_delete=models.CASCADE, related_name='salary_increment_signatory_layers')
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
        
        if SalaryIncrementSignatoryLayer.objects.filter(
            company=self.company,
            signatory_layer=self.signatory_layer
        ).exclude(pk=self.pk).exists():
            raise ValidationError(
                f"A signatory layer with number {self.signatory_layer} already exists for this company."
            )
        
        existing_layers = SalaryIncrementSignatoryLayer.objects.filter(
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
                existing_layers = SalaryIncrementSignatoryLayer.objects.filter(
                    company=self.company,
                    signatory=employee
                ).exclude(pk=self.pk)
                
                if existing_layers.exists():
                    raise ValidationError(
                        f"Employee {employee} is already assigned to another signatory layer for this company."
                    )
                
    def validate_employees_not_in_other_layers(self, employees):

        for employee in employees:
            existing_layers = SalaryIncrementSignatoryLayer.objects.filter(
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
        return f"Salary Increment Signatory Layer: {self.company.name} - Layer {self.signatory_layer}"

    def _get_lowest_layer(self):
        lowest_layer = SalaryIncrementSignatoryLayer.objects.filter(company=self.company).order_by('signatory_layer').first()
        return lowest_layer
    
    def _get_highest_layer(self):
        highest_layer = SalaryIncrementSignatoryLayer.objects.filter(company=self.company).order_by('-signatory_layer').first()
        return highest_layer

    @staticmethod
    def get_employee_signatory_layers(employee, company):
        return SalaryIncrementSignatoryLayer.objects.filter(company=company,signatory__in=[employee])
    
    @staticmethod
    def is_employee_in_highest_layer(employee, company):
        highest_layer = SalaryIncrementSignatoryLayer.objects.filter(company=company).order_by('-signatory_layer').first()
        if highest_layer:
            return highest_layer.signatory.filter(employee_id=employee.employee_id).exists()
        return False

    class Meta:
        verbose_name = "Salary Increment Signatory Layer"
        verbose_name_plural = "Salary Increment Signatory Layers"
        ordering = ['company', 'signatory_layer']

class SalaryIncrementSignatoryApprovalLayer(models.Model):

    APPROVAL_STATUS_CHOICES = [
        ('Pending', 'Pending'),
        ('Approved', 'Approved'),
        ('Rejected', 'Rejected'),
    ]

    salary_increment_request = models.ForeignKey(SalaryIncrementRequest,on_delete=models.CASCADE,related_name='salary_increment_signatory_approval_layer')
    signatory = models.ForeignKey(SalaryIncrementSignatoryLayer, on_delete=models.CASCADE,null=True,blank=True)
    department_lead = models.ManyToManyField(EmployeeBasicInformation,blank=True, related_name='department_lead_approvals')
    status = models.CharField(max_length=50, default='Pending', choices=APPROVAL_STATUS_CHOICES)
    comments = models.JSONField(default=dict,blank=True,help_text="Store method-specific fields as JSON")

    action_by = models.ForeignKey(EmployeeBasicInformation,null=True,blank=True,on_delete=models.DO_NOTHING)
    recommended_salary_structure = models.ForeignKey(SalaryStructure,on_delete=models.DO_NOTHING,null=True,blank=True,related_name='salary_increment_approval_recommended_salary_structure')
    recommended_salary_increment_percentage = models.IntegerField(default=0,blank=True,null=True)
    recommended_salary_increment_amount = models.DecimalField(max_digits=15, decimal_places=2, default=0, validators=[MinValueValidator(0)],null=True,blank=True)
    recommended_designation = models.ForeignKey(Designation,on_delete=models.DO_NOTHING,null=True,blank=True,related_name='salary_increment_approval_recommended_designation')
    recommended_working_location = models.ForeignKey(CompanyLocation,on_delete=models.DO_NOTHING,null=True,blank=True,related_name='salary_increment_approval_recommended_working_location')
    recommended_department = models.ForeignKey(CompanyDepartment,on_delete=models.DO_NOTHING,null=True,blank=True,related_name='salary_increment_approval_recommended_department')


    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    def __str__(self):
        if self.signatory:
            return f"Approval Layer for Salary Increment Request {self.salary_increment_request.pk} - Layer {self.signatory.signatory_layer}"
        else:
            dept_leads_count = self.department_lead.count()
            return f"Approval Layer for Salary Increment Request {self.salary_increment_request.pk} - Department Leads ({dept_leads_count})"
    
    @staticmethod
    def get_current_approval_layer(salary_increment_request):

        all_layers = SalaryIncrementSignatoryApprovalLayer.objects.filter(
            salary_increment_request=salary_increment_request,
            status='Pending'
        ).prefetch_related('department_lead')
        
        for layer in all_layers:
            if layer.department_lead.exists() and not layer.signatory:
                return layer
        
        return SalaryIncrementSignatoryApprovalLayer.objects.filter(
            salary_increment_request=salary_increment_request,
            status='Pending',
            signatory__isnull=False
        ).order_by('signatory__signatory_layer').first()
    
    @staticmethod
    def get_current_approval_layer_people(salary_increment_request):
        current_layer = SalaryIncrementSignatoryApprovalLayer.get_current_approval_layer(salary_increment_request)
        
        if not current_layer:
            return EmployeeBasicInformation.objects.none()

        if current_layer.department_lead.exists() and not current_layer.signatory:
            return current_layer.department_lead.all()
        
        if current_layer.signatory:
            return current_layer.signatory.signatory.all()
        
        return EmployeeBasicInformation.objects.none()
    
    def is_previous_layer_approved(self):
        
        if self.department_lead.exists() and not self.signatory:
            return True
        
        # If this is a signatory layer
        if self.signatory:
            current_layer_number = self.signatory.signatory_layer
            
            # Check if this is layer 1
            if current_layer_number == 1:
                # Check if there's a department lead layer
                department_lead_layer = SalaryIncrementSignatoryApprovalLayer.objects.filter(
                    salary_increment_request=self.salary_increment_request,
                    signatory__isnull=True
                ).prefetch_related('department_lead').first()
                
                if department_lead_layer and department_lead_layer.department_lead.exists():
                    # Department lead layer exists, check if it's approved
                    return department_lead_layer.status == 'Approved'
                else:
                    return True  # No department lead layer, so layer 1 is first
            
            # For other layers, check the previous signatory layer
            previous_layer_number = current_layer_number - 1
            
            try:
                previous_approval_layer = SalaryIncrementSignatoryApprovalLayer.objects.get(
                    salary_increment_request=self.salary_increment_request,
                    signatory__signatory_layer=previous_layer_number
                )
                return previous_approval_layer.status == 'Approved'
            except SalaryIncrementSignatoryApprovalLayer.DoesNotExist:
                return True
        
        return True
    
    def is_department_lead_layer(self):
        """Check if this is a department lead layer"""
        return self.department_lead.exists() and not self.signatory
    
    def is_signatory_layer(self):
        """Check if this is a signatory layer"""
        return self.signatory is not None
    
    @staticmethod
    def get_department_leads_for_employee(employee):

        if not employee.employee_department:
            return EmployeeBasicInformation.objects.none()
        
        department = employee.employee_department
        
        # Get the highest designation weight in this department for management positions
        from django.db.models import Max
        
        highest_weight = Designation.objects.filter(
            department=department,
            is_management=True
        ).aggregate(Max('designation_weight'))['designation_weight__max']
        
        if highest_weight is None:
            return EmployeeBasicInformation.objects.none()
        
        # Get all designations with this highest weight and is_management=True
        eligible_designations = Designation.objects.filter(
            department=department,
            designation_weight=highest_weight,
            is_management=True
        )
        
        # Get all employees with these designations in this department
        department_leads = EmployeeBasicInformation.objects.filter(
            employee_department=department,
            employee_designation__in=eligible_designations,
            employee_status='Active'
        )
        
        return department_leads
    
    @staticmethod
    def get_final_effective_recommendations(salary_increment_request):
        
        # Initialize with None
        final_increment_percentage = None
        final_increment_layer = None
        final_increment_action_by = None

        final_increment_amount = None
        final_increment_amount_layer = None
        final_increment_amount_action_by = None
        
        final_structure = None
        final_structure_layer = None
        final_structure_action_by = None
        
        final_designation = None
        final_designation_layer = None
        final_designation_action_by = None
        
        final_working_location = None
        final_working_location_layer = None
        final_working_location_action_by = None
        
        final_department = None
        final_department_layer = None
        final_department_action_by = None
        
        layers_applied = []
        
        # Check if there's an approved department lead layer (optional - only if setting is enabled)
        try:
            department_lead_layer = SalaryIncrementSignatoryApprovalLayer.objects.filter(
                salary_increment_request=salary_increment_request,
                status='Approved',
                signatory__isnull=True
            ).prefetch_related('department_lead').first()
            
            if department_lead_layer and department_lead_layer.department_lead.exists():
                layer_info = {
                    'layer_number': 'Department Lead',
                    'action_by': department_lead_layer.action_by.employee_full_name() if department_lead_layer.action_by else None,
                    'changes_made': []
                }
                
                # Check department lead recommendations
                if department_lead_layer.recommended_salary_increment_percentage is not None and department_lead_layer.recommended_salary_increment_percentage > 0:
                    final_increment_percentage = department_lead_layer.recommended_salary_increment_percentage
                    final_increment_layer = 'Department Lead'
                    final_increment_action_by = department_lead_layer.action_by
                    layer_info['changes_made'].append('salary_increment_percentage')

                if department_lead_layer.recommended_salary_increment_amount is not None and department_lead_layer.recommended_salary_increment_amount > 0:
                    final_increment_amount = department_lead_layer.recommended_salary_increment_amount
                    final_increment_amount_layer = 'Department Lead'
                    final_increment_amount_action_by = department_lead_layer.action_by
                    layer_info['changes_made'].append('salary_increment_amount')
                
                if department_lead_layer.recommended_salary_structure is not None:
                    final_structure = department_lead_layer.recommended_salary_structure
                    final_structure_layer = 'Department Lead'
                    final_structure_action_by = department_lead_layer.action_by
                    layer_info['changes_made'].append('salary_structure')
                
                if department_lead_layer.recommended_designation is not None:
                    final_designation = department_lead_layer.recommended_designation
                    final_designation_layer = 'Department Lead'
                    final_designation_action_by = department_lead_layer.action_by
                    layer_info['changes_made'].append('designation')
                
                if department_lead_layer.recommended_working_location is not None:
                    final_working_location = department_lead_layer.recommended_working_location
                    final_working_location_layer = 'Department Lead'
                    final_working_location_action_by = department_lead_layer.action_by
                    layer_info['changes_made'].append('working_location')
                
                if department_lead_layer.recommended_department is not None:
                    final_department = department_lead_layer.recommended_department
                    final_department_layer = 'Department Lead'
                    final_department_action_by = department_lead_layer.action_by
                    layer_info['changes_made'].append('department')
                
                if layer_info['changes_made']:
                    layers_applied.append(layer_info)
        except Exception:
            # No department lead layer exists, continue with signatory layers only
            pass
        
        # Get approved signatory layers (this works regardless of whether dept lead exists)
        approved_layers = SalaryIncrementSignatoryApprovalLayer.objects.filter(
            salary_increment_request=salary_increment_request,
            status='Approved',
            signatory__isnull=False
        ).select_related(
            'signatory',
            'action_by',
            'recommended_salary_structure',
            'recommended_designation',
            'recommended_working_location',
            'recommended_department'
        ).order_by('signatory__signatory_layer')
        
        # Cascade through all approved signatory layers
        for layer in approved_layers:
            layer_info = {
                'layer_number': layer.signatory.signatory_layer,
                'action_by': layer.action_by.employee_full_name() if layer.action_by else None,
                'changes_made': []
            }
            
            # Check and override salary increment percentage
            if layer.recommended_salary_increment_percentage is not None and layer.recommended_salary_increment_percentage > 0:
                final_increment_percentage = layer.recommended_salary_increment_percentage
                final_increment_layer = layer.signatory.signatory_layer
                final_increment_action_by = layer.action_by
                layer_info['changes_made'].append('salary_increment_percentage')

            if layer.recommended_salary_increment_amount is not None and layer.recommended_salary_increment_amount > 0:
                final_increment_amount = layer.recommended_salary_increment_amount
                final_increment_amount_layer = layer.signatory.signatory_layer
                final_increment_amount_action_by = layer.action_by
                layer_info['changes_made'].append('salary_increment_amount')
            
            # Check and override salary structure
            if layer.recommended_salary_structure is not None:
                final_structure = layer.recommended_salary_structure
                final_structure_layer = layer.signatory.signatory_layer
                final_structure_action_by = layer.action_by
                layer_info['changes_made'].append('salary_structure')
            
            # Check and override designation
            if layer.recommended_designation is not None:
                final_designation = layer.recommended_designation
                final_designation_layer = layer.signatory.signatory_layer
                final_designation_action_by = layer.action_by
                layer_info['changes_made'].append('designation')
            
            # Check and override working location
            if layer.recommended_working_location is not None:
                final_working_location = layer.recommended_working_location
                final_working_location_layer = layer.signatory.signatory_layer
                final_working_location_action_by = layer.action_by
                layer_info['changes_made'].append('working_location')
            
            # Check and override department
            if layer.recommended_department is not None:
                final_department = layer.recommended_department
                final_department_layer = layer.signatory.signatory_layer
                final_department_action_by = layer.action_by
                layer_info['changes_made'].append('department')
            
            if layer_info['changes_made']:
                layers_applied.append(layer_info)
        
        # If no layers provided values, return None to use original employee request
        if not layers_applied:
            return {
                'has_recommendations': False,
                'use_original_request': True,
                'final_salary_increment_percentage': None,
                'final_salary_structure': None,
                'final_designation': None,
                'final_working_location': None,
                'final_department': None,
                'final_increment_amount':None,
                'layers_applied': []
            }
        
        return {
            'has_recommendations': True,
            'use_original_request': False,
            'final_salary_increment_percentage': {
                'value': final_increment_percentage,
                'source_layer': final_increment_layer,
                'action_by': {
                    'id': final_increment_action_by.employee_id if final_increment_action_by else None,
                    'employee_id': final_increment_action_by.employee_id if final_increment_action_by else None,
                    'name': final_increment_action_by.employee_full_name() if final_increment_action_by else None
                } if final_increment_action_by else None
            } if final_increment_percentage is not None else None,
            'final_salary_increment_amount': {
                'value': final_increment_amount,
                'source_layer': final_increment_amount_layer,
                'action_by': {
                    'id': final_increment_amount_action_by.employee_id if final_increment_amount_action_by else None,
                    'employee_id': final_increment_amount_action_by.employee_id if final_increment_amount_action_by else None,
                    'name': final_increment_amount_action_by.employee_full_name() if final_increment_amount_action_by else None
                } if final_increment_amount_action_by else None
            } if final_increment_amount is not None else None,
            'final_salary_structure': {
                'value': final_structure,
                'source_layer': final_structure_layer,
                'action_by': {
                    'id': final_structure_action_by.employee_id if final_structure_action_by else None,
                    'employee_id': final_structure_action_by.employee_id if final_structure_action_by else None,
                    'name': final_structure_action_by.employee_full_name() if final_structure_action_by else None
                } if final_structure_action_by else None
            } if final_structure is not None else None,
            'final_designation': {
                'value': final_designation,
                'source_layer': final_designation_layer,
                'action_by': {
                    'id': final_designation_action_by.employee_id if final_designation_action_by else None,
                    'employee_id': final_designation_action_by.employee_id if final_designation_action_by else None,
                    'name': final_designation_action_by.employee_full_name() if final_designation_action_by else None
                } if final_designation_action_by else None
            } if final_designation is not None else None,
            'final_working_location': {
                'value': final_working_location,
                'source_layer': final_working_location_layer,
                'action_by': {
                    'id': final_working_location_action_by.employee_id if final_working_location_action_by else None,
                    'employee_id': final_working_location_action_by.employee_id if final_working_location_action_by else None,
                    'name': final_working_location_action_by.employee_full_name() if final_working_location_action_by else None
                } if final_working_location_action_by else None
            } if final_working_location is not None else None,
            'final_department': {
                'value': final_department,
                'source_layer': final_department_layer,
                'action_by': {
                    'id': final_department_action_by.employee_id if final_department_action_by else None,
                    'employee_id': final_department_action_by.employee_id if final_department_action_by else None,
                    'name': final_department_action_by.employee_full_name() if final_department_action_by else None
                } if final_department_action_by else None
            } if final_department is not None else None,
            'original_request': {
                'salary_increment_percentage': salary_increment_request.increment_percentage,
                'current_salary': salary_increment_request.current_salary,
                'requested_final_salary': salary_increment_request.employee_requested_final_salary
            },
            'layers_applied': layers_applied,
            'total_layers_processed': len(layers_applied)
        }


    def get_effective_recommendations_for_current_layer(self):
        """
        Get effective recommendations visible to the current layer.
        Shows what values are currently effective based on all approved layers before this one.
        Includes department lead layer if it exists and is approved.
        """
        # This only works for signatory layers, not department lead layers
        if not self.signatory:
            return None
        
        current_layer_number = self.signatory.signatory_layer
        
        # Initialize with None
        effective_increment_percentage = None
        effective_increment_layer = None
        effective_increment_amount = None
        effective_increment_amount_layer = None
        effective_structure = None
        effective_structure_layer = None
        effective_designation = None
        effective_designation_layer = None
        effective_working_location = None
        effective_working_location_layer = None
        effective_department = None
        effective_department_layer = None
        
        # Check if there's an approved department lead layer (optional)
        try:
            department_lead_layer = SalaryIncrementSignatoryApprovalLayer.objects.filter(
                salary_increment_request=self.salary_increment_request,
                status='Approved',
                signatory__isnull=True
            ).prefetch_related('department_lead').first()
            
            if department_lead_layer and department_lead_layer.department_lead.exists():
                # Apply department lead recommendations first
                if department_lead_layer.recommended_salary_increment_percentage is not None and department_lead_layer.recommended_salary_increment_percentage > 0:
                    effective_increment_percentage = department_lead_layer.recommended_salary_increment_percentage
                    effective_increment_layer = 'Department Lead'

                if department_lead_layer.recommended_salary_increment_amount is not None and department_lead_layer.recommended_salary_increment_amount > 0:
                    effective_increment_amount = department_lead_layer.recommended_salary_increment_amount
                    effective_increment_amount_layer = 'Department Lead'
                
                if department_lead_layer.recommended_salary_structure is not None:
                    effective_structure = department_lead_layer.recommended_salary_structure
                    effective_structure_layer = 'Department Lead'
                
                if department_lead_layer.recommended_designation is not None:
                    effective_designation = department_lead_layer.recommended_designation
                    effective_designation_layer = 'Department Lead'
                
                if department_lead_layer.recommended_working_location is not None:
                    effective_working_location = department_lead_layer.recommended_working_location
                    effective_working_location_layer = 'Department Lead'
                
                if department_lead_layer.recommended_department is not None:
                    effective_department = department_lead_layer.recommended_department
                    effective_department_layer = 'Department Lead'
        except Exception:
            # No department lead layer exists, continue with signatory layers only
            pass
        
        # Get all approved signatory layers before current layer
        approved_layers = SalaryIncrementSignatoryApprovalLayer.objects.filter(
            salary_increment_request=self.salary_increment_request,
            signatory__signatory_layer__lt=current_layer_number,
            status='Approved',
            signatory__isnull=False
        ).select_related(
            'signatory',
            'action_by',
            'recommended_salary_structure',
            'recommended_designation',
            'recommended_working_location',
            'recommended_department'
        ).order_by('signatory__signatory_layer')
        
        # Cascade through approved signatory layers (override department lead if applicable)
        for layer in approved_layers:
            if layer.recommended_salary_increment_percentage is not None and layer.recommended_salary_increment_percentage > 0:
                effective_increment_percentage = layer.recommended_salary_increment_percentage
                effective_increment_layer = layer.signatory.signatory_layer

            if layer.recommended_salary_increment_amount is not None and layer.recommended_salary_increment_amount > 0:
                effective_increment_amount = layer.recommended_salary_increment_amount
                effective_increment_amount_layer = layer.signatory.signatory_layer
            
            if layer.recommended_salary_structure is not None:
                effective_structure = layer.recommended_salary_structure
                effective_structure_layer = layer.signatory.signatory_layer
            
            if layer.recommended_designation is not None:
                effective_designation = layer.recommended_designation
                effective_designation_layer = layer.signatory.signatory_layer
            
            if layer.recommended_working_location is not None:
                effective_working_location = layer.recommended_working_location
                effective_working_location_layer = layer.signatory.signatory_layer
            
            if layer.recommended_department is not None:
                effective_department = layer.recommended_department
                effective_department_layer = layer.signatory.signatory_layer
        
        return {
            'current_layer': current_layer_number,
            'effective_salary_increment_percentage': {
                'value': effective_increment_percentage,
                'source_layer': effective_increment_layer,
                'original_request': self.salary_increment_request.increment_percentage
            },
            'effective_salary_increment_amount': {
                'value': effective_increment_amount,
                'source_layer': effective_increment_amount_layer,
                'original_request': self.salary_increment_request.increment_amount
            },
            'effective_salary_structure': {
                'value': {
                    'id': effective_structure.id if effective_structure else None,
                    'name': effective_structure.structure_name if effective_structure else None
                } if effective_structure else None,
                'source_layer': effective_structure_layer
            },
            'effective_designation': {
                'value': {
                    'id': effective_designation.id if effective_designation else None,
                    'title': effective_designation.title if effective_designation else None
                } if effective_designation else None,
                'source_layer': effective_designation_layer
            },
            'effective_working_location': {
                'value': {
                    'id': effective_working_location.id if effective_working_location else None,
                    'name': effective_working_location.name if effective_working_location else None
                } if effective_working_location else None,
                'source_layer': effective_working_location_layer
            },
            'effective_department': {
                'value': {
                    'id': effective_department.id if effective_department else None,
                    'name': effective_department.name if effective_department else None
                } if effective_department else None,
                'source_layer': effective_department_layer
            }
        }
    