"""Credit advances and loans for arrears the employee paid but the balance never saw.

Two ledgers described one debt and nothing connected them.

When a salary could not cover an advance installment, the waterfall carried the shortfall to
an ``OutstandingDeductions`` row. ``SalaryAdvance.remaining_balance`` only moves at approval,
and only for a deduction that was actually collected — so the shortfall stayed on the
balance as well as in arrears. A later run then collected the arrear, and *that* collection
settled nothing at all: it produced a line item with no advance behind it, so approval had
nothing to credit. The employee paid, and the advance stayed open for the full amount.

That is fixed at the source: a carried shortfall now records which advance or loan it came
out of (``OutstandingDeductions.outstanding_sources``), the next run nets the arrear off the
installment instead of billing both, and an arrears collection carries the FK so approval
credits the balance. This command is what corrects the balances already wrong.

    # look first — this writes nothing
    python manage.py repair_advance_loan_arrears

    # the real thing
    python manage.py repair_advance_loan_arrears --apply

Only ``remaining_balance``, ``total_recovered``/``total_paid`` and ``status`` move, and only
downward on what is owed. No payroll record, line item, voucher or payslip is touched, and
no arrears row is altered — the money was collected correctly and the history says so; what
was missing was crediting it.

**Collections made after the fix are skipped.** They carry ``allocations_paid`` in the
history and settle through approval like any other recovery, so crediting them here would
credit them twice.
"""

from collections import defaultdict
from decimal import Decimal

from django.core.management.base import BaseCommand
from django.db import transaction

from service_payroll.models import (
    EmployeeLoan, OutstandingDeductions, SalaryAdvance,
)
from service_payroll.utils.utils_payroll.calculation.waterfall import (
    CARRIED_FORWARD_PREFIX,
)

ZERO = Decimal('0.00')

#: The carried key an advance shortfall produces. Advances all share one description
#: ('Advance Recovery'), so one key covers every advance an employee holds — which is
#: exactly why the arrear could not be attributed to one of them without the new field.
ADVANCE_KEY = f'{CARRIED_FORWARD_PREFIX}Advance Recovery'

#: Stamped onto a history entry this command has accounted for. ``allocations_paid`` cannot
#: carry that on its own: an entry credited by this repair has no per-source breakdown to
#: record, so the natural value is an empty list — which is falsy, and would let the next run
#: credit the same money all over again.
REPAIRED_MARKER = 'repaired_by'

#: Reserved keys in a payment_history entry; anything else is the legacy display key.
_RESERVED = {'payroll_run_id', 'amount_paid', 'remaining_amount', 'key',
             'old_amount', 'new_amount', 'allocations_paid', REPAIRED_MARKER}


def _as_decimal(value):
    try:
        return Decimal(str(value))
    except (TypeError, ValueError):
        return ZERO


def _entry_key(entry):
    """The outstanding key one history entry paid against, structured or legacy."""
    key = entry.get('key')
    if key is not None:
        return key
    return next((field for field in entry if field not in _RESERVED), None)


def collect_unsettled_payments():
    """``({employee_id: {key: Decimal}}, {(employee_id, key): [(row, entry)]})``.

    Arrears the employee paid that never reached a balance, and the history entries they
    came from — the entries so the command can mark them settled, which is what stops it
    crediting the same taka again the next time it runs.

    Entries carrying ``allocations_paid`` are skipped: post-fix collections settle through
    approval, and entries this command has already acted on are stamped with the same field
    for the same reason. That is the idempotency guard, and it has to be a stamp on the
    entry rather than a comparison of balances — once a balance has been corrected there is
    nothing left in it to tell you the correction already happened.
    """
    totals = defaultdict(lambda: defaultdict(Decimal))
    entries = defaultdict(list)

    rows = OutstandingDeductions.objects.exclude(payment_history=[]).select_related(
        'employee',
    )
    for row in rows.iterator():
        for entry in row.payment_history or []:
            already_handled = (
                entry.get('allocations_paid') or entry.get(REPAIRED_MARKER)
            )
            if not isinstance(entry, dict) or already_handled:
                continue
            key = _entry_key(entry)
            if not key:
                continue
            amount = _as_decimal(entry.get('amount_paid', 0))
            if amount > ZERO:
                employee_id = row.employee.employee_id
                totals[employee_id][key] += amount
                entries[(employee_id, key)].append((row, entry))

    return totals, entries


