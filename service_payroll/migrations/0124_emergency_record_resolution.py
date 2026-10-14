"""Emergency Advance & Early Payouts becomes record → resolve.

Records no longer pay anything when they are made. The old states are carried over:

* NOT_MIGRATED            → UNRESOLVED
* MIGRATED                → by the advance it was imported into: disbursed → RESOLVED via
                            advance; draft / pending / approved → IN_PROGRESS; rejected,
                            cancelled or gone → UNRESOLVED
* DISBURSED early payout  → RESOLVED via payroll, paid from the record

then any record still open whose salary is already paid in full is resolved, as it would be
now. Every record gets an event trail seeded from its timestamps, and the payroll sync issues
the old placeholders raised are closed: the record is no longer a payroll input.
"""

import django.db.models.deletion
from django.db import migrations, models
from django.utils import timezone

class Migration(migrations.Migration):

    dependencies = [
        ('employee', '0001_initial'),
        ('service_payroll', '0123_payroll_run_simulation'),
    ]

    operations = [
        migrations.RemoveConstraint(
            model_name='emergencyadvancepayout',
            name='uniq_not_migrated_emergency_advance_per_period',
        ),
        migrations.RenameField('emergencyadvancepayout', 'default_amount', 'suggested_amount'),
        migrations.RenameField('emergencyadvancepayout', 'amount_source', 'amount_basis'),
        migrations.RenameField('emergencyadvancepayout', 'migrated_advance', 'salary_advance'),
        migrations.RenameField('emergencyadvancepayout', 'migrated_at', 'route_started_at'),
        migrations.RenameField('emergencyadvancepayout', 'migrated_by', 'route_started_by'),
        migrations.AlterField(
            model_name='emergencyadvancepayout',
            name='amount_basis',
            field=models.CharField(blank=True, choices=[
                ('PAYROLL_OUTSTANDING', 'Outstanding net salary'), ('ADVANCE_HEADROOM', 'Advance limit'),
                ('SALARY_DEFAULT', 'Salary structure default')], max_length=30, null=True),
        ),
        migrations.AlterField(
            model_name='emergencyadvancepayout',
            name='status',
            field=models.CharField(choices=[
                ('UNRESOLVED', 'Unresolved'), ('IN_PROGRESS', 'In Progress'), ('RESOLVED', 'Resolved')],
                default='UNRESOLVED', max_length=20),
        ),
        migrations.AlterField(
            model_name='emergencyadvancepayout',
            name='payroll_run',
            field=models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL,
                                    related_name='emergency_advance_payouts', to='service_payroll.payrollrun'),
        ),
        migrations.AlterField(
            model_name='emergencyadvancepayout',
            name='route_started_by',
            field=models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL,
                                    related_name='emergency_advance_payouts_routed',
                                    to='employee.employeebasicinformation'),
        ),
        migrations.AddField(
            model_name='emergencyadvancepayout',
            name='resolution_route',
            field=models.CharField(blank=True, choices=[
                ('PAYROLL', 'Payroll Disbursement'), ('ADVANCE', 'Salary Advance')], max_length=20, null=True),
        ),
        migrations.AddField(
            model_name='emergencyadvancepayout',
            name='resolution_source',
            field=models.CharField(blank=True, choices=[
                ('RECORD', 'Paid from payroll on this record'),
                ('PAYROLL_EXTERNAL', 'Payroll disbursement (outside this record)'),
                ('EARLY_PAYOUT_REQUEST', 'Early payout request'),
                ('ADVANCE', 'Salary advance disbursed')], max_length=30, null=True),
        ),
        migrations.AddField(
            model_name='emergencyadvancepayout',
            name='payroll_record',
            field=models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL,
                                    related_name='emergency_advance_payouts', to='service_payroll.payrollrecord'),
        ),
        migrations.AddField(
            model_name='emergencyadvancepayout',
            name='payroll_payment',
            field=models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL,
                                    related_name='emergency_advance_payouts',
                                    to='service_payroll.payrollrecordpayment'),
        ),
        migrations.AddField(
            model_name='emergencyadvancepayout',
            name='resolved_at',
            field=models.DateTimeField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name='emergencyadvancepayout',
            name='resolved_by',
            field=models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL,
                                    related_name='emergency_advance_payouts_resolved',
                                    to='employee.employeebasicinformation'),
        ),
        migrations.CreateModel(
            name='EmergencyAdvancePayoutEvent',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('event', models.CharField(choices=[
                    ('CREATED', 'Recorded'), ('EDITED', 'Edited'), ('PAYROLL_PAID', 'Paid from payroll'),
                    ('PAYROLL_REVERSED', 'Payroll payment reversed'), ('ADVANCE_CREATED', 'Advance raised'),
                    ('ADVANCE_SUBMITTED', 'Advance submitted'), ('ADVANCE_APPROVED', 'Advance approved'),
                    ('ADVANCE_REJECTED', 'Advance rejected'), ('ADVANCE_DISBURSED', 'Advance disbursed'),
                    ('ADVANCE_VOIDED', 'Advance disbursement voided'), ('ADVANCE_RECOVERED', 'Advance recovered'),
                    ('ADVANCE_UPDATED', 'Advance updated'), ('ADVANCE_REMOVED', 'Advance deleted'),
                    ('RESOLVED', 'Resolved'), ('AUTO_RESOLVED', 'Resolved automatically'),
                    ('REOPENED', 'Reopened'), ('MIGRATED', 'Carried over')], max_length=30)),
                ('message', models.CharField(max_length=255)),
                ('payload', models.JSONField(blank=True, default=dict)),
                ('created_at', models.DateTimeField(default=timezone.now)),
                ('actor', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL,
                                            related_name='+', to='employee.employeebasicinformation')),
                ('record', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='events',
                                             to='service_payroll.emergencyadvancepayout')),
            ],
            options={
                'verbose_name': 'Emergency Record Event',
                'verbose_name_plural': 'Emergency Record Events',
                'ordering': ['created_at', 'pk'],
                'indexes': [models.Index(fields=['record', 'created_at'], name='service_pay_record__5bb078_idx')],
            },
        ),
    ]
