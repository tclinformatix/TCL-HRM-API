"""What the employee owed as arrears when the pay period opened.

A payroll record could say what it raised as a shortfall and what it collected against an
older one, but never what was simply *owed* while it was being calculated. When the salary
was already exhausted the recovery returned early without touching a row, so a 555,555
advance appeared on no sheet at all — neither the month that billed it nor the month that
owed it.

**Existing records are not backfilled and cannot be.** The recovery draws its rows down in
place, so for any period already calculated the opening balance is gone. Old records carry
``{}`` and their sheets are unchanged.
"""

from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('service_payroll', '0115_outstanding_deduction_sources'),
    ]

    operations = [
        migrations.AddField(
            model_name='payrollrecord',
            name='arrears_owed_at_period_start',
            field=models.JSONField(blank=True, default=dict, null=True),
        ),
        migrations.AddField(
            model_name='payrollrecordsystemgenerated',
            name='arrears_owed_at_period_start',
            field=models.JSONField(blank=True, default=dict, null=True),
        ),
    ]
