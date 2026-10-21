"""
Reconcile one payroll run's vouchers between HRM and ERP, with HRM as the source of truth.

HRM holds the payroll (records, payment batches) and a reference row per voucher; ERP holds
the vouchers. Nothing kept the two halves together: a test HRM pointed at another ERP, or a
database restored on its own, left references to vouchers this ERP never had, and vouchers
here for batches this HRM never paid. On true_test, run 300's accrual was reversed in ERP
while HRM went on showing thirteen "live" disbursements that existed only as references.

``diff_run`` asks ERP for everything it holds for the run (``run-vouchers``) and classifies:

``STALE``           same journal entry, different number or status -> refresh the reference
``MISSING``         a reference ERP does not have -> mark it MISSING (kept for the audit)
``ADOPTABLE``       a live ERP voucher HRM has payments for but no reference -> record it
``FOREIGN``         a live ERP voucher HRM has nothing behind -> reverse it in ERP
``ACCRUAL_NEEDED``  the run is APPROVED/PAID and no accrual stands -> post it
``DISB_NEEDED``     an HRM payment batch with no voucher standing -> post it

``repair_run`` applies them in that order of safety: foreign vouchers come off first (a
disbursement before its accrual, which ERP enforces), references are corrected, and only then
is anything new posted - the accrual before the batches paid against it.
"""

import logging
from collections import OrderedDict
from dataclasses import dataclass, field
from decimal import Decimal

from django.db import transaction
from django.db.models import Q

from service_payroll.models import (
    ERPVoucherReference, PayrollRecordLocationChange, PayrollRecordPayment,
)

from .utils_erp_accounting_client import ERPAccountingClient, ERPAccountingError
from .utils_voucher_reference import disbursement_source_id, map_erp_status, record_posted

logger = logging.getLogger(__name__)

STALE, MISSING, ADOPTABLE, FOREIGN = 'STALE', 'MISSING', 'ADOPTABLE', 'FOREIGN'
ACCRUAL_NEEDED, DISB_NEEDED = 'ACCRUAL_NEEDED', 'DISB_NEEDED'

#: ERP statuses meaning the voucher is off the books for good.
_ERP_FINISHED = ('REVERSED', 'ARCHIVED')
_METHOD_SUFFIXES = ('-bank', '-cash', '-cheque')
_SOURCES = (ERPVoucherReference.SOURCE_PAYROLL_ACCRUAL, ERPVoucherReference.SOURCE_PAYROLL_DISB,
            ERPVoucherReference.SOURCE_PAYROLL_CC_RECLASS)


@dataclass
class Finding:
    kind: str
    source_type: str
    detail: str
    reference: object = None
    voucher: dict = None
    batch_seq: str = ''
    amount: Decimal = Decimal('0')
    outcome: str = ''

    def row(self):
        return {
            'kind': self.kind, 'source_type': self.source_type, 'detail': self.detail,
            'voucher_no': (self.voucher or {}).get('voucher_no') or getattr(self.reference, 'voucher_no', ''),
            'batch_seq': self.batch_seq, 'amount': str(self.amount), 'outcome': self.outcome,
        }


@dataclass
class RunDiff:
    payroll_run: object
    findings: list = field(default_factory=list)
    #: Neither side has ever recorded a voucher for this run: it was paid before payroll
    #: posted to the ledger, and its money reached ERP (if at all) by the opening-balance
    #: migration. Posting an accrual for it now would count that month twice.
    never_linked: bool = False

    @property
    def clean(self):
        return not self.findings

    def of(self, *kinds):
        return [f for f in self.findings if f.kind in kinds]


def _base_batch(batch_seq):
    """A mixed-method batch posts ``<seq>-cash`` and ``<seq>-bank``; both belong to ``<seq>``."""
    for suffix in _METHOD_SUFFIXES:
        if batch_seq.endswith(suffix):
            return batch_seq[:-len(suffix)]
    return batch_seq


def _run_references(run_id):
    run_id = str(run_id)
    return list(ERPVoucherReference.objects.filter(source_type__in=_SOURCES).filter(
        Q(source_id=run_id) | Q(source_id__startswith=f'{run_id}:')))


def _payment_batches(payroll_run):
    """``{batch_seq: {'amount', 'methods', 'count'}}`` for the run's cash payments."""
    batches = OrderedDict()
    payments = (PayrollRecordPayment.objects
                .filter(payroll_run=payroll_run, status=PayrollRecordPayment.STATUS_POSTED,
                        amount__gt=0)
                .exclude(payment_method=PayrollRecordPayment.METHOD_SETTLED)
                .exclude(batch_seq='')
                .order_by('payment_date', 'pk'))
    for payment in payments:
        batch = batches.setdefault(payment.batch_seq, {'amount': Decimal('0'), 'methods': set(), 'count': 0})
        batch['amount'] += payment.amount
        batch['methods'].add(payment.payment_method or '')
        batch['count'] += 1
    return batches


