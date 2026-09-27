from rest_framework import serializers
from django.utils import timezone
from ..models import CompanyRelationship, Company


WRITABLE_FIELDS = [
    'from_company',
    'to_company',
    'relationship_type',
    'ownership_percentage',
    'start_date',
    'end_date',
    'description',
]


class CompanyRelationshipValidationMixin:
    """Shared validation rules for Company Relationship write serializers."""

    def validate_ownership_percentage(self, value):
        if value is not None:
            if value < 0 or value > 100:
                raise serializers.ValidationError("Ownership percentage must be between 0 and 100.")
        return value

    def validate(self, attrs):
        from_comp = attrs.get('from_company') or getattr(self.instance, 'from_company', None)
        to_comp = attrs.get('to_company') or getattr(self.instance, 'to_company', None)
        rel_type = attrs.get('relationship_type') or getattr(self.instance, 'relationship_type', None)
        start_date = attrs.get('start_date') or getattr(self.instance, 'start_date', None)
        end_date = attrs.get('end_date') or getattr(self.instance, 'end_date', None)

        if from_comp and to_comp and from_comp == to_comp:
            raise serializers.ValidationError({
                'to_company': "A company cannot have a relationship with itself."
            })

        if start_date and end_date and start_date > end_date:
            raise serializers.ValidationError({
                'end_date': "End date cannot be earlier than start date."
            })

        # Check unique together on create or if components change
        if from_comp and to_comp and rel_type:
            qs = CompanyRelationship.objects.filter(
                from_company=from_comp,
                to_company=to_comp,
                relationship_type=rel_type
            )
            if self.instance:
                qs = qs.exclude(id=self.instance.id)
            if qs.exists():
                raise serializers.ValidationError({
                    'non_field_errors': f"A {rel_type} relationship already exists between {from_comp.name} and {to_comp.name}."
                })

        return attrs


class CompanyRelationshipListSerializer(serializers.ModelSerializer):
    """Lightweight representation for relationship list views."""

    from_company_name = serializers.CharField(source='from_company.name', read_only=True)
    to_company_name = serializers.CharField(source='to_company.name', read_only=True)
    relationship_type_display = serializers.CharField(source='get_relationship_type_display', read_only=True)
    is_active = serializers.SerializerMethodField()

    class Meta:
        model = CompanyRelationship
        fields = [
            'id',
            'from_company',
            'from_company_name',
            'to_company',
            'to_company_name',
            'relationship_type',
            'relationship_type_display',
            'ownership_percentage',
            'start_date',
            'end_date',
            'description',
            'is_active',
            'created_at',
            'updated_at',
        ]
        read_only_fields = fields

    def get_is_active(self, obj):
        if not obj.end_date:
            return True
        return obj.end_date >= timezone.now().date()


class CompanyRelationshipDropdownSerializer(serializers.ModelSerializer):
    """Minimal representation for select options."""

    from_company_name = serializers.CharField(source='from_company.name', read_only=True)
    to_company_name = serializers.CharField(source='to_company.name', read_only=True)
    relationship_type_display = serializers.CharField(source='get_relationship_type_display', read_only=True)

    class Meta:
        model = CompanyRelationship
        fields = [
            'id',
            'from_company',
            'from_company_name',
            'to_company',
            'to_company_name',
            'relationship_type',
            'relationship_type_display',
        ]
        read_only_fields = fields


class CompanyRelationshipDetailSerializer(serializers.ModelSerializer):
    """Full representation for relationship retrieve endpoints."""

    from_company_name = serializers.CharField(source='from_company.name', read_only=True)
    from_company_short_name = serializers.CharField(source='from_company.short_name', read_only=True)
    to_company_name = serializers.CharField(source='to_company.name', read_only=True)
    to_company_short_name = serializers.CharField(source='to_company.short_name', read_only=True)
    relationship_type_display = serializers.CharField(source='get_relationship_type_display', read_only=True)
    is_active = serializers.SerializerMethodField()

    class Meta:
        model = CompanyRelationship
        fields = [
            'id',
            'from_company',
            'from_company_name',
            'from_company_short_name',
            'to_company',
            'to_company_name',
            'to_company_short_name',
            'relationship_type',
            'relationship_type_display',
            'ownership_percentage',
            'start_date',
            'end_date',
            'description',
            'is_active',
            'created_at',
            'updated_at',
        ]
        read_only_fields = fields

    def get_is_active(self, obj):
        if not obj.end_date:
            return True
        return obj.end_date >= timezone.now().date()


class CompanyRelationshipCreateSerializer(CompanyRelationshipValidationMixin, serializers.ModelSerializer):
    """Write serializer for creating a company relationship."""

    class Meta:
        model = CompanyRelationship
        fields = ['id'] + WRITABLE_FIELDS
        read_only_fields = ['id']

    def to_representation(self, instance):
        return CompanyRelationshipDetailSerializer(instance, context=self.context).data


class CompanyRelationshipUpdateSerializer(CompanyRelationshipValidationMixin, serializers.ModelSerializer):
    """Write serializer for updating an existing company relationship."""

    class Meta:
        model = CompanyRelationship
        fields = ['id'] + WRITABLE_FIELDS
        read_only_fields = ['id']
        extra_kwargs = {
            'from_company': {'required': False},
            'to_company': {'required': False},
            'relationship_type': {'required': False},
        }

    def to_representation(self, instance):
        return CompanyRelationshipDetailSerializer(instance, context=self.context).data


class CompanyRelationshipSerializer(serializers.ModelSerializer):
    """Backwards-compatible serializer for legacy imports and endpoints."""

    from_company_name = serializers.CharField(source='from_company.name', read_only=True)
    to_company_name = serializers.CharField(source='to_company.name', read_only=True)
    relationship_type_display = serializers.CharField(source='get_relationship_type_display', read_only=True)

    class Meta:
        model = CompanyRelationship
        fields = '__all__'
        read_only_fields = ['id', 'created_at', 'updated_at']
