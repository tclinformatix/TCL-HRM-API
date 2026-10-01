"""
New endpoints for the rebuilt permission UI, plus the audit-history pair.

These are mixins rather than edits to the 2,500-line viewset module: DRF's
router discovers `@action` methods through the MRO, so mounting them is a
one-word change to each class declaration and the existing file stays put.

Everything here is keyed by (feature, action) names — the frontend never sees a
permission ID again.
"""
import logging

from rest_framework import status
from rest_framework.decorators import action
from rest_framework.response import Response

from audit.utils import get_model_class_history, get_object_audit_history
from authentication.models import HRMUser
from rest_framework.settings import api_settings

from authentication.utils.service_auth import (
    IsServiceOrAuthenticated, IsVerifiedService, ServiceAuthentication, is_service_request,
)
from rest_framework.permissions import AllowAny

from .cache import get_version
from .models import Feature, Role, RolePermission, UserPermission, UserRole
from .manage_permission_decorators import require_permission
from .utils.util_permission_audit import PermissionAuditService
from .utils.util_permission_directory import build_directory
from .utils.util_permission_matrix import (
    apply_role_matrix_diff,
    apply_user_matrix_diff,
    build_matrix,
    effective_access,
    resolve_permissions,
)
from .escalation import escalation_response

logger = logging.getLogger(__name__)


def _resolve_user(identifier):
    """
    Find an HRMUser by username, employee id, or pk.

    The service endpoint used to try `employee_profile_employee_id` — missing the
    `__` separator — which raised FieldError into a bare `except`, silently
    reducing every cross-service lookup to username-only. That made ERP call
    sites passing `user.id` or `user.employee_id` deny unconditionally.
    """
    if identifier in (None, ''):
        return None

    user = HRMUser.objects.filter(username=identifier).first()
    if user is not None:
        return user

    user = HRMUser.objects.filter(employee_profile__employee_id=identifier).first()
    if user is not None:
        return user

    try:
        return HRMUser.objects.filter(pk=int(identifier)).first()
    except (TypeError, ValueError):
        return None


def _int_or_none(value):
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _all_permissions_map():
    """The whole catalogue as `{feature: [action, ...]}` — a superuser's answer."""
    from .models import Permission

    permission_map = {}
    pairs = Permission.objects.filter(is_active=True).values_list(
        'feature__name', 'action__name',
    ).distinct()

    for feature, action_name in pairs:
        if feature and action_name:
            permission_map.setdefault(feature, set()).add(action_name)

    return {feature: sorted(actions) for feature, actions in permission_map.items()}


class HistoryActionsMixin:
    """
    Adds `get-history` / `get-model-history` to a viewset, matching the naming
    used by every ERP module so the frontend's RecordHistoryModal and
    HistoryViewModal work without an adapter.

    Set `history_model` and (optionally) `history_label` on the viewset.
    """

    history_model = None
    history_label = None
    # User-scoped viewsets address history by the person, not by the row: the
    # audit service records `record_id=user.pk`, and a caller only ever has a
    # username/employee id, never a UserPermission or UserRole pk.
    history_by_user = False

    @action(detail=True, methods=['GET'], url_path='get-history', url_name='get-history')
    @require_permission(['role-permissions', 'employee-permissions', 'role-management'], ['audit-view'])
    def get_history(self, request, pk=None):
        model = self.history_model
        if model is None:
            return Response({'error': 'History is not configured for this resource.'},
                            status=status.HTTP_501_NOT_IMPLEMENTED)

        if self.history_by_user:
            instance = _resolve_user(pk)
        else:
            instance = model.objects.filter(pk=pk).first()

        if instance is None:
            return Response({'error': f'{model.__name__} not found'}, status=status.HTTP_404_NOT_FOUND)

        return Response(
            get_object_audit_history(instance, label=self.history_label),
            status=status.HTTP_200_OK,
        )

    @action(detail=False, methods=['GET'], url_path='get-model-history', url_name='get-model-history')
    @require_permission(['role-permissions', 'employee-permissions', 'role-management'], ['audit-view-model'])
    def get_model_history(self, request):
        model = self.history_model
        if model is None:
            return Response({'error': 'History is not configured for this resource.'},
                            status=status.HTTP_501_NOT_IMPLEMENTED)

        return Response(
            get_model_class_history(model, request),
            status=status.HTTP_200_OK,
        )