def fetch_run_vouchers(payroll_run, client=None):
    """ERP's vouchers for the run, or ``None`` when ERP did not answer in the expected shape."""
    client = client or ERPAccountingClient()
    payload = client.run_vouchers(payroll_run.company_id, payroll_run.pk)
    vouchers = payload.get('vouchers') if isinstance(payload, dict) else None
    return vouchers if isinstance(vouchers, list) else None


def diff_run(payroll_run, client=None, vouchers=None):
    """Classify every difference between HRM and ERP for this run. See the module docstring."""
    if vouchers is None:
        vouchers = fetch_run_vouchers(payroll_run, client)
        if vouchers is None:
            raise ERPAccountingError('ERP did not return the run vouchers.')
    diff = RunDiff(payroll_run)
    references = _run_references(payroll_run.pk)
    if not references and not vouchers:
        diff.never_linked = True
        return diff
    by_entry = {str(v['journal_entry_id']): v for v in vouchers}
    referenced = {str(r.journal_entry_id) for r in references if r.journal_entry_id}

    # 1. Every reference against what ERP holds.
    for reference in references:
        if not reference.journal_entry_id:
            continue  # a FAILED attempt: no voucher was ever named
        voucher = by_entry.get(str(reference.journal_entry_id))
        if voucher is None:
            if reference.status in ERPVoucherReference.LIVE_STATUSES:
                diff.findings.append(Finding(
                    MISSING, reference.source_type,
                    f'{reference.voucher_no or reference.journal_entry_id} is not in this ERP',
                    reference=reference, amount=reference.amount,
                    batch_seq=reference.source_id.split(':', 1)[1] if ':' in reference.source_id else ''))
            continue
        status = map_erp_status(voucher.get('status'), default=reference.status)
        if status != reference.status or (voucher.get('voucher_no') or '') != reference.voucher_no:
            diff.findings.append(Finding(
                STALE, reference.source_type,
                f'{reference.voucher_no or "-"} {reference.status} -> '
                f'{voucher.get("voucher_no")} {status}',
                reference=reference, voucher=voucher, amount=reference.amount))

    # 2. Every live ERP voucher HRM has no reference for.
    batches = _payment_batches(payroll_run)
    known_batches = set(batches) | {_base_batch(b) for b in batches}
    run_is_live = payroll_run.status in ('APPROVED', 'PAID')
    live_vouchers = [v for v in vouchers if v.get('status') not in _ERP_FINISHED]
    for voucher in live_vouchers:
        if str(voucher['journal_entry_id']) in referenced:
            continue
        source_type = voucher.get('source_type')
        amount = Decimal(str(voucher.get('amount') or 0))
        if source_type == ERPVoucherReference.SOURCE_PAYROLL_DISB:
            batch = voucher.get('batch_seq') or ''
            ours = batch in known_batches or _base_batch(batch) in known_batches
            kind = ADOPTABLE if ours and run_is_live else FOREIGN
            detail = (f'{voucher["voucher_no"]} pays batch {batch}, which HRM paid'
                      if kind == ADOPTABLE else
                      f'{voucher["voucher_no"]} pays batch {batch}, which this HRM never paid')
        elif source_type == ERPVoucherReference.SOURCE_PAYROLL_ACCRUAL:
            kind = ADOPTABLE if run_is_live else FOREIGN
            detail = (f'{voucher["voucher_no"]} accrues this run but HRM has no reference'
                      if kind == ADOPTABLE else
                      f'{voucher["voucher_no"]} accrues a run that is {payroll_run.status} in HRM')
            batch = ''
        else:
            record_id, _, change_id = (voucher.get('reclass_key') or '').partition(':')
            ours = PayrollRecordLocationChange.objects.filter(
                pk=change_id or 0, payroll_record_id=record_id or 0,
                payroll_run=payroll_run).exists() if record_id.isdigit() and change_id.isdigit() else False
            kind = ADOPTABLE if ours else FOREIGN
            detail = f'{voucher["voucher_no"]} reclass {voucher.get("reclass_key")}'
            batch = voucher.get('reclass_key') or ''
        diff.findings.append(Finding(kind, source_type, detail, voucher=voucher,
                                     batch_seq=batch, amount=amount))

    # 3. What HRM has that nothing in ERP stands for.
    standing = {str(v['journal_entry_id']): v for v in live_vouchers}
    foreign = {str(f.voucher['journal_entry_id']) for f in diff.of(FOREIGN)}
    covering = [v for key, v in standing.items() if key not in foreign]
    if run_is_live and not any(
            v.get('source_type') == ERPVoucherReference.SOURCE_PAYROLL_ACCRUAL for v in covering):
        held = [v for v in vouchers
                if v.get('source_type') == ERPVoucherReference.SOURCE_PAYROLL_ACCRUAL
                and not v.get('key_released') and v.get('status') in _ERP_FINISHED]
        detail = 'no accrual stands in ERP for this run'
        if held:
            detail += (f'; {held[0]["voucher_no"]} still holds the posting key, so ERP will '
                       'answer with it - reverse it with release_key first')
        diff.findings.append(Finding(ACCRUAL_NEEDED, ERPVoucherReference.SOURCE_PAYROLL_ACCRUAL, detail))
    covered = {v.get('batch_seq') for v in covering
               if v.get('source_type') == ERPVoucherReference.SOURCE_PAYROLL_DISB}
    covered |= {_base_batch(b) for b in covered if b}
    for batch_seq, batch in batches.items():
        if batch_seq in covered or _base_batch(batch_seq) in covered:
            continue
        diff.findings.append(Finding(
            DISB_NEEDED, ERPVoucherReference.SOURCE_PAYROLL_DISB,
            f'{batch["count"]} payment(s) by {", ".join(sorted(batch["methods"])) or "?"} '
            'with no voucher standing in ERP',
            batch_seq=batch_seq, amount=batch['amount']))
    return diff


