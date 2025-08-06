from django.shortcuts import get_object_or_404
from rest_framework import viewsets, status, permissions
from rest_framework.decorators import action
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from django.db import transaction, IntegrityError
from django.db.models import Q,Exists,OuterRef,Prefetch
from django.utils import timezone
from datetime import datetime
from collections import defaultdict

from .models import (
    Feature, Action, Permission, Role, RolePermission, 
    UserRole, UserPermission, RoleExtentededPermission, UserExtentededPermission
)
from .serializers import (
    FeatureSerializer, ActionSerializer, PermissionSerializer,
    RoleSerializer, RolePermissionSerializer, UserRoleSerializer,
    UserPermissionSerializer, UserExtentededPermissionSerializer, RoleExtentededPermissionSerializer
)
from business_company.models import Company, CompanyLocation
from audit.models import CRUDLog
from system_manager.utils import PrivateUserData

class AuditLogMixin:
    """Mixin to add audit logging functionality to viewsets"""
    
    def log_action(self, action, instance=None, changes=None):
        """Create an audit log entry"""

        if instance:
            model_name = instance._meta.model_name 
            record_id = str(instance.pk)
        else:
            model_name = getattr(self, 'model', None)
            if model_name:
                model_name = model_name._meta.model_name
            else:
                viewset_name = self.__class__.__name__
                if 'ViewSet' in viewset_name:
                    model_name = viewset_name.replace('ViewSet', '').lower()
                else:
                    model_name = 'unknown'
            record_id = None
        
        print(f"Action: {action}")
        print(f"Instance: {instance}")
        print(f"Model name: {model_name}")
        print(f"Record ID: {record_id}")
        
        ip_address = self.request.META.get('REMOTE_ADDR')
        user_agent = self.request.META.get('HTTP_USER_AGENT', '')
        
        try:
            CRUDLog.objects.create(
                user=self.request.user,
                action=action,
                model_name=model_name,
                record_id=record_id,
                ip_address=ip_address,
                user_agent=user_agent,
                changes=changes or {}  # Ensure changes is never None
            )
            print(f"Audit log created successfully for {action} on {model_name}")
        except Exception as e:
            print(f"Could not save in CRUDLog: {str(e)}")
            
    def get_changes_dict(self, old_instance, new_data):
        """Get dictionary of changes between old and new data"""
        changes = {}
        for key, new_value in new_data.items():
            old_value = getattr(old_instance, key, None)
            if old_value != new_value:
                changes[key] = {
                    'old': str(old_value) if old_value is not None else None,
                    'new': str(new_value) if new_value is not None else None
                }
        return changes


class HierarchicalPermissionMixin:
    """Mixin to handle hierarchical permission logic"""

    def get_feature_hierarchy(self, super_user=False, features_name=[]):
        """Get the hierarchy of features starting from a given feature"""
        hierarchy = {}
        all_features = Feature.objects.filter(is_active=True)
        
        for feature in all_features:
            has_permission = super_user or feature.name in features_name

            if feature.parent_feature is None:
                # Root feature
                if feature.name not in hierarchy:
                    hierarchy[feature.name] = {
                        'id': feature.id,
                        'label': feature.description,
                        'has_permission': has_permission,
                        'children': [],
                    }
            else:
                parent_name = feature.parent_feature.name
                parent_id = feature.parent_feature.id
                parent_label = feature.parent_feature.description
                parent_permission = super_user or parent_name in features_name

                # Create parent if not already in hierarchy
                if parent_name not in hierarchy:
                    hierarchy[parent_name] = {
                        'id': parent_id,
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
        """Create view permissions for all parent features"""
        parent_features = self.get_parent_features(feature)
        created_permissions = []
        
        if not parent_features:
            return created_permissions
        
        # Get or create the 'view' action
        view_action, _ = Action.objects.get_or_create(name='view')
        
        for parent_feature in parent_features:
            # Check if a view permission already exists for this parent feature
            existing_permission = Permission.objects.filter(
                feature=parent_feature,
                actions=view_action,
                permission_name__startswith='[Auto]'
            ).first()
            
            if not existing_permission:
                
                with transaction.atomic():
                    permission,created = Permission.objects.get_or_create(
                        feature=parent_feature,
                        is_active=True
                    )
                    permission.actions.add(view_action)
                    permission.company.set(companies)
                    created_permissions.append(permission)
            else:
                # Update existing permission with new companies if needed
                existing_permission.company.add(*companies)
                created_permissions.append(existing_permission)
        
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


class FeatureViewSet(AuditLogMixin, viewsets.ViewSet):
    """
    ViewSet for Feature model providing CRUD operations.
    Manages system features/modules that can have permissions.
    """
    
    queryset = Feature.objects.all()
    permission_classes = [IsAuthenticated]

    @staticmethod
    def create_feature_bulk(name, label, parent=None):
        feature, created = Feature.objects.get_or_create(
            name=name,
            defaults={'description': label, 'parent_feature': parent}
        )
        if not created:
            # Update description or parent if needed
            if feature.description != label or feature.parent_feature != parent:
                feature.description = label
                feature.parent_feature = parent
                feature.save()
        return feature

    @staticmethod
    def recurse_features(feature_data, parent=None):
        """
        feature_data can be either:
        - dict where keys are feature names and value is dict with label & children
        - or a list of dicts with 'key' and 'label' and optional children
        """
        if isinstance(feature_data, dict):
            # Top-level or nested dict
            for name, val in feature_data.items():
                label = val.get('label')
                feature = FeatureViewSet.create_feature_bulk(name, label, parent)
                children = val.get('children', [])
                if children:
                    FeatureViewSet.recurse_features(children, parent=feature)

        elif isinstance(feature_data, list):
            # List of dicts with key and label
            for item in feature_data:
                name = item.get('key')
                label = item.get('label')
                feature = FeatureViewSet.create_feature_bulk(name, label, parent)
                children = item.get('children', [])
                if children:
                    FeatureViewSet.recurse_features(children, parent=feature)
    
    @action(detail=False, methods=['GET'], url_path='fetch-all', url_name='fetch-all')
    def fetch_all_features(self, request):
        """Retrieves all features."""
        features = Feature.objects.all().order_by('name')
        serializer = FeatureSerializer(features, many=True)
        self.log_action('READ', changes={'count': features.count()})
        return Response(serializer.data, status=status.HTTP_200_OK)
    
    @action(detail=True, methods=['GET'], url_path='fetch-feature', url_name='fetch-feature')
    def fetch_feature(self, request, pk=None):
        """Retrieves a single feature by ID."""
        try:
            feature = Feature.objects.get(pk=pk)
            serializer = FeatureSerializer(feature)
            self.log_action('READ', feature)
            return Response(serializer.data, status=status.HTTP_200_OK)
        except Feature.DoesNotExist:
            return Response({'error': 'Feature not found'}, status=status.HTTP_404_NOT_FOUND)
    
    @action(detail=False, methods=['POST'], url_path='create', url_name='create')
    def create_feature(self, request):
        """Creates a new feature."""
        serializer = FeatureSerializer(data=request.data)
        if serializer.is_valid():
            try:
                with transaction.atomic():
                    instance = serializer.save()
                    self.log_action('CREATE', instance, serializer.data)
                return Response(serializer.data, status=status.HTTP_201_CREATED)
            except IntegrityError:
                return Response({'error': 'Feature name must be unique'}, status=status.HTTP_400_BAD_REQUEST)
        return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)
    
    @action(detail=False,methods=['POST'],url_name='bulk-create',url_path='bulk-create',permission_classes=[permissions.AllowAny])
    def bulk_create(self,request):
        feature_data = request.data
        if feature_data:
            FeatureViewSet.recurse_features(feature_data)
        else:
            return Response({'error':'Cannot register feature'},status=status.HTTP_400_BAD_REQUEST)
        return Response({'success':True,'msg':'Features registered successfully'},status=status.HTTP_201_CREATED)
    
    @action(detail=True, methods=['PUT'], url_path='update', url_name='update')
    def update_feature(self, request, pk=None):
        """Updates an existing feature."""
        try:
            feature = Feature.objects.get(pk=pk)
            serializer = FeatureSerializer(feature, data=request.data)
            if serializer.is_valid():
                with transaction.atomic():
                    changes = self.get_changes_dict(feature, serializer.validated_data)
                    instance = serializer.save()
                    self.log_action('UPDATE', instance, changes)
                return Response(serializer.data, status=status.HTTP_200_OK)
            return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)
        except Feature.DoesNotExist:
            return Response({'error': 'Feature not found'}, status=status.HTTP_404_NOT_FOUND)
    
    @action(detail=True, methods=['DELETE'], url_path='delete', url_name='delete')
    def delete_feature(self, request, pk=None):
        """Deletes a feature."""
        try:
            feature = Feature.objects.get(pk=pk)
            feature_data = FeatureSerializer(feature).data
            with transaction.atomic():
                self.log_action('DELETE', feature, feature_data)
                feature.delete()
            return Response({'message': 'Feature deleted successfully'}, status=status.HTTP_204_NO_CONTENT)
        except Feature.DoesNotExist:
            return Response({'error': 'Feature not found'}, status=status.HTTP_404_NOT_FOUND)
    
    @action(detail=False, methods=['GET'], url_path='hierarchy', url_name='hierarchy')
    def get_feature_hierarchy(self, request):
        """Gets features in hierarchical structure."""
        # Get root features (no parent)
        root_features = Feature.objects.filter(parent_feature=None, is_active=True)
        
        def build_hierarchy(feature):
            children = Feature.objects.filter(parent_feature=feature, is_active=True)
            feature_data = FeatureSerializer(feature).data
            if children.exists():
                feature_data['children'] = [build_hierarchy(child) for child in children]
            return feature_data
        
        hierarchy = [build_hierarchy(feature) for feature in root_features]
        self.log_action('READ', changes={'operation': 'hierarchy'})
        return Response(hierarchy, status=status.HTTP_200_OK)


class ActionViewSet(AuditLogMixin, viewsets.ViewSet):
    """
    ViewSet for Action model providing CRUD operations.
    Manages actions that can be performed on features.
    """
    
    queryset = Action.objects.all()
    permission_classes = [IsAuthenticated]
    
    @action(detail=False, methods=['GET'], url_path='fetch-all', url_name='fetch-all')
    def fetch_all_actions(self, request):
        """Retrieves all actions."""
        actions = Action.objects.filter(is_active=True).order_by('name')
        serializer = ActionSerializer(actions, many=True)
        self.log_action('READ', changes={'count': actions.count()})
        return Response(serializer.data, status=status.HTTP_200_OK)
    
    @action(detail=True, methods=['GET'], url_path='fetch-action', url_name='fetch-action')
    def fetch_action(self, request, pk=None):
        """Retrieves a single action by ID."""
        try:
            action_obj = Action.objects.get(pk=pk)
            serializer = ActionSerializer(action_obj)
            self.log_action('READ', action_obj)
            return Response(serializer.data, status=status.HTTP_200_OK)
        except Action.DoesNotExist:
            return Response({'error': 'Action not found'}, status=status.HTTP_404_NOT_FOUND)
    
    @action(detail=False, methods=['POST'], url_path='create', url_name='create')
    def create_action(self, request):
        """Creates a new action."""
        serializer = ActionSerializer(data=request.data)
        if serializer.is_valid():
            try:
                with transaction.atomic():
                    instance = serializer.save()
                    self.log_action('CREATE', instance, serializer.data)
                return Response(serializer.data, status=status.HTTP_201_CREATED)
            except IntegrityError:
                return Response({'error': 'Action name must be unique'}, status=status.HTTP_400_BAD_REQUEST)
        return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)
    
    @action(detail=True, methods=['PUT'], url_path='update', url_name='update')
    def update_action(self, request, pk=None):
        """Updates an existing action."""
        try:
            action_obj = Action.objects.get(pk=pk)
            serializer = ActionSerializer(action_obj, data=request.data)
            if serializer.is_valid():
                with transaction.atomic():
                    changes = self.get_changes_dict(action_obj, serializer.validated_data)
                    instance = serializer.save()
                    self.log_action('UPDATE', instance, changes)
                return Response(serializer.data, status=status.HTTP_200_OK)
            return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)
        except Action.DoesNotExist:
            return Response({'error': 'Action not found'}, status=status.HTTP_404_NOT_FOUND)
    
    @action(detail=True, methods=['DELETE'], url_path='delete', url_name='delete')
    def delete_action(self, request, pk=None):
        """Deletes an action."""
        try:
            action_obj = Action.objects.get(pk=pk)
            action_data = ActionSerializer(action_obj).data
            with transaction.atomic():
                self.log_action('DELETE', action_obj, action_data)
                action_obj.delete()
            return Response({'message': 'Action deleted successfully'}, status=status.HTTP_204_NO_CONTENT)
        except Action.DoesNotExist:
            return Response({'error': 'Action not found'}, status=status.HTTP_404_NOT_FOUND)


