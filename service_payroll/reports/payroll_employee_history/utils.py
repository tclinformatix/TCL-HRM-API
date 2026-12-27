"""
Employee Payroll History - one person, every pay period they were paid in.

Reads the payroll sheet's figures, so a row here is the same line as that person's row on
the Payroll Register of the run it names. Location, department and designation are the ones
frozen on each record: a transfer or promotion shows as a change down the table instead of
rewriting what came before it.

Unlike the other payroll reports, which are company-wide, this one always keeps to the
records :mod:`...utils.utils_payroll.record_browser` lets the reader see, from whichever menu
it is opened. A company total gives nobody's pay away; this report is nothing but.
"""

from django.core.exceptions import ValidationError

from employee.models import EmployeeBasicInformation

from ...utils.utils_payroll import record_browser
from ..base import (
    FMT_DATE, FMT_MONEY, BasePayrollRunReport, ZERO, breakdown_section, card,
    cards_section, chart, column, fmt_int, fmt_number, info_section, note_section,
    table_section,
)
from ..base import payroll_records as pr

DETAIL_COLUMNS = [
    column('period', 'Pay Period', width=1.1),
    column('run_name', 'Payroll Run', width=1.4),
    column('status', 'Status', align='center', width=0.85),
    column('location', 'Location', width=0.9),
    column('designation', 'Designation', width=1.1),
    column('monthly', 'Total Monthly Salary', FMT_MONEY, width=1.0),
    column('deductions', 'Total Deductions', FMT_MONEY, width=1.0),
    column('net', 'Net Payable', FMT_MONEY, width=1.0),
    column('paid', 'Paid', FMT_MONEY, width=0.95),
    column('due', 'Still Due', FMT_MONEY, width=0.9),
    column('payment_date', 'Paid On', FMT_DATE, width=0.8),
    column('method', 'Method', align='center', width=0.7),
]


