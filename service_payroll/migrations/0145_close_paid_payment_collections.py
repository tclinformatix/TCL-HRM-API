"""
Close early payout requests whose salary was already paid through payroll. See 0144.

Before 0144, paying a salary through Payroll Disbursement (or an emergency record) left that
employee's early payout request for the run open: DRAFT, PENDING or APPROVED. This applies
the rule the live hook (``utils_payroll_payment_collection.resolution.on_payment_recorded``)
now applies on every payment:

* the employee's PayrollRecord for the request's run is paid in full;
* APPROVED -> PAID, DRAFT / PENDING -> CANCELLED;
* ``auto_closed_from`` keeps the earlier status, so a payroll reversal reopens it;
* ``auto_closed_at`` is when the salary's last payment was recorded.

Historical models fire none of the status-sync signals, so the ERP signatory snapshot is
closed here explicitly (``status_only``: it updates an existing snapshot and never creates
one, so a DRAFT that never reached ERP is unaffected).
"""

from django.db import migrations
from django.utils import timezone

TASK_TYPE = 'payroll_payment_collection'
CLOSE_TO = {'DRAFT': 'CANCELLED', 'PENDING': 'CANCELLED', 'APPROVED': 'PAID'}
ERP_STATUS = {'PAID': 'paid', 'CANCELLED': 'cancelled'}


def forwards(apps, schema_editor):
    Collection = apps.get_model('service_payroll', 'PayrollPaymentCollection')
    PayrollRecord = apps.get_model('service_payroll', 'PayrollRecord')
    Payment = apps.get_model('service_payroll', 'PayrollRecordPayment')

    collections = (Collection.objects.select_related('employee')
                   .filter(status__in=tuple(CLOSE_TO)).order_by('pk'))
    for collection in collections:
        record = PayrollRecord.objects.filter(
            payroll_run_id=collection.payroll_run_id, employee_id=collection.employee_id,
        ).first()
        if record is None or not record.is_paid:
            continue

        last_payment = (Payment.objects
                        .filter(payroll_record_id=record.pk, status='POSTED')
                        .order_by('-created_at').values_list('created_at', flat=True).first())
        previous = collection.status
        collection.status = CLOSE_TO[previous]
        collection.auto_closed_from = previous
        collection.auto_closed_at = last_payment or timezone.now()
        collection.save(update_fields=['status', 'auto_closed_from', 'auto_closed_at',
                                       'updated_at'])

        if previous != 'DRAFT':
            from signatory_bridge.push import push_hrm_task
            push_hrm_task(
                TASK_TYPE, collection.pk, 'updated', collection.employee.employee_company_id,
                status=ERP_STATUS[collection.status], status_only=True,
            )
        print(f'\n    early payout #{collection.pk} ({collection.employee.employee_id}): '
              f'{previous} -> {collection.status}', end='')


class Migration(migrations.Migration):

    dependencies = [
        ('service_payroll', '0144_payment_collection_auto_close'),
        ('sync_provider', '0004_integration_identity'),
    ]

    operations = [
        # Reverse is a no-op: 0144's reverse drops the fields this fills.
        migrations.RunPython(forwards, migrations.RunPython.noop),
    ]
