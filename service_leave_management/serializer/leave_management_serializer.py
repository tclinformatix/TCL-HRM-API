from rest_framework import serializers
from django.db.models import Q
from ..models import LeaveRequest,LeaveRequestDocuments,CompanyLeaveSignatoryLayer
from employee.models import EmployeeBasicInformation


def get_current_turn_approval(leave_request, employee):
    """Return the pending LeaveRequestApproval row that `employee` is allowed to act on
    right now (their turn in the signatory sequence), or None."""
    if employee is None:
        return None
    approvals = leave_request.approvals.filter(
        Q(signatory_employee=employee) | Q(department_lead=employee) | Q(line_manager=employee),
        status='Pending',
    )
    for approval in approvals:
        try:
            if approval._can_user_act_now():
                return approval
        except Exception:
            continue
    return None

class LeaveRequestListSerializer(serializers.ModelSerializer):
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
                'employee_department':obj.employee.employee_department.name if obj.employee.employee_department else None,
                'employee_working_location':obj.employee.employee_working_location.name if obj.employee.employee_working_location else None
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
                'employee_department':obj.created_by.employee_department.name if obj.created_by.employee_department else None,
                'employee_working_location':obj.employee.employee_working_location.name if obj.employee.employee_working_location else None
            }
        return {}

class LeaveRequestDocumentSerializer(serializers.ModelSerializer):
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

