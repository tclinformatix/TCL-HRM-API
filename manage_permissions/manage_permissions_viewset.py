from rest_framework import viewsets, status, permissions
from rest_framework.decorators import action
from rest_framework.permissions import IsAuthenticated,AllowAny
from rest_framework.response import Response
from django.db import transaction, IntegrityError
from django.db.models import Q, Count, ProtectedError
from django.utils import timezone
from authentication.models import HRMUser

from .models import (
    Feature, Action, Permission, Role, RolePermission,
    UserRole, UserPermission, RoleExtentededPermission, UserExtentededPermission
)
from .serializers import (
    FeatureSerializer,
    ActionSerializer,
    RoleSerializer,
    UserRoleSerializer,
    UserExtentededPermissionSerializer,
    RoleExtentededPermissionSerializer,
    with_role_counts,
)
from business_company.models import Company, CompanyLocation
from system_manager.utils.private_user_data import PrivateUserData
from manage_permissions.manage_permission_decorators import require_permission
from .utils.util_hierarchical_permissions import HierarchicalPermissionMixin
from .utils.util_audit_log import AuditLogMixin
from .utils.util_permission_directory import user_scope_q
from .utils.util_role_management import list_roles, role_delete_impact
from .constants import humanise_action
from .utils.util_manage_permission import FeatureUtils,PermissionCheckUtils
from .matrix_actions import (
    EffectiveAccessMixin, FeatureRegistrySyncMixin, HistoryActionsMixin,
    PermissionDirectoryMixin, PermissionMatrixMixin, RoleMatrixMixin, UserMatrixMixin,
    UserRoleBulkMixin,
)
from .bulk_actions import (
    DefaultPermissionViewSet, PermissionBulkOperationViewSet, RoleBulkAccessMixin,
    UserBulkAccessMixin,
)
from rest_framework.settings import api_settings

from .escalation import escalation_response, role_permissions

from authentication.utils.service_auth import (
    IsServiceOrAuthenticated, IsVerifiedService, ServiceAuthentication, is_service_request,
)



class FeatureViewSet(FeatureRegistrySyncMixin, HistoryActionsMixin, AuditLogMixin, viewsets.ViewSet):
    history_model = Feature
    history_label = 'Feature'

    """
    ViewSet for Feature model providing CRUD operations.
    Manages system features/modules that can have permissions.
    """

    queryset = Feature.objects.all()
    permission_classes = [IsAuthenticated]

    @require_permission(['employee-permissions','role-permissions'],['view'])
    @action(detail=False, methods=['GET'], url_path='fetch-all', url_name='fetch-all')
    def fetch_all_features(self, request):
        """Retrieves all features."""
        features = (
            Feature.objects.all()
            .select_related(
                'parent_feature',
                'parent_feature__parent_feature',
                'parent_feature__parent_feature__parent_feature',
            )
            .annotate(children_count_val=Count('children'))
            .order_by('name')
        )
        features_list = list(features)
        serializer = FeatureSerializer(features_list, many=True)
        self.log_action('READ', changes={'count': len(features_list)})
        return Response(serializer.data, status=status.HTTP_200_OK)

    @action(detail=False, methods=['POST'], url_name='bulk-create', url_path='bulk-create',
            authentication_classes=[ServiceAuthentication], permission_classes=[IsVerifiedService])
    def bulk_create(self, request):
        """
        Ingest the frontend menu tree.

        Was `AllowAny` with no signature check, so any unauthenticated caller
        could rewrite or re-parent the entire feature tree. Now requires a valid
        HMAC service signature (see `manage.py sync_menu_features` for the
        offline equivalent).
        """
        feature_data = request.data
        if feature_data:
            FeatureUtils.recurse_features(feature_data)
        else:
            return Response({'error':'Cannot register feature'},status=status.HTTP_400_BAD_REQUEST)
        return Response({'success':True,'msg':'Features registered successfully'},status=status.HTTP_201_CREATED)

