from django.shortcuts import get_object_or_404
from rest_framework import viewsets, status,permissions
from rest_framework.decorators import action
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from django.db import transaction, IntegrityError
from django.db.models import Q
from django.utils import timezone
from datetime import datetime
from collections import defaultdict

from .models import (
    Feature, Action, Permission, Role, RolePermission, 
    UserRole, UserPermission
)
from .serializers import (
    FeatureSerializer, ActionSerializer, PermissionSerializer,
    RoleSerializer, RolePermissionSerializer, UserRoleSerializer,
    UserPermissionSerializer
)
from audit.models import CRUDLog


class AuditLogMixin:
    """Mixin to add audit logging functionality to viewsets"""
    
    def log_action(self, action, instance=None, changes=None):
        """Create an audit log entry"""
        model_name = instance.__class__.__name__ if instance else self.queryset.model.__name__
        record_id = str(instance.pk) if instance else None
        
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
                changes=changes
            )
        except:
            print("could not save in CRUDLog as user is superuser or not an HRMUser")
            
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


class FeatureViewSet(AuditLogMixin, viewsets.ViewSet):
    """
    ViewSet for Feature model providing CRUD operations.
    Manages system features/modules that can have permissions.
    """
    
    queryset = Feature.objects.all()
    permission_classes = [permissions.AllowAny]
    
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
    permission_classes = [permissions.AllowAny]
    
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
    permission_classes = [permissions.AllowAny]
    
    @action(detail=False, methods=['GET'], url_path='fetch-all', url_name='fetch-all')
    def fetch_all_permissions(self, request):
        """Retrieves all permissions."""
        permissions = Permission.objects.filter(is_active=True).order_by('feature__name', 'permission_name')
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
                    # Handle many-to-many relationship for actions
                    if 'actions' in request.data:
                        instance.actions.set(request.data['actions'])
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
                    # Handle many-to-many relationship for actions
                    if 'actions' in request.data:
                        instance.actions.set(request.data['actions'])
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
        feature = Feature.objects.get(id=feature_id)
        permissions = Permission.objects.filter(feature_id=feature, is_active=True)
        serializer = PermissionSerializer(permissions, many=True)
        self.log_action('READ', changes={
            'feature_id': feature_id,
            'count': permissions.count(),
            'operation': 'fetch_by_feature'
        })
        return Response(serializer.data, status=status.HTTP_200_OK)


class RoleViewSet(AuditLogMixin, viewsets.ViewSet):
    """
    ViewSet for Role model providing CRUD operations.
    Manages user roles with associated permissions.
    """
    
    queryset = Role.objects.all()
    permission_classes = [permissions.AllowAny]
    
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
        """Gets all permissions for a specific role."""
        try:
            role = Role.objects.get(pk=pk)
            role_permissions = RolePermission.objects.filter(role=role)
            
            permissions_data = []
            for rp in role_permissions:
                for permission in rp.permission.all():
                    permissions_data.append(PermissionSerializer(permission).data)
            
            self.log_action('read', role, changes={'operation': 'get_permissions'})
            return Response({
                'role': RoleSerializer(role).data,
                'permissions': permissions_data
            }, status=status.HTTP_200_OK)
        except Role.DoesNotExist:
            return Response({'error': 'Role not found'}, status=status.HTTP_404_NOT_FOUND)


