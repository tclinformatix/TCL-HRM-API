from django.core.validators import RegexValidator
from django.db import models
from django.core.exceptions import ValidationError
from django.utils import timezone
from authentication.models import HRMUser
from business_company.models import Company,CompanyLocation

from .constants import humanise_action

# Create your models here.

class Feature(models.Model):
    """
    Represents system features/modules that can have permissions
    """
    name = models.CharField(max_length=1000, null=False, blank=False, unique=True)
    description = models.TextField(null=True, blank=True)
    parent_feature = models.ForeignKey('self', on_delete=models.CASCADE, null=True, blank=True,
                                     related_name='children',
                                     help_text="Parent feature for hierarchical organization")
    # Which service declared this feature — 'hrm' for menu-derived features,
    # 'erp' (etc.) for features pushed by another service's registry.
    source = models.CharField(max_length=50, default='hrm', db_index=True,
                              help_text="Service that declared this feature")
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = 'Feature'
        verbose_name_plural = 'Features'
        ordering = ['name']

    def __str__(self):
        return f"{self.pk} - {self.name}"

    @property
    def label(self):
        """Human-facing name; falls back to the slug when no label was synced."""
        return self.description or self.name

    def clean(self):
        # Prevent self-referencing as parent
        if self.parent_feature == self:
            raise ValidationError("A feature cannot be its own parent.")

        # Walk the ancestor chain: a cycle anywhere in it makes every hierarchy
        # traversal (menu build, parent-grant, matrix render) loop forever.
        ancestor = self.parent_feature
        seen = set()
        while ancestor is not None:
            if ancestor.pk == self.pk:
                raise ValidationError("This parent would create a circular feature hierarchy.")
            if ancestor.pk in seen:
                raise ValidationError("The parent feature is part of a circular hierarchy.")
            seen.add(ancestor.pk)
            ancestor = ancestor.parent_feature

action_slug_validator = RegexValidator(
    regex=r'^[a-z0-9][a-z0-9_-]*$',
    message="Action names must be lowercase slugs (letters, digits, '-' and '_').",
)


class Action(models.Model):
    """
    Represents actions that can be performed on features.

    `name` used to be a `choices` field, which forced a migration for every new
    verb. Actions are now created from the decorator registry — see
    `manage.py sync_permissions` — and validated as slugs instead.
    """

    name = models.CharField(max_length=100, null=False, blank=False, unique=True,
                            validators=[action_slug_validator],
                            help_text="Lowercase slug used in @require_permission, e.g. 'audit-view'")
    display_name = models.CharField(max_length=100, blank=True, default='',
                                    help_text="Human-readable label; derived from the slug when blank")
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = 'Action'
        verbose_name_plural = 'Actions'
        ordering = ['name']

    def __str__(self):
        return self.label

    def save(self, *args, **kwargs):
        if not self.display_name:
            self.display_name = humanise_action(self.name)
        super().save(*args, **kwargs)

    @property
    def label(self):
        return self.display_name or humanise_action(self.name)

    def get_name_display(self):
        """
        Kept for the ~15 call sites that predate the choices removal. Django only
        generates this for `choices` fields, so without it they'd raise.
        """
        return self.label