class PermissionViewSet(AuditLogMixin, viewsets.ViewSet):
    """
    ViewSet for Permission model providing CRUD operations.
    Manages specific permissions (feature + actions combination).
    """
    
    queryset = Permission.objects.all()
    permission_classes = [IsAuthenticated]
    
    @action(detail=False, methods=['GET'], url_path='fetch-all', url_name='fetch-all')
    def fetch_all_permissions(self, request):
        """Retrieves all permissions with optimized queries."""
        companies,locations = PrivateUserData._get_user_company_and_location(request)
        if request.user.is_superuser:
            permissions = Permission.objects.filter(is_active=True).select_related(
                'feature' 
            ).prefetch_related(
                'actions', 
                'company'  
            ).order_by('feature__name', 'permission_name')
        else:
            permissions = Permission.objects.filter(is_active=True,company__in=companies).select_related(
                'feature' 
            ).prefetch_related(
                'actions', 
                'company'  
            ).order_by('feature__name', 'permission_name')
        
        serializer = PermissionSerializer(permissions, many=True)
        self.log_action('READ', changes={'count': permissions.count()})
        return Response(serializer.data, status=status.HTTP_200_OK)
    
    @action(detail=True, methods=['GET'], url_path='fetch-permission', url_name='fetch-permission')
    def fetch_permission(self, request, pk=None):
        """Retrieves a single permission by ID."""
        try:
            permission = Permission.objects.get(pk=pk)
            serializer = PermissionSerializer(permission)
            self.log_action('READ', permission)
            return Response(serializer.data, status=status.HTTP_200_OK)
        except Permission.DoesNotExist:
            return Response({'error': 'Permission not found'}, status=status.HTTP_404_NOT_FOUND)
    
    @action(detail=False, methods=['POST'], url_path='create', url_name='create')
    def create_permission(self, request):
        """Creates a new permission."""
        serializer = PermissionSerializer(data=request.data)
        if serializer.is_valid():
            try:
                with transaction.atomic():
                    instance = serializer.save()
                    # Handle many-to-many relationships
                    if 'actions' in request.data:
                        instance.actions.set(request.data['actions'])
                    if 'company' in request.data:
                        instance.company.set(request.data['company'])
                    self.log_action('CREATE', instance, serializer.data)
                return Response(PermissionSerializer(instance).data, status=status.HTTP_201_CREATED)
            except IntegrityError as e:
                return Response({'error': str(e)}, status=status.HTTP_400_BAD_REQUEST)
        return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)
    
    @action(detail=True, methods=['PUT'], url_path='update', url_name='update')
    def update_permission(self, request, pk=None):
        """Updates an existing permission."""
        try:
            permission = Permission.objects.get(pk=pk)
            serializer = PermissionSerializer(permission, data=request.data)
            if serializer.is_valid():
                with transaction.atomic():
                    changes = self.get_changes_dict(permission, serializer.validated_data)
                    instance = serializer.save()
                    # Handle many-to-many relationships
                    if 'actions' in request.data:
                        instance.actions.set(request.data['actions'])
                    if 'company' in request.data:
                        instance.company.set(request.data['company'])
                    self.log_action('UPDATE', instance, changes)
                return Response(PermissionSerializer(instance).data, status=status.HTTP_200_OK)
            return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)
        except Permission.DoesNotExist:
            return Response({'error': 'Permission not found'}, status=status.HTTP_404_NOT_FOUND)
    
    @action(detail=True, methods=['DELETE'], url_path='delete', url_name='delete')
    def delete_permission(self, request, pk=None):
        """Deletes a permission."""
        try:
            permission = Permission.objects.get(pk=pk)
            permission_data = PermissionSerializer(permission).data
            with transaction.atomic():
                self.log_action('DELETE', permission, permission_data)
                permission.delete()
            return Response({'message': 'Permission deleted successfully'}, status=status.HTTP_204_NO_CONTENT)
        except Permission.DoesNotExist:
            return Response({'error': 'Permission not found'}, status=status.HTTP_404_NOT_FOUND)
    
    @action(detail=False, methods=['GET'], url_path='by-feature/(?P<feature_id>[^/.]+)', url_name='by-feature')
    def fetch_by_feature(self, request, feature_id=None):
        """Retrieves all permissions for a specific feature."""
        try:
            feature = Feature.objects.get(id=feature_id)
            permissions = Permission.objects.filter(feature=feature, is_active=True)
            serializer = PermissionSerializer(permissions, many=True)
            self.log_action('read', changes={
                'feature_id': feature_id,
                'count': permissions.count(),
                'operation': 'fetch_by_feature'
            })
            return Response(serializer.data, status=status.HTTP_200_OK)
        except Feature.DoesNotExist:
            return Response({'error': 'Feature not found'}, status=status.HTTP_404_NOT_FOUND)
    
    @action(detail=False, methods=['GET'], url_path='by-company/(?P<company_id>[^/.]+)', url_name='by-company')
    def fetch_by_company(self, request, company_id=None):
        """Retrieves all permissions for a specific company."""
        try:
            company = Company.objects.get(id=company_id)
            permissions = Permission.objects.filter(company=company, is_active=True)
            serializer = PermissionSerializer(permissions, many=True)
            self.log_action('read', changes={
                'company_id': company_id,
                'count': permissions.count(),
                'operation': 'fetch_by_company'
            })
            return Response(serializer.data, status=status.HTTP_200_OK)
        except Company.DoesNotExist:
            return Response({'error': 'Company not found'}, status=status.HTTP_404_NOT_FOUND)


class RoleViewSet(AuditLogMixin, viewsets.ViewSet):
    """
    ViewSet for Role model providing CRUD operations.
    Manages user roles with associated permissions.
    """
    
    queryset = Role.objects.all()
    permission_classes = [IsAuthenticated]
    
    @action(detail=False, methods=['GET'], url_path='fetch-all', url_name='fetch-all')
    def fetch_all_roles(self, request):
        """Retrieves all roles."""
        roles = Role.objects.filter(is_active=True).order_by('name')
        serializer = RoleSerializer(roles, many=True)
        self.log_action('READ', changes={'count': roles.count()})
        return Response(serializer.data, status=status.HTTP_200_OK)
    
    @action(detail=True, methods=['GET'], url_path='fetch-role', url_name='fetch-role')
    def fetch_role(self, request, pk=None):
        """Retrieves a single role by ID."""
        try:
            role = Role.objects.get(pk=pk)
            serializer = RoleSerializer(role)
            self.log_action('read', role)
            return Response(serializer.data, status=status.HTTP_200_OK)
        except Role.DoesNotExist:
            return Response({'error': 'Role not found'}, status=status.HTTP_404_NOT_FOUND)
    
    @action(detail=False, methods=['POST'], url_path='create', url_name='create')
    def create_role(self, request):
        """Creates a new role."""
        serializer = RoleSerializer(data=request.data)
        if serializer.is_valid():
            try:
                with transaction.atomic():
                    instance = serializer.save()
                    self.log_action('CREATE', instance, serializer.data)
                return Response(serializer.data, status=status.HTTP_201_CREATED)
            except IntegrityError:
                return Response({'error': 'Role name must be unique'}, status=status.HTTP_400_BAD_REQUEST)
        return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)
    
    @action(detail=True, methods=['PUT'], url_path='update', url_name='update')
    def update_role(self, request, pk=None):
        """Updates an existing role."""
        try:
            role = Role.objects.get(pk=pk)
            if role.is_system_role:
                return Response({'error': 'System roles cannot be modified'}, status=status.HTTP_403_FORBIDDEN)
            
            serializer = RoleSerializer(role, data=request.data)
            if serializer.is_valid():
                with transaction.atomic():
                    changes = self.get_changes_dict(role, serializer.validated_data)
                    instance = serializer.save()
                    self.log_action('UPDATE', instance, changes)
                return Response(serializer.data, status=status.HTTP_200_OK)
            return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)
        except Role.DoesNotExist:
            return Response({'error': 'Role not found'}, status=status.HTTP_404_NOT_FOUND)
    
    @action(detail=True, methods=['DELETE'], url_path='delete', url_name='delete')
    def delete_role(self, request, pk=None):
        """Deletes a role."""
        try:
            role = Role.objects.get(pk=pk)
            if role.is_system_role:
                return Response({'error': 'System roles cannot be deleted'}, status=status.HTTP_403_FORBIDDEN)
            
            role_data = RoleSerializer(role).data
            with transaction.atomic():
                self.log_action('DELETE', role, role_data)
                role.delete()
            return Response({'message': 'Role deleted successfully'}, status=status.HTTP_204_NO_CONTENT)
        except Role.DoesNotExist:
            return Response({'error': 'Role not found'}, status=status.HTTP_404_NOT_FOUND)
    
   
    @action(detail=True, methods=['GET'], url_path='permissions', url_name='permissions')
    def get_role_permissions(self, request, pk=None):
        try:
            # Single optimized query to get role data
            role_data = Role.objects.filter(pk=pk).values(
                'id', 'name', 'description', 'is_active', 'is_system_role',
                'created_at', 'updated_at'
            ).first()
            
            if not role_data:
                return Response({'error': 'Role not found'}, status=status.HTTP_404_NOT_FOUND)
            
            # Single optimized query to get all permission data for the role
            # This replaces the double loop and eliminates N+1 queries
            permissions_query = Permission.objects.filter(
                role_permissions__role_id=pk,
                is_active=True
            ).select_related('feature').values(
                'id',
                'permission_name', 
                'description',
                'is_active',
                'created_at',
                'updated_at',
                'feature__id',
                'feature__name',
                'feature__description',
                'feature__parent_feature__id',
                'feature__parent_feature__name',
                'feature__is_active'
            ).distinct()
            
            permissions_list = list(permissions_query)
            
            if not permissions_list:
                self.log_action('read', changes={
                    'role_id': pk,
                    'permissions_count': 0,
                    'operation': 'get_permissions_optimized'
                })
                
                return Response({
                    'role': role_data,
                    'permissions': []
                }, status=status.HTTP_200_OK)
            
            permission_ids = [p['id'] for p in permissions_list]
            
            # Get actions for all permissions in two efficient queries
            # Using separate queries to avoid cartesian product performance issues
            actions_query = Permission.objects.filter(
                id__in=permission_ids
            ).values(
                'id', 'actions__id', 'actions__name'
            ).exclude(actions__isnull=True).order_by('id', 'actions__name')
            
            companies_query = Permission.objects.filter(
                id__in=permission_ids
            ).values(
                'id', 'company__id', 'company__name'
            ).exclude(company__isnull=True).order_by('id', 'company__name')
            
            # Build efficient lookup dictionaries using defaultdict for better performance
            from collections import defaultdict
            
            actions_lookup = defaultdict(list)
            for action in actions_query:
                actions_lookup[action['id']].append({
                    'id': action['actions__id'],
                    'name': action['actions__name'],
                    'display_name': dict(Action.CHOICE_LIST).get(action['actions__name'], action['actions__name'])
                })
            
            companies_lookup = defaultdict(list)
            for company in companies_query:
                companies_lookup[company['id']].append({
                    'id': company['company__id'],
                    'name': company['company__name']
                })
            
            # Assemble final response data efficiently
            permissions_response = []
            for perm in permissions_list:
                perm_id = perm['id']
                
                # Build parent feature data if exists
                parent_feature = None
                if perm['feature__parent_feature__id']:
                    parent_feature = {
                        'id': perm['feature__parent_feature__id'],
                        'name': perm['feature__parent_feature__name']
                    }
                
                permissions_response.append({
                    'id': perm_id,
                    'permission_name': perm['permission_name'],
                    'description': perm['description'],
                    'is_active': perm['is_active'],
                    'created_at': perm['created_at'],
                    'updated_at': perm['updated_at'],
                    'feature': {
                        'id': perm['feature__id'],
                        'name': perm['feature__name'],
                        'description': perm['feature__description'],
                        'is_active': perm['feature__is_active'],
                        'parent_feature': parent_feature
                    },
                    'actions': actions_lookup[perm_id],
                    'company': companies_lookup[perm_id]
                })
            
            # Log the operation
            self.log_action('read', changes={
                'role_id': pk,
                'role_name': role_data['name'],
                'permissions_count': len(permissions_response),
                'operation': 'get_permissions_highly_optimized'
            })
            
            return Response({
                'role': role_data,
                'permissions': permissions_response,
                'total_permissions': len(permissions_response)
            }, status=status.HTTP_200_OK)
            
        except Exception as e:
            # Log error for debugging
            import logging
            logger = logging.getLogger(__name__)
            logger.error(f"Failed to get role permissions for role {pk}: {str(e)}", exc_info=True)
            
            return Response({
                'error': 'Role not found or internal error occurred'
            }, status=status.HTTP_404_NOT_FOUND)


