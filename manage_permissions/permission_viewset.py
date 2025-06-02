# from django.shortcuts import get_object_or_404
# from rest_framework import viewsets, status,permissions
# from rest_framework.decorators import action
# from rest_framework.permissions import IsAuthenticated
# from rest_framework.response import Response
# from django.db import transaction, IntegrityError
# from django.db.models import Q, Prefetch
# from audit.models import CRUDLog
# from authentication.models import HRMUser
# from .models import (
#     Feature, Action, Permission, UserPermission, 
#     Role, RolePermission, UserRole
# )
# from .serializers import (
#     FeatureSerializer, ActionSerializer, PermissionSerializer,
#     UserPermissionSerializer, RoleSerializer, RolePermissionSerializer,
#     UserRoleSerializer
# )

# class AuditLogMixin:
#     """Mixin to add audit logging functionality to viewsets"""
    
#     def log_action(self, action, instance=None, changes=None):
#         """Create an audit log entry"""
#         model_name = instance.__class__.__name__ if instance else self.queryset.model.__name__
#         record_id = str(instance.pk) if instance else None
        
#         ip_address = self.request.META.get('REMOTE_ADDR')
#         user_agent = self.request.META.get('HTTP_USER_AGENT', '')

#         try:
#             CRUDLog.objects.create(
#                 user=self.request.user,
#                 action=action,
#                 model_name=model_name,
#                 record_id=record_id,
#                 ip_address=ip_address,
#                 user_agent=user_agent,
#                 changes=changes
#             )
#         except:
#             print("In permissions viewset could not update CRUDLog's as user logged in as superuser (not HRM User) or user logged in through django api page")
    
#     def get_changes_dict(self, old_instance, new_data):
#         """Get dictionary of changes between old and new data"""
#         changes = {}
#         for key, new_value in new_data.items():
#             old_value = getattr(old_instance, key, None)
#             if old_value != new_value:
#                 changes[key] = {
#                     'old': str(old_value) if old_value is not None else None,
#                     'new': str(new_value) if new_value is not None else None
#                 }
#         return changes

# class FeatureViewSet(AuditLogMixin, viewsets.ViewSet):
    
#     queryset = Feature.objects.all()
#     permission_classes = [permissions.AllowAny]
    
#     @action(detail=False, methods=['GET'], url_path='fetch-all', url_name='fetch-all')
#     def fetch_all_features(self, request):

#         features = Feature.objects.all().order_by('-pk')
#         serializer = FeatureSerializer(features, many=True)
#         self.log_action('READ', changes={'count': features.count()})
#         return Response(serializer.data, status=status.HTTP_200_OK)
    
#     @action(detail=True, methods=['GET'], url_path='fetch-feature', url_name='fetch-feature')
#     def fetch_feature(self, request, pk=None):
#         try:
#             feature = Feature.objects.get(pk=pk)
#             serializer = FeatureSerializer(feature)
#             self.log_action('READ', feature)
#             return Response(serializer.data, status=status.HTTP_200_OK)
#         except Feature.DoesNotExist:
#             return Response({'error': 'Feature not found'}, status=status.HTTP_404_NOT_FOUND)
    
#     @action(detail=False, methods=['POST'], url_path='create', url_name='create')
#     def create_feature(self, request):

#         serializer = FeatureSerializer(data=request.data)
#         if serializer.is_valid():
#             try:
#                 with transaction.atomic():
#                     instance = serializer.save()
#                     self.log_action('CREATE', instance, serializer.data)
#                 return Response(serializer.data, status=status.HTTP_201_CREATED)
#             except IntegrityError as e:
#                 return Response({'error': 'Duplicate feature name'}, status=status.HTTP_400_BAD_REQUEST)
#         return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)

#     @action(detail=True, methods=['PUT'], url_path='update', url_name='update')
#     def update_feature(self, request, pk=None):

#         try:
#             feature = Feature.objects.get(pk=pk)
#             serializer = FeatureSerializer(feature, data=request.data)
#             if serializer.is_valid():
#                 with transaction.atomic():
#                     changes = self.get_changes_dict(feature, serializer.validated_data)
#                     instance = serializer.save()
#                     self.log_action('UPDATE', instance, changes)
#                 return Response(serializer.data, status=status.HTTP_200_OK)
#             return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)
#         except Feature.DoesNotExist:
#             return Response({'error': 'Feature not found'}, status=status.HTTP_404_NOT_FOUND)
    
#     @action(detail=True, methods=['DELETE'], url_path='delete', url_name='delete')
#     def delete_feature(self, request, pk=None):