class PermissionMatrixMixin:
    """`GET permission/matrix/` — the whole grid in one call."""

    @action(detail=False, methods=['GET'], url_path='matrix', url_name='matrix')
    @require_permission(['role-permissions', 'employee-permissions'], ['view'])
    def matrix(self, request):
        scope = request.query_params.get('scope')
        subject_id = request.query_params.get('id')

        if scope not in {'role', 'user'}:
            return Response({'error': "scope must be 'role' or 'user'"},
                            status=status.HTTP_400_BAD_REQUEST)

        if scope == 'user':
            user = _resolve_user(subject_id)
            if user is None:
                return Response({'error': 'User not found'}, status=status.HTTP_404_NOT_FOUND)
            subject_pk = user.pk
        else:
            role = Role.objects.filter(pk=subject_id).first()
            if role is None:
                return Response({'error': 'Role not found'}, status=status.HTTP_404_NOT_FOUND)
            subject_pk = role.pk

        feature_names = request.query_params.getlist('feature') or None

        return Response(
            build_matrix(
                scope=scope,
                subject_id=subject_pk,
                company_id=_int_or_none(request.query_params.get('company_id')),
                search=request.query_params.get('search'),
                feature_names=feature_names,
                compact=str(request.query_params.get('compact', '')).lower() in {'1', 'true', 'yes'},
            ),
            status=status.HTTP_200_OK,
        )


class PermissionDirectoryMixin:
    """
    `GET permission/directory/` and `permission/directory/<employee_id>/`.

    Everything the access-control pages show about people, in a handful of flat
    queries — see `util_permission_directory` for what it replaces.
    """

    @action(detail=False, methods=['GET'], url_path='directory', url_name='directory')
    @require_permission(['employee-permissions', 'role-permissions', 'default-permissions'], ['view'])
    def directory(self, request):
        return Response(build_directory(request), status=status.HTTP_200_OK)

    @action(detail=False, methods=['GET'], url_path=r'directory/(?P<employee_id>[^/]+)',
            url_name='directory-entry')
    @require_permission(['employee-permissions', 'role-permissions', 'default-permissions'], ['view'])
    def directory_entry(self, request, employee_id=None):
        data = build_directory(request, employee_id=employee_id)
        if not data['employees']:
            # Route params are usernames; they equal the employee id in practice,
            # but resolve through the login rather than assume it.
            user = _resolve_user(employee_id)
            if user is not None and user.employee_profile_id and user.employee_profile_id != employee_id:
                data = build_directory(request, employee_id=user.employee_profile_id)
        if not data['employees']:
            return Response({'error': 'Employee not found'}, status=status.HTTP_404_NOT_FOUND)
        return Response({
            'employee': data['employees'][0],
            'default_role_id': data['default_role_id'],
        }, status=status.HTTP_200_OK)

    @action(detail=False, methods=['GET'], url_path='scope-options', url_name='scope-options')
    @require_permission(['employee-permissions', 'role-permissions', 'default-permissions'], ['view'])
    def scope_options(self, request):
        """
        Every company and location a data scope can name, in two queries.

        The Data Scope tab used to read `company/fetch-all` and
        `company-location/fetch-all`. Both are paginated list screens — so only
        the first page of companies was ever offered — and the location one
        refuses to answer without a `company_id`, which failed the whole tab
        with "Company ID is required". They also need `company-location:view`,
        which someone managing access does not necessarily hold.
        """
        from business_company.models import Company, CompanyLocation

        companies = list(Company.objects.order_by('name').values('id', 'name'))
        locations = [
            {
                'id': row['id'],
                'name': row['name'],
                'location_type': row['location_type'],
                'company_id': row['company_id'],
                'company_name': row['company__name'],
            }
            for row in CompanyLocation.objects.order_by('company__name', 'name').values(
                'id', 'name', 'location_type', 'company_id', 'company__name',
            )
        ]
        return Response({'companies': companies, 'locations': locations}, status=status.HTTP_200_OK)


