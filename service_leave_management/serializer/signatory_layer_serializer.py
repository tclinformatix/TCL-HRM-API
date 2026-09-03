from rest_framework import serializers
from django.db.models import Max

from employee.models import EmployeeBasicInformation
from business_company.models import CompanyDepartment, CompanyLocation
from ..models import CompanyLeaveSignatoryLayer, CompanyLeavePolicy

NOT_ACTIVE_MESSAGE = "Employee {name} ({id}) is not active, please contact Administrator for modification."


class SignatoryLayerListSerializer(serializers.ModelSerializer):
    company_leave_policy = serializers.SerializerMethodField()
    signatory_location = serializers.SerializerMethodField()
    signatory_department = serializers.SerializerMethodField()
    signatory_count = serializers.IntegerField(source='signatories.count', read_only=True)
    signatories = serializers.SerializerMethodField()

    class Meta:
        model = CompanyLeaveSignatoryLayer
        fields = [
            'id',
            'company_leave_policy',
            'signatory_layer',
            'signatory_location',
            'signatory_department',
            'signatory_count',
            'signatories',
            'created_at',
        ]

    def get_company_leave_policy(self, obj):
        policy = obj.company_leave_policy
        return {'id': policy.id, 'leave_type': policy.leave_type} if policy else None

    def get_signatory_location(self, obj):
        loc = obj.signatory_location
        return {'id': loc.id, 'name': loc.name} if loc else None

    def get_signatory_department(self, obj):
        dept = obj.signatory_department
        return {'id': dept.id, 'name': dept.name} if dept else None

    def get_signatories(self, obj):
        return [
            {
                'employee_id': emp.employee_id,
                'name': emp.employee_full_name(),
                'designation': emp.employee_designation.title if emp.employee_designation else None,
                'department': emp.employee_department.name if emp.employee_department else None,
                'working_location': emp.employee_working_location.name if emp.employee_working_location else None,
            }
            for emp in obj.signatories.all()
        ]


class SignatoryLayerDetailSerializer(serializers.ModelSerializer):
    company_id = serializers.IntegerField(source='company_leave_policy.company.id', read_only=True)
    company_leave_policy = serializers.SerializerMethodField()
    signatory_location = serializers.SerializerMethodField()
    signatory_department = serializers.SerializerMethodField()
    signatories = serializers.SerializerMethodField()

    class Meta:
        model = CompanyLeaveSignatoryLayer
        fields = [
            'id',
            'company_id',
            'company_leave_policy',
            'signatory_layer',
            'signatory_location',
            'signatory_department',
            'signatories',
            'created_at',
            'updated_at',
        ]

    def get_company_leave_policy(self, obj):
        policy = obj.company_leave_policy
        return {'id': policy.id, 'leave_type': policy.leave_type} if policy else None

    def get_signatory_location(self, obj):
        loc = obj.signatory_location
        return {'id': loc.id, 'name': loc.name} if loc else None

    def get_signatory_department(self, obj):
        dept = obj.signatory_department
        return {'id': dept.id, 'name': dept.name} if dept else None

    def get_signatories(self, obj):
        return [
            {
                'employee_id': emp.employee_id,
                'name': emp.employee_full_name(),
                'designation': emp.employee_designation.title if emp.employee_designation else None,
                'department': emp.employee_department.name if emp.employee_department else None,
                'working_location': emp.employee_working_location.name if emp.employee_working_location else None,
                'status': emp.employee_status,
            }
            for emp in obj.signatories.all()
        ]


class _SignatoryLayerWriteSerializer(serializers.ModelSerializer):
    """Shared write behaviour for create/update."""

    signatories = serializers.PrimaryKeyRelatedField(
        many=True, queryset=EmployeeBasicInformation.objects.all()
    )

    class Meta:
        model = CompanyLeaveSignatoryLayer
        fields = [
            'id',
            'company_leave_policy',
            'signatory_layer',
            'signatory_location',
            'signatory_department',
            'signatories',
        ]
        read_only_fields = ('signatory_layer',)

    def _scope(self, company_leave_policy, signatory_location):
        qs = CompanyLeaveSignatoryLayer.objects.filter(
            company_leave_policy=company_leave_policy,
            signatory_location=signatory_location,
        )
        if self.instance is not None:
            qs = qs.exclude(pk=self.instance.pk)
        return qs

    def _validate_signatories(self, signatories, company_leave_policy, signatory_location):
        seen = set()
        for emp in signatories:
            if emp.employee_id in seen:
                raise serializers.ValidationError(
                    {'signatories': f"Employee {emp.employee_full_name()} ({emp.employee_id}) is listed more than once."}
                )
            seen.add(emp.employee_id)

            if emp.employee_status != 'Active':
                raise serializers.ValidationError(
                    {'signatories': NOT_ACTIVE_MESSAGE.format(
                        name=emp.employee_full_name(), id=emp.employee_id
                    )}
                )
            clash = self._scope(company_leave_policy, signatory_location).filter(signatories=emp).first()
            if clash is not None:
                raise serializers.ValidationError(
                    {'signatories': (
                        f"Employee {emp.employee_full_name()} ({emp.employee_id}) is already a signatory "
                        f"in layer {clash.signatory_layer} for this leave type."
                    )}
                )


