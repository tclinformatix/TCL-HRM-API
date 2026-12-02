"""
Partial disbursement: paying a salary in parts, and knowing what is left.

``PayrollUtils.mark_as_paid`` is still the one place money leaves; this module is what it
asks about amounts. A record used to be paid once, in full — the whole of ``net_salary`` on
one voucher — so "how much" never needed asking. Now a disburser may pay any part of what
is outstanding, and the rest later, and three things have to stay true across that:

* **Never more than is owed.** Every amount is checked against the record's outstanding
  balance, with the records locked for the duration, so two disbursers paying at once
  cannot between them pay a salary twice.
* **A retry is the same batch; a new payment is a new one.** ERP keys a voucher on the batch
  key HRM sends. A payment that fails in HRM after ERP committed must, when retried, reach
  the voucher ERP already has — and a second, genuinely separate part-payment of the same
  amount on the same day must not. See :func:`batch_seq_for`.
* **Nothing changes for a full payment.** When no amount is partial and nobody has been
  part-paid, the batch key, the payload and every downstream effect are exactly what they
  were before this module existed.

The ledger of what was paid is ``PayrollRecordPayment``; ``PayrollRecord.amount_paid`` is
its running total and ``is_paid`` still means paid in full.
"""

import hashlib
from decimal import Decimal, InvalidOperation

from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Case, Count, DecimalField, Exists, F, OuterRef, Q, Sum, When
from django.db.models.functions import Coalesce
from django.utils import timezone

CENT = Decimal('0.01')
ZERO = Decimal('0.00')

#: Who may see and pay salaries: the Payroll Disbursement page's own feature, or payroll
#: run management, which is where disbursing lived before that page existed. Either grants
#: it — the same OR the bank advice endpoints use — so nobody who could pay a run before
#: the page existed has lost the ability. Holding and releasing a salary is deliberately
#: *not* on this list; it belongs to ``payroll-disbursement`` alone.
DISBURSEMENT_FEATURES = ['payroll-disbursement', 'payroll-run-management']
HOLD_FEATURES = ['payroll-disbursement']


def paid_to_date_expr(prefix=''):
    """
    ``PayrollRecord.paid_to_date`` as a database expression, for aggregating.

    The whole net salary once a record is paid in full, else ``amount_paid`` — so a record
    marked paid by a route that predates the ledger still sums as paid.
    """
    return Case(
        When(**{f'{prefix}is_paid': True}, then=F(f'{prefix}net_salary')),
        default=F(f'{prefix}amount_paid'),
        output_field=DecimalField(max_digits=15, decimal_places=2),
    )


def money(value):
    """A Decimal to the cent, from whatever arrived."""
    return Decimal(str(value if value not in (None, '') else 0)).quantize(CENT)


def _shown(names, limit=5):
    shown = ', '.join(names[:limit])
    if len(names) > limit:
        shown += f' and {len(names) - limit} more'
    return shown