class RoleMatrixMixin:
    """`POST role-permission/set-matrix/` — apply a staged diff in one call."""

    @action(detail=False, methods=['POST'], url_path='set-matrix', url_name='set-matrix')
    @require_permission(['role-permissions'], ['create', 'update'])
    def set_matrix(self, request):
        role = Role.objects.filter(pk=request.data.get('role_id')).first()
        if role is None:
            return Response({'error': 'Role not found'}, status=status.HTTP_404_NOT_FOUND)

        grants = request.data.get('grants') or []
        revokes = request.data.get('revokes') or []
        if not grants and not revokes:
            return Response({'error': 'Nothing to apply: provide grants and/or revokes.'},
                            status=status.HTTP_400_BAD_REQUEST)

        refused = escalation_response(
            request.user, resolve_permissions(grants)[0], target_role_ids=[role.pk],
        )
        if refused:
            return refused

        company_ids = request.data.get('company_ids') or []
        result = apply_role_matrix_diff(
            role, grants, revokes,
            company_ids=company_ids,
            granted_by=request.user if request.user.is_authenticated else None,
        )

        # One readable entry for the whole diff, not N opaque rows.
        PermissionAuditService.log_role_permission_change(
            request, role,
            granted=result['granted'], revoked=result['revoked'],
            companies=list(role.role_extended_permission.none()),
        )

        return Response({
            'success': True,
            'data': {
                'role': {'id': role.pk, 'name': role.name},
                'granted': [p.key for p in result['granted']],
                'revoked': [p.key for p in result['revoked']],
                'not_grantable': result['unknown'],
            },
        }, status=status.HTTP_200_OK)


class UserMatrixMixin:
    """
    `POST user-permission/set-matrix/` and the bulk endpoints.

    `bulk-assign` has been called by the frontend all along and returned 404 —
    it was never implemented.
    """

    @action(detail=False, methods=['POST'], url_path='set-matrix', url_name='set-matrix')
    @require_permission(['employee-permissions'], ['create', 'update'])
    def set_matrix(self, request):
        user = _resolve_user(request.data.get('user_id'))
        if user is None:
            return Response({'error': 'User not found'}, status=status.HTTP_404_NOT_FOUND)

        refused = escalation_response(
            request.user, resolve_permissions(request.data.get('grants') or [])[0], target_user=user,
        )
        if refused:
            return refused

        result = apply_user_matrix_diff(
            user,
            grants=request.data.get('grants') or [],
            revokes=request.data.get('revokes') or [],
            denies=request.data.get('denies') or [],
            undenies=request.data.get('undenies') or [],
            company_ids=request.data.get('company_ids') or [],
            assigned_by=request.user if request.user.is_authenticated else None,
            reason=request.data.get('reason'),
        )

        PermissionAuditService.log_user_permission_change(
            request, user,
            granted=result['granted'], revoked=result['revoked'],
            denied=result['denied'], reason=request.data.get('reason'),
        )

        return Response({
            'success': True,
            'data': {
                'user': {'id': user.pk, 'username': user.username},
                'granted': [p.key for p in result['granted']],
                'revoked': [p.key for p in result['revoked']],
                'denied': [p.key for p in result['denied']],
                'undenied': [p.key for p in result['undenied']],
                'not_grantable': result['unknown'],
            },
        }, status=status.HTTP_200_OK)

    @action(detail=False, methods=['POST'], url_path='bulk-assign', url_name='bulk-assign')
    @require_permission(['employee-permissions'], ['create'])
    def bulk_assign(self, request):
        user_ids = request.data.get('user_ids') or []
        grants = request.data.get('grants') or []
        permission_type = (request.data.get('permission_type') or 'GRANT').upper()
        reason = request.data.get('reason')

        if not user_ids or not grants:
            return Response({'error': 'user_ids and grants are both required.'},
                            status=status.HTTP_400_BAD_REQUEST)

        results, failures = [], []
        for identifier in user_ids:
            user = _resolve_user(identifier)
            if user is None:
                failures.append({'user_id': identifier, 'error': 'User not found'})
                continue

            if permission_type == 'GRANT' and escalation_response(
                request.user, resolve_permissions(grants)[0], target_user=user,
            ):
                failures.append({
                    'user_id': identifier,
                    'error': 'You cannot grant yourself permissions you do not already hold.',
                })
                continue

            outcome = apply_user_matrix_diff(
                user,
                grants=grants if permission_type == 'GRANT' else [],
                revokes=[],
                denies=grants if permission_type == 'DENY' else [],
                assigned_by=request.user if request.user.is_authenticated else None,
                reason=reason,
            )
            PermissionAuditService.log_user_permission_change(
                request, user,
                granted=outcome['granted'], denied=outcome['denied'], reason=reason,
            )
            results.append({
                'user_id': user.pk,
                'username': user.username,
                'applied': [p.key for p in (outcome['granted'] or outcome['denied'])],
            })

        return Response({
            'success': True,
            'assigned_count': len(results),
            'data': results,
            'failures': failures,
        }, status=status.HTTP_200_OK)


