from django.db import models

# Create your models here.

class EmployeeMigrationProxy(models.Model):
    class Meta:
        managed = False
        verbose_name = "KGeCom Employee Migration"
        verbose_name_plural = "KGeCom Employee Migrations"
        app_label = 'sync_provider'
