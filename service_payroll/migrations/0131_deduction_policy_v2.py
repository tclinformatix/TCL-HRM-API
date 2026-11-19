"""
Deduction waterfall v2: TDS first, and each family's carried arrears collected just before
its current amount.

Every run that already exists is stamped ``deduction_policy_version = 1`` so editing one
keeps the order it was calculated with; the field's default then moves to ``2`` for runs
created from here on.
"""

from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('service_payroll', '0130_merge_20261020_1037'),
    ]

    operations = [
        migrations.AddField(
            model_name='payrollrun',
            name='deduction_policy_version',
            field=models.PositiveSmallIntegerField(default=1),
        ),
        migrations.AlterField(
            model_name='payrollrun',
            name='deduction_policy_version',
            field=models.PositiveSmallIntegerField(default=2),
        ),
        migrations.AddField(
            model_name='outstandingdeductions',
            name='outstanding_families',
            field=models.JSONField(blank=True, default=dict, null=True),
        ),
        migrations.AddField(
            model_name='outstandingdeductionssystemgenerated',
            name='outstanding_families',
            field=models.JSONField(
                blank=True, default=dict, null=True,
                help_text='The deduction family each carried key was raised from. See '
                          'OutstandingDeductions.outstanding_families.'),
        ),
    ]
