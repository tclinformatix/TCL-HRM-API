from rest_framework import serializers
from .models import (
    Feature, Action, Permission, Role, RolePermission, 
    UserRole, UserPermission, UserExtentededPermission,RoleExtentededPermission
)
from authentication.models import HRMUser
from business_company.models import Company,CompanyLocation
from django.db.models import Q
from django.utils import timezone
from business_company.serializers import CompanySerializer


class FeatureSerializer(serializers.ModelSerializer):
    """Serializer for Feature model."""
    
    parent_feature_name = serializers.CharField(source='parent_feature.name', read_only=True)
    children_count = serializers.SerializerMethodField()
    parent_hierarchy = serializers.SerializerMethodField()
    
    class Meta:
        model = Feature
        fields = [
            'id', 'name', 'description', 'parent_feature', 'parent_feature_name',
            'is_active', 'children_count', 'parent_hierarchy', 'created_at', 'updated_at'
        ]
        read_only_fields = ['id', 'created_at', 'updated_at']
    
    def get_children_count(self, obj):
        if hasattr(obj, 'children_count_val'):
            return obj.children_count_val
        return Feature.objects.filter(parent_feature=obj).count()

    def get_parent_hierarchy(self, obj):
        """Get full parent hierarchy using select_related data (no extra DB hits)."""
        hierarchy = []
        current_feature = obj
        seen = set()
        while current_feature.parent_feature_id and current_feature.parent_feature_id not in seen:
            seen.add(current_feature.parent_feature_id)
            current_feature = current_feature.parent_feature
            hierarchy.append({
                'id': current_feature.id,
                'name': current_feature.name
            })
        return list(reversed(hierarchy))
    
    def validate(self, data):
        """Custom validation for feature."""
        # Prevent circular references
        if 'parent_feature' in data and data['parent_feature']:
            parent = data['parent_feature']
            current_feature = self.instance
            
            # Check if setting parent would create a circular reference
            def check_circular(feature, target_parent):
                if feature == target_parent:
                    return True
                if feature and feature.parent_feature:
                    return check_circular(feature.parent_feature, target_parent)
                return False
            
            if current_feature and check_circular(parent, current_feature):
                raise serializers.ValidationError(
                    "Setting this parent would create a circular reference."
                )
        
        return data


class ActionSerializer(serializers.ModelSerializer):
    """Serializer for Action model."""

    display_name = serializers.SerializerMethodField()

    class Meta:
        model = Action
        fields = ['id', 'name', 'display_name', 'is_active', 'created_at', 'updated_at']
        read_only_fields = ['id', 'created_at', 'updated_at']

    def get_display_name(self, obj):
        return obj.label


class PermissionSerializer(serializers.ModelSerializer):
    """
    Serializer for the canonical (feature, action) Permission.

    `actions`, `actions_detail` and `actions_names` are kept as single-element
    arrays purely so the not-yet-rebuilt frontend pages keep rendering across
    the deploy boundary. New callers should use `action` / `action_detail` /
    `key` and treat the plural fields as deprecated.
    """

    feature_name = serializers.CharField(source='feature.name', read_only=True)
    feature_label = serializers.SerializerMethodField()
    action_detail = ActionSerializer(source='action', read_only=True)
    action_name = serializers.CharField(source='action.name', read_only=True)
    key = serializers.CharField(read_only=True)
    company_detail = CompanySerializer(source='company', many=True, read_only=True)
    company_names = serializers.SerializerMethodField()
    is_auto_generated = serializers.SerializerMethodField()

    # --- deprecated compatibility fields -------------------------------
    actions = serializers.SerializerMethodField()
    actions_detail = serializers.SerializerMethodField()
    actions_names = serializers.SerializerMethodField()

    class Meta:
        model = Permission
        fields = [
            'id', 'feature', 'feature_name', 'feature_label',
            'action', 'action_detail', 'action_name', 'key',
            'actions', 'actions_detail', 'actions_names',
            'company', 'company_detail', 'company_names',
            'permission_name', 'description', 'is_active', 'is_auto_generated',
            'created_at', 'updated_at'
        ]
        read_only_fields = ['id', 'created_at', 'updated_at']

    def get_feature_label(self, obj):
        return obj.feature.label

    def get_actions(self, obj):
        return [obj.action_id] if obj.action_id else []

    def get_actions_detail(self, obj):
        return [ActionSerializer(obj.action).data] if obj.action_id else []

    def get_actions_names(self, obj):
        return [obj.action.label] if obj.action_id else []

    def get_company_names(self, obj):
        """Get list of company names - optimized with prefetch."""
        # Since we prefetched company, this won't hit the database
        return [company.name for company in obj.company.all()]

    def get_is_auto_generated(self, obj):
        """Check if this permission was auto-generated."""
        return bool(obj.permission_name and obj.permission_name.startswith('[Auto]'))