class SignatoryLayerCreateSerializer(_SignatoryLayerWriteSerializer):

    def validate(self, attrs):
        company_leave_policy = attrs['company_leave_policy']
        signatory_location = attrs.get('signatory_location')
        self._validate_signatories(
            attrs.get('signatories', []), company_leave_policy, signatory_location
        )
        return attrs

    def create(self, validated_data):
        signatories = validated_data.pop('signatories', [])
        highest = self._scope(
            validated_data['company_leave_policy'], validated_data.get('signatory_location')
        ).aggregate(Max('signatory_layer'))['signatory_layer__max']
        validated_data['signatory_layer'] = (highest or 0) + 1

        layer = CompanyLeaveSignatoryLayer.objects.create(**validated_data)
        layer.signatories.set(signatories)
        return layer


class SignatoryLayerUpdateSerializer(_SignatoryLayerWriteSerializer):

    class Meta(_SignatoryLayerWriteSerializer.Meta):
        read_only_fields = ('signatory_layer', 'company_leave_policy', 'signatory_location')

    def validate(self, attrs):
        company_leave_policy = self.instance.company_leave_policy
        signatory_location = self.instance.signatory_location
        if 'signatories' in attrs:
            self._validate_signatories(
                attrs['signatories'], company_leave_policy, signatory_location
            )
        return attrs

    def update(self, instance, validated_data):
        signatories = validated_data.pop('signatories', None)
        if 'signatory_department' in validated_data:
            instance.signatory_department = validated_data['signatory_department']
            instance.save(update_fields=['signatory_department', 'updated_at'])
        if signatories is not None:
            instance.signatories.set(signatories)
        return instance


class _BulkLayerSerializer(serializers.Serializer):
    """A single layer definition inside the bulk-create payload. The layer number
    is derived from the position in the ``layers`` list (first entry -> layer 1)."""

    signatory_department = serializers.PrimaryKeyRelatedField(
        queryset=CompanyDepartment.objects.all(), required=False, allow_null=True
    )
    signatories = serializers.PrimaryKeyRelatedField(
        many=True, queryset=EmployeeBasicInformation.objects.all()
    )


class SignatoryLayerBulkCreateSerializer(serializers.Serializer):
    """Create the *same* set of signatory layers for many leave policies at once.

    Payload::

        {
            "leave_policies": [1, 2, 3],
            "signatory_location": 10,
            "signatory_department": 4,          # optional, applied to every layer
            "layers": [
                {"signatories": [11, 12]},      # layer 1
                {"signatories": [13],           # layer 2
                 "signatory_department": 7}     # optional per-layer override
            ]
        }

    If a signatory layer already exists for any (leave policy, location) pair the
    whole operation is rejected and nothing is written.
    """

    leave_policies = serializers.PrimaryKeyRelatedField(
        many=True, queryset=CompanyLeavePolicy.objects.filter(is_active=True)
    )
    signatory_location = serializers.PrimaryKeyRelatedField(
        queryset=CompanyLocation.objects.all(), required=False, allow_null=True
    )
    signatory_department = serializers.PrimaryKeyRelatedField(
        queryset=CompanyDepartment.objects.all(), required=False, allow_null=True
    )
    layers = _BulkLayerSerializer(many=True)

    def validate_leave_policies(self, value):
        if not value:
            raise serializers.ValidationError('At least one leave policy is required.')
        # de-duplicate while preserving order
        seen, unique = set(), []
        for policy in value:
            if policy.id not in seen:
                seen.add(policy.id)
                unique.append(policy)
        return unique

    def validate_layers(self, value):
        if not value:
            raise serializers.ValidationError('At least one layer is required.')
        return value

    def validate(self, attrs):
        location = attrs.get('signatory_location')

        # 1. no signatory layer may already exist for any (policy, location) pair
        clashing = CompanyLeaveSignatoryLayer.objects.filter(
            company_leave_policy__in=attrs['leave_policies'],
            signatory_location=location,
        ).values_list('company_leave_policy__leave_type', flat=True).distinct()
        clashing = list(clashing)
        if clashing:
            raise serializers.ValidationError({
                'leave_policies': (
                    'Signatory layers already exist for this location and the following '
                    f"leave type(s): {', '.join(sorted(set(clashing)))}. "
                    'Remove them first or choose different leave policies.'
                )
            })

        # 2. every signatory must be active and unique within a layer
        for index, layer in enumerate(attrs['layers'], start=1):
            seen = set()
            for emp in layer['signatories']:
                if emp.employee_id in seen:
                    raise serializers.ValidationError({
                        'layers': f"Layer {index}: employee {emp.employee_full_name()} "
                                  f"({emp.employee_id}) is listed more than once."
                    })
                seen.add(emp.employee_id)
                if emp.employee_status != 'Active':
                    raise serializers.ValidationError({
                        'layers': f"Layer {index}: " + NOT_ACTIVE_MESSAGE.format(
                            name=emp.employee_full_name(), id=emp.employee_id
                        )
                    })
        return attrs

    def create(self, validated_data):
        location = validated_data.get('signatory_location')
        default_department = validated_data.get('signatory_department')
        policies = validated_data['leave_policies']
        layers = validated_data['layers']

        created = []
        for policy in policies:
            for index, layer in enumerate(layers, start=1):
                department = layer.get('signatory_department', default_department)
                obj = CompanyLeaveSignatoryLayer.objects.create(
                    company_leave_policy=policy,
                    signatory_layer=index,
                    signatory_location=location,
                    signatory_department=department,
                )
                obj.signatories.set(layer['signatories'])
                created.append(obj)
        return created
