"""Bring every salary already paid into the payment ledger.

Before partial disbursement a record was either paid in full or not at all, and the payment
lived on the record itself. For each record already marked paid this writes the one payment
that paid it — the whole net salary, on the date, method, account and batch the record
carries — and sets ``amount_paid`` to match. Afterwards every total that now reads the
ledger or ``amount_paid`` shows exactly what it showed from ``is_paid`` before.

The bank advice is recovered where it can be: an advice settled a batch when its
``disbursement_batch_seq`` names the record's batch and it has a line for the employee.

Idempotent: records that already have a payment row are skipped, so re-running after a
partial failure does not double anything. The reverse is a no-op — the rows describe
payments that really happened, and 0117's reverse drops the table anyway.
"""

from django.db import migrations
from django.db.models import F

BATCH = 500


def backfill_record_payments(apps, schema_editor):
    PayrollRecord = apps.get_model('service_payroll', 'PayrollRecord')
    PayrollRecordPayment = apps.get_model('service_payroll', 'PayrollRecordPayment')
    BankAdvice = apps.get_model('service_payroll', 'BankAdvice')

    already = set(
        PayrollRecordPayment.objects.exclude(payroll_record=None)
        .values_list('payroll_record_id', flat=True)
    )
    paid = (PayrollRecord.objects.filter(is_paid=True)
            .exclude(pk__in=already)
            .order_by('pk'))

    # ``{(run_id, batch_seq, employee_id): advice_id}`` for every settled advice.
    advice_for = {}
    for advice_id, run_id, batch_seq, employee_id in (
            BankAdvice.objects.exclude(disbursement_batch_seq='')
            .values_list('pk', 'payroll_run_id', 'disbursement_batch_seq',
                         'lines__employee_id')):
        if employee_id:
            advice_for[(run_id, batch_seq, employee_id)] = advice_id

    rows = []
    for record in paid.iterator(chunk_size=BATCH):
        rows.append(PayrollRecordPayment(
            payroll_run_id=record.payroll_run_id,
            employee_id=record.employee_id,
            payroll_record_id=record.pk,
            amount=record.net_salary,
            payment_date=record.payment_date or record.updated_at.date(),
            payment_method=record.payment_method or '',
            paid_from_account_id=record.paid_from_account_id or '',
            batch_seq=record.disbursement_batch_seq or '',
            bank_advice_id=advice_for.get(
                (record.payroll_run_id, record.disbursement_batch_seq, record.employee_id)),
            is_final=True,
            status='POSTED',
            is_backfilled=True,
        ))
        if len(rows) >= BATCH:
            PayrollRecordPayment.objects.bulk_create(rows)
            rows = []
    if rows:
        PayrollRecordPayment.objects.bulk_create(rows)

    PayrollRecord.objects.filter(is_paid=True).update(amount_paid=F('net_salary'))


class Migration(migrations.Migration):

    dependencies = [
        ('service_payroll', '0117_payroll_record_payment_hold'),
    ]

    operations = [
        migrations.RunPython(backfill_record_payments, migrations.RunPython.noop),
    ]