class RolePermissionViewSet(AuditLogMixin, viewsets.ViewSet):
    """
    ViewSet for RolePermission model providing CRUD operations.
    Links roles with their permissions.
    """
    
    queryset = RolePermission.objects.all()
    permission_classes = [permissions.AllowAny]
    
    @action(detail=False, methods=['GET'], url_path='fetch-all', url_name='fetch-all')
    def fetch_all_role_permissions(self, request):
        """Retrieves all role permissions."""
        role_permissions = RolePermission.objects.all().order_by('role__name')
        serializer = RolePermissionSerializer(role_permissions, many=True)
        self.log_action('read', changes={'count': role_permissions.count()})
        return Response(serializer.data, status=status.HTTP_200_OK)
    
    @action(detail=False, methods=['POST'], url_path='assign', url_name='assign')
    def assign_permissions_to_role(self, request):
        """Assigns permissions to a role."""
        role_id = request.data.get('role_id')
        permission_ids = request.data.get('permission_ids', [])
        
        if not role_id or not permission_ids:
            return Response({
                'error': 'role_id and permission_ids are required'
            }, status=status.HTTP_400_BAD_REQUEST)
        
        try:
            role = Role.objects.get(pk=role_id)
            permissions = Permission.objects.filter(pk__in=permission_ids)
            
            with transaction.atomic():
                # Create or get role permission
                role_permission, created = RolePermission.objects.get_or_create(
                    role=role,
                    defaults={'granted_by': request.user}
                )
                
                # Add permissions
                role_permission.permission.add(*permissions)
                
                self.log_action('CREATE' if created else 'UPDATE', role_permission, {
                    'role_id': role_id,
                    'permission_ids': permission_ids,
                    'operation': 'assign_permissions'
                })
            
            return Response({
                'message': 'Permissions assigned successfully',
                'role_permission': RolePermissionSerializer(role_permission).data
            }, status=status.HTTP_201_CREATED if created else status.HTTP_200_OK)
            
        except Role.DoesNotExist:
            return Response({'error': 'Role not found'}, status=status.HTTP_404_NOT_FOUND)
        except Exception as e:
            return Response({'error': str(e)}, status=status.HTTP_400_BAD_REQUEST)
    
    @action(detail=False, methods=['POST'], url_path='remove', url_name='remove')
    def remove_permissions_from_role(self, request):
        """Removes permissions from a role."""
        role_id = request.data.get('role_id')
        permission_ids = request.data.get('permission_ids', [])
        
        if not role_id or not permission_ids:
            return Response({
                'error': 'role_id and permission_ids are required'
            }, status=status.HTTP_400_BAD_REQUEST)
        
        try:
            role_permission = RolePermission.objects.get(role_id=role_id)
            permissions = Permission.objects.filter(pk__in=permission_ids)
            
            with transaction.atomic():
                role_permission.permission.remove(*permissions)
                
                self.log_action('UPDATE', role_permission, {
                    'role_id': role_id,
                    'permission_ids': permission_ids,
                    'operation': 'remove_permissions'
                })
            
            return Response({
                'message': 'Permissions removed successfully'
            }, status=status.HTTP_200_OK)
            
        except RolePermission.DoesNotExist:
            return Response({'error': 'Role permission not found'}, status=status.HTTP_404_NOT_FOUND)
        except Exception as e:
            return Response({'error': str(e)}, status=status.HTTP_400_BAD_REQUEST)


class UserRoleViewSet(AuditLogMixin, viewsets.ViewSet):
    """
    ViewSet for UserRole model providing CRUD operations.
    Assigns roles to users.
    """
    
    queryset = UserRole.objects.all()
    permission_classes = [permissions.AllowAny]
    
    @action(detail=False, methods=['GET'], url_path='fetch-all', url_name='fetch-all')
    def fetch_all_user_roles(self, request):
        """Retrieves all user roles."""
        user_roles = UserRole.objects.filter(is_active=True).order_by('user__username')
        serializer = UserRoleSerializer(user_roles, many=True)
        self.log_action('read', changes={'count': user_roles.count()})
        return Response(serializer.data, status=status.HTTP_200_OK)
    
    @action(detail=False, methods=['POST'], url_path='assign', url_name='assign')
    def assign_roles_to_user(self, request):
        """Assigns roles to a user."""
        user_id = request.data.get('user_id')
        role_ids = request.data.get('role_ids', [])
        effective_from = request.data.get('effective_from')
        effective_to = request.data.get('effective_to')
        
        if not user_id or not role_ids:
            return Response({
                'error': 'user_id and role_ids are required'
            }, status=status.HTTP_400_BAD_REQUEST)
        
        try:
            from authentication.models import HRMUser
            user = HRMUser.objects.get(pk=user_id)
            roles = Role.objects.filter(pk__in=role_ids)
            
            with transaction.atomic():
                # Create user role assignment
                user_role = UserRole.objects.create(
                    user=user,
                    assigned_by=request.user,
                    effective_from=effective_from or timezone.now(),
                    effective_to=effective_to
                )
                
                # Add roles
                user_role.role.add(*roles)
                
                self.log_action('CREATE', user_role, {
                    'user_id': user_id,
                    'role_ids': role_ids,
                    'operation': 'assign_roles'
                })
            
            return Response({
                'message': 'Roles assigned successfully',
                'user_role': UserRoleSerializer(user_role).data
            }, status=status.HTTP_201_CREATED)
            
        except HRMUser.DoesNotExist:
            return Response({'error': 'User not found'}, status=status.HTTP_404_NOT_FOUND)
        except Exception as e:
            return Response({'error': str(e)}, status=status.HTTP_400_BAD_REQUEST)
    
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
    
    @action(detail=True, methods=['POST'], url_path='deactivate', url_name='deactivate')
    def deactivate_user_role(self, request, pk=None):
        """Deactivates a user role assignment."""
        try:
            user_role = UserRole.objects.get(pk=pk)
            
            with transaction.atomic():
                user_role.is_active = False
                user_role.effective_to = timezone.now()
                user_role.save()
                
                self.log_action('UPDATE', user_role, {
                    'operation': 'deactivate',
                    'deactivated_at': timezone.now()
                })
            
            return Response({
                'message': 'User role deactivated successfully'
            }, status=status.HTTP_200_OK)
            
        except UserRole.DoesNotExist:
            return Response({'error': 'User role not found'}, status=status.HTTP_404_NOT_FOUND)


