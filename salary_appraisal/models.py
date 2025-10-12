from django.db import models
from django.core.exceptions import ValidationError
from business_company.models import Company,Designation
from employee.models import EmployeeBasicInformation
from service_payroll.models import SalaryStructure
from service_payroll.models import PayrollSettings
from django.core.validators import MinValueValidator

# Create your models here.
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
    
    change_by = models.DecimalField(max_digits=15, decimal_places=2, default=0, validators=[MinValueValidator(0)],null=True,blank=True)

    final_salary = models.DecimalField(max_digits=15, decimal_places=2, default=0, validators=[MinValueValidator(0)],null=True,blank=True)
    final_designation = models.ForeignKey(Designation,on_delete=models.DO_NOTHING,null=True,blank=True,related_name='salary_appraisal_final_designation')
    final_salary_structure = models.ForeignKey(SalaryStructure,on_delete=models.DO_NOTHING,null=True,blank=True,related_name='salary_appraisal_final_salary_structure')

    effective_from = models.DateField(blank=True,null=True)
    effective_to = models.DateField(blank=True,null=True)

    is_applied = models.BooleanField(default=False, help_text="Whether the appraisal has been applied")
    applied_at = models.DateTimeField(null=True, blank=True, help_text="When the appraisal was applied")

    def get_final_salary(self):
        if self.appraisal_type == 'increment' or self.appraisal_type == 'INCREMENT':
            return self.current_salary + self.change_by
        else:
            return self.current_salary - self.change_by
        
    def __str__(self):
        return f"Employee {self.employee.employee_full_name()}({self.employee.employee_id}): Appraisal Type: {self.appraisal_type}. Change: {self.change_by}. Final salary: {self.final_salary}"




class SalaryIncrementRequest(models.Model):

    '''Employee always will requests for increment.'''

    STATUS_CHOICES = [
        ('Pending', 'Pending'),
        ('Approved', 'Approved'),
        ('Rejected', 'Rejected'),
        ('Cancelled', 'Cancelled'),
    ]

    company = models.ForeignKey(Company, on_delete=models.CASCADE, related_name='salary_increment_request')
    employee = models.ForeignKey(EmployeeBasicInformation,on_delete=models.CASCADE,related_name='salary_increment_request')
    status = models.CharField(max_length=50,default='Pending',choices=STATUS_CHOICES,)

    current_salary = models.DecimalField(max_digits=15, decimal_places=2, default=0, validators=[MinValueValidator(0)],null=True,blank=True)
    increment_by = models.DecimalField(max_digits=15, decimal_places=2, default=0, validators=[MinValueValidator(0)],null=True,blank=True)

    final_salary_structure = models.ForeignKey(SalaryStructure,on_delete=models.DO_NOTHING,null=True,blank=True,related_name='salary_increment_request_final_salary_structure')
    final_designation = models.ForeignKey(Designation,on_delete=models.DO_NOTHING,null=True,blank=True,related_name='salary_increment_request_final_designation')
    
    final_increment = models.DecimalField(max_digits=15, decimal_places=2, default=0, validators=[MinValueValidator(0)],null=True,blank=True)
    final_salary = models.DecimalField(max_digits=15, decimal_places=2, default=0, validators=[MinValueValidator(0)],null=True,blank=True)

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


    @property
    def employee_requested_final_salary(self): 
        return self.current_salary + self.increment_by
    
    def __str__(self):
        return f"Employee: {self.employee.employee_full_name()} requested for a salary increment of {self.increment_by}. Current Salary: {self.current_salary}. Salary After Increment: {self.employee_requested_final_salary}. Status: {self.status}"