class RolePermissionViewSet(AuditLogMixin, HierarchicalPermissionMixin, viewsets.ViewSet):
    """
    ViewSet for RolePermission model providing CRUD operations.
    Links roles with their permissions.
    """
    
    queryset = RolePermission.objects.all()
    permission_classes = [IsAuthenticated]
    
    @action(detail=False, methods=['GET'], url_path='fetch-all', url_name='fetch-all')
    def fetch_all_role_permissions(self, request):
        """Retrieves all role permissions."""
        role_permissions = RolePermission.objects.all().order_by('role__name')
        serializer = RolePermissionSerializer(role_permissions, many=True)
        self.log_action('read', changes={'count': role_permissions.count()})
        return Response(serializer.data, status=status.HTTP_200_OK)
    
    @action(detail=False, methods=['POST'], url_path='assign', url_name='assign')
    def assign_permissions_to_role(self, request):

        # Input validation
        role_id = request.data.get('role_id')
        permission_ids = request.data.get('permission_ids', [])
        
        # Validate required fields
        if not role_id:
            return Response({
                'error': 'role_id is required'
            }, status=status.HTTP_400_BAD_REQUEST)
        
        if not permission_ids or not isinstance(permission_ids, list):
            return Response({
                'error': 'permission_ids must be a non-empty list'
            }, status=status.HTTP_400_BAD_REQUEST)
        
        try:
            # Get role with validation
            try:
                role = Role.objects.get(pk=role_id, is_active=True)
            except Role.DoesNotExist:
                return Response({
                    'error': 'Role not found',
                    'details': f'No active role found with ID: {role_id}'
                }, status=status.HTTP_404_NOT_FOUND)
            
            # Check if role is system role (cannot be modified)
            if getattr(role, 'is_system_role', False):
                return Response({
                    'error': 'Cannot modify system role',
                    'details': f'Role "{role.name}" is a system role and cannot be modified'
                }, status=status.HTTP_403_FORBIDDEN)
            
            # Get permissions with validation and optimization
            permissions = Permission.objects.filter(
                pk__in=permission_ids,
                is_active=True
            ).select_related('feature').prefetch_related('actions', 'company')
            
            if len(permissions) != len(permission_ids):
                found_ids = [p.id for p in permissions]
                missing_ids = [pid for pid in permission_ids if pid not in found_ids]
                return Response({
                    'error': 'Invalid permissions',
                    'details': f'Invalid or inactive permission IDs: {missing_ids}'
                }, status=status.HTTP_400_BAD_REQUEST)
        
            
            with transaction.atomic():
                # Create or get role 
                try:
                    role_permission = RolePermission.objects.get(role=role)
                except:
                    role_permission = RolePermission.objects.create(
                        role=role,
                        granted_by=request.user
                    )
                
                # Add main permissions using bulk operation
                role_permission.permission.add(*permissions)
                
                # Handle hierarchical permissions efficiently
                auto_assigned_permissions = []
                
                # Group permissions by feature to minimize database queries
                feature_companies = {}
                for permission in permissions:
                    feature = permission.feature
                    companies = list(permission.company.all())
                    
                    if feature.id not in feature_companies:
                        feature_companies[feature.id] = {
                            'feature': feature,
                            'companies': set()
                        }
                    feature_companies[feature.id]['companies'].update(c.id for c in companies)
                
                # Process hierarchical permissions efficiently
                for feature_data in feature_companies.values():
                    feature = feature_data['feature']
                    company_ids = list(feature_data['companies'])
                    
                    if feature.parent_feature:
                        # Check if role already has parent view permission
                        has_parent_permission = role_permission.permission.filter(
                            feature=feature.parent_feature,
                            actions__name='view',
                            company__id__in=company_ids
                        ).exists()
                        
                        if not has_parent_permission:
                            try:
                                # Create auto parent permissions efficiently
                                parent_perms = self.assign_parent_permissions_to_role(
                                    role, feature, Company.objects.filter(id__in=company_ids), 
                                    request.user
                                )
                                auto_assigned_permissions.extend(parent_perms)
                            except Exception as e:
                                # Log but don't fail the main operation
                                import logging
                                logger = logging.getLogger(__name__)
                                logger.warning(f"Failed to create auto parent permission for role: {str(e)}")
                
                # Log the operation
                self.log_action('CREATE', role_permission, {
                    'role_id': role_id,
                    'role_name': role.name,
                    'permission_ids': permission_ids,
                    'permissions_count': len(permissions),
                    'auto_assigned_permissions': len(auto_assigned_permissions),
                    'operation': 'assign_permissions_to_role'
                })
            
            return Response({
                'success': True,
                'message': 'Permissions assigned to role successfully',
                'data': {
                    'role_permission_id': role_permission.id,
                    'role': {
                        'id': role.id,
                        'name': role.name
                    },
                    'permissions_assigned': len(permissions),
                    'permission_details': [
                        {
                            'id': p.id,
                            'name': p.permission_name or f"{p.feature.name}",
                            'feature': p.feature.name,
                            'actions': [a.get_name_display() for a in p.actions.all()],
                            'companies': [c.name for c in p.company.all()]
                        } for p in permissions
                    ],
                    'auto_assigned_parent_permissions': len(auto_assigned_permissions),
                }
            }, status=status.HTTP_200_OK)
            
        except Exception as e:
            import logging
            logger = logging.getLogger(__name__)
            logger.error(f"Role permission assignment failed for role {role_id}: {str(e)}", exc_info=True)
            
            return Response({
                'error': 'Internal server error',
                'message': 'Role permission assignment failed. Please try again.'
            }, status=status.HTTP_500_INTERNAL_SERVER_ERROR)
    
    @action(detail=False, methods=['POST'], url_path='remove', url_name='remove')
    def remove_permissions_from_role(self, request):
        """Optimized version: Removes permissions from a role with efficient child feature handling."""
        # Input validation
        role_id = request.data.get('role_id')
        permission_ids = request.data.get('permission_ids', [])
        
        if not role_id:
            return Response({
                'error': 'role_id is required'
            }, status=status.HTTP_400_BAD_REQUEST)
        
        if not permission_ids or not isinstance(permission_ids, list):
            return Response({
                'error': 'permission_ids must be a non-empty list'
            }, status=status.HTTP_400_BAD_REQUEST)
        
        try:
            # Get role with validation
            try:
                role = Role.objects.get(pk=role_id, is_active=True)
            except Role.DoesNotExist:
                return Response({
                    'error': 'Role not found',
                    'details': f'No active role found with ID: {role_id}'
                }, status=status.HTTP_404_NOT_FOUND)
            
            # Check if role is system role (cannot be modified)
            if getattr(role, 'is_system_role', False):
                return Response({
                    'error': 'Cannot modify system role',
                    'details': f'Role "{role.name}" is a system role and cannot be modified'
                }, status=status.HTTP_403_FORBIDDEN)
            
            # Get role permission with validation
            try:
                role_permission = RolePermission.objects.get(role=role)
            except RolePermission.DoesNotExist:
                return Response({
                    'error': 'Role permission not found',
                    'details': f'No permissions assigned to role: {role.name}'
                }, status=status.HTTP_404_NOT_FOUND)
            
            # Validate permissions to remove
            permissions_to_remove = Permission.objects.filter(
                pk__in=permission_ids
            ).select_related('feature').prefetch_related('actions')
            
            if len(permissions_to_remove) != len(permission_ids):
                found_ids = [p.id for p in permissions_to_remove]
                missing_ids = [pid for pid in permission_ids if pid not in found_ids]
                return Response({
                    'error': 'Invalid permissions',
                    'details': f'Permission IDs not found: {missing_ids}'
                }, status=status.HTTP_400_BAD_REQUEST)
            
            # Check if role actually has these permissions
            existing_permission_ids = set(role_permission.permission.values_list('id', flat=True))
            requested_permission_ids = set(permission_ids)
            not_assigned = requested_permission_ids - existing_permission_ids
            
            if not_assigned:
                return Response({
                    'error': 'Permissions not assigned to role',
                    'details': f'Permission IDs not assigned to role: {list(not_assigned)}'
                }, status=status.HTTP_400_BAD_REQUEST)
            
            with transaction.atomic():
                # Collect all permissions to remove (original + children) efficiently
                all_permissions_to_remove = set(permissions_to_remove)
                child_permissions_removed = []
                
                # Get all parent feature IDs for efficient child feature lookup
                parent_feature_ids = [p.feature.id for p in permissions_to_remove]
                
                # Build child features map efficiently using iterative approach
                child_features_map = {}
                features_to_process = list(Feature.objects.filter(id__in=parent_feature_ids))
                processed_feature_ids = set()
                
                while features_to_process:
                    current_features = []
                    # Process in batches to avoid memory issues
                    for _ in range(min(100, len(features_to_process))):
                        if features_to_process:
                            feature = features_to_process.pop(0)
                            if feature.id not in processed_feature_ids:
                                current_features.append(feature)
                                processed_feature_ids.add(feature.id)
                    
                    if not current_features:
                        break
                    
                    # Get direct children for current batch
                    children = Feature.objects.filter(
                        parent_feature__in=current_features
                    ).select_related('parent_feature')
                    
                    for child in children:
                        parent_id = child.parent_feature.id
                        if parent_id not in child_features_map:
                            child_features_map[parent_id] = []
                        child_features_map[parent_id].append(child)
                        features_to_process.append(child)  # Add for next iteration
                
                # Find child permissions to remove efficiently
                for permission in permissions_to_remove:
                    parent_feature_id = permission.feature.id
                    child_features = child_features_map.get(parent_feature_id, [])
                    
                    if child_features:
                        child_feature_ids = [cf.id for cf in child_features]
                        
                        # Get child permissions assigned to this role in single query
                        child_permissions = role_permission.permission.filter(
                            feature_id__in=child_feature_ids
                        ).select_related('feature').prefetch_related('actions')
                        
                        for child_perm in child_permissions:
                            if child_perm not in all_permissions_to_remove:
                                all_permissions_to_remove.add(child_perm)
                                child_permissions_removed.append({
                                    'permission_id': child_perm.id,
                                    'permission_name': child_perm.permission_name or f"{child_perm.feature.name}",
                                    'feature_name': child_perm.feature.name,
                                    'parent_feature': permission.feature.name,
                                    'actions': [action.get_name_display() for action in child_perm.actions.all()]
                                })
                
                # Remove all permissions (original + children) using bulk operation
                all_permissions_list = list(all_permissions_to_remove)
                role_permission.permission.remove(*all_permissions_list)
                
                # Check if role permission should be deleted (no permissions left)
                remaining_permissions_count = role_permission.permission.count()
                role_permission_deleted = False
                
                if remaining_permissions_count == 0:
                    role_permission_id = role_permission.id
                    role_permission.delete()
                    role_permission_deleted = True
                
                # Log the operation
                log_data = {
                    'role_id': role_id,
                    'role_name': role.name,
                    'permission_ids': permission_ids,
                    'total_permissions_removed': len(all_permissions_list),
                    'child_permissions_removed': len(child_permissions_removed),
                    'role_permission_deleted': role_permission_deleted,
                    'remaining_permissions': remaining_permissions_count,
                    'operation': 'remove_permissions_from_role_optimized'
                }
                
                if not role_permission_deleted:
                    self.log_action('UPDATE', role_permission, log_data)
                else:
                    # Log deletion separately since role_permission is deleted
                    self.log_action('DELETE', None, {
                        **log_data,
                        'role_permission_id': role_permission_id
                    })
            
            return Response({
                'success': True,
                'message': 'Permissions removed from role successfully',
                'data': {
                    'role': {
                        'id': role.id,
                        'name': role.name
                    },
                    'total_permissions_removed': len(all_permissions_list),
                    'original_permissions_removed': len(permissions_to_remove),
                    'child_permissions_removed': len(child_permissions_removed),
                    'role_permission_deleted': role_permission_deleted,
                    'remaining_permissions': remaining_permissions_count
                },
                'child_permissions_detail': child_permissions_removed
            }, status=status.HTTP_200_OK)
            
        except Exception as e:
            import logging
            logger = logging.getLogger(__name__)
            logger.error(f"Role permission removal failed for role {role_id}: {str(e)}", exc_info=True)
            
            return Response({
                'error': 'Internal server error',
                'message': 'Role permission removal failed. Please try again.'
            }, status=status.HTTP_500_INTERNAL_SERVER_ERROR)


