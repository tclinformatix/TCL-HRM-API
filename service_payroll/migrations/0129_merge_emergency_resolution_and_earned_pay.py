from django.db import migrations


class Migration(migrations.Migration):
    """Joins the emergency-advance resolution chain (0124-0126) and the earned-pay chain
    (0124-0128), which both branched from 0123. Neither touches the other's models."""

    dependencies = [
        ('service_payroll', '0126_emergency_record_resolution_cleanup'),
        ('service_payroll', '0128_backfill_payroll_record_working_location'),
    ]

    operations = []
