from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('employee', '0042_remove_employeeresignation_legacy_notice_period_type_and_more'),
    ]

    operations = [
        migrations.AddField(
            model_name='employeeresignation',
            name='created_by_hr',
            field=models.BooleanField(default=False),
        ),
    ]
