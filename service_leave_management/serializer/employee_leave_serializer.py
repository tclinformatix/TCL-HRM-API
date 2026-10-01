from rest_framework import serializers
from ..models import LeaveRequest,LeaveRequestDocuments,CompanyLeaveSignatoryLayer

class EmployeeLeaveRequestListSerializer(serializers.ModelSerializer):
    employee = serializers.SerializerMethodField()
    leave_policy = serializers.SerializerMethodField()
    created_by = serializers.SerializerMethodField()

    class Meta:
        model = LeaveRequest
        fields = [
            'id',
            'employee',
            'leave_policy',
            'leave_start_date',
            'leave_end_date',
            'leave_days',
            'status',
            'created_at',
            'created_by'
        ]

    def get_employee(self,obj):
        if obj.employee:
            return {
                'employee_id':obj.employee.employee_id,
                'employee_full_name':obj.employee.employee_full_name(),
                'employee_designation':obj.employee.employee_designation.title if obj.employee.employee_designation else None,
                'employee_department':obj.employee.employee_department.name if obj.employee.employee_department else None
            }
        return {}

    def get_leave_policy(self,obj):
        if obj.leave_policy:
            return {
                'id':obj.leave_policy.id,
                'leave_type':obj.leave_policy.leave_type
            }
        return {}

    def get_created_by(self,obj):
        if obj.created_by:
            return {
                'employee_id':obj.created_by.employee_id,
                'employee_full_name':obj.created_by.employee_full_name(),
                'employee_designation':obj.created_by.employee_designation.title if obj.created_by.employee_designation else None,
                'employee_department':obj.created_by.employee_department.name if obj.created_by.employee_department else None
            }
        return {}

class EmployeeLeaveRequestDocumentSerializer(serializers.ModelSerializer):
    document = serializers.SerializerMethodField()
    class Meta:
        model = LeaveRequestDocuments
        fields = [
            'id',
            'document',
            'uploaded_at'
        ]

    def get_document(self,obj):
        request = self.context.get('request')
        if obj.document and request:
            return request.build_absolute_uri(obj.document.url)
        else:
            return None

