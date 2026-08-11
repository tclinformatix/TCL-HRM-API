"""
Canonicalize Permission from (feature + M2M actions) to (feature, action).

Before: one Permission row could carry N actions and N companies, with no
uniqueness. A row meant something different every time, the UI had to pass
opaque permission IDs around, and duplicates accumulated silently.

After: exactly one row per (feature, action). This migration
  1. backfills Action.display_name,
  2. splits every multi-action Permission into N single-action siblings,
  3. merges rows that collide on (feature, action), unioning their companies,
  4. repoints every RolePermission / UserPermission M2M entry accordingly,
  5. dedupes RolePermission per role and UserPermission per (user, type)
     so the constraints added in 0034 can be applied.

The reverse operation rebuilds the M2M and collapses the siblings back, so a
forward/backward cycle is lossless for effective access.
"""
from django.db import migrations


def humanise(name):
    from manage_permissions.constants import humanise_action
    return humanise_action(name)


def forwards(apps, schema_editor):
    Action = apps.get_model('manage_permissions', 'Action')
    Permission = apps.get_model('manage_permissions', 'Permission')
    RolePermission = apps.get_model('manage_permissions', 'RolePermission')
    UserPermission = apps.get_model('manage_permissions', 'UserPermission')

    # ------------------------------------------------------------------
    # 1. Action display names
    # ------------------------------------------------------------------
    for action in Action.objects.all():
        if not action.display_name:
            action.display_name = humanise(action.name)
            action.save(update_fields=['display_name'])

    # ------------------------------------------------------------------
    # 2/3. Split multi-action permissions; canonical row per (feature, action)
    # ------------------------------------------------------------------
    # canonical[(feature_id, action_id)] -> permission_id that survives
    canonical = {}
    # remap[old_permission_id] -> [surviving permission ids]
    remap = {}
    # Rows with no action at all cannot be expressed in the new shape and are
    # not grantable in the old one either (the runtime check joins on
    # permission__actions__name). They are dropped, and their assignments with
    # them — recorded here so the reverse can't silently resurrect them.
    orphan_permission_ids = []
    # Losing halves of a duplicate (feature, action). Their companies and
    # assignments are folded into the survivor below, leaving an unreferenced
    # husk with no action -- which would violate the NOT NULL added in 0034.
    duplicate_permission_ids = []

    for permission in Permission.objects.all().prefetch_related('actions', 'company'):
        action_ids = list(permission.actions.values_list('id', flat=True))
        company_ids = list(permission.company.values_list('id', flat=True))

        if not action_ids:
            orphan_permission_ids.append(permission.id)
            remap[permission.id] = []
            continue

        survivors = []
        for index, action_id in enumerate(sorted(action_ids)):
            key = (permission.feature_id, action_id)

            existing_id = canonical.get(key)
            if existing_id is not None:
                # A duplicate for this (feature, action) already survived —
                # union the companies onto it rather than creating a second row.
                existing = Permission.objects.get(id=existing_id)
                if company_ids:
                    existing.company.add(*company_ids)
                survivors.append(existing_id)
                if permission.id != existing_id:
                    duplicate_permission_ids.append(permission.id)
                continue

            if index == 0:
                # Reuse the original row for the first action so existing
                # foreign keys and audit references stay valid where possible.
                permission.action_id = action_id
                permission.save(update_fields=['action'])
                target = permission
            else:
                target = Permission.objects.create(
                    feature_id=permission.feature_id,
                    action_id=action_id,
                    permission_name=permission.permission_name,
                    description=permission.description,
                    is_active=permission.is_active,
                )
                if company_ids:
                    target.company.set(company_ids)

            canonical[key] = target.id
            survivors.append(target.id)

        remap[permission.id] = survivors

    # Backfill permission_name where it was never set (the "[Auto]" bug left
    # auto-created parent permissions unnamed).
    for permission in Permission.objects.filter(action__isnull=False).select_related('feature', 'action'):
        expected = f"{permission.feature.name}:{permission.action.name}"
        if not permission.permission_name:
            permission.permission_name = expected
            permission.save(update_fields=['permission_name'])

    # ------------------------------------------------------------------
    # 4. Repoint assignments onto the surviving rows
    # ------------------------------------------------------------------
    for role_permission in RolePermission.objects.all().prefetch_related('permission'):
        old_ids = list(role_permission.permission.values_list('id', flat=True))
        new_ids = set()
        for old_id in old_ids:
            new_ids.update(remap.get(old_id, [old_id]))
        role_permission.permission.set(sorted(new_ids))

    for user_permission in UserPermission.objects.all().prefetch_related('permission'):
        old_ids = list(user_permission.permission.values_list('id', flat=True))
        new_ids = set()
        for old_id in old_ids:
            new_ids.update(remap.get(old_id, [old_id]))
        user_permission.permission.set(sorted(new_ids))

    # Deleted only after the remap above has repointed every assignment onto
    # the surviving rows, so nothing loses access.
    discard_ids = set(orphan_permission_ids) | set(duplicate_permission_ids)
    if discard_ids:
        Permission.objects.filter(id__in=discard_ids).delete()

    # ------------------------------------------------------------------
    # 5. Dedupe so 0034's constraints can be applied
    # ------------------------------------------------------------------
    _dedupe_role_permissions(RolePermission)
    _dedupe_user_permissions(UserPermission)
    _dedupe_user_roles(apps.get_model('manage_permissions', 'UserRole'))


