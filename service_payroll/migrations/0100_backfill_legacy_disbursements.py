"""
Give every already-recoverable loan and advance a disbursement record.

Recovery has just moved from "approved" to "disbursed" (see EmployeeLoan.
RECOVERABLE_STATUSES). Without this migration that change would silently stop payroll
recovering from every loan and advance currently in flight — the balances would freeze and
nobody would be told why.

**The rule is: backfill exactly what was recoverable under the old filter.** Loans in
(APPROVED, ACTIVE) and advances in (APPROVED, PAID) — including APPROVED advances, which the
old filter did recover. Anything narrower changes live behaviour; anything wider starts
recovering from records that were never being recovered.

**No vouchers are posted for these.** This money was handed over before the integration
existed, so posting now would fabricate bank movements that never happened and put a
disbursement in a period that has probably been closed. `is_legacy_backfill` marks them so a
reconciliation can tell them from the ones that do have vouchers.

Reversible: the reverse drops the backfilled rows and puts the statuses back.
"""

from django.db import migrations


# What the old recovery filters selected, before RECOVERABLE_STATUSES.
LEGACY_LOAN_STATUSES = ('APPROVED', 'ACTIVE')
LEGACY_ADVANCE_STATUSES = ('APPROVED', 'PAID')


def backfill(apps, schema_editor):
    EmployeeLoan = apps.get_model('service_payroll', 'EmployeeLoan')
    SalaryAdvance = apps.get_model('service_payroll', 'SalaryAdvance')
    LoanDisbursement = apps.get_model('service_payroll', 'LoanDisbursement')
    AdvanceDisbursement = apps.get_model('service_payroll', 'AdvanceDisbursement')

    loans = list(EmployeeLoan.objects.filter(status__in=LEGACY_LOAN_STATUSES))
    LoanDisbursement.objects.bulk_create([
        LoanDisbursement(
            loan=loan,
            # The full approved amount: there was no partial-disbursement concept before
            # this, so a loan that was recoverable had, by definition, been handed over
            # whole.
            disbursed_amount=loan.loan_amount,
            # The loan's own date is the best evidence of when the money moved. There is no
            # better record — that absence is the reason this module exists.
            disbursement_date=loan.loan_date,
            payment_method='BANK',
            remarks='Backfilled on migration: disbursed before disbursement records existed.',
            status='POSTED',
            is_legacy_backfill=True,
        )
        for loan in loans
    ])
    # ACTIVE already means "being recovered"; only APPROVED needs moving, and it moves to
    # DISBURSED so the new filter picks it up.
    EmployeeLoan.objects.filter(status='APPROVED').update(status='DISBURSED')

    advances = list(SalaryAdvance.objects.filter(status__in=LEGACY_ADVANCE_STATUSES))
    AdvanceDisbursement.objects.bulk_create([
        AdvanceDisbursement(
            advance=advance,
            disbursed_amount=advance.advance_amount,
            disbursement_date=advance.advance_date,
            payment_method='BANK',
            remarks='Backfilled on migration: disbursed before disbursement records existed.',
            status='POSTED',
            is_legacy_backfill=True,
        )
        for advance in advances
    ])
    SalaryAdvance.objects.filter(status__in=LEGACY_ADVANCE_STATUSES).update(status='DISBURSED')

    print(f"\n    backfilled {len(loans)} loan and {len(advances)} advance disbursement(s)")


def unbackfill(apps, schema_editor):
    """
    Undo cleanly enough to re-run.

    Only rows this migration created are touched — anything disbursed since keeps its
    record, because that one has a voucher behind it.

    One deliberate asymmetry: advances that were PAID come back as APPROVED, not PAID. PAID
    is the legacy value being retired, and re-writing it on a reverse would put back a status
    no current code should produce. Both are recoverable under the old filter, so nothing
    about recovery changes either way.
    """
    EmployeeLoan = apps.get_model('service_payroll', 'EmployeeLoan')
    SalaryAdvance = apps.get_model('service_payroll', 'SalaryAdvance')
    LoanDisbursement = apps.get_model('service_payroll', 'LoanDisbursement')
    AdvanceDisbursement = apps.get_model('service_payroll', 'AdvanceDisbursement')

    loan_ids = list(
        LoanDisbursement.objects.filter(is_legacy_backfill=True)
        .values_list('loan_id', flat=True)
    )
    advance_ids = list(
        AdvanceDisbursement.objects.filter(is_legacy_backfill=True)
        .values_list('advance_id', flat=True)
    )

    LoanDisbursement.objects.filter(is_legacy_backfill=True).delete()
    AdvanceDisbursement.objects.filter(is_legacy_backfill=True).delete()

    EmployeeLoan.objects.filter(pk__in=loan_ids, status='DISBURSED').update(status='APPROVED')
    SalaryAdvance.objects.filter(pk__in=advance_ids, status='DISBURSED').update(status='APPROVED')


class Migration(migrations.Migration):

    dependencies = [
        ('service_payroll', '0099_alter_employeeloan_status_alter_salaryadvance_status_and_more'),
    ]

    operations = [
        migrations.RunPython(backfill, unbackfill),
    ]
