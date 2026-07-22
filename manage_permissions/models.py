from django.db import models
from django.core.exceptions import ValidationError
from authentication.models import HRMUser
from business_company.models import Company,CompanyLocation

# Create your models here.

class Feature(models.Model):
    """
    Represents system features/modules that can have permissions
    """
    name = models.CharField(max_length=1000, null=False, blank=False, unique=True)
    description = models.TextField(null=True, blank=True)
    parent_feature = models.ForeignKey('self', on_delete=models.CASCADE, null=True, blank=True, 
                                     help_text="Parent feature for hierarchical organization")
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = 'Feature'
        verbose_name_plural = 'Features'
        ordering = ['name']

    def __str__(self):
        return f"{self.pk} - {self.name}"

    def clean(self):
        # Prevent self-referencing as parent
        if self.parent_feature == self:
            raise ValidationError("A feature cannot be its own parent.")

class Action(models.Model):
    """
    Represents actions that can be performed on features
    """
    CHOICE_LIST = (
        ('assign', 'Assign'),
        ('view', 'View'),
        ('pending_request','Pending_Request'),
        ('create', 'Create'),
        ('calculate','Calculate'),
        ('update', 'Update'),
        ('delete', 'Delete'),
        ('export', 'Export'),
        ('import', 'Import'),
        ('approve', 'Approve'),
        ('finalize','Finalize'),
        ('mark-as-pay','Mark As Pay'),
        ('reject', 'Reject'),
        ('analysis', 'Analysis'),
        ('generate', 'Generate'),
        ('preview', 'Preview'),
        ('reverse', 'Reverse'),
        ('return-item', 'Return Item'),
        ('excel_export', 'Excel Export'),
        ('bulk_upload','Bulk Upload'),
        ('override','Override'),
        ('export-system-generated','Export System Generated'),
        ('view_salary_appraisals','View Salary Appraisals'),
        ('view_salary_requests','View Salary Requests'),
        ('lock_unlock_attendance','Lock Unlock Attendance'),
        ('create_hrm_user','Create HRM User'),
        ('location-permission','Location Permission'),
        ('audit-view','Audit View'),
        ('account_code_edit','Account Code Edit'),
        ('audit-view-model','Audit View Model'),
        ('submit','Submit'),
        ('resubmit','Resubmit'),
        ('remove','Remove'),
        ('cancel','Cancel'),
        ('publish','Publish'),
        ('re-draft','Re-Draft'),
        ('revise','Revise'),
        ('freeze','Freeze'),
        ('baseline','Baseline'),
        ('sync-actuals','Sync Actuals'),
        ('simulate','Simulate'),
        ('close','Close'),
        ('run','Run'), 
        ('verify','Verify'),
        # AP/AR money movement. Posting to the GL and releasing funds are distinct,
        # high-consequence capabilities and are kept separately grantable rather than
        # folded under 'approve'.
        ('post','Post'),
        ('release','Release'),
        ('allocate','Allocate'),
        ('reschedule','Reshedule'),
        ('baseline','Baseline')
    )

    name = models.CharField(max_length=100, choices=CHOICE_LIST, null=False, blank=False, unique=True)
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = 'Action'
        verbose_name_plural = 'Actions'
        ordering = ['name']

    def __str__(self):
        return f"{self.get_name_display()}"

class Permission(models.Model):
    """
    Represents specific permissions (feature + actions combination)
    """
    company = models.ManyToManyField(Company,related_name='permissions')
    feature = models.ForeignKey(Feature, on_delete=models.CASCADE, null=False, blank=False, 
                               related_name='permissions')
    actions = models.ManyToManyField(Action, related_name='permissions')
    permission_name = models.CharField(max_length=200,null=True,blank=True, help_text="Descriptive name for this permission")
    description = models.TextField(null=True, blank=True)
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = 'Permission'
        verbose_name_plural = 'Permissions'
        ordering = ['feature__name', 'permission_name']

    def __str__(self):
        actions_list = ", ".join([action.get_name_display() for action in self.actions.all()])
        return f"{self.feature.name} - {self.permission_name} ({actions_list})"

    def clean(self):
        # Ensure at least one action is selected (this will be enforced in admin/forms)
        super().clean()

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
    Links roles with their permissions
    """
    role = models.ForeignKey(Role, on_delete=models.CASCADE, null=False, blank=False, 
                            related_name='role_permissions')
    permission = models.ManyToManyField(Permission, related_name='role_permissions')
    granted_by = models.ForeignKey(HRMUser, on_delete=models.SET_NULL, null=True, blank=True,
                                  help_text="User who granted this permission")
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = 'Role Permission'
        verbose_name_plural = 'Role Permissions'
        ordering = ['role__name', 'permission__feature__name']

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
    effective_from = models.DateTimeField(auto_now_add=True)
    effective_to = models.DateTimeField(null=True, blank=True, help_text="Leave blank for permanent assignment")
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = 'User Role'
        verbose_name_plural = 'User Roles'
        ordering = ['user__username', 'role__name']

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

    user = models.ForeignKey(HRMUser, on_delete=models.CASCADE, blank=False, null=False)
    permission = models.ManyToManyField(Permission)
    
    permission_type = models.CharField(max_length=10, choices=PERMISSION_TYPE_CHOICES, default='GRANT')
    assigned_by = models.ForeignKey(HRMUser, on_delete=models.SET_NULL, null=True, blank=True,
                                   related_name='assigned_permissions', help_text="User who assigned this permission")
    effective_from = models.DateTimeField(auto_now_add=True)
    effective_to = models.DateTimeField(null=True, blank=True, help_text="Leave blank for permanent assignment")
    is_active = models.BooleanField(default=True)
    reason = models.TextField(null=True, blank=True, help_text="Reason for direct permission assignment")
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = 'User Permission'
        verbose_name_plural = 'User Permissions'
        ordering = ['user__username', 'permission__feature__name']

    def __str__(self):
        permission_names = ", ".join([perm.permission_name or f"{perm.feature.name}" for perm in self.permission.all()])
        return f"{self.user.username} → {permission_names} ({self.permission_type})"

    def clean(self):
        if self.effective_to and self.effective_to < self.effective_from:
            raise ValidationError("Effective to date cannot be before effective from date.")
        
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