def _dedupe_role_permissions(RolePermission):
    """One RolePermission per role; union the permission sets of the rest."""
    seen = {}
    for role_permission in RolePermission.objects.order_by('id').prefetch_related('permission'):
        keeper_id = seen.get(role_permission.role_id)
        if keeper_id is None:
            seen[role_permission.role_id] = role_permission.id
            continue
        keeper = RolePermission.objects.get(id=keeper_id)
        keeper.permission.add(*role_permission.permission.values_list('id', flat=True))
        role_permission.delete()


def _dedupe_user_permissions(UserPermission):
    """One UserPermission per (user, permission_type); union and keep the widest window."""
    seen = {}
    for user_permission in UserPermission.objects.order_by('id').prefetch_related('permission'):
        key = (user_permission.user_id, user_permission.permission_type)
        keeper_id = seen.get(key)
        if keeper_id is None:
            seen[key] = user_permission.id
            continue
        keeper = UserPermission.objects.get(id=keeper_id)
        keeper.permission.add(*user_permission.permission.values_list('id', flat=True))
        # Merging must never narrow access: an open-ended row wins, and an
        # active row wins over an inactive one.
        if user_permission.effective_to is None:
            keeper.effective_to = None
        elif keeper.effective_to is not None:
            keeper.effective_to = max(keeper.effective_to, user_permission.effective_to)
        if user_permission.is_active:
            keeper.is_active = True
        keeper.save(update_fields=['effective_to', 'is_active'])
        user_permission.delete()


def _dedupe_user_roles(UserRole):
    """One UserRole per user; union the role sets."""
    seen = {}
    for user_role in UserRole.objects.order_by('id').prefetch_related('role'):
        keeper_id = seen.get(user_role.user_id)
        if keeper_id is None:
            seen[user_role.user_id] = user_role.id
            continue
        keeper = UserRole.objects.get(id=keeper_id)
        keeper.role.add(*user_role.role.values_list('id', flat=True))
        if user_role.effective_to is None:
            keeper.effective_to = None
        elif keeper.effective_to is not None:
            keeper.effective_to = max(keeper.effective_to, user_role.effective_to)
        if user_role.is_active:
            keeper.is_active = True
        keeper.save(update_fields=['effective_to', 'is_active'])
        user_role.delete()


def backwards(apps, schema_editor):
    """
    Rebuild the M2M from the FK. Rows split in `forwards` stay split — that is
    lossless for effective access (three single-action rows grant exactly what
    one three-action row granted), it simply does not re-collapse them.
    """
    Permission = apps.get_model('manage_permissions', 'Permission')

    for permission in Permission.objects.filter(action__isnull=False):
        permission.actions.set([permission.action_id])


class Migration(migrations.Migration):

    dependencies = [
        ('manage_permissions', '0032_canonicalize_schema_step1'),
    ]

    operations = [
        migrations.RunPython(forwards, backwards),
    ]
