# Kept apart from 0041 so the NOT NULL change does not run in the same
# transaction as 0041's row updates (Postgres refuses to ALTER a table with
# pending deferred FK trigger events).

from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):

    dependencies = [
        ('employee', '0041_companyresignationpolicysettings_and_more'),
    ]

    operations = [
        migrations.RemoveField(
            model_name='employeeresignation',
            name='legacy_notice_period_type',
        ),
        migrations.AlterField(
            model_name='employeeresignation',
            name='notice_period_type',
            field=models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='employee_resignation', to='employee.companyresignationpolicysettings'),
        ),
    ]