class UserRoleViewSet(AuditLogMixin, HierarchicalPermissionMixin, viewsets.ViewSet):
    """
    ViewSet for UserRole model providing CRUD operations.
    Assigns roles to users.
    """
    
    queryset = UserRole.objects.all()
    permission_classes = [IsAuthenticated]
    
    @action(detail=False, methods=['GET'], url_path='fetch-all', url_name='fetch-all')
    def fetch_all_user_roles(self, request):
        """Retrieves all user roles."""
        user_roles = UserRole.objects.filter().order_by('user__username')
        serializer = UserRoleSerializer(user_roles, many=True)
        self.log_action('read', changes={'count': user_roles.count()})
        return Response(serializer.data, status=status.HTTP_200_OK)
    
    # @action(detail=False, methods=['POST'], url_path='assign', url_name='assign')
    # def assign_roles_to_user(self, request):
    #     """Assigns roles to a user with hierarchical permission logic."""
    #     user_id = request.data.get('user_id')
    #     role_ids = request.data.get('role_ids', [])
    #     effective_from = request.data.get('effective_from')
    #     effective_to = request.data.get('effective_to')
        
    #     if not user_id or not role_ids:
    #         return Response({
    #             'error': 'user_id and role_ids are required'
    #         }, status=status.HTTP_400_BAD_REQUEST)
        
    #     try:
    #         from authentication.models import HRMUser
    #         user = HRMUser.objects.get(employee_profile__employee_id=user_id)
    #         roles = Role.objects.filter(pk__in=role_ids)
            
    #         with transaction.atomic():
    #             # Create user role assignment
    #             user_role,created = UserRole.objects.get_or_create(
    #                 user=user
    #             )
    #             user_role.assigned_by = request.user
    #             user_role.effective_from = effective_from or timezone.now()
    #             user_role.effective_to = effective_to
                
    #             # Add roles
    #             user_role.role.clear()
    #             user_role.role.add(*roles)
    #             user_role.save()
                
    #             # Handle hierarchical permissions from roles
    #             auto_assigned_permissions = []
    #             for role in roles:
    #                 # Get all permissions for this role
    #                 role_permissions = RolePermission.objects.filter(role=role)
    #                 for rp in role_permissions:
    #                     for permission in rp.permission.all():
    #                         # Get companies from the permission
    #                         companies = list(permission.company.all())
    #                         if companies:
    #                             # Assign parent view permissions directly to user
    #                             parent_perms = self.assign_parent_permissions_to_user(
    #                                 user, permission.feature, companies, 
    #                                 request.user, effective_from, effective_to
    #                             )
    #                             auto_assigned_permissions.extend(parent_perms)
                
    #             self.log_action('CREATE', user_role, {
    #                 'user_id': user_id,
    #                 'role_ids': role_ids,
    #                 'auto_assigned_permissions': len(auto_assigned_permissions),
    #                 'operation': 'assign_roles_with_hierarchy'
    #             })
            
    #         return Response({
    #             'message': 'Roles assigned successfully',
    #             'user_role': UserRoleSerializer(user_role).data,
    #             'auto_assigned_parent_permissions': len(auto_assigned_permissions)
    #         }, status=status.HTTP_201_CREATED)
            
    #     except HRMUser.DoesNotExist:
    #         return Response({'error': 'User not found'}, status=status.HTTP_404_NOT_FOUND)
    #     except Exception as e:
    #         return Response({'error': str(e)}, status=status.HTTP_400_BAD_REQUEST)
    
    @action(detail=False, methods=['GET'], url_path='by-user/(?P<user_id>[^/.]+)', url_name='by-user')
    def fetch_user_roles(self, request, user_id=None):
        """Retrieves all roles for a specific user."""
        current_time = timezone.now()
        user_roles = UserRole.objects.filter(
            user_id=user_id,
            is_active=True,
            effective_from__lte=current_time
        ).filter(
            Q(effective_to__isnull=True) | Q(effective_to__gte=current_time)
        )
        
        serializer = UserRoleSerializer(user_roles, many=True)
        self.log_action('read', changes={
            'user_id': user_id,
            'count': user_roles.count(),
            'operation': 'fetch_user_roles'
        })
        return Response(serializer.data, status=status.HTTP_200_OK)
    
    @action(detail=True, methods=['POST'], url_path='activate', url_name='activate')
    def activate_user_role(self, request, pk=None):
        """Activates a user role assignment."""
        try:
            user_role = UserRole.objects.get(pk=pk)
            
            with transaction.atomic():
                user_role.is_active = True
                user_role.effective_from = timezone.now().isoformat()
                user_role.effective_to = None
                user_role.save()
                
                self.log_action('UPDATE', user_role, {
                    'operation': 'activate',
                    'activated_at': timezone.now().isoformat()
                })
            
            return Response({
                'message': 'User role deactivated successfully'
            }, status=status.HTTP_200_OK)
            
        except UserRole.DoesNotExist:
            return Response({'error': 'User role not found'}, status=status.HTTP_404_NOT_FOUND)
    
    @action(detail=True, methods=['POST'], url_path='deactivate', url_name='deactivate')
    def deactivate_user_role(self, request, pk=None):
        """Deactivates a user role assignment."""
        try:
            user_role = UserRole.objects.get(pk=pk)
            
            with transaction.atomic():
                user_role.is_active = False
                user_role.effective_to = timezone.now().isoformat()
                user_role.save()
                
                self.log_action('UPDATE',user_role,{
                    'operation': 'deactivate',
                    'deactivated_at': timezone.now().isoformat()
                })
            
            return Response({
                'message': 'User role deactivated successfully'
            }, status=status.HTTP_200_OK)
            
        except UserRole.DoesNotExist:
            return Response({'error': 'User role not found'}, status=status.HTTP_404_NOT_FOUND)
        
    # @action(detail=True, methods=['POST'], url_path='delete-user-role', url_name='delete-user-role')
    # def delete_user_role(self, request, pk=None):
    #     """Delete a user role assignment."""
    #     try:
    #         user_role = UserRole.objects.get(pk=pk)
            
    #         with transaction.atomic():
    #             self.log_action('DELETE',user_role,{
    #                 'operation': 'delete',
    #                 'deleted_at': timezone.now().isoformat()
    #             })
    #             user_role.delete()
            
    #         return Response({
    #             'message': 'User role deleted successfully'
    #         }, status=status.HTTP_204_NO_CONTENT)
            
    #     except UserRole.DoesNotExist:
    #         return Response({'error': 'User role not found'}, status=status.HTTP_404_NOT_FOUND)
        
    @action(detail=False, methods=['POST'], url_path='add-roles', url_name='add-roles')
    def add_roles_to_user(self, request):
        """Add roles to a user without removing existing ones."""
        user_id = request.data.get('user_id')
        role_ids = request.data.get('role_ids', [])
        
        if not user_id or not role_ids:
            return Response({
                'error': 'user_id and role_ids are required'
            }, status=status.HTTP_400_BAD_REQUEST)
        
        try:
            from authentication.models import HRMUser
            user = HRMUser.objects.get(employee_profile__employee_id=user_id)
            roles = Role.objects.filter(pk__in=role_ids)
            
            with transaction.atomic():
                user_role, created = UserRole.objects.get_or_create(
                    user=user,
                    defaults={'assigned_by': request.user, 'effective_from': timezone.now()}
                )
                
                # Add new roles to existing ones
                user_role.role.add(*roles)
                
                self.log_action('UPDATE', user_role, {
                    'user_id': user_id,
                    'added_role_ids': role_ids,
                    'operation': 'add_roles_to_user'
                })
            
            return Response({
                'message': 'Roles added successfully',
                'user_role': UserRoleSerializer(user_role).data
            }, status=status.HTTP_200_OK)
            
        except HRMUser.DoesNotExist:
            return Response({'error': 'User not found'}, status=status.HTTP_404_NOT_FOUND)

    @action(detail=False, methods=['POST'], url_path='remove-roles', url_name='remove-roles')
    def remove_roles_from_user(self, request):
        """Remove specific roles from a user."""
        user_id = request.data.get('user_id')
        role_ids = request.data.get('role_ids', [])
        
        if not user_id or not role_ids:
            return Response({
                'error': 'user_id and role_ids are required'
            }, status=status.HTTP_400_BAD_REQUEST)
        
        try:
            from authentication.models import HRMUser
            user = HRMUser.objects.get(employee_profile__employee_id=user_id)
            roles = Role.objects.filter(pk__in=role_ids)
            
            with transaction.atomic():
                try:
                    user_role = UserRole.objects.get(user=user, is_active=True)
                    user_role.role.remove(*roles)
                    
                    # If no roles left, deactivate user_role
                    if not user_role.role.exists():
                        user_role.is_active = False
                        user_role.effective_to = timezone.now()
                        user_role.save()
                    
                    self.log_action('UPDATE', user_role, {
                        'user_id': user_id,
                        'removed_role_ids': role_ids,
                        'operation': 'remove_roles_from_user'
                    })
                    
                except UserRole.DoesNotExist:
                    return Response({'error': 'User has no role assignments'}, status=status.HTTP_404_NOT_FOUND)
            
            return Response({
                'message': 'Roles removed successfully'
            }, status=status.HTTP_200_OK)
            
        except HRMUser.DoesNotExist:
            return Response({'error': 'User not found'}, status=status.HTTP_404_NOT_FOUND)


class UserPermissionViewSet(AuditLogMixin, HierarchicalPermissionMixin, viewsets.ViewSet):
    """
    ViewSet for UserPermission model providing CRUD operations.
    Direct permission assignments to users (overrides role permissions).
    """
    
    queryset = UserPermission.objects.all()
    permission_classes = [permissions.AllowAny]
    
    @action(detail=False, methods=['GET'], url_path='fetch-all', url_name='fetch-all')
    def fetch_all_user_permissions(self, request):
        """Retrieves all user permissions."""
        user_permissions = UserPermission.objects.filter(is_active=True).order_by('user__username')
        serializer = UserPermissionSerializer(user_permissions, many=True)
        self.log_action('read', changes={'count': user_permissions.count()})
        return Response(serializer.data, status=status.HTTP_200_OK)
    
    @action(detail=False, methods=['POST'], url_path='assign', url_name='assign')
    def assign_direct_permission(self, request):
        """Optimized version: Assigns direct permission to a user with hierarchical logic."""
        # Input validation
        user_id = request.data.get('user_id')
        permission_ids = request.data.get('permission_ids', [])
        permission_type = request.data.get('permission_type', 'GRANT')
        reason = request.data.get('reason', '').strip()
        effective_from = request.data.get('effective_from')
        effective_to = request.data.get('effective_to')
        
        # Validate required fields
        if not user_id or not permission_ids:
            return Response({
                'error': 'user_id and permission_ids are required'
            }, status=status.HTTP_400_BAD_REQUEST)
        
        if not isinstance(permission_ids, list) or len(permission_ids) == 0:
            return Response({
                'error': 'permission_ids must be a non-empty list'
            }, status=status.HTTP_400_BAD_REQUEST)
        
        if permission_type not in ['GRANT', 'DENY']:
            return Response({
                'error': 'permission_type must be either GRANT or DENY'
            }, status=status.HTTP_400_BAD_REQUEST)
        
        try:
            from authentication.models import HRMUser
            
            # Get user with optimized query
            try:
                user = HRMUser.objects.select_related('employee_profile').get(
                    employee_profile__employee_id=user_id
                )
            except HRMUser.DoesNotExist:
                return Response({
                    'error': 'User not found',
                    'details': f'No user found with employee ID: {user_id}'
                }, status=status.HTTP_404_NOT_FOUND)
            
            # Get permissions with optimized query and validation
            permissions = Permission.objects.filter(
                pk__in=permission_ids,
                is_active=True
            ).select_related('feature').prefetch_related('actions', 'company')
            
            if len(permissions) != len(permission_ids):
                found_ids = [p.id for p in permissions]
                missing_ids = [pid for pid in permission_ids if pid not in found_ids]
                return Response({
                    'error': 'Invalid permissions',
                    'details': f'Invalid or inactive permission IDs: {missing_ids}'
                }, status=status.HTTP_400_BAD_REQUEST)
            
            # Handle date validation
            current_time = timezone.now()
            
            if effective_from:
                try:
                    if isinstance(effective_from, str):
                        effective_from = datetime.fromisoformat(effective_from.replace('Z', '+00:00'))
                except (ValueError, TypeError):
                    return Response({
                        'error': 'Invalid effective_from date format'
                    }, status=status.HTTP_400_BAD_REQUEST)
            else:
                effective_from = current_time

            
            with transaction.atomic():
                try:
                    user_permission = UserPermission.objects.get(
                        user=user,
                        is_active=True,
                        permission_type=permission_type
                    )
                except:
                    user_permission = UserPermission.objects.create(
                        user=user,
                        permission_type=permission_type,
                        is_active=True,
                        assigned_by=request.user,
                        effective_from=effective_from,
                        effective_to=effective_to,
                        reason=reason
                    )
                
                # Add permissions using bulk operation
                user_permission.permission.add(*permissions)
                
                # Handle hierarchical permissions efficiently (only for GRANT type)
                auto_assigned_permissions = []
                if permission_type == 'GRANT':
                    # Group permissions by feature and collect companies
                    feature_companies = {}
                    for permission in permissions:
                        feature = permission.feature
                        companies = list(permission.company.all())
                        
                        if feature.id not in feature_companies:
                            feature_companies[feature.id] = {
                                'feature': feature,
                                'companies': set()
                            }
                        feature_companies[feature.id]['companies'].update(c.id for c in companies)
                    
                    # Process hierarchical permissions efficiently
                    for feature_data in feature_companies.values():
                        feature = feature_data['feature']
                        company_ids = list(feature_data['companies'])
                        
                        if feature.parent_feature:
                            # Check if user already has parent view permission
                            has_parent_permission = UserPermission.objects.filter(
                                user=user,
                                is_active=True,
                                permission_type='GRANT',
                                permission__feature=feature.parent_feature,
                                permission__actions__name='view',
                                permission__company__id__in=company_ids
                            ).exists()
                            
                            if not has_parent_permission:
                                try:
                                    # Create auto parent permissions efficiently
                                    parent_perms = self.assign_parent_permissions_to_user(
                                        user, feature, Company.objects.filter(id__in=company_ids),
                                        request.user, effective_from, effective_to
                                    )
                                    auto_assigned_permissions.extend(parent_perms)
                                except Exception as e:
                                    # Log but don't fail the main operation
                                    import logging
                                    logger = logging.getLogger(__name__)
                                    logger.warning(f"Failed to create auto parent permission: {str(e)}")
                
                # Log the operation
                self.log_action('CREATE', user_permission, {
                    'user_id': user_id,
                    'permission_ids': permission_ids,
                    'permission_type': permission_type,
                    'auto_assigned_permissions': len(auto_assigned_permissions),
                    'operation': 'assign_direct_permission_optimized'
                })
            
            return Response({
                'success': True,
                'message': 'Direct permission assigned successfully',
                'data': {
                    'user_permission_id': user_permission.id,
                    'permissions_assigned': len(permissions),
                    'auto_assigned_parent_permissions': len(auto_assigned_permissions),
                }
            }, status=status.HTTP_201_CREATED)
            
        except Exception as e:
            import logging
            logger = logging.getLogger(__name__)
            logger.error(f"Permission assignment failed for user {user_id}: {str(e)}", exc_info=True)
            
            return Response({
                'error': 'Internal server error',
                'message': 'Permission assignment failed. Please try again.'
            }, status=status.HTTP_500_INTERNAL_SERVER_ERROR)
        
    @action(detail=False, methods=['POST'], url_path='remove', url_name='remove')
    def remove_permissions_from_user(self, request):
        """Optimized version: Removes permissions from a user with efficient child feature handling."""
        # Input validation
        user_id = request.data.get('user_id')
        permission_ids = request.data.get('permission_ids', [])
        
        if not user_id or not permission_ids:
            return Response({
                'error': 'user_id and permission_ids are required'
            }, status=status.HTTP_400_BAD_REQUEST)
        
        if not isinstance(permission_ids, list) or len(permission_ids) == 0:
            return Response({
                'error': 'permission_ids must be a non-empty list'
            }, status=status.HTTP_400_BAD_REQUEST)
        
        try:
            from authentication.models import HRMUser
            
            # Get user with optimized query
            try:
                user = HRMUser.objects.select_related('employee_profile').get(
                    employee_profile__employee_id=user_id
                )
            except HRMUser.DoesNotExist:
                return Response({
                    'error': 'User not found',
                    'details': f'No user found with employee ID: {user_id}'
                }, status=status.HTTP_404_NOT_FOUND)
            
            # Get active user permissions efficiently
            user_permissions = UserPermission.objects.filter(
                user=user,
                is_active=True
            ).prefetch_related('permission__feature')
            
            if not user_permissions.exists():
                return Response({
                    'error': 'No active permissions found for user'
                }, status=status.HTTP_404_NOT_FOUND)
            
            # Get permissions to remove with validation
            permissions_to_remove = Permission.objects.filter(
                pk__in=permission_ids
            ).select_related('feature')
            
            if len(permissions_to_remove) != len(permission_ids):
                found_ids = [p.id for p in permissions_to_remove]
                missing_ids = [pid for pid in permission_ids if pid not in found_ids]
                return Response({
                    'error': 'Invalid permissions',
                    'details': f'Permission IDs not found: {missing_ids}'
                }, status=status.HTTP_400_BAD_REQUEST)
            
            with transaction.atomic():
                # Collect all permissions to remove (original + children) efficiently
                all_permissions_to_remove = set(permissions_to_remove)
                child_permissions_removed = []
                
                # Get all child feature IDs for parent features in one query
                parent_feature_ids = [p.feature.id for p in permissions_to_remove]
                
                # Use recursive CTE or iterative approach to get all child features efficiently
                child_features_map = {}
                features_to_process = list(Feature.objects.filter(id__in=parent_feature_ids))
                
                while features_to_process:
                    current_features = features_to_process[:100]  # Process in batches
                    features_to_process = features_to_process[100:]
                    
                    # Get direct children for current batch
                    children = Feature.objects.filter(
                        parent_feature__in=current_features
                    ).select_related('parent_feature')
                    
                    for child in children:
                        parent_id = child.parent_feature.id
                        if parent_id not in child_features_map:
                            child_features_map[parent_id] = []
                        child_features_map[parent_id].append(child)
                        features_to_process.append(child)  # Add for next iteration
                
                # Find child permissions to remove efficiently
                for permission in permissions_to_remove:
                    parent_feature_id = permission.feature.id
                    child_features = child_features_map.get(parent_feature_id, [])
                    
                    if child_features:
                        child_feature_ids = [cf.id for cf in child_features]
                        
                        # Get child permissions in single query
                        child_permissions = Permission.objects.filter(
                            feature_id__in=child_feature_ids
                        ).filter(
                            # Check if any user permission contains these
                            id__in=user_permissions.values_list('permission__id', flat=True)
                        ).select_related('feature').prefetch_related('actions')
                        
                        for child_perm in child_permissions:
                            if child_perm not in all_permissions_to_remove:
                                all_permissions_to_remove.add(child_perm)
                                child_permissions_removed.append({
                                    'permission_id': child_perm.id,
                                    'permission_name': child_perm.permission_name or f"{child_perm.feature.name}",
                                    'feature_name': child_perm.feature.name,
                                    'parent_feature': permission.feature.name,
                                    'actions': [action.get_name_display() for action in child_perm.actions.all()]
                                })
                
                # Remove permissions efficiently using bulk operations
                all_permission_ids = [p.id for p in all_permissions_to_remove]
                
                # Update user permissions to remove the specified permissions
                removed_count = 0
                for user_permission in user_permissions:
                    # Get permissions to remove from this user_permission record
                    permissions_in_record = user_permission.permission.filter(
                        id__in=all_permission_ids
                    )
                    
                    if permissions_in_record.exists():
                        # Remove permissions in bulk
                        user_permission.permission.remove(*permissions_in_record)
                        removed_count += permissions_in_record.count()
                        
                        # If no permissions left, deactivate the user_permission record
                        if not user_permission.permission.exists():
                            user_permission.is_active = False
                            user_permission.effective_to = timezone.now()
                            user_permission.save()
                
                # Log the operation
                self.log_action('UPDATE', user_permissions.first(), {
                    'user_id': user_id,
                    'permission_ids': permission_ids,
                    'total_permissions_removed': len(all_permissions_to_remove),
                    'child_permissions_removed': len(child_permissions_removed),
                    'removed_count': removed_count,
                    'operation': 'remove_permissions_optimized'
                })
            
            return Response({
                'success': True,
                'message': 'Permissions removed successfully',
                'data': {
                    'total_permissions_removed': len(all_permissions_to_remove),
                    'original_permissions_removed': len(permissions_to_remove),
                    'child_permissions_removed': len(child_permissions_removed),
                    'actual_removed_count': removed_count
                },
                'child_permissions_detail': child_permissions_removed
            }, status=status.HTTP_200_OK)
            
        except Exception as e:
            import logging
            logger = logging.getLogger(__name__)
            logger.error(f"Permission removal failed for user {user_id}: {str(e)}", exc_info=True)
            
            return Response({
                'error': 'Internal server error',
                'message': 'Permission removal failed. Please try again.'
            }, status=status.HTTP_500_INTERNAL_SERVER_ERROR)
    
    @action(detail=False, methods=['GET'], url_path='by-user/(?P<user_id>[^/.]+)', url_name='by-user')
    def fetch_user_permissions(self, request, user_id=None):
        """Retrieves all direct permissions for a specific user."""
        current_time = timezone.now()
        user_permissions = UserPermission.objects.filter(
            user_id=user_id,
            is_active=True,
            effective_from__lte=current_time
        ).filter(
            Q(effective_to__isnull=True) | Q(effective_to__gte=current_time)
        )
        
        serializer = UserPermissionSerializer(user_permissions, many=True)
        self.log_action('read', changes={
            'user_id': user_id,
            'count': user_permissions.count(),
            'operation': 'fetch_user_permissions'
        })
        return Response(serializer.data, status=status.HTTP_200_OK)


