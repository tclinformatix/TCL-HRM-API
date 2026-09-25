"""Partial disbursement and salary holds.

``PayrollRecord.amount_paid`` is how much of the net salary has been paid so far, across
every batch; ``is_paid`` still means paid in full. ``PayrollRecordPayment`` is the ledger
behind it, one row per record per batch. ``PayrollRecordHold`` is HR stopping one
employee's salary in one run from being paid until it is released.

Existing paid records are brought into the ledger by 0118, so that every total reads the
same before and after.
"""

from django.db import migrations, models
import django.db.models.deletion
import django.utils.timezone


class Migration(migrations.Migration):

    dependencies = [
        ('employee', '0039_employee_search_columns'),
        ('service_payroll', '0116_arrears_owed_at_period_start'),
    ]

    operations = [
        migrations.AddField(
            model_name='payrollrecord',
            name='amount_paid',
            field=models.DecimalField(decimal_places=2, default=0, max_digits=15),
        ),
        migrations.CreateModel(
            name='PayrollRecordPayment',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('amount', models.DecimalField(decimal_places=2, max_digits=15)),
                ('payment_date', models.DateField()),
                ('payment_method', models.CharField(blank=True, default='', max_length=20)),
                ('paid_from_account_id', models.CharField(blank=True, default='', max_length=64)),
                ('batch_seq', models.CharField(blank=True, default='', max_length=32)),
                ('is_final', models.BooleanField(default=False)),
                ('status', models.CharField(choices=[('POSTED', 'Posted'), ('REVERSED', 'Reversed')], default='POSTED', max_length=10)),
                ('reversed_at', models.DateTimeField(blank=True, null=True)),
                ('is_backfilled', models.BooleanField(default=False)),
                ('created_at', models.DateTimeField(auto_now_add=True)),
                ('updated_at', models.DateTimeField(auto_now=True)),
                ('bank_advice', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='record_payments', to='service_payroll.bankadvice')),
                ('employee', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='payroll_record_payments', to='employee.employeebasicinformation')),
                ('paid_by', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to='employee.employeebasicinformation')),
                ('payroll_record', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='payments', to='service_payroll.payrollrecord')),
                ('payroll_run', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='record_payments', to='service_payroll.payrollrun')),
            ],
            options={
                'verbose_name': 'Payroll Record Payment',
                'verbose_name_plural': 'Payroll Record Payments',
                'ordering': ['payroll_run', 'employee', 'created_at'],
                'indexes': [models.Index(fields=['payroll_run', 'batch_seq'], name='service_pay_payroll_633472_idx'), models.Index(fields=['payroll_run', 'employee'], name='service_pay_payroll_7eceb0_idx')],
            },
        ),
        migrations.CreateModel(
            name='PayrollRecordHold',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('status', models.CharField(choices=[('ACTIVE', 'Active'), ('RELEASED', 'Released')], default='ACTIVE', max_length=10)),
                ('category', models.CharField(choices=[('DISCIPLINARY', 'Disciplinary action'), ('CLEARANCE_PENDING', 'Clearance pending'), ('DOCUMENTATION', 'Documentation pending'), ('ABSCONDING', 'Absconding / unreachable'), ('INVESTIGATION', 'Under investigation'), ('OTHER', 'Other')], default='OTHER', max_length=30)),
                ('reason', models.TextField()),
                ('held_at', models.DateTimeField(default=django.utils.timezone.now)),
                ('released_at', models.DateTimeField(blank=True, null=True)),
                ('release_note', models.TextField(blank=True, default='')),
                ('created_at', models.DateTimeField(auto_now_add=True)),
                ('updated_at', models.DateTimeField(auto_now=True)),
                ('employee', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='salary_holds', to='employee.employeebasicinformation')),
                ('held_by', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to='employee.employeebasicinformation')),
                ('payroll_record', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='holds', to='service_payroll.payrollrecord')),
                ('payroll_run', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='salary_holds', to='service_payroll.payrollrun')),
                ('released_by', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to='employee.employeebasicinformation')),
            ],
            options={
                'verbose_name': 'Payroll Salary Hold',
                'verbose_name_plural': 'Payroll Salary Holds',
                'ordering': ['-held_at'],
                'indexes': [models.Index(fields=['payroll_run', 'status'], name='service_pay_payroll_7a19c2_idx')],
            },
        ),
        migrations.AddConstraint(
            model_name='payrollrecordhold',
            constraint=models.UniqueConstraint(condition=models.Q(('status', 'ACTIVE')), fields=('payroll_run', 'employee'), name='one_active_salary_hold_per_run_employee'),
        ),
    ]