class Permission(models.Model):
    """
    One grantable capability: exactly one feature x one action.

    This used to be `feature + M2M actions + M2M companies` with no uniqueness,
    so a row meant something different every time and the UI had to pass opaque
    permission IDs around. It is now canonical — `(feature, action)` is unique,
    which is what lets the UI render an honest feature x action matrix and lets
    `sync_permissions` guarantee every decorated endpoint is grantable.
    """
    # DEPRECATED for authorization — scoping now lives on the grant
    # (`UserPermission.companies` / `RolePermission.companies`).
    #
    # Scoping the *definition* was unworkable: a permission had to be attached to
    # every company before anyone could hold it, and 589 of 997 rows never were,
    # so every ERP module silently vanished from company-filtered listings. Worse,
    # the check applied this in a second `.filter()` on a multi-valued relation,
    # which Django compiles to an independent join — it matched any unrelated
    # permission of the user in that company, so scoping never actually enforced
    # anything.
    #
    # Retained only so existing reports/exports reading it keep working. Do not
    # reintroduce it into any permission check.
    company = models.ManyToManyField(Company,related_name='permissions')
    feature = models.ForeignKey(Feature, on_delete=models.CASCADE, null=False, blank=False,
                               related_name='permissions')
    action = models.ForeignKey(Action, on_delete=models.PROTECT, null=False, blank=False,
                               related_name='permissions')
    permission_name = models.CharField(max_length=200,null=True,blank=True, help_text="Descriptive name for this permission")
    description = models.TextField(null=True, blank=True)
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = 'Permission'
        verbose_name_plural = 'Permissions'
        ordering = ['feature__name', 'permission_name']
        constraints = [
            models.UniqueConstraint(
                fields=['feature', 'action'],
                name='uniq_permission_feature_action',
            ),
        ]

    def __str__(self):
        return self.key

    @property
    def key(self):
        """Machine key used across the API and cache: 'requisition-list:approve'."""
        if not self.action_id:
            return self.feature.name
        return f"{self.feature.name}:{self.action.name}"

    def save(self, *args, **kwargs):
        if not self.permission_name and self.feature_id and self.action_id:
            self.permission_name = f"{self.feature.name}:{self.action.name}"
        super().save(*args, **kwargs)

class Role(models.Model):
    """
    Represents user roles with associated permissions
    """
    name = models.CharField(max_length=1000, null=False, blank=False, unique=True)
    description = models.TextField(null=True, blank=True)
    is_active = models.BooleanField(default=True)
    is_system_role = models.BooleanField(default=False, help_text="System roles cannot be deleted")
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = 'Role'
        verbose_name_plural = 'Roles'
        ordering = ['name']

    def __str__(self):
        return f"{self.name}"

class RolePermission(models.Model):
    """
    Links roles with their permissions.

    `role` is one-to-one: the assign/remove endpoints already assumed a single
    row per role (`RolePermission.objects.get(role=role)` wrapped in a bare
    `except` that then created another), so duplicates compounded silently. The
    constraint makes that impossible rather than merely unlikely.
    """
    role = models.ForeignKey(Role, on_delete=models.CASCADE, null=False, blank=False,
                             related_name='role_permissions')
    permission = models.ManyToManyField(Permission, related_name='role_permissions')
    companies = models.ManyToManyField(
        Company, blank=True, related_name='role_permission_grants',
        help_text="Companies this grant applies in. Leave empty to apply in every company.",
    )
    granted_by = models.ForeignKey(HRMUser, on_delete=models.SET_NULL, null=True, blank=True,
                                  help_text="User who granted this permission")
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = 'Role Permission'
        verbose_name_plural = 'Role Permissions'
        ordering = ['role__name', 'permission__feature__name']
        constraints = [
            # Enforced as a constraint rather than OneToOneField so the reverse
            # accessor stays a manager (admin.py:187 calls .role_permissions.all()).
            models.UniqueConstraint(fields=['role'], name='uniq_role_permission_role'),
        ]

    def __str__(self):
        permission_names = ", ".join([perm.permission_name or f"{perm.feature.name}" for perm in self.permission.all()])
        return f"{self.role.name} → {permission_names}"

class UserRole(models.Model):
    """
    Assigns roles to users
    """
    user = models.ForeignKey(HRMUser, on_delete=models.CASCADE, blank=False, null=False,
                             related_name='user_roles')
    role = models.ManyToManyField(Role, related_name='user_roles')
    assigned_by = models.ForeignKey(HRMUser, on_delete=models.SET_NULL, null=True, blank=True,
                                   related_name='assigned_roles', help_text="User who assigned this role")
    # Was auto_now_add, which silently discarded the value the assign endpoint
    # passed in — scheduled role assignments never worked.
    effective_from = models.DateTimeField(default=timezone.now)
    effective_to = models.DateTimeField(null=True, blank=True, help_text="Leave blank for permanent assignment")
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = 'User Role'
        verbose_name_plural = 'User Roles'
        ordering = ['user__username', 'role__name']
        constraints = [
            # The add/remove endpoints use get_or_create(user=...), so a second
            # row per user is always a bug: half the user's roles become
            # invisible to whichever row is fetched first.
            models.UniqueConstraint(fields=['user'], name='uniq_user_role_user'),
        ]

    def __str__(self):
        role_names = ", ".join([role.name for role in self.role.all()])
        return f"{self.user.username} → {role_names}"

    def clean(self):
        if self.effective_to and self.effective_to < self.effective_from:
            raise ValidationError("Effective to date cannot be before effective from date.")