class PermissionCheckViewSet(AuditLogMixin,HierarchicalPermissionMixin, viewsets.ViewSet):
    """
    ViewSet for checking user permissions.
    Provides comprehensive permission checking functionality with hierarchical support.
    """
    
    permission_classes = [IsAuthenticated]
    
    @action(detail=False, methods=['POST'], url_path='check-permission', url_name='check-permission')
    def check_user_permission(self, request):
        """
        Checks if a user has a specific permission with hierarchical support.
        Expected payload: {
            "user_id": "employee_id",
            "feature_name": "feature_name",
            "action_name": "action_name",
            "company_id": "uuid" (optional)
        }
        """
        user_id = request.data.get('user_id')
        feature_name = request.data.get('feature_name')
        action_name = request.data.get('action_name')
        company_id = request.data.get('company_id')
        
        if not all([user_id, feature_name, action_name]):
            return Response({
                'error': 'user_id, feature_name, and action_name are required'
            }, status=status.HTTP_400_BAD_REQUEST)
        
        try:
            from authentication.models import HRMUser
            try:
                user = HRMUser.objects.get(employee_profile_employee_id=user_id)
            except:
                user = HRMUser.objects.get(username = user_id)

            if user.is_superuser:

                self.log_action('read', changes={
                'user_id': user_id,
                'feature_name': feature_name,
                'action_name': action_name,
                'company_id': company_id,
                'has_permission': True,
                'operation': 'check_permission_hierarchical'
                })
                
                return Response({
                    'user': user.username,
                    'feature': feature_name,
                    'action': action_name,
                    'company_id': company_id,
                    'has_permission': True,
                    'details': {'source': 'superuser', 'reason': 'User is a superuser'}
                }, status=status.HTTP_200_OK)

            
            has_permission, details = self._check_user_permission_with_hierarchy(
                user, feature_name, action_name, company_id
            )
            
            self.log_action('read', changes={
                'user_id': user_id,
                'feature_name': feature_name,
                'action_name': action_name,
                'company_id': company_id,
                'has_permission': has_permission,
                'operation': 'check_permission_hierarchical'
            })
            
            return Response({
                'user': user.username,
                'feature': feature_name,
                'action': action_name,
                'company_id': company_id,
                'has_permission': has_permission,
                'details': details
            }, status=status.HTTP_200_OK)
            
        except HRMUser.DoesNotExist:
            return Response({'error': 'User not found'}, status=status.HTTP_404_NOT_FOUND)
        except Exception as e:
            return Response({'error': str(e)}, status=status.HTTP_400_BAD_REQUEST)
    
    @action(detail=False, methods=['GET'], url_path='user-permissions/(?P<user_id>[^/.]+)', url_name='user-permissions')
    def get_all_user_permissions(self, request, user_id=None):
        """Gets all effective permissions for a user (from roles and direct assignments)."""
        try:
            from authentication.models import HRMUser
            user = HRMUser.objects.get(employee_profile__employee_id=user_id)
            
            permissions = self._get_all_user_permissions_with_hierarchy(user)
            self.log_action('read', changes={
                'user_id': user_id,
                'total_permissions': len(permissions),
                'operation': 'get_all_user_permissions_hierarchical'
            })
            
            return Response({
                'user': user.username,
                'total_permissions': len(permissions),
                'permissions': permissions
            }, status=status.HTTP_200_OK)
            
        except HRMUser.DoesNotExist:
            return Response({'error': 'User not found'}, status=status.HTTP_404_NOT_FOUND)
    
    @action(detail=False, methods=['POST'], url_path='bulk-check', url_name='bulk-check')
    def bulk_permission_check(self, request):
        """
        Checks multiple permissions for a user at once with hierarchical support.
        Expected payload: {
            "user_id": "uuid",
            "checks": [
                {"feature_name": "feature1", "action_name": "view", "company_id": "uuid"},
                {"feature_name": "feature2", "action_name": "create"}
            ]
        }
        """
        user_id = request.data.get('user_id')
        checks = request.data.get('checks', [])
        
        if not user_id or not checks:
            return Response({
                'error': 'user_id and checks array are required'
            }, status=status.HTTP_400_BAD_REQUEST)
        
        try:
            from authentication.models import HRMUser
            user = HRMUser.objects.get(pk=user_id)
            
            results = []
            for check in checks:
                feature_name = check.get('feature_name')
                action_name = check.get('action_name')
                company_id = check.get('company_id')
                
                if feature_name and action_name:
                    has_permission, details = self._check_user_permission_with_hierarchy(
                        user, feature_name, action_name, company_id
                    )
                    results.append({
                        'feature': feature_name,
                        'action': action_name,
                        'company_id': company_id,
                        'has_permission': has_permission,
                        'details': details
                    })
            
            self.log_action('read', changes={
                'user_id': user_id,
                'checks_count': len(checks),
                'operation': 'bulk_check_hierarchical'
            })
            
            return Response({
                'user': user.username,
                'results': results
            }, status=status.HTTP_200_OK)
            
        except HRMUser.DoesNotExist:
            return Response({'error': 'User not found'}, status=status.HTTP_404_NOT_FOUND)
    
    @action(detail=False, methods=['GET'], url_path='feature-permissions', url_name='feature-permissions')
    def get_feature_permissions(self, request):

        try:
            # Input validation
            user_id = request.query_params.get('user_id')
            if not user_id:
                return Response({
                    'error': 'Missing required parameter: user_id'
                }, status=status.HTTP_400_BAD_REQUEST)

            # Optimized user lookup with single query
            from authentication.models import HRMUser
            
            user = None
            try:
                # Try employee_profile lookup first
                user = HRMUser.objects.select_related('employee_profile').get(
                    employee_profile__employee_id=user_id
                )
            except HRMUser.DoesNotExist:
                try:
                    # Fallback to username lookup
                    user = HRMUser.objects.get(username=user_id)
                except HRMUser.DoesNotExist:
                    return Response({
                        'error': 'User not found',
                        'details': f'No user found with ID or username: {user_id}'
                    }, status=status.HTTP_404_NOT_FOUND)

            # Handle superuser case
            if user.is_superuser:
                return Response({
                    'feature_permissions': self.get_feature_hierarchy(super_user=True, features_name=[])
                }, status=status.HTTP_200_OK)

            # Get current time for effective date filtering
            current_time = timezone.now()
            
            # Collect all feature names efficiently using set for deduplication
            feature_names = set()

            # Get role-based feature names with single optimized query
            role_feature_names = UserRole.objects.filter(
                user=user,
                is_active=True,
                effective_from__lte=current_time
            ).filter(
                Q(effective_to__isnull=True) | Q(effective_to__gte=current_time)
            ).values_list(
                'role__role_permissions__permission__feature__name',
                flat=True
            ).distinct()

            # Add role feature names to set (filters out None values automatically)
            feature_names.update(name for name in role_feature_names if name)

            # Get direct permission feature names with single optimized query
            direct_feature_names = UserPermission.objects.filter(
                user=user,
                is_active=True,
                effective_from__lte=current_time,
                permission_type='GRANT'  # Only include GRANT permissions for feature access
            ).filter(
                Q(effective_to__isnull=True) | Q(effective_to__gte=current_time)
            ).values_list(
                'permission__feature__name',
                flat=True
            ).distinct()

            # Add direct feature names to set
            feature_names.update(name for name in direct_feature_names if name)

            # Convert set back to list for the hierarchy function
            features_list = list(feature_names)

            # Log the operation for audit purposes
            self.log_action('READ', changes={
                'user_id': user_id,
                'username': user.username,
                'features_count': len(features_list),
                'is_superuser': user.is_superuser,
                'operation': 'get_feature_permissions'
            })

            return Response({
                'feature_permissions': self.get_feature_hierarchy(features_name=features_list),
                'user_info': {
                    'id': user.id,
                    'username': user.username,
                    'is_superuser': user.is_superuser,
                    'total_features': len(features_list)
                }
            }, status=status.HTTP_200_OK)

        except Exception as e:
            # Log the error for debugging
            import logging
            logger = logging.getLogger(__name__)
            logger.error(f"Failed to get feature permissions for user {user_id}: {str(e)}", exc_info=True)
            
            return Response({
                'error': 'Internal server error',
                'message': 'Failed to retrieve feature permissions. Please try again.'
            }, status=status.HTTP_500_INTERNAL_SERVER_ERROR)
      
    def _check_user_permission_with_hierarchy(self, user, feature_name, action_name, company_id=None):
        """Optimized method to check if user has specific permission with hierarchical support."""
        current_time = timezone.now()
        
        # Build company filter
        company_filter = Q()
        if company_id:
            company_filter = Q(permission__company__id=company_id)
        
        # Single optimized query for direct permissions with proper ordering
        direct_permissions = UserPermission.objects.filter(
            user=user,
            is_active=True,
            effective_from__lte=current_time,
            permission__feature__name=feature_name,
            permission__actions__name=action_name
        ).filter(
            Q(effective_to__isnull=True) | Q(effective_to__gte=current_time)
        ).filter(company_filter).select_related('assigned_by').order_by('permission_type')
        
        # Process direct permissions (DENY first due to ordering, then GRANT)
        for up in direct_permissions:
            if up.permission_type == 'DENY':
                return False, {
                    'source': 'direct_deny',
                    'reason': up.reason,
                    'assigned_by': up.assigned_by.username if up.assigned_by else None
                }
            elif up.permission_type == 'GRANT':
                return True, {
                    'source': 'direct_grant',
                    'reason': up.reason,
                    'assigned_by': up.assigned_by.username if up.assigned_by else None
                }
        
        # Optimized role permissions check using EXISTS subquery
        role_permission_exists = UserRole.objects.filter(
            user=user,
            is_active=True,
            effective_from__lte=current_time
        ).filter(
            Q(effective_to__isnull=True) | Q(effective_to__gte=current_time)
        ).filter(
            Exists(
                RolePermission.objects.filter(
                    role__in=OuterRef('role'),
                    permission__feature__name=feature_name,
                    permission__actions__name=action_name
                ).filter(company_filter)
            )
        ).exists()
        
        if role_permission_exists:
            # Get role details efficiently only when needed
            role_info = UserRole.objects.filter(
                user=user,
                is_active=True,
                effective_from__lte=current_time
            ).filter(
                Q(effective_to__isnull=True) | Q(effective_to__gte=current_time)
            ).filter(
                Exists(
                    RolePermission.objects.filter(
                        role__in=OuterRef('role'),
                        permission__feature__name=feature_name,
                        permission__actions__name=action_name
                    ).filter(company_filter)
                )
            ).values(
                'role__name',
                'role__role_permissions__permission__permission_name'
            ).first()
            
            return True, {
                'source': 'role',
                'role_name': role_info['role__name'] if role_info else 'Unknown',
                'permission_name': role_info['role__role_permissions__permission__permission_name'] if role_info else None
            }
        
        # Optimized hierarchical permissions check (only for 'view' action)
        if action_name == 'view':
            # Single query to check feature hierarchy and permissions
            hierarchical_exists = Feature.objects.filter(
                name=feature_name,
                parent_feature__isnull=False
            ).filter(
                Exists(
                    UserPermission.objects.filter(
                        user=user,
                        is_active=True,
                        effective_from__lte=current_time,
                        permission__feature__name=feature_name,
                        permission_type='GRANT'
                    ).filter(
                        Q(effective_to__isnull=True) | Q(effective_to__gte=current_time)
                    ).filter(company_filter)
                )
            ).exists()
            
            if hierarchical_exists:
                return True, {
                    'source': 'hierarchical',
                    'reason': f'User has permissions on child feature {feature_name}, auto-granted view on parent'
                }
        
        return False, {
            'source': 'none',
            'reason': 'No matching permissions found'
        }


    def _get_user_feature_permissions(self, user, feature_name, company_id=None):
        """Optimized method to get all permissions user has on a specific feature"""
        current_time = timezone.now()
        
        # Build company filter
        company_filter = Q()
        if company_id:
            company_filter = Q(company__id=company_id)
        
        # Get direct permission IDs efficiently
        direct_perm_ids = UserPermission.objects.filter(
            user=user,
            is_active=True,
            effective_from__lte=current_time,
            permission__feature__name=feature_name,
            permission_type='GRANT'
        ).filter(
            Q(effective_to__isnull=True) | Q(effective_to__gte=current_time)
        ).values_list('permission__id', flat=True)
        
        # Get role permission IDs efficiently
        role_perm_ids = UserRole.objects.filter(
            user=user,
            is_active=True,
            effective_from__lte=current_time
        ).filter(
            Q(effective_to__isnull=True) | Q(effective_to__gte=current_time)
        ).values_list(
            'role__role_permissions__permission__id',
            flat=True
        ).filter(
            role__role_permissions__permission__feature__name=feature_name
        )
        
        # Combine permission IDs and remove duplicates/None values
        all_perm_ids = set(list(direct_perm_ids) + list(role_perm_ids)) - {None}
        
        if not all_perm_ids:
            return []
        
        # Get Permission objects with company filtering and prefetching
        permissions = Permission.objects.filter(
            id__in=all_perm_ids,
            feature__name=feature_name
        ).filter(company_filter).select_related('feature').prefetch_related(
            'actions', 'company'
        ).distinct()
        
        return list(permissions)
    # def _get_all_user_permissions_with_hierarchy(self, user):
    #     """Internal method to get all effective permissions for a user with hierarchy info."""
    #     current_time = timezone.now()
    #     permissions = []
        
    #     # Get direct permissions
    #     direct_permissions = UserPermission.objects.filter(
    #         user=user,
    #         is_active=True,
    #         effective_from__lte=current_time
    #     ).filter(
    #         Q(effective_to__isnull=True) | Q(effective_to__gte=current_time)
    #     )
        
    #     for up in direct_permissions:
    #         for permission in up.permission.all():
    #             for action in permission.actions.all():
    #                 for company in permission.company.all():
    #                     permissions.append({
    #                         'feature': permission.feature.name,
    #                         'action': action.name,
    #                         'company': company.name,
    #                         'company_id': company.id,
    #                         'permission_type': up.permission_type,
    #                         'source': 'direct',
    #                         'source_detail': f"Direct assignment - {up.reason}" if up.reason else "Direct assignment",
    #                         'is_auto_generated': permission.permission_name and permission.permission_name.startswith('[Auto]')
    #                     })
        
    #     # Get role-based permissions
    #     # user_roles = UserRole.objects.filter(
    #     #     user=user,
    #     #     is_active=True,
    #     #     effective_from__lte=current_time
    #     # ).filter(
    #     #     Q(effective_to__isnull=True) | Q(effective_to__gte=current_time)
    #     # )
        
    #     # for user_role in user_roles:
    #     #     for role in user_role.role.all():
    #     #         role_permissions = RolePermission.objects.filter(role=role)
    #     #         for rp in role_permissions:
    #     #             for permission in rp.permission.all():
    #     #                 for action in permission.actions.all():
    #     #                     for company in permission.company.all():
    #     #                         permissions.append({
    #     #                             'feature': permission.feature.name,
    #     #                             'action': action.name,
    #     #                             'company': company.name,
    #     #                             'company_id': company.id,
    #     #                             'permission_type': 'GRANT',
    #     #                             'source': 'role',
    #     #                             'source_detail': f"Role: {role.name}",
    #     #                             'is_auto_generated': permission.permission_name and permission.permission_name.startswith('[Auto]')
    #     #                         })
        
    #     return permissions

    def _get_all_user_permissions_with_hierarchy(self, user):
        """Get all effective permissions for a user with hierarchy info - includes both direct and role-based."""
        current_time = timezone.now()
        permissions = []
        
        # Get direct permissions
        direct_permission_data = UserPermission.objects.filter(
            user=user,
            is_active=True,
            effective_from__lte=current_time
        ).filter(
            Q(effective_to__isnull=True) | Q(effective_to__gte=current_time)
        ).values(
            'permission_type',
            'reason',
            'permission__feature__name',
            'permission__permission_name',
            'permission__actions__name',
            'permission__company__name',
            'permission__company__id'
        ).distinct()
        
        # Process direct permissions
        for data in direct_permission_data:
            if not data['permission__actions__name']:
                continue
                
            source_detail = f"Direct assignment - {data['reason']}" if data['reason'] else "Direct assignment"
            is_auto_generated = (data['permission__permission_name'] and 
                            data['permission__permission_name'].startswith('[Auto]'))
            
            permissions.append({
                'feature': data['permission__feature__name'],
                'action': data['permission__actions__name'],
                'company': data['permission__company__name'],
                'company_id': data['permission__company__id'],
                'permission_type': data['permission_type'],
                'source': 'direct',
                'source_detail': source_detail,
                'is_auto_generated': is_auto_generated
            })
        
        # Get role-based permissions
        role_permission_data = UserRole.objects.filter(
            user=user,
            is_active=True,
            effective_from__lte=current_time
        ).filter(
            Q(effective_to__isnull=True) | Q(effective_to__gte=current_time)
        ).values(
            'role__name',
            'role__role_permissions__permission__feature__name',
            'role__role_permissions__permission__permission_name',
            'role__role_permissions__permission__actions__name',
            'role__role_permissions__permission__company__name',
            'role__role_permissions__permission__company__id'
        ).distinct()
        
        # Process role-based permissions
        for data in role_permission_data:
            if not data['role__role_permissions__permission__actions__name']:
                continue
                
            is_auto_generated = (data['role__role_permissions__permission__permission_name'] and 
                            data['role__role_permissions__permission__permission_name'].startswith('[Auto]'))
            
            permissions.append({
                'feature': data['role__role_permissions__permission__feature__name'],
                'action': data['role__role_permissions__permission__actions__name'],
                'company': data['role__role_permissions__permission__company__name'],
                'company_id': data['role__role_permissions__permission__company__id'],
                'permission_type': 'GRANT',  # Role permissions are always grants
                'source': 'role',
                'source_detail': f"Role: {data['role__name']}",
                'is_auto_generated': is_auto_generated
            })
        
        return permissions
    