def with_role_counts(queryset):
    """
    Annotate `permissions_count_val` / `users_count_val` as correlated subqueries.

    Two `Count()`s over `role_permissions__permission` and `user_roles` in one
    query would join both to each role — 1,305 permissions x 459 members is a
    ~600k-row intermediate for the default role alone.
    """
    from django.db.models import Count, IntegerField, OuterRef, Subquery
    from django.db.models.functions import Coalesce

    now = timezone.now()
    permission_counts = (
        RolePermission.permission.through.objects.filter(rolepermission__role_id=OuterRef('pk'))
        .order_by().values('rolepermission__role_id').annotate(total=Count('id')).values('total')
    )
    user_counts = (
        UserRole.role.through.objects.filter(
            role_id=OuterRef('pk'), userrole__is_active=True, userrole__effective_from__lte=now,
        ).filter(Q(userrole__effective_to__isnull=True) | Q(userrole__effective_to__gte=now))
        .order_by().values('role_id').annotate(total=Count('id')).values('total')
    )
    return queryset.annotate(
        permissions_count_val=Coalesce(Subquery(permission_counts, output_field=IntegerField()), 0),
        users_count_val=Coalesce(Subquery(user_counts, output_field=IntegerField()), 0),
    )


class RoleSerializer(serializers.ModelSerializer):
    """Serializer for Role model."""

    permissions_count = serializers.SerializerMethodField()
    users_count = serializers.SerializerMethodField()

    class Meta:
        model = Role
        fields = [
            'id', 'name', 'description', 'is_active', 'is_system_role',
            'permissions_count', 'users_count', 'created_at', 'updated_at'
        ]
        read_only_fields = ['id', 'created_at', 'updated_at']

    def get_permissions_count(self, obj):
        """
        Number of permissions the role grants.

        Previously counted `RolePermission` rows, of which a role has at most
        one, so every badge read 0 or 1.
        """
        if hasattr(obj, 'permissions_count_val'):
            return obj.permissions_count_val
        return RolePermission.permission.through.objects.filter(rolepermission__role=obj).count()

    def get_users_count(self, obj):
        """Get count of users with this role."""
        if hasattr(obj, 'users_count_val'):
            return obj.users_count_val
        current_time = timezone.now()
        
        return UserRole.objects.filter(
            role=obj,
            is_active=True,
            effective_from__lte=current_time
        ).filter(
            Q(effective_to__isnull=True) | Q(effective_to__gte=current_time)
        ).count()


class RolePermissionSerializer(serializers.ModelSerializer):
    """Serializer for RolePermission model."""
    
    role_name = serializers.CharField(source='role.name', read_only=True)
    permissions_detail = PermissionSerializer(source='permission', many=True, read_only=True)
    granted_by_username = serializers.CharField(source='granted_by.username', read_only=True)
    permissions_count = serializers.SerializerMethodField()
    auto_generated_count = serializers.SerializerMethodField()
    
    class Meta:
        model = RolePermission
        fields = [
            'id', 'role', 'role_name', 'permission', 'permissions_detail',
            'permissions_count', 'auto_generated_count', 'granted_by', 
            'granted_by_username', 'created_at', 'updated_at'
        ]
        read_only_fields = ['id', 'created_at', 'updated_at']
    
    def get_permissions_count(self, obj):
        """Get count of permissions in this role permission."""
        return obj.permission.count()
    
    def get_auto_generated_count(self, obj):
        """Get count of auto-generated permissions."""
        return obj.permission.filter(
            permission_name__startswith='[Auto]'
        ).count()