class LeaveRequestDetailSerializer(serializers.ModelSerializer):
    employee = serializers.SerializerMethodField()
    leave_policy = serializers.SerializerMethodField()
    approvals = serializers.SerializerMethodField()
    documents = LeaveRequestDocumentSerializer(source='leaverequestdocuments_set', many=True, read_only=True)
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

    def _logged_in_employee(self):
        if not hasattr(self, '_cached_logged_in_employee'):
            request = self.context.get('request')
            username = getattr(getattr(request, 'user', None), 'username', None)
            try:
                self._cached_logged_in_employee = EmployeeBasicInformation.objects.get(employee_id=username)
            except EmployeeBasicInformation.DoesNotExist:
                self._cached_logged_in_employee = None
        return self._cached_logged_in_employee

    def _is_current_turn_approver(self, obj):
        if obj.status != 'Pending':
            return False
        return get_current_turn_approval(obj, self._logged_in_employee()) is not None

    def get_can_update(self,obj):
        return self._is_current_turn_approver(obj)

    def get_can_cancel(self,obj):
        return self._is_current_turn_approver(obj)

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

        logged_in_employee = self._logged_in_employee()
        leave_status = obj.status

        # ---------------------------------------------------------
        # Helper: build permission fields for a single signatory row
        # ---------------------------------------------------------
        def get_action_permissions(signatory_employee, approval_record, is_last_layer=False):
            is_current_user = (
                logged_in_employee is not None
                and signatory_employee is not None
                and signatory_employee.employee_id == logged_in_employee.employee_id
            )
            row_status = approval_record.status if approval_record else None

            can_act_now = False
            if is_current_user and approval_record is not None and row_status == 'Pending':
                try:
                    can_act_now = approval_record._can_user_act_now()
                except Exception:
                    can_act_now = False

            can_approve = can_act_now and leave_status == 'Pending'
            can_reject = can_act_now and leave_status == 'Pending'

            can_override_approve = (
                is_current_user
                and is_last_layer
                and approval_record is not None
                and leave_status == 'Rejected'
                and row_status in ('Pending', 'Rejected')
            )

            can_override_reject = (
                is_current_user
                and is_last_layer
                and approval_record is not None
                and leave_status == 'Approved'
                and row_status in ('Pending', 'Approved')
            )

            return {
                'can_approve': can_approve,
                'can_reject': can_reject,
                'can_override_approve': can_override_approve,
                'can_override_reject': can_override_reject,
            }
        
        workflow_layers = []

        if obj.leave_policy.is_line_manager_first_signatory:
            line_manager_approvals = all_approvals.filter(
                line_manager__isnull=False
            )

            if line_manager_approvals.exists():

                all_line_managers = obj.get_line_managers()

                workflow_layers.append({
                    'type': 'Line Manager',
                    'number': -200,
                    'managers': all_line_managers or [],
                    'approvals': line_manager_approvals,
                })
        if obj.leave_policy.is_department_lead_first_signatory:
            dept_head_approvals = all_approvals.filter(
                department_lead__isnull=False
            )

            if dept_head_approvals.exists():

                all_dept_heads = obj.get_department_head()

                workflow_layers.append({
                    'type': 'Department Head',
                    'number': -100,
                    'managers': all_dept_heads or [],
                    'approvals': dept_head_approvals,
                })
                
        signatory_layers = CompanyLeaveSignatoryLayer.objects.filter(
            company_leave_policy=obj.leave_policy,
            signatory_location=employee_location
        ).order_by(
            'signatory_layer'
        ).prefetch_related(
            'signatories'
        )

        if not signatory_layers.exists():
            signatory_layers = CompanyLeaveSignatoryLayer.objects.filter(
                company_leave_policy=obj.leave_policy,
                signatory_location__isnull=True
            ).order_by(
                'signatory_layer'
            ).prefetch_related(
                'signatories'
            )

        for layer in signatory_layers:
            layer_approvals = all_approvals.filter(
                signatory_layer=layer
            )

            if not layer_approvals.exists():
                continue

            workflow_layers.append({
                'type': 'Signatory',
                'number': layer.signatory_layer,
                'layer': layer,
                'signatories': layer.signatories.all(),
                'approvals': layer_approvals,
            })

        # ---------------------------------------------------------
        # IMPORTANT:
        # Last layer = last actual workflow layer
        # ---------------------------------------------------------
        last_layer_index = len(workflow_layers) - 1

        # ---------------------------------------------------------
        # Process Line Manager / Department Head / Signatory layers
        # ---------------------------------------------------------
        for index, workflow_layer in enumerate(workflow_layers):

            is_last_layer = index == last_layer_index

            layer_type = workflow_layer['type']
            layer_number = workflow_layer['number']

            # =====================================================
            # LINE MANAGER
            # =====================================================
            if layer_type == 'Line Manager':

                line_manager_signatories = []

                who_approved = None
                who_rejected = None
                layer_status = 'Pending'

                all_line_managers = workflow_layer['managers']
                layer_approvals = workflow_layer['approvals']

                for line_manager in all_line_managers:

                    approval_record = layer_approvals.filter(
                        line_manager=line_manager
                    ).first()

                    if approval_record:

                        status = approval_record.status

                        is_auto_approved = (
                            'Auto-approved' in
                            (approval_record.comments or '')
                        )

                        is_auto_rejected = (
                            'Auto-rejected' in
                            (approval_record.comments or '')
                        )

                        permissions = get_action_permissions(
                            signatory_employee=line_manager,
                            approval_record=approval_record,
                            is_last_layer=is_last_layer
                        )

                        signatory_data = {
                            'approval_id': approval_record.id,
                            'employee_id': line_manager.employee_id,
                            'employee_name': line_manager.employee_full_name(),
                            'designation': (
                                line_manager.employee_designation.title
                                if line_manager.employee_designation
                                else None
                            ),
                            'status': status,
                            'comments': approval_record.comments,
                            'action_date': (
                                approval_record.updated_at
                                if approval_record.action_taker
                                else None
                            ),
                            'is_auto_approved': is_auto_approved,
                            'is_auto_rejected': is_auto_rejected,

                            # Permissions
                            **permissions,
                        }

                        if status == 'Approved':
                            layer_status = 'Approved'

                            if not is_auto_approved:
                                who_approved = signatory_data.copy()

                        elif status == 'Rejected':
                            layer_status = 'Rejected'

                            if not is_auto_rejected:
                                who_rejected = signatory_data.copy()

                    else:

                        permissions = get_action_permissions(
                            signatory_employee=line_manager,
                            approval_record=None,
                            is_last_layer=is_last_layer
                        )

                        signatory_data = {
                            'approval_id': None,
                            'employee_id': line_manager.employee_id,
                            'employee_name': line_manager.employee_full_name(),
                            'designation': (
                                line_manager.employee_designation.title
                                if line_manager.employee_designation
                                else None
                            ),
                            'status': 'Pending',
                            'comments': None,
                            'action_date': None,
                            'is_auto_approved': False,
                            'is_auto_rejected': False,

                            # Permissions
                            **permissions,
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
                    'department': (
                        obj.employee.employee_department.name
                        if obj.employee.employee_department
                        else None
                    ),
                    'location': (
                        employee_location.name
                        if employee_location
                        else None
                    ),
                })

            # =====================================================
            # DEPARTMENT HEAD
            # =====================================================
            elif layer_type == 'Department Head':

                dept_signatories = []

                who_approved = None
                who_rejected = None
                layer_status = 'Pending'

                all_dept_heads = workflow_layer['managers']
                layer_approvals = workflow_layer['approvals']

                for dept_head in all_dept_heads:

                    approval_record = layer_approvals.filter(
                        department_lead=dept_head
                    ).first()

                    if approval_record:

                        status = approval_record.status

                        is_auto_approved = (
                            'Auto-approved' in
                            (approval_record.comments or '')
                        )

                        is_auto_rejected = (
                            'Auto-rejected' in
                            (approval_record.comments or '')
                        )

                        permissions = get_action_permissions(
                            signatory_employee=dept_head,
                            approval_record=approval_record,
                            is_last_layer=is_last_layer
                        )

                        signatory_data = {
                            'approval_id': approval_record.id,
                            'employee_id': dept_head.employee_id,
                            'employee_name': dept_head.employee_full_name(),
                            'designation': (
                                dept_head.employee_designation.title
                                if dept_head.employee_designation
                                else None
                            ),
                            'status': status,
                            'comments': approval_record.comments,
                            'action_date': (
                                approval_record.updated_at
                                if approval_record.action_taker
                                else None
                            ),
                            'is_auto_approved': is_auto_approved,
                            'is_auto_rejected': is_auto_rejected,

                            # Permissions
                            **permissions,
                        }

                        if status == 'Approved':
                            layer_status = 'Approved'

                            if not is_auto_approved:
                                who_approved = signatory_data.copy()

                        elif status == 'Rejected':
                            layer_status = 'Rejected'

                            if not is_auto_rejected:
                                who_rejected = signatory_data.copy()

                    else:

                        permissions = get_action_permissions(
                            signatory_employee=dept_head,
                            approval_record=None,
                            is_last_layer=is_last_layer
                        )

                        signatory_data = {
                            'approval_id': None,
                            'employee_id': dept_head.employee_id,
                            'employee_name': dept_head.employee_full_name(),
                            'designation': (
                                dept_head.employee_designation.title
                                if dept_head.employee_designation
                                else None
                            ),
                            'status': 'Pending',
                            'comments': None,
                            'action_date': None,
                            'is_auto_approved': False,
                            'is_auto_rejected': False,

                            # Permissions
                            **permissions,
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
                    'department': (
                        obj.employee.employee_department.name
                        if obj.employee.employee_department
                        else None
                    ),
                    'location': (
                        employee_location.name
                        if employee_location
                        else None
                    ),
                })

            # =====================================================
            # SIGNATORY LAYER
            # =====================================================
            elif layer_type == 'Signatory':

                layer = workflow_layer['layer']
                all_layer_signatories = workflow_layer['signatories']
                layer_approvals = workflow_layer['approvals']

                signatories = []

                who_approved = None
                who_rejected = None
                layer_status = 'Pending'

                for signatory_employee in all_layer_signatories:

                    approval_record = layer_approvals.filter(
                        signatory_employee=signatory_employee
                    ).first()

                    if approval_record:

                        status = approval_record.status

                        is_auto_approved = (
                            'Auto-approved' in
                            (approval_record.comments or '')
                        )

                        is_auto_rejected = (
                            'Auto-rejected' in
                            (approval_record.comments or '')
                        )

                        permissions = get_action_permissions(
                            signatory_employee=signatory_employee,
                            approval_record=approval_record,
                            is_last_layer=is_last_layer
                        )

                        signatory_data = {
                            'approval_id': approval_record.id,
                            'employee_id': signatory_employee.employee_id,
                            'employee_name': (
                                signatory_employee.employee_full_name()
                            ),
                            'designation': (
                                signatory_employee.employee_designation.title
                                if signatory_employee.employee_designation
                                else None
                            ),
                            'status': status,
                            'comments': approval_record.comments,
                            'action_date': (
                                approval_record.updated_at
                                if approval_record.action_taker
                                else None
                            ),
                            'is_auto_approved': is_auto_approved,
                            'is_auto_rejected': is_auto_rejected,

                            # Permissions
                            **permissions,
                        }

                        if status == 'Approved':

                            layer_status = 'Approved'

                            if not is_auto_approved:
                                who_approved = signatory_data.copy()

                        elif status == 'Rejected':

                            layer_status = 'Rejected'

                            if not is_auto_rejected:
                                who_rejected = signatory_data.copy()

                    else:

                        permissions = get_action_permissions(
                            signatory_employee=signatory_employee,
                            approval_record=None,
                            is_last_layer=is_last_layer
                        )

                        signatory_data = {
                            'approval_id': None,
                            'employee_id': signatory_employee.employee_id,
                            'employee_name': (
                                signatory_employee.employee_full_name()
                            ),
                            'designation': (
                                signatory_employee.employee_designation.title
                                if signatory_employee.employee_designation
                                else None
                            ),
                            'status': 'Pending',
                            'comments': None,
                            'action_date': None,
                            'is_auto_approved': False,
                            'is_auto_rejected': False,

                            # Permissions
                            **permissions,
                        }

                    signatories.append(signatory_data)

                approval_layers.append({
                    'layer_type': 'Signatory',
                    'layer_number': layer.signatory_layer,
                    'layer_name': (
                        f'Signatory Layer {layer.signatory_layer}'
                    ),
                    'all_signatories': signatories,
                    'total_signatories': len(signatories),
                    'layer_status': layer_status,
                    'who_approved': who_approved,
                    'who_rejected': who_rejected,
                    'department': (
                        layer.signatory_department.name
                        if layer.signatory_department
                        else None
                    ),
                    'location': (
                        layer.signatory_location.name
                        if layer.signatory_location
                        else 'All Locations'
                    ),
                })

        return approval_layers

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