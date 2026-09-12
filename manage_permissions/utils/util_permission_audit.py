"""
Semantic audit trail for access-control changes.

Row-level CRUD logging on a `RolePermission`/`UserPermission` M2M is unreadable:
"UPDATE on rolepermission id=12" does not tell an auditor who gained what. This
service writes the same `audit.CRUDLog` rows the rest of HRM uses, but with an
`operation` sentence and a change payload phrased in domain terms — feature,
action, company, subject.

Every entry is written against BOTH sides of the grant (the role/user that
received it and the feature it applies to) so history is reachable from either
direction: "what has this role been given?" and "who has been given this?".
"""
import logging

from django.utils import timezone

from audit.models import CRUDLog
from audit.utils import get_actor_display_name
from system_manager.utils.private_user_data import PrivateUserData

logger = logging.getLogger(__name__)


def _label_permission(permission):
    """'approve on Requisition List' — how a grant reads in a sentence."""
    feature = getattr(permission, 'feature', None)
    action = getattr(permission, 'action', None)
    feature_label = (getattr(feature, 'description', None) or getattr(feature, 'name', None)
                     or 'unknown feature')
    action_label = getattr(action, 'display_name', None) or getattr(action, 'name', None) or 'unknown action'
    return f"{action_label} on {feature_label}"


def _permission_key(permission):
    """Stable machine key for a grant: 'requisition-list:approve'."""
    feature = getattr(permission, 'feature', None)
    action = getattr(permission, 'action', None)
    return f"{getattr(feature, 'name', '?')}:{getattr(action, 'name', '?')}"


def _subject_label(subject):
    """How the receiving role/user is named in the operation sentence."""
    profile = getattr(subject, 'employee_profile', None)
    if profile is not None:
        first = getattr(profile, 'employee_first_name', '') or ''
        last = getattr(profile, 'employee_last_name', '') or ''
        full_name = f"{first} {last}".strip()
        employee_id = getattr(profile, 'employee_id', None)
        if full_name and employee_id:
            return f"{full_name} ({employee_id})"
    return getattr(subject, 'name', None) or getattr(subject, 'username', None) or str(subject)


def _company_suffix(companies):
    """' for TCL Ltd, Acme Ltd' — omitted entirely when unscoped."""
    names = [getattr(c, 'name', str(c)) for c in (companies or [])]
    if not names:
        return ''
    if len(names) <= 3:
        return f" for {', '.join(names)}"
    return f" for {', '.join(names[:3])} and {len(names) - 3} more"


