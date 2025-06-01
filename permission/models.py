from django.db import models
from authentication.models import HRMUser

# Create your models here.

class Feature(models.Model):

    name = models.CharField(max_length=1000,null=False,blank=False)
    description = models.TextField(null=True,blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = 'Feature'
        verbose_name_plural = 'Features'

    def __str__(self):
        return f"Feature Name: {self.name}"

class Action(models.Model):

    CHOICE_LIST=(
        ('view', 'VIEW'),
        ('create', 'CREATE'),
        ('update', 'UPDATE'),
        ('delete', 'DELETE')        
    )

    name = models.CharField(max_length=10,choices=CHOICE_LIST,null=False,blank=False)
    ordering = ['name']
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = 'Action'
        verbose_name_plural = 'Actions'

    def __str__(self):
        return f"Action Name: {self.name}"

class Permission(models.Model):

    feature = models.ForeignKey(Feature,on_delete=models.CASCADE,null=False,blank=False,related_name='permission')
    action = models.ForeignKey(Action,on_delete=models.CASCADE,null=False,blank=False,related_name='permission')
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = 'Permission'
        verbose_name_plural = 'Permissions'
        unique_together = ['feature', 'action']
        ordering = ['feature__name', 'action__name']

    def __str__(self):
        return f"Action Name: {self.action.name} - Feature Name: {self.feature.name}"
    
class UserPermission(models.Model):

    user = models.ForeignKey(HRMUser,on_delete=models.CASCADE,null=False,blank=False,related_name='user_permission')
    permission = models.ForeignKey(Permission,on_delete=models.CASCADE,null=False,blank=False,related_name='user_permission')
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = 'User Permission'
        verbose_name_plural = 'User Permissions'
        unique_together = ['user', 'permission']
        ordering = ['user__username', 'permission__feature__name']

    def __str__(self):
        return f"Username: {self.user.username} - Permission: {self.permission}"

class Role(models.Model):

    name = models.CharField(max_length=1000,null=False,blank=False)
    description = models.TextField(null=True,blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = 'Role'
        verbose_name_plural = 'Roles'
        ordering = ['name']

    def __str__(self):
        return f"PK: {self.pk} - Name: {self.name}"

class RolePermission(models.Model):

    role = models.ForeignKey(Role,on_delete=models.CASCADE,null=False,blank=False,related_name='role_permission')
    permission = models.ForeignKey(Permission,on_delete=models.CASCADE,blank=False,null=False,related_name='role_permission')
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = 'Role Permission'
        verbose_name_plural = 'RoleP ermissions'
        unique_together = ['role', 'permission']
        ordering = ['role__name', 'permission__feature__name']

    def __str__(self):
        return f"Role: {self.role.name} - Permission: {self.permission}"

class UserRole(models.Model):

    user = models.ForeignKey(HRMUser,on_delete=models.CASCADE,blank=False,null=False,related_name='user_role')
    role = models.ForeignKey(Role,on_delete=models.CASCADE,null=False,blank=False,related_name='user_role')
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = 'User Role'
        verbose_name_plural = 'User Roles'
        unique_together = ['user', 'role'] 
        ordering = ['user__username', 'role__name']

    def __str__(self):
        return f"Username: {self.user.username} - Role: {self.role.name}"