# =============================================================================
# REPAIR
# =============================================================================

def build_disbursement_payload_from_payments(payroll_run, batch_seq, submitted_by_employee_id=''):
    """
    The disbursement payload for a batch HRM has already paid, rebuilt from its payments.

    Same builder the live payment uses (``build_disbursement_payload``), fed from the
    ``PayrollRecordPayment`` rows instead of a request: the amounts actually paid, the
    method and account they left by, the original payment date and the original batch key -
    so the voucher ERP raises is the one it would have raised at the time.
    """
    from service_payroll.utils._utils_erp_accounting.utils_disbursement_instruction import (
        build_instruction,
    )
    from service_payroll.utils._utils_erp_accounting.utils_payroll_accounting import (
        build_disbursement_payload,
    )

    payments = list(PayrollRecordPayment.objects
                    .filter(payroll_run=payroll_run, batch_seq=batch_seq,
                            status=PayrollRecordPayment.STATUS_POSTED, amount__gt=0)
                    .select_related('payroll_record', 'payroll_record__employee')
                    .order_by('pk'))
    if not payments:
        raise ERPAccountingError(f'Batch {batch_seq} has no payments to post.')
    methods = {p.payment_method or p.payroll_record.payment_method for p in payments}
    if len(methods) != 1 or not next(iter(methods)):
        raise ERPAccountingError(
            f'Batch {batch_seq} mixes or omits payment methods ({sorted(methods)}); post it by hand.')
    method = next(iter(methods))
    if method == 'CHEQUE':
        raise ERPAccountingError(
            f'Batch {batch_seq} was paid by cheque. Re-posting would issue new cheque leaves; '
            'post it by hand in ERP.')
    accounts = {p.paid_from_account_id or p.payroll_record.paid_from_account_id for p in payments} - {''}
    raw = {'method': method}
    if len(accounts) == 1:
        raw['erp_cash_account_id' if method == 'CASH' else 'erp_bank_account_id'] = next(iter(accounts))

    records, amounts = OrderedDict(), {}
    for payment in payments:
        record = payment.payroll_record
        records[record.pk] = record
        key = str(record.employee.employee_id)
        amounts[key] = amounts.get(key, Decimal('0')) + payment.amount
    records = list(records.values())
    instruction = build_instruction(payroll_run, raw, employees=[r.employee for r in records])
    payment_date = min(p.payment_date for p in payments)
    return build_disbursement_payload(
        payroll_run, records, instruction, payment_date,
        submitted_by_employee_id=submitted_by_employee_id, amounts=amounts, batch_seq=batch_seq,
    )


def _adopt(finding, payroll_run):
    voucher = finding.voucher
    if finding.source_type == ERPVoucherReference.SOURCE_PAYROLL_DISB:
        source_id = disbursement_source_id(payroll_run.pk, finding.batch_seq)
    elif finding.source_type == ERPVoucherReference.SOURCE_PAYROLL_ACCRUAL:
        source_id = str(payroll_run.pk)
    else:
        source_id = f'{payroll_run.pk}:{finding.batch_seq}'
    record_posted(source_type=finding.source_type, source_id=source_id,
                  response={**voucher, 'posted_at': None}, company=payroll_run.company)