class EmployeeLeaveRequestDetailSerializer(serializers.ModelSerializer):
    employee = serializers.SerializerMethodField()
    leave_policy = serializers.SerializerMethodField()
    approvals = serializers.SerializerMethodField()
    documents = EmployeeLeaveRequestDocumentSerializer(source='leaverequestdocuments_set', many=True, read_only=True)
    created_by = serializers.SerializerMethodField()
    can_update = serializers.SerializerMethodField()
    can_cancel = serializers.SerializerMethodField()
    
    class Meta:
        model = LeaveRequest
        fields = [
            'id',
            'employee',
            'leave_policy',
            'leave_start_date',
            'leave_end_date',
            'leave_days',
            'leave_reason',
            'status',
            'created_by',
            'documents',
            'approvals',
            'can_update',
            'can_cancel',
            'created_at'
        ]

    def get_can_update(self,obj):
        if obj.status == 'Pending':
            return True
        return False

    def get_can_cancel(self,obj):
        # if obj.status == 'Pending':
        #     return True
        return False

    def get_employee(self,obj):
        if obj.employee:
            return {
                'employee_id':obj.employee.employee_id,
                'employee_full_name':obj.employee.employee_full_name(),
                'employee_designation':obj.employee.employee_designation.title if obj.employee.employee_designation else None,
                'employee_department':obj.employee.employee_department.name if obj.employee.employee_department else None
            }
        return {}

    def get_leave_policy(self,obj):
        if obj.leave_policy:
            return {
                'id':obj.leave_policy.id,
                'leave_type':obj.leave_policy.leave_type,
                'leave_days_per_year':obj.leave_policy.leave_days_per_year,
                'terms_and_conditions':obj.leave_policy.terms_and_conditions,
                'include_holidays':obj.leave_policy.include_holidays,
                'number_of_days':obj.leave_policy.number_of_days,
                'is_special_leave':obj.leave_policy.is_special_leave,
                'allow_document_upload':obj.leave_policy.allow_document_upload,
                'allow_previous_date':obj.leave_policy.allow_previous_date
            }
        return {}

    def get_created_by(self,obj):
        if obj.created_by:
            return {
                'employee_id':obj.created_by.employee_id,
                'employee_full_name':obj.created_by.employee_full_name(),
                'employee_designation':obj.created_by.employee_designation.title if obj.created_by.employee_designation else None,
                'employee_department':obj.created_by.employee_department.name if obj.created_by.employee_department else None
            }
        return {}

    def get_approvals(self, obj):
        all_approvals = obj.approvals.all()
        approval_layers = []
        employee_location = obj.employee.employee_working_location

        # Sequential layer numbering: Line Manager -> Department Head -> Signatory
        # layers. Whichever layers exist are numbered 1, 2, 3, ... in that order,
        # so signatory layers are offset by the number of preceding layers.
        layer_counter = 0

        # Process Line Manager Layer (if required by policy)
        if obj.leave_policy.is_line_manager_first_signatory:
            line_manager_approvals = all_approvals.filter(line_manager__isnull=False)
            
            if line_manager_approvals.exists():
                line_manager_signatories = []
                who_approved = None
                who_rejected = None
                layer_status = 'Pending'
                
                # Drive from the approval records snapshotted at creation time,
                # not the employee's current line managers (which may have changed).
                for approval_record in line_manager_approvals.select_related(
                    'line_manager', 'line_manager__employee_designation'
                ):
                    line_manager = approval_record.line_manager
                    if line_manager is None:
                        continue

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

                    line_manager_signatories.append(signatory_data)
                
                layer_counter += 1
                approval_layers.append({
                    'layer_type': 'Line Manager',
                    'layer_number': layer_counter,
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
                
                # Drive from the approval records snapshotted at creation time,
                # not the employee's current department heads (which may have changed).
                for approval_record in dept_head_approvals.select_related(
                    'department_lead', 'department_lead__employee_designation'
                ):
                    dept_head = approval_record.department_lead
                    if dept_head is None:
                        continue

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

                    dept_signatories.append(signatory_data)
                
                layer_counter += 1
                approval_layers.append({
                    'layer_type': 'Department Head',
                    'layer_number': layer_counter,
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

            # Drive from the approval records that were snapshotted when this
            # leave request was created - NOT from layer.signatories.all(), which
            # reflects the current (possibly changed) layer membership and would
            # hide the real approver if the signatory was swapped afterwards.
            for approval_record in layer_approvals.select_related(
                'signatory_employee', 'signatory_employee__employee_designation'
            ):
                signatory_employee = approval_record.signatory_employee
                if signatory_employee is None:
                    continue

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

                signatories.append(signatory_data)
            
            layer_counter += 1
            display_layer_number = layer_counter
            approval_layers.append({
                'layer_type': 'Signatory',
                'layer_number': display_layer_number,
                'layer_name': f'Signatory Layer {display_layer_number}',
                'all_signatories': signatories,
                'total_signatories': len(signatories),
                'layer_status': layer_status,
                'who_approved': who_approved,
                'who_rejected': who_rejected,
                'department': layer.signatory_department.name if layer.signatory_department else None,
                'location': layer.signatory_location.name if layer.signatory_location else 'All Locations'
            })
        
        return approval_layers

class EmployeeLeaveRequestSerializer(serializers.ModelSerializer):
    employee_name = serializers.SerializerMethodField()
    employee_working_location = serializers.SerializerMethodField()
    leave_type = serializers.SerializerMethodField()
    excluded_days_info = serializers.SerializerMethodField()
    documents = EmployeeLeaveRequestDocumentSerializer(source='leaverequestdocuments_set', many=True, read_only=True)
    created_by = serializers.SerializerMethodField()
    
    class Meta:
        model = LeaveRequest
        fields = '__all__'
        # status only moves through approve/reject/cancel; accepting it here let a
        # request be created already Approved, skipping every signatory.
        read_only_fields = ('created_at', 'updated_at', 'leave_days', 'status', 'created_by_hr', 'created_by')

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