class RoleExtentededPermissionViewSet(AuditLogMixin, viewsets.ViewSet):
    """
    ViewSet for RoleExtentededPermission model providing CRUD operations.
    Manages company and location access scope for roles.
    """
    
    queryset = RoleExtentededPermission.objects.all()
    permission_classes = [IsAuthenticated]
    
    @action(detail=False, methods=['GET'], url_path='fetch-all', url_name='fetch-all')
    def fetch_all_role_extended_permissions(self, request):
        """Retrieves all role extended permissions."""
  
        role_extended_permissions = RoleExtentededPermission.objects.filter(
            is_active=True
        ).select_related('role').prefetch_related('companies', 'locations').order_by('role__name')

        serializer = RoleExtentededPermissionSerializer(role_extended_permissions, many=True)
        self.log_action('READ', changes={'count': role_extended_permissions.count()})
        return Response(serializer.data, status=status.HTTP_200_OK)
    
    @action(detail=True, methods=['GET'], url_path='fetch-role-extended-permission', url_name='fetch-role-extended-permission')
    def fetch_role_extended_permission(self, request, pk=None):
        """Retrieves a single role extended permission by ID."""
        try:
            role_extended_permission = RoleExtentededPermission.objects.select_related(
                'role'
            ).prefetch_related('companies', 'locations').get(pk=pk)
            
            serializer = RoleExtentededPermissionSerializer(role_extended_permission)
            self.log_action('READ', role_extended_permission)
            return Response(serializer.data, status=status.HTTP_200_OK)
        except RoleExtentededPermission.DoesNotExist:
            return Response({'error': 'Role Extended Permission not found'}, status=status.HTTP_404_NOT_FOUND)
    
    @action(detail=False, methods=['POST'], url_path='create', url_name='create')
    def create_role_extended_permission(self, request):
        """Creates a new role extended permission."""
        serializer = RoleExtentededPermissionSerializer(data=request.data)
        if serializer.is_valid():
            try:
                with transaction.atomic():
                    instance = serializer.save()
                    # Handle many-to-many relationships
                    if 'companies' in request.data:
                        instance.companies.set(request.data['companies'])
                    if 'locations' in request.data:
                        instance.locations.set(request.data['locations'])
                    
                    self.log_action('CREATE', instance, serializer.data)
                return Response(
                    RoleExtentededPermissionSerializer(instance).data, 
                    status=status.HTTP_201_CREATED
                )
            except IntegrityError as e:
                return Response({'error': str(e)}, status=status.HTTP_400_BAD_REQUEST)
        return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)
    
    @action(detail=True, methods=['PUT'], url_path='update', url_name='update')
    def update_role_extended_permission(self, request, pk=None):
        """Updates an existing role extended permission."""
        try:
            role_extended_permission = RoleExtentededPermission.objects.get(pk=pk)
            serializer = RoleExtentededPermissionSerializer(role_extended_permission, data=request.data)
            if serializer.is_valid():
                with transaction.atomic():
                    changes = self.get_changes_dict(role_extended_permission, serializer.validated_data)
                    instance = serializer.save()
                    # Handle many-to-many relationships
                    if 'companies' in request.data:
                        instance.companies.set(request.data['companies'])
                    if 'locations' in request.data:
                        instance.locations.set(request.data['locations'])
                    
                    self.log_action('UPDATE', instance, changes)
                return Response(
                    RoleExtentededPermissionSerializer(instance).data, 
                    status=status.HTTP_200_OK
                )
            return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)
        except RoleExtentededPermission.DoesNotExist:
            return Response({'error': 'Role Extended Permission not found'}, status=status.HTTP_404_NOT_FOUND)
    
    @action(detail=True, methods=['DELETE'], url_path='delete', url_name='delete')
    def delete_role_extended_permission(self, request, pk=None):
        """Deletes a role extended permission."""
        try:
            role_extended_permission = RoleExtentededPermission.objects.get(pk=pk)
            role_extended_permission_data = RoleExtentededPermissionSerializer(role_extended_permission).data
            with transaction.atomic():
                self.log_action('DELETE', role_extended_permission, role_extended_permission_data)
                role_extended_permission.delete()
            return Response(
                {'message': 'Role Extended Permission deleted successfully'}, 
                status=status.HTTP_204_NO_CONTENT
            )
        except RoleExtentededPermission.DoesNotExist:
            return Response({'error': 'Role Extended Permission not found'}, status=status.HTTP_404_NOT_FOUND)
    
    @action(detail=False, methods=['GET'], url_path='by-role/(?P<role_id>[^/.]+)', url_name='by-role')
    def fetch_by_role(self, request, role_id=None):
        """Retrieves extended permissions for a specific role."""
        try:
            role = Role.objects.get(id=role_id)
            role_extended_permissions = RoleExtentededPermission.objects.filter(
                role=role, is_active=True
            ).select_related('role').prefetch_related('companies', 'locations')
            
            serializer = RoleExtentededPermissionSerializer(role_extended_permissions, many=True)
            self.log_action('READ', changes={
                'role_id': role_id,
                'count': role_extended_permissions.count(),
                'operation': 'fetch_by_role'
            })
            return Response(serializer.data, status=status.HTTP_200_OK)
        except Role.DoesNotExist:
            return Response({'error': 'Role not found'}, status=status.HTTP_404_NOT_FOUND)

    @action(detail=False, methods=['POST'], url_path='assign', url_name='assign')
    def assign_companies_locations_to_role(self, request):
        """Assigns companies and locations to a role with optimized handling."""
        # Input validation
        role_id = request.data.get('role_id')
        company_ids = request.data.get('company_ids', [])
        location_ids = request.data.get('location_ids', [])
        
        # Validate required fields
        if not role_id:
            return Response({
                'error': 'role_id is required'
            }, status=status.HTTP_400_BAD_REQUEST)
        
        if not company_ids and not location_ids:
            return Response({
                'error': 'At least one of company_ids or location_ids must be provided'
            }, status=status.HTTP_400_BAD_REQUEST)
        
        if company_ids and not isinstance(company_ids, list):
            return Response({
                'error': 'company_ids must be a list'
            }, status=status.HTTP_400_BAD_REQUEST)
            
        if location_ids and not isinstance(location_ids, list):
            return Response({
                'error': 'location_ids must be a list'
            }, status=status.HTTP_400_BAD_REQUEST)
        
        try:
            # Get role with validation
            try:
                role = Role.objects.get(pk=role_id, is_active=True)
            except Role.DoesNotExist:
                return Response({
                    'error': 'Role not found',
                    'details': f'No active role found with ID: {role_id}'
                }, status=status.HTTP_404_NOT_FOUND)
            
            # Check if role is system role (cannot be modified)
            if getattr(role, 'is_system_role', False):
                return Response({
                    'error': 'Cannot modify system role',
                    'details': f'Role "{role.name}" is a system role and cannot be modified'
                }, status=status.HTTP_403_FORBIDDEN)
            
            # Validate companies if provided
            companies = []
            if company_ids:
                companies = Company.objects.filter(pk__in=company_ids)
                if len(companies) != len(company_ids):
                    found_ids = [c.id for c in companies]
                    missing_ids = [cid for cid in company_ids if cid not in found_ids]
                    return Response({
                        'error': 'Invalid companies',
                        'details': f'Company IDs not found: {missing_ids}'
                    }, status=status.HTTP_400_BAD_REQUEST)
            
            # Validate locations if provided
            locations = []
            if location_ids:
                locations = CompanyLocation.objects.filter(pk__in=location_ids)
                if len(locations) != len(location_ids):
                    found_ids = [l.id for l in locations]
                    missing_ids = [lid for lid in location_ids if lid not in found_ids]
                    return Response({
                        'error': 'Invalid locations',
                        'details': f'Location IDs not found: {missing_ids}'
                    }, status=status.HTTP_400_BAD_REQUEST)
            
            with transaction.atomic():
                # Create or get role extended permission
                role_extended_permission, created = RoleExtentededPermission.objects.get_or_create(
                    role=role,
                    defaults={'is_active': True}
                )
                
                # Add companies and locations using bulk operations
                if companies:
                    role_extended_permission.companies.add(*companies)
                
                if locations:
                    role_extended_permission.locations.add(*locations)
                
                # Log the operation
                self.log_action('CREATE' if created else 'UPDATE', role_extended_permission, {
                    'role_id': role_id,
                    'role_name': role.name,
                    'company_ids': company_ids,
                    'location_ids': location_ids,
                    'companies_count': len(companies),
                    'locations_count': len(locations),
                    'operation': 'assign_companies_locations_to_role',
                    'created_new_record': created
                })
            
            return Response({
                'success': True,
                'message': 'Companies and locations assigned to role successfully',
                'data': {
                    'role_extended_permission_id': role_extended_permission.id,
                    'role': {
                        'id': role.id,
                        'name': role.name
                    },
                    'companies_assigned': len(companies),
                    'locations_assigned': len(locations),
                    'company_details': [
                        {
                            'id': c.id,
                            'name': c.name
                        } for c in companies
                    ],
                    'location_details': [
                        {
                            'id': l.id,
                            'name': l.name,
                            'company_name': l.company.name
                        } for l in locations
                    ],
                    'created_new_record': created
                }
            }, status=status.HTTP_200_OK)
            
        except Exception as e:
            import logging
            logger = logging.getLogger(__name__)
            logger.error(f"Role extended permission assignment failed for role {role_id}: {str(e)}", exc_info=True)
            
            return Response({
                'error': 'Internal server error',
                'message': 'Role extended permission assignment failed. Please try again.'
            }, status=status.HTTP_500_INTERNAL_SERVER_ERROR)
    
    @action(detail=False, methods=['POST'], url_path='remove', url_name='remove')
    def remove_companies_locations_from_role(self, request):
        """Removes companies and locations from a role with optimized handling."""
        # Input validation
        role_id = request.data.get('role_id')
        company_ids = request.data.get('company_ids', [])
        location_ids = request.data.get('location_ids', [])
        
        if not role_id:
            return Response({
                'error': 'role_id is required'
            }, status=status.HTTP_400_BAD_REQUEST)
        
        if not company_ids and not location_ids:
            return Response({
                'error': 'At least one of company_ids or location_ids must be provided'
            }, status=status.HTTP_400_BAD_REQUEST)
        
        try:
            # Get role with validation
            try:
                role = Role.objects.get(pk=role_id, is_active=True)
            except Role.DoesNotExist:
                return Response({
                    'error': 'Role not found',
                    'details': f'No active role found with ID: {role_id}'
                }, status=status.HTTP_404_NOT_FOUND)
            
            # Check if role is system role (cannot be modified)
            if getattr(role, 'is_system_role', False):
                return Response({
                    'error': 'Cannot modify system role',
                    'details': f'Role "{role.name}" is a system role and cannot be modified'
                }, status=status.HTTP_403_FORBIDDEN)
            
            # Get role extended permission with validation
            try:
                role_extended_permission = RoleExtentededPermission.objects.get(role=role, is_active=True)
            except RoleExtentededPermission.DoesNotExist:
                return Response({
                    'error': 'Role extended permission not found',
                    'details': f'No extended permissions found for role: {role.name}'
                }, status=status.HTTP_404_NOT_FOUND)
            
            # Validate companies to remove
            companies_to_remove = []
            if company_ids:
                companies_to_remove = Company.objects.filter(pk__in=company_ids)
                if len(companies_to_remove) != len(company_ids):
                    found_ids = [c.id for c in companies_to_remove]
                    missing_ids = [cid for cid in company_ids if cid not in found_ids]
                    return Response({
                        'error': 'Invalid companies',
                        'details': f'Company IDs not found: {missing_ids}'
                    }, status=status.HTTP_400_BAD_REQUEST)
            
            # Validate locations to remove
            locations_to_remove = []
            if location_ids:
                locations_to_remove = CompanyLocation.objects.filter(pk__in=location_ids)
                if len(locations_to_remove) != len(location_ids):
                    found_ids = [l.id for l in locations_to_remove]
                    missing_ids = [lid for lid in location_ids if lid not in found_ids]
                    return Response({
                        'error': 'Invalid locations',
                        'details': f'Location IDs not found: {missing_ids}'
                    }, status=status.HTTP_400_BAD_REQUEST)
            
            with transaction.atomic():
                # Remove companies and locations using bulk operations
                companies_removed_count = 0
                locations_removed_count = 0
                
                if companies_to_remove:
                    # Check which companies are actually assigned
                    assigned_companies = role_extended_permission.companies.filter(
                        id__in=[c.id for c in companies_to_remove]
                    )
                    companies_removed_count = assigned_companies.count()
                    role_extended_permission.companies.remove(*assigned_companies)
                
                if locations_to_remove:
                    # Check which locations are actually assigned
                    assigned_locations = role_extended_permission.locations.filter(
                        id__in=[l.id for l in locations_to_remove]
                    )
                    locations_removed_count = assigned_locations.count()
                    role_extended_permission.locations.remove(*assigned_locations)
                
                # Check if role extended permission should be deleted (no companies/locations left)
                remaining_companies_count = role_extended_permission.companies.count()
                remaining_locations_count = role_extended_permission.locations.count()
                role_extended_permission_deleted = False
                
                if remaining_companies_count == 0 and remaining_locations_count == 0:
                    role_extended_permission_id = role_extended_permission.id
                    role_extended_permission.delete()
                    role_extended_permission_deleted = True
                
                # Log the operation
                log_data = {
                    'role_id': role_id,
                    'role_name': role.name,
                    'company_ids': company_ids,
                    'location_ids': location_ids,
                    'companies_removed': companies_removed_count,
                    'locations_removed': locations_removed_count,
                    'role_extended_permission_deleted': role_extended_permission_deleted,
                    'remaining_companies': remaining_companies_count,
                    'remaining_locations': remaining_locations_count,
                    'operation': 'remove_companies_locations_from_role'
                }
                
                if not role_extended_permission_deleted:
                    self.log_action('UPDATE', role_extended_permission, log_data)
                else:
                    self.log_action('DELETE', None, {
                        **log_data,
                        'role_extended_permission_id': role_extended_permission_id
                    })
            
            return Response({
                'success': True,
                'message': 'Companies and locations removed from role successfully',
                'data': {
                    'role': {
                        'id': role.id,
                        'name': role.name
                    },
                    'companies_removed': companies_removed_count,
                    'locations_removed': locations_removed_count,
                    'role_extended_permission_deleted': role_extended_permission_deleted,
                    'remaining_companies': remaining_companies_count,
                    'remaining_locations': remaining_locations_count
                }
            }, status=status.HTTP_200_OK)
            
        except Exception as e:
            import logging
            logger = logging.getLogger(__name__)
            logger.error(f"Role extended permission removal failed for role {role_id}: {str(e)}", exc_info=True)
            
            return Response({
                'error': 'Internal server error',
                'message': 'Role extended permission removal failed. Please try again.'
            }, status=status.HTTP_500_INTERNAL_SERVER_ERROR)