class ActionViewSet(AuditLogMixin, viewsets.ViewSet):
    """
    ViewSet for Action model providing CRUD operations.
    Manages actions that can be performed on features.
    """

    queryset = Action.objects.all()
    permission_classes = [IsAuthenticated]

    @require_permission(['employee-permissions','role-permissions'],['view'])
    @action(detail=False, methods=['GET'], url_path='fetch-all', url_name='fetch-all')
    def fetch_all_actions(self, request):
        """Retrieves all actions."""
        actions = Action.objects.filter(is_active=True).order_by('name')
        serializer = ActionSerializer(actions, many=True)
        self.log_action('READ', changes={'count': actions.count()})
        return Response(serializer.data, status=status.HTTP_200_OK)

class PermissionViewSet(PermissionMatrixMixin, PermissionDirectoryMixin, AuditLogMixin, viewsets.ViewSet):
    """
    ViewSet for Permission model providing CRUD operations.
    Manages specific permissions (feature + actions combination).
    """

    queryset = Permission.objects.all()
    permission_classes = [IsAuthenticated]

class RoleViewSet(HistoryActionsMixin, AuditLogMixin, viewsets.ViewSet):
    history_model = Role
    history_label = 'Role'

    """
    ViewSet for Role model providing CRUD operations.
    Manages user roles with associated permissions.
    """

    queryset = Role.objects.all()
    permission_classes = [IsAuthenticated]

    @require_permission(['employee-role-assign','role-management',
                         'role-permissions'],['view'])
    @action(detail=False, methods=['GET'], url_path='fetch-all', url_name='fetch-all')
    def fetch_all_roles(self, request):
        """
        Roles, alphabetically.

        A plain array of active roles by default (what the role pickers read);
        pass `page`/`page_size` for one page of every role with totals. `search`
        matches name and description in both forms. See `list_roles`.
        """
        return Response(list_roles(request.query_params), status=status.HTTP_200_OK)

    @require_permission(['role-management'],['create'])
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

    @require_permission(['role-management'],['update'])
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

    @require_permission(['role-management'],['delete'])
    @action(detail=True, methods=['GET'], url_path='delete-impact', url_name='delete-impact')
    def delete_impact(self, request, pk=None):
        """Who would lose which permissions if this role were deleted. Writes nothing."""
        role = Role.objects.filter(pk=pk).first()
        if role is None:
            return Response({'error': 'Role not found'}, status=status.HTTP_404_NOT_FOUND)
        return Response(
            role_delete_impact(role, scope=user_scope_q(request)), status=status.HTTP_200_OK,
        )

    @require_permission(['role-management'],['delete'])
    @action(detail=True, methods=['DELETE'], url_path='delete', url_name='delete')
    def delete_role(self, request, pk=None):
        """
        Deletes a role.

        Answers 200 with a body: this used to be a 204 carrying JSON, and a 204
        has no body on the wire, so the browser's `response.json()` threw and a
        delete that had worked was reported as a failure.
        """
        role = Role.objects.filter(pk=pk).first()
        if role is None:
            return Response({'error': 'Role not found', 'code': 'not_found'},
                            status=status.HTTP_404_NOT_FOUND)
        if role.is_system_role:
            return Response({'error': 'System roles cannot be deleted', 'code': 'system_role'},
                            status=status.HTTP_403_FORBIDDEN)

        impact = role_delete_impact(role, member_limit=0)
        role_data = RoleSerializer(role).data
        summary = {
            'members_unassigned': impact['members_count'] + impact['dormant_members_count'],
            'members_affected': impact['affected_count'],
            'permissions_removed': impact['permissions_count'],
        }
        try:
            with transaction.atomic():
                self.log_action('DELETE', role, {**role_data, **summary})
                role.delete()
        except (ProtectedError, IntegrityError):
            return Response({
                'error': 'This role is still referenced by other records and cannot be deleted.',
                'code': 'in_use',
            }, status=status.HTTP_409_CONFLICT)

        return Response({
            'success': True,
            'message': f'Role "{role_data["name"]}" deleted successfully',
            'data': {'role': {'id': role_data['id'], 'name': role_data['name']}, **summary},
        }, status=status.HTTP_200_OK)

    @require_permission(['role-permissions'],['view'])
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

            # A permission now carries exactly one action, so this is a plain
            # column read rather than a separate M2M query.
            actions_query = Permission.objects.filter(
                id__in=permission_ids
            ).values('id', 'action__id', 'action__name', 'action__display_name')

            companies_query = Permission.objects.filter(
                id__in=permission_ids
            ).values(
                'id', 'company__id', 'company__name'
            ).exclude(company__isnull=True).order_by('id', 'company__name')

            # Build efficient lookup dictionaries using defaultdict for better performance
            from collections import defaultdict

            actions_lookup = defaultdict(list)
            for action in actions_query:
                if not action['action__id']:
                    continue
                actions_lookup[action['id']].append({
                    'id': action['action__id'],
                    'name': action['action__name'],
                    'display_name': action['action__display_name'] or humanise_action(action['action__name']),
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


class RolePermissionViewSet(RoleMatrixMixin, RoleBulkAccessMixin, AuditLogMixin, HierarchicalPermissionMixin, viewsets.ViewSet):
    """
    ViewSet for RolePermission model providing CRUD operations.
    Links roles with their permissions.
    """

    queryset = RolePermission.objects.all()
    permission_classes = [IsAuthenticated]

class UserRoleViewSet(UserRoleBulkMixin, HistoryActionsMixin, AuditLogMixin, HierarchicalPermissionMixin, viewsets.ViewSet):
    history_model = HRMUser
    history_label = 'Role Assignment'
    history_by_user = True

    """
    ViewSet for UserRole model providing CRUD operations.
    Assigns roles to users.
    """

    queryset = UserRole.objects.all()
    permission_classes = [IsAuthenticated]

    @require_permission(['employee-role-assign'],['view'])
    @action(detail=False, methods=['GET'], url_path='fetch-all', url_name='fetch-all')
    def fetch_all_user_roles(self, request):
        """Retrieves all user roles."""
        user_roles = UserRole.objects.filter().order_by('-pk','user__username')
        serializer = UserRoleSerializer(user_roles, many=True)
        return Response(serializer.data, status=status.HTTP_200_OK)

    @require_permission(['employee-role-assign'],['view'])
    @action(detail=False, methods=['GET'], url_path='by-user/(?P<user_id>[^/.]+)', url_name='by-user')
    def fetch_user_roles(self, request, user_id=None):
        """Retrieves all roles for a specific user (username, employee id, or pk)."""
        from .matrix_actions import _resolve_user
        user = _resolve_user(user_id)
        if user is None:
            return Response({'error': f'User not found: {user_id}'},
                            status=status.HTTP_404_NOT_FOUND)
        current_time = timezone.now()
        user_roles = UserRole.objects.filter(
            user=user,
            is_active=True,
            effective_from__lte=current_time
        ).filter(
            Q(effective_to__isnull=True) | Q(effective_to__gte=current_time)
        )

        serializer = UserRoleSerializer(user_roles, many=True)
        return Response(serializer.data, status=status.HTTP_200_OK)

    @require_permission(['employee-role-assign'],['update'])
    @action(detail=True, methods=['POST'], url_path='activate', url_name='activate')
    def activate_user_role(self, request, pk=None):
        """Activates a user role assignment."""
        try:
            user_role = UserRole.objects.get(pk=pk)

            with transaction.atomic():
                user_role.is_active = True
                user_role.effective_from = timezone.now()
                user_role.effective_to = None
                user_role.save()

                self.log_action('UPDATE', user_role, {
                    'operation': 'activate',
                    'activated_at': timezone.now().isoformat()
                })

            return Response({
                'message': 'User role activated successfully'
            }, status=status.HTTP_200_OK)

        except UserRole.DoesNotExist:
            return Response({'error': 'User role not found'}, status=status.HTTP_404_NOT_FOUND)

    @require_permission(['employee-role-assign'],['update'])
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


    @require_permission(['employee-role-assign'],['create'])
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

            refused = escalation_response(
                request.user, role_permissions([r.pk for r in roles]), target_user=user,
            )
            if refused:
                return refused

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

    @require_permission(['employee-role-assign'],['delete'])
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


                    self.log_action('UPDATE', user_role, {
                        'user_id': user_id,
                        'removed_role_ids': role_ids,
                        'operation': 'remove_roles_from_user'
                    })

                    if user_role.role.count() == 0:
                        user_role.delete()

                except UserRole.DoesNotExist:
                    return Response({'error': 'User has no role assignments'}, status=status.HTTP_404_NOT_FOUND)

            return Response({
                'message': 'Roles removed successfully'
            }, status=status.HTTP_200_OK)

        except HRMUser.DoesNotExist:
            return Response({'error': 'User not found'}, status=status.HTTP_404_NOT_FOUND)


class UserPermissionViewSet(UserMatrixMixin, UserBulkAccessMixin, HistoryActionsMixin, AuditLogMixin, HierarchicalPermissionMixin, viewsets.ViewSet):
    history_model = HRMUser
    history_label = 'Access'
    history_by_user = True

    """
    ViewSet for UserPermission model providing CRUD operations.
    Direct permission assignments to users (overrides role permissions).
    """

    queryset = UserPermission.objects.all()
    permission_classes = [IsAuthenticated]

class PermissionCheckViewSet(EffectiveAccessMixin, AuditLogMixin, HierarchicalPermissionMixin, viewsets.ViewSet):
    """
    ViewSet for checking user permissions.
    Provides comprehensive permission checking functionality with hierarchical support.
    """
    # Service auth is applied per-action below; interactive endpoints on this
    # viewset still use the default session/JWT authentication.
    permission_classes = [IsAuthenticated]

    @action(detail=False, methods=['POST'], url_path='check-permission', url_name='check-permission',
            authentication_classes=[ServiceAuthentication], permission_classes=[IsVerifiedService])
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
            from .matrix_actions import _resolve_user
            user = _resolve_user(user_id)
            if user is None:
                return Response({'error': f'User not found: {user_id}'},
                                status=status.HTTP_404_NOT_FOUND)
            if user.is_superuser:
                return Response({
                    'user': user.username,
                    'feature': feature_name,
                    'action': action_name,
                    'company_id': company_id,
                    'has_permission': True,
                    'details': {'source': 'superuser', 'reason': 'User is a superuser'}
                }, status=status.HTTP_200_OK)

            from manage_permissions import cache as permission_cache
            if permission_cache.CACHE_ENABLED:
                # ERP asks this for every (user, feature, action, company) it has not
                # cached, and all of them at once after a version bump. Answer from the
                # cached effective set HRM's own decorators use, instead of 3-4
                # joined queries per question.
                has_permission = permission_cache.has_permission(
                    user, feature_name, action_name, company_id
                )
                details = {'source': 'effective_permission_set'}
            else:
                permission_util = PermissionCheckUtils()
                has_permission, details = permission_util._check_user_permission_with_hierarchy(
                    user, feature_name, action_name, company_id
                )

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

    @require_permission(['employee-permissions'],['view'])
    @action(detail=False, methods=['GET'], url_path='user-permissions/(?P<user_id>[^/.]+)', url_name='user-permissions')
    def get_all_user_permissions(self, request, user_id=None):
        """Gets all effective permissions for a user (from roles and direct assignments)."""
        try:
            from authentication.models import HRMUser
            user = HRMUser.objects.get(employee_profile__employee_id=user_id)
            permission_utils = PermissionCheckUtils()
            permissions = permission_utils._get_all_user_permissions_with_hierarchy(user)

            return Response({
                'user': user.username,
                'total_permissions': len(permissions),
                'permissions': permissions
            }, status=status.HTTP_200_OK)

        except HRMUser.DoesNotExist:
            return Response({'error': 'User not found'}, status=status.HTTP_404_NOT_FOUND)

    # @require_permission(['employee-permissions'],['view'])
    @action(detail=False, methods=['POST'], url_path='get-user-companies-locations', url_name='get-user-companies-locations',
            authentication_classes=[ServiceAuthentication], permission_classes=[IsVerifiedService])
    def get_user_allowed_companies_and_locations(self, request, user_id=None):
        try:
            user_id = request.data.get('user_id')
            if not user_id:
                return Response({'error':'User ID is required'},status=status.HTTP_400_BAD_REQUEST)

            company_id_list,location_id_list = PrivateUserData._get_user_company_and_location_by_username(user_id,True)

            return Response({
                'company_ids':company_id_list,
                'location_ids':location_id_list
            }, status=status.HTTP_200_OK)

        except Exception as e:
            return Response({'error': 'User not found'}, status=status.HTTP_404_NOT_FOUND)

    @action(detail=False, methods=['POST'], url_path='bulk-check', url_name='bulk-check',
            authentication_classes=[ServiceAuthentication, *api_settings.DEFAULT_AUTHENTICATION_CLASSES],
            permission_classes=[IsServiceOrAuthenticated])
    def bulk_permission_check(self, request):
        """
        Checks multiple permissions for a user at once with hierarchical support.
        Expected payload: {
            "user_name": "admin" OR "TCL10104",
            "checks": [
                {"feature_name": "feature1", "action_name": "view", "company_id": "uuid"},
                {"feature_name": "feature2", "action_name": "create"}
            ]
        }

        Two kinds of caller, and they are trusted with different subjects. A
        signed sibling service may ask about any named user -- ERP and Nexora
        AI both authorise on behalf of somebody they are serving. A signed-in
        person may ask only about themselves, and `user_name` is *overwritten*
        with their own username rather than checked against it: there is then
        no spelling of the request that asks about a colleague.

        The browser is the second kind, and is by far the busier of the two --
        every gated page in Nexora asks this before it renders.
        """
        user_name = request.data.get('user_name')
        checks = request.data.get('checks', [])

        if not is_service_request(request):
            # The frontend calls this with the user's JWT. It used to be
            # AllowAny and trusted `user_name` from the body, so anyone could
            # read any user's permissions. A logged-in caller only ever gets
            # its own answers.
            user_name = request.user.username


        if not user_name or not checks:
            return Response({
                'error': 'user_name and checks array are required'
            }, status=status.HTTP_400_BAD_REQUEST)

        try:
            from authentication.models import HRMUser
            from manage_permissions import cache as permission_cache
            user = HRMUser.objects.get(username=user_name)
            permission_util = PermissionCheckUtils()
            results = []
            for check in checks:
                feature_name = check.get('feature_name')
                action_name = check.get('action_name')
                company_id = check.get('company_id')

                if feature_name and action_name:
                    if user.is_superuser:
                        has_permission, details = True, {'source': 'superuser'}
                    elif permission_cache.CACHE_ENABLED:
                        # A page asks several of these at once on every load;
                        # answer from the cached effective set (as check-permission
                        # does) instead of 3-4 queries per pair.
                        has_permission = permission_cache.has_permission(
                            user, feature_name, action_name, company_id
                        )
                        details = {'source': 'effective_permission_set'}
                    else:
                        has_permission, details = permission_util._check_user_permission_with_hierarchy(
                            user, feature_name, action_name, company_id
                        )
                    results.append({
                        'feature': feature_name,
                        'action': action_name,
                        'company_id': company_id,
                        'has_permission': has_permission,
                        'details': details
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
            if not request.user.is_superuser:
                # The menu asks about the logged-in user. `user_id` came from
                # the browser's localStorage, so without this any user could
                # read anyone's menu map by editing it.
                user_id = request.user.username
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

            # The menu shows every feature the user holds at least one live,
            # un-denied permission on: the features of the same effective set
            # every authorization check uses, served from its cache. The
            # hand-written queries this replaces ran on every page load and
            # ignored switched-off roles and permissions.
            from manage_permissions import cache as permission_cache
            features_list = sorted({
                pair.split(':', 1)[0] for pair in permission_cache.get_effective_set(user)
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


def _scope_ids(request):
    """
    `(company_ids, location_ids, error_response)` from a data-scope request.

    Ids arrive as strings from the browser and were compared against integer
    primary keys, so the "not found" list named every id that was sent — the
    valid ones included. A repeated id also failed the length check and was
    reported as a company that does not exist. Both lists are returned as
    ordered, de-duplicated integers; anything else is a 400 that says which
    value was wrong.
    """
    cleaned = []
    for key in ('company_ids', 'location_ids'):
        raw = request.data.get(key) or []
        if not isinstance(raw, (list, tuple)):
            return None, None, Response({'error': f'{key} must be a list'},
                                        status=status.HTTP_400_BAD_REQUEST)
        ids = []
        for value in raw:
            try:
                number = int(value)
            except (TypeError, ValueError):
                return None, None, Response(
                    {'error': f'{key} contains a value that is not an id: {value!r}'},
                    status=status.HTTP_400_BAD_REQUEST,
                )
            if number not in ids:
                ids.append(number)
        cleaned.append(ids)
    return cleaned[0], cleaned[1], None


class RoleExtentededPermissionViewSet(AuditLogMixin, viewsets.ViewSet):
    """
    ViewSet for RoleExtentededPermission model providing CRUD operations.
    Manages company and location access scope for roles.
    """

    queryset = RoleExtentededPermission.objects.all()
    permission_classes = [IsAuthenticated]

    @require_permission(['role-permissions'],['view'])
    @action(detail=False, methods=['GET'], url_path='by-role/(?P<role_id>[^/.]+)', url_name='by-role')
    def fetch_by_role(self, request, role_id=None):
        """Retrieves extended permissions for a specific role."""
        try:
            role = Role.objects.get(id=role_id)
            role_extended_permissions = RoleExtentededPermission.objects.filter(
                role=role, is_active=True
            ).select_related('role').prefetch_related('companies', 'locations')

            serializer = RoleExtentededPermissionSerializer(role_extended_permissions, many=True)
            return Response(serializer.data, status=status.HTTP_200_OK)
        except Role.DoesNotExist:
            return Response({'error': 'Role not found'}, status=status.HTTP_404_NOT_FOUND)

    @require_permission(['role-permissions'],['location-permission'])
    @action(detail=False, methods=['POST'], url_path='assign', url_name='assign')
    def assign_companies_locations_to_role(self, request):
        """Assigns companies and locations to a role with optimized handling."""
        # Input validation
        role_id = request.data.get('role_id')
        company_ids, location_ids, invalid = _scope_ids(request)
        if invalid:
            return invalid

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
                # Nothing makes (role) unique, so `get_or_create` raises on a
                # duplicate row. Take the oldest, and switch it back on: the
                # read endpoint only returns active rows, so writing into an
                # inactive one looked like the save had been lost.
                role_extended_permission = RoleExtentededPermission.objects.filter(
                    role=role).order_by('-is_active', 'pk').first()
                created = role_extended_permission is None
                if created:
                    role_extended_permission = RoleExtentededPermission.objects.create(role=role, is_active=True)
                elif not role_extended_permission.is_active:
                    role_extended_permission.is_active = True
                    role_extended_permission.save(update_fields=['is_active', 'updated_at'])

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

    @require_permission(['role-permissions'],['delete'])
    @action(detail=False, methods=['POST'], url_path='remove', url_name='remove')
    def remove_companies_locations_from_role(self, request):
        """Removes companies and locations from a role with optimized handling."""
        # Input validation
        role_id = request.data.get('role_id')
        company_ids, location_ids, invalid = _scope_ids(request)
        if invalid:
            return invalid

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
            role_extended_permission = RoleExtentededPermission.objects.filter(
                role=role, is_active=True).order_by('pk').first()
            if role_extended_permission is None:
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

    @require_permission(['employee-permissions'],['view'])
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
            return Response(serializer.data, status=status.HTTP_200_OK)
        except HRMUser.DoesNotExist:
            return Response({'error': 'User not found'}, status=status.HTTP_404_NOT_FOUND)

    @require_permission(['employee-permissions'],['location-permission'])
    @action(detail=False, methods=['POST'], url_path='assign', url_name='assign')
    def assign_companies_locations_to_user(self, request):
        """Assigns companies and locations to a user with optimized handling."""
        # Input validation
        user_id = request.data.get('user_id')
        company_ids, location_ids, invalid = _scope_ids(request)
        if invalid:
            return invalid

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
                # See the role endpoint: (user) is not unique and the read
                # endpoint hides inactive rows.
                user_extended_permission = UserExtentededPermission.objects.filter(
                    user=user).order_by('-is_active', 'pk').first()
                created = user_extended_permission is None
                if created:
                    user_extended_permission = UserExtentededPermission.objects.create(user=user, is_active=True)
                elif not user_extended_permission.is_active:
                    user_extended_permission.is_active = True
                    user_extended_permission.save(update_fields=['is_active', 'updated_at'])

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

    @require_permission(['restricted'],['view'])
    @action(detail=False, methods=['POST'], url_path='remove', url_name='remove')
    def remove_companies_locations_from_user(self, request):
        """Removes companies and locations from a user with optimized handling."""
        # Input validation
        user_id = request.data.get('user_id')
        company_ids, location_ids, invalid = _scope_ids(request)
        if invalid:
            return invalid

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
            user_extended_permission = UserExtentededPermission.objects.filter(
                user=user, is_active=True).order_by('pk').first()
            if user_extended_permission is None:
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

