"""
A payroll run must never leave a voucher standing for a state it is no longer in.

**The failure this exists to stop.** A run reaches APPROVED, raises its accrual voucher, and
is then moved backwards — rejected, cancelled, un-finalised, rolled back after a failure.
Every deliberate path already unwinds the ledger with it: ``on_rejected`` calls
``PayrollReversalUtils``, so does the cancel branch of ``bulk_action``. But ``bulk_action``'s
FINALIZE branch flipped an APPROVED run to FINALIZED with a bare ``save()``, and left the
accrual voucher exactly where it was. The ledger went on saying the company owed a month of
salary for a run that no longer claimed to have been approved, and the salary payable control
account never cleared. Nobody was told; the next approval simply posted a second voucher.

Two pieces, and the second is the one that makes the guarantee hold:

``unwind_if_regressing`` is the sanctioned path — call it before writing the new status and it
reverses or archives whatever the run raised, then hands the write back to you.

The ``pre_save`` tripwire in ``service_payroll/signals.py`` is the backstop. It does not
unwind anything and deliberately makes no network call from inside a signal; it simply
**refuses** a regression that still has live vouchers behind it. So a path that forgets to
call the guard fails loudly at the moment it is written, rather than quietly a month later in
a control account nobody was reconciling. Code not yet written is covered by it too, which is
the whole point.

**Why ARCHIVE and not delete for an unposted voucher.** ERP's reversal service archives a
SUBMITTED voucher rather than deleting it: ARCHIVED sits outside
``accounting.constants.BALANCE_STATUSES``, so it is exactly as balance-neutral as deletion
was, while leaving a readable record that a voucher was raised for this run and then taken
back. Deleting leaves a gap in the document sequence with nothing to explain it.
"""

import logging

from service_payroll.utils._utils_erp_accounting.utils_payroll_reversal import (
    has_live_vouchers,
)

logger = logging.getLogger(__name__)


#: Statuses in which a run is expected to have vouchers standing in ERP. APPROVED raises the
#: accrual; PAID adds a disbursement voucher per payment batch.
VOUCHER_BEARING_STATUSES = ('APPROVED', 'PAID')

#: Statuses that are not supposed to carry any voucher at all. A run in one of these has
#: either not been approved yet, or has been taken back.
VOUCHER_FREE_STATUSES = ('DRAFT', 'CALCULATED', 'FINALIZED', 'CANCELLED')


def is_regression(old_status, new_status):
    """
    Whether this transition takes a run out of a voucher-bearing state into one without.

    PAID → APPROVED is not a regression by this definition even though it moves backwards:
    both states carry vouchers, and the disbursement is unwound by the code that un-marks
    the payment, which knows which batch it is undoing. This is only about the transitions
    that leave a voucher with nothing behind it.
    """
    return (
        old_status in VOUCHER_BEARING_STATUSES
        and new_status not in VOUCHER_BEARING_STATUSES
    )


def unwind_if_regressing(payroll_run, new_status, *, reason=None, reversal_date=None,
                         release_key=False, request=None):
    """
    Reverse everything ``payroll_run`` raised, if moving it to ``new_status`` requires it.

    Call this **before** writing the new status. It leaves the status alone
    (``set_status=None``) so the caller keeps ownership of the write and of whatever else
    belongs in the same transaction.

    Returns the reversal summary, or ``None`` when the transition needed no unwinding —
    which is most of them.

    ``release_key`` frees ERP's idempotency keys so a corrected run can post afresh. Pass it
    for a rejection, where re-approval is expected; leave it off for a cancellation, so a
    stray retry finds the reversed voucher instead of posting a new one.

    Raises whatever the reversal raises. That is deliberate: if the ledger cannot be unwound,
    the status must not change either, or the two services are left disagreeing — which is
    the exact condition this module exists to prevent.
    """
    old_status = payroll_run.status
    if not is_regression(old_status, new_status):
        return None
    if not has_live_vouchers(payroll_run):
        return None

    # Imported here rather than at module scope: the reversal workflow imports a good part of
    # the payroll model layer, and signals.py imports this module at app-ready time.
    from service_payroll.utils.utils_payroll.utils_payroll_reversal_workflow import (
        PayrollReversalUtils,
    )

    logger.info(
        "Payroll run %s is moving %s -> %s with live vouchers; unwinding first.",
        payroll_run.pk, old_status, new_status,
    )
    summary = PayrollReversalUtils(request).reverse_run(
        payroll_run,
        reason=reason or (
            f"Payroll run {payroll_run.pk} moved from {old_status} to {new_status}"
        ),
        reversal_date=reversal_date,
        release_key=release_key,
        # The caller writes the status. Doing it here would fight whatever else the caller
        # is setting in the same save.
        set_status=None,
    )
    payroll_run.refresh_from_db(fields=['status'])
    return summary


def assert_no_live_vouchers(payroll_run, new_status):
    """
    Refuse a regression that still has vouchers behind it. The tripwire's whole body.

    Deliberately does no work of its own — no reversal, no HTTP. A signal is the wrong place
    to make a blocking call to another service, and a signal that silently reversed a ledger
    would be a worse surprise than the bug it replaced. It only ever says no, and names the
    guard to call instead.
    """
    from django.core.exceptions import ValidationError

    if not is_regression(payroll_run.status, new_status):
        return
    if not has_live_vouchers(payroll_run):
        return

    raise ValidationError(
        f"Payroll run {payroll_run.pk} cannot move from {payroll_run.status} to "
        f"{new_status} while its ERP vouchers are still standing — the ledger would keep "
        f"a salary accrual for a run that is no longer approved. Reverse them first: "
        f"call utils_payroll_status_guard.unwind_if_regressing(run, '{new_status}') before "
        f"changing the status, or use PayrollReversalUtils().reverse_run()."
    )
