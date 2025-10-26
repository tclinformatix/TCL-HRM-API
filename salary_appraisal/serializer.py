from rest_framework import serializers
from .models import *
from service_payroll.models import EmployeeSalaryStructure
from decimal import Decimal

class CompanySalaryAppraisalSettingsSerializer(serializers.ModelSerializer):
    company_name = serializers.CharField(source='company.name', read_only=True)
    skip_employees = serializers.PrimaryKeyRelatedField(
        many=True,
        queryset=EmployeeBasicInformation.objects.all(),
        required=False  
    )
    
    class Meta:
        model = CompanySalaryAppraisalSettings
        fields = [
            'id',
            'company',
            'company_name',
            'policy',
            'date',
            'month',
            'skip_employees',
            'is_department_lead_first_signatory',
        ]
        read_only_fields = ['id']
    
    def validate_company(self, value):
        """Ensure company exists"""
        if not Company.objects.filter(pk=value.pk).exists():
            raise serializers.ValidationError("Company does not exist")
        return value
    
    def validate_policy(self, value):
        """Validate policy value"""
        if value < 0:
            raise serializers.ValidationError("Policy value cannot be negative")
        return value

class SalaryAppraisalSerializer(serializers.ModelSerializer):
    employee_name = serializers.SerializerMethodField()
    class Meta:
        model = SalaryAppraisal
        fields = '__all__'

    def get_employee_name(self, obj):
        if obj.employee:
            return obj.employee.employee_full_name()
        else:
            return ""

class SalaryIncrementRequestSerializer(serializers.ModelSerializer):
    employee_name = serializers.SerializerMethodField()
    current_salary = serializers.SerializerMethodField()
    approved_layers = serializers.SerializerMethodField()
    
    class Meta:
        model = SalaryIncrementRequest
        fields = '__all__'
        read_only_fields = ('created_at', 'updated_at')
    
    def get_employee_name(self, obj):
        if obj.employee:
            return obj.employee.employee_full_name()
        else:
            return ""
        
    def get_current_salary(self,obj):
        if obj.employee:
            return EmployeeSalaryStructure.objects.get(employee=obj.employee).salary_amount
        else:
            return Decimal('0.00')
        
    def get_approved_layers(self, obj):
        approved_layers = SalaryIncrementSignatoryApprovalLayer.objects.filter(
            salary_increment_request=obj
        ).select_related('signatory', 'action_by').prefetch_related('department_lead')
        
        result = []
        
        for layer_obj in approved_layers:
            department_names = set()
            for lead in layer_obj.department_lead.all():
                department_names.add(lead.employee_full_name())
            if layer_obj.department_lead.exists() and not layer_obj.signatory:
                result.append({
                    'layer': 'Department Lead',
                    'name': list(department_names),
                    'status': layer_obj.status,
                    'action_by': {
                        'id': layer_obj.action_by.employee_id if layer_obj.action_by else None,
                        'employee_id': layer_obj.action_by.employee_id if layer_obj.action_by else None,
                        'name': layer_obj.action_by.employee_full_name() if layer_obj.action_by else None
                    } if layer_obj.action_by else None,
                    'approved_percentage': layer_obj.recommended_salary_increment_percentage
                })
            # Handle Signatory layers
            elif layer_obj.signatory:
                signatory_names = set()
                for signatory in layer_obj.signatory.signatory.all():
                    signatory_names.add(signatory.employee_full_name())
                result.append({
                    'layer': layer_obj.signatory.signatory_layer,
                    'name': list(signatory_names),
                    'status': layer_obj.status,
                    'action_by': {
                        'id': layer_obj.action_by.employee_id if layer_obj.action_by else None,
                        'employee_id': layer_obj.action_by.employee_id if layer_obj.action_by else None,
                        'name': layer_obj.action_by.employee_full_name() if layer_obj.action_by else None
                    } if layer_obj.action_by else None,
                    'approved_percentage': layer_obj.recommended_salary_increment_percentage
                })
        
        # Sort: Department Lead first, then signatory layers in descending order
        result.sort(key=lambda x: (
            0 if x['layer'] == 'Department Lead' else 1,  
            -x['layer'] if isinstance(x['layer'], int) else 0 
        ))
        
        return result
        
class SalaryIncrementSignatoryLayerSerializer(serializers.ModelSerializer):
    company_name = serializers.CharField(source='company.name', read_only=True)
    signatory_details = serializers.SerializerMethodField()
    signatory_count = serializers.SerializerMethodField()
    
    class Meta:
        model = SalaryIncrementSignatoryLayer
        fields = ['id', 'company', 'company_name', 'signatory_layer', 
                 'signatory', 'signatory_details', 'signatory_count', 
                 'created_at', 'updated_at']
        read_only_fields = ['id', 'created_at', 'updated_at']
    
    def get_signatory_details(self, obj):
        return [
            {
                'employee_id': emp.employee_id,
                'name': emp.employee_full_name(),
                'designation': emp.employee_designation.title if emp.employee_designation else None
            }
            for emp in obj.signatory.all()
        ]
    
    def get_signatory_count(self, obj):
        return obj.signatory.count()
    

