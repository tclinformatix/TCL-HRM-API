"""
Loan Register — the loan book, as at today.

The report the old ``company_loan_report`` should have been: the same one row
per loan, plus the four things management could not get from it — a KPI strip
(disbursed / collected / outstanding / collection rate / active count), the
book split by status, loan type, purpose and department, a live ``=SUM`` total
on every money column of the workbook, and an on-screen preview that cannot
disagree with the PDF because both come from this one ``build``.
"""

from django.db.models import Count, Sum

from ...models import EmployeeLoan
from ..base import (
    FMT_DATE, FMT_INT, FMT_MONEY, FMT_PERCENT, BaseLoanReport, ZERO,
    breakdown_section, card, cards_section, chart, column, countif,
    fmt_number, fmt_percent, info_section, note_section, sumif, table_section,
    to_decimal,
)
from ..base.recovery import LOAN_DISBURSED_STATUSES, LOAN_OPEN_STATUSES, recovered_between

#: One row per loan. ``width`` is the relative share of the printable page.
DETAIL_COLUMNS = [
    column('employee', 'Employee', width=1.7),
    column('employee_code', 'Emp ID', align='center', width=0.7),
    column('department', 'Department', width=1.0),
    column('loan_type', 'Loan Type', width=1.1),
    column('purpose', 'Purpose', width=0.8),
    column('loan_date', 'Loan Date', FMT_DATE, width=0.8),
    column('principal', 'Principal', FMT_MONEY, width=0.9),
    column('interest_rate', 'Rate %', FMT_PERCENT, width=0.6),
    column('installment', 'Installment', FMT_MONEY, width=0.85),
    column('installments', 'Terms', align='center', width=0.6),
    column('recovered', 'Recovered', FMT_MONEY, width=0.9),
    # Outstanding is a formula in Excel so the workbook recomputes when a user
    # edits Principal or Recovered; the PDF prints the value computed below, so
    # both agree on first open.
    column('outstanding', 'Outstanding', FMT_MONEY, width=0.9,
           formula='={principal}-{recovered}'),
    column('recovered_pct', '% Recovered', FMT_PERCENT, width=0.7,
           formula='=IF({principal}=0,0,{recovered}/{principal}*100)'),
    column('status', 'Status', align='center', width=0.75),
]

MONEY_TOTALS = {'principal': 'sum', 'recovered': 'sum', 'outstanding': 'sum',
                'installment': 'sum'}

#: Entries a breakdown shows before folding the rest into "Other". Chosen to sit
#: under the renderer's side-by-side threshold so a breakdown always keeps its
#: chart beside its table.
BREAKDOWN_LIMIT = 12