#         try:
#             feature = Feature.objects.get(pk=pk)
#             feature_data = FeatureSerializer(feature).data
#             with transaction.atomic():
#                 self.log_action('DELETE', feature, feature_data)
#                 feature.delete()
#             return Response({'message': 'Feature deleted successfully'}, status=status.HTTP_204_NO_CONTENT)
#         except Feature.DoesNotExist:
#             return Response({'error': 'Feature not found'}, status=status.HTTP_404_NOT_FOUND)

# class ActionViewSet(AuditLogMixin, viewsets.ViewSet):
    
#     queryset = Action.objects.all()
#     permission_classes = [permissions.AllowAny]
    
#     @action(detail=False, methods=['GET'], url_path='fetch-all', url_name='fetch-all')
#     def fetch_all_actions(self, request):

#         actions = Action.objects.all().order_by('-pk')
#         serializer = ActionSerializer(actions, many=True)
#         self.log_action('read', changes={'count': actions.count()})
#         return Response(serializer.data, status=status.HTTP_200_OK)
    
#     @action(detail=True, methods=['GET'], url_path='fetch-action', url_name='fetch-action')
#     def fetch_action(self, request, pk=None):
#         try:
#             action = Action.objects.get(pk=pk)
#             serializer = ActionSerializer(action)
#             self.log_action('read', action)
#             return Response(serializer.data, status=status.HTTP_200_OK)
#         except Action.DoesNotExist:
#             return Response({'error': 'Action not found'}, status=status.HTTP_404_NOT_FOUND)
    
#     @action(detail=False, methods=['POST'], url_path='create', url_name='create')
#     def create_action(self, request):

#         serializer = ActionSerializer(data=request.data)
#         if serializer.is_valid():
#             try:
#                 with transaction.atomic():
#                     instance = serializer.save()
#                     self.log_action('CREATE', instance, serializer.data)
#                 return Response(serializer.data, status=status.HTTP_201_CREATED)
#             except IntegrityError as e:
#                 return Response({'error': 'Duplicate action name'}, status=status.HTTP_400_BAD_REQUEST)
#         return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)

#     @action(detail=True, methods=['PUT'], url_path='update', url_name='update')
#     def update_action(self, request, pk=None):
#         try:
#             action = Action.objects.get(pk=pk)
#             serializer = ActionSerializer(action, data=request.data)
#             if serializer.is_valid():
#                 with transaction.atomic():
#                     changes = self.get_changes_dict(action, serializer.validated_data)
#                     instance = serializer.save()
#                     self.log_action('UPDATE', instance, changes)
#                 return Response(serializer.data, status=status.HTTP_200_OK)
#             return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)
#         except Action.DoesNotExist:
#             return Response({'error': 'Action not found'}, status=status.HTTP_404_NOT_FOUND)
    
#     @action(detail=True, methods=['DELETE'], url_path='delete', url_name='delete')
#     def delete_action(self, request, pk=None):
#         try:
#             action = Action.objects.get(pk=pk)
#             action_data = ActionSerializer(action).data
#             with transaction.atomic():
#                 self.log_action('DELETE', action, action_data)
#                 action.delete()
#             return Response({'message': 'Action deleted successfully'}, status=status.HTTP_204_NO_CONTENT)
#         except Action.DoesNotExist:
#             return Response({'error': 'Action not found'}, status=status.HTTP_404_NOT_FOUND)

# class PermissionViewSet(AuditLogMixin, viewsets.ViewSet):
    
#     queryset = Permission.objects.all()
#     permission_classes = [permissions.AllowAny]
    
#     @action(detail=False, methods=['GET'], url_path='fetch-all', url_name='fetch-all')
#     def fetch_all_permissions(self, request):

#         permissions = Permission.objects.select_related('feature').prefetch_related('action').order_by('-pk')
#         serializer = PermissionSerializer(permissions, many=True)
#         self.log_action('read', changes={'count': permissions.count()})
#         return Response(serializer.data, status=status.HTTP_200_OK)
    
#     @action(detail=True, methods=['GET'], url_path='fetch-permission', url_name='fetch-permission')
#     def fetch_permission(self, request, pk=None):

#         try:
#             permission = Permission.objects.select_related('feature').prefetch_related('action').get(pk=pk)
#             serializer = PermissionSerializer(permission)
#             self.log_action('read', permission)
#             return Response(serializer.data, status=status.HTTP_200_OK)
#         except Permission.DoesNotExist:
#             return Response({'error': 'Permission not found'}, status=status.HTTP_404_NOT_FOUND)
    
#     @action(detail=False, methods=['POST'], url_path='create', url_name='create')
#     def create_permission(self, request):

