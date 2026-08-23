"""
Forward Recovery Schedule — what the loan book returns, and when.

Every existing report looks backwards. This one projects forwards: each open
loan contributes its installment to each successive pay period until its
outstanding balance is exhausted, with the final period taking the remainder
rather than a full installment. That last detail is what makes the schedule
total exactly equal total outstanding — a projection that over-collects is
worse than no projection, because it is confidently wrong.

The detail table is **grouped**: a banner row per pay period, its loans beneath
it, a subtotal closing each band, and a grand total. Payroll reads one band and
knows exactly what to expect that month.
"""

from ...models import EmployeeLoan
from ..base import (
    FMT_INT, FMT_MONEY, BaseLoanReport, ZERO, breakdown_section, card,
    cards_section, chart, column, fmt_int, fmt_number, group_row, info_section,
    note_section, subtotal_row, table_section, to_decimal,
)
from ..base.filters import (
    EMPLOYEE_SELECT_RELATED, apply_workforce_filters, employee_facts,
)
from ..base.recovery import LOAN_OPEN_STATUSES, future_periods, loan_forward_schedule

DEFAULT_PERIODS_AHEAD = 6
MAX_PERIODS_AHEAD = 24

DETAIL_COLUMNS = [
    column('employee', 'Employee', width=1.8),
    column('employee_code', 'Emp ID', align='center', width=0.8),
    column('department', 'Department', width=1.2),
    column('loan_type', 'Loan Type', width=1.1),
    column('installment', 'Scheduled Installment', FMT_MONEY, width=1.1),
    column('installment_no', 'Installment #', FMT_INT, width=0.8),
    column('balance_after', 'Balance After', FMT_MONEY, width=1.0),
]


