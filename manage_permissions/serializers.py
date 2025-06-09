from rest_framework import serializers
from .models import (
    Feature, Action, Permission, Role, RolePermission, 
    UserRole, UserPermission
)
from authentication.models import HRMUser
from django.db.models import Q
from django.utils import timezone


class FeatureSerializer(serializers.ModelSerializer):
    """Serializer for Feature model."""
    
    parent_feature_name = serializers.CharField(source='parent_feature.name', read_only=True)
    children_count = serializers.SerializerMethodField()
    
    class Meta:
        model = Feature
        fields = [
            'id', 'name', 'description', 'parent_feature', 'parent_feature_name',
            'is_active', 'children_count', 'created_at', 'updated_at'
        ]
        read_only_fields = ['id', 'created_at', 'updated_at']
    
    def get_children_count(self, obj):
        """Get count of child features."""
        return Feature.objects.filter(parent_feature=obj).count()
    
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
    
    display_name = serializers.CharField(source='get_name_display', read_only=True)
    
    class Meta:
        model = Action
        fields = ['id', 'name', 'display_name', 'is_active', 'created_at', 'updated_at']
        read_only_fields = ['id', 'created_at', 'updated_at']


class PermissionSerializer(serializers.ModelSerializer):
    """Serializer for Permission model."""
    
    feature_name = serializers.CharField(source='feature.name', read_only=True)
    actions_detail = ActionSerializer(source='actions', many=True, read_only=True)
    actions_names = serializers.SerializerMethodField()
    
    class Meta:
        model = Permission
        fields = [
            'id', 'feature', 'feature_name', 'actions', 'actions_detail', 
            'actions_names', 'permission_name', 'description', 'is_active',
            'created_at', 'updated_at'
        ]
        read_only_fields = ['id', 'created_at', 'updated_at']
    
    def get_actions_names(self, obj):
        """Get list of action names."""
        return [action.get_name_display() for action in obj.actions.all()]
    
    def validate(self, data):
        """Custom validation for permission."""
        # Ensure feature is active
        if 'feature' in data and data['feature'] and not data['feature'].is_active:
            raise serializers.ValidationError(
                "Cannot create permission for inactive feature."
            )
        
        return data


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
        """Get count of permissions associated with this role."""
        return RolePermission.objects.filter(role=obj).count()
    
    def get_users_count(self, obj):
        """Get count of users with this role."""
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
    
    class Meta:
        model = RolePermission
        fields = [
            'id', 'role', 'role_name', 'permission', 'permissions_detail',
            'permissions_count', 'granted_by', 'granted_by_username',
            'created_at', 'updated_at'
        ]
        read_only_fields = ['id', 'created_at', 'updated_at']
    
    def get_permissions_count(self, obj):
        """Get count of permissions in this role permission."""
        return obj.permission.count()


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
    
    class Meta:
        model = UserPermission
        fields = [
            'id', 'user', 'username', 'user_email', 'permission', 'permissions_detail',
            'permissions_summary', 'permission_type', 'permission_type_display',
            'assigned_by', 'assigned_by_username', 'effective_from', 'effective_to',
            'is_active', 'is_currently_active', 'reason', 'created_at', 'updated_at'
        ]
        read_only_fields = ['id', 'created_at', 'updated_at']
    
    def get_permissions_summary(self, obj):
        """Get summary of permissions."""
        permissions_data = []
        for permission in obj.permission.all():
            actions = [action.get_name_display() for action in permission.actions.all()]
            permissions_data.append({
                'feature': permission.feature.name,
                'actions': actions,
                'permission_name': permission.permission_name
            })
        return permissions_data
    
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