#         serializer = PermissionSerializer(data=request.data)
#         if serializer.is_valid():
#             try:
#                 with transaction.atomic():
#                     instance = serializer.save()
#                     self.log_action('CREATE', instance, {
#                         'feature': instance.feature.name,
#                         'actions': [action.name for action in instance.action.all()]
#                     })
#                 return Response(PermissionSerializer(instance).data, status=status.HTTP_201_CREATED)
#             except IntegrityError as e:
#                 return Response({'error': 'Permission already exists for this feature'}, status=status.HTTP_400_BAD_REQUEST)
#         return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)

#     @action(detail=True, methods=['PUT'], url_path='update', url_name='update')
#     def update_permission(self, request, pk=None):
#         try:
#             permission = Permission.objects.get(pk=pk)
#             old_actions = list(permission.action.values_list('name', flat=True))
            
#             serializer = PermissionSerializer(permission, data=request.data)
#             if serializer.is_valid():
#                 with transaction.atomic():
#                     instance = serializer.save()
#                     new_actions = list(instance.action.values_list('name', flat=True))
#                     changes = {
#                         'old_actions': old_actions,
#                         'new_actions': new_actions
#                     }
#                     self.log_action('UPDATE', instance, changes)
#                 return Response(PermissionSerializer(instance).data, status=status.HTTP_200_OK)
#             return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)
#         except Permission.DoesNotExist:
#             return Response({'error': 'Permission not found'}, status=status.HTTP_404_NOT_FOUND)
    
#     @action(detail=True, methods=['DELETE'], url_path='delete', url_name='delete')
#     def delete_permission(self, request, pk=None):
#         try:
#             permission = Permission.objects.get(pk=pk)
#             permission_data = {
#                 'feature': permission.feature.name,
#                 'actions': [action.name for action in permission.action.all()]
#             }
#             with transaction.atomic():
#                 self.log_action('DELETE', permission, permission_data)
#                 permission.delete()
#             return Response({'message': 'Permission deleted successfully'}, status=status.HTTP_204_NO_CONTENT)
#         except Permission.DoesNotExist:
#             return Response({'error': 'Permission not found'}, status=status.HTTP_404_NOT_FOUND)

#     @action(detail=False, methods=['GET'], url_path='by-feature/(?P<feature_id>[^/.]+)', url_name='by-feature')
#     def fetch_by_feature(self, request, feature_id=None):

#         try:
#             feature = Feature.objects.get(id=feature_id)
#             permissions = Permission.objects.filter(feature=feature).prefetch_related('action')
#             serializer = PermissionSerializer(permissions, many=True)
#             self.log_action('read', changes={'feature_id': feature_id, 'count': permissions.count()})
#             return Response(serializer.data, status=status.HTTP_200_OK)
#         except Exception as e:
#             return Response({'error': str(e)}, status=status.HTTP_400_BAD_REQUEST)

# class RoleViewSet(AuditLogMixin, viewsets.ViewSet):

#     queryset = Role.objects.all()
#     permission_classes = [permissions.AllowAny]
    
#     @action(detail=False, methods=['GET'], url_path='fetch-all', url_name='fetch-all')
#     def fetch_all_roles(self, request):

#         roles = Role.objects.all().order_by('-pk')
#         serializer = RoleSerializer(roles, many=True)
#         self.log_action('read', changes={'count': roles.count()})
#         return Response(serializer.data, status=status.HTTP_200_OK)
    
#     @action(detail=True, methods=['GET'], url_path='fetch-role', url_name='fetch-role')
#     def fetch_role(self, request, pk=None):
 
#         try:
#             role = Role.objects.get(pk=pk)
#             serializer = RoleSerializer(role)
#             self.log_action('read', role)
#             return Response(serializer.data, status=status.HTTP_200_OK)
#         except Role.DoesNotExist:
#             return Response({'error': 'Role not found'}, status=status.HTTP_404_NOT_FOUND)
    
#     @action(detail=False, methods=['POST'], url_path='create', url_name='create')
#     def create_role(self, request):

#         serializer = RoleSerializer(data=request.data)
#         if serializer.is_valid():
#             try:
#                 with transaction.atomic():
#                     instance = serializer.save()
#                     self.log_action('CREATE', instance, serializer.data)
#                 return Response(serializer.data, status=status.HTTP_201_CREATED)
#             except IntegrityError as e:
#                 return Response({'error': 'Duplicate role name'}, status=status.HTTP_400_BAD_REQUEST)
#         return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)

#     @action(detail=True, methods=['PUT'], url_path='update', url_name='update')
#     def update_role(self, request, pk=None):