class LoanRegisterReport(BaseLoanReport):
    REPORT_NAME = 'Loan Register'
    SHEET_TITLE = 'Loan Register'
    IS_LANDSCAPE = True

    # ── data ────────────────────────────────────────────────────────────────
    def _queryset(self, params, company):
        queryset = (EmployeeLoan.objects
                    .select_related('employee', 'employee__employee_department',
                                    'employee__employee_designation', 'loan_type')
                    .order_by('employee__employee_id', '-loan_date'))
        queryset = self.ctx.scope(queryset, company)

        status = self.ctx.resolve_status(
            params, valid={value for value, _ in EmployeeLoan.STATUS_CHOICES})
        if status:
            queryset = queryset.filter(status=status)
        elif self.ctx.resolve_flag(params, 'include_settled'):
            # Settled means paid out and repaid — never a draft, a rejection or an
            # approval that was not disbursed, none of which is money on the book.
            queryset = queryset.filter(status__in=LOAN_DISBURSED_STATUSES)
        else:
            # Default view is the live book. A completed loan is history, and including
            # it by default makes every outstanding figure look like a rounding error
            # against the lifetime total. This used to filter on the disbursed statuses,
            # which already contain COMPLETED, so the toggle only ever added undisbursed
            # loans to "Total Disbursed".
            queryset = queryset.filter(status__in=LOAN_OPEN_STATUSES)

        loan_type = self.ctx.resolve_loan_type(params)
        if loan_type:
            queryset = queryset.filter(loan_type=loan_type)

        purpose = (params.get('purpose') or '').strip()
        if purpose:
            queryset = queryset.filter(purpose=purpose)

        department = (params.get('department') or '').strip()
        if department:
            queryset = queryset.filter(employee__employee_department_id=department)

        designation = (params.get('designation') or '').strip()
        if designation:
            queryset = queryset.filter(employee__employee_designation_id=designation)

        search = (params.get('search') or '').strip()
        if search:
            queryset = queryset.filter(employee__employee_id__icontains=search)

        date_from, date_to = self.ctx.resolve_period(params)
        if date_from:
            queryset = queryset.filter(loan_date__gte=date_from)
        if date_to:
            queryset = queryset.filter(loan_date__lte=date_to)

        return queryset, status, loan_type, date_from, date_to

    @staticmethod
    def _row(loan, recovered_in_window):
        employee = loan.employee
        principal = to_decimal(loan.loan_amount)
        recovered = to_decimal(loan.total_paid)
        return {
            'employee': employee.employee_full_name(),
            'employee_code': employee.employee_id,
            'department': getattr(employee.employee_department, 'name', '') or '—',
            'designation': getattr(employee.employee_designation, 'title', '') or '—',
            'loan_type': loan.loan_type.loan_name,
            'purpose': (loan.get_purpose_display() if getattr(loan, 'purpose', '')
                        else '—'),
            'loan_date': loan.loan_date,
            'principal': principal,
            'interest_rate': to_decimal(loan.interest_rate),
            'installment': to_decimal(loan.installment_amount),
            'installments': f'{loan.total_installments}',
            'recovered': recovered,
            'recovered_in_window': recovered_in_window,
            'outstanding': to_decimal(loan.remaining_balance),
            'recovered_pct': float(recovered / principal * 100) if principal else 0.0,
            'status': loan.get_status_display(),
            'status_code': loan.status,
        }

    # ── breakdowns ──────────────────────────────────────────────────────────
    @staticmethod
    def _group(rows, key, label_key, limit=None):
        """Roll ``rows`` up by one key, biggest outstanding first.

        ``limit`` collapses the tail into a single "Other" row. A breakdown is a
        shape-of-the-book summary; past a dozen or so entries it stops being one
        and becomes a second detail table that buries the leaders it exists to
        show. The tail is folded rather than dropped, so the section total still
        equals the detail total.
        """
        buckets = {}
        for row in rows:
            bucket = buckets.setdefault(row[key], {
                label_key: row[key], 'loans': 0, 'principal': ZERO,
                'recovered': ZERO, 'outstanding': ZERO,
            })
            bucket['loans'] += 1
            bucket['principal'] += row['principal']
            bucket['recovered'] += row['recovered']
            bucket['outstanding'] += row['outstanding']

        ranked = sorted(buckets.values(), key=lambda b: b['outstanding'], reverse=True)
        if not limit or len(ranked) <= limit:
            return ranked

        head, tail = ranked[:limit], ranked[limit:]
        head.append({
            label_key: f'Other ({len(tail)})',
            'loans': sum(b['loans'] for b in tail),
            'principal': sum((b['principal'] for b in tail), ZERO),
            'recovered': sum((b['recovered'] for b in tail), ZERO),
            'outstanding': sum((b['outstanding'] for b in tail), ZERO),
        })
        return head

    @staticmethod
    def _breakdown_columns(label_key, label, *, live=True):
        """Summary columns, wired to the detail table as live Excel aggregates.

        ``live`` must be False whenever the rows were capped: a folded "Other"
        row has no matching value in the detail column, so its ``SUMIF`` would
        resolve to zero and the workbook would contradict the PDF beside it. A
        literal that matches is worth more than a formula that lies.
        """
        def agg(builder):
            return builder if live else None

        return [
            column(label_key, label, width=1.4),
            column('loans', 'Loans', FMT_INT, width=0.6,
                   excel_agg=agg(countif(label_key, label_key))),
            column('principal', 'Principal', FMT_MONEY, width=0.9,
                   excel_agg=agg(sumif(label_key, label_key, 'principal'))),
            column('recovered', 'Recovered', FMT_MONEY, width=0.9,
                   excel_agg=agg(sumif(label_key, label_key, 'recovered'))),
            column('outstanding', 'Outstanding', FMT_MONEY, width=0.9,
                   excel_agg=agg(sumif(label_key, label_key, 'outstanding'))),
        ]

    def _breakdown(self, rows, key, header, label, chart_kind, chart_value,
                   chart_title, *, limit=BREAKDOWN_LIMIT, empty_text=None):
        grouped = self._group(rows, key, key, limit=limit)
        capped = len(grouped) > 0 and str(grouped[-1][key]).startswith('Other (')
        return breakdown_section(
            header, grouped, self._breakdown_columns(key, label, live=not capped),
            chart=chart(chart_kind, key, chart_value, title=chart_title),
            share_column=chart_value,
            totals={'loans': 'sum', 'principal': 'sum', 'recovered': 'sum',
                    'outstanding': 'sum'},
            empty_text=empty_text)

    # ── build ───────────────────────────────────────────────────────────────
    def build(self, params):
        company = self.ctx.resolve_company(params)
        queryset, status, loan_type, date_from, date_to = self._queryset(params, company)

        loans = list(queryset)
        window_recovery = (recovered_between([loan.pk for loan in loans], date_from, date_to)
                           if (date_from or date_to) else {})
        rows = [self._row(loan, window_recovery.get(loan.pk, ZERO)) for loan in loans]

        principal = sum((row['principal'] for row in rows), ZERO)
        recovered = sum((row['recovered'] for row in rows), ZERO)
        outstanding = sum((row['outstanding'] for row in rows), ZERO)
        # A loan being repaid stays DISBURSED until it completes; counting only ACTIVE
        # (and APPROVED, which is never on the book) reported zero active loans.
        active = sum(1 for row in rows if row['status_code'] in LOAN_OPEN_STATUSES)
        collection_rate = float(recovered / principal * 100) if principal else 0.0

        sections = [
            cards_section([
                card('Total Disbursed', fmt_number(principal), 'primary',
                     excel_sum='principal', fmt=FMT_MONEY),
                card('Recovered to Date', fmt_number(recovered), 'success',
                     excel_sum='recovered', fmt=FMT_MONEY),
                card('Outstanding', fmt_number(outstanding), 'danger',
                     excel_sum='outstanding', fmt=FMT_MONEY),
                card('Collection Rate', fmt_percent(collection_rate), 'info',
                     # Live ratio of the two column totals, so it tracks an edit
                     # to any detail row rather than freezing at export time.
                     excel_formula='=IF(SUM({@principal})=0,0,'
                                   'SUM({@recovered})/SUM({@principal})*100)',
                     fmt=FMT_PERCENT),
                card('Active Loans', f'{active:,}', 'warning', fmt=FMT_INT),
                card('Loans on Book', f'{len(rows):,}', 'muted', fmt=FMT_INT),
            ]),
            info_section({
                'company': self.ctx.company_label(company),
                'status': (status.title() if status else
                           'Open and settled' if self.ctx.resolve_flag(params, 'include_settled')
                           else 'Open (being recovered)'),
                'loan_type': loan_type.loan_name if loan_type else 'All loan types',
                'loan_period': self.ctx.period_label(date_from, date_to),
                'generated_by': self.ctx.generated_by(),
            }),
        ]

        if rows:
            sections += [
                self._breakdown(rows, 'status', 'By Status', 'Status',
                                'donut', 'outstanding', 'Outstanding by Status'),
                self._breakdown(rows, 'loan_type', 'By Loan Type', 'Loan Type',
                                'bar', 'outstanding', 'Outstanding by Loan Type'),
                self._breakdown(rows, 'purpose', 'By Purpose', 'Purpose',
                                'donut', 'principal', 'Borrowing by Purpose',
                                empty_text='No loan on this book records a purpose yet.'),
                self._breakdown(rows, 'department', 'By Department', 'Department',
                                'bar', 'outstanding', 'Outstanding by Department'),
            ]

        columns = list(DETAIL_COLUMNS)
        totals = dict(MONEY_TOTALS)
        if date_from or date_to:
            # Only meaningful when the caller bounded the period — otherwise it
            # is identical to Recovered and just costs a column.
            columns.insert(-1, column('recovered_in_window', 'Recovered in Period',
                                      FMT_MONEY, width=0.95))
            totals['recovered_in_window'] = 'sum'

        sections.append(table_section(
            'Loan Details', columns, rows, totals=totals,
            empty_text='No loans match the selected filters.'))

        sections.append(note_section(
            'Outstanding = Principal - Recovered, as recorded on the loan. '
            '% Recovered is against principal, so a loan carrying interest can '
            'read below 100% while its schedule is complete. Loans are scoped to '
            "the borrower's employing company, not to the company that owns the "
            'loan type.',
            header='Notes'))

        return {
            'company': company,
            'sub_title': self.ctx.period_label(date_from, date_to),
            'sections': sections,
        }
