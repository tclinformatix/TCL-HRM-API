"""
Bulk access endpoints: grant-all / revoke-all for employees and roles, the
operations log with Undo, and the default-permissions surface.

Mixins and two small viewsets rather than edits to the 2,600-line viewset
module — the same arrangement as `matrix_actions.py`.

Every write endpoint here follows one contract:
  * `dry_run: true` returns the impact and writes nothing; the UI shows it
    before anyone confirms.
  * Targeting everyone requires `confirm_text` to equal the operation's
    phrase. It is checked here, not only in the browser.
  * The write is recorded as a `PermissionBulkOperation` that Undo restores.
"""
import logging

from rest_framework import status, viewsets
from rest_framework.decorators import action
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from audit.utils import get_actor_display_name

from .manage_permission_decorators import check_user_permission, require_permission
from .models import PermissionBulkOperation
from .utils.util_audit_log import AuditLogMixin
from .utils.util_bulk_permissions import (
    BulkOperationError,
    confirmation_phrase,
    grant_all_to_roles,
    grant_all_to_users,
    preview_role_operation,
    preview_user_operation,
    record_operation,
    resolve_target_roles,
    resolve_target_users,
    revoke_all_from_roles,
    revoke_all_from_users,
    undo_operation,
)
from .utils.util_default_permissions import (
    apply_defaults,
    default_coverage,
    employees_missing_default,
    get_default_role,
)
from .utils.util_permission_audit import PermissionAuditService
from .utils.util_permission_directory import user_scope_q
from .escalation import escalation_response
from .utils.util_permission_matrix import apply_role_matrix_diff, build_matrix, resolve_permissions

logger = logging.getLogger(__name__)

DEFAULT_OPERATIONS = (PermissionBulkOperation.APPLY_DEFAULTS, PermissionBulkOperation.SEED_DEFAULTS)


def _truthy(value, default=False):
    if value is None:
        return default
    if isinstance(value, bool):
        return value
    return str(value).strip().lower() in {'1', 'true', 'yes', 'on'}


def _int_or_none(value):
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _error(error):
    return Response({'error': error.message, **error.details}, status=error.status)


def _user_name(user):
    profile = getattr(user, 'employee_profile', None)
    if profile is not None:
        full_name = ' '.join(filter(None, [profile.employee_first_name, profile.employee_last_name]))
        if full_name:
            return full_name
    return user.username


def _user_subjects(users, limit=25):
    return [{'id': user.username, 'name': _user_name(user)} for user in users[:limit]]


def _role_subjects(roles, limit=25):
    return [{'id': role.pk, 'name': role.name, 'is_system_role': role.is_system_role} for role in roles[:limit]]


def _require_confirmation(request, operation, target_all):
    phrase = confirmation_phrase(operation, target_all)
    if phrase and (request.data.get('confirm_text') or '').strip() != phrase:
        raise BulkOperationError(
            f'Type "{phrase}" to confirm a change that targets everyone.',
            details={'confirmation_phrase': phrase},
        )


def serialize_operation(operation):
    summary = dict(operation.summary or {})
    skipped = summary.pop('skipped', []) or []
    return {
        'id': operation.pk,
        'operation': operation.operation,
        'operation_label': operation.get_operation_display(),
        'target_type': operation.target_type,
        'target_all': operation.target_all,
        'options': operation.options or {},
        'summary': summary,
        'skipped_count': len(skipped),
        'skipped': skipped[:50],
        'reason': operation.reason,
        'performed_by': get_actor_display_name(operation.performed_by) if operation.performed_by_id else None,
        'created_at': operation.created_at,
        'undone_at': operation.undone_at,
        'undone_by': get_actor_display_name(operation.undone_by) if operation.undone_by_id else None,
        'undo_of': operation.undo_of_id,
        'can_undo': operation.undone_at is None,
    }


def _may_undo(user, operation):
    """Undo needs the same capability the original operation needed."""
    if user.is_superuser:
        return True

    kind = operation.operation
    if kind == PermissionBulkOperation.UNDO:
        kind = (operation.options or {}).get('undid_operation')

    if kind in DEFAULT_OPERATIONS:
        feature, action_name = 'default-permissions', 'update'
    else:
        feature = 'employee-permissions' if operation.target_type == PermissionBulkOperation.TARGET_USER \
            else 'role-permissions'
        action_name = 'grant-all' if kind == PermissionBulkOperation.GRANT_ALL else 'revoke-all'

    profile = getattr(user, 'employee_profile', None)
    company_id = getattr(getattr(profile, 'employee_company', None), 'id', None)
    return check_user_permission(user, feature, action_name, company_id)