#         try:
#             role = Role.objects.get(pk=pk)
#             serializer = RoleSerializer(role, data=request.data)
#             if serializer.is_valid():
#                 with transaction.atomic():
#                     changes = self.get_changes_dict(role, serializer.validated_data)
#                     instance = serializer.save()
#                     self.log_action('UPDATE', instance, changes)
#                 return Response(serializer.data, status=status.HTTP_200_OK)
#             return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)
#         except Role.DoesNotExist:
#             return Response({'error': 'Role not found'}, status=status.HTTP_404_NOT_FOUND)
    
#     @action(detail=True, methods=['DELETE'], url_path='delete', url_name='delete')
#     def delete_role(self, request, pk=None):

#         try:
#             role = Role.objects.get(pk=pk)
#             role_data = RoleSerializer(role).data
#             with transaction.atomic():
#                 self.log_action('DELETE', role, role_data)
#                 role.delete()
#             return Response({'message': 'Role deleted successfully'}, status=status.HTTP_204_NO_CONTENT)
#         except Role.DoesNotExist:
#             return Response({'error': 'Role not found'}, status=status.HTTP_404_NOT_FOUND)

# class RolePermissionViewSet(AuditLogMixin, viewsets.ViewSet):
    
#     queryset = RolePermission.objects.all()
#     permission_classes = [permissions.AllowAny]
    
#     @action(detail=False, methods=['GET'], url_path='fetch-all', url_name='fetch-all')
#     def fetch_all_role_permissions(self, request):
#         """
#         Retrieves all role permissions.
#         """
#         role_permissions = RolePermission.objects.select_related('role').prefetch_related('permission__feature', 'permission__action').order_by('-pk')
#         serializer = RolePermissionSerializer(role_permissions, many=True)
#         self.log_action('read', changes={'count': role_permissions.count()})
#         return Response(serializer.data, status=status.HTTP_200_OK)
    
#     @action(detail=True, methods=['GET'], url_path='fetch-role-permission', url_name='fetch-role-permission')
#     def fetch_role_permission(self, request, pk=None):

#         try:
#             role_permission = RolePermission.objects.select_related('role').prefetch_related('permission__feature', 'permission__action').get(pk=pk)
#             serializer = RolePermissionSerializer(role_permission)
#             self.log_action('read', role_permission)
#             return Response(serializer.data, status=status.HTTP_200_OK)
#         except RolePermission.DoesNotExist:
#             return Response({'error': 'Role permission not found'}, status=status.HTTP_404_NOT_FOUND)
    
#     @action(detail=False, methods=['POST'], url_path='create', url_name='create')
#     def create_role_permission(self, request):

#         serializer = RolePermissionSerializer(data=request.data)
#         if serializer.is_valid():
#             try:
#                 with transaction.atomic():
#                     instance = serializer.save()
#                     self.log_action('CREATE', instance, {
#                         'role': instance.role.name,
#                         'permissions_count': instance.permission.count()
#                     })
#                 return Response(RolePermissionSerializer(instance).data, status=status.HTTP_201_CREATED)
#             except IntegrityError as e:
#                 return Response({'error': 'Role permission already exists'}, status=status.HTTP_400_BAD_REQUEST)
#         return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)

#     @action(detail=True, methods=['PUT'], url_path='update', url_name='update')
#     def update_role_permission(self, request, pk=None):
 
#         try:
#             role_permission = RolePermission.objects.get(pk=pk)
#             old_permissions_count = role_permission.permission.count()
            
#             serializer = RolePermissionSerializer(role_permission, data=request.data)
#             if serializer.is_valid():
#                 with transaction.atomic():
#                     instance = serializer.save()
#                     changes = {
#                         'old_permissions_count': old_permissions_count,
#                         'new_permissions_count': instance.permission.count()
#                     }
#                     self.log_action('UPDATE', instance, changes)
#                 return Response(RolePermissionSerializer(instance).data, status=status.HTTP_200_OK)
#             return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)
#         except RolePermission.DoesNotExist:
#             return Response({'error': 'Role permission not found'}, status=status.HTTP_404_NOT_FOUND)
    
#     @action(detail=True, methods=['DELETE'], url_path='delete', url_name='delete')
#     def delete_role_permission(self, request, pk=None):

#         try:
#             role_permission = RolePermission.objects.get(pk=pk)
#             role_permission_data = {
#                 'role': role_permission.role.name,
#                 'permissions_count': role_permission.permission.count()
#             }
#             with transaction.atomic():
#                 self.log_action('DELETE', role_permission, role_permission_data)
#                 role_permission.delete()
#             return Response({'message': 'Role permission deleted successfully'}, status=status.HTTP_204_NO_CONTENT)
#         except RolePermission.DoesNotExist:
#             return Response({'error': 'Role permission not found'}, status=status.HTTP_404_NOT_FOUND)

