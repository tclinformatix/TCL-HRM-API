"""
Backfill ``earned_base_salary`` / ``earned_gross`` on every existing payroll record, and the
run totals that sum them.

Writes the two new columns only, through ``bulk_update`` - nothing is recalculated and no
``save()`` runs, so gross, deductions, net and payment state of finalized, approved and paid
runs are untouched. The arithmetic is inlined rather than imported: a migration must keep
producing the same result however the live helper changes later.
"""

from decimal import Decimal, ROUND_HALF_UP

from django.db import migrations

#: Mirrors ``attendance_rules.PENALTY_DESCRIPTIONS`` as of this migration.
PENALTY_DESCRIPTIONS = {'Late Deduction'}
BATCH_SIZE = 1000
ZERO = Decimal('0')


def _whole(value):
    return value.quantize(Decimal('1'), rounding=ROUND_HALF_UP)


def _unearned(attendance_deductions):
    total = ZERO
    for description, value in (attendance_deductions or {}).items():
        if description in PENALTY_DESCRIPTIONS:
            continue
        try:
            total += Decimal(str(value))
        except (ArithmeticError, ValueError, TypeError):
            continue
    return total


def _backfill_records(model):
    batch = []
    for record in model.objects.only(
        'pk', 'base_salary', 'total_allowances', 'attendance_deductions',
    ).iterator(chunk_size=BATCH_SIZE):
        earned_base = max(ZERO, Decimal(str(record.base_salary or 0))
                          - _unearned(record.attendance_deductions))
        record.earned_base_salary = _whole(earned_base)
        record.earned_gross = _whole(max(
            ZERO, earned_base + Decimal(str(record.total_allowances or 0)),
        ))
        batch.append(record)
        if len(batch) >= BATCH_SIZE:
            model.objects.bulk_update(batch, ['earned_base_salary', 'earned_gross'])
            batch = []
    if batch:
        model.objects.bulk_update(batch, ['earned_base_salary', 'earned_gross'])


def backfill(apps, schema_editor):
    from django.db.models import Sum

    PayrollRecord = apps.get_model('service_payroll', 'PayrollRecord')
    PayrollRecordSystemGenerated = apps.get_model('service_payroll', 'PayrollRecordSystemGenerated')
    PayrollRun = apps.get_model('service_payroll', 'PayrollRun')

    _backfill_records(PayrollRecord)
    _backfill_records(PayrollRecordSystemGenerated)

    live = dict(PayrollRecord.objects.values('payroll_run_id')
                .annotate(total=Sum('earned_gross')).values_list('payroll_run_id', 'total'))
    mirror = dict(PayrollRecordSystemGenerated.objects.values('payroll_run_id')
                  .annotate(total=Sum('earned_gross')).values_list('payroll_run_id', 'total'))

    runs = []
    for run in PayrollRun.objects.only('pk').iterator(chunk_size=BATCH_SIZE):
        run.total_earned_gross = _whole(live.get(run.pk) or ZERO)
        run.total_earned_gross_system_generated = _whole(mirror.get(run.pk) or ZERO)
        runs.append(run)
    PayrollRun.objects.bulk_update(
        runs, ['total_earned_gross', 'total_earned_gross_system_generated'],
        batch_size=BATCH_SIZE,
    )


class Migration(migrations.Migration):

    dependencies = [
        ('service_payroll', '0124_payroll_record_earned_gross'),
    ]

    operations = [
        migrations.RunPython(backfill, migrations.RunPython.noop),
    ]