def _mark_missing(reference):
    reference.status = ERPVoucherReference.STATUS_MISSING
    reference.last_error = ('ERP has no such voucher: it was posted into another ERP database '
                            'or removed there. Found by voucher reconciliation.')
    reference.save(update_fields=['status', 'last_error', 'updated_at'])


def repair_run(payroll_run, *, dry_run=True, client=None, submitted_by_employee_id=''):
    """
    Bring ERP and HRM's references into line for one run, HRM being right. Returns the diff,
    each finding carrying ``outcome``. ``dry_run`` only classifies.
    """
    client = client or ERPAccountingClient()
    diff = diff_run(payroll_run, client)
    if dry_run or diff.clean:
        for finding in diff.findings:
            finding.outcome = 'would fix' if dry_run else ''
        return diff

    def attempt(finding, action):
        try:
            action()
            finding.outcome = finding.outcome or 'fixed'
        except (ERPAccountingError, Exception) as e:  # one bad batch must not stop the rest
            finding.outcome = f'FAILED: {getattr(e, "message", None) or e}'
            logger.error('Run %s reconcile %s failed: %s', payroll_run.pk, finding.kind, e)

    reason = f'Voucher reconciliation for payroll run {payroll_run.pk}: no matching HRM record'
    # Foreign disbursements before a foreign accrual - ERP refuses the other order.
    foreign = sorted(diff.of(FOREIGN), key=lambda f: f.source_type == ERPVoucherReference.SOURCE_PAYROLL_ACCRUAL)
    for finding in foreign:
        def reverse(finding=finding):
            response = client.reverse_voucher(
                company_reference_id=payroll_run.company_id,
                journal_entry_id=finding.voucher['journal_entry_id'],
                reason=reason, release_key=True)
            finding.outcome = f'{response.get("outcome")} {response.get("voucher_no") or ""}'.strip()
        attempt(finding, reverse)

    for finding in diff.of(STALE):
        def refresh(finding=finding):
            reference, voucher = finding.reference, finding.voucher
            reference.status = map_erp_status(voucher.get('status'), default=reference.status)
            reference.voucher_no = voucher.get('voucher_no') or reference.voucher_no
            reference.save(update_fields=['status', 'voucher_no', 'updated_at'])
        attempt(finding, refresh)
    for finding in diff.of(ADOPTABLE):
        attempt(finding, lambda finding=finding: _adopt(finding, payroll_run))
    for finding in diff.of(MISSING):
        attempt(finding, lambda finding=finding: _mark_missing(finding.reference))

    for finding in diff.of(ACCRUAL_NEEDED):
        def accrue(finding=finding):
            from service_payroll.tasks import settle_after_accrual
            from service_payroll.utils._utils_erp_accounting.utils_payroll_accounting import (
                build_accrual_payload,
            )
            response = client.post_accrual(build_accrual_payload(
                payroll_run, submitted_by_employee_id=submitted_by_employee_id))
            if response.get('status') in _ERP_FINISHED:
                raise ERPAccountingError(
                    f'ERP answered with {response.get("voucher_no")}, which is '
                    f'{response.get("status")}: its key was never released.')
            record_posted(source_type=ERPVoucherReference.SOURCE_PAYROLL_ACCRUAL,
                          source_id=payroll_run.pk, response=response,
                          company=payroll_run.company)
            settle_after_accrual(payroll_run, response)
            finding.outcome = f'posted {response.get("voucher_no")}'
        attempt(finding, accrue)

    for finding in diff.of(DISB_NEEDED):
        def disburse(finding=finding):
            payload = build_disbursement_payload_from_payments(
                payroll_run, finding.batch_seq, submitted_by_employee_id)
            with transaction.atomic():
                response = client.post_disbursement(payload)
                record_posted(source_type=ERPVoucherReference.SOURCE_PAYROLL_DISB,
                              source_id=disbursement_source_id(payroll_run.pk, finding.batch_seq),
                              response=response, company=payroll_run.company)
            finding.outcome = f'posted {response.get("voucher_no")}'
        attempt(finding, disburse)
    return diff


def unreconciled_findings(payroll_run, client=None):
    """
    The findings that make a run unsafe to reverse (MISSING, FOREIGN), or ``None`` when ERP
    could not be asked. Used by the run reversal before it trusts HRM's references.
    """
    try:
        vouchers = fetch_run_vouchers(payroll_run, client)
    except Exception as e:  # an ERP too old to answer must not block a reversal
        logger.warning('Run %s: could not reconcile before reversal: %s', payroll_run.pk, e)
        return None
    if vouchers is None:
        return None
    return diff_run(payroll_run, vouchers=vouchers).of(MISSING, FOREIGN)
