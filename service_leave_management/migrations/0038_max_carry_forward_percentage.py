"""
Max carry forward becomes a percentage of the unused days instead of a day count.

The column is renamed and keeps its values (every policy was at 0 when this was
written); anything above 100 is clamped so the new 0-100 range holds.
"""
import django.core.validators
from django.db import migrations, models


def clamp_to_percentage(apps, schema_editor):
    CompanyLeavePolicy = apps.get_model('service_leave_management', 'CompanyLeavePolicy')
    CompanyLeavePolicy.objects.filter(max_carry_forward_percentage__gt=100).update(max_carry_forward_percentage=100)
    # PositiveSmallIntegerField adds a >= 0 check constraint.
    CompanyLeavePolicy.objects.filter(max_carry_forward_percentage__lt=0).update(max_carry_forward_percentage=0)


class Migration(migrations.Migration):

    dependencies = [
        ('service_leave_management', '0037_schedule_year_end_carry_forward'),
    ]

    operations = [
        migrations.RenameField(
            model_name='companyleavepolicy',
            old_name='max_carry_forward_days',
            new_name='max_carry_forward_percentage',
        ),
        migrations.RunPython(clamp_to_percentage, migrations.RunPython.noop),
        migrations.AlterField(
            model_name='companyleavepolicy',
            name='max_carry_forward_percentage',
            field=models.PositiveSmallIntegerField(
                default=0,
                help_text='Percentage of the unused days (available less pending) carried into next year, '
                          'rounded to the nearest whole day. 0 = nothing carries. Earned leave is also '
                          'held to max_earned_leave_balance.',
                validators=[
                    django.core.validators.MinValueValidator(0),
                    django.core.validators.MaxValueValidator(100),
                ],
            ),
        ),
    ]
