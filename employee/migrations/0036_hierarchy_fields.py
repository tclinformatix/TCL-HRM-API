"""
Step 1 of 3 for the reporting-hierarchy rework: add the new columns only.

Split from the constraints (0038) because the existing table already contains rows
that violate them -- duplicate active levels, duplicate active employee/manager
pairs. Adding fields and constraints in one migration would fail partway on any
real database. 0037 cleans the data in between.
"""

from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):

    dependencies = [
        ('business_company', '0001_initial'),
        ('employee', '0035_employeebasicinformation_employee_inactive_date_and_more'),
    ]

    operations = [
        migrations.AddField(
            model_name='employeereportinghierarchy',
            name='company',
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.CASCADE,
                related_name='employee_hierarchies',
                to='business_company.company',
                help_text='Company this reporting line belongs to, denormalised from the employee for scoping',
            ),
        ),
        migrations.AddField(
            model_name='employeereportinghierarchy',
            name='is_primary',
            field=models.BooleanField(
                default=False,
                help_text="Marks the line manager of record among an employee's active reporting lines",
            ),
        ),
        migrations.AddField(
            model_name='employeereportinghierarchy',
            name='effective_from',
            field=models.DateField(blank=True, null=True, help_text='Date this reporting line took effect'),
        ),
        migrations.AddField(
            model_name='employeereportinghierarchy',
            name='effective_to',
            field=models.DateField(
                blank=True, null=True,
                help_text='Date this reporting line ended. Set when the line is deactivated.',
            ),
        ),
        migrations.AddField(
            model_name='employeereportinghierarchy',
            name='created_at',
            field=models.DateTimeField(auto_now_add=True, null=True, blank=True),
        ),
        migrations.AddField(
            model_name='employeereportinghierarchy',
            name='updated_at',
            field=models.DateTimeField(auto_now=True, null=True, blank=True),
        ),
    ]
