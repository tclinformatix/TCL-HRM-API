"""Drop the fields of the old pay-on-the-spot flow and guard one open record per period."""

from django.db import migrations, models
from django.db.models import Q


class Migration(migrations.Migration):

    dependencies = [
        ('service_payroll', '0125_emergency_record_resolution_data'),
    ]

    operations = [
        migrations.RemoveField(model_name='emergencyadvancepayout', name='kind'),
        migrations.RemoveField(model_name='emergencyadvancepayout', name='payment_date'),
        migrations.RemoveField(model_name='emergencyadvancepayout', name='disbursed_at'),
        migrations.RemoveField(model_name='emergencyadvancepayout', name='disbursed_by'),
        migrations.AddConstraint(
            model_name='emergencyadvancepayout',
            constraint=models.UniqueConstraint(
                condition=Q(status__in=['UNRESOLVED', 'IN_PROGRESS']), fields=('employee', 'pay_period'),
                name='uniq_open_emergency_record_per_period'),
        ),
    ]