class SalaryIncrementSignatoryApprovalLayerSerializer(serializers.ModelSerializer):
    payroll_run_name = serializers.CharField(source='payroll_run.run_name', read_only=True)
    pay_period_name = serializers.CharField(source='payroll_run.pay_period.period_name', read_only=True)
    company_name = serializers.CharField(source='payroll_run.company.name', read_only=True)
    signatory_layer_number = serializers.IntegerField(source='signatory.signatory_layer', read_only=True)
    signatory_details = serializers.SerializerMethodField()
    status_display = serializers.CharField(source='get_status_display', read_only=True)
    action_by = serializers.SerializerMethodField()
    
    class Meta:
        model = SalaryIncrementSignatoryApprovalLayer
        fields = ['id', 'payroll_run', 'payroll_run_name', 'pay_period_name', 
                 'company_name', 'signatory', 'signatory_layer_number', 
                 'signatory_details', 'status', 'status_display', 'comments','action_by',
                 'created_at', 'updated_at']
        read_only_fields = ['id', 'created_at', 'updated_at']
    
    def get_signatory_details(self, obj):
        return [
            {
                'employee_id': emp.employee_id,
                'name': emp.employee_full_name(),
                'designation': emp.employee_designation.title if emp.employee_designation else None
            }
            for emp in obj.signatory.signatory.all()
        ]
    
    def get_action_by(self,obj):
        if obj.action_by:
            return f"{obj.action_by.employee_id} - {obj.action_by.employee_full_name()}"
        
