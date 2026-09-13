from django.utils import timezone
from ..models import (
    Feature, Action, Permission, RolePermission, 
    UserPermission
)
from django.db import transaction

class HierarchicalPermissionMixin:
    """Mixin to handle hierarchical permission logic"""

    def get_feature_hierarchy(self, super_user=False, features_name=[]):
        """Get the hierarchy of features starting from a given feature"""
        hierarchy = {}
        # `select_related`: every child reads `feature.parent_feature` below,
        # which was one query per feature — 283 on each sidebar load, app-wide.
        all_features = Feature.objects.filter(is_active=True).select_related('parent_feature')
        
        for feature in all_features:
            has_permission = super_user or feature.name in features_name

            if feature.parent_feature is None:
                # Root feature.
                #
                # `name` matters as much here as on a child: the frontend builds
                # its permission map from entries that carry one
                # (useMenuPermissions.js), so omitting it left every root module
                # absent from that map and made any top-level leaf menu item
                # invisible no matter what was granted.
                if feature.name not in hierarchy:
                    hierarchy[feature.name] = {
                        'id': feature.id,
                        'name': feature.name,
                        'label': feature.description,
                        'has_permission': has_permission,
                        'children': [],
                    }
            else:
                parent_name = feature.parent_feature.name
                parent_id = feature.parent_feature.id
                parent_label = feature.parent_feature.description
                parent_permission = super_user or parent_name in features_name

                # Create parent if not already in hierarchy (same `name`
                # requirement as the root branch above).
                if parent_name not in hierarchy:
                    hierarchy[parent_name] = {
                        'id': parent_id,
                        'name': parent_name,
                        'label': parent_label,
                        'has_permission': parent_permission,
                        'children': [],
                    }

                # Append the current feature as child
                hierarchy[parent_name]['children'].append({
                    'id': feature.id,
                    'name': feature.name,
                    'has_permission': has_permission,
                    'label': feature.description,
                })

        return hierarchy
    
    def get_parent_features(self, feature):
        """Get all parent features of a given feature"""
        parents = []
        current_feature = feature
        while current_feature.parent_feature:
            current_feature = current_feature.parent_feature
            parents.append(current_feature)
        return parents
    
    def get_all_child_features(self, feature):
        """
        Get all child features using iterative approach (better performance for large hierarchies).
        """
        child_features = []
        features_to_process = [feature]
        
        while features_to_process:
            current_feature = features_to_process.pop(0)
            
            # Get direct children of current feature
            children = Feature.objects.filter(parent_feature=current_feature)
            
            for child in children:
                child_features.append(child)
                features_to_process.append(child)  # Add to queue for processing
        
        return child_features
    
    def create_parent_view_permissions(self, feature, companies, granted_by=None):
        """
        Ensure a `view` permission exists on every ancestor of `feature`, so a
        grant deep in the tree doesn't leave the user unable to reach it.

        Previously this filtered on `permission_name__startswith='[Auto]'` but
        created rows without ever setting `permission_name`, so the filter never
        matched and a fresh row was created on every call. `(feature, action)` is
        now unique, so get_or_create is both correct and idempotent.
        """
        parent_features = self.get_parent_features(feature)
        created_permissions = []

        if not parent_features:
            return created_permissions

        view_action, _ = Action.objects.get_or_create(
            name='view', defaults={'display_name': 'View'}
        )

        for parent_feature in parent_features:
            with transaction.atomic():
                permission, created = Permission.objects.get_or_create(
                    feature=parent_feature,
                    action=view_action,
                    defaults={
                        'is_active': True,
                        'permission_name': f"[Auto] {parent_feature.name}:view",
                    },
                )
                if companies:
                    permission.company.add(*companies)
                created_permissions.append(permission)

        return created_permissions
    
    def assign_parent_permissions_to_user(self, user, feature, companies, assigned_by=None, effective_from=None, effective_to=None):
        """Assign parent view permissions directly to user"""
        parent_permissions = self.create_parent_view_permissions(feature, companies, assigned_by)
        
        if not parent_permissions:
            return []
        
        assigned_permissions = []
        
        for permission in parent_permissions:
            # Check if user already has this permission
            existing_user_permission = UserPermission.objects.filter(
                user=user,
                permission=permission,
                is_active=True
            ).first()
            
            if not existing_user_permission:
                with transaction.atomic():
                    user_permission = UserPermission.objects.create(
                        user=user,
                        permission_type='GRANT',
                        assigned_by=assigned_by,
                        effective_from=effective_from or timezone.now(),
                        effective_to=effective_to,
                        reason=f"Auto-assigned parent view permission for {feature.name}",
                        is_active=True
                    )
                    user_permission.permission.add(permission)
                    assigned_permissions.append(user_permission)
            else:
                # Add permission to existing user permission if not already there
                if not existing_user_permission.permission.filter(id=permission.id).exists():
                    existing_user_permission.permission.add(permission)
                assigned_permissions.append(existing_user_permission)
        
        return assigned_permissions
    
    def assign_parent_permissions_to_role(self, role, feature, companies, granted_by=None):
        """Assign parent view permissions to role"""
        parent_permissions = self.create_parent_view_permissions(feature, companies, granted_by)
        
        if not parent_permissions:
            return []
        
        assigned_permissions = []
        
        # Get or create role permission for this role
        role_permission, created = RolePermission.objects.get_or_create(
            role=role,
            defaults={'granted_by': granted_by}
        )
        
        for permission in parent_permissions:
            # Add permission to role if not already there
            if not role_permission.permission.filter(id=permission.id).exists():
                role_permission.permission.add(permission)
            assigned_permissions.append(permission)
        
        return assigned_permissions