class UserRoleBulkMixin:
    """`POST user-role/bulk-assign/` — many users x many roles in one call."""

    @action(detail=False, methods=['POST'], url_path='bulk-assign', url_name='bulk-assign')
    @require_permission(['employee-role-assign'], ['create'])
    def bulk_assign(self, request):
        user_ids = request.data.get('user_ids') or []
        add_role_ids = request.data.get('add_role_ids') or []
        remove_role_ids = request.data.get('remove_role_ids') or []

        if not user_ids or not (add_role_ids or remove_role_ids):
            return Response(
                {'error': 'user_ids and at least one of add_role_ids / remove_role_ids are required.'},
                status=status.HTTP_400_BAD_REQUEST)

        to_add = list(Role.objects.filter(pk__in=add_role_ids))
        to_remove = list(Role.objects.filter(pk__in=remove_role_ids))

        results, failures = [], []
        for identifier in user_ids:
            user = _resolve_user(identifier)
            if user is None:
                failures.append({'user_id': identifier, 'error': 'User not found'})
                continue

            user_role, _ = UserRole.objects.get_or_create(
                user=user,
                defaults={'assigned_by': request.user if request.user.is_authenticated else None},
            )
            if to_add:
                user_role.role.add(*to_add)
            if to_remove:
                user_role.role.remove(*to_remove)

            PermissionAuditService.log_role_assignment(
                request, user, roles_added=to_add, roles_removed=to_remove,
            )
            results.append({
                'user_id': user.pk,
                'username': user.username,
                'roles': list(user_role.role.values_list('name', flat=True)),
            })

        return Response({
            'success': True,
            'updated_count': len(results),
            'data': results,
            'failures': failures,
        }, status=status.HTTP_200_OK)


