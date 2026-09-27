"""
Default permissions: what every employee can do from their first day.

Held as one protected system role, `DEFAULT_EMPLOYEE_ROLE`, rather than a new
branch in the permission engine. Every authorization path — the decorator, the
cached effective set, the menu, ERP's `get-user-permissions` — already resolves
roles, so defaults reach all of them without touching any of them.

What makes it "default" rather than just another role:
  * it is a system role, so it cannot be renamed or deleted from the UI;
  * new employees receive it when they are provisioned;
  * revoke-all keeps it unless explicitly told otherwise;
  * `seed_default_permissions` keeps its contents equal to
    `DEFAULT_PERMISSION_SET` and back-fills anyone who lacks it.
"""
import logging

from django.db import transaction

from ..constants import DEFAULT_EMPLOYEE_ROLE, DEFAULT_PERMISSION_SET
from ..models import Permission, PermissionBulkOperation, Role
from .util_bulk_permissions import (
    BulkOperationError,
    RolePermissionThrough,
    UserRoleThrough,
    assign_role_to_users,
    record_operation,
    set_role_permissions,
)

logger = logging.getLogger(__name__)


def get_default_role():
    return Role.objects.filter(name=DEFAULT_EMPLOYEE_ROLE).first()


def default_permission_pairs():
    return sorted(
        (feature, action)
        for feature, actions in DEFAULT_PERMISSION_SET.items()
        for action in actions
    )


def active_employees(scope=None):
    """Users who are currently employed and can log in; superusers excluded."""
    from authentication.models import HRMUser

    queryset = HRMUser.objects.filter(
        is_active=True,
        is_superuser=False,
        employee_profile__isnull=False,
        employee_profile__employee_status='Active',
    )
    return queryset.filter(scope) if scope is not None else queryset


def employees_missing_default(role=None, scope=None):
    role = role or get_default_role()
    queryset = active_employees(scope)
    if role is None:
        return queryset
    holders = UserRoleThrough.objects.filter(role_id=role.pk).values('userrole__user_id')
    return queryset.exclude(pk__in=holders)


def ensure_default_role(user):
    """
    Give a freshly provisioned user the default role. Idempotent; never raises.

    Called from employee creation, so a missing role or a database hiccup must
    not fail the create itself. Written through `bulk_create`, which sends no
    signal: a brand-new user has nothing cached, and a Redis round trip inside
    employee creation would only add a way for it to fail.
    """
    if user is None or getattr(user, 'is_superuser', False):
        return False
    role = get_default_role()
    if role is None or not role.is_active:
        return False
    try:
        with transaction.atomic():
            assign_role_to_users([user], role)
        return True
    except Exception:
        logger.exception("Could not assign the default role to %s", getattr(user, 'username', user))
        return False


def default_coverage(scope=None, missing_limit=500):
    """How many active employees hold the default role, and who does not."""
    role = get_default_role()
    total = active_employees(scope).count()
    missing_queryset = employees_missing_default(role, scope)
    missing = missing_queryset.count()

    missing_rows = missing_queryset.order_by('username').values(
        'username',
        'employee_profile__employee_first_name',
        'employee_profile__employee_middle_name',
        'employee_profile__employee_last_name',
        'employee_profile__employee_department__name',
        'employee_profile__employee_company__name',
    )[:missing_limit]

    return {
        'role': {
            'id': role.pk,
            'name': role.name,
            'description': role.description,
            'is_system_role': role.is_system_role,
            'is_active': role.is_active,
        } if role else None,
        'permissions_count': (
            RolePermissionThrough.objects.filter(rolepermission__role_id=role.pk).count() if role else 0
        ),
        'employees': total,
        'covered': total - missing,
        'missing': missing,
        'missing_employees': [
            {
                'id': row['username'],
                'employee_id': row['username'],
                'name': ' '.join(filter(None, [
                    row['employee_profile__employee_first_name'],
                    row['employee_profile__employee_middle_name'],
                    row['employee_profile__employee_last_name'],
                ])) or row['username'],
                'department': row['employee_profile__employee_department__name'] or '',
                'company': row['employee_profile__employee_company__name'] or '',
            }
            for row in missing_rows
        ],
    }