class LoanRecoveryScheduleReport(BaseLoanReport):
    REPORT_NAME = 'Loan Forward Recovery Schedule'
    SHEET_TITLE = 'Recovery Schedule'
    IS_LANDSCAPE = True

    def build(self, params):
        company = self.ctx.resolve_company(params, required=True)
        periods_ahead = self.ctx.resolve_int(
            params, 'periods_ahead', default=DEFAULT_PERIODS_AHEAD,
            minimum=1, maximum=MAX_PERIODS_AHEAD)

        queryset = (EmployeeLoan.objects
                    .filter(status__in=LOAN_OPEN_STATUSES, remaining_balance__gt=0,
                            installment_amount__gt=0)
                    .select_related(*EMPLOYEE_SELECT_RELATED, 'loan_type')
                    .order_by('employee__employee_id'))
        queryset = self.ctx.scope(queryset, company)

        loan_type = self.ctx.resolve_loan_type(params)
        if loan_type:
            queryset = queryset.filter(loan_type=loan_type)
        queryset, labels = apply_workforce_filters(queryset, params)

        loans = list(queryset)
        periods = future_periods(company, periods_ahead)
        schedule = loan_forward_schedule(loans, periods)

        rows, band_rows = self._grouped_rows(schedule)

        projected = sum((slot['total'] for slot in schedule), ZERO)
        outstanding = sum((to_decimal(loan.remaining_balance) for loan in loans), ZERO)
        # Anything the window does not reach — a long loan simply runs past it.
        beyond = outstanding - projected

        sections = [
            cards_section([
                card('Open Loans', fmt_int(len(loans)), 'primary', fmt=FMT_INT),
                card('Total Outstanding', fmt_number(outstanding), 'danger', fmt=FMT_MONEY),
                card(f'Due in Next {len(periods)} Periods', fmt_number(projected),
                     'success', fmt=FMT_MONEY),
                card('Falls Beyond Window', fmt_number(beyond), 'muted', fmt=FMT_MONEY),
                card('Average per Period',
                     fmt_number(projected / len(periods) if periods else ZERO),
                     'info', fmt=FMT_MONEY),
            ]),
            info_section({
                'company': self.ctx.company_label(company),
                'window': (f'{periods[0].period_name} to {periods[-1].period_name}'
                           if periods else 'No future pay periods are defined'),
                'loan_type': loan_type.loan_name if loan_type else 'All loan types',
                'department': labels['department'],
                'designation': labels['designation'],
                'generated_by': self.ctx.generated_by(),
            }),
        ]

        # An empty schedule has two very different causes, and the reader can only act on
        # one of them. Naming it is the difference between "there is nothing to recover" and
        # "nobody has generated next year's pay periods yet".
        if not periods:
            sections.append(note_section(
                f'{self.ctx.company_label(company)} has no upcoming pay periods, so there '
                'is nothing to project a recovery schedule onto. Generate the pay-period '
                'calendar for the months ahead (Payroll → Pay Periods → Generate Periods) '
                'and this report will fill in. The outstanding balances above are '
                'unaffected — they are simply not yet scheduled against a period.',
                header='No pay periods defined'))

        if band_rows:
            sections.append(breakdown_section(
                'Projected Inflow by Pay Period', band_rows,
                [column('period', 'Pay Period', width=1.4),
                 column('loans', 'Loans', FMT_INT, width=0.6),
                 column('amount', 'Scheduled Recovery', FMT_MONEY, width=1.0)],
                chart=chart('line', 'period', 'amount', title='Projected Recovery Curve'),
                share_column='amount',
                totals={'loans': 'sum', 'amount': 'sum'}))

        sections.append(table_section(
            'Schedule Detail', DETAIL_COLUMNS, rows, grouped=True, serial=True,
            empty_text=('No upcoming pay periods are defined for this company, so nothing '
                        'can be scheduled — generate the pay-period calendar first.'
                        if not periods else
                        'No loan is open for recovery in this window.')))

        sections.append(note_section(
            'Each open loan contributes its installment to successive pay periods '
            'until its outstanding balance is exhausted; the final period takes the '
            'remainder rather than a full installment, so the schedule totals exactly '
            'the outstanding balance it covers. This is the committed schedule, not a '
            'forecast: it assumes no early settlement, no new lending, and no payroll '
            'run that skips a deduction.',
            header='How the projection works'))

        return {
            'company': company,
            'sub_title': (f'Next {len(periods)} pay periods' if periods
                          else 'No future pay periods'),
            'sections': sections,
        }

    @staticmethod
    def _grouped_rows(schedule):
        """Interleave banner / detail / subtotal markers for the grouped table."""
        rows, band_rows = [], []
        grand = ZERO
        # Running balance per loan, so a reader can watch a loan wind down across
        # the bands rather than seeing only its per-period slice. Carried forward
        # in a dict — recomputing it from the earlier bands each time turns a
        # 500-loan x 12-period schedule into millions of comparisons.
        balance_left = {}

        for slot in schedule:
            period = slot['period']
            if not slot['rows']:
                continue
            rows.append(group_row(
                period.period_name, level=0,
                meta={'payment_date': period.payment_date,
                      'loans': len(slot['rows'])}))
            for entry in slot['rows']:
                loan = entry['record']
                if loan.pk not in balance_left:
                    balance_left[loan.pk] = to_decimal(loan.remaining_balance)
                balance_left[loan.pk] -= entry['amount']
                rows.append({
                    **employee_facts(loan.employee),
                    'loan_type': loan.loan_type.loan_name,
                    'installment': entry['amount'],
                    'installment_no': entry['installment_no'],
                    'balance_after': balance_left[loan.pk],
                })
            rows.append(subtotal_row(f'{period.period_name} Total',
                                     {'installment': slot['total']}, level=0))
            grand += slot['total']
            band_rows.append({'period': period.period_name,
                              'loans': len(slot['rows']), 'amount': slot['total']})

        if rows:
            rows.append(subtotal_row('Grand Total', {'installment': grand},
                                     level=0, grand=True))
        return rows, band_rows