class EffectiveAccessMixin:
    """
    Read-only answers to "what does this person have, and why", plus the
    service-facing helpers ERP calls.
    """

    @action(detail=False, methods=['GET'], url_path=r'effective/(?P<user_id>[^/.]+)',
            url_name='effective')
    @require_permission(['employee-permissions'], ['view'])
    def effective(self, request, user_id=None):
        user = _resolve_user(user_id)
        if user is None:
            return Response({'error': 'User not found'}, status=status.HTTP_404_NOT_FOUND)

        return Response(
            effective_access(user, _int_or_none(request.query_params.get('company_id'))),
            status=status.HTTP_200_OK,
        )

    @action(detail=False, methods=['GET', 'POST'],
            url_path='(?:get-)?users-with-permission',
            url_name='users-with-permission',
            authentication_classes=[ServiceAuthentication], permission_classes=[IsVerifiedService])
    def users_with_permission(self, request):
        """
        Who holds a given permission — used for approver notification lists.

        The logic has always existed in `ManagePermission.get_users_with_permission`;
        the route was simply never registered, so ERP's client 404'd and silently
        returned an empty list.
        """
        from .models import Permission
        from .utils.util_manage_permission import ManagePermission

        source = request.data if request.method == 'POST' else request.query_params
        feature = source.get('feature') or source.get('feature_name')
        action_name = source.get('action') or source.get('action_name')
        company_id = _int_or_none(source.get('company_id'))

        if not feature or not action_name:
            return Response({'error': 'feature and action are required.'},
                            status=status.HTTP_400_BAD_REQUEST)

        permissions = Permission.objects.filter(
            feature__name=feature, action__name=action_name,
        )

        # Company scope is applied to the GRANT inside the helper, not to the
        # Permission rows here — filtering definitions by `company__id` matched
        # nothing whenever the permission carried no company, which silently
        # returned an empty approver list to ERP.
        users = ManagePermission.get_users_with_permission(permissions, company_id=company_id)
        return Response({
            'feature': feature,
            'action': action_name,
            'company_id': company_id,
            'user_ids': [u.pk for u in users],
            'usernames': [u.username for u in users],
        }, status=status.HTTP_200_OK)

    @action(detail=False, methods=['GET', 'POST'],
            url_path='(?:get-)?user-permissions',
            url_name='service-user-permissions',
            authentication_classes=[ServiceAuthentication], permission_classes=[IsVerifiedService])
    def service_user_permissions(self, request):
        """
        Everything a user holds, as `{feature: [action, ...]}`.

        ERP's `HRMPermissionClient.get_user_permissions` has always POSTed to
        `permission-check/get-user-permissions/`, and that route was never
        registered: the only `user-permissions` route is the interactive
        `user-permissions/<user_id>/`, a GET behind session auth and
        `require_permission`. So every call 404'd, nothing was ever written to
        ERP's cache, and each request logged "HRM unavailable and no cache" and
        degraded the caller to an empty permission set. Same failure, and the
        same fix, as `users-with-permission` above.

        The optional `get-` prefix keeps both spellings live, so this answers
        the client as it is deployed today without a lockstep release.
        """
        from .utils.util_manage_permission import PermissionCheckUtils

        source = request.data if request.method == 'POST' else request.query_params
        user_id = source.get('user_id')

        user = _resolve_user(user_id)
        if user is None:
            return Response({'error': f'User not found: {user_id}'},
                            status=status.HTTP_404_NOT_FOUND)

        raw_company = source.get('company_id')
        company_id = _int_or_none(raw_company)
        if raw_company not in (None, '') and company_id is None:
            # Refuse rather than fall back to an unscoped answer: callers
            # address companies by their own local ids, and quietly dropping one
            # we cannot read would return every company's permissions as though
            # they were this company's.
            return Response(
                {'error': f'company_id must be an HRM company id; got {raw_company!r}.'},
                status=status.HTTP_400_BAD_REQUEST,
            )

        if user.is_superuser:
            # Consistent with `check-permission`, which answers True for a
            # superuser without consulting any grant.
            permissions = _all_permissions_map()
        else:
            permissions = PermissionCheckUtils().get_effective_permission_map(user, company_id)

        return Response({
            'user': user.username,
            'is_superuser': user.is_superuser,
            'company_id': company_id,
            'total_permissions': sum(len(actions) for actions in permissions.values()),
            'permissions': permissions,
        }, status=status.HTTP_200_OK)

    @action(detail=False, methods=['GET', 'POST'],
            url_path='access-snapshot', url_name='access-snapshot',
            authentication_classes=[ServiceAuthentication], permission_classes=[IsVerifiedService])
    def access_snapshot(self, request):
        """
        One answer to "what may this person do, and which data may they see".

        Built for Nexora AI, which has to decide *before* a model is prompted
        which of its abilities to offer someone and which locations an answer
        may cover. That decision needs three things at once, and until now they
        were three round trips: the permission map (`user-permissions`), the
        companies and locations the person may read (`get-user-companies-
        locations`, ids only) and the permission version (`version`). An agent
        turn cannot afford three sequential calls to HRM while somebody watches
        a cursor blink, and two of the three would have been cached against
        different keys and could disagree.

        The locations come back **with names**, which the id-only endpoint does
        not give. That is not cosmetic: the assistant has to be able to say
        "across Gazipur and Savar, the two sites you have access to" rather than
        "across locations 3 and 7", and resolving those names through
        `business_company` needs a permission most employees do not hold.

        `version` is HRM's global permission version. The caller embeds it in
        its cache key, so any grant or revocation anywhere retires every cached
        snapshot in the mesh within seconds rather than at the end of a TTL.

        Service-signed, and about one named user — the same trust boundary as
        `user-permissions` beside it. It grants nothing; it only reports.
        """
        from system_manager.utils.private_user_data import PrivateUserData
        from .utils.util_manage_permission import PermissionCheckUtils

        source = request.data if request.method == 'POST' else request.query_params
        user_id = source.get('user_id')

        user = _resolve_user(user_id)
        if user is None:
            return Response({'error': f'User not found: {user_id}'},
                            status=status.HTTP_404_NOT_FOUND)

        raw_company = source.get('company_id')
        company_id = _int_or_none(raw_company)
        if raw_company not in (None, '') and company_id is None:
            # Same refusal as `service_user_permissions`: an unreadable
            # company_id must not silently widen the answer to every company.
            return Response(
                {'error': f'company_id must be an HRM company id; got {raw_company!r}.'},
                status=status.HTTP_400_BAD_REQUEST,
            )

        if user.is_superuser:
            permissions = _all_permissions_map()
        else:
            permissions = PermissionCheckUtils().get_effective_permission_map(user, company_id)

        # Resolved by username rather than by the user object, because that is
        # the one path in `PrivateUserData` that does not need a request — and
        # it is the same path the attendance sync and the payroll filters use,
        # so the assistant's idea of "locations you may see" is by construction
        # the same one the rest of HRM enforces.
        companies, locations = PrivateUserData._get_user_company_and_location_by_username(
            user.username
        )

        return Response({
            'user': user.username,
            'user_id': str(user.pk),
            'employee_id': getattr(getattr(user, 'employee_profile', None), 'employee_id', None),
            'is_superuser': user.is_superuser,
            'company_id': company_id,
            'permissions': permissions,
            'total_permissions': sum(len(actions) for actions in permissions.values()),
            'companies': [
                {'id': company.pk, 'name': company.name}
                for company in companies
            ],
            'locations': [
                {
                    'id': location.pk,
                    'name': location.name,
                    'company_id': location.company_id,
                }
                for location in locations
            ],
            'version': get_version(),
        }, status=status.HTTP_200_OK)

    @action(detail=False, methods=['GET', 'POST'], url_path='version', url_name='version',
            authentication_classes=[ServiceAuthentication, *api_settings.DEFAULT_AUTHENTICATION_CLASSES],
            permission_classes=[IsServiceOrAuthenticated])
    def permission_version(self, request):
        """
        Global permission version, for cross-service cache invalidation.

        The frontend polls it too (with the user's JWT), and refetches its
        permission caches when the number moves.

        ERP embeds this in its own cache keys, so any change here retires its
        cache within seconds instead of the previous 5-60 minutes.
        """
        return Response({'version': get_version()}, status=status.HTTP_200_OK)

    @action(detail=False, methods=['GET'], url_path='access-log', url_name='access-log')
    @require_permission(['role-permissions', 'employee-permissions'], ['audit-view-model'])
    def access_log(self, request):
        """Filterable audit feed across the whole access-control module."""
        from audit.models import CRUDLog
        from audit.utils import _format_log_entry

        queryset = CRUDLog.objects.filter(
            model_name__in=['Role', 'Feature', 'UserRole', 'UserPermission',
                            'HRMUser', 'Permission', 'RolePermission', 'PermissionBulkOperation'],
            action__in=['GRANT', 'REVOKE', 'DENY', 'ASSIGN', 'UNASSIGN', 'SYNC'],
        ).select_related('user')

        actor = request.query_params.get('actor')
        if actor:
            queryset = queryset.filter(user_display_name__icontains=actor)

        action_filter = request.query_params.get('action')
        if action_filter:
            queryset = queryset.filter(action=action_filter.upper())

        search = request.query_params.get('search')
        if search:
            queryset = queryset.filter(operation__icontains=search)

        start_date = request.query_params.get('start_date')
        if start_date:
            queryset = queryset.filter(timestamp__gte=start_date)
        end_date = request.query_params.get('end_date')
        if end_date:
            queryset = queryset.filter(timestamp__lte=end_date)

        total = queryset.count()
        page = max(1, _int_or_none(request.query_params.get('page')) or 1)
        page_size = min(200, _int_or_none(request.query_params.get('page_size')) or 25)
        offset = (page - 1) * page_size

        entries = [
            _format_log_entry(log, log.model_name)
            for log in queryset.order_by('-timestamp')[offset:offset + page_size]
        ]

        return Response({
            'count': total,
            'page': page,
            'page_size': page_size,
            'results': entries,
        }, status=status.HTTP_200_OK)