class UserPermissionViewSet(AuditLogMixin, viewsets.ViewSet):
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
        """Assigns direct permission to a user."""
        user_id = request.data.get('user_id')
        permission_ids = request.data.get('permission_ids', [])
        permission_type = request.data.get('permission_type', 'GRANT')
        reason = request.data.get('reason', '')
        effective_from = request.data.get('effective_from')
        effective_to = request.data.get('effective_to')
        
        if not user_id or not permission_ids:
            return Response({
                'error': 'user_id and permission_ids are required'
            }, status=status.HTTP_400_BAD_REQUEST)
        
        try:
            from authentication.models import HRMUser
            user = HRMUser.objects.get(pk=user_id)
            permissions = Permission.objects.filter(pk__in=permission_ids)
            
            with transaction.atomic():
                # Create user permission
                user_permission = UserPermission.objects.create(
                    user=user,
                    permission_type=permission_type,
                    assigned_by=request.user,
                    effective_from=effective_from or timezone.now(),
                    effective_to=effective_to,
                    reason=reason
                )
                
                # Add permissions
                user_permission.permission.add(*permissions)
                
                self.log_action('CREATE', user_permission, {
                    'user_id': user_id,
                    'permission_ids': permission_ids,
                    'permission_type': permission_type,
                    'operation': 'assign_direct_permission'
                })
            
            return Response({
                'message': 'Direct permission assigned successfully',
                'user_permission': UserPermissionSerializer(user_permission).data
            }, status=status.HTTP_201_CREATED)
            
        except HRMUser.DoesNotExist:
            return Response({'error': 'User not found'}, status=status.HTTP_404_NOT_FOUND)
        except Exception as e:
            return Response({'error': str(e)}, status=status.HTTP_400_BAD_REQUEST)
    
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