#     @action(detail=False, methods=['GET'], url_path='by-role/(?P<role_id>[^/.]+)', url_name='by-role')
#     def fetch_by_role(self, request, role_id=None):

#         try:
#             role = Role.objects.get(id=role_id)
#             role_permission = RolePermission.objects.filter(role_id=role).prefetch_related('permission__feature', 'permission__action').first()
#             if role_permission:
#                 serializer = RolePermissionSerializer(role_permission)
#                 self.log_action('read', changes={'role_id': role_id})
#                 return Response(serializer.data, status=status.HTTP_200_OK)
#             else:
#                 return Response({'error': 'No permissions found for this role'}, status=status.HTTP_404_NOT_FOUND)
#         except Exception as e:
#             return Response({'error': str(e)}, status=status.HTTP_400_BAD_REQUEST)

# class UserRoleViewSet(AuditLogMixin, viewsets.ViewSet):
    
#     queryset = UserRole.objects.all()
#     permission_classes = [permissions.AllowAny]
    
#     @action(detail=False, methods=['GET'], url_path='fetch-all', url_name='fetch-all')
#     def fetch_all_user_roles(self, request):

#         user_roles = UserRole.objects.select_related('user').prefetch_related('role').order_by('-pk')
#         serializer = UserRoleSerializer(user_roles, many=True)
#         self.log_action('read', changes={'count': user_roles.count()})
#         return Response(serializer.data, status=status.HTTP_200_OK)
    
#     @action(detail=True, methods=['GET'], url_path='fetch-user-role', url_name='fetch-user-role')
#     def fetch_user_role(self, request, pk=None):
 
#         try:
#             user_role = UserRole.objects.select_related('user').prefetch_related('role').get(pk=pk)
#             serializer = UserRoleSerializer(user_role)
#             self.log_action('read', user_role)
#             return Response(serializer.data, status=status.HTTP_200_OK)
#         except UserRole.DoesNotExist:
#             return Response({'error': 'User role not found'}, status=status.HTTP_404_NOT_FOUND)
    
#     @action(detail=False, methods=['POST'], url_path='create', url_name='create')
#     def create_user_role(self, request):

#         serializer = UserRoleSerializer(data=request.data)
#         if serializer.is_valid():
#             try:
#                 with transaction.atomic():
#                     instance = serializer.save()
#                     self.log_action('CREATE', instance, {
#                         'user': instance.user.username,
#                         'roles_count': instance.role.count()
#                     })
#                 return Response(UserRoleSerializer(instance).data, status=status.HTTP_201_CREATED)
#             except IntegrityError as e:
#                 return Response({'error': 'User role already exists'}, status=status.HTTP_400_BAD_REQUEST)
#         return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)

#     @action(detail=True, methods=['PUT'], url_path='update', url_name='update')
#     def update_user_role(self, request, pk=None):

#         try:
#             user_role = UserRole.objects.get(pk=pk)
#             old_roles_count = user_role.role.count()
            
#             serializer = UserRoleSerializer(user_role, data=request.data)
#             if serializer.is_valid():
#                 with transaction.atomic():
#                     instance = serializer.save()
#                     changes = {
#                         'old_roles_count': old_roles_count,
#                         'new_roles_count': instance.role.count()
#                     }
#                     self.log_action('UPDATE', instance, changes)
#                 return Response(UserRoleSerializer(instance).data, status=status.HTTP_200_OK)
#             return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)
#         except UserRole.DoesNotExist:
#             return Response({'error': 'User role not found'}, status=status.HTTP_404_NOT_FOUND)
    
#     @action(detail=True, methods=['DELETE'], url_path='delete', url_name='delete')
#     def delete_user_role(self, request, pk=None):
#         try:
#             user_role = UserRole.objects.get(pk=pk)
#             user_role_data = {
#                 'user': user_role.user.username,
#                 'roles_count': user_role.role.count()
#             }
#             with transaction.atomic():
#                 self.log_action('DELETE', user_role, user_role_data)
#                 user_role.delete()
#             return Response({'message': 'User role deleted successfully'}, status=status.HTTP_204_NO_CONTENT)
#         except UserRole.DoesNotExist:
#             return Response({'error': 'User role not found'}, status=status.HTTP_404_NOT_FOUND)

#     @action(detail=False, methods=['GET'], url_path='by-user/(?P<user_id>[^/.]+)', url_name='by-user')
#     def fetch_by_user(self, request, user_id=None):