def _paginated_operations(request, queryset):
    target_type = (request.query_params.get('target_type') or '').upper()
    if target_type:
        queryset = queryset.filter(target_type=target_type)

    total = queryset.count()
    page = max(1, _int_or_none(request.query_params.get('page')) or 1)
    page_size = min(100, _int_or_none(request.query_params.get('page_size')) or 10)
    offset = (page - 1) * page_size

    # The snapshot can hold every employee's grants; the list never needs it.
    rows = (
        queryset.defer('snapshot').select_related('performed_by', 'undone_by')
        .order_by('-created_at')[offset:offset + page_size]
    )
    return Response({
        'count': total,
        'page': page,
        'page_size': page_size,
        'results': [serialize_operation(row) for row in rows],
    }, status=status.HTTP_200_OK)


def _undo(request, pk):
    operation = PermissionBulkOperation.objects.filter(pk=pk).first()
    if operation is None:
        return Response({'error': 'Operation not found'}, status=status.HTTP_404_NOT_FOUND)
    if not _may_undo(request.user, operation):
        return Response({
            'error': 'Permission denied',
            'detail': 'Undoing this operation needs the same permission that performed it.',
        }, status=status.HTTP_403_FORBIDDEN)

    try:
        undo_row = undo_operation(operation, actor=request.user, force=_truthy(request.data.get('force')))
    except BulkOperationError as error:
        return _error(error)

    PermissionAuditService.log_bulk_operation(request, undo_row)
    return Response({'success': True, 'data': serialize_operation(undo_row)}, status=status.HTTP_200_OK)


class UserBulkAccessMixin:
    """`POST user-permission/grant-all/` and `user-permission/revoke-all/`."""

    @action(detail=False, methods=['POST'], url_path='grant-all', url_name='grant-all')
    @require_permission(['employee-permissions'], ['grant-all'])
    def grant_all(self, request):
        return self._run_user_bulk(request, PermissionBulkOperation.GRANT_ALL)

    @action(detail=False, methods=['POST'], url_path='revoke-all', url_name='revoke-all')
    @require_permission(['employee-permissions'], ['revoke-all'])
    def revoke_all(self, request):
        return self._run_user_bulk(request, PermissionBulkOperation.REVOKE_ALL)

    def _run_user_bulk(self, request, operation):
        all_employees = _truthy(request.data.get('all_employees'))
        user_ids = request.data.get('user_ids') or []
        raw_options = request.data.get('options') or {}
        reason = (request.data.get('reason') or '').strip()
        is_revoke = operation == PermissionBulkOperation.REVOKE_ALL

        if not all_employees and not user_ids:
            return Response({'error': 'Select at least one employee, or target all employees.'},
                            status=status.HTTP_400_BAD_REQUEST)

        if is_revoke:
            options = {
                'include_roles': _truthy(raw_options.get('include_roles'), default=True),
                'include_defaults': _truthy(raw_options.get('include_defaults')),
            }
        else:
            options = {'lift_denies': _truthy(raw_options.get('lift_denies'))}

        users, skipped = resolve_target_users(
            user_ids=user_ids,
            all_employees=all_employees,
            actor=request.user,
            # Revoking must never lock the person doing it out of this screen,
            # and granting everything must never reach the person doing it
            # (unless a superuser, who holds everything already).
            exclude_actor=is_revoke or not request.user.is_superuser,
            scope=user_scope_q(request),
        )

        if _truthy(request.data.get('dry_run')):
            return Response({
                'success': True,
                'dry_run': True,
                'operation': operation,
                'target_all': all_employees,
                'confirmation_phrase': confirmation_phrase(operation, all_employees),
                'reason_required': is_revoke,
                'impact': preview_user_operation(operation, users, options),
                'subjects': _user_subjects(users),
                'skipped': skipped[:50],
                'skipped_count': len(skipped),
            }, status=status.HTTP_200_OK)

        try:
            if not users:
                raise BulkOperationError('None of the selected employees can be changed.',
                                         details={'skipped': skipped[:50]})
            if is_revoke and not reason:
                raise BulkOperationError('A reason is required to revoke access.')
            _require_confirmation(request, operation, all_employees)

            if is_revoke:
                def write(subjects):
                    return revoke_all_from_users(
                        subjects,
                        include_roles=options['include_roles'],
                        include_defaults=options['include_defaults'],
                    )
            else:
                def write(subjects):
                    return grant_all_to_users(
                        subjects, lift_denies=options['lift_denies'],
                        assigned_by=request.user, reason=reason or None,
                    )

            operation_row = record_operation(
                operation, PermissionBulkOperation.TARGET_USER, users, write,
                skipped=skipped, options=options, actor=request.user,
                reason=reason, target_all=all_employees,
            )
        except BulkOperationError as error:
            return _error(error)

        PermissionAuditService.log_bulk_operation(request, operation_row)
        return Response({'success': True, 'data': serialize_operation(operation_row)},
                        status=status.HTTP_200_OK)


