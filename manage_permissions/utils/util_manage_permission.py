from django.utils import timezone
from authentication.models import HRMUser
from django.db.models import Q,Exists,OuterRef
from django.utils import timezone
from ..models import (
    Feature,Permission,RolePermission,
    UserRole, UserPermission
)


class ManagePermission:

    @staticmethod
    def get_users_with_permission(permissions, company_id=None):
        """
        Everyone who effectively holds any of `permissions`.

        `company_id` narrows to grants that apply in that company; a grant with
        no companies applies everywhere. Scoping deliberately happens here, on
        the grant, rather than by filtering the Permission rows before calling —
        the caller used to do `Permission.filter(company__id=...)`, which
        returned nothing for the 589 definitions that carried no company and so
        silently produced empty approver lists.
        """
        current_time = timezone.now()

        role_company = Q()
        direct_company = Q()
        if company_id:
            role_company = (
                Q(user_roles__role__role_permissions__companies__isnull=True)
                | Q(user_roles__role__role_permissions__companies__id=company_id)
            )
            direct_company = (
                Q(user_permissions_direct__companies__isnull=True)
                | Q(user_permissions_direct__companies__id=company_id)
            )

        # Get all users with permissions through roles
        role_users = HRMUser.objects.filter(
            user_roles__role__role_permissions__permission__in=permissions,
            user_roles__is_active=True,
            user_roles__effective_from__lte=current_time,
        ).filter(
            Q(user_roles__effective_to__isnull=True) |
            Q(user_roles__effective_to__gte=current_time)
        ).filter(role_company).distinct()

        # Get all users with direct GRANT permissions
        grant_users = HRMUser.objects.filter(
            user_permissions_direct__permission__in=permissions,
            user_permissions_direct__permission_type='GRANT',
            user_permissions_direct__is_active=True,
            user_permissions_direct__effective_from__lte=current_time,
        ).filter(
            Q(user_permissions_direct__effective_to__isnull=True) |
            Q(user_permissions_direct__effective_to__gte=current_time)
        ).filter(direct_company).distinct()

        # Get all users with DENY permissions to exclude
        deny_users = HRMUser.objects.filter(
            user_permissions_direct__permission__in=permissions,
            user_permissions_direct__permission_type='DENY',
            user_permissions_direct__is_active=True,
            user_permissions_direct__effective_from__lte=current_time,
        ).filter(
            Q(user_permissions_direct__effective_to__isnull=True) |
            Q(user_permissions_direct__effective_to__gte=current_time)
        ).distinct()

        # Combine role_users and grant_users, then exclude deny_users
        all_users = set(role_users) | set(grant_users)
        final_users = all_users - set(deny_users)

        return final_users

class FeatureUtils:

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
                feature = FeatureUtils.create_feature_bulk(name, label, parent)
                children = val.get('children', [])
                if children:
                    FeatureUtils.recurse_features(children, parent=feature)

        elif isinstance(feature_data, list):
            # List of dicts with key and label
            for item in feature_data:
                name = item.get('key')
                label = item.get('label')
                feature = FeatureUtils.create_feature_bulk(name, label, parent)
                children = item.get('children', [])
                if children:
                    FeatureUtils.recurse_features(children, parent=feature)