#         try:
#             user = HRMUser.objects.get(id=user_id)
#             user_role = UserRole.objects.filter(user_id=user).prefetch_related('role').first()
#             if user_role:
#                 serializer = UserRoleSerializer(user_role)
#                 self.log_action('read', changes={'user_id': user_id})
#                 return Response(serializer.data, status=status.HTTP_200_OK)
#             else:
#                 return Response({'error': 'No roles found for this user'}, status=status.HTTP_404_NOT_FOUND)
#         except Exception as e:
#             return Response({'error': str(e)}, status=status.HTTP_400_BAD_REQUEST)

# class UserPermissionViewSet(AuditLogMixin, viewsets.ViewSet):
    
#     queryset = UserPermission.objects.all()
#     permission_classes = [permissions.AllowAny]
    
#     @action(detail=False, methods=['GET'], url_path='fetch-all', url_name='fetch-all')
#     def fetch_all_user_permissions(self, request):
 
#         user_permissions = UserPermission.objects.select_related('user').prefetch_related('permission__feature', 'permission__action').order_by('-pk')
#         serializer = UserPermissionSerializer(user_permissions, many=True)
#         self.log_action('read', changes={'count': user_permissions.count()})
#         return Response(serializer.data, status=status.HTTP_200_OK)
    
#     @action(detail=True, methods=['GET'], url_path='fetch-user-permission', url_name='fetch-user-permission')
#     def fetch_user_permission(self, request, pk=None):

#         try:
#             user_permission = UserPermission.objects.select_related('user').prefetch_related('permission__feature', 'permission__action').get(pk=pk)
#             serializer = UserPermissionSerializer(user_permission)
#             self.log_action('read', user_permission)
#             return Response(serializer.data, status=status.HTTP_200_OK)
#         except UserPermission.DoesNotExist:
#             return Response({'error': 'User permission not found'}, status=status.HTTP_404_NOT_FOUND)
    
#     @action(detail=False, methods=['POST'], url_path='create', url_name='create')
#     def create_user_permission(self, request):

#         serializer = UserPermissionSerializer(data=request.data)
#         if serializer.is_valid():
#             try:
#                 with transaction.atomic():
#                     instance = serializer.save()
#                     self.log_action('CREATE', instance, {
#                         'user': instance.user.username,
#                         'permissions_count': instance.permission.count()
#                     })
#                 return Response(UserPermissionSerializer(instance).data, status=status.HTTP_201_CREATED)
#             except IntegrityError as e:
#                 return Response({'error': 'User permission already exists'}, status=status.HTTP_400_BAD_REQUEST)
#         return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)

#     @action(detail=True, methods=['PUT'], url_path='update', url_name='update')
#     def update_user_permission(self, request, pk=None):
 
#         try:
#             user_permission = UserPermission.objects.get(pk=pk)
#             old_permissions_count = user_permission.permission.count()
            
#             serializer = UserPermissionSerializer(user_permission, data=request.data)
#             if serializer.is_valid():
#                 with transaction.atomic():
#                     instance = serializer.save()
#                     changes = {
#                         'old_permissions_count': old_permissions_count,
#                         'new_permissions_count': instance.permission.count()
#                     }
#                     self.log_action('UPDATE', instance, changes)
#                 return Response(UserPermissionSerializer(instance).data, status=status.HTTP_200_OK)
#             return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)
#         except UserPermission.DoesNotExist:
#             return Response({'error': 'User permission not found'}, status=status.HTTP_404_NOT_FOUND)
    
#     @action(detail=True, methods=['DELETE'], url_path='delete', url_name='delete')
#     def delete_user_permission(self, request, pk=None):

#         try:
#             user_permission = UserPermission.objects.get(pk=pk)
#             user_permission_data = {
#                 'user': user_permission.user.username,
#                 'permissions_count': user_permission.permission.count()
#             }
#             with transaction.atomic():
#                 self.log_action('DELETE', user_permission, user_permission_data)
#                 user_permission.delete()
#             return Response({'message': 'User permission deleted successfully'}, status=status.HTTP_204_NO_CONTENT)
#         except UserPermission.DoesNotExist:
#             return Response({'error': 'User permission not found'}, status=status.HTTP_404_NOT_FOUND)

#     @action(detail=False, methods=['GET'], url_path='by-user/(?P<user_id>[^/.]+)', url_name='by-user')
#     def fetch_by_user(self, request, user_id=None):

#         try:
#             user = HRMUser.objects.get(id=user_id)
#             user_permission = UserPermission.objects.filter(user=user).prefetch_related('permission__feature', 'permission__action').first()
#             if user_permission:
#                 serializer = UserPermissionSerializer(user_permission)
#                 self.log_action('read', changes={'user_id': user_id})
#                 return Response(serializer.data, status=status.HTTP_200_OK)
#             else:
#                 return Response({'error': 'No permissions found for this user'}, status=status.HTTP_404_NOT_FOUND)
#         except Exception as e:
#             return Response({'error': str(e)}, status=status.HTTP_400_BAD_REQUEST)