class SalaryIncrementSignatoryApprovalLayerSerializer(serializers.ModelSerializer):
    # Salary Increment Request details
    employee_name = serializers.CharField(
        source='salary_increment_request.employee.employee_full_name', 
        read_only=True
    )
    employee_id = serializers.CharField(
        source='salary_increment_request.employee.employee_id', 
        read_only=True
    )
    company_name = serializers.CharField(
        source='salary_increment_request.company.name', 
        read_only=True
    )
    current_salary = serializers.DecimalField(
        source='salary_increment_request.current_salary',
        max_digits=15,
        decimal_places=2,
        read_only=True
    )
    requested_increment_percentage = serializers.DecimalField(
        source='salary_increment_request.increment_percentage',
        max_digits=15,
        decimal_places=2,
        read_only=True
    )
    request_status = serializers.CharField(
        source='salary_increment_request.status',
        read_only=True
    )
    
    signatory_layer_number = serializers.IntegerField(
        source='signatory.signatory_layer', 
        read_only=True,
        allow_null=True
    )
    signatory_details = serializers.SerializerMethodField()
    
    is_department_lead_layer = serializers.SerializerMethodField()
    department_lead_details = serializers.SerializerMethodField()
    all_department_leads = serializers.SerializerMethodField()
    
    # Approval layer details
    status_display = serializers.CharField(
        source='get_status_display', 
        read_only=True
    )
    action_by_details = serializers.SerializerMethodField()
    
    # Recommended details
    recommended_salary_structure_name = serializers.CharField(
        source='recommended_salary_structure.structure_name',
        read_only=True,
        allow_null=True
    )
    recommended_designation_title = serializers.CharField(
        source='recommended_designation.title',
        read_only=True,
        allow_null=True
    )
    recommended_working_location_name = serializers.CharField(
        source='recommended_working_location.name',
        read_only=True,
        allow_null=True
    )
    recommended_department_name = serializers.CharField(
        source='recommended_department.name',
        read_only=True,
        allow_null=True
    )
    employee_details = serializers.SerializerMethodField()
    approved_layers = serializers.SerializerMethodField()
    
    # Effective recommendations (cascading)
    effective_recommendations = serializers.SerializerMethodField()
    
    class Meta:
        model = SalaryIncrementSignatoryApprovalLayer
        fields = [
            'id',
            'employee_details',
            'salary_increment_request',
            'employee_name',
            'employee_id',
            'company_name',
            'current_salary',
            'requested_increment_percentage',
            'request_status',
            'approved_layers',
            'is_department_lead_layer',  
            'department_lead',  
            'department_lead_details',  
            'all_department_leads',  
            'signatory',
            'signatory_layer_number',
            'signatory_details',
            'status',
            'status_display',
            'action_by',
            'action_by_details',
            'recommended_salary_increment_percentage',
            'recommended_salary_structure',
            'recommended_salary_structure_name',
            'recommended_designation',
            'recommended_designation_title',
            'recommended_working_location',
            'recommended_working_location_name',
            'recommended_department',
            'recommended_department_name',
            'effective_recommendations',
            'comments',
            'created_at',
            'updated_at'
        ]
        read_only_fields = ['id', 'created_at', 'updated_at']
    
    def get_is_department_lead_layer(self, obj):
        """Check if this is a department lead layer"""
        return obj.department_lead.exists() and obj.signatory is None
    
    def get_signatory_details(self, obj):
        """Get all signatories in this layer with their details"""
        if obj.signatory:
            return [
                {
                    'id': emp.employee_id,
                    'employee_id': emp.employee_id,
                    'name': emp.employee_full_name(),
                    'designation': emp.employee_designation.title if emp.employee_designation else None,
                    'email': getattr(emp, 'email', None)
                }
                for emp in obj.signatory.signatory.all()
            ]
        return None
    
    def get_department_lead_details(self, obj):
        """Get details of all department leads in this layer"""
        if obj.department_lead.exists():
            return [
                {
                    'id': emp.employee_id,
                    'employee_id': emp.employee_id,
                    'name': emp.employee_full_name(),
                    'designation': emp.employee_designation.title if emp.employee_designation else None,
                    'designation_weight': emp.employee_designation.designation_weight if emp.employee_designation else None,
                    'email': getattr(emp, 'email', None)
                }
                for emp in obj.department_lead.all()
            ]
        return None
    
    def get_all_department_leads(self, obj):
        """Get all department leads with their approval status (for department lead layers)"""
        if obj.department_lead.exists() and not obj.signatory:
            return [
                {
                    'employee_id': emp.employee_id,
                    'name': emp.employee_full_name(),
                    'designation': emp.employee_designation.title if emp.employee_designation else None,
                    'is_approver': obj.action_by.employee_id == emp.employee_id if obj.action_by else False
                }
                for emp in obj.department_lead.all()
            ]
        return None
    
    def get_action_by_details(self, obj):
        """Get details of the employee who took action on this approval"""
        if obj.action_by:
            return {
                'id': obj.action_by.employee_id,
                'employee_id': obj.action_by.employee_id,
                'name': obj.action_by.employee_full_name(),
                'designation': obj.action_by.employee_designation.title if obj.action_by.employee_designation else None
            }
        return None
    
    def get_effective_recommendations(self, obj):
        """Get effective recommendations (cascading from all approved layers before this one)"""
        try:
            return obj.get_effective_recommendations_for_current_layer()
        except Exception as e:
            return None
        
    def get_employee_details(self, obj):
        if obj.salary_increment_request.employee:
            employee = obj.salary_increment_request.employee
            return {
                'company': employee.employee_company.pk,
                'location': employee.employee_working_location.pk if employee.employee_working_location else None,
                'current_salary_structure': EmployeeSalaryStructure.objects.get(employee=employee).salary_structure.pk,
                'designation': employee.employee_designation.pk if employee.employee_designation else None,
                'department': employee.employee_department.pk if employee.employee_department else None
            }
        return None
    
    def get_approved_layers(self, obj):
        approved_layers = SalaryIncrementSignatoryApprovalLayer.objects.filter(
            salary_increment_request=obj.salary_increment_request
        ).select_related('signatory', 'action_by').prefetch_related(
            'department_lead',
            'signatory__signatory'
        )
        result = []
        for layer_obj in approved_layers:
            if layer_obj.department_lead.exists() and not layer_obj.signatory:
                for lead in layer_obj.department_lead.all():
                    result.append({
                        'layer': 'Department Lead',
                        'name': lead.employee_full_name(),
                        'department': (
                            lead.department.department_name
                            if hasattr(lead, 'department') and lead.department
                            else None
                        ),
                        'status': layer_obj.status,
                        'action_by': {
                            'id': layer_obj.action_by.employee_id if layer_obj.action_by else None,
                            'employee_id': layer_obj.action_by.employee_id if layer_obj.action_by else None,
                            'name': layer_obj.action_by.employee_full_name() if layer_obj.action_by else None
                        } if layer_obj.action_by else None,
                        'approved_percentage': layer_obj.recommended_salary_increment_percentage
                    })
            elif layer_obj.signatory:
                for signatory in layer_obj.signatory.signatory.all():
                    result.append({
                        'layer': layer_obj.signatory.signatory_layer,
                        'name': signatory.employee_full_name(),
                        'department': (
                            signatory.department.department_name
                            if hasattr(signatory, 'department') and signatory.department
                            else None
                        ),
                        'status': layer_obj.status,
                        'action_by': {
                            'id': layer_obj.action_by.employee_id if layer_obj.action_by else None,
                            'employee_id': layer_obj.action_by.employee_id if layer_obj.action_by else None,
                            'name': layer_obj.action_by.employee_full_name() if layer_obj.action_by else None
                        } if layer_obj.action_by else None,
                        'approved_percentage': layer_obj.recommended_salary_increment_percentage
                    })
        result.sort(key=lambda x: (
            0 if x['layer'] == 'Department Lead' else 1,
            -x['layer'] if isinstance(x['layer'], int) else 0
        ))

        return result