class UserRoleSerializer(serializers.ModelSerializer):
    """Serializer for UserRole model."""
    
    username = serializers.CharField(source='user.username', read_only=True)
    user_email = serializers.CharField(source='user.email', read_only=True)
    roles_detail = RoleSerializer(source='role', many=True, read_only=True)
    roles_names = serializers.SerializerMethodField()
    assigned_by_username = serializers.CharField(source='assigned_by.username', read_only=True)
    is_currently_active = serializers.SerializerMethodField()
    
    class Meta:
        model = UserRole
        fields = [
            'id', 'user', 'username', 'user_email', 'role', 'roles_detail',
            'roles_names', 'assigned_by', 'assigned_by_username',
            'effective_from', 'effective_to', 'is_active', 'is_currently_active',
            'created_at', 'updated_at'
        ]
        read_only_fields = ['id', 'created_at', 'updated_at']
    
    def get_roles_names(self, obj):
        """Get list of role names."""
        return [role.name for role in obj.role.all()]
    
    def get_is_currently_active(self, obj):
        """Check if the user role is currently active (considering dates)."""
        from django.utils import timezone
        current_time = timezone.now()
        
        if not obj.is_active:
            return False
        
        if obj.effective_from > current_time:
            return False
        
        if obj.effective_to and obj.effective_to < current_time:
            return False
        
        return True
    
    def validate(self, data):
        """Custom validation for user role."""
        if 'effective_to' in data and 'effective_from' in data:
            if data['effective_to'] and data['effective_to'] < data['effective_from']:
                raise serializers.ValidationError(
                    "Effective to date cannot be before effective from date."
                )
        
        return data


class UserPermissionSerializer(serializers.ModelSerializer):
    """Serializer for UserPermission model."""
    
    username = serializers.CharField(source='user.username', read_only=True)
    user_email = serializers.CharField(source='user.email', read_only=True)
    permissions_detail = PermissionSerializer(source='permission', many=True, read_only=True)
    permissions_summary = serializers.SerializerMethodField()
    assigned_by_username = serializers.CharField(source='assigned_by.username', read_only=True)
    is_currently_active = serializers.SerializerMethodField()
    permission_type_display = serializers.CharField(source='get_permission_type_display', read_only=True)
    auto_generated_count = serializers.SerializerMethodField()
    
    class Meta:
        model = UserPermission
        fields = [
            'id', 'user', 'username', 'user_email', 'permission', 'permissions_detail',
            'permissions_summary', 'permission_type', 'permission_type_display',
            'assigned_by', 'assigned_by_username', 'effective_from', 'effective_to',
            'is_active', 'is_currently_active', 'auto_generated_count', 'reason', 
            'created_at', 'updated_at'
        ]
        read_only_fields = ['id', 'created_at', 'updated_at']
    
    def get_permissions_summary(self, obj):
        """Get summary of permissions."""
        permissions_data = []
        for permission in obj.permission.all():
            companies = [company.name for company in permission.company.all()]
            permissions_data.append({
                'feature': permission.feature.name,
                'action': permission.action.name if permission.action_id else None,
                # Deprecated single-element array; see PermissionSerializer.
                'actions': [permission.action.label] if permission.action_id else [],
                'companies': companies,
                'permission_name': permission.permission_name,
                'is_auto_generated': bool(permission.permission_name and permission.permission_name.startswith('[Auto]'))
            })
        return permissions_data
    
    def get_auto_generated_count(self, obj):
        """Get count of auto-generated permissions."""
        return obj.permission.filter(
            permission_name__startswith='[Auto]'
        ).count()
    
    def get_is_currently_active(self, obj):
        """Check if the user permission is currently active (considering dates)."""
        from django.utils import timezone
        current_time = timezone.now()
        
        if not obj.is_active:
            return False
        
        if obj.effective_from > current_time:
            return False
        
        if obj.effective_to and obj.effective_to < current_time:
            return False
        
        return True
    
    def validate(self, data):
        """Custom validation for user permission."""
        if 'effective_to' in data and 'effective_from' in data:
            if data['effective_to'] and data['effective_to'] < data['effective_from']:
                raise serializers.ValidationError(
                    "Effective to date cannot be before effective from date."
                )
        
        return data


