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
        ordering = ['name']

    def __str__(self):
        return f"PK: {self.pk} - Feature Name: {self.name}"

class Action(models.Model):

    CHOICE_LIST=(
        ('view', 'VIEW'),
        ('create', 'CREATE'),
        ('update', 'UPDATE'),
        ('delete', 'DELETE')        
    )

    name = models.CharField(max_length=10,choices=CHOICE_LIST,null=False,blank=False)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = 'Action'
        verbose_name_plural = 'Actions'
        ordering = ['name']

    def __str__(self):
        return f"PK: {self.pk} - Action Name: {self.name}"

class Permission(models.Model):

    feature = models.OneToOneField(Feature,on_delete=models.CASCADE,null=False,blank=False,related_name='permission')
    action = models.ManyToManyField(Action,related_name='permission')
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = 'Permission'
        verbose_name_plural = 'Permissions'
        ordering = ['feature__name']

    def __str__(self):
        return f"PK: {self.pk} - Feature Name: {self.feature.name} - Actions: {self.action.all()}"
    
class UserPermission(models.Model):

    user = models.OneToOneField(HRMUser,on_delete=models.CASCADE,blank=False,null=False,related_name='user_permission')
    permission = models.ManyToManyField(Permission,related_name='user_permission')

    class Meta:

        verbose_name = 'User Permission'
        verbose_name_plural = 'User Permissions'
        ordering = ['user__username','permission__feature__name']

    def __str__(self):
        return f"PK: {self.pk} - User: {self.user.username} - Permission: {self.permission.all()}"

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

    role = models.OneToOneField(Role,on_delete=models.CASCADE,null=False,blank=False,related_name='role_permission')
    permission = models.ManyToManyField(Permission,related_name='role_permission')
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = 'Role Permission'
        verbose_name_plural = 'RoleP ermissions'
        ordering = ['role__name']

    def __str__(self):
        return f"Role: {self.role.name} - Permissions: {self.permission.all()}"

class UserRole(models.Model):

    user = models.OneToOneField(HRMUser,on_delete=models.CASCADE,blank=False,null=False,related_name='user_role')
    role = models.ManyToManyField(Role,related_name='user_role')
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = 'User Role'
        verbose_name_plural = 'User Roles'
        ordering = ['user__username']

    def __str__(self):
        return f"Pk: {self.pk} - Username: {self.user.username} -  Role: {self.role.all()}"


