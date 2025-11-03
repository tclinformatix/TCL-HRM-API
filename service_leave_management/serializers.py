from rest_framework import serializers
from .models import (
    CompanyLeavePolicy,
    CompanyLeaveSignatoryLayer,
    LeaveRequest,
    LeaveRequestApproval,
    EmployeeLeaveBalance,
    LeaveRequestDocuments,
    EncashmentRequest,EncashmentSignatoryLayer,
    EncashmentSignatoryApprovalLayer
)
from django.db.models import Max
from django.utils import timezone
from employee.models import EmployeeBasicInformation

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

class LeaveRequestSerializer(serializers.ModelSerializer):
    employee_name = serializers.SerializerMethodField()
    leave_type = serializers.SerializerMethodField()
    excluded_days_info = serializers.SerializerMethodField()
    documents = LeaveRequestDocumentSerializer(source='leaverequestdocuments_set', many=True, read_only=True)
    
    class Meta:
        model = LeaveRequest
        fields = '__all__'
        read_only_fields = ('created_at', 'updated_at', 'leave_days')
    
    def get_employee_name(self, obj):
        return obj.employee.employee_full_name()
    
    def get_leave_type(self, obj):
        return obj.leave_policy.leave_type
    
    def get_excluded_days_info(self, obj):
        if obj.leave_start_date and obj.leave_end_date and obj.employee and obj.employee.employee_company:
            return obj.get_excluded_days_info()
        return None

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
            "employee_id": leave_request.employee.employee_id,
            "employee_name": leave_request.employee.employee_full_name(),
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

class LeaveRequestDetailSerializer(serializers.ModelSerializer):
    employee_name = serializers.SerializerMethodField()
    leave_type = serializers.SerializerMethodField()
    approvals = serializers.SerializerMethodField()
    company_name = serializers.SerializerMethodField()
    department_name = serializers.SerializerMethodField()
    documents = LeaveRequestDocumentSerializer(source='leaverequestdocuments_set', many=True, read_only=True)
    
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

    def get_approvals(self, obj):
        request = self.context.get('request')
        all_approvals = obj.approvals.all()
        
        # Separate department head and signatory approvals
        dept_head_approvals = all_approvals.filter(department_lead__isnull=False)
        signatory_approvals = all_approvals.filter(signatory_layer__isnull=False)
        
        approval_layers = []
        
        # Process Department Head Layer
        if dept_head_approvals.exists():
            dept_signatories = []
            who_approved = None
            who_rejected = None
            layer_status = dept_head_approvals.first().status
            
            for approval in dept_head_approvals:
                signatory_data = {
                    'approval_id': approval.id,
                    'employee_id': approval.department_lead.employee_id,
                    'employee_name': approval.department_lead.employee_full_name(),
                    'designation': approval.department_lead.employee_designation.designation_name if approval.department_lead.employee_designation else None,
                    'status': approval.status,
                    'comments': approval.comments,
                    'action_date': approval.updated_at,
                    'is_auto_approved': 'Auto-approved' in (approval.comments or ''),
                    'is_auto_rejected': 'Auto-rejected' in (approval.comments or '')
                }
                dept_signatories.append(signatory_data)
                
                # Find who actually took action (first one without auto-comment)
                if approval.status == 'Approved' and not signatory_data['is_auto_approved']:
                    who_approved = signatory_data
                elif approval.status == 'Rejected' and not signatory_data['is_auto_rejected']:
                    who_rejected = signatory_data
            
            approval_layers.append({
                'layer_type': 'Department Head',
                'layer_number': -100,
                'layer_name': 'Department Head Approval',
                'all_signatories': dept_signatories,
                'total_signatories': len(dept_signatories),
                'layer_status': layer_status,
                'who_approved': who_approved,
                'who_rejected': who_rejected,
                'department': obj.employee.employee_department.name if obj.employee.employee_department else None
            })
        
        # Process Signatory Layers
        if signatory_approvals.exists():
            # Get unique layer numbers in order
            layer_numbers = signatory_approvals.values_list(
                'signatory_layer__signatory_layer', 
                flat=True
            ).distinct().order_by('signatory_layer__signatory_layer')
            
            for layer_num in layer_numbers:
                layer_approvals = signatory_approvals.filter(
                    signatory_layer__signatory_layer=layer_num
                )
                
                # Get layer object for metadata
                first_layer_obj = layer_approvals.first().signatory_layer
                
                signatories = []
                who_approved = None
                who_rejected = None
                layer_status = 'Pending'
                
                for approval in layer_approvals:
                    signatory_data = {
                        'approval_id': approval.id,
                        'employee_id': approval.signatory_employee.employee_id if approval.signatory_employee else None,
                        'employee_name': approval.signatory_employee.employee_full_name() if approval.signatory_employee else None,
                        'designation': approval.signatory_employee.employee_designation.designation_name if (approval.signatory_employee and approval.signatory_employee.employee_designation) else None,
                        'status': approval.status,
                        'comments': approval.comments,
                        'action_date': approval.updated_at,
                        'is_auto_approved': 'Auto-approved' in (approval.comments or ''),
                        'is_auto_rejected': 'Auto-rejected' in (approval.comments or '')
                    }
                    signatories.append(signatory_data)
                    
                    # Find who actually took action (first one without auto-comment)
                    if approval.status == 'Approved' and not signatory_data['is_auto_approved']:
                        who_approved = signatory_data
                        layer_status = 'Approved'
                    elif approval.status == 'Rejected' and not signatory_data['is_auto_rejected']:
                        who_rejected = signatory_data
                        layer_status = 'Rejected'
                
                # If no one manually acted yet, check for any status
                if layer_status == 'Pending' and layer_approvals.filter(status__in=['Approved', 'Rejected']).exists():
                    layer_status = layer_approvals.first().status
                
                approval_layers.append({
                    'layer_type': 'Signatory',
                    'layer_number': layer_num,
                    'layer_name': f'Signatory Layer {layer_num}',
                    'all_signatories': signatories,
                    'total_signatories': len(signatories),
                    'layer_status': layer_status,
                    'who_approved': who_approved,
                    'who_rejected': who_rejected,
                    'department': first_layer_obj.signatory_department.name if first_layer_obj.signatory_department else None,
                    'location': first_layer_obj.signatory_location.name if first_layer_obj.signatory_location else 'All Locations'
                })
        
        return approval_layers

