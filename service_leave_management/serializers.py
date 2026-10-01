from rest_framework import serializers
from .models import (
    CompanyLeavePolicy,
    CompanyLeaveSignatoryLayer,
    LeaveRequest,
    LeaveRequestApproval,
    EmployeeLeaveBalance,
    LeaveRequestDocuments,
)
from django.db.models import Max
from django.utils import timezone
from employee.models import EmployeeBasicInformation
from decimal import Decimal
import math

class CompanyLeavePolicySerializer(serializers.ModelSerializer):
    class Meta:
        model = CompanyLeavePolicy
        fields = '__all__'
        read_only_fields = ('created_at', 'updated_at')

class CompanyLeaveSignatoryLayerSerializer(serializers.ModelSerializer):
    signatories_names = serializers.SerializerMethodField()
    signatory_department_name = serializers.SerializerMethodField()
    signatory_location_name = serializers.SerializerMethodField()
    
    class Meta:
        model = CompanyLeaveSignatoryLayer
        fields = '__all__'
        read_only_fields = ('created_at', 'updated_at')
    
    def get_signatories_names(self, obj):
        return [signatory.employee_full_name() for signatory in obj.signatories.all()]
    
    def get_signatory_department_name(self, obj):
        if obj.signatory_department:
            return obj.signatory_department.name
        return None

    def get_signatory_location_name(self, obj):
        if obj.signatory_location:
            return obj.signatory_location.name
        return None

#TODO: Remove from here
class LeaveRequestDocumentSerializer(serializers.ModelSerializer):
    document = serializers.SerializerMethodField()
    class Meta:
        model = LeaveRequestDocuments
        fields = '__all__'

    def get_document(self,obj):
        request = self.context.get('request')
        if obj.document and request:
            return request.build_absolute_uri(obj.document.url)
        else:
            return None

#TODO: Remove from here
class LeaveRequestSerializer(serializers.ModelSerializer):
    employee_name = serializers.SerializerMethodField()
    employee_working_location = serializers.SerializerMethodField()
    leave_type = serializers.SerializerMethodField()
    excluded_days_info = serializers.SerializerMethodField()
    documents = LeaveRequestDocumentSerializer(source='leaverequestdocuments_set', many=True, read_only=True)
    created_by = serializers.SerializerMethodField()
    
    class Meta:
        model = LeaveRequest
        fields = '__all__'
        read_only_fields = ('created_at', 'updated_at', 'leave_days')

    def get_employee_working_location(self,obj):
        if obj.employee:
            return {
                'location_id':obj.employee.employee_working_location.pk,
                'location_name':obj.employee.employee_working_location.name
            }
    
    def get_employee_name(self, obj):
        return obj.employee.employee_full_name()
    
    def get_leave_type(self, obj):
        return obj.leave_policy.leave_type
    
    def get_excluded_days_info(self, obj):
        if obj.leave_start_date and obj.leave_end_date and obj.employee and obj.employee.employee_company:
            return obj.get_excluded_days_info()
        return None
    
    def get_created_by(self,obj):
        if obj.created_by:
            return f"{obj.created_by.employee_full_name()}({obj.created_by.employee_id})"