class SalaryChangeHistory(models.Model):

    employee = models.ForeignKey(EmployeeBasicInformation,on_delete=models.CASCADE,related_name='salary_change_history')

    current_salary = models.DecimalField(max_digits=15, decimal_places=2, default=0, validators=[MinValueValidator(0)],null=True,blank=True)
    current_designation = models.ForeignKey(Designation,on_delete=models.DO_NOTHING,null=True,blank=True,related_name='salary_history_current_designation')
    current_salary_structure = models.ForeignKey(SalaryStructure,on_delete=models.DO_NOTHING,null=True,blank=True,related_name='salary_history_current_salary_structure')

    final_salary = models.DecimalField(max_digits=15, decimal_places=2, default=0, validators=[MinValueValidator(0)],null=True,blank=True)
    final_designation = models.ForeignKey(Designation,on_delete=models.DO_NOTHING,null=True,blank=True,related_name='salary_history_final_designation')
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
    signatory = models.ForeignKey(SalaryIncrementSignatoryLayer, on_delete=models.CASCADE)
    status = models.CharField(max_length=50, default='Pending', choices=APPROVAL_STATUS_CHOICES)
    comments = models.JSONField(default=dict,blank=True,help_text="Store method-specific fields as JSON")

    action_by = models.ForeignKey(EmployeeBasicInformation,null=True,blank=True,on_delete=models.DO_NOTHING)
    recommended_salary_structure = models.ForeignKey(SalaryStructure,on_delete=models.DO_NOTHING,null=True,blank=True,related_name='salary_increment_approval_recommended_salary_structure')
    recommended_salary_increment = models.DecimalField(max_digits=15, decimal_places=2, default=0, validators=[MinValueValidator(0)],null=True,blank=True)
    recommended_designation = models.ForeignKey(Designation,on_delete=models.DO_NOTHING,null=True,blank=True,related_name='salary_increment_approval_recommended_designation')


    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    def __str__(self):
        return f"Approval Layer for Salary Increment Request{self.salary_increment_request} - {self.signatory}"
    
    @staticmethod
    def get_current_approval_layer(salary_increment_request):
        return SalaryIncrementSignatoryApprovalLayer.objects.filter(salary_increment_request=salary_increment_request, status='Pending').order_by('signatory__signatory_layer').first()
    
    @staticmethod
    def get_current_approval_layer_people(salary_increment_request):
        current_layer = SalaryIncrementSignatoryApprovalLayer.get_current_approval_layer(salary_increment_request)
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
            previous_approval_layer = SalaryIncrementSignatoryApprovalLayer.objects.get(
                salary_increment_request=self.salary_increment_request,
                signatory__signatory_layer=previous_layer_number
            )
            return previous_approval_layer.status == 'Approved'
        except SalaryIncrementSignatoryApprovalLayer.DoesNotExist:
            return True
        
    @staticmethod
    def get_final_effective_recommendations(salary_increment_request):
        """
        Get the final effective recommendations by cascading through ALL approved layers.
        Each field (increment, structure, designation) is taken from the highest approved 
        layer that provided it. If no layer provided a value, use the original employee request.
        
        This is used when the final layer approves to determine what values to save.
        """
        # Get all approved layers, ordered from lowest to highest
        approved_layers = SalaryIncrementSignatoryApprovalLayer.objects.filter(
            salary_increment_request=salary_increment_request,
            status='Approved'
        ).select_related(
            'signatory',
            'action_by',
            'recommended_salary_structure',
            'recommended_designation'
        ).order_by('signatory__signatory_layer')
        
        # Initialize with None
        final_increment = None
        final_increment_layer = None
        final_increment_action_by = None
        
        final_structure = None
        final_structure_layer = None
        final_structure_action_by = None
        
        final_designation = None
        final_designation_layer = None
        final_designation_action_by = None
        
        layers_applied = []
        
        # Cascade through all approved layers
        # Each field is overridden by the last layer that provided it
        for layer in approved_layers:
            layer_info = {
                'layer_number': layer.signatory.signatory_layer,
                'action_by': layer.action_by.employee_full_name() if layer.action_by else None,
                'changes_made': []
            }
            
            # Check and override salary increment
            if layer.recommended_salary_increment is not None and layer.recommended_salary_increment > 0:
                final_increment = layer.recommended_salary_increment
                final_increment_layer = layer.signatory.signatory_layer
                final_increment_action_by = layer.action_by
                layer_info['changes_made'].append('salary_increment')
            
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
            
            if layer_info['changes_made']:
                layers_applied.append(layer_info)
        
        # If no layers provided values, return None to use original employee request
        if not layers_applied:
            return {
                'has_recommendations': False,
                'use_original_request': True,
                'final_salary_increment': None,
                'final_salary_structure': None,
                'final_designation': None,
                'layers_applied': []
            }
        
        return {
            'has_recommendations': True,
            'use_original_request': False,
            'final_salary_increment': {
                'value': final_increment,
                'source_layer': final_increment_layer,
                'action_by': {
                    'id': final_increment_action_by.employee_id if final_increment_action_by else None,
                    'employee_id': final_increment_action_by.employee_id if final_increment_action_by else None,
                    'name': final_increment_action_by.employee_full_name() if final_increment_action_by else None
                } if final_increment_action_by else None
            } if final_increment is not None else None,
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
            'original_request': {
                'salary_increment': salary_increment_request.increment_by,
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
        """
        current_layer_number = self.signatory.signatory_layer
        
        # Get all approved layers before current layer
        approved_layers = SalaryIncrementSignatoryApprovalLayer.objects.filter(
            salary_increment_request=self.salary_increment_request,
            signatory__signatory_layer__lt=current_layer_number,
            status='Approved'
        ).select_related(
            'signatory',
            'action_by',
            'recommended_salary_structure',
            'recommended_designation'
        ).order_by('signatory__signatory_layer')
        
        # Initialize with None
        effective_increment = None
        effective_increment_layer = None
        effective_structure = None
        effective_structure_layer = None
        effective_designation = None
        effective_designation_layer = None
        
        # Cascade through approved layers
        for layer in approved_layers:
            if layer.recommended_salary_increment is not None and layer.recommended_salary_increment > 0:
                effective_increment = layer.recommended_salary_increment
                effective_increment_layer = layer.signatory.signatory_layer
            
            if layer.recommended_salary_structure is not None:
                effective_structure = layer.recommended_salary_structure
                effective_structure_layer = layer.signatory.signatory_layer
            
            if layer.recommended_designation is not None:
                effective_designation = layer.recommended_designation
                effective_designation_layer = layer.signatory.signatory_layer
        
        return {
            'current_layer': current_layer_number,
            'effective_salary_increment': {
                'value': effective_increment,
                'source_layer': effective_increment_layer,
                'original_request': self.salary_increment_request.increment_by
            },
            'effective_salary_structure': {
                'value': {
                    'id': effective_structure.employee_id if effective_structure else None,
                    'name': effective_structure.structure_name if effective_structure else None
                } if effective_structure else None,
                'source_layer': effective_structure_layer
            },
            'effective_designation': {
                'value': {
                    'id': effective_designation.employee_id if effective_designation else None,
                    'title': effective_designation.title if effective_designation else None
                } if effective_designation else None,
                'source_layer': effective_designation_layer
            }
        }
        