"""
Step 3 of 3: the constraints and indexes themselves.

Safe to apply only because 0037 has already made the data satisfy them.
"""

from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('employee', '0037_hierarchy_repair_data'),
    ]

    operations = [
        migrations.AddConstraint(
            model_name='employeereportinghierarchy',
            constraint=models.UniqueConstraint(
                fields=('employee', 'hierarchy_level'),
                condition=models.Q(is_active=True),
                name='uniq_active_employee_level',
            ),
        ),
        migrations.AddConstraint(
            model_name='employeereportinghierarchy',
            constraint=models.UniqueConstraint(
                fields=('employee', 'manager'),
                condition=models.Q(is_active=True),
                name='uniq_active_employee_manager',
            ),
        ),
        migrations.AddConstraint(
            model_name='employeereportinghierarchy',
            constraint=models.UniqueConstraint(
                fields=('employee',),
                condition=models.Q(is_active=True, is_primary=True),
                name='uniq_active_primary_manager',
            ),
        ),
        migrations.AddConstraint(
            model_name='employeereportinghierarchy',
            constraint=models.CheckConstraint(
                check=~models.Q(employee=models.F('manager')),
                name='hierarchy_no_self_report',
            ),
        ),
        migrations.AddIndex(
            model_name='employeereportinghierarchy',
            index=models.Index(fields=['manager', 'is_active'], name='emp_hier_manager_active_idx'),
        ),
        migrations.AddIndex(
            model_name='employeereportinghierarchy',
            index=models.Index(fields=['company', 'is_active'], name='emp_hier_company_active_idx'),
        ),
        migrations.AddIndex(
            model_name='employeereportinghierarchy',
            index=models.Index(fields=['employee', 'is_active'], name='emp_hier_employee_active_idx'),
        ),
    ]
