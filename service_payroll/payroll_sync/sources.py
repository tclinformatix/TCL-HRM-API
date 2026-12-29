"""
The payroll inputs being watched. Each entry mirrors what the payroll calculation reads in
``utils_payroll.py``: if a filter there changes (say a new status starts counting), the
matching ``is_live`` here has to change with it.

Overtime and bonuses are flagged against the period they are paid in. The annual tax
projection also reads them across the fiscal year, but flagging every period of the year
for one bonus would bury the warnings that matter.

Disbursements are not registered separately: posting one flips its advance or loan to
DISBURSED and voiding it flips it back, which those sources already see through ``is_live``.
A part-payment on an advance moves its ``disbursed_amount``, which is tracked.

Attendance is flagged per day: one issue per changed ``AttendanceRecord``. Approving or
cancelling leave reaches payroll through the attendance rows it writes, and unpaid leave a
second time through ``LeaveRequest`` itself, which the unpaid-leave count reads directly.
The attendance sync and the late/absent sweeps write in bulk, which fires no signals; they
call :func:`~service_payroll.payroll_sync.tracking.flag_attendance` themselves.
"""

from service_payroll.utils.utils_payroll.deductions.mess_fooding import CHARGEABLE_HEADER_STATUSES

from .registry import Impact, PayrollSource, register_source


def _money(value):
    try:
        return f'{value:,.2f}'
    except (TypeError, ValueError):
        return str(value)


def register_all():
    from attendance.models import AttendanceRecord
    from mess_fooding.models import MessFoodingDebited, MessFoodingHeader
    from service_leave_management.models import LeaveRequest
    from service_payroll.models import (
        BonusRecord, EmployeeAllowance, EmployeeDeduction,
        EmployeeLoan, EmployeeSalaryStructure, EmployeeTax, LoanSettlementReceipt,
        OvertimeRecord, SalaryAdvance,
    )

    # --- borrowing ---------------------------------------------------------------------
    register_source(PayrollSource(
        key='salary_advance', label='Salary Advance', model=SalaryAdvance,
        is_live=lambda a: a.status in SalaryAdvance.RECOVERABLE_STATUSES,
        tracked_fields=('employee_id', 'advance_amount', 'recovery_start_period_id',
                        'recovery_installments', 'installment_amount', 'disbursed_amount'),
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
    # A payment made directly, or voided. The loan's own balance is saved under `suppressed`;
    # this says why the installment calculated for it is no longer right. Finalizing a run
    # with one of these open is refused (`_utils_loan.settlement.conflicts`).
    register_source(PayrollSource(
        key='loan_settlement_receipt', label='Loan Payment', model=LoanSettlementReceipt,
        is_live=lambda r: (r.status == LoanSettlementReceipt.STATUS_RECEIVED
                           and not r.is_legacy_backfill),
        tracked_fields=('status',),
        impacts=lambda r: [Impact(
            r.settlement.loan.employee_id,
            start=r.settlement.loan.repayment_start_date or r.settlement.loan.loan_date)],
        describe=lambda r: f'Loan payment of {_money(r.amount)} on {r.receipt_date}'
                           + (' (voided)' if r.status == LoanSettlementReceipt.STATUS_VOIDED else ''),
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

    # --- attendance and leave ---------------------------------------------------------
    # The fields the calculation reads (``utils_payroll`` day counts): a lock, a note or a
    # punch-confidence change does not move pay.
    register_source(PayrollSource(
        key='attendance_record', label='Attendance', model=AttendanceRecord,
        tracked_fields=('employee_id', 'date', 'status', 'workhours', 'overtime_hours'),
        impacts=lambda r: [Impact(r.employee_id, start=r.date, end=r.date)],
        describe=lambda r: f'Attendance on {r.date}: {r.get_status_display()}',
    ))
    # Mirrors the unpaid-leave count: approved requests under an unpaid policy.
    register_source(PayrollSource(
        key='leave_request', label='Unpaid Leave', model=LeaveRequest,
        is_live=lambda l: l.status == 'Approved' and not l.leave_policy.is_paid,
        tracked_fields=('employee_id', 'leave_start_date', 'leave_end_date', 'leave_policy_id'),
        impacts=lambda l: [Impact(l.employee_id, start=l.leave_start_date, end=l.leave_end_date)],
        describe=lambda l: f'Unpaid leave {l.leave_start_date} to {l.leave_end_date}',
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