class LeaveRequestApprovalSerializer(serializers.ModelSerializer):
    signatory_layer_number = serializers.SerializerMethodField()
    signatory_name = serializers.SerializerMethodField()
    leave_request_details = serializers.SerializerMethodField()
    highest_layer_number = serializers.SerializerMethodField() 
    
    class Meta:
        model = LeaveRequestApproval
        fields = '__all__'
        read_only_fields = ('created_at', 'updated_at')
    
    def get_signatory_layer_number(self, obj):
        """Get the signatory layer number, or 'Department Head' for dept head approvals"""
        if obj.signatory_layer: 
            return obj.signatory_layer.signatory_layer
        elif obj.department_lead:
            return "Department Head"
        return None
    
    def get_signatory_name(self, obj):
        """Get the name of the person who needs to approve"""
        if obj.signatory_employee:
            return obj.signatory_employee.employee_full_name()
        elif obj.department_lead:
            return obj.department_lead.employee_full_name()
        elif obj.signatory_layer and obj.signatory_layer.signatory_department:
            return f"Department: {obj.signatory_layer.signatory_department.name}"
        return None
    
    def get_leave_request_details(self, obj):
        """Get detailed information about the leave request"""
        leave_request = obj.leave_request
        request = self.context.get('request')

        documents = LeaveRequestDocumentSerializer(
            leave_request.leaverequestdocuments_set.all(),
            many=True,
            context={'request': request}
        ).data

        return {
            "id": leave_request.id,
            "location_id":leave_request.employee.employee_working_location.pk,
            "location_name":leave_request.employee.employee_working_location.name,
            "employee_id": leave_request.employee.employee_id,
            "employee_name": leave_request.employee.employee_full_name(),
            "employee_designation":leave_request.employee.employee_designation.title if leave_request.employee.employee_designation else '',
            "leave_type": leave_request.leave_policy.leave_type,
            "start_date": leave_request.leave_start_date,
            "end_date": leave_request.leave_end_date,
            "days": leave_request.leave_days,
            "documents": documents,
            "reason": leave_request.leave_reason,
            "status": leave_request.status,
            "created_at": leave_request.created_at
        }
    
    def get_highest_layer_number(self, obj):
        """Get the highest layer number for this leave policy"""
        if not obj.leave_request:
            return None
            
        employee_location = obj.leave_request.employee.employee_working_location
        
        # Get highest layer for employee's location
        highest_layer = CompanyLeaveSignatoryLayer.objects.filter(
            company_leave_policy=obj.leave_request.leave_policy,
            signatory_location=employee_location
        ).aggregate(Max('signatory_layer'))['signatory_layer__max']
        
        # If no layers for specific location, check general layers
        if highest_layer is None:
            highest_layer = CompanyLeaveSignatoryLayer.objects.filter(
                company_leave_policy=obj.leave_request.leave_policy,
                signatory_location__isnull=True
            ).aggregate(Max('signatory_layer'))['signatory_layer__max']
        
        return highest_layer