class RoleBulkAccessMixin:
    """`POST role-permission/grant-all/` and `role-permission/revoke-all/`."""

    @action(detail=False, methods=['POST'], url_path='grant-all', url_name='grant-all')
    @require_permission(['role-permissions'], ['grant-all'])
    def grant_all(self, request):
        return self._run_role_bulk(request, PermissionBulkOperation.GRANT_ALL)

    @action(detail=False, methods=['POST'], url_path='revoke-all', url_name='revoke-all')
    @require_permission(['role-permissions'], ['revoke-all'])
    def revoke_all(self, request):
        return self._run_role_bulk(request, PermissionBulkOperation.REVOKE_ALL)

    def _run_role_bulk(self, request, operation):
        all_roles = _truthy(request.data.get('all_roles'))
        role_ids = request.data.get('role_ids') or []
        raw_options = request.data.get('options') or {}
        reason = (request.data.get('reason') or '').strip()
        is_revoke = operation == PermissionBulkOperation.REVOKE_ALL

        if not all_roles and not role_ids:
            return Response({'error': 'Select at least one role, or target all roles.'},
                            status=status.HTTP_400_BAD_REQUEST)

        options = {'include_system_roles': _truthy(raw_options.get('include_system_roles'))}
        roles, skipped = resolve_target_roles(
            role_ids=role_ids, all_roles=all_roles,
            include_system_roles=options['include_system_roles'],
        )

        if not is_revoke and not request.user.is_superuser:
            from .escalation import _active_role_ids
            own = _active_role_ids(request.user)
            own_targets = [role.name for role in roles if str(role.pk) in own]
            if own_targets:
                return Response({
                    'error': 'You cannot grant every permission to a role you hold.',
                    'roles': own_targets,
                }, status=status.HTTP_403_FORBIDDEN)

        if _truthy(request.data.get('dry_run')):
            return Response({
                'success': True,
                'dry_run': True,
                'operation': operation,
                'target_all': all_roles,
                'confirmation_phrase': confirmation_phrase(operation, all_roles),
                'reason_required': is_revoke,
                'impact': preview_role_operation(operation, roles),
                'subjects': _role_subjects(roles),
                'skipped': skipped[:50],
                'skipped_count': len(skipped),
            }, status=status.HTTP_200_OK)

        try:
            if not roles:
                raise BulkOperationError('None of the selected roles can be changed.',
                                         details={'skipped': skipped[:50]})
            if is_revoke and not reason:
                raise BulkOperationError('A reason is required to revoke access.')
            _require_confirmation(request, operation, all_roles)

            if is_revoke:
                write = revoke_all_from_roles
            else:
                def write(subjects):
                    return grant_all_to_roles(subjects, granted_by=request.user)

            operation_row = record_operation(
                operation, PermissionBulkOperation.TARGET_ROLE, roles, write,
                skipped=skipped, options=options, actor=request.user,
                reason=reason, target_all=all_roles,
            )
        except BulkOperationError as error:
            return _error(error)

        PermissionAuditService.log_bulk_operation(request, operation_row)
        return Response({'success': True, 'data': serialize_operation(operation_row)},
                        status=status.HTTP_200_OK)


class PermissionBulkOperationViewSet(AuditLogMixin, viewsets.ViewSet):
    """`bulk-operation/fetch-all/` and `bulk-operation/<id>/undo/`."""

    permission_classes = [IsAuthenticated]

    @action(detail=False, methods=['GET'], url_path='fetch-all', url_name='fetch-all')
    @require_permission(['employee-permissions', 'role-permissions'], ['grant-all', 'revoke-all'])
    def fetch_all(self, request):
        return _paginated_operations(request, PermissionBulkOperation.objects.all())

    @action(detail=True, methods=['POST'], url_path='undo', url_name='undo')
    @require_permission(['employee-permissions', 'role-permissions'], ['grant-all', 'revoke-all'])
    def undo(self, request, pk=None):
        return _undo(request, pk)


