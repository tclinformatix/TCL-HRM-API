from rest_framework import serializers
from .models import *
from service_payroll.models import EmployeeSalaryStructure
from decimal import Decimal


class SalaryIncrementRequestSerializer(serializers.ModelSerializer):
    employee_name = serializers.SerializerMethodField()
    current_salary = serializers.SerializerMethodField()
    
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
    requested_increment = serializers.DecimalField(
        source='salary_increment_request.increment_by',
        max_digits=15,
        decimal_places=2,
        read_only=True
    )
    request_status = serializers.CharField(
        source='salary_increment_request.status',
        read_only=True
    )
    
    # Signatory layer details
    signatory_layer_number = serializers.IntegerField(
        source='signatory.signatory_layer', 
        read_only=True
    )
    signatory_details = serializers.SerializerMethodField()
    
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
    employee_details = serializers.SerializerMethodField()
    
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
            'requested_increment',
            'request_status',
            'signatory',
            'signatory_layer_number',
            'signatory_details',
            'status',
            'status_display',
            'action_by',
            'action_by_details',
            'recommended_salary_increment',
            'recommended_salary_structure',
            'recommended_salary_structure_name',
            'recommended_designation',
            'recommended_designation_title',
            'effective_recommendations',
            'comments',
            'created_at',
            'updated_at'
        ]
        read_only_fields = ['id', 'created_at', 'updated_at']
    
    def get_signatory_details(self, obj):
        """Get all signatories in this layer with their details"""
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
        
    def get_employee_details(self,obj):
        if obj.salary_increment_request.employee:
            return {
                'company':obj.salary_increment_request.employee.employee_company.pk,
                'location': obj.salary_increment_request.employee.employee_working_location.pk,
                'current_salary_structure': EmployeeSalaryStructure.objects.get(employee=obj.salary_increment_request.employee).salary_structure.pk,
                'designation': obj.salary_increment_request.employee.employee_designation.pk
            }
