"""Attribute a carried-forward shortfall to the advance or loan it came out of.

Two ledgers described the same debt and neither could see the other. A salary advance
short-paid by the waterfall had its shortfall written to an ``OutstandingDeductions`` row,
but ``SalaryAdvance.remaining_balance`` only moves at approval and only for an installment
actually collected — so the shortfall stayed in the balance as well. The next run then
re-derived a fresh installment from that balance and billed money it was already owed as
arrears: the same taka in this month's "Advance Recovery" column and last month's arrears
at once, collected twice whenever the salary could cover both.

The new field records ``{key: [{source_type, source_id, amount}]}``, which lets the next run
net the arrear off the installment instead of billing both, and lets approval credit the
balance when the arrear is finally collected.

Rows written before this migration get ``{}`` and keep their existing behaviour — there is
nothing to backfill, because the attribution was never recorded and cannot be recovered from
the row. Balances already overstated by the old behaviour are corrected separately by
``manage.py repair_advance_loan_arrears``.
"""

from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('service_payroll', '0114_unrecorded_attendance_rule'),
    ]

    operations = [
        migrations.AddField(
            model_name='outstandingdeductions',
            name='outstanding_sources',
            field=models.JSONField(blank=True, default=dict, null=True),
        ),
        migrations.AddField(
            model_name='outstandingdeductionssystemgenerated',
            name='outstanding_sources',
            field=models.JSONField(blank=True, default=dict, help_text='Which advance or loan each carried amount came out of. See OutstandingDeductions.outstanding_sources.', null=True),
        ),
    ]
