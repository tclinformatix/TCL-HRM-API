"""
The payroll inputs being watched. Each entry mirrors what the payroll calculation reads in
``utils_payroll.py``: if a filter there changes (say a new status starts counting), the
matching ``is_live`` here has to change with it.

Overtime and bonuses are flagged against the period they are paid in. The annual tax
projection also reads them across the fiscal year, but flagging every period of the year
for one bonus would bury the warnings that matter.

Disbursements are not registered separately: posting one flips its advance or loan to
DISBURSED and voiding it flips it back, which those sources already see through ``is_live``.
"""

from service_payroll.utils.utils_payroll.deductions.mess_fooding import CHARGEABLE_HEADER_STATUSES

from .registry import Impact, PayrollSource, register_source


def _money(value):
    try:
        return f'{value:,.2f}'
    except (TypeError, ValueError):
        return str(value)


def register_all():
    from mess_fooding.models import MessFoodingDebited, MessFoodingHeader
    from service_payroll.models import (
        BonusRecord, EmergencyAdvancePayout, EmployeeAllowance, EmployeeDeduction,
        EmployeeLoan, EmployeeSalaryStructure, EmployeeTax, OvertimeRecord, SalaryAdvance,
    )

    # --- borrowing ---------------------------------------------------------------------
    register_source(PayrollSource(
        key='salary_advance', label='Salary Advance', model=SalaryAdvance,
        is_live=lambda a: a.status in SalaryAdvance.RECOVERABLE_STATUSES,
        tracked_fields=('employee_id', 'advance_amount', 'recovery_start_period_id',
                        'recovery_installments', 'installment_amount'),
        impacts=lambda a: [Impact(a.employee_id, start=a.recovery_start_period.start_date)],
        describe=lambda a: f'Advance of {_money(a.advance_amount)} recovering in '
                           f'{a.recovery_installments} installment(s)',
    ))
    register_source(PayrollSource(
        key='employee_loan', label='Loan', model=EmployeeLoan,
        is_live=lambda l: l.status in EmployeeLoan.RECOVERABLE_STATUSES,
        tracked_fields=('employee_id', 'loan_amount', 'interest_rate', 'repayment_start_date',
                        'total_installments', 'installment_amount'),
        impacts=lambda l: [Impact(l.employee_id, start=l.repayment_start_date or l.loan_date)],
        describe=lambda l: f'Loan of {_money(l.loan_amount)}, installment '
                           f'{_money(l.installment_amount)}',
    ))
    register_source(PayrollSource(
        key='emergency_advance', label='Emergency Advance', model=EmergencyAdvancePayout,
        # An early payout is payroll paying itself, not an input to it.
        is_live=lambda e: e.kind == EmergencyAdvancePayout.KIND_EMERGENCY_ADVANCE,
        tracked_fields=('employee_id', 'pay_period_id', 'amount', 'status'),
        impacts=lambda e: [Impact(e.employee_id, pay_period_id=e.pay_period_id)],
        describe=lambda e: f'Emergency advance of {_money(e.amount)} '
                           f'({e.get_status_display()})',
        # Payroll never reads the record itself, only the advance it becomes — and only once
        # that advance is disbursed. Until then a recalculation still leaves it out.
        pending=lambda e: e.status == EmergencyAdvancePayout.STATUS_NOT_MIGRATED or (
            e.status == EmergencyAdvancePayout.STATUS_MIGRATED
            and (e.migrated_advance is None
                 or e.migrated_advance.status not in SalaryAdvance.RECOVERABLE_STATUSES)
        ),
    ))

    # --- earnings and deductions -------------------------------------------------------
    register_source(PayrollSource(
        key='employee_allowance', label='Allowance', model=EmployeeAllowance,
        is_live=lambda a: a.is_active,
        impacts=lambda a: [Impact(a.employee_id, start=a.effective_from, end=a.effective_to)],
        describe=lambda a: f'{a.allowance_type} allowance {_money(a.amount)}',
    ))
    register_source(PayrollSource(
        key='employee_deduction', label='Deduction', model=EmployeeDeduction,
        is_live=lambda d: d.is_active,
        impacts=lambda d: [Impact(d.employee_id, start=d.effective_from, end=d.effective_to)],
        describe=lambda d: f'{d.deduction_type} deduction {_money(d.amount)}',
    ))
    register_source(PayrollSource(
        key='overtime', label='Overtime', model=OvertimeRecord,
        is_live=lambda o: o.status in ('APPROVED', 'PAID'),
        impacts=lambda o: [Impact(o.employee_id, pay_period_id=o.pay_period_id)],
        describe=lambda o: f'Overtime on {o.overtime_date}: {o.hours_worked}h, '
                           f'{_money(o.total_amount)}',
    ))
    register_source(PayrollSource(
        key='bonus', label='Bonus', model=BonusRecord,
        is_live=lambda b: b.status in ('APPROVED', 'PAID'),
        impacts=lambda b: [
            Impact(b.employee_id, pay_period_id=b.pay_period_id) if b.pay_period_id
            else Impact(b.employee_id, start=b.bonus_date, end=b.bonus_date)
        ],
        describe=lambda b: f'{b.bonus_type} bonus on {b.bonus_date}',
    ))
    register_source(PayrollSource(
        key='salary_structure', label='Salary Structure', model=EmployeeSalaryStructure,
        impacts=lambda s: [Impact(s.employee_id, start=s.effective_from, end=s.effective_to)],
        describe=lambda s: f'Salary assignment from {s.effective_from}',
    ))
    register_source(PayrollSource(
        key='employee_tax', label='Fixed Tax', model=EmployeeTax,
        tracked_fields=('employee_id', 'amount'),
        impacts=lambda t: [Impact(t.employee_id)],
        describe=lambda t: f'Fixed tax {_money(t.amount)}',
    ))

    # --- mess fooding ------------------------------------------------------------------
    register_source(PayrollSource(
        key='mess_fooding', label='Mess Fooding', model=MessFoodingDebited,
        is_live=lambda d: bool(d.mess_fooding_header_id)
        and d.mess_fooding_header.status in CHARGEABLE_HEADER_STATUSES,
        tracked_fields=('employee_id', 'amount', 'date', 'mess_fooding_header_id'),
        impacts=lambda d: [Impact(d.employee_id, pay_period_id=d.mess_fooding_header.pay_period_id)],
        describe=lambda d: f'Mess charge {_money(d.amount)} on {d.date}',
    ))
    # A sheet becoming chargeable (DRAFT -> FINALIZED) or stopping being so changes every
    # employee on it at once. FINALIZED -> COLLECTED is both chargeable: not a change.
    register_source(PayrollSource(
        key='mess_fooding_sheet', label='Mess Fooding Sheet', model=MessFoodingHeader,
        is_live=lambda h: h.status in CHARGEABLE_HEADER_STATUSES,
        tracked_fields=('pay_period_id',),
        impacts=lambda h: [
            Impact(employee_id, pay_period_id=h.pay_period_id)
            for employee_id in set(
                h.mess_fooding_debited.values_list('employee_id', flat=True)
            )
        ],
        describe=lambda h: f'Mess fooding sheet {h.get_status_display()}',
    ))