class FeatureRegistrySyncMixin:
    """
    `POST feature/sync-registry/` — another service declaring its features.

    Without this, a feature only existed if it happened to be a key in the HRM
    frontend's menu file, so every ERP feature name was an orphan whose
    decorators denied unconditionally.
    """

    @action(detail=False, methods=['POST'], url_path='sync-registry', url_name='sync-registry',
            authentication_classes=[ServiceAuthentication], permission_classes=[IsVerifiedService])
    def sync_registry(self, request):
        from .constants import humanise_action
        from .models import Action, Permission

        service = (request.data.get('service') or '').strip()
        features = request.data.get('features') or {}

        if not service:
            return Response({'error': 'service is required.'}, status=status.HTTP_400_BAD_REQUEST)
        if not isinstance(features, dict) or not features:
            return Response({'error': 'features must be a non-empty object.'},
                            status=status.HTTP_400_BAD_REQUEST)

        # Remember what this service says it requires, so a later reconcile can
        # still see its verbs when the service is unreachable — and so drift
        # analysis stops reporting them as "unused" and offering to prune them.
        from .models import RegistrySnapshot
        from .sources import remember
        remember(service, request.data, RegistrySnapshot.PUSH)

        # Each service's features hang off a root of their own, so they are
        # visibly separate from the HRM menu tree in the matrix UI.
        root, _ = Feature.objects.get_or_create(
            name=service,
            defaults={'description': service.upper(), 'source': service},
        )

        created_features, created_actions, created_permissions = [], [], []

        for feature_name, spec in features.items():
            if not feature_name or feature_name == service:
                continue
            feature, feature_created = Feature.objects.get_or_create(
                name=feature_name,
                defaults={
                    'description': feature_name.replace('-', ' ').replace('_', ' ').title(),
                    'parent_feature': root,
                    'source': service,
                },
            )
            if feature_created:
                created_features.append(feature_name)

            for action_name in (spec or {}).get('actions', []):
                action_row, action_created = Action.objects.get_or_create(
                    name=action_name, defaults={'display_name': humanise_action(action_name)},
                )
                if action_created:
                    created_actions.append(action_name)

                _, permission_created = Permission.objects.get_or_create(
                    feature=feature, action=action_row,
                    defaults={'permission_name': f"{feature.name}:{action_row.name}"},
                )
                if permission_created:
                    created_permissions.append(f"{feature.name}:{action_row.name}")

        PermissionAuditService.log_registry_sync(
            request, source=f"sync-registry:{service}",
            created_features=created_features,
            created_actions=created_actions,
            created_permissions=created_permissions,
        )

        return Response({
            'success': True,
            'service': service,
            'features_created': len(created_features),
            'actions_created': len(created_actions),
            'permissions_created': len(created_permissions),
        }, status=status.HTTP_200_OK)