class UserSerializer(serializers.ModelSerializer):
    """Basic serializer for HRMUser model (for reference in permission serializers)."""
    
    class Meta:
        model = HRMUser
        fields = ['id', 'username', 'email', 'is_active', 'date_joined']
        read_only_fields = ['id', 'date_joined']


class RoleExtentededPermissionSerializer(serializers.ModelSerializer):
    """Serializer for RoleExtentededPermission model."""
    
    role_name = serializers.CharField(source='role.name', read_only=True)
    companies_detail = CompanySerializer(source='companies', many=True, read_only=True)
    companies_names = serializers.SerializerMethodField()
    locations_detail = serializers.SerializerMethodField()
    locations_names = serializers.SerializerMethodField()
    companies_count = serializers.SerializerMethodField()
    locations_count = serializers.SerializerMethodField()
    
    class Meta:
        model = RoleExtentededPermission
        fields = [
            'id', 'role', 'role_name', 'companies', 'companies_detail', 
            'companies_names', 'companies_count', 'locations', 'locations_detail',
            'locations_names', 'locations_count', 'is_active', 'created_at', 'updated_at'
        ]
        read_only_fields = ['id', 'created_at', 'updated_at']
    
    def get_companies_names(self, obj):
        """Get list of company names."""
        return [company.name for company in obj.companies.all()]
    
    def get_locations_detail(self, obj):
        """Get detailed location information."""
        locations_data = []
        for location in obj.locations.all():
            locations_data.append({
                'id': location.id,
                'name': location.name,
                'location_type': location.get_location_type_display(),
                'company_name': location.company.name,
                'city': location.city,
                'country': str(location.country) if location.country else None
            })
        return locations_data
    
    def get_locations_names(self, obj):
        """Get list of location names."""
        return [location.name for location in obj.locations.all()]
    
    def get_companies_count(self, obj):
        """Get count of companies."""
        return obj.companies.count()
    
    def get_locations_count(self, obj):
        """Get count of locations."""
        return obj.locations.count()


class UserExtentededPermissionSerializer(serializers.ModelSerializer):
    """Serializer for UserExtentededPermission model."""
    
    username = serializers.CharField(source='user.username', read_only=True)
    user_email = serializers.CharField(source='user.email', read_only=True)
    employee_name = serializers.SerializerMethodField()
    employee_id = serializers.SerializerMethodField()
    companies_detail = CompanySerializer(source='companies', many=True, read_only=True)
    companies_names = serializers.SerializerMethodField()
    locations_detail = serializers.SerializerMethodField()
    locations_names = serializers.SerializerMethodField()
    companies_count = serializers.SerializerMethodField()
    locations_count = serializers.SerializerMethodField()
    
    class Meta:
        model = UserExtentededPermission
        fields = [
            'id', 'user', 'username', 'user_email', 'employee_name', 'employee_id',
            'companies', 'companies_detail', 'companies_names', 'companies_count', 
            'locations', 'locations_detail', 'locations_names', 'locations_count',
            'is_active', 'created_at', 'updated_at'
        ]
        read_only_fields = ['id', 'created_at', 'updated_at']
    
    def get_employee_name(self, obj):
        """Get employee full name."""
        if hasattr(obj.user, 'employee_profile') and obj.user.employee_profile:
            return obj.user.employee_profile.employee_full_name()
        return None
    
    def get_employee_id(self, obj):
        """Get employee ID."""
        if hasattr(obj.user, 'employee_profile') and obj.user.employee_profile:
            return obj.user.employee_profile.employee_id
        return None
    
    def get_companies_names(self, obj):
        """Get list of company names."""
        return [company.name for company in obj.companies.all()]
    
    def get_locations_detail(self, obj):
        """Get detailed location information."""
        locations_data = []
        for location in obj.locations.all():
            locations_data.append({
                'id': location.id,
                'name': location.name,
                'location_type': location.get_location_type_display(),
                'company_name': location.company.name,
                'city': location.city,
                'country': str(location.country) if location.country else None
            })
        return locations_data
    
    def get_locations_names(self, obj):
        """Get list of location names."""
        return [location.name for location in obj.locations.all()]
    
    def get_companies_count(self, obj):
        """Get count of companies."""
        return obj.companies.count()
    
    def get_locations_count(self, obj):
        """Get count of locations."""
        return obj.locations.count()