# class PermissionCheckViewSet(AuditLogMixin, viewsets.ViewSet):
#     """
#     ViewSet for checking user permissions.
#     Checks role permissions first, then user-specific permissions.
#     """
    
#     permission_classes = [permissions.AllowAny]
    
#     @action(detail=False, methods=['POST'], url_path='check-permission', url_name='check-permission')
#     def check_user_permission(self, request):
#         """
#         Check if a user has permission to perform an action on a feature.
#         Checks role permissions first, then user-specific permissions.
        
#         Required parameters:
#         - user_id: ID of the user
#         - feature_name or feature_id: Name or ID of the feature
#         - action_name: Name of the action (view, create, update, delete)
#         """
#         user_id = request.data.get('user_id')
#         feature_name = request.data.get('feature_name')
#         feature_id = request.data.get('feature_id')
#         action_name = request.data.get('action_name')

#         if not user_id:
#             return Response({
#                 'error': 'user_id required'
#             }, status=status.HTTP_400_BAD_REQUEST)
        
#         if not feature_name:
#             if not feature_id:
#                 return Response({
#                     'error': 'feature_name or feature_id is required'
#                 }, status=status.HTTP_400_BAD_REQUEST)
        
#         if not action_name:
#             return Response({
#                 'error': 'action_name are required'
#             }, status=status.HTTP_400_BAD_REQUEST)

        
#         try:
#             user = get_object_or_404(HRMUser, pk=user_id)
            
#             if feature_id:
#                 feature = get_object_or_404(Feature, pk=feature_id)
#             else:
#                 feature = get_object_or_404(Feature, name=feature_name)
            
#             action = get_object_or_404(Action, name=action_name.lower())
#             role_permission = self._check_role_permission(user, feature, action)
#             user_permission = self._check_user_permission(user, feature, action) if not role_permission else False
            
#             has_permission = role_permission or user_permission
            
#             permission_source = None
#             if role_permission:
#                 permission_source = 'role-permission'
#             elif user_permission:
#                 permission_source = 'user-permission'
            
#             response_data = {
#                 'user_id': user_id,
#                 'username': user.username,
#                 'feature': feature.name,
#                 'action': action.name,
#                 'has_permission': has_permission,
#                 'permission_source': permission_source,
#                 'checked_via_role': role_permission,
#                 'checked_via_user': user_permission
#             }
            
#             self.log_action('READ', changes={
#                 'permission_check': response_data,
#                 'operation': 'check_permission'
#             })
            
#             return Response(response_data, status=status.HTTP_200_OK)
            
#         except (HRMUser.DoesNotExist, Feature.DoesNotExist, Action.DoesNotExist) as e:
#             return Response({'error': str(e)}, status=status.HTTP_404_NOT_FOUND)
#         except Exception as e:
#             return Response({'error': f'Error checking permission: {str(e)}'}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)
    
#     def _check_role_permission(self, user, feature, action):
#         """
#         Check if user has permission through their roles.
#         """
#         try:
#             user_role = UserRole.objects.filter(user=user).prefetch_related('role').first()
#             if not user_role:
#                 return False
            
#             # Check each role for the permission
#             for role in user_role.role.all():
#                 role_permission = RolePermission.objects.filter(role=role).prefetch_related('permission').first()
#                 if role_permission:
#                     permission_exists = role_permission.permission.filter(
#                         feature=feature,
#                         action=action
#                     ).exists()
#                     if permission_exists:
#                         return True
            
#             return False
#         except Exception:
#             return False
    
#     def _check_user_permission(self, user, feature, action):
#         """
#         Check if user has direct permission.
#         """
#         try:
#             user_permission = UserPermission.objects.filter(user=user).prefetch_related('permission').first()
#             if not user_permission:
#                 return False
            
#             permission_exists = user_permission.permission.filter(
#                 feature=feature,
#                 action=action
#             ).exists()
            
#             return permission_exists
#         except Exception:
#             return False
    
#     @action(detail=False, methods=['POST'], url_path='check-multiple-permissions', url_name='check-multiple-permissions')
#     def check_multiple_permissions(self, request):
#         """
#         Check multiple permissions for a user at once.
        
#         Required parameters:
#         - user_id: ID of the user
#         - permissions: List of dictionaries with feature_name/feature_id and action_name
#         """
#         user_id = request.data.get('user_id')
#         permissions_to_check = request.data.get('permissions', [])
        
#         if not user_id or not permissions_to_check:
#             return Response({
#                 'error': 'user_id and permissions list are required'
#             }, status=status.HTTP_400_BAD_REQUEST)
        