class UserPermission(models.Model):
    """
    Direct permission assignments to users (overrides role permissions)
    """
    PERMISSION_TYPE_CHOICES = [
        ('GRANT', 'Grant Permission'),
        ('DENY', 'Deny Permission'),
    ]

    user = models.ForeignKey(HRMUser, on_delete=models.CASCADE, blank=False, null=False,
                             related_name='user_permissions_direct')
    permission = models.ManyToManyField(Permission, related_name='user_permissions_direct')
    companies = models.ManyToManyField(
        Company, blank=True, related_name='user_permission_grants',
        help_text="Companies this grant applies in. Leave empty to apply in every company.",
    )

    permission_type = models.CharField(max_length=10, choices=PERMISSION_TYPE_CHOICES, default='GRANT')
    assigned_by = models.ForeignKey(HRMUser, on_delete=models.SET_NULL, null=True, blank=True,
                                   related_name='assigned_permissions', help_text="User who assigned this permission")
    # Was auto_now_add — see UserRole.effective_from.
    effective_from = models.DateTimeField(default=timezone.now)
    effective_to = models.DateTimeField(null=True, blank=True, help_text="Leave blank for permanent assignment")
    is_active = models.BooleanField(default=True)
    reason = models.TextField(null=True, blank=True, help_text="Reason for direct permission assignment")
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = 'User Permission'
        verbose_name_plural = 'User Permissions'
        ordering = ['user__username', 'permission__feature__name']
        constraints = [
            # One GRANT bucket and one DENY bucket per user. The assign endpoint
            # did `get(...)` inside a bare `except` that created a duplicate on
            # MultipleObjectsReturned — compounding a row on every call.
            models.UniqueConstraint(
                fields=['user', 'permission_type'],
                name='uniq_user_permission_type',
            ),
        ]

    def __str__(self):
        permission_names = ", ".join([perm.permission_name or f"{perm.feature.name}" for perm in self.permission.all()])
        return f"{self.user.username} → {permission_names} ({self.permission_type})"

    def clean(self):
        if self.effective_to and self.effective_to < self.effective_from:
            raise ValidationError("Effective to date cannot be before effective from date.")
        
class RegistrySnapshot(models.Model):
    """
    The last thing each source told us it requires.

    Reconciliation reads three sources — the frontend menu, this service's own
    decorator registry, and every sibling service's registry. Two of those are
    across the network, so without a stored copy a reconcile run during an
    outage would see a source as simply empty and report all of its permissions
    as orphaned.

    It also fixes a reporting bug that was one flag away from being destructive.
    `sync_permissions` computed "actions nothing requires" from HRM's in-process
    registry alone, which cannot see ERP's decorators — so `post`, `release`,
    `cancel`, `resubmit` and `import` were all reported unused, and
    `--prune-orphan-actions` would have deactivated them. Drift is now measured
    against the union of every stored snapshot.
    """

    PULL = 'pull'
    PUSH = 'push'
    FILE = 'file'
    VIA_CHOICES = [
        (PULL, 'Pulled by reconcile'),
        (PUSH, 'Pushed by the service'),
        (FILE, 'Read from a local file'),
    ]

    # One row per source, overwritten in place — history lives in the audit log,
    # not here, and a growing table would make "what does this source require
    # right now" a query instead of a lookup.
    source = models.CharField(max_length=50, unique=True,
                              help_text="'menu', or a service name such as 'erp_service'")
    payload = models.JSONField(help_text="Raw snapshot exactly as the source sent it")
    via = models.CharField(max_length=10, choices=VIA_CHOICES, default=PULL)
    received_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = 'Registry Snapshot'
        verbose_name_plural = 'Registry Snapshots'
        ordering = ['source']

    def __str__(self):
        return f"{self.source} @ {self.received_at:%Y-%m-%d %H:%M} ({self.via})"

    @property
    def age(self):
        return timezone.now() - self.received_at

    def is_stale(self, max_age):
        """`max_age` is a timedelta; None disables the check."""
        return max_age is not None and self.age > max_age


