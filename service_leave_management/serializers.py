from rest_framework import serializers
from .models import (
    CompanyLeavePolicy,
    CompanyLeaveSignatoryLayer,
    LeaveRequest,
    LeaveRequestApproval,
    EmployeeLeaveBalance
)
from business_company.models import CompanyDepartment
from employee.models import EmployeeBasicInformation

class CompanyLeavePolicySerializer(serializers.ModelSerializer):
    class Meta:
        model = CompanyLeavePolicy
        fields = '__all__'
        read_only_fields = ('created_at', 'updated_at')

class CompanyLeaveSignatoryLayerSerializer(serializers.ModelSerializer):
    signatory_name = serializers.SerializerMethodField()
    signatory_department_name = serializers.SerializerMethodField()
    signatory_location_name = serializers.SerializerMethodField()
    
    class Meta:
        model = CompanyLeaveSignatoryLayer
        fields = ['company_leave_policy','signatory_layer','signatory_location','signatory_department',
                  'signatory','created_at','updated_at','signatory_name','signatory_department_name','signatory_location_name']
   
    def get_signatory_name(self, obj):
        if obj.signatory:
            return f"{obj.signatory.employee_first_name} {obj.signatory.employee_last_name}".strip()
        return None
    
    def get_signatory_department_name(self, obj):
        if obj.signatory_department:
            return obj.signatory_department.name
        return None

    def get_signatory_location_name(self, obj):
        if obj.signatory_location:
            return obj.signatory_location.name
        return None

class LeaveRequestSerializer(serializers.ModelSerializer):
    employee_name = serializers.SerializerMethodField()
    leave_type = serializers.SerializerMethodField()
    excluded_days_info = serializers.SerializerMethodField()
    
    class Meta:
        model = LeaveRequest
        fields = '__all__'
        read_only_fields = ('created_at', 'updated_at', 'leave_days')
    
    def get_employee_name(self, obj):
        return f"{obj.employee.employee_first_name} {obj.employee.employee_last_name}".strip()
    
    def get_leave_type(self, obj):
        return obj.leave_policy.leave_type
    
    def get_excluded_days_info(self, obj):
        if obj.leave_start_date and obj.leave_end_date and obj.employee and obj.employee.employee_company:
            return obj.get_excluded_days_info()
        return None

class LeaveRequestApprovalSerializer(serializers.ModelSerializer):
    signatory_layer = serializers.SerializerMethodField()
    signatory_name = serializers.SerializerMethodField()
    leave_request_details = serializers.SerializerMethodField()
    
    class Meta:
        model = LeaveRequestApproval
        fields = '__all__'
        read_only_fields = ('created_at', 'updated_at')
    
    def get_signatory_layer(self, obj):
        """Get the signatory layer number, or 'Department Head' for dept head approvals"""
        if obj.signatory:
            return obj.signatory.signatory_layer
        elif obj.department_lead:
            return "Department Head"
        return None
    
    def get_signatory_name(self, obj):
        """Get the name of the person who needs to approve"""
        if obj.signatory and obj.signatory.signatory:
            signatory = obj.signatory.signatory
            return f"{signatory.employee_first_name} {signatory.employee_last_name}".strip()
        elif obj.department_lead:
            return f"{obj.department_lead.employee_first_name} {obj.department_lead.employee_last_name}".strip()
        elif obj.signatory and obj.signatory.signatory_department:
            return f"Department: {obj.signatory.signatory_department.name}"
        return None
    
    def get_leave_request_details(self, obj):
        """Get detailed information about the leave request"""
        leave_request = obj.leave_request
        return {
            "id": leave_request.id,
            "employee_id": leave_request.employee.employee_id,
            "employee_name": f"{leave_request.employee.employee_first_name} {leave_request.employee.employee_last_name}".strip(),
            "leave_type": leave_request.leave_policy.leave_type,
            "start_date": leave_request.leave_start_date,
            "end_date": leave_request.leave_end_date,
            "days": leave_request.leave_days,
            "reason": leave_request.leave_reason,
            "status": leave_request.status,
            "created_at": leave_request.created_at
        }


class LeaveRequestDetailSerializer(serializers.ModelSerializer):
    employee_name = serializers.SerializerMethodField()
    leave_type = serializers.SerializerMethodField()
    approvals = LeaveRequestApprovalSerializer(many=True, read_only=True)
    company_name = serializers.SerializerMethodField()
    department_name = serializers.SerializerMethodField()
    
    class Meta:
        model = LeaveRequest
        fields = '__all__'
        read_only_fields = ('created_at', 'updated_at', 'leave_days')
    
    def get_employee_name(self, obj):
        return f"{obj.employee.employee_first_name} {obj.employee.employee_last_name}".strip()
    
    def get_leave_type(self, obj):
        return obj.leave_policy.leave_type
    
    def get_company_name(self, obj):
        if obj.employee.employee_company:
            return obj.employee.employee_company.name
        return None
    
    def get_department_name(self, obj):
        if obj.employee.employee_department:
            return obj.employee.employee_department.name
        return None


class EmployeeLeaveBalanceSerializer(serializers.ModelSerializer):
    employee_name = serializers.SerializerMethodField()
    leave_type = serializers.SerializerMethodField()
    available_balance = serializers.SerializerMethodField()
    
    class Meta:
        model = EmployeeLeaveBalance
        fields = '__all__'
        read_only_fields = ('created_at', 'updated_at')
    
    def get_employee_name(self, obj):
        return f"{obj.employee.employee_first_name} {obj.employee.employee_last_name}".strip()
    
    def get_leave_type(self, obj):
        return obj.leave_policy.leave_type
    
    def get_available_balance(self, obj):
        return obj.get_available_balance()
    
    