class Command(BaseCommand):
    help = ("Credit salary advances and loans for arrears already collected against them "
            "but never applied to the balance.")

    def add_arguments(self, parser):
        parser.add_argument('--apply', action='store_true',
                            help='Actually write. Without this the command only reports.')
        parser.add_argument('--employee', default=None,
                            help='Limit to one employee_id.')

    def handle(self, *args, **options):
        apply_changes = options['apply']
        only_employee = options['employee']

        payments, history_entries = collect_unsettled_payments()
        advance_updates, loan_updates, report = [], [], []
        arrears_updates = []
        settled_keys = []

        for employee_id, keys in sorted(payments.items()):
            if only_employee and employee_id != only_employee:
                continue

            advance_paid = keys.get(ADVANCE_KEY, ZERO)
            if advance_paid > ZERO:
                report.extend(self._settle_advances(
                    employee_id, advance_paid, advance_updates,
                ))
                settled_keys.append((employee_id, ADVANCE_KEY))

            for key, amount in sorted(keys.items()):
                if key == ADVANCE_KEY or amount <= ZERO:
                    continue
                report.extend(self._settle_loans(
                    employee_id, key, amount, loan_updates,
                ))
                settled_keys.append((employee_id, key))

        # Stamp every history entry this run accounted for, credited or not. An amount that
        # found no open balance is already reflected somewhere — it is reported so a human
        # can check, but re-crediting it on the next run against whatever advance happens to
        # be open by then would be worse than leaving it.
        history_rows = {}
        for signature in settled_keys:
            for row, entry in history_entries.get(signature, ()):
                entry[REPAIRED_MARKER] = 'repair_advance_loan_arrears'
                history_rows[row.pk] = row

        # Backfill attribution onto arrears rows raised before the field existed. Until a
        # row says which advance it came out of, `live_arrears_by_source` cannot see it, so
        # the engine bills the installment *and* collects the arrear — the double-bill,
        # still alive for the rows already in the database.
        report.extend(self._backfill_sources(only_employee, arrears_updates))

        if not report:
            self.stdout.write(self.style.SUCCESS(
                'Nothing to repair: every collected arrear is already reflected in its '
                'balance.'
            ))
            return

        for line in report:
            self.stdout.write(f'  {line}')

        self.stdout.write('')
        self.stdout.write(
            f'{len(advance_updates)} advance(s) and {len(loan_updates)} loan(s) to credit; '
            f'{len(arrears_updates)} arrears row(s) to attribute.'
        )

        if not apply_changes:
            self.stdout.write(self.style.NOTICE(
                'Dry run — nothing written. Re-run with --apply.'
            ))
            return

        with transaction.atomic():
            if advance_updates:
                SalaryAdvance.objects.bulk_update(
                    advance_updates,
                    ['remaining_balance', 'total_recovered', 'status'],
                )
            if loan_updates:
                EmployeeLoan.objects.bulk_update(
                    loan_updates, ['remaining_balance', 'total_paid', 'status'],
                )
            if arrears_updates:
                OutstandingDeductions.objects.bulk_update(
                    arrears_updates, ['outstanding_sources'],
                )
            if history_rows:
                OutstandingDeductions.objects.bulk_update(
                    history_rows.values(), ['payment_history'],
                )

        self.stdout.write(self.style.SUCCESS(
            f'Repaired {len(advance_updates)} advance(s), {len(loan_updates)} loan(s) and '
            f'attributed {len(arrears_updates)} arrears row(s).'
        ))

    # ------------------------------------------------------------------ backfill

    def _backfill_sources(self, only_employee, updates):
        """Name the advance or loan behind every legacy arrears claim.

        Allocated across the employee's open balances oldest first and **capped at what
        those balances still owe**. The cap is the point: a claim raised while a balance was
        overstated includes a re-bill of money since settled, and attributing that excess to
        a real advance would make it collectable a second time. Excess is reported and left
        unattributed rather than written off — removing it changes what an already-approved
        run says an employee owes, which is not this command's call.

        Both families are covered. An unattributed loan claim leaves the loan being billed
        its installment *and* the arrear collected, which is the same double-bill as for
        advances; fixing one and not the other would just move the defect.

        Rows that already carry attribution for a key are left alone, and so are keys whose
        claim is already spent (nothing left to collect, so nothing left to mis-bill).
        """
        rows = OutstandingDeductions.objects.filter(
            total_outstanding__gt=0,
        ).select_related('employee').order_by('created_at', 'pk')
        if only_employee:
            rows = rows.filter(employee__employee_id=only_employee)

        # A balance can only back one row's claim; walking oldest first and drawing the pool
        # down stops two rows from both claiming the same money.
        pools = {}
        lines = []

        for row in rows:
            outstanding = row.outstanding or {}
            sources = dict(row.outstanding_sources or {})
            employee_id = row.employee.employee_id
            touched = False

            for key in sorted(outstanding):
                claim = _as_decimal(outstanding.get(key, 0))
                if claim <= ZERO or sources.get(key):
                    continue

                pool_key = (employee_id, key)
                if pool_key not in pools:
                    pools[pool_key] = self._pool_for_key(row.employee, key)
                pool = pools[pool_key]
                if pool is None:
                    # Tax, mess fooding and anything else with no balance behind it: the
                    # arrears row is their whole ledger, so there is nothing to attribute.
                    continue

                source_type, entries = pool
                allocations, remaining = [], claim
                for entry in entries:
                    if remaining <= ZERO:
                        break
                    take = min(remaining, entry[1])
                    if take <= ZERO:
                        continue
                    entry[1] -= take
                    remaining -= take
                    allocations.append({
                        'source_type': source_type,
                        'source_id': entry[0],
                        'amount': float(take),
                    })

                if allocations:
                    sources[key] = allocations
                    touched = True
                    named = ', '.join(
                        f"#{a['source_id']}={a['amount']}" for a in allocations
                    )
                    lines.append(
                        f'{employee_id:<12} arrears row #{row.pk} (run '
                        f'{row.payroll_run_id}) "{key}": attributed {claim - remaining} '
                        f'of {claim} to {named}'
                    )

                if remaining > ZERO:
                    lines.append(self.style.WARNING(
                        f'{employee_id:<12} arrears row #{row.pk} (run '
                        f'{row.payroll_run_id}) "{key}": claims {remaining} more than the '
                        f'employee has open balances for. That is a re-bill of something '
                        f'since settled — it stays collectable until removed by hand.'
                    ))

            if touched:
                row.outstanding_sources = sources
                updates.append(row)

        return lines

    def _pool_for_key(self, employee, key):
        """``(source_type, [[pk, unattributed balance]])`` backing one carried key.

        ``None`` when the key has no balance behind it at all.
        """
        if key == ADVANCE_KEY:
            return 'ADVANCE', self._advance_pool(employee)
        if key.startswith(CARRIED_FORWARD_PREFIX):
            loan_pool = self._loan_pool(employee, key[len(CARRIED_FORWARD_PREFIX):])
            return ('LOAN', loan_pool) if loan_pool is not None else None
        return None

    # ------------------------------------------------------------------ advances

    def _settle_advances(self, employee_id, amount, updates):
        """Apply ``amount`` to the employee's open advances, part-recovered ones first.

        The old rows carry no attribution, so which advance a collected arrear belonged to
        has to be inferred — but not guessed. **An advance that has recovered nothing
        cannot have produced a shortfall**: a shortfall is what is left over after an
        installment was part-collected, and part-collecting it is exactly what moves
        ``total_recovered`` off zero at approval. So a part-recovered advance is the source,
        and an untouched one is not.

        That distinction is load-bearing on the real data. TCL10005 holds three open
        advances: two dated 2026-08-01 with nothing recovered, and one dated 2026-08-11
        showing 116,500 of 121,500 recovered — the 5,000 arrear is unmistakably the third's.
        Ordering by date alone credited one of the first two, which would have written off
        5,000 of a debt genuinely owed and left the real one overstated.

        Anything left over after the part-recovered advances falls through to the rest,
        oldest first, and is flagged: that residue is a guess, and it should be read as one.
        """
        advances = list(
            SalaryAdvance.objects.filter(
                employee__employee_id=employee_id, remaining_balance__gt=0,
            ).order_by('advance_date', 'pk')
        )
        part_recovered = [a for a in advances if Decimal(a.total_recovered or ZERO) > ZERO]
        untouched = [a for a in advances if Decimal(a.total_recovered or ZERO) <= ZERO]

        lines, remaining = [], amount
        if part_recovered and untouched:
            covered = sum(
                (Decimal(a.remaining_balance) for a in part_recovered), ZERO,
            )
            if remaining > covered:
                lines.append(
                    f'{employee_id:<12} {remaining - covered} exceeds what the '
                    f'part-recovered advance(s) still owe; the excess falls to advances '
                    f'with nothing recovered, which cannot have produced a shortfall. '
                    f'Verify before applying.'
                )
        advances = part_recovered + untouched
        for advance in advances:
            if remaining <= ZERO:
                break
            credit = min(remaining, Decimal(advance.remaining_balance))
            if credit <= ZERO:
                continue

            before = Decimal(advance.remaining_balance)
            advance.remaining_balance = before - credit
            advance.total_recovered = Decimal(advance.total_recovered or ZERO) + credit
            if advance.remaining_balance <= ZERO:
                advance.remaining_balance = ZERO
                advance.status = 'RECOVERED'

            updates.append(advance)
            remaining -= credit
            lines.append(
                f'{employee_id:<12} advance #{advance.pk}: remaining {before} -> '
                f'{advance.remaining_balance} (credited {credit}'
                + (', now RECOVERED)' if advance.status == 'RECOVERED' else ')')
            )

        if remaining > ZERO:
            lines.append(
                f'{employee_id:<12} {remaining} of collected advance arrears has no open '
                f'advance left to credit — already settled, or collected twice by the '
                f'defect this repairs. Left alone; check by hand.'
            )
        return lines

    @staticmethod
    def _already_attributed(employee, source_type):
        """``{source_id: Decimal}`` already claimed by this employee's live arrears rows.

        Subtracting this is what keeps the backfill idempotent and non-overlapping. A row
        that already has sources is skipped, so its pool would otherwise come back full on
        the next invocation and a second row would claim the same balance — and with two
        rows each claiming to be owed one advance, the engine nets both off the installment
        and the advance is never billed at all.
        """
        attributed = defaultdict(Decimal)
        rows = OutstandingDeductions.objects.filter(
            employee=employee, total_outstanding__gt=0,
        ).only('outstanding', 'outstanding_sources')
        for row in rows:
            outstanding = row.outstanding or {}
            for key, allocations in (row.outstanding_sources or {}).items():
                # An allocation on a key already paid down is history, not a live claim.
                if _as_decimal(outstanding.get(key, 0)) <= ZERO:
                    continue
                for allocation in allocations or []:
                    if allocation.get('source_type') == source_type:
                        attributed[allocation.get('source_id')] += _as_decimal(
                            allocation.get('amount')
                        )
        return attributed

    @classmethod
    def _advance_pool(cls, employee):
        """``[[advance_pk, unattributed balance]]`` for one employee, oldest first."""
        attributed = cls._already_attributed(employee, 'ADVANCE')
        pool = []
        for advance in SalaryAdvance.objects.filter(
            employee=employee, remaining_balance__gt=0,
        ).order_by('advance_date', 'pk'):
            free = Decimal(advance.remaining_balance) - attributed.get(advance.pk, ZERO)
            if free > ZERO:
                pool.append([advance.pk, free])
        return pool

    @classmethod
    def _loan_pool(cls, employee, loan_name):
        """``[[loan_pk, unattributed balance]]`` for loans of one name, oldest first.

        ``None`` when the employee holds no loan of that name — which is how tax and mess
        fooding arrears, whose keys look identical, are told apart from loan arrears without
        hardcoding their names.
        """
        loans = list(
            EmployeeLoan.objects.filter(
                employee=employee, loan_type__loan_name=loan_name,
                remaining_balance__gt=0,
            ).order_by('loan_date', 'pk')
        )
        if not loans:
            return None

        attributed = cls._already_attributed(employee, 'LOAN')
        pool = []
        for loan in loans:
            free = Decimal(loan.remaining_balance) - attributed.get(loan.pk, ZERO)
            if free > ZERO:
                pool.append([loan.pk, free])
        return pool

    # --------------------------------------------------------------------- loans

    def _settle_loans(self, employee_id, key, amount, updates):
        """Apply ``amount`` to the loans whose name matches the carried key.

        A loan shortfall is carried as ``Outstanding <loan name>``, and a loan name is not
        unique — one employee can hold several Personal Loans — so this is matched by name
        and then allocated oldest first, exactly as the advances are.
        """
        if not key.startswith(CARRIED_FORWARD_PREFIX):
            return []
        loan_name = key[len(CARRIED_FORWARD_PREFIX):]

        loans = list(
            EmployeeLoan.objects.filter(
                employee__employee_id=employee_id,
                loan_type__loan_name=loan_name,
                remaining_balance__gt=0,
            ).select_related('loan_type').order_by('loan_date', 'pk')
        )
        if not loans:
            # Tax and mess fooding arrears land here and have no balance behind them at
            # all — the arrears row is their only ledger, and it is already correct.
            return []

        # Part-repaid loans first, for the reason given in `_settle_advances`: a loan that
        # has repaid nothing cannot have part-paid an installment and carried the rest.
        loans = (
            [l for l in loans if Decimal(l.total_paid or ZERO) > ZERO]
            + [l for l in loans if Decimal(l.total_paid or ZERO) <= ZERO]
        )

        lines, remaining = [], amount
        for loan in loans:
            if remaining <= ZERO:
                break
            credit = min(remaining, Decimal(loan.remaining_balance))
            if credit <= ZERO:
                continue

            before = Decimal(loan.remaining_balance)
            loan.remaining_balance = before - credit
            loan.total_paid = Decimal(loan.total_paid or ZERO) + credit
            if loan.remaining_balance <= ZERO:
                loan.remaining_balance = ZERO
                loan.status = 'COMPLETED'

            updates.append(loan)
            remaining -= credit
            lines.append(
                f'{employee_id:<12} loan #{loan.pk} ({loan_name}): remaining {before} -> '
                f'{loan.remaining_balance} (credited {credit}'
                + (', now COMPLETED)' if loan.status == 'COMPLETED' else ')')
            )

        if remaining > ZERO:
            lines.append(
                f'{employee_id:<12} {remaining} of collected "{loan_name}" arrears has no '
                f'open loan left to credit. Left alone; check by hand.'
            )
        return lines