class UserExtentededPermissionViewSet(AuditLogMixin, viewsets.ViewSet):
    """
    ViewSet for UserExtentededPermission model providing CRUD operations.
    Manages company and location access scope for users.
    """
    
    queryset = UserExtentededPermission.objects.all()
    permission_classes = [IsAuthenticated]
    
    @action(detail=False, methods=['GET'], url_path='fetch-all', url_name='fetch-all')
    def fetch_all_user_extended_permissions(self, request):
        """Retrieves all user extended permissions."""

        user_extended_permissions = UserExtentededPermission.objects.filter(
            is_active=True
        ).select_related('user').prefetch_related('companies', 'locations').order_by('user__username')

        serializer = UserExtentededPermissionSerializer(user_extended_permissions, many=True)
        self.log_action('READ', changes={'count': user_extended_permissions.count()})
        return Response(serializer.data, status=status.HTTP_200_OK)
    
    @action(detail=True, methods=['GET'], url_path='fetch-user-extended-permission', url_name='fetch-user-extended-permission')
    def fetch_user_extended_permission(self, request, pk=None):
        """Retrieves a single user extended permission by ID."""
        try:
            user_extended_permission = UserExtentededPermission.objects.select_related(
                'user'
            ).prefetch_related('companies', 'locations').get(pk=pk)
            
            serializer = UserExtentededPermissionSerializer(user_extended_permission)
            self.log_action('read', user_extended_permission)
            return Response(serializer.data, status=status.HTTP_200_OK)
        except UserExtentededPermission.DoesNotExist:
            return Response({'error': 'User Extended Permission not found'}, status=status.HTTP_404_NOT_FOUND)
    
    @action(detail=False, methods=['POST'], url_path='create', url_name='create')
    def create_user_extended_permission(self, request):
        """Creates a new user extended permission."""
        serializer = UserExtentededPermissionSerializer(data=request.data)
        if serializer.is_valid():
            try:
                with transaction.atomic():
                    instance = serializer.save()
                    # Handle many-to-many relationships
                    if 'companies' in request.data:
                        instance.companies.set(request.data['companies'])
                    if 'locations' in request.data:
                        instance.locations.set(request.data['locations'])
                    
                    self.log_action('CREATE', instance, serializer.data)
                return Response(
                    UserExtentededPermissionSerializer(instance).data, 
                    status=status.HTTP_201_CREATED
                )
            except IntegrityError as e:
                return Response({'error': str(e)}, status=status.HTTP_400_BAD_REQUEST)
        return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)
    
    @action(detail=True, methods=['PUT'], url_path='update', url_name='update')
    def update_user_extended_permission(self, request, pk=None):
        """Updates an existing user extended permission."""
        try:
            user_extended_permission = UserExtentededPermission.objects.get(pk=pk)
            serializer = UserExtentededPermissionSerializer(user_extended_permission, data=request.data)
            if serializer.is_valid():
                with transaction.atomic():
                    changes = self.get_changes_dict(user_extended_permission, serializer.validated_data)
                    instance = serializer.save()
                    # Handle many-to-many relationships
                    if 'companies' in request.data:
                        instance.companies.set(request.data['companies'])
                    if 'locations' in request.data:
                        instance.locations.set(request.data['locations'])
                    
                    self.log_action('UPDATE', instance, changes)
                return Response(
                    UserExtentededPermissionSerializer(instance).data, 
                    status=status.HTTP_200_OK
                )
            return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)
        except UserExtentededPermission.DoesNotExist:
            return Response({'error': 'User Extended Permission not found'}, status=status.HTTP_404_NOT_FOUND)
    
    @action(detail=True, methods=['DELETE'], url_path='delete', url_name='delete')
    def delete_user_extended_permission(self, request, pk=None):
        """Deletes a user extended permission."""
        try:
            user_extended_permission = UserExtentededPermission.objects.get(pk=pk)
            user_extended_permission_data = UserExtentededPermissionSerializer(user_extended_permission).data
            with transaction.atomic():
                self.log_action('DELETE', user_extended_permission, user_extended_permission_data)
                user_extended_permission.delete()
            return Response(
                {'message': 'User Extended Permission deleted successfully'}, 
                status=status.HTTP_204_NO_CONTENT
            )
        except UserExtentededPermission.DoesNotExist:
            return Response({'error': 'User Extended Permission not found'}, status=status.HTTP_404_NOT_FOUND)
    
    @action(detail=False, methods=['GET'], url_path='by-user/(?P<user_id>[^/.]+)', url_name='by-user')
    def fetch_by_user(self, request, user_id=None):
        """Retrieves extended permissions for a specific user."""
        try:
            from authentication.models import HRMUser
            
            # Try to get user by employee_id first, then by username
            try:
                user = HRMUser.objects.get(employee_profile__employee_id=user_id)
            except HRMUser.DoesNotExist:
                user = HRMUser.objects.get(username=user_id)
            
            user_extended_permissions = UserExtentededPermission.objects.filter(
                user=user, is_active=True
            ).select_related('user').prefetch_related('companies', 'locations')
            
            serializer = UserExtentededPermissionSerializer(user_extended_permissions, many=True)
            self.log_action('read', changes={
                'user_id': user_id,
                'count': user_extended_permissions.count(),
                'operation': 'fetch_by_user'
            })
            return Response(serializer.data, status=status.HTTP_200_OK)
        except HRMUser.DoesNotExist:
            return Response({'error': 'User not found'}, status=status.HTTP_404_NOT_FOUND)
    
    @action(detail=False, methods=['POST'], url_path='assign', url_name='assign')
    def assign_companies_locations_to_user(self, request):
        """Assigns companies and locations to a user with optimized handling."""
        # Input validation
        user_id = request.data.get('user_id')
        company_ids = request.data.get('company_ids', [])
        location_ids = request.data.get('location_ids', [])
        
        # Validate required fields
        if not user_id:
            return Response({
                'error': 'user_id is required'
            }, status=status.HTTP_400_BAD_REQUEST)
        
        if not company_ids and not location_ids:
            return Response({
                'error': 'At least one of company_ids or location_ids must be provided'
            }, status=status.HTTP_400_BAD_REQUEST)
        
        if company_ids and not isinstance(company_ids, list):
            return Response({
                'error': 'company_ids must be a list'
            }, status=status.HTTP_400_BAD_REQUEST)
            
        if location_ids and not isinstance(location_ids, list):
            return Response({
                'error': 'location_ids must be a list'
            }, status=status.HTTP_400_BAD_REQUEST)
        
        try:
            from authentication.models import HRMUser
            
            # Get user with optimized query
            try:
                # Try employee_id first, then username
                try:
                    user = HRMUser.objects.select_related('employee_profile').get(
                        employee_profile__employee_id=user_id
                    )
                except HRMUser.DoesNotExist:
                    user = HRMUser.objects.get(username=user_id)
            except HRMUser.DoesNotExist:
                return Response({
                    'error': 'User not found',
                    'details': f'No user found with ID or username: {user_id}'
                }, status=status.HTTP_404_NOT_FOUND)
            
            # Validate companies if provided
            companies = []
            if company_ids:
                companies = Company.objects.filter(pk__in=company_ids)
                if len(companies) != len(company_ids):
                    found_ids = [c.id for c in companies]
                    missing_ids = [cid for cid in company_ids if cid not in found_ids]
                    return Response({
                        'error': 'Invalid companies',
                        'details': f'Company IDs not found: {missing_ids}'
                    }, status=status.HTTP_400_BAD_REQUEST)
            
            # Validate locations if provided
            locations = []
            if location_ids:
                locations = CompanyLocation.objects.filter(pk__in=location_ids)
                if len(locations) != len(location_ids):
                    found_ids = [l.id for l in locations]
                    missing_ids = [lid for lid in location_ids if lid not in found_ids]
                    return Response({
                        'error': 'Invalid locations',
                        'details': f'Location IDs not found: {missing_ids}'
                    }, status=status.HTTP_400_BAD_REQUEST)
            
            with transaction.atomic():
                # Create or get user extended permission
                user_extended_permission, created = UserExtentededPermission.objects.get_or_create(
                    user=user,
                    defaults={'is_active': True}
                )
                
                # Add companies and locations using bulk operations
                if companies:
                    user_extended_permission.companies.add(*companies)
                
                if locations:
                    user_extended_permission.locations.add(*locations)
                
                # Log the operation
                self.log_action('CREATE' if created else 'UPDATE', user_extended_permission, {
                    'user_id': user_id,
                    'username': user.username,
                    'company_ids': company_ids,
                    'location_ids': location_ids,
                    'companies_count': len(companies),
                    'locations_count': len(locations),
                    'operation': 'assign_companies_locations_to_user',
                    'created_new_record': created
                })
            
            return Response({
                'success': True,
                'message': 'Companies and locations assigned to user successfully',
                'data': {
                    'user_extended_permission_id': user_extended_permission.id,
                    'user': {
                        'id': user.id,
                        'username': user.username
                    },
                    'companies_assigned': len(companies),
                    'locations_assigned': len(locations),
                    'company_details': [
                        {
                            'id': c.id,
                            'name': c.name
                        } for c in companies
                    ],
                    'location_details': [
                        {
                            'id': l.id,
                            'name': l.name,
                            'company_name': l.company.name
                        } for l in locations
                    ],
                    'created_new_record': created
                }
            }, status=status.HTTP_200_OK)
            
        except Exception as e:
            import logging
            logger = logging.getLogger(__name__)
            logger.error(f"User extended permission assignment failed for user {user_id}: {str(e)}", exc_info=True)
            
            return Response({
                'error': 'Internal server error',
                'message': 'User extended permission assignment failed. Please try again.'
            }, status=status.HTTP_500_INTERNAL_SERVER_ERROR)
    
    @action(detail=False, methods=['POST'], url_path='remove', url_name='remove')
    def remove_companies_locations_from_user(self, request):
        """Removes companies and locations from a user with optimized handling."""
        # Input validation
        user_id = request.data.get('user_id')
        company_ids = request.data.get('company_ids', [])
        location_ids = request.data.get('location_ids', [])
        
        if not user_id:
            return Response({
                'error': 'user_id is required'
            }, status=status.HTTP_400_BAD_REQUEST)
        
        if not company_ids and not location_ids:
            return Response({
                'error': 'At least one of company_ids or location_ids must be provided'
            }, status=status.HTTP_400_BAD_REQUEST)
        
        try:
            from authentication.models import HRMUser
            
            # Get user with optimized query
            try:
                # Try employee_id first, then username
                try:
                    user = HRMUser.objects.select_related('employee_profile').get(
                        employee_profile__employee_id=user_id
                    )
                except HRMUser.DoesNotExist:
                    user = HRMUser.objects.get(username=user_id)
            except HRMUser.DoesNotExist:
                return Response({
                    'error': 'User not found',
                    'details': f'No user found with ID or username: {user_id}'
                }, status=status.HTTP_404_NOT_FOUND)
            
            # Get user extended permission with validation
            try:
                user_extended_permission = UserExtentededPermission.objects.get(user=user, is_active=True)
            except UserExtentededPermission.DoesNotExist:
                return Response({
                    'error': 'User extended permission not found',
                    'details': f'No extended permissions found for user: {user.username}'
                }, status=status.HTTP_404_NOT_FOUND)
            
            # Validate companies to remove
            companies_to_remove = []
            if company_ids:
                companies_to_remove = Company.objects.filter(pk__in=company_ids)
                if len(companies_to_remove) != len(company_ids):
                    found_ids = [c.id for c in companies_to_remove]
                    missing_ids = [cid for cid in company_ids if cid not in found_ids]
                    return Response({
                        'error': 'Invalid companies',
                        'details': f'Company IDs not found: {missing_ids}'
                    }, status=status.HTTP_400_BAD_REQUEST)
            
            # Validate locations to remove
            locations_to_remove = []
            if location_ids:
                locations_to_remove = CompanyLocation.objects.filter(pk__in=location_ids)
                if len(locations_to_remove) != len(location_ids):
                    found_ids = [l.id for l in locations_to_remove]
                    missing_ids = [lid for lid in location_ids if lid not in found_ids]
                    return Response({
                        'error': 'Invalid locations',
                        'details': f'Location IDs not found: {missing_ids}'
                    }, status=status.HTTP_400_BAD_REQUEST)
            
            with transaction.atomic():
                # Remove companies and locations using bulk operations
                companies_removed_count = 0
                locations_removed_count = 0
                
                if companies_to_remove:
                    # Check which companies are actually assigned
                    assigned_companies = user_extended_permission.companies.filter(
                        id__in=[c.id for c in companies_to_remove]
                    )
                    companies_removed_count = assigned_companies.count()
                    user_extended_permission.companies.remove(*assigned_companies)
                
                if locations_to_remove:
                    # Check which locations are actually assigned
                    assigned_locations = user_extended_permission.locations.filter(
                        id__in=[l.id for l in locations_to_remove]
                    )
                    locations_removed_count = assigned_locations.count()
                    user_extended_permission.locations.remove(*assigned_locations)
                
                # Check if user extended permission should be deleted (no companies/locations left)
                remaining_companies_count = user_extended_permission.companies.count()
                remaining_locations_count = user_extended_permission.locations.count()
                user_extended_permission_deleted = False
                
                if remaining_companies_count == 0 and remaining_locations_count == 0:
                    user_extended_permission_id = user_extended_permission.id
                    user_extended_permission.delete()
                    user_extended_permission_deleted = True
                
                # Log the operation
                log_data = {
                    'user_id': user_id,
                    'username': user.username,
                    'company_ids': company_ids,
                    'location_ids': location_ids,
                    'companies_removed': companies_removed_count,
                    'locations_removed': locations_removed_count,
                    'user_extended_permission_deleted': user_extended_permission_deleted,
                    'remaining_companies': remaining_companies_count,
                    'remaining_locations': remaining_locations_count,
                    'operation': 'remove_companies_locations_from_user'
                }
                
                if not user_extended_permission_deleted:
                    self.log_action('UPDATE', user_extended_permission, log_data)
                else:
                    self.log_action('DELETE', None, {
                        **log_data,
                        'user_extended_permission_id': user_extended_permission_id
                    })
            
            return Response({
                'success': True,
                'message': 'Companies and locations removed from user successfully',
                'data': {
                    'user': {
                        'id': user.id,
                        'username': user.username
                    },
                    'companies_removed': companies_removed_count,
                    'locations_removed': locations_removed_count,
                    'user_extended_permission_deleted': user_extended_permission_deleted,
                    'remaining_companies': remaining_companies_count,
                    'remaining_locations': remaining_locations_count
                }
            }, status=status.HTTP_200_OK)
            
        except Exception as e:
            import logging
            logger = logging.getLogger(__name__)
            logger.error(f"User extended permission removal failed for user {user_id}: {str(e)}", exc_info=True)
            
            return Response({
                'error': 'Internal server error',
                'message': 'User extended permission removal failed. Please try again.'
            }, status=status.HTTP_500_INTERNAL_SERVER_ERROR)

    @action(detail=False, methods=['POST'], url_path='assign-bulk', url_name='assign-bulk')
    def assign_bulk_extended_permission(self, request):
        """Assigns extended permissions to multiple users at once."""
        user_ids = request.data.get('user_ids', [])
        company_ids = request.data.get('company_ids', [])
        location_ids = request.data.get('location_ids', [])
        
        if not user_ids or not (company_ids or location_ids):
            return Response({
                'error': 'user_ids and at least one of company_ids or location_ids are required'
            }, status=status.HTTP_400_BAD_REQUEST)
        
        try:
            from authentication.models import HRMUser
            
            users = HRMUser.objects.filter(pk__in=user_ids)
            companies = Company.objects.filter(pk__in=company_ids) if company_ids else []
            locations = CompanyLocation.objects.filter(pk__in=location_ids) if location_ids else []
            
            created_permissions = []
            
            with transaction.atomic():
                for user in users:
                    user_extended_permission, created = UserExtentededPermission.objects.get_or_create(
                        user=user,
                        defaults={'is_active': True}
                    )
                    
                    if companies:
                        user_extended_permission.companies.add(*companies)
                    if locations:
                        user_extended_permission.locations.add(*locations)
                    
                    created_permissions.append(user_extended_permission)
                
                self.log_action('CREATE', None, {
                    'user_ids': user_ids,
                    'company_ids': company_ids,
                    'location_ids': location_ids,
                    'created_count': len(created_permissions),
                    'operation': 'assign_bulk_extended_permission'
                })
            
            return Response({
                'message': 'Extended permissions assigned successfully',
                'assigned_count': len(created_permissions),
                'data': UserExtentededPermissionSerializer(created_permissions, many=True).data
            }, status=status.HTTP_201_CREATED)
            
        except Exception as e:
            return Response({'error': str(e)}, status=status.HTTP_400_BAD_REQUEST)