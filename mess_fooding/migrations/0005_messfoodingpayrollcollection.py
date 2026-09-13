"""Record what payroll collected for meals, per header and therefore per cost centre.

Payroll withheld mess fooding, flipped the header to COLLECTED and credited the money to a
cost centre in ERP — and nothing on the mess fooding pages could say any of that had
happened. Approval writes one row here per header it charged; the accrual voucher is found
later by its natural key on the run, so no column here has to be kept in sync with ERP.

Additive: an empty table simply means no run has been approved since this shipped. Past runs
are not backfilled — the per-employee collected amounts they withheld are still on their
payroll records, but attributing them to headers after the fact would invent a history the
vouchers were not built from.
"""

import django.core.validators
from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):

    dependencies = [
        ('service_payroll', '0115_outstanding_deduction_sources'),
        ('mess_fooding', '0004_alter_messfoodingheader_status'),
    ]

    operations = [
        migrations.CreateModel(
            name='MessFoodingPayrollCollection',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('amount', models.DecimalField(decimal_places=2, default=0, max_digits=14, validators=[django.core.validators.MinValueValidator(0)])),
                ('debited_amount', models.DecimalField(decimal_places=2, default=0, max_digits=14, validators=[django.core.validators.MinValueValidator(0)])),
                ('employee_count', models.PositiveIntegerField(default=0)),
                ('collected_at', models.DateTimeField(auto_now_add=True)),
                ('updated_at', models.DateTimeField(auto_now=True)),
                ('mess_fooding_header', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='payroll_collections', to='mess_fooding.messfoodingheader')),
                ('payroll_run', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='mess_fooding_collections', to='service_payroll.payrollrun')),
            ],
            options={
                'verbose_name': 'Mess Fooding Payroll Collection',
                'ordering': ['-collected_at'],
                'indexes': [models.Index(fields=['payroll_run'], name='mess_foodin_payroll_684bdb_idx')],
                'unique_together': {('mess_fooding_header', 'payroll_run')},
            },
        ),
    ]