class PermissionCheckUtils:

    def _check_user_permission_with_hierarchy(self, user, feature_name, action_name, company_id=None):

        current_time = timezone.now()

        # Company scope lives on the grant, not the Permission definition — see
        # `manage_permission_decorators._check_user_permission_uncached` for why
        # the old `permission__company` form silently matched an unrelated row.
        # Empty `companies` = the grant applies in every company.
        company_filter = Q()
        if company_id:
            company_filter = Q(companies__isnull=True) | Q(companies__id=company_id)

        from ..cache import pair_is_active
        if not pair_is_active(feature_name, action_name):
            return False, {
                'source': 'inactive',
                'reason': 'This permission, its feature or its action is switched off'
            }

        # Single optimized query for direct permissions with proper ordering
        direct_permissions = UserPermission.objects.filter(
            user=user,
            is_active=True,
            effective_from__lte=current_time,
            permission__feature__name=feature_name,
            permission__action__name=action_name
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
                    role__is_active=True,
                    permission__feature__name=feature_name,
                    permission__action__name=action_name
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
                        role__is_active=True,
                        permission__feature__name=feature_name,
                        permission__action__name=action_name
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

        return False, {
            'source': 'none',
            'reason': 'No matching permissions found'
        }

    def _get_user_feature_permissions(self, user, feature_name, company_id=None):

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

    def _get_all_user_permissions_with_hierarchy(self, user):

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
            'permission__action__name',
            'permission__company__name',
            'permission__company__id'
        ).distinct()

        # Process direct permissions
        for data in direct_permission_data:
            if not data['permission__action__name']:
                continue

            source_detail = f"Direct assignment - {data['reason']}" if data['reason'] else "Direct assignment"
            is_auto_generated = (data['permission__permission_name'] and
                            data['permission__permission_name'].startswith('[Auto]'))

            permissions.append({
                'feature': data['permission__feature__name'],
                'action': data['permission__action__name'],
                'company': data['permission__company__name'],
                'company_id': data['permission__company__id'],
                'permission_type': data['permission_type'],
                'source': 'direct',
                'source_detail': source_detail,
                'is_auto_generated': is_auto_generated
            })

        # Role-derived permissions. This was commented out, so the effective
        # view reported only direct grants and hid everything a role conferred.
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
            'role__role_permissions__permission__action__name',
            'role__role_permissions__permission__company__name',
            'role__role_permissions__permission__company__id'
        ).distinct()

        for data in role_permission_data:
            if not data['role__role_permissions__permission__action__name']:
                continue

            permission_name = data['role__role_permissions__permission__permission_name']
            is_auto_generated = bool(permission_name and permission_name.startswith('[Auto]'))

            permissions.append({
                'feature': data['role__role_permissions__permission__feature__name'],
                'action': data['role__role_permissions__permission__action__name'],
                'company': data['role__role_permissions__permission__company__name'],
                'company_id': data['role__role_permissions__permission__company__id'],
                'permission_type': 'GRANT',  # role permissions are always grants
                'source': 'role',
                'source_detail': f"Role: {data['role__name']}",
                'is_auto_generated': is_auto_generated
            })

        return permissions

    def get_effective_permission_map(self, user, company_id=None):
        """
        Everything the user effectively holds, as `{feature: [action, ...]}`.

        This is the shape cross-service callers contract on (ERP's
        `HRMPermissionClient.get_user_permissions` reads `permissions[feature]`
        as a list of action names). `_get_all_user_permissions_with_hierarchy`
        above answers a different question — one row per grant, with source and
        audit detail, for the "why does this person have this" UI — and reads
        the *deprecated* `Permission.company` definition M2M, so it must not be
        reshaped and reused for authorization.

        Semantics match `_check_user_permission_with_hierarchy` asked once per
        pair, and must stay that way:
          * company scope is read off the **grant** (`UserPermission.companies`
            / `RolePermission.companies`); empty means the grant applies in
            every company. Scoping on the Permission definition matched nothing
            for the definitions that carry no company.
          * a direct DENY outranks a grant from any source.
        """
        current_time = timezone.now()

        active = Q(is_active=True, effective_from__lte=current_time) & (
            Q(effective_to__isnull=True) | Q(effective_to__gte=current_time)
        )
        grant_company = Q()
        if company_id:
            grant_company = Q(companies__isnull=True) | Q(companies__id=company_id)

        granted = set()
        denied = set()

        direct_rows = UserPermission.objects.filter(
            active & grant_company, user=user,
        ).values_list(
            'permission__feature__name',
            'permission__action__name',
            'permission_type',
        ).distinct()

        for feature, action_name, permission_type in direct_rows:
            if not feature or not action_name:
                continue
            if permission_type == 'DENY':
                denied.add((feature, action_name))
            else:
                granted.add((feature, action_name))

        # Roles are resolved to their RolePermission rows rather than traversed
        # as `UserRole.role__role_permissions__...`: `UserRole.role` is a M2M, so
        # a company filter and a permission lookup written as separate steps of
        # that traversal can land on two different roles' grants.
        from ..cache import active_role_ids, inactive_pairs
        role_ids = active_role_ids(
            UserRole.objects.filter(active, user=user).values_list('role', flat=True)
        )
        role_rows = RolePermission.objects.filter(
            grant_company, role__in=role_ids,
        ).values_list(
            'permission__feature__name',
            'permission__action__name',
        ).distinct()

        for feature, action_name in role_rows:
            if not feature or not action_name:
                continue
            granted.add((feature, action_name))

        switched_off = {tuple(pair.split(':', 1)) for pair in inactive_pairs()}
        permission_map = {}
        for feature, action_name in sorted(granted - denied - switched_off):
            permission_map.setdefault(feature, []).append(action_name)

        return permission_map