class PermissionAuditService:
    """
    Writes access-control entries to CRUDLog.

    All methods are best-effort: an auditing failure must never roll back or
    block the permission change itself, but it is always logged.
    """

    @staticmethod
    def _entry(request, action, model_name, record_id, operation, changes=None):
        """An unsaved CRUDLog row, so bulk callers can write many in one INSERT."""
        actor = None
        ip_address = None
        user_agent = ''
        if request is not None:
            user = getattr(request, 'user', None)
            if user is not None and getattr(user, 'is_authenticated', False):
                actor = user
            ip_address = PrivateUserData._get_client_ip(request)
            user_agent = request.META.get('HTTP_USER_AGENT', '')

        return CRUDLog(
            user=actor,
            user_display_name=get_actor_display_name(actor),
            action=action,
            model_name=model_name,
            record_id=str(record_id) if record_id is not None else None,
            operation=operation,
            timestamp=timezone.now(),
            ip_address=ip_address,
            user_agent=user_agent,
            changes=changes or {},
        )

    @classmethod
    def _write(cls, request, action, model_name, record_id, operation, changes=None):
        try:
            cls._entry(request, action, model_name, record_id, operation, changes).save()
        except Exception:
            logger.exception(
                "Failed to write permission audit entry (action=%s model=%s record=%s)",
                action, model_name, record_id,
            )

    # ------------------------------------------------------------------
    # Bulk operations (grant-all / revoke-all / defaults / undo)
    # ------------------------------------------------------------------
    _BULK_ACTIONS = {
        'GRANT_ALL': 'GRANT',
        'REVOKE_ALL': 'REVOKE',
        'APPLY_DEFAULTS': 'ASSIGN',
        'SEED_DEFAULTS': 'SYNC',
        'UNDO': 'SYNC',
    }

    @classmethod
    def log_bulk_operation(cls, request, operation):
        """
        One readable entry for the run, plus one compact entry per subject.

        Per-subject entries carry counts and a pointer to the operation, never a
        per-permission change dict: grant-all across every employee would
        otherwise write ~1.3M change keys. The full before-state already lives
        on the operation's snapshot.
        """
        try:
            snapshot = operation.snapshot or {}
            summary = operation.summary or {}
            users = snapshot.get('users') or {}
            roles = snapshot.get('roles') or {}
            is_user_target = operation.target_type == 'USER'
            label = operation.get_operation_display()
            action = cls._BULK_ACTIONS.get(operation.operation, 'SYNC')

            subject_count = len(users) + len(roles)
            if operation.target_all:
                audience = 'all employees' if is_user_target else 'all roles'
            else:
                audience = f"{subject_count} {'employee(s)' if is_user_target else 'role(s)'}"

            numbers = {
                key: value for key, value in summary.items()
                if isinstance(value, int) and not isinstance(value, bool)
            }
            text = f"{label} for {audience}"
            if numbers:
                text += ' (' + ', '.join(f"{key.replace('_', ' ')}: {value}" for key, value in numbers.items()) + ')'
            if operation.reason:
                text += f" — reason: {operation.reason}"

            changes = {'operation': {'old': 'N/A', 'new': label},
                       'subjects': {'old': 'N/A', 'new': str(subject_count)}}
            for key, value in numbers.items():
                changes[key] = {'old': 'N/A', 'new': str(value)}

            pointer = {'bulk_operation': {'old': 'N/A', 'new': f"#{operation.pk} {label}"}}
            entries = [cls._entry(request, action, 'PermissionBulkOperation', operation.pk, text, changes)]
            entries += [
                cls._entry(request, action, 'HRMUser', user_id,
                           f"{label} applied to {state.get('username') or user_id} "
                           f"(bulk operation #{operation.pk})", pointer)
                for user_id, state in users.items()
            ]
            entries += [
                cls._entry(request, action, 'Role', role_id,
                           f"{label} applied to role '{state.get('name') or role_id}' "
                           f"(bulk operation #{operation.pk})", pointer)
                for role_id, state in roles.items()
            ]
            CRUDLog.objects.bulk_create(entries, batch_size=1000)
        except Exception:
            logger.exception("Failed to write bulk permission audit entries (operation=%s)",
                             getattr(operation, 'pk', None))

    @staticmethod
    def _permission_changes(granted, revoked, denied=None):
        """
        Build the change payload in the {field: {old, new}} shape the generic
        history formatter normalises into `changes_made` for ChangesTable.
        """
        changes = {}
        for permission in granted or []:
            changes[_permission_key(permission)] = {'old': 'no access', 'new': 'granted'}
        for permission in revoked or []:
            changes[_permission_key(permission)] = {'old': 'granted', 'new': 'no access'}
        for permission in denied or []:
            changes[_permission_key(permission)] = {'old': 'no explicit deny', 'new': 'denied'}
        return changes

    # ------------------------------------------------------------------
    # Role ← permissions
    # ------------------------------------------------------------------
    @classmethod
    def log_role_permission_change(cls, request, role, granted=None, revoked=None, companies=None):
        granted = list(granted or [])
        revoked = list(revoked or [])
        if not granted and not revoked:
            return

        scope = _company_suffix(companies)
        parts = []
        if granted:
            parts.append(f"Granted {len(granted)} permission(s) to role '{role.name}'")
        if revoked:
            parts.append(f"Revoked {len(revoked)} permission(s) from role '{role.name}'")
        detail = '; '.join(_label_permission(p) for p in (granted + revoked)[:5])
        operation = f"{' and '.join(parts)}{scope}. {detail}"
        if len(granted) + len(revoked) > 5:
            operation += f" (+{len(granted) + len(revoked) - 5} more)"

        changes = cls._permission_changes(granted, revoked)
        action = 'GRANT' if granted else 'REVOKE'

        cls._write(request, action, 'Role', role.pk, operation, changes)
        # Mirror onto each feature so "who can reach this feature?" is answerable.
        for permission in granted + revoked:
            feature = getattr(permission, 'feature', None)
            if feature is not None:
                cls._write(
                    request,
                    'GRANT' if permission in granted else 'REVOKE',
                    'Feature', feature.pk,
                    f"Role '{role.name}' "
                    f"{'granted' if permission in granted else 'lost'} "
                    f"'{_label_permission(permission)}'{scope}",
                    {_permission_key(permission): {
                        'old': 'granted' if permission in revoked else 'no access',
                        'new': 'no access' if permission in revoked else 'granted',
                    }},
                )

    # ------------------------------------------------------------------
    # User ← direct permissions
    # ------------------------------------------------------------------
    @classmethod
    def log_user_permission_change(cls, request, user, granted=None, revoked=None,
                                   denied=None, reason=None, companies=None):
        granted = list(granted or [])
        revoked = list(revoked or [])
        denied = list(denied or [])
        if not (granted or revoked or denied):
            return

        subject = _subject_label(user)
        scope = _company_suffix(companies)
        parts = []
        if granted:
            parts.append(f"Granted {len(granted)} direct permission(s) to {subject}")
        if denied:
            parts.append(f"Denied {len(denied)} permission(s) for {subject}")
        if revoked:
            parts.append(f"Removed {len(revoked)} direct permission(s) from {subject}")

        detail = '; '.join(_label_permission(p) for p in (granted + denied + revoked)[:5])
        operation = f"{' and '.join(parts)}{scope}. {detail}"
        if reason:
            operation += f" — reason: {reason}"

        changes = cls._permission_changes(granted, revoked, denied)
        if reason:
            changes['reason'] = {'old': 'N/A', 'new': reason}

        action = 'GRANT' if granted else ('DENY' if denied else 'REVOKE')
        cls._write(request, action, 'UserPermission', user.pk, operation, changes)
        # Second copy keyed to the user record so a person's page shows everything.
        cls._write(request, action, 'HRMUser', user.pk, operation, changes)

    # ------------------------------------------------------------------
    # User ← roles
    # ------------------------------------------------------------------
    @classmethod
    def log_role_assignment(cls, request, user, roles_added=None, roles_removed=None):
        roles_added = list(roles_added or [])
        roles_removed = list(roles_removed or [])
        if not roles_added and not roles_removed:
            return

        subject = _subject_label(user)
        parts = []
        if roles_added:
            parts.append(f"Assigned role(s) {', '.join(r.name for r in roles_added)} to {subject}")
        if roles_removed:
            parts.append(f"Removed role(s) {', '.join(r.name for r in roles_removed)} from {subject}")
        operation = '; '.join(parts)

        changes = {}
        for role in roles_added:
            changes[f"role:{role.name}"] = {'old': 'not assigned', 'new': 'assigned'}
        for role in roles_removed:
            changes[f"role:{role.name}"] = {'old': 'assigned', 'new': 'not assigned'}

        action = 'ASSIGN' if roles_added else 'UNASSIGN'
        cls._write(request, action, 'UserRole', user.pk, operation, changes)
        cls._write(request, action, 'HRMUser', user.pk, operation, changes)
        for role in roles_added + roles_removed:
            cls._write(
                request,
                'ASSIGN' if role in roles_added else 'UNASSIGN',
                'Role', role.pk,
                f"{subject} was {'added to' if role in roles_added else 'removed from'} role '{role.name}'",
                {f"member:{subject}": {
                    'old': 'member' if role in roles_removed else 'not a member',
                    'new': 'not a member' if role in roles_removed else 'member',
                }},
            )

    # ------------------------------------------------------------------
    # Data scope (companies / locations)
    # ------------------------------------------------------------------
    @classmethod
    def log_scope_change(cls, request, subject, model_name, companies_added=None,
                         companies_removed=None, locations_added=None, locations_removed=None):
        companies_added = list(companies_added or [])
        companies_removed = list(companies_removed or [])
        locations_added = list(locations_added or [])
        locations_removed = list(locations_removed or [])
        if not (companies_added or companies_removed or locations_added or locations_removed):
            return

        label = _subject_label(subject)
        changes = {}
        for company in companies_added:
            changes[f"company:{getattr(company, 'name', company)}"] = {'old': 'no access', 'new': 'granted'}
        for company in companies_removed:
            changes[f"company:{getattr(company, 'name', company)}"] = {'old': 'granted', 'new': 'no access'}
        for location in locations_added:
            changes[f"location:{getattr(location, 'name', location)}"] = {'old': 'no access', 'new': 'granted'}
        for location in locations_removed:
            changes[f"location:{getattr(location, 'name', location)}"] = {'old': 'granted', 'new': 'no access'}

        added = len(companies_added) + len(locations_added)
        removed = len(companies_removed) + len(locations_removed)
        parts = []
        if added:
            parts.append(f"widened data scope for {label} (+{added})")
        if removed:
            parts.append(f"narrowed data scope for {label} (-{removed})")

        action = 'GRANT' if added else 'REVOKE'
        cls._write(request, action, model_name, subject.pk,
                   f"Access scope updated: {' and '.join(parts)}", changes)

    # ------------------------------------------------------------------
    # Registry / menu sync
    # ------------------------------------------------------------------
    @classmethod
    def log_registry_sync(cls, request, source, created_features=None, created_actions=None,
                          created_permissions=None, deactivated_features=None, orphans=None):
        created_features = list(created_features or [])
        created_actions = list(created_actions or [])
        created_permissions = list(created_permissions or [])
        deactivated_features = list(deactivated_features or [])
        orphans = list(orphans or [])

        operation = (
            f"Permission registry sync from '{source}': "
            f"{len(created_features)} feature(s), {len(created_actions)} action(s), "
            f"{len(created_permissions)} permission(s) created; "
            f"{len(deactivated_features)} feature(s) deactivated; "
            f"{len(orphans)} orphan reference(s)"
        )

        changes = {}
        if created_features:
            changes['features_created'] = {'old': 'N/A', 'new': ', '.join(map(str, created_features[:20]))}
        if created_actions:
            changes['actions_created'] = {'old': 'N/A', 'new': ', '.join(map(str, created_actions[:20]))}
        if created_permissions:
            changes['permissions_created'] = {'old': 'N/A', 'new': str(len(created_permissions))}
        if deactivated_features:
            changes['features_deactivated'] = {'old': ', '.join(map(str, deactivated_features[:20])), 'new': 'inactive'}
        if orphans:
            # Decorators referencing a feature that does not exist — these are
            # permanent 403s for non-superusers, so they must be visible.
            changes['orphan_references'] = {'old': 'N/A', 'new': ', '.join(map(str, orphans[:20]))}

        cls._write(request, 'SYNC', 'Feature', None, operation, changes)