class PermissionCheckViewSet(AuditLogMixin, viewsets.ViewSet):
    """
    ViewSet for checking user permissions.
    Provides comprehensive permission checking functionality.
    """
    
    permission_classes = [permissions.AllowAny]
    
    @action(detail=False, methods=['POST'], url_path='check-permission', url_name='check-permission')
    def check_user_permission(self, request):
        """
        Checks if a user has a specific permission.
        Expected payload: {
            "user_id": "uuid",
            "feature_name": "feature_name",
            "action_name": "action_name"
        }
        """
        user_id = request.data.get('user_id')
        feature_name = request.data.get('feature_name')
        action_name = request.data.get('action_name')
        
        if not all([user_id, feature_name, action_name]):
            return Response({
                'error': 'user_id, feature_name, and action_name are required'
            }, status=status.HTTP_400_BAD_REQUEST)
        
        try:
            from authentication.models import HRMUser
            user = HRMUser.objects.get(pk=user_id)
            
            has_permission, details = self._check_user_permission(user, feature_name, action_name)
            
            self.log_action('read', changes={
                'user_id': user_id,
                'feature_name': feature_name,
                'action_name': action_name,
                'has_permission': has_permission,
                'operation': 'check_permission'
            })
            
            return Response({
                'user': user.username,
                'feature': feature_name,
                'action': action_name,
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
            user = HRMUser.objects.get(pk=user_id)
            
            permissions = self._get_all_user_permissions(user)
            
            self.log_action('read', changes={
                'user_id': user_id,
                'total_permissions': len(permissions),
                'operation': 'get_all_permissions'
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
        Checks multiple permissions for a user at once.
        Expected payload: {
            "user_id": "uuid",
            "checks": [
                {"feature_name": "feature1", "action_name": "view"},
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
                
                if feature_name and action_name:
                    has_permission, details = self._check_user_permission(user, feature_name, action_name)
                    results.append({
                        'feature': feature_name,
                        'action': action_name,
                        'has_permission': has_permission,
                        'details': details
                    })
            
            self.log_action('read', changes={
                'user_id': user_id,
                'checks_count': len(checks),
                'operation': 'bulk_check'
            })
            
            return Response({
                'user': user.username,
                'results': results
            }, status=status.HTTP_200_OK)
            
        except HRMUser.DoesNotExist:
            return Response({'error': 'User not found'}, status=status.HTTP_404_NOT_FOUND)
    
    def _check_user_permission(self, user, feature_name, action_name):
        """Internal method to check if user has specific permission."""
        current_time = timezone.now()
        
        # Check direct user permissions first (they override role permissions)
        direct_permissions = UserPermission.objects.filter(
            user=user,
            is_active=True,
            effective_from__lte=current_time,
            permission__feature__name=feature_name,
            permission__actions__name=action_name
        ).filter(
            Q(effective_to__isnull=True) | Q(effective_to__gte=current_time)
        )
        
        # Check for DENY permissions (they take precedence)
        deny_permission = direct_permissions.filter(permission_type='DENY').first()
        if deny_permission:
            return False, {
                'source': 'direct_deny',
                'reason': deny_permission.reason,
                'assigned_by': deny_permission.assigned_by.username if deny_permission.assigned_by else None
            }
        
        # Check for GRANT permissions
        grant_permission = direct_permissions.filter(permission_type='GRANT').first()
        if grant_permission:
            return True, {
                'source': 'direct_grant',
                'reason': grant_permission.reason,
                'assigned_by': grant_permission.assigned_by.username if grant_permission.assigned_by else None
            }
        
        # Check role-based permissions
        user_roles = UserRole.objects.filter(
            user=user,
            is_active=True,
            effective_from__lte=current_time
        ).filter(
            Q(effective_to__isnull=True) | Q(effective_to__gte=current_time)
        )
        
        for user_role in user_roles:
            for role in user_role.role.all():
                role_permissions = RolePermission.objects.filter(role=role)
                for rp in role_permissions:
                    for permission in rp.permission.all():
                        if (permission.feature.name == feature_name and 
                            permission.actions.filter(name=action_name).exists()):
                            return True, {
                                'source': 'role',
                                'role_name': role.name,
                                'permission_name': permission.permission_name
                            }
        
        return False, {
            'source': 'none',
            'reason': 'No matching permissions found'
        }
    
    def _get_all_user_permissions(self, user):
        """Internal method to get all effective permissions for a user."""
        current_time = timezone.now()
        permissions = []
        
        # Get direct permissions
        direct_permissions = UserPermission.objects.filter(
            user=user,
            is_active=True,
            effective_from__lte=current_time
        ).filter(
            Q(effective_to__isnull=True) | Q(effective_to__gte=current_time)
        )
        
        for up in direct_permissions:
            for permission in up.permission.all():
                for action in permission.actions.all():
                    permissions.append({
                        'feature': permission.feature.name,
                        'action': action.name,
                        'permission_type': up.permission_type,
                        'source': 'direct',
                        'source_detail': f"Direct assignment - {up.reason}" if up.reason else "Direct assignment"
                    })
        
        # Get role-based permissions
        user_roles = UserRole.objects.filter(
            user=user,
            is_active=True,
            effective_from__lte=current_time
        ).filter(
            Q(effective_to__isnull=True) | Q(effective_to__gte=current_time)
        )
        
        for user_role in user_roles:
            for role in user_role.role.all():
                role_permissions = RolePermission.objects.filter(role=role)
                for rp in role_permissions:
                    for permission in rp.permission.all():
                        for action in permission.actions.all():
                            permissions.append({
                                'feature': permission.feature.name,
                                'action': action.name,
                                'permission_type': 'GRANT',
                                'source': 'role',
                                'source_detail': f"Role: {role.name}"
                            })
        
        return permissions