class DefaultPermissionViewSet(AuditLogMixin, viewsets.ViewSet):
    """
    The default employee role, managed as its own surface.

    Someone who curates defaults should not need `role-permissions` over every
    role in the system, so the grid read/write is exposed here under
    `default-permissions` and pinned to the default role.
    """

    permission_classes = [IsAuthenticated]

    def _role_or_error(self):
        role = get_default_role()
        if role is None:
            return None, Response(
                {'error': 'The default employee role does not exist yet. '
                          'Run `manage.py seed_default_permissions --apply`.'},
                status=status.HTTP_409_CONFLICT,
            )
        return role, None

    @action(detail=False, methods=['GET'], url_path='summary', url_name='summary')
    @require_permission(['default-permissions'], ['view'])
    def summary(self, request):
        return Response(default_coverage(scope=user_scope_q(request)), status=status.HTTP_200_OK)

    @action(detail=False, methods=['GET'], url_path='matrix', url_name='matrix')
    @require_permission(['default-permissions'], ['view'])
    def matrix(self, request):
        role, error = self._role_or_error()
        if error:
            return error
        return Response(
            build_matrix(
                scope='role',
                subject_id=role.pk,
                search=request.query_params.get('search'),
                compact=_truthy(request.query_params.get('compact')),
            ),
            status=status.HTTP_200_OK,
        )

    @action(detail=False, methods=['POST'], url_path='set-matrix', url_name='set-matrix')
    @require_permission(['default-permissions'], ['update'])
    def set_matrix(self, request):
        role, error = self._role_or_error()
        if error:
            return error

        grants = request.data.get('grants') or []
        revokes = request.data.get('revokes') or []
        if not grants and not revokes:
            return Response({'error': 'Nothing to apply: provide grants and/or revokes.'},
                            status=status.HTTP_400_BAD_REQUEST)

        # Every employee holds the default role, the editor included.
        refused = escalation_response(
            request.user, resolve_permissions(grants)[0], target_role_ids=[role.pk],
        )
        if refused:
            return refused

        result = apply_role_matrix_diff(role, grants, revokes, granted_by=request.user)
        PermissionAuditService.log_role_permission_change(
            request, role, granted=result['granted'], revoked=result['revoked'],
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

    @action(detail=False, methods=['POST'], url_path='apply', url_name='apply')
    @require_permission(['default-permissions'], ['update'])
    def apply(self, request):
        role, error = self._role_or_error()
        if error:
            return error

        missing_only = _truthy(request.data.get('missing_only'))
        all_employees = _truthy(request.data.get('all_employees'))
        user_ids = request.data.get('user_ids') or []
        reason = (request.data.get('reason') or '').strip()
        scope = user_scope_q(request)

        if missing_only:
            users = list(employees_missing_default(role, scope).select_related('employee_profile').order_by('username'))
            skipped = []
        elif all_employees or user_ids:
            users, skipped = resolve_target_users(
                user_ids=user_ids, all_employees=all_employees, actor=request.user, scope=scope,
            )
        else:
            return Response({'error': 'Choose missing_only, all_employees or user_ids.'},
                            status=status.HTTP_400_BAD_REQUEST)

        if _truthy(request.data.get('dry_run')):
            return Response({
                'success': True,
                'dry_run': True,
                'impact': {'subjects': len(users)},
                'subjects': _user_subjects(users),
                'skipped': skipped[:50],
                'skipped_count': len(skipped),
            }, status=status.HTTP_200_OK)

        if not users:
            return Response({'error': 'Everyone selected already holds the default permissions.'},
                            status=status.HTTP_400_BAD_REQUEST)

        try:
            operation_row = apply_defaults(
                users, actor=request.user, target_all=missing_only or all_employees,
                skipped=skipped, reason=reason or None,
            )
        except BulkOperationError as bulk_error:
            return _error(bulk_error)

        PermissionAuditService.log_bulk_operation(request, operation_row)
        return Response({'success': True, 'data': serialize_operation(operation_row)},
                        status=status.HTTP_200_OK)

    @action(detail=False, methods=['GET'], url_path='operations', url_name='operations')
    @require_permission(['default-permissions'], ['view'])
    def operations(self, request):
        queryset = PermissionBulkOperation.objects.filter(operation__in=DEFAULT_OPERATIONS) | \
            PermissionBulkOperation.objects.filter(undo_of__operation__in=DEFAULT_OPERATIONS)
        return _paginated_operations(request, queryset)

    @action(detail=True, methods=['POST'], url_path='undo', url_name='undo')
    @require_permission(['default-permissions'], ['update'])
    def undo(self, request, pk=None):
        operation = PermissionBulkOperation.objects.filter(pk=pk).select_related('undo_of').first()
        if operation is not None:
            kind = operation.undo_of.operation if operation.undo_of_id else operation.operation
            if kind not in DEFAULT_OPERATIONS:
                return Response({'error': 'Only default-permission operations can be undone here.'},
                                status=status.HTTP_400_BAD_REQUEST)
        return _undo(request, pk)
