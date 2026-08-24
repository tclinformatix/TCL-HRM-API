"""
Deduction concerns, one module per family.

The payroll engine applies deductions in a fixed serial order — attendance, then the
dynamic/regular deductions (Mess Fooding and friends), then tax, then loan repayment, then
advance recovery, and finally recovery of what earlier periods carried forward. That order
is a business rule, not an implementation detail: it decides who gets paid when the salary
cannot cover everything.

:mod:`ordering` is where the order is written down once, so the engine, the record sheet and
every report read the same sequence rather than each inventing one.
"""

from .ordering import (
    ADVANCE_FAMILY, ATTENDANCE_FAMILY, CARRIED_FORWARD_PREFIX, DEDUCTION_FAMILY_ORDER,
    LOAN_FAMILY, OUTSTANDING_FAMILY, REGULAR_FAMILY, TAX_FAMILY, deduction_column_order,
    flatten, order_within_family, record_deduction_order,
)

__all__ = [
    'ATTENDANCE_FAMILY', 'REGULAR_FAMILY', 'TAX_FAMILY', 'LOAN_FAMILY', 'ADVANCE_FAMILY',
    'OUTSTANDING_FAMILY', 'DEDUCTION_FAMILY_ORDER', 'CARRIED_FORWARD_PREFIX',
    'deduction_column_order', 'order_within_family', 'record_deduction_order', 'flatten',
]