class PermissionBulkOperation(models.Model):
    """
    A restore point for one bulk access change.

    Grant-all and revoke-all can rewrite every employee's access in one request,
    so each run stores exactly what its subjects held beforehand — direct grants,
    denies, bucket windows and roles for users; permission keys for roles. Undo
    writes that state back verbatim and records itself as another operation, so
    an undo can in turn be undone.

    Keys are stored as 'feature:action' rather than Permission ids: they stay
    meaningful in an audit read-out and survive a permission row being recreated.
    """

    GRANT_ALL = 'GRANT_ALL'
    REVOKE_ALL = 'REVOKE_ALL'
    APPLY_DEFAULTS = 'APPLY_DEFAULTS'
    SEED_DEFAULTS = 'SEED_DEFAULTS'
    UNDO = 'UNDO'
    OPERATION_CHOICES = [
        (GRANT_ALL, 'Grant all permissions'),
        (REVOKE_ALL, 'Revoke all permissions'),
        (APPLY_DEFAULTS, 'Apply default permissions'),
        (SEED_DEFAULTS, 'Seed default permissions'),
        (UNDO, 'Undo'),
    ]

    TARGET_USER = 'USER'
    TARGET_ROLE = 'ROLE'
    TARGET_CHOICES = [
        (TARGET_USER, 'Employees'),
        (TARGET_ROLE, 'Roles'),
    ]

    operation = models.CharField(max_length=20, choices=OPERATION_CHOICES)
    target_type = models.CharField(max_length=10, choices=TARGET_CHOICES)
    target_all = models.BooleanField(default=False, help_text="Targeted every employee/role rather than a selection")
    options = models.JSONField(default=dict, blank=True)
    snapshot = models.JSONField(default=dict, blank=True,
                                help_text="State of every subject before the operation ran")
    summary = models.JSONField(default=dict, blank=True)
    reason = models.TextField(null=True, blank=True)
    performed_by = models.ForeignKey(HRMUser, on_delete=models.SET_NULL, null=True, blank=True,
                                     related_name='permission_bulk_operations')
    created_at = models.DateTimeField(auto_now_add=True)
    undone_at = models.DateTimeField(null=True, blank=True)
    undone_by = models.ForeignKey(HRMUser, on_delete=models.SET_NULL, null=True, blank=True,
                                  related_name='undone_permission_bulk_operations')
    undo_of = models.ForeignKey('self', on_delete=models.SET_NULL, null=True, blank=True,
                                related_name='undos')

    class Meta:
        verbose_name = 'Permission Bulk Operation'
        verbose_name_plural = 'Permission Bulk Operations'
        ordering = ['-created_at']
        indexes = [
            models.Index(fields=['target_type', '-created_at'], name='perm_bulk_op_target_idx'),
        ]

    def __str__(self):
        return f"{self.get_operation_display()} ({self.target_type}) @ {self.created_at:%Y-%m-%d %H:%M}"

    @property
    def is_undone(self):
        return self.undone_at is not None


class RoleExtentededPermission(models.Model):

    role = models.ForeignKey(Role,on_delete=models.CASCADE,blank=False, null=False,related_name='role_extended_permission')
    companies = models.ManyToManyField(Company)
    locations = models.ManyToManyField(CompanyLocation)
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = 'Role Extended Permission'
        verbose_name_plural = 'Role Extended Permissions'
        ordering = ['role__name']

    def __str__(self):
        companies = self.companies.all()
        company_names = [comp.name for comp in companies]
        locations = self.locations.all()
        location_names = [loc.name for loc in locations]
        return f"Role - {self.role.name} has permissions to view companies - {company_names} and locations - {location_names}"
    

class UserExtentededPermission(models.Model):

    user = models.ForeignKey(HRMUser, on_delete=models.CASCADE, blank=False, null=False,related_name='user_extenden_permission')
    companies = models.ManyToManyField(Company)
    locations = models.ManyToManyField(CompanyLocation)
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = 'User Extended Permission'
        verbose_name_plural = 'User Extended Permissions'
        ordering = ['user__employee_profile__employee_id']

    def __str__(self):
        companies = self.companies.all()
        company_names = [comp.name for comp in companies]
        locations = self.locations.all()
        location_names = [loc.name for loc in locations]
        return f"Employee - {self.user.employee_profile.employee_first_name}({self.user.employee_profile.employee_id}) has permissions to view companies - {company_names} and locations - {location_names}"