class EmployeeLeaveBalanceSerializer(serializers.ModelSerializer):
    employee_name = serializers.SerializerMethodField()
    leave_type = serializers.SerializerMethodField()
    available_balance = serializers.SerializerMethodField()
    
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
    
class EncashmentRequestSerializer(serializers.ModelSerializer):

    class Meta:
        model = EncashmentRequest
        fields = '__all__'

    def to_internal_value(self, data):
        request = self.context.get('request')
        if request and request.user.is_authenticated:
            try:
                employee = EmployeeBasicInformation.objects.get(employee_id=request.user.username)
                data = data.copy()
                data['employee'] = employee.pk
            except EmployeeBasicInformation.DoesNotExist:
                raise serializers.ValidationError({'employee': 'No employee matching query'})
        return super().to_internal_value(data)
    
    def validate(self, data):

        instance = self.instance
        pending_query = EncashmentRequest.objects.filter(
            employee=data.get('employee'),
            status='Pending'
        )
        if instance:
            pending_query = pending_query.exclude(pk=instance.pk)
        
        if pending_query.exists():
            raise serializers.ValidationError(f"One Encashment Request already exists in Pending status")

        number_of_days_requested = int(data.get('number_of_days_requested'))
        employee_id = data.get('employee')
        earned_leave_policy = CompanyLeavePolicy.objects.filter(include_earned_leave=True).first()

        if number_of_days_requested > earned_leave_policy.encashment_policy:
            raise serializers.ValidationError(f"Encashment days requested must be less than {earned_leave_policy.encashment_policy}, according to policy")
        
        try:
            employee_earned_leave = EmployeeLeaveBalance.objects.filter(
                employee__employee_id = employee_id,
                year = timezone.now().year,
                leave_policy = earned_leave_policy
            ).first()
        except:
            employee_earned_leave = EmployeeLeaveBalance.objects.create(employee__employee_id = employee_id,
                                                                        year = timezone.now().year,
                                                                        leave_policy = earned_leave_policy,
                                                                        leave_balance = 0)

        employee_earned_leave_balance = employee_earned_leave.leave_balance

        if number_of_days_requested > employee_earned_leave_balance:
            raise serializers.ValidationError(f"You don't have sufficient earned leave balance to request this amount.")
        
        return data

    
class EncashmentSignatoryLayerSerializer(serializers.ModelSerializer):
    company_name = serializers.CharField(source='company.name', read_only=True)
    signatory_details = serializers.SerializerMethodField()
    signatory_count = serializers.SerializerMethodField()
    
    class Meta:
        model = EncashmentSignatoryLayer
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
    
    def validate(self, attrs):
        """Validate before save - check layer uniqueness"""
        company = attrs.get('company')
        signatory_layer = attrs.get('signatory_layer')
        
        instance = self.instance
        
        if EncashmentSignatoryLayer.objects.filter(
            company=company,
            signatory_layer=signatory_layer
        ).exclude(pk=instance.pk if instance else None).exists():
            raise serializers.ValidationError({
                'signatory_layer': f"A signatory layer with number {signatory_layer} already exists for this company."
            })
        
        existing_layers = EncashmentSignatoryLayer.objects.filter(
            company=company
        ).exclude(pk=instance.pk if instance else None).order_by('signatory_layer')

        if existing_layers.exists():
            existing_layer_numbers = list(existing_layers.values_list('signatory_layer', flat=True))
            
            # If this is not the first layer, check sequential order
            if signatory_layer != 1:
                expected_layer = max(existing_layer_numbers) + 1
                if signatory_layer != expected_layer and signatory_layer not in existing_layer_numbers:
                    raise serializers.ValidationError({
                        'signatory_layer': f"Signatory layer must be sequential. Expected layer {expected_layer}, but got {signatory_layer}."
                    })
        
        return attrs
    
    def validate_employees_not_in_other_layers(self, employees):
        """Validate that employees are not in other layers"""
        for employee in employees:
            existing_layers = EncashmentSignatoryLayer.objects.filter(
                company=self.company,
                signatory=employee
            ).exclude(pk=self.pk)
            
            if existing_layers.exists():
                from django.core.exceptions import ValidationError
                raise ValidationError(
                    f"Employee {employee} is already assigned to another signatory layer for this company."
                )

class EncashmentSignatoryApprovalLayerSerializer(serializers.ModelSerializer):
    company_name = serializers.CharField(source='encashment_request.employee.employee_company.name', read_only=True)
    signatory_layer_number = serializers.IntegerField(source='signatory.signatory_layer', read_only=True)
    signatory_details = serializers.SerializerMethodField()
    status_display = serializers.CharField(source='get_status_display', read_only=True)
    action_by = serializers.SerializerMethodField()
    
    class Meta:
        model = EncashmentSignatoryApprovalLayer
        fields = ['id', 'encashment_request',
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