#         try:
#             user = get_object_or_404(HRMUser, pk=user_id)
#             results = []
            
#             for perm_check in permissions_to_check:
#                 feature_name = perm_check.get('feature_name')
#                 feature_id = perm_check.get('feature_id')
#                 action_name = perm_check.get('action_name')
                
#                 if not action_name or (not feature_name and not feature_id):
#                     results.append({
#                         'error': 'action_name and either feature_name or feature_id are required',
#                         'request': perm_check
#                     })
#                     continue
                
#                 try:
#                     if feature_id:
#                         feature = Feature.objects.get(pk=feature_id)
#                     else:
#                         feature = Feature.objects.get(name=feature_name)
                    
#                     action = Action.objects.get(name=action_name.lower())
                    
#                     role_permission = self._check_role_permission(user, feature, action)
#                     user_permission = self._check_user_permission(user, feature, action) if not role_permission else False
                    
#                     has_permission = role_permission or user_permission
#                     permission_source = 'role' if role_permission else ('user' if user_permission else None)
                    
#                     results.append({
#                         'feature': feature.name,
#                         'action': action.name,
#                         'has_permission': has_permission,
#                         'permission_source': permission_source
#                     })
                    
#                 except (Feature.DoesNotExist, Action.DoesNotExist) as e:
#                     results.append({
#                         'error': str(e),
#                         'request': perm_check
#                     })
            
#             response_data = {
#                 'user_id': user_id,
#                 'username': user.username,
#                 'permission_results': results
#             }
            
#             self.log_action('READ', changes={
#                 'multiple_permission_check': {
#                     'user_id': user_id,
#                     'checks_count': len(permissions_to_check),
#                     'results_count': len(results)
#                 },
#                 'operation': 'check_multiple_permissions'
#             })
            
#             return Response(response_data, status=status.HTTP_200_OK)
            
#         except HRMUser.DoesNotExist:
#             return Response({'error': 'User not found'}, status=status.HTTP_404_NOT_FOUND)
#         except Exception as e:
#             return Response({'error': f'Error checking permissions: {str(e)}'}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)
    
#     @action(detail=False, methods=['GET'], url_path='user-all-permissions/(?P<user_id>[^/.]+)', url_name='user-all-permissions')
#     def get_user_all_permissions(self, request, user_id=None):
#         """
#         Get all permissions for a user (both from roles and direct assignments).
#         """
#         try:
#             user = get_object_or_404(HRMUser, pk=user_id)
            
#             role_permissions = []
#             user_permissions = []
            
#             # Get role-based permissions
#             user_role = UserRole.objects.filter(user=user).prefetch_related('role').first()
#             if user_role:
#                 for role in user_role.role.all():
#                     role_permission = RolePermission.objects.filter(role=role).prefetch_related('permission__feature', 'permission__action').first()
#                     if role_permission:
#                         for permission in role_permission.permission.all():
#                             for action in permission.action.all():
#                                 role_permissions.append({
#                                     'feature': permission.feature.name,
#                                     'action': action.name,
#                                     'source': 'role',
#                                     'role_name': role.name
#                                 })
            
#             # Get direct user permissions
#             user_permission = UserPermission.objects.filter(user=user).prefetch_related('permission__feature', 'permission__action').first()
#             if user_permission:
#                 for permission in user_permission.permission.all():
#                     for action in permission.action.all():
#                         user_permissions.append({
#                             'feature': permission.feature.name,
#                             'action': action.name,
#                             'source': 'user'
#                         })
            
#             # Combine and deduplicate
#             all_permissions = role_permissions + user_permissions
#             unique_permissions = []
#             seen = set()
            
#             for perm in all_permissions:
#                 key = (perm['feature'], perm['action'])
#                 if key not in seen:
#                     seen.add(key)
#                     unique_permissions.append(perm)
            
#             response_data = {
#                 'user_id': user_id,
#                 'username': user.username,
#                 'total_permissions': len(unique_permissions),
#                 'role_permissions_count': len(role_permissions),
#                 'user_permissions_count': len(user_permissions),
#                 'permissions': unique_permissions
#             }
            
#             # Log the action
#             self.log_action('READ', changes={
#                 'user_id': user_id,
#                 'total_permissions': len(unique_permissions),
#                 'operation': 'get_all_permissions'
#             })
            
#             return Response(response_data, status=status.HTTP_200_OK)
            
#         except HRMUser.DoesNotExist:
#             return Response({'error': 'User not found'}, status=status.HTTP_404_NOT_FOUND)
#         except Exception as e:
#             return Response({'error': f'Error retrieving permissions: {str(e)}'}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)