def plan_default_role_sync(role=None):
    """What `seed_default_permissions --apply` would change on the default role."""
    desired = set(default_permission_pairs())
    found = {}
    for permission_id, feature, action in Permission.objects.filter(
        feature__name__in={feature for feature, _ in desired},
        action__name__in={action for _, action in desired},
        is_active=True,
    ).values_list('id', 'feature__name', 'action__name'):
        if (feature, action) in desired:
            found[(feature, action)] = permission_id

    current = set()
    if role is not None:
        current = {
            (feature, action)
            for feature, action in RolePermissionThrough.objects.filter(
                rolepermission__role_id=role.pk,
            ).values_list('permission__feature__name', 'permission__action__name')
            if feature and action
        }

    return {
        'permission_ids': sorted(found.values()),
        'to_add': sorted(set(found) - current),
        'to_remove': sorted(current - set(found)),
        'not_grantable': sorted(desired - set(found)),
        'unchanged': len(current & set(found)),
    }


def apply_defaults(users, actor=None, target_all=False, skipped=None, reason=None):
    """Give `users` the default role, recorded as a restorable operation."""
    role = get_default_role()
    if role is None:
        raise BulkOperationError(
            'The default employee role does not exist yet. Run `manage.py seed_default_permissions --apply`.',
            status=409,
        )
    return record_operation(
        PermissionBulkOperation.APPLY_DEFAULTS,
        PermissionBulkOperation.TARGET_USER,
        users,
        lambda subjects: assign_role_to_users(subjects, role),
        skipped=skipped,
        options={'role_id': role.pk, 'role_name': role.name},
        actor=actor,
        reason=reason,
        target_all=target_all,
    )


@transaction.atomic
def seed_default_role(actor=None, backfill=True):
    """
    Make the default role exist, be a system role, hold exactly
    `DEFAULT_PERMISSION_SET`, and be held by every active employee.

    Each change is its own restore point, so a seed can be undone from the
    operations log like any other bulk change.
    """
    role = get_default_role()
    role_created = False
    if role is None:
        role = Role.objects.create(
            name=DEFAULT_EMPLOYEE_ROLE,
            description='Permissions every employee holds by default.',
            is_system_role=True,
        )
        role_created = True
    elif not role.is_system_role or not role.is_active:
        Role.objects.filter(pk=role.pk).update(is_system_role=True, is_active=True)
        role.refresh_from_db()
        # .update() sends no signal; re-activating the role changes effective sets.
        from ..cache import bump_version
        transaction.on_commit(bump_version)

    plan = plan_default_role_sync(role)
    sync_operation = None
    if plan['to_add'] or plan['to_remove']:
        not_grantable = [f"{feature}:{action}" for feature, action in plan['not_grantable']]
        sync_operation = record_operation(
            PermissionBulkOperation.SEED_DEFAULTS,
            PermissionBulkOperation.TARGET_ROLE,
            [role],
            lambda roles: {
                **set_role_permissions(role, plan['permission_ids'], granted_by=actor),
                'not_grantable': not_grantable,
            },
            options={'source': 'seed_default_permissions'},
            actor=actor,
            reason='Synchronise the default role with DEFAULT_PERMISSION_SET',
        )

    backfill_operation = None
    if backfill:
        missing = list(employees_missing_default(role))
        if missing:
            backfill_operation = apply_defaults(
                missing, actor=actor, target_all=True,
                reason='Back-fill the default role to employees who lacked it',
            )

    return {
        'role': role,
        'role_created': role_created,
        'plan': plan,
        'sync_operation': sync_operation,
        'backfill_operation': backfill_operation,
    }