class PayrollEmployeeHistoryReport(BasePayrollRunReport):
    REPORT_NAME = 'Employee Payroll History'
    SHEET_TITLE = 'Payroll History'

    def build(self, params):
        company = self.ctx.resolve_company(params)
        date_from, date_to = self.ctx.resolve_period(params)
        employee, readable = self._resolve(params, company)
        company = company or employee.employee_company

        records = list(
            self.ctx.narrow_records(pr.in_date_range(readable, date_from, date_to), params)
            .select_related(*pr.SELECT_RELATED).prefetch_related('line_items')
            .order_by('-payroll_run__pay_period__start_date', '-pk'))
        sheets = pr.sheets_for(records)
        rows = [self._row(record, sheets[record.pk]) for record in records]
        open_rows = [row for row, record in zip(rows, records)
                     if record.payroll_run.status in record_browser.NOT_FINAL_RUN_STATUSES]

        def total(key, source=rows):
            return sum((row[key] for row in source), ZERO)

        due = total('due')
        cards = [
            card('Total Monthly Salary', fmt_number(total('monthly')), 'info',
                 excel_sum='monthly', fmt=FMT_MONEY),
            card('Total Deductions', fmt_number(total('deductions')), 'danger',
                 excel_sum='deductions', fmt=FMT_MONEY),
            card('Net Payable', fmt_number(total('net')), 'success',
                 excel_sum='net', fmt=FMT_MONEY),
            card('Paid', fmt_number(total('paid')), 'success',
                 excel_sum='paid', fmt=FMT_MONEY),
            card('Still Due', fmt_number(due), 'warning' if due else 'success',
                 excel_sum='due', fmt=FMT_MONEY),
        ]
        if open_rows:
            cards.append(card('Net Not Final Yet', fmt_number(total('net', open_rows)),
                              'warning', fmt=FMT_MONEY))

        sections = [
            cards_section(cards),
            info_section({
                'employee': self.ctx.employee_label(employee),
                'employment_status': employee.employee_status or '—',
                'current_department': getattr(employee.employee_department, 'name', '') or '—',
                'current_designation':
                    getattr(employee.employee_designation, 'title', '') or '—',
                'company': self.ctx.company_label(company),
                'dates': self.ctx.period_label(date_from, date_to),
                # Not a card: a seventh leaves no room for the amounts on the others.
                'pay_periods': fmt_int(len({row['period_id'] for row in rows})),
                **self.ctx.record_filter_labels(params),
                'generated_by': self.ctx.generated_by(),
            }),
        ]
        if len(rows) > 1:
            sections.append(self._trend(rows))
        sections.append(table_section(
            'Payroll by Pay Period', DETAIL_COLUMNS, rows,
            totals={key: 'sum' for key in ('monthly', 'deductions', 'net', 'paid', 'due')},
            empty_text='No payroll has been calculated for this employee in these dates.'))
        if rows:
            sections.append(self._by_deduction(sheets.values()))
        sections.append(note_section(self._notes(open_rows), header='Notes'))

        return {
            'company': company,
            'sub_title': self.ctx.employee_label(employee),
            'sections': sections,
        }

    def _resolve(self, params, company):
        """The employee and their records, or the same error whether they are missing or hidden.

        The records decide, not where the employee works today: someone who has since moved
        company or location still has a history with the one that paid them.
        """
        employee_id = (params.get('employee_id') or '').strip()
        if not employee_id:
            raise ValidationError("'employee_id' is required for this report.")
        employee = (EmployeeBasicInformation.objects
                    .select_related('employee_company', 'employee_department',
                                    'employee_designation')
                    .filter(pk=employee_id).first())
        if employee is not None:
            records = record_browser.visible_records(
                self.ctx.request, company.pk if company else None).filter(employee=employee)
            if records.exists():
                return employee, records
            companies = {allowed.pk for allowed in self.ctx.allowed_companies}
            if (employee.employee_company_id in companies
                    and (company is None or company.pk == employee.employee_company_id)
                    and record_browser.can_see_employee_now(self.ctx.request, employee)):
                return employee, records
        raise ValidationError(
            f"Employee '{employee_id}' does not exist, or their payroll is not yours to view.")

    @staticmethod
    def _row(record, sheet):
        run = record.payroll_run
        return {
            'period_id': run.pay_period_id,
            'period': run.pay_period.period_name,
            'run_name': run.run_name,
            'status': run.get_status_display(),
            'location': pr.effective_location(record),
            'designation': pr.designation_of(record),
            'monthly': pr.money(pr.monthly_total(sheet)),
            'deductions': pr.money(pr.deductions_total(sheet)),
            'net': pr.money(pr.net_payable(sheet)),
            'paid': pr.money(record.paid_to_date),
            'due': pr.money(record.outstanding),
            'payment_date': record.payment_date,
            'method': record.payment_method or '—',
        }

    @staticmethod
    def _trend(rows):
        """Net pay per period, oldest first. Two runs in one period are one point."""
        points = {}
        for row in reversed(rows):
            point = points.setdefault(row['period_id'], {'period': row['period'], 'net': ZERO})
            point['net'] += row['net']
        return breakdown_section(
            'Net Pay by Period', list(points.values()),
            [column('period', 'Pay Period', width=1.4),
             column('net', 'Net Payable', FMT_MONEY, width=1.2)],
            chart=chart('line', 'period', 'net', title='Net Pay by Period'),
            totals={'net': 'sum'})

    @staticmethod
    def _by_deduction(sheets):
        sheets = list(sheets)
        rows = []
        for _key, group, label, value in pr.deduction_lines(sheets):
            amount = sum(map(value, sheets), ZERO)
            if amount:
                rows.append({'group': group, 'deduction': label, 'amount': pr.money(amount)})
        return breakdown_section(
            'Deductions by Type', rows,
            [column('group', 'Group', width=1.2),
             column('deduction', 'Deduction', width=1.4),
             column('amount', 'Amount', FMT_MONEY, width=1.1)],
            chart=chart('donut', 'deduction', 'amount', title='Deductions by Type'),
            share_column='amount', totals={'amount': 'sum'})

    @staticmethod
    def _notes(open_rows):
        text = (
            'Figures are the payroll sheet\'s: Total Monthly Salary less Total Deductions is Net '
            'Payable. Location and designation are what they were when each payroll was '
            'calculated. Draft and cancelled runs are left out, and so is any payroll paid '
            'under a location the reader has no access to. Dates select on the first day of the '
            'pay period.')
        if open_rows:
            names = ', '.join(f"{row['period']} ({row['run_name']})" for row in open_rows)
            text += (f' Not final yet, and may still change: {names}. These are included in the '
                     'totals and shown separately as Net Not Final Yet.')
        return text
