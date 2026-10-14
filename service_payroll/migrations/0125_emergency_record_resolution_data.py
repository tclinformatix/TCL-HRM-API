"""Carry existing emergency records over to UNRESOLVED / IN_PROGRESS / RESOLVED. See 0124."""

from django.db import migrations
from django.utils import timezone

ADVANCE_PAID_OUT = ('DISBURSED', 'PAID', 'RECOVERED')
ADVANCE_IN_FLIGHT = ('DRAFT', 'PENDING', 'APPROVED')


def forwards(apps, schema_editor):
    Record = apps.get_model('service_payroll', 'EmergencyAdvancePayout')
    Event = apps.get_model('service_payroll', 'EmergencyAdvancePayoutEvent')
    PayrollRecord = apps.get_model('service_payroll', 'PayrollRecord')
    Payment = apps.get_model('service_payroll', 'PayrollRecordPayment')
    Collection = apps.get_model('service_payroll', 'PayrollPaymentCollection')
    SyncIssue = apps.get_model('service_payroll', 'PayrollSyncIssue')

    def final_payment(payroll):
        return (Payment.objects.filter(payroll_run_id=payroll.payroll_run_id, employee_id=payroll.employee_id,
                                       status='POSTED')
                .order_by('-is_final', '-created_at').first())

    events = []
    for record in Record.objects.select_related('salary_advance', 'payroll_run').order_by('created_at'):
        events.append(Event(record=record, event='CREATED', message='Recorded.',
                            actor_id=record.created_by_id, created_at=record.created_at))
        record.amount_basis = {
            'PAYROLL_NET': 'PAYROLL_OUTSTANDING',
            'SALARY_DEFAULT': 'SALARY_DEFAULT',
        }.get(record.amount_basis, 'SALARY_DEFAULT' if record.suggested_amount is not None else None)

        old = record.status
        record.status, record.resolution_route, record.resolution_source = 'UNRESOLVED', None, None
        if old == 'DISBURSED':
            record.status, record.resolution_route, record.resolution_source = 'RESOLVED', 'PAYROLL', 'RECORD'
            record.resolved_at = record.disbursed_at or record.updated_at
            record.resolved_by_id = record.disbursed_by_id
            payroll = PayrollRecord.objects.filter(
                payroll_run_id=record.payroll_run_id, employee_id=record.employee_id).first()
            record.payroll_record = payroll
            record.payroll_payment = final_payment(payroll) if payroll else None
            events.append(Event(
                record=record, event='MIGRATED', actor_id=record.disbursed_by_id,
                created_at=record.resolved_at,
                message=(f'Paid from payroll {record.payroll_run.run_name if record.payroll_run else ""} '
                         'as an early payout (made before records were resolved separately).').strip()))
        elif old == 'MIGRATED':
            advance = record.salary_advance
            events.append(Event(
                record=record, event='ADVANCE_CREATED', actor_id=record.route_started_by_id,
                created_at=record.route_started_at or record.updated_at,
                message=f'Imported into salary advance #{record.salary_advance_id}.'
                if record.salary_advance_id else 'Imported into a salary advance that no longer exists.'))
            if advance is not None and advance.status in ADVANCE_PAID_OUT:
                record.status, record.resolution_route, record.resolution_source = 'RESOLVED', 'ADVANCE', 'ADVANCE'
                record.resolved_at = record.updated_at
            elif advance is not None and advance.status in ADVANCE_IN_FLIGHT:
                record.status, record.resolution_route = 'IN_PROGRESS', 'ADVANCE'

        if record.status != 'RESOLVED':
            payroll = (PayrollRecord.objects
                       .filter(employee_id=record.employee_id, payroll_run__pay_period_id=record.pay_period_id)
                       .exclude(payroll_run__status='CANCELLED')
                       .select_related('payroll_run').order_by('-payroll_run__created_at').first())
            if payroll and (payroll.is_paid or payroll.payroll_run.status == 'PAID'):
                paid_by_request = Collection.objects.filter(
                    payroll_run_id=payroll.payroll_run_id, employee_id=record.employee_id, status='PAID',
                ).exists()
                record.status, record.resolution_route = 'RESOLVED', 'PAYROLL'
                record.resolution_source = 'EARLY_PAYOUT_REQUEST' if paid_by_request else 'PAYROLL_EXTERNAL'
                record.payroll_record = payroll
                record.payroll_payment = final_payment(payroll)
                record.resolved_at = timezone.now()
                events.append(Event(record=record, event='AUTO_RESOLVED', created_at=timezone.now(),
                                    message='Resolved — the salary for the period had already been paid.'))
        elif record.resolution_route == 'ADVANCE':
            events.append(Event(record=record, event='RESOLVED', created_at=record.resolved_at,
                                message='Resolved — salary advance disbursed.'))
        record.save()

    open_keys = {}
    for record in Record.objects.filter(status__in=['UNRESOLVED', 'IN_PROGRESS']).order_by('created_at'):
        key = (record.employee_id, record.pay_period_id)
        if key in open_keys:
            raise RuntimeError(
                f'Emergency records #{open_keys[key]} and #{record.pk} would both be open for the same '
                'employee and pay period. Delete or resolve one of them, then run this migration again.')
        open_keys[key] = record.pk

    Event.objects.bulk_create(events)
    SyncIssue.objects.filter(source='emergency_advance', resolved_at__isnull=True).update(
        resolved_at=timezone.now())


class Migration(migrations.Migration):

    dependencies = [
        ('service_payroll', '0124_emergency_record_resolution'),
    ]

    operations = [
        migrations.RunPython(forwards, migrations.RunPython.noop),
    ]
