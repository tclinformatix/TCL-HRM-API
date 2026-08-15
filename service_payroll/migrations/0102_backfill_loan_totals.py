"""
Set ``total_payable`` on existing loans, and give them a zero-interest schedule.

Two small things, both chosen so that no number anyone currently sees changes.

**total_payable.** The column defaults to 0, which would read as "this loan costs nothing"
on any screen showing it. Every existing loan predates interest, so what is payable is
exactly the principal.

**Schedules.** Existing loans get a flat schedule derived from their own
``installment_amount`` and ``total_installments``, with zero interest, and installments
already covered by ``total_paid`` are marked paid. Nothing reads these while
``LoanSettings.enable_interest`` is off — but the day a company turns it on, its existing
loans continue at exactly the installment they were already being deducted, instead of
suddenly having no schedule and falling back to a different calculation.

Deliberately does not run the amortization: that would re-derive the installment from the
principal and term, and for a loan whose ``installment_amount`` was set by hand the two can
differ. The stored installment is what the employee has been paying, so it is what the
schedule says.
"""

from decimal import Decimal, ROUND_HALF_UP

from dateutil.relativedelta import relativedelta
from django.db import migrations

ZERO = Decimal('0.00')


def money(value):
    return Decimal(str(value or '0')).quantize(Decimal('0.01'), rounding=ROUND_HALF_UP)


def backfill(apps, schema_editor):
    EmployeeLoan = apps.get_model('service_payroll', 'EmployeeLoan')
    LoanInstallmentSchedule = apps.get_model('service_payroll', 'LoanInstallmentSchedule')

    # No interest anywhere yet, so payable is principal.
    updated = EmployeeLoan.objects.filter(total_payable=0).count()
    for loan in EmployeeLoan.objects.filter(total_payable=0):
        loan.total_payable = loan.loan_amount
        loan.interest_outstanding = ZERO
        # .save() on a historical model does not run the real save(), so remaining_balance
        # is left exactly as it is — which is what we want.
        loan.save(update_fields=['total_payable', 'interest_outstanding'])

    rows = []
    scheduled = 0
    for loan in EmployeeLoan.objects.all():
        if LoanInstallmentSchedule.objects.filter(loan=loan).exists():
            continue
        installments = int(loan.total_installments or 0)
        if installments < 1 or money(loan.loan_amount) <= ZERO:
            continue

        first_due = loan.repayment_start_date or loan.loan_date
        each = money(loan.installment_amount) or money(loan.loan_amount / installments)

        # How much principal is already settled, so those installments start marked paid.
        paid_remaining = money(loan.total_paid)
        assigned = ZERO
        for index in range(installments):
            # The final installment carries whatever rounding is left, so the principal
            # components sum to the loan amount exactly and the loan can reach COMPLETED.
            if index == installments - 1:
                principal = money(loan.loan_amount) - assigned
            else:
                principal = min(each, money(loan.loan_amount) - assigned)
            assigned += principal

            covered = paid_remaining >= principal and principal > ZERO
            if covered:
                paid_remaining -= principal

            rows.append(LoanInstallmentSchedule(
                loan=loan,
                installment_no=index + 1,
                due_date=first_due + relativedelta(months=index),
                principal_component=principal,
                interest_component=ZERO,
                total_amount=principal,
                is_paid=covered,
                paid_amount=principal if covered else ZERO,
            ))
        scheduled += 1

    LoanInstallmentSchedule.objects.bulk_create(rows)
    print(f"\n    priced {updated} loan(s); scheduled {scheduled} loan(s), "
          f"{len(rows)} installment(s), all zero-interest")


def unbackfill(apps, schema_editor):
    """
    Drop only the zero-interest schedules this migration created.

    A schedule with interest on it was generated at disbursement by a company that has the
    feature on, and removing it would leave a priced loan with nothing to charge against.
    """
    LoanInstallmentSchedule = apps.get_model('service_payroll', 'LoanInstallmentSchedule')
    LoanInstallmentSchedule.objects.filter(interest_component=0).delete()


class Migration(migrations.Migration):

    dependencies = [
        ('service_payroll', '0101_employeeloan_interest_outstanding_and_more'),
    ]

    operations = [
        migrations.RunPython(backfill, unbackfill),
    ]