class PayrollDisbursementUtils:
    """Amounts, batch keys and the payment ledger for salary disbursement."""

    # ------------------------------------------------------------------ amounts

    @staticmethod
    def clean_amounts(records, amounts=None, advice=None):
        """
        ``{employee_id: Decimal}`` — what each record in the batch is paid this time.

        ``amounts`` maps employee ids to the part to pay; anyone left out is paid their
        whole outstanding balance, which is what an old caller that sends no amounts gets
        for everyone, and so exactly what it got before.

        Paying against a bank advice pays what the advice says. The letter told the bank an
        amount per person, and a payment that disagrees with it is the mistake the advice
        exists to catch — so a conflicting amount is refused, and so is a line that now
        asks for more than is owed (somebody was paid part of it another way since the
        letter was written; it has to be cancelled and raised again).

        Raises before anything is posted: every refusal here changes what the batch would
        be, and a changed batch is a different voucher.
        """
        amounts = {str(key): value for key, value in (amounts or {}).items()}
        by_employee = {str(record.employee_id): record for record in records}

        strangers = sorted(set(amounts) - set(by_employee))
        if strangers:
            raise ValidationError(
                f"Amounts were given for {len(strangers)} employee(s) who are not in this "
                f"batch: {_shown(strangers)}."
            )

        advice_amounts = None
        if advice is not None:
            # What is *left* on each line, not the line itself: a letter paid across two
            # batches pays each person's line once in total, never once per batch.
            from service_payroll.utils.bank_advice_templates.generation import line_progress
            progress = line_progress(advice)
            settled = sorted(str(employee_id) for employee_id, row in progress.items()
                             if row['settled'] and str(employee_id) in by_employee)
            if settled:
                raise ValidationError(
                    f"{len(settled)} employee(s) in this batch have already been paid what "
                    f"bank advice {advice.reference_no} instructed: {_shown(settled)}. "
                    f"Take them out of the batch."
                )
            advice_amounts = {
                str(employee_id): money(row['remaining'])
                for employee_id, row in progress.items()
            }

        cleaned = {}
        for employee_id, record in by_employee.items():
            outstanding = money(record.outstanding)

            if advice_amounts is not None and employee_id in advice_amounts:
                amount = advice_amounts[employee_id]
                if employee_id in amounts and money(amounts[employee_id]) != amount:
                    raise ValidationError(
                        f"{employee_id} is on bank advice {advice.reference_no} for "
                        f"{amount}, but {money(amounts[employee_id])} was asked for. A "
                        f"payment against an advice pays exactly what the bank was told."
                    )
                if amount > outstanding:
                    raise ValidationError(
                        f"Bank advice {advice.reference_no} asks for {amount} for "
                        f"{employee_id}, but only {outstanding} is still owed — part of it "
                        f"was paid since the advice was written. Cancel the advice and "
                        f"raise a new one."
                    )
                cleaned[employee_id] = amount
                continue

            raw = amounts.get(employee_id)
            if raw in (None, ''):
                cleaned[employee_id] = outstanding
                continue
            try:
                amount = Decimal(str(raw))
            except (InvalidOperation, ValueError, TypeError):
                raise ValidationError(f"'{raw}' is not a valid amount for {employee_id}.")
            if amount != amount.quantize(CENT):
                raise ValidationError(
                    f"{amount} for {employee_id} has more than two decimal places."
                )
            amount = amount.quantize(CENT)
            if amount <= ZERO:
                raise ValidationError(
                    f"The amount for {employee_id} must be more than zero (got {amount}). "
                    f"Leave them out of the batch instead."
                )
            if amount > outstanding:
                raise ValidationError(
                    f"{employee_id} is owed {outstanding}; {amount} cannot be paid."
                )
            cleaned[employee_id] = amount
        return cleaned

    @staticmethod
    def is_partial_batch(records, amounts):
        """Whether anything about this batch goes beyond "pay everyone in full, once"."""
        return any(
            money(record.amount_paid) > ZERO
            or amounts.get(str(record.employee_id), money(record.outstanding))
            != money(record.outstanding)
            for record in records
        )

    @classmethod
    def batch_seq_for(cls, payment_date, records, amounts):
        """
        The batch key for this payment, or ``None`` for the key a full payment always had.

        ``None`` tells ``build_disbursement_payload`` to use ``build_batch_seq`` as before —
        so a batch that pays everyone in full, none of them part-paid, keeps its old key and
        a retry of a payment started before this change still reaches its voucher.

        Otherwise each employee contributes ``id:amount:paid_before``. The amount makes two
        different part-payments different batches. ``paid_before`` is what separates two
        identical ones on the same day — the second sees the first in ``amount_paid`` — while
        a retry after HRM rolled back sees the same ``paid_before`` as the attempt it is
        retrying, because the rollback took the first attempt's ``amount_paid`` with it.
        """
        if not cls.is_partial_batch(records, amounts):
            return None
        parts = sorted(
            f"{record.employee_id}:{amounts[str(record.employee_id)]}:"
            f"{money(record.amount_paid)}"
            for record in records
        )
        material = f"{payment_date}|{','.join(parts)}"
        return hashlib.sha256(material.encode()).hexdigest()[:12]

    # ------------------------------------------------------------------ ledger

    @staticmethod
    def apply_payment(record, amount):
        """
        Add ``amount`` to what the record has been paid. Returns True when that finishes it.

        ``is_paid`` flips only here, and only once the whole net salary is covered.
        """
        record.amount_paid = money(record.amount_paid) + money(amount)
        record.is_paid = record.amount_paid >= money(record.net_salary)
        return record.is_paid

    @staticmethod
    def record_payment(record, amount, payment_date, *, advice=None, paid_by=None,
                       is_final=False):
        """Write the ledger row for one record's share of a batch."""
        from service_payroll.models import PayrollRecordPayment
        from service_payroll.utils.utils_emergency_advance_payout.resolution import on_payment_recorded

        payment = PayrollRecordPayment.objects.create(
            payroll_run_id=record.payroll_run_id,
            employee_id=record.employee_id,
            payroll_record=record,
            amount=money(amount),
            payment_date=payment_date,
            payment_method=record.payment_method or '',
            paid_from_account_id=record.paid_from_account_id or '',
            batch_seq=record.disbursement_batch_seq or '',
            bank_advice=advice,
            is_final=is_final,
            paid_by=paid_by,
        )
        # An emergency record waiting on this salary resolves (or notes a part payment).
        on_payment_recorded(payment)
        # An early payout request still open for this salary closes once it is paid in
        # full. After the emergency hook, so that one still reads the request as open.
        from service_payroll.utils.utils_payroll_payment_collection.resolution import (
            on_payment_recorded as close_collection_requests,
        )
        close_collection_requests(payment)
        return payment

    @staticmethod
    @transaction.atomic
    def settle_zero_net_records(payroll_run, *, settled_on=None, dry_run=False):
        """
        Mark paid every record whose whole salary went to deductions. Returns their ids.

        A record with a net salary of zero was paid - by the TDS, mess, loan or advance
        recovery that consumed it - and there is no cash left to move. It still has to be
        marked paid, or the run can never reach PAID: ERP refuses a voucher for nothing, and
        bank advices leave such people off the letter, so no disbursement ever picks them up.

        Each is settled with a zero ``PayrollRecordPayment`` under ``METHOD_SETTLED`` and no
        ERP call. Held records are left alone - a hold is somebody's decision not to close
        that salary yet - and settle when the hold is released. Only APPROVED and PAID runs:
        before approval the net salary can still change.
        """
        from service_payroll.models import PayrollRecord, PayrollRecordPayment, PayrollRecordSystemGenerated
        from service_payroll.utils.utils_payroll.utils_payroll_hold import PayrollHoldUtils

        if payroll_run.status not in ('APPROVED', 'PAID'):
            return []
        held = PayrollHoldUtils.active_hold_employee_ids(payroll_run)
        records = [
            record for record in (PayrollRecord.objects
                                  .select_for_update(of=('self',))
                                  .filter(payroll_run=payroll_run, is_paid=False,
                                          net_salary__lte=0)
                                  .order_by('pk'))
            if record.employee_id not in held
        ]
        if dry_run or not records:
            return [record.employee_id for record in records]

        settled_on = settled_on or payroll_run.pay_period.end_date
        for record in records:
            PayrollDisbursementUtils.apply_payment(record, ZERO)
            record.payment_date = settled_on
            record.payment_method = PayrollRecordPayment.METHOD_SETTLED
            record.save(update_fields=['is_paid', 'payment_date', 'amount_paid',
                                       'payment_method', 'updated_at'],
                        skip_recalculate=True)
            PayrollDisbursementUtils.record_payment(record, ZERO, settled_on, is_final=True)
        PayrollRecordSystemGenerated.objects.filter(
            payroll_run=payroll_run, employee_id__in=[r.employee_id for r in records],
        ).update(is_paid=True, payment_date=settled_on)
        PayrollDisbursementUtils.refresh_run_paid_status(payroll_run)
        return [record.employee_id for record in records]

    @staticmethod
    def refresh_run_paid_status(payroll_run):
        """
        Turn an APPROVED run PAID once every one of its records is paid. Returns the status.

        PAID only once every record is paid in full - so never while a salary is on hold,
        or only part of one has been paid.
        """
        from service_payroll.models import PayrollRecord

        if payroll_run.status != 'APPROVED':
            return payroll_run.status
        records = PayrollRecord.objects.filter(payroll_run=payroll_run)
        if records.exists() and not records.filter(is_paid=False).exists():
            payroll_run.status = 'PAID'
            payroll_run.save()
        return payroll_run.status

    @staticmethod
    def reverse_payments(payroll_run):
        """Mark every live payment of a run reversed. Returns how many."""
        from service_payroll.models import PayrollRecordPayment
        from service_payroll.utils.utils_emergency_advance_payout.resolution import on_payments_reversed

        reversed_count = PayrollRecordPayment.objects.filter(
            payroll_run=payroll_run, status=PayrollRecordPayment.STATUS_POSTED,
        ).update(status=PayrollRecordPayment.STATUS_REVERSED, reversed_at=timezone.now())
        # Advances converted into those payments are advances again, before the emergency
        # records see them (a converted advance's record follows its advance).
        from service_payroll.utils.utils_salary_advance.utils_advance_conversion import (
            restore_converted_advances,
        )
        restore_converted_advances(payroll_run)
        # Emergency records those payments resolved are open again.
        on_payments_reversed(payroll_run)
        # So are early payout requests those payments closed.
        from service_payroll.utils.utils_payroll_payment_collection.resolution import (
            on_payments_reversed as reopen_collection_requests,
        )
        reopen_collection_requests(payroll_run)
        return reversed_count

    # ------------------------------------------------------------------ reading

    @staticmethod
    def runs_needing_disbursement(queryset):
        """
        The runs a disburser has work on: approved, with someone not yet paid in full.

        An approved run turns PAID the moment its last record is paid, so this is nearly
        "APPROVED" by itself; the unpaid-record check keeps a run out of the queue in the
        instant between the two, and keeps it honest if the status is ever left behind.
        """
        from service_payroll.models import PayrollRecord

        unpaid = PayrollRecord.objects.filter(payroll_run=OuterRef('pk'), is_paid=False)
        return queryset.filter(status='APPROVED').filter(Exists(unpaid))

    @staticmethod
    def run_progress(run_ids):
        """
        ``{run_id: {...}}`` — how far each run's disbursement has got.

        Two grouped queries for any number of runs rather than one per run: records and
        holds are separate joins, and aggregating both in one query would multiply one by
        the other.
        """
        from service_payroll.models import PayrollRecord, PayrollRecordHold

        run_ids = list(run_ids)
        progress = {
            run_id: {
                'record_count': 0, 'net_total': ZERO, 'paid_total': ZERO,
                'outstanding_total': ZERO, 'paid_count': 0, 'partial_count': 0,
                'unpaid_count': 0, 'held_count': 0, 'held_amount': ZERO,
            }
            for run_id in run_ids
        }
        if not run_ids:
            return progress

        rows = (
            PayrollRecord.objects.filter(payroll_run_id__in=run_ids)
            .values('payroll_run_id')
            .annotate(
                record_count=Count('pk'),
                net_total=Coalesce(Sum('net_salary'), ZERO),
                paid_total=Coalesce(Sum(paid_to_date_expr()), ZERO),
                paid_count=Count('pk', filter=Q(is_paid=True)),
                partial_count=Count('pk', filter=Q(is_paid=False, amount_paid__gt=0)),
            )
        )
        for row in rows:
            entry = progress[row['payroll_run_id']]
            entry.update({
                'record_count': row['record_count'],
                'net_total': money(row['net_total']),
                'paid_total': money(row['paid_total']),
                'paid_count': row['paid_count'],
                'partial_count': row['partial_count'],
            })
            entry['outstanding_total'] = entry['net_total'] - entry['paid_total']
            entry['unpaid_count'] = (
                row['record_count'] - row['paid_count'] - row['partial_count'])

        held = {}
        for run_id, employee_id in (
                PayrollRecordHold.objects
                .filter(payroll_run_id__in=run_ids, status=PayrollRecordHold.STATUS_ACTIVE)
                .values_list('payroll_run_id', 'employee_id')):
            held.setdefault(run_id, set()).add(employee_id)
        for run_id, employee_ids in held.items():
            amount = (
                PayrollRecord.objects
                .filter(payroll_run_id=run_id, employee_id__in=employee_ids, is_paid=False)
                .aggregate(net=Coalesce(Sum('net_salary'), ZERO),
                           paid=Coalesce(Sum('amount_paid'), ZERO))
            )
            progress[run_id]['held_count'] = len(employee_ids)
            progress[run_id]['held_amount'] = money(amount['net']) - money(amount['paid'])

        for entry in progress.values():
            entry['paid_percent'] = (
                float(entry['paid_total'] / entry['net_total'] * 100)
                if entry['net_total'] else (100.0 if entry['record_count'] else 0.0)
            )
        return progress