# TODO: Remove from here
class LeaveRequestDetailSerializer(serializers.ModelSerializer):
    employee_name = serializers.SerializerMethodField()
    employee_id = serializers.CharField(source='employee.employee_id',read_only=True)
    employee_designation = serializers.CharField(source='employee.employee_designation.title',read_only=True)
    leave_type = serializers.SerializerMethodField()
    approvals = serializers.SerializerMethodField()
    company_name = serializers.SerializerMethodField()
    department_name = serializers.SerializerMethodField()
    documents = LeaveRequestDocumentSerializer(source='leaverequestdocuments_set', many=True, read_only=True)
    created_by = serializers.SerializerMethodField()
    leave_history = serializers.SerializerMethodField()
    
    class Meta:
        model = LeaveRequest
        fields = '__all__'
        read_only_fields = ('created_at', 'updated_at', 'leave_days')

    def get_leave_history(self,obj):

        employee_leaves = LeaveRequest.objects.filter(employee=obj.employee,status='Approved').exclude(pk=obj.pk).order_by('-pk')
        latest_approve = LeaveRequest.objects.filter(employee=obj.employee,status='Approved').exclude(pk=obj.pk).order_by('-updated_at').first()
        employee_leave_balances = EmployeeLeaveBalance.objects.filter(employee=obj.employee,year=timezone.now().year,leave_policy=obj.leave_policy)
        return {
            'latest_approved_leave':LeaveRequestSerializer(latest_approve).data,
            'all_employee_leaves':LeaveRequestSerializer(employee_leaves,many=True).data,
            'employee_leave_balance':EmployeeLeaveBalanceSerializer(employee_leave_balances,many=True).data
        }

    def get_employee_name(self, obj):
        return obj.employee.employee_full_name()
    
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
    
    def get_created_by(self, obj):
        if obj.created_by:
            return f"{obj.created_by.employee_full_name()}({obj.created_by.employee_id})"
        return None

    def get_approvals(self, obj):
        """Get detailed approval information with all signatories in each layer"""
        request = self.context.get('request')
        all_approvals = obj.approvals.all()
        
        approval_layers = []
        employee_location = obj.employee.employee_working_location
        
        # Process Line Manager Layer (if required by policy)
        if obj.leave_policy.is_line_manager_first_signatory:
            line_manager_approvals = all_approvals.filter(line_manager__isnull=False)
            
            if line_manager_approvals.exists():
                line_manager_signatories = []
                who_approved = None
                who_rejected = None
                layer_status = 'Pending'
                
                # Get all line managers
                all_line_managers = obj.get_line_managers()
                
                if all_line_managers:
                    for line_manager in all_line_managers:
                        # Find matching approval record
                        approval_record = line_manager_approvals.filter(line_manager=line_manager).first()
                        
                        if approval_record:
                            signatory_data = {
                                'approval_id': approval_record.id,
                                'employee_id': line_manager.employee_id,
                                'employee_name': line_manager.employee_full_name(),
                                'designation': line_manager.employee_designation.title if line_manager.employee_designation else None,
                                'status': approval_record.status,
                                'comments': approval_record.comments,
                                'action_date': approval_record.updated_at if approval_record.action_taker else None,
                                'is_auto_approved': 'Auto-approved' in (approval_record.comments or ''),
                                'is_auto_rejected': 'Auto-rejected' in (approval_record.comments or '')
                            }
                            
                            # Track who manually acted
                            if approval_record.status == 'Approved':
                                layer_status = 'Approved'
                                if not signatory_data['is_auto_approved']:
                                    who_approved = signatory_data
                            elif approval_record.status == 'Rejected':
                                layer_status = 'Rejected'
                                if not signatory_data['is_auto_rejected']:
                                    who_rejected = signatory_data
                        else:
                            # Line manager exists but no approval record
                            signatory_data = {
                                'approval_id': None,
                                'employee_id': line_manager.employee_id,
                                'employee_name': line_manager.employee_full_name(),
                                'designation': line_manager.employee_designation.title if line_manager.employee_designation else None,
                                'status': 'Pending',
                                'comments': None,
                                'action_date': None,
                                'is_auto_approved': False,
                                'is_auto_rejected': False
                            }
                        
                        line_manager_signatories.append(signatory_data)
                
                approval_layers.append({
                    'layer_type': 'Line Manager',
                    'layer_number': -200,
                    'layer_name': 'Line Manager Approval',
                    'all_signatories': line_manager_signatories,
                    'total_signatories': len(line_manager_signatories),
                    'layer_status': layer_status,
                    'who_approved': who_approved,
                    'who_rejected': who_rejected,
                    'department': obj.employee.employee_department.name if obj.employee.employee_department else None,
                    'location': employee_location.name if employee_location else None
                })
        
        # Process Department Head Layer (if required by policy)
        if obj.leave_policy.is_department_lead_first_signatory:
            dept_head_approvals = all_approvals.filter(department_lead__isnull=False)
            
            if dept_head_approvals.exists():
                dept_signatories = []
                who_approved = None
                who_rejected = None
                layer_status = 'Pending'
                
                # Get all department heads
                all_dept_heads = obj.get_department_head()
                
                if all_dept_heads:
                    for dept_head in all_dept_heads:
                        # Find matching approval record
                        approval_record = dept_head_approvals.filter(department_lead=dept_head).first()
                        
                        if approval_record:
                            signatory_data = {
                                'approval_id': approval_record.id,
                                'employee_id': dept_head.employee_id,
                                'employee_name': dept_head.employee_full_name(),
                                'designation': dept_head.employee_designation.title if dept_head.employee_designation else None,
                                'status': approval_record.status,
                                'comments': approval_record.comments,
                                'action_date': approval_record.updated_at if approval_record.action_taker else None,
                                'is_auto_approved': 'Auto-approved' in (approval_record.comments or ''),
                                'is_auto_rejected': 'Auto-rejected' in (approval_record.comments or '')
                            }
                            
                            # Track who manually acted
                            if approval_record.status == 'Approved':
                                layer_status = 'Approved'
                                if not signatory_data['is_auto_approved']:
                                    who_approved = signatory_data
                            elif approval_record.status == 'Rejected':
                                layer_status = 'Rejected'
                                if not signatory_data['is_auto_rejected']:
                                    who_rejected = signatory_data
                        else:
                            # Department head exists but no approval record
                            signatory_data = {
                                'approval_id': None,
                                'employee_id': dept_head.employee_id,
                                'employee_name': dept_head.employee_full_name(),
                                'designation': dept_head.employee_designation.title if dept_head.employee_designation else None,
                                'status': 'Pending',
                                'comments': None,
                                'action_date': None,
                                'is_auto_approved': False,
                                'is_auto_rejected': False
                            }
                        
                        dept_signatories.append(signatory_data)
                
                approval_layers.append({
                    'layer_type': 'Department Head',
                    'layer_number': -100,
                    'layer_name': 'Department Head Approval',
                    'all_signatories': dept_signatories,
                    'total_signatories': len(dept_signatories),
                    'layer_status': layer_status,
                    'who_approved': who_approved,
                    'who_rejected': who_rejected,
                    'department': obj.employee.employee_department.name if obj.employee.employee_department else None,
                    'location': employee_location.name if employee_location else None
                })
        
        # Get all signatory layers for this policy and location
        signatory_layers = CompanyLeaveSignatoryLayer.objects.filter(
            company_leave_policy=obj.leave_policy,
            signatory_location=employee_location
        ).order_by('signatory_layer').prefetch_related('signatories')
        
        if not signatory_layers.exists():
            # Fallback to layers without specific location
            signatory_layers = CompanyLeaveSignatoryLayer.objects.filter(
                company_leave_policy=obj.leave_policy,
                signatory_location__isnull=True
            ).order_by('signatory_layer').prefetch_related('signatories')
        
        # Process each signatory layer
        for layer in signatory_layers:
            layer_approvals = all_approvals.filter(signatory_layer=layer)
            if not layer_approvals.exists():
                continue
            
            signatories = []
            who_approved = None
            who_rejected = None
            layer_status = 'Pending'
            
            # Get ALL signatories in this layer
            all_layer_signatories = layer.signatories.all()
            
            for signatory_employee in all_layer_signatories:
                # Find matching approval record for this signatory
                approval_record = layer_approvals.filter(signatory_employee=signatory_employee).first()
                
                if approval_record:
                    signatory_data = {
                        'approval_id': approval_record.id,
                        'employee_id': signatory_employee.employee_id,
                        'employee_name': signatory_employee.employee_full_name(),
                        'designation': signatory_employee.employee_designation.title if signatory_employee.employee_designation else None,
                        'status': approval_record.status,
                        'comments': approval_record.comments,
                        'action_date': approval_record.updated_at if approval_record.action_taker else None,
                        'is_auto_approved': 'Auto-approved' in (approval_record.comments or ''),
                        'is_auto_rejected': 'Auto-rejected' in (approval_record.comments or '')
                    }
                    
                    # Track who manually acted
                    if approval_record.status == 'Approved':
                        layer_status = 'Approved'
                        if not signatory_data['is_auto_approved']:
                            who_approved = signatory_data
                    elif approval_record.status == 'Rejected':
                        layer_status = 'Rejected'
                        if not signatory_data['is_auto_rejected']:
                            who_rejected = signatory_data
                else:
                    # Signatory exists in layer but no approval record yet
                    signatory_data = {
                        'approval_id': None,
                        'employee_id': signatory_employee.employee_id,
                        'employee_name': signatory_employee.employee_full_name(),
                        'designation': signatory_employee.employee_designation.title if signatory_employee.employee_designation else None,
                        'status': 'Pending',
                        'comments': None,
                        'action_date': None,
                        'is_auto_approved': False,
                        'is_auto_rejected': False
                    }
                
                signatories.append(signatory_data)
            
            approval_layers.append({
                'layer_type': 'Signatory',
                'layer_number': layer.signatory_layer,
                'layer_name': f'Signatory Layer {layer.signatory_layer}',
                'all_signatories': signatories,
                'total_signatories': len(signatories),
                'layer_status': layer_status,
                'who_approved': who_approved,
                'who_rejected': who_rejected,
                'department': layer.signatory_department.name if layer.signatory_department else None,
                'location': layer.signatory_location.name if layer.signatory_location else 'All Locations'
            })
        
        return approval_layers

class EmployeeLeaveBalanceSerializer(serializers.ModelSerializer):
    employee_name = serializers.SerializerMethodField()
    leave_type = serializers.SerializerMethodField()
    available_balance = serializers.SerializerMethodField()
    leave_policy_is_active = serializers.CharField(source='leave_policy.is_active',read_only=True)
    
    class Meta:
        model = EmployeeLeaveBalance
        fields = '__all__'
        read_only_fields = ('created_at', 'updated_at')
    
    def get_employee_name(self, obj):
        return obj.employee.employee_full_name()
    
    def get_leave_type(self, obj):
        return obj.leave_policy.leave_type
    
    def get_available_balance(self, obj):
        return obj.get_available_balance()
