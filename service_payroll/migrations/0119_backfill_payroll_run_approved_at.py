"""
Give every approved or paid payroll run the approval date it should always have had.

The signatory handler flipped runs to APPROVED without stamping ``approved_at`` (loans and
advances were stamped), so every run approved through the chain shows no approval date.
The best record of when approval happened is the accrual voucher, which approval queues
straight away; failing that, the last signatory layer that approved it. A run with
neither keeps an empty date rather than a guessed one.

Idempotent: only runs with no ``approved_at`` are touched. The reverse is a no-op.
"""

from django.db import migrations


def backfill_approved_at(apps, schema_editor):
    PayrollRun = apps.get_model('service_payroll', 'PayrollRun')
    ERPVoucherReference = apps.get_model('service_payroll', 'ERPVoucherReference')
    ApprovalLayer = apps.get_model('service_payroll', 'PayrollSignatoryApprovalLayer')

    for run in PayrollRun.objects.filter(status__in=['APPROVED', 'PAID'], approved_at__isnull=True):
        accrual = (ERPVoucherReference.objects
                   .filter(source_type='PAYROLL_ACCRUAL', source_id=str(run.pk))
                   .order_by('created_at').first())
        approved_at, approved_by_id = None, None
        if accrual is not None:
            approved_at = accrual.created_at
        layer = (ApprovalLayer.objects
                 .filter(payroll_run_id=run.pk, status='Approved')
                 .order_by('-updated_at').first())
        if layer is not None:
            approved_at = approved_at or layer.updated_at
            approved_by_id = layer.action_by_id
        if approved_at is None:
            continue
        run.approved_at = approved_at
        update_fields = ['approved_at']
        if run.approved_by_id is None and approved_by_id:
            run.approved_by_id = approved_by_id
            update_fields.append('approved_by')
        run.save(update_fields=update_fields)


class Migration(migrations.Migration):

    dependencies = [
        ('service_payroll', '0118_backfill_payroll_record_payments'),
    ]

    operations = [
        migrations.RunPython(backfill_approved_at, migrations.RunPython.noop),
    ]
