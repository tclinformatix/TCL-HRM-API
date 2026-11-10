"""
What a payroll run is going to recover — loans and salary advances — before it is calculated.

The Calculate dialog's "Include Loans" / "Include Advances" switches used to be blind: the
user ticked them without seeing which agreements payroll would deduct, and the skip-loan
picker listed every employee in the company with a loan, whether or not this run would
ever touch it.

This preview does not re-derive anything. Per employee in the run it calls the **same**
functions the calculation calls — ``PayrollUtils._calculate_loan_deductions`` and
``_calculate_advance_deductions`` — and the same arrears lookup ``consume`` collects from,
so the preview and the run cannot drift apart. It writes nothing.

What it cannot know in advance is the net-salary waterfall: if an employee's pay cannot
cover every deduction, the shortfall is carried into arrears. The figures here are what
payroll will *try* to take.
"""

from decimal import Decimal

from service_payroll.models import (
    EmployeeLoan, OutstandingDeductions, PayrollRun, SalaryAdvance,
)
from service_payroll.utils.utils_payroll.calculation import outstanding as outstanding_recovery
from service_payroll.utils.utils_payroll.calculation import waterfall
from system_manager.utils.private_user_data import PrivateUserData

ZERO = Decimal('0.00')


def _employee(employee):
    return {
        'employee_id': employee.employee_id,
        'employee_name': employee.employee_full_name(),
        'department': getattr(employee.employee_department, 'name', '') or '',
        'designation': getattr(employee.employee_designation, 'title', '') or '',
    }


def _money(value):
    return str(Decimal(value or 0).quantize(Decimal('0.01')))


def recovery_preview(request, payroll_run_id):
    from service_payroll.utils.utils_payroll.utils_payroll import PayrollUtils

    payroll_run = (PayrollRun.objects
                   .select_related('company', 'pay_period')
                   .get(pk=payroll_run_id))
    PrivateUserData.can_action(request, payroll_run.company_id)
    period = payroll_run.pay_period
    company = payroll_run.company

    employees = list(payroll_run.employees
                     .select_related('employee_department', 'employee_designation',
                                     'employee_company')
                     .order_by('employee_id'))
    employee_ids = [employee.pk for employee in employees]
    skipped_ids = (set(payroll_run.skip_loan_for_employees.values_list('pk', flat=True))
                   if payroll_run.skip_loan_for_employee else set())

    loans, advances, excluded = [], [], []

    for employee in employees:
        facts = _employee(employee)
        carried = outstanding_recovery.live_arrears_by_source(
            OutstandingDeductions, employee, company, period)

        loan_data = PayrollUtils._calculate_loan_deductions(
            employee=employee, pay_period=period, annual=False)
        loan_due = {item['loan'].pk: (item['loan'], item['amount'])
                    for item in loan_data['line_items']}
        loan_arrears = {source_id: amount for (kind, source_id), amount in carried.items()
                        if kind == waterfall.SOURCE_LOAN}
        if loan_arrears.keys() - loan_due.keys():
            for loan in (EmployeeLoan.objects.select_related('loan_type')
                         .filter(pk__in=loan_arrears.keys() - loan_due.keys())):
                loan_due[loan.pk] = (loan, ZERO)
        for loan_id, (loan, amount) in loan_due.items():
            loans.append({
                **facts,
                'loan_id': loan_id,
                'loan_type': loan.loan_type.loan_name,
                'installment': _money(amount),
                'arrears': _money(loan_arrears.get(loan_id, ZERO)),
                'remaining_balance': _money(loan.remaining_balance),
                'skipped': employee.pk in skipped_ids,
            })

        advance_data = PayrollUtils._calculate_advance_deductions(
            employee=employee, pay_period=period, annual=False)
        advance_due = {item['advance'].pk: (item['advance'], item['amount'])
                       for item in advance_data['line_items']}
        advance_arrears = {source_id: amount for (kind, source_id), amount in carried.items()
                           if kind == waterfall.SOURCE_ADVANCE}
        if advance_arrears.keys() - advance_due.keys():
            for advance in SalaryAdvance.objects.filter(
                    pk__in=advance_arrears.keys() - advance_due.keys()):
                advance_due[advance.pk] = (advance, ZERO)
        for advance_id, (advance, amount) in advance_due.items():
            advances.append({
                **facts,
                'advance_id': advance_id,
                'advance_amount': _money(advance.advance_amount),
                'installment': _money(amount),
                'arrears': _money(advance_arrears.get(advance_id, ZERO)),
                'remaining_balance': _money(advance.remaining_balance),
            })

    # ── what this run will *not* recover, and why ───────────────────────────
    included_loans = {row['loan_id'] for row in loans}
    for loan in (EmployeeLoan.objects
                 .filter(employee_id__in=employee_ids, remaining_balance__gt=0,
                         status__in=('APPROVED', *EmployeeLoan.RECOVERABLE_STATUSES))
                 .exclude(pk__in=included_loans)
                 .select_related('employee', 'employee__employee_department',
                                 'employee__employee_designation', 'loan_type')):
        if loan.status == 'APPROVED':
            reason = 'Approved but not disbursed yet'
        elif loan.repayment_start_date and loan.repayment_start_date > period.end_date:
            reason = f'Repayment starts {loan.repayment_start_date:%d %b %Y}'
        else:
            reason = 'Nothing due this period under its repayment schedule'
        excluded.append({
            **_employee(loan.employee), 'kind': 'loan', 'record_id': loan.pk,
            'label': loan.loan_type.loan_name,
            'amount': _money(min(loan.installment_amount, loan.remaining_balance)),
            'reason': reason,
        })

    included_advances = {row['advance_id'] for row in advances}
    for advance in (SalaryAdvance.objects
                    .filter(employee_id__in=employee_ids, remaining_balance__gt=0,
                            status__in=('APPROVED', 'PARTIALLY_DISBURSED',
                                        *SalaryAdvance.RECOVERABLE_STATUSES))
                    .exclude(pk__in=included_advances)
                    .select_related('employee', 'employee__employee_department',
                                    'employee__employee_designation',
                                    'recovery_start_period')):
        start = advance.recovery_start_period
        if advance.status == 'APPROVED':
            reason = 'Approved but not disbursed yet'
        elif advance.status == 'PARTIALLY_DISBURSED':
            reason = 'Not fully disbursed yet'
        elif start and start.start_date > period.end_date:
            reason = f'Recovery starts {start.period_name}'
        else:
            reason = 'Nothing due this period'
        excluded.append({
            **_employee(advance.employee), 'kind': 'advance', 'record_id': advance.pk,
            'label': 'Salary Advance',
            'amount': _money(min(advance.installment_amount, advance.remaining_balance)),
            'reason': reason,
        })

    def total(rows, key, skip_skipped=False):
        return _money(sum((Decimal(row[key]) for row in rows
                           if not (skip_skipped and row.get('skipped'))), ZERO))

    return {
        'payroll_run_id': payroll_run.pk,
        'pay_period': {'id': period.pk, 'name': period.period_name,
                       'start_date': period.start_date, 'end_date': period.end_date},
        'include_loans': payroll_run.include_loans,
        'include_advances': payroll_run.include_advances,
        'employee_count': len(employees),
        'loans': loans,
        'advances': advances,
        'excluded': excluded,
        'totals': {
            'loans': total(loans, 'installment', skip_skipped=True),
            'loan_arrears': total(loans, 'arrears', skip_skipped=True),
            'advances': total(advances, 'installment'),
            'advance_arrears': total(advances, 'arrears'),
        },
    }
