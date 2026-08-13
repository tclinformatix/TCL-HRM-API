"""
What differs between a loan and a salary advance, declared once.

The two modules are near-mirrors — that is exactly how HRM ended up with
``utils_loan_reports.py`` and ``utils_salary_advance_reports.py`` byte-identical
for their first 517 lines. Writing eight more advance report files by copying the
eight loan ones would recreate the duplication this whole rework exists to
remove, so the genuine differences live here instead and the mirrored reports
are generic over a :class:`RecordFlavour`.

The differences are small and specific:

============  ====================================  ===============================
              Loan                                  Salary Advance
============  ====================================  ===============================
principal     ``loan_amount``                       ``advance_amount``
recovered     ``total_paid``                        ``total_recovered``
raised on     ``loan_date``                         ``advance_date``
recovery from ``repayment_start_date or loan_date`` ``recovery_start_period``
open statuses APPROVED, ACTIVE                      APPROVED, PAID
has a type    yes (``LoanType``)                    no
carries       interest rate                         no
skippable     yes (payroll can suspend it)          no — payroll always recovers
ledger        ``LoanRepayment.amount_paid``         ``AdvanceRecovery.amount_recovered``
============  ====================================  ===============================

Reports that are *not* mechanical mirrors (the deduction sheet, the approval
pipeline) stay as their own files; forcing them through this would cost more
clarity than the duplication it saves.
"""

from dataclasses import dataclass, field
from typing import Callable, Optional

from ...models import AdvanceRecovery, EmployeeLoan, LoanRepayment, SalaryAdvance
from . import recovery
from .recovery import (
    ADVANCE_OPEN_STATUSES, ADVANCE_DISBURSED_STATUSES,
    LOAN_DISBURSED_STATUSES, LOAN_OPEN_STATUSES,
)


@dataclass(frozen=True)
class RecordFlavour:
    """Everything a mirrored report needs to know about which module it is."""

    key: str
    model: type
    noun: str                      # 'loan' / 'advance', for prose
    noun_plural: str
    principal_field: str
    recovered_field: str
    raised_field: str
    open_statuses: tuple
    disbursed_statuses: tuple
    arrears_fn: Callable
    anchor_fn: Callable
    schedule_fn: Callable
    #: Loans carry a type and an interest rate; advances carry neither, so a
    #: mirrored report drops those columns rather than printing empty ones.
    has_type: bool = False
    has_interest: bool = False
    #: Only loan deductions can be suspended by a payroll run.
    skippable: bool = False
    #: The ledger of what was actually recovered, and the column holding the
    #: figure — `LoanRepayment.amount_paid` vs `AdvanceRecovery.amount_recovered`.
    recovery_model: Optional[type] = None
    recovery_amount_field: str = ''
    #: How that ledger reaches the record it belongs to.
    recovery_record_field: str = ''
    id_param: str = 'loan_id'
    status_choices: tuple = field(default_factory=tuple)

    # ── field access ────────────────────────────────────────────────────────
    def principal(self, record):
        return getattr(record, self.principal_field)

    def recovered(self, record):
        return getattr(record, self.recovered_field)

    def raised_on(self, record):
        return getattr(record, self.raised_field)

    def type_name(self, record):
        return record.loan_type.loan_name if self.has_type else '—'

    def interest_rate(self, record):
        return getattr(record, 'interest_rate', 0) if self.has_interest else 0

    def select_related(self):
        return ('loan_type',) if self.has_type else ()

    def open_queryset(self):
        return self.model.objects.filter(
            status__in=self.open_statuses, remaining_balance__gt=0)


LOAN = RecordFlavour(
    key='loan',
    model=EmployeeLoan,
    noun='loan',
    noun_plural='loans',
    principal_field='loan_amount',
    recovered_field='total_paid',
    raised_field='loan_date',
    open_statuses=LOAN_OPEN_STATUSES,
    disbursed_statuses=LOAN_DISBURSED_STATUSES,
    arrears_fn=recovery.loan_arrears,
    anchor_fn=recovery.loan_anchor,
    schedule_fn=recovery.loan_forward_schedule,
    has_type=True,
    has_interest=True,
    skippable=True,
    recovery_model=LoanRepayment,
    recovery_amount_field='amount_paid',
    recovery_record_field='loan',
    id_param='loan_id',
    status_choices=tuple(EmployeeLoan.STATUS_CHOICES),
)

ADVANCE = RecordFlavour(
    key='advance',
    model=SalaryAdvance,
    noun='advance',
    noun_plural='advances',
    principal_field='advance_amount',
    recovered_field='total_recovered',
    raised_field='advance_date',
    open_statuses=ADVANCE_OPEN_STATUSES,
    disbursed_statuses=ADVANCE_DISBURSED_STATUSES,
    # No skip map is ever passed for an advance: payroll always recovers one,
    # so every period behind is a genuine one.
    arrears_fn=lambda advance, periods, as_of, skips=None: recovery.advance_arrears(
        advance, periods, as_of),
    anchor_fn=recovery.advance_anchor,
    schedule_fn=recovery.advance_forward_schedule,
    has_type=False,
    has_interest=False,
    skippable=False,
    recovery_model=AdvanceRecovery,
    recovery_amount_field='amount_recovered',
    recovery_record_field='advance',
    id_param='advance_id',
    status_choices=tuple(SalaryAdvance.STATUS_CHOICES),
)

FLAVOURS = {'loan': LOAN, 'advance': ADVANCE}
