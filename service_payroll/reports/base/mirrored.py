"""
The report bodies that are genuine mirrors between loans and advances.

Each class here is generic over a :class:`~.flavour.RecordFlavour`; a concrete
report is then a two-line subclass that binds the flavour and its name. Four of
the eight catalogue entries per module come from here (register, arrears,
recovery schedule, exposure), which is four files instead of eight and — more
to the point — one place to fix a number rather than two that can drift.

The loan module keeps its own hand-written versions of these four: they were
written and verified first, and rewriting working, verified reports to prove a
shared abstraction is risk without payoff. New mirrored reports should be added
here rather than to either module.
"""

from ..base import (
    FMT_DATE, FMT_INT, FMT_MONEY, FMT_NUMBER, FMT_PERCENT, BasePayrollReport,
    ZERO, breakdown_section, card, cards_section, chart, column, countif,
    fmt_date, fmt_int, fmt_number, fmt_percent, group_row, info_section, note_section,
    subtotal_row, sumif, table_section, to_decimal,
)
from .filters import (
    EMPLOYEE_SELECT_RELATED, apply_workforce_filters, employee_facts,
)
from .recovery import (
    AGEING_BUCKETS, AGEING_OVERFLOW, EXPOSURE_MULTIPLE_THRESHOLD,
    INSTALLMENT_BURDEN_THRESHOLD, affordability, default_as_of, future_periods,
    monthly_gross_map,
    periods_for_company, skipped_employee_ids_by_period,
)

#: Entries a breakdown shows before folding the tail into "Other". Sits under
#: the PDF renderer's side-by-side threshold so a breakdown keeps its chart
#: beside its table rather than stacking.
BREAKDOWN_LIMIT = 12

BUCKET_ORDER = [label for _, label in AGEING_BUCKETS] + [AGEING_OVERFLOW]


def fold(rows, key, value_keys, limit=BREAKDOWN_LIMIT, rank_by=None):
    """
    Roll ``rows`` up by ``key``, biggest first, folding the tail into "Other".

    Returns ``(rows, capped)``. ``capped`` matters to the caller: a folded
    "Other" row has no matching value in the detail column, so a ``SUMIF`` bound
    to it would resolve to zero and the workbook would contradict the PDF beside
    it. Callers drop ``excel_agg`` when capped.
    """
    rank_by = rank_by or value_keys[0]
    buckets = {}
    for row in rows:
        bucket = buckets.get(row[key])
        if bucket is None:
            bucket = buckets[row[key]] = {key: row[key], 'count': 0}
            for value_key in value_keys:
                bucket[value_key] = ZERO
        bucket['count'] += 1
        for value_key in value_keys:
            bucket[value_key] += row.get(value_key) or ZERO

    ordered = sorted(buckets.values(), key=lambda b: b[rank_by], reverse=True)
    if len(ordered) <= limit:
        return ordered, False

    head, tail = ordered[:limit], ordered[limit:]
    folded = {key: f'Other ({len(tail)})', 'count': sum(b['count'] for b in tail)}
    for value_key in value_keys:
        folded[value_key] = sum((b[value_key] for b in tail), ZERO)
    return head + [folded], True


class MirroredReport(BasePayrollReport):
    """Base for a report that exists in both modules. Subclasses set FLAVOUR."""

    FLAVOUR = None
    IS_LANDSCAPE = True

    @property
    def flavour(self):
        if self.FLAVOUR is None:
            raise NotImplementedError(
                f'{type(self).__name__} must set FLAVOUR to a RecordFlavour.')
        return self.FLAVOUR

    def _scoped(self, params, company, queryset):
        queryset = self.ctx.scope(queryset, company)
        if self.flavour.has_type:
            loan_type = self.ctx.resolve_loan_type(params)
            if loan_type:
                queryset = queryset.filter(loan_type=loan_type)
        return apply_workforce_filters(queryset, params)

    def _type_label(self, params):
        if not self.flavour.has_type:
            return None
        loan_type = self.ctx.resolve_loan_type(params)
        return loan_type.loan_name if loan_type else 'All loan types'


# ── Register ─────────────────────────────────────────────────────────────────

class MirroredRegisterReport(MirroredReport):
    """The whole book: one row per agreement, with the shape of it above."""

    def _columns(self):
        flavour = self.flavour
        columns = [
            column('employee', 'Employee', width=1.7),
            column('employee_code', 'Emp ID', align='center', width=0.7),
            column('department', 'Department', width=1.0),
        ]
        if flavour.has_type:
            columns.append(column('record_type', 'Loan Type', width=1.1))
        columns += [
            column('purpose', 'Purpose', width=0.85),
            column('raised_on', f'{flavour.noun.title()} Date', FMT_DATE, width=0.85),
            column('principal', 'Principal', FMT_MONEY, width=0.95),
        ]
        if flavour.has_interest:
            columns.append(column('interest_rate', 'Rate %', FMT_PERCENT, width=0.6))
        columns += [
            column('installment', 'Installment', FMT_MONEY, width=0.9),
            column('installments', 'Terms', align='center', width=0.6),
            column('recovered', 'Recovered', FMT_MONEY, width=0.95),
            column('outstanding', 'Outstanding', FMT_MONEY, width=0.95,
                   formula='={principal}-{recovered}'),
            column('recovered_pct', '% Recovered', FMT_PERCENT, width=0.75,
                   formula='=IF({principal}=0,0,{recovered}/{principal}*100)'),
            column('status', 'Status', align='center', width=0.8),
        ]
        return columns

    def build(self, params):
        flavour = self.flavour
        company = self.ctx.resolve_company(params)

        queryset = (flavour.model.objects
                    .select_related(*EMPLOYEE_SELECT_RELATED, *flavour.select_related())
                    .order_by('employee__employee_id', f'-{flavour.raised_field}'))

        status = self.ctx.resolve_status(
            params, valid={value for value, _ in flavour.status_choices})
        if status:
            queryset = queryset.filter(status=status)
        elif self.ctx.resolve_flag(params, 'include_settled'):
            # Settled means paid out and fully recovered — never a draft, a rejection or
            # an approval that was not disbursed, none of which is money on the book.
            queryset = queryset.filter(status__in=flavour.disbursed_statuses)
        else:
            # The default view is the live book. Including settled records makes every
            # outstanding figure look like a rounding error against the lifetime total.
            # This used to filter on the disbursed statuses — which already contain the
            # settled ones — so the toggle could only ever add undisbursed records.
            queryset = queryset.filter(status__in=flavour.open_statuses)

        queryset, labels = self._scoped(params, company, queryset)

        purpose = (params.get('purpose') or '').strip()
        if purpose:
            queryset = queryset.filter(purpose=purpose)

        date_from, date_to = self.ctx.resolve_period(params)
        if date_from:
            queryset = queryset.filter(**{f'{flavour.raised_field}__gte': date_from})
        if date_to:
            queryset = queryset.filter(**{f'{flavour.raised_field}__lte': date_to})

        rows = [self._row(record) for record in queryset]

        principal = sum((row['principal'] for row in rows), ZERO)
        recovered = sum((row['recovered'] for row in rows), ZERO)
        outstanding = sum((row['outstanding'] for row in rows), ZERO)
        active = sum(1 for row in rows if row['status_code'] in flavour.open_statuses)

        sections = [
            cards_section([
                card('Total Disbursed', fmt_number(principal), 'primary',
                     excel_sum='principal', fmt=FMT_MONEY),
                card('Recovered to Date', fmt_number(recovered), 'success',
                     excel_sum='recovered', fmt=FMT_MONEY),
                card('Outstanding', fmt_number(outstanding), 'danger',
                     excel_sum='outstanding', fmt=FMT_MONEY),
                card('Collection Rate',
                     fmt_percent(float(recovered / principal * 100) if principal else 0),
                     'info',
                     excel_formula='=IF(SUM({@principal})=0,0,'
                                   'SUM({@recovered})/SUM({@principal})*100)',
                     fmt=FMT_PERCENT),
                card(f'Active {flavour.noun_plural.title()}', fmt_int(active),
                     'warning', fmt=FMT_INT),
                card(f'{flavour.noun_plural.title()} on Book', fmt_int(len(rows)),
                     'muted', fmt=FMT_INT),
            ]),
            info_section({
                'company': self.ctx.company_label(company),
                'status': (status.title() if status else
                           'Open and settled' if self.ctx.resolve_flag(params, 'include_settled')
                           else 'Open (being recovered)'),
                **({'loan_type': self._type_label(params)} if flavour.has_type else {}),
                'purpose': purpose.title() if purpose else 'All purposes',
                'department': labels['department'],
                'designation': labels['designation'],
                'period': self.ctx.period_label(date_from, date_to),
                'generated_by': self.ctx.generated_by(),
            }),
        ]

        if rows:
            sections.append(self._breakdown(rows, 'status', 'Status', 'By Status',
                                            'donut', 'Outstanding by Status'))
            if flavour.has_type:
                sections.append(self._breakdown(rows, 'record_type', 'Loan Type',
                                                'By Loan Type', 'bar',
                                                'Outstanding by Loan Type'))
            sections.append(self._breakdown(rows, 'purpose', 'Purpose', 'By Purpose',
                                            'donut', 'Borrowing by Purpose',
                                            rank='principal'))
            sections.append(self._breakdown(rows, 'department', 'Department',
                                            'By Department', 'bar',
                                            'Outstanding by Department'))

        sections.append(table_section(
            f'{flavour.noun.title()} Details', self._columns(), rows,
            totals={'principal': 'sum', 'recovered': 'sum', 'outstanding': 'sum',
                    'installment': 'sum'},
            empty_text=f'No {flavour.noun_plural} match the selected filters.'))

        sections.append(note_section(
            f'Outstanding = Principal - Recovered, as recorded on the '
            f'{flavour.noun}. % Recovered is measured against principal. '
            f'{flavour.noun_plural.title()} are scoped to the employing company of '
            f'the borrower.',
            header='Notes'))

        return {
            'company': company,
            'sub_title': self.ctx.period_label(date_from, date_to),
            'sections': sections,
        }

    def _row(self, record):
        flavour = self.flavour
        principal = to_decimal(flavour.principal(record))
        recovered = to_decimal(flavour.recovered(record))
        return {
            **employee_facts(record.employee),
            'record_type': flavour.type_name(record),
            'purpose': record.get_purpose_display() if record.purpose else '—',
            'raised_on': flavour.raised_on(record),
            'principal': principal,
            'interest_rate': to_decimal(flavour.interest_rate(record)),
            'installment': to_decimal(record.installment_amount),
            'installments': str(getattr(record, 'total_installments', None)
                                or getattr(record, 'recovery_installments', '')),
            'recovered': recovered,
            'outstanding': to_decimal(record.remaining_balance),
            'recovered_pct': float(recovered / principal * 100) if principal else 0.0,
            'status': record.get_status_display(),
            'status_code': record.status,
        }

    @staticmethod
    def _breakdown(rows, key, label, header, chart_kind, chart_title, rank='outstanding'):
        grouped, capped = fold(rows, key, ['principal', 'recovered', 'outstanding'],
                               rank_by=rank)

        def agg(builder):
            return None if capped else builder

        return breakdown_section(
            header, grouped,
            [column(key, label, width=1.4),
             column('count', 'Count', FMT_INT, width=0.6,
                    excel_agg=agg(countif(key, key))),
             column('principal', 'Principal', FMT_MONEY, width=0.9,
                    excel_agg=agg(sumif(key, key, 'principal'))),
             column('recovered', 'Recovered', FMT_MONEY, width=0.9,
                    excel_agg=agg(sumif(key, key, 'recovered'))),
             column('outstanding', 'Outstanding', FMT_MONEY, width=0.9,
                    excel_agg=agg(sumif(key, key, 'outstanding')))],
            chart=chart(chart_kind, key, rank, title=chart_title),
            share_column=rank,
            totals={'count': 'sum', 'principal': 'sum', 'recovered': 'sum',
                    'outstanding': 'sum'},
            empty_text=f'Nothing to break down by {label.lower()} yet.')


# ── Arrears ──────────────────────────────────────────────────────────────────

class MirroredArrearsReport(MirroredReport):
    """Expected-to-date against actually recovered, aged in pay periods."""

    def _columns(self):
        flavour = self.flavour
        columns = [
            column('employee', 'Employee', width=1.6),
            column('employee_code', 'Emp ID', align='center', width=0.7),
            column('department', 'Department', width=1.1),
        ]
        if flavour.has_type:
            columns.append(column('record_type', 'Loan Type', width=1.0))
        columns += [
            column('recovery_from', 'Recovery From', FMT_DATE, width=0.9),
            column('installment', 'Installment', FMT_MONEY, width=0.9),
            column('periods_elapsed', 'Periods Due', FMT_INT, width=0.7),
            column('expected', 'Expected to Date', FMT_MONEY, width=1.0),
            column('recovered', 'Recovered', FMT_MONEY, width=0.95),
            column('shortfall', 'Shortfall', FMT_MONEY, width=0.95,
                   formula='=MAX(0,{expected}-{recovered})'),
            column('periods_behind', 'Behind', FMT_INT, width=0.6),
        ]
        if flavour.skippable:
            columns += [column('skip_periods', 'Skipped', FMT_INT, width=0.6),
                        column('genuine_periods', 'Genuine', FMT_INT, width=0.6)]
        columns += [
            column('ageing_bucket', 'Ageing', align='center', width=0.9),
            column('outstanding', 'Outstanding', FMT_MONEY, width=0.95),
        ]
        return columns

    def build(self, params):
        flavour = self.flavour
        company = self.ctx.resolve_company(params, required=True)
        as_of = self.ctx.resolve_period({'date_from': params.get('as_of_date')})[0]
        bucket_filter = (params.get('ageing_bucket') or '').strip()

        queryset = flavour.open_queryset().select_related(
            *EMPLOYEE_SELECT_RELATED, *flavour.select_related())
        queryset, labels = self._scoped(params, company, queryset)

        # One query for the period calendar and (for loans) one for the skip map,
        # then every record is scored in memory — the alternative is two queries
        # per record, which on a 500-record book is 1000 round trips per render.
        periods = periods_for_company(company, upto=as_of)
        skips = skipped_employee_ids_by_period(company) if flavour.skippable else {}
        # The last period payroll has posted, not the last one generated — see default_as_of.
        effective_as_of = as_of or default_as_of(company)

        rows = []
        for record in queryset:
            position = flavour.arrears_fn(record, periods, effective_as_of, skips)
            if position['genuine_periods'] <= 0:
                continue
            if bucket_filter and position['ageing_bucket'] != bucket_filter:
                continue
            rows.append({
                **employee_facts(record.employee),
                'record_type': flavour.type_name(record),
                'recovery_from': flavour.anchor_fn(record),
                'installment': to_decimal(record.installment_amount),
                'periods_elapsed': position['periods_elapsed'],
                'expected': position['expected'],
                'recovered': position['recovered'],
                'shortfall': position['shortfall'],
                'periods_behind': position['periods_behind'],
                'skip_periods': position['skip_periods'],
                'genuine_periods': position['genuine_periods'],
                'ageing_bucket': position['ageing_bucket'],
                'outstanding': to_decimal(record.remaining_balance),
            })

        rows.sort(key=lambda row: (-row['genuine_periods'], -row['shortfall']))

        shortfall = sum((row['shortfall'] for row in rows), ZERO)
        exposure = sum((row['outstanding'] for row in rows), ZERO)
        worst = max((row['genuine_periods'] for row in rows), default=0)

        sections = [
            cards_section([
                card(f'{flavour.noun_plural.title()} in Arrears', fmt_int(len(rows)),
                     'danger', fmt=FMT_INT),
                card('Total Shortfall', fmt_number(shortfall), 'danger',
                     excel_sum='shortfall', fmt=FMT_MONEY),
                card('Exposure at Risk', fmt_number(exposure), 'warning',
                     excel_sum='outstanding', fmt=FMT_MONEY),
                card('Worst Ageing', f'{worst} period{"" if worst == 1 else "s"}',
                     'danger' if worst else 'success'),
            ]),
            info_section({
                'company': self.ctx.company_label(company),
                'as_at': (fmt_date(effective_as_of) if effective_as_of
                          else 'Latest pay period'),
                **({'loan_type': self._type_label(params)} if flavour.has_type else {}),
                'department': labels['department'],
                'designation': labels['designation'],
                'ageing_filter': bucket_filter or 'All ageing buckets',
                'generated_by': self.ctx.generated_by(),
            }),
        ]

        if rows:
            sections.append(self._by_ageing(rows))
            sections.append(self._by_department(rows))

        sections.append(table_section(
            f'{flavour.noun_plural.title()} in Arrears', self._columns(), rows,
            totals={'expected': 'sum', 'recovered': 'sum', 'shortfall': 'sum',
                    'outstanding': 'sum', 'installment': 'sum'},
            empty_text=(f'No {flavour.noun} is behind on recovery for the selected '
                        f'filters.')))

        skip_note = (
            ' Skipped counts the pay periods on which payroll deliberately '
            'suspended this deduction (PayrollRun.skip_loan_for_employees); '
            'Genuine is the remainder, and only Genuine drives the ageing bucket. '
            if flavour.skippable else
            ' Payroll always recovers a salary advance — there is no per-run skip '
            'switch for one — so every period behind here is a genuine one. ')

        sections.append(note_section(
            'Expected to Date = elapsed pay periods x installment, capped at the '
            'principal. Behind = shortfall divided by one installment, so someone '
            'who paid a double installment is not counted as behind for the period '
            'they then skipped.' + skip_note,
            header='How arrears are measured'))

        return {
            'company': company,
            'sub_title': (f'As at {fmt_date(effective_as_of)}' if effective_as_of
                          else 'As at latest pay period'),
            'sections': sections,
        }

    @staticmethod
    def _by_ageing(rows):
        grouped, _ = fold(rows, 'ageing_bucket', ['shortfall', 'outstanding'],
                          limit=len(BUCKET_ORDER))
        grouped.sort(key=lambda b: BUCKET_ORDER.index(b['ageing_bucket'])
                     if b['ageing_bucket'] in BUCKET_ORDER else len(BUCKET_ORDER))
        return breakdown_section(
            'By Ageing', grouped,
            [column('ageing_bucket', 'Ageing', width=1.0),
             column('count', 'Records', FMT_INT, width=0.7,
                    excel_agg=countif('ageing_bucket', 'ageing_bucket')),
             column('shortfall', 'Shortfall', FMT_MONEY, width=0.9,
                    excel_agg=sumif('ageing_bucket', 'ageing_bucket', 'shortfall')),
             column('outstanding', 'Exposure', FMT_MONEY, width=0.9,
                    excel_agg=sumif('ageing_bucket', 'ageing_bucket', 'outstanding'))],
            chart=chart('bar', 'ageing_bucket', 'shortfall', title='Shortfall by Ageing'),
            share_column='shortfall',
            totals={'count': 'sum', 'shortfall': 'sum', 'outstanding': 'sum'})

    @staticmethod
    def _by_department(rows):
        grouped, capped = fold(rows, 'department', ['shortfall', 'outstanding'])

        def agg(builder):
            return None if capped else builder

        return breakdown_section(
            'By Department', grouped,
            [column('department', 'Department', width=1.4),
             column('count', 'Records', FMT_INT, width=0.7,
                    excel_agg=agg(countif('department', 'department'))),
             column('shortfall', 'Shortfall', FMT_MONEY, width=0.9,
                    excel_agg=agg(sumif('department', 'department', 'shortfall'))),
             column('outstanding', 'Exposure', FMT_MONEY, width=0.9,
                    excel_agg=agg(sumif('department', 'department', 'outstanding')))],
            chart=chart('bar', 'department', 'shortfall',
                        title='Shortfall by Department'),
            share_column='shortfall',
            totals={'count': 'sum', 'shortfall': 'sum', 'outstanding': 'sum'})


# ── Forward recovery schedule ────────────────────────────────────────────────

class MirroredRecoveryScheduleReport(MirroredReport):
    """Committed recovery per pay period ahead, banded by period."""

    DEFAULT_PERIODS_AHEAD = 6
    MAX_PERIODS_AHEAD = 24

    def _columns(self):
        columns = [
            column('employee', 'Employee', width=1.8),
            column('employee_code', 'Emp ID', align='center', width=0.8),
            column('department', 'Department', width=1.2),
        ]
        if self.flavour.has_type:
            columns.append(column('record_type', 'Loan Type', width=1.1))
        columns += [
            column('installment', 'Scheduled Installment', FMT_MONEY, width=1.1),
            column('installment_no', 'Installment #', FMT_INT, width=0.8),
            column('balance_after', 'Balance After', FMT_MONEY, width=1.0),
        ]
        return columns

    def build(self, params):

        flavour = self.flavour
        company = self.ctx.resolve_company(params, required=True)
        periods_ahead = self.ctx.resolve_int(
            params, 'periods_ahead', default=self.DEFAULT_PERIODS_AHEAD,
            minimum=1, maximum=self.MAX_PERIODS_AHEAD)

        queryset = (flavour.open_queryset()
                    .filter(installment_amount__gt=0)
                    .select_related(*EMPLOYEE_SELECT_RELATED, *flavour.select_related())
                    .order_by('employee__employee_id'))
        queryset, labels = self._scoped(params, company, queryset)

        records = list(queryset)
        periods = future_periods(company, periods_ahead)
        schedule = flavour.schedule_fn(records, periods)
        rows, band_rows = self._grouped_rows(schedule)

        projected = sum((slot['total'] for slot in schedule), ZERO)
        outstanding = sum((to_decimal(r.remaining_balance) for r in records), ZERO)

        sections = [
            cards_section([
                card(f'Open {flavour.noun_plural.title()}', fmt_int(len(records)),
                     'primary', fmt=FMT_INT),
                card('Total Outstanding', fmt_number(outstanding), 'danger',
                     fmt=FMT_MONEY),
                card(f'Due in Next {len(periods)} Periods', fmt_number(projected),
                     'success', fmt=FMT_MONEY),
                card('Falls Beyond Window', fmt_number(outstanding - projected),
                     'muted', fmt=FMT_MONEY),
                card('Average per Period',
                     fmt_number(projected / len(periods) if periods else ZERO),
                     'info', fmt=FMT_MONEY),
            ]),
            info_section({
                'company': self.ctx.company_label(company),
                'window': (f'{periods[0].period_name} to {periods[-1].period_name}'
                           if periods else 'No future pay periods are defined'),
                **({'loan_type': self._type_label(params)} if flavour.has_type else {}),
                'department': labels['department'],
                'designation': labels['designation'],
                'generated_by': self.ctx.generated_by(),
            }),
        ]

        # An empty schedule has two very different causes and the reader can only act on
        # one of them — see the same note on LoanRecoveryScheduleReport.
        if not periods:
            sections.append(note_section(
                f'{self.ctx.company_label(company)} has no upcoming pay periods, so there '
                f'is nothing to project a recovery schedule onto. Generate the pay-period '
                f'calendar for the months ahead (Payroll → Pay Periods → Generate Periods) '
                f'and this report will fill in. The outstanding balances above are '
                f'unaffected — they are simply not yet scheduled against a period.',
                header='No pay periods defined'))

        if band_rows:
            sections.append(breakdown_section(
                'Projected Inflow by Pay Period', band_rows,
                [column('period', 'Pay Period', width=1.4),
                 column('count', 'Records', FMT_INT, width=0.7),
                 column('amount', 'Scheduled Recovery', FMT_MONEY, width=1.0)],
                chart=chart('line', 'period', 'amount',
                            title='Projected Recovery Curve'),
                share_column='amount',
                totals={'count': 'sum', 'amount': 'sum'}))

        sections.append(table_section(
            'Schedule Detail', self._columns(), rows, grouped=True, serial=True,
            empty_text=('No upcoming pay periods are defined for this company, so nothing '
                        'can be scheduled — generate the pay-period calendar first.'
                        if not periods else
                        f'No {flavour.noun} is open for recovery in this window.')))

        sections.append(note_section(
            f'Each open {flavour.noun} contributes its installment to successive '
            f'pay periods until its outstanding balance is exhausted; the final '
            f'period takes the remainder rather than a full installment, so the '
            f'schedule totals exactly the outstanding balance it covers. This is '
            f'the committed schedule, not a forecast: it assumes no early '
            f'settlement and no new lending.',
            header='How the projection works'))

        return {
            'company': company,
            'sub_title': (f'Next {len(periods)} pay periods' if periods
                          else 'No future pay periods'),
            'sections': sections,
        }

    def _grouped_rows(self, schedule):
        flavour = self.flavour
        rows, band_rows = [], []
        grand = ZERO
        # Running balance per record, carried forward in a dict — recomputing it
        # from the earlier bands each time turns a 500-record x 12-period
        # schedule into millions of comparisons.
        balance_left = {}

        for slot in schedule:
            if not slot['rows']:
                continue
            period = slot['period']
            rows.append(group_row(period.period_name, level=0,
                                  meta={'payment_date': period.payment_date,
                                        'records': len(slot['rows'])}))
            for entry in slot['rows']:
                record = entry['record']
                if record.pk not in balance_left:
                    balance_left[record.pk] = to_decimal(record.remaining_balance)
                balance_left[record.pk] -= entry['amount']
                rows.append({
                    **employee_facts(record.employee),
                    'record_type': flavour.type_name(record),
                    'installment': entry['amount'],
                    'installment_no': entry['installment_no'],
                    'balance_after': balance_left[record.pk],
                })
            rows.append(subtotal_row(f'{period.period_name} Total',
                                     {'installment': slot['total']}, level=0))
            grand += slot['total']
            band_rows.append({'period': period.period_name,
                              'count': len(slot['rows']), 'amount': slot['total']})

        if rows:
            rows.append(subtotal_row('Grand Total', {'installment': grand},
                                     level=0, grand=True))
        return rows, band_rows


# ── Exposure & affordability ─────────────────────────────────────────────────

class MirroredExposureReport(MirroredReport):
    """Combined burden per borrower, measured against their own salary."""

    COLUMNS = [
        column('employee', 'Employee', width=1.7),
        column('employee_code', 'Emp ID', align='center', width=0.7),
        column('department', 'Department', width=1.2),
        column('designation', 'Designation', width=1.2),
        column('count', 'Records', FMT_INT, width=0.6),
        column('monthly_gross', 'Monthly Salary', FMT_MONEY, width=1.0),
        column('installment', 'Monthly Installment', FMT_MONEY, width=1.05),
        column('installment_pct', '% of Salary', FMT_PERCENT, width=0.8,
               formula='=IF({monthly_gross}=0,"",{installment}/{monthly_gross}*100)'),
        column('outstanding', 'Outstanding', FMT_MONEY, width=1.0),
        column('exposure_multiple', 'Salary Multiple', FMT_NUMBER, width=0.85,
               formula='=IF({monthly_gross}=0,"",{outstanding}/{monthly_gross})'),
        column('flags', 'Flags', align='center', width=1.0),
    ]

    def build(self, params):
        flavour = self.flavour
        company = self.ctx.resolve_company(params, required=True)
        only_over = self.ctx.resolve_flag(params, 'only_over_threshold')

        queryset = flavour.open_queryset().select_related(
            *EMPLOYEE_SELECT_RELATED, *flavour.select_related())
        queryset, labels = self._scoped(params, company, queryset)

        records = list(queryset)
        gross = monthly_gross_map({record.employee_id for record in records})
        rows = self._by_employee(records, gross)
        if only_over:
            rows = [row for row in rows if row['flags'] != '—']
        rows.sort(key=lambda row: row['outstanding'], reverse=True)

        outstanding = sum((row['outstanding'] for row in rows), ZERO)
        installment = sum((row['installment'] for row in rows), ZERO)

        sections = [
            cards_section([
                card('Borrowers', fmt_int(len(rows)), 'primary', fmt=FMT_INT),
                card('Total Outstanding', fmt_number(outstanding), 'danger',
                     excel_sum='outstanding', fmt=FMT_MONEY),
                card('Monthly Deduction', fmt_number(installment), 'info',
                     excel_sum='installment', fmt=FMT_MONEY),
                card(f'Installment > {int(INSTALLMENT_BURDEN_THRESHOLD * 100)}% of Salary',
                     fmt_int(sum(1 for r in rows if r['over_installment'])),
                     'warning', fmt=FMT_INT),
                card(f'Outstanding > {int(EXPOSURE_MULTIPLE_THRESHOLD)}x Salary',
                     fmt_int(sum(1 for r in rows if r['over_exposure'])),
                     'danger', fmt=FMT_INT),
                card('Salary Unknown',
                     fmt_int(sum(1 for r in rows if r['monthly_gross'] is None)),
                     'muted', fmt=FMT_INT),
            ]),
            info_section({
                'company': self.ctx.company_label(company),
                **({'loan_type': self._type_label(params)} if flavour.has_type else {}),
                'department': labels['department'],
                'designation': labels['designation'],
                'shown': ('Over-threshold borrowers only' if only_over
                          else f'All borrowers with an open {flavour.noun}'),
                'generated_by': self.ctx.generated_by(),
            }),
        ]

        if rows:
            sections.append(self._rollup(rows, 'department', 'Department', 'By Department'))
            sections.append(self._rollup(rows, 'designation', 'Designation', 'By Designation'))

        sections.append(table_section(
            'Exposure by Employee', self.COLUMNS, rows,
            totals={'outstanding': 'sum', 'installment': 'sum', 'count': 'sum'},
            empty_text=f'No employee holds an open {flavour.noun} for these filters.'))

        sections.append(note_section(
            f'Monthly Salary is the employee\'s active salary assignment. '
            f'Allowances are excluded deliberately — they vary per payroll run, '
            f'and including a projection of them would make every ratio look safer '
            f'than what payroll actually deducts against. A row is flagged when the '
            f'combined installment exceeds '
            f'{int(INSTALLMENT_BURDEN_THRESHOLD * 100)}% of monthly salary, or '
            f'combined outstanding exceeds {int(EXPOSURE_MULTIPLE_THRESHOLD)}x it. '
            f'Where no active salary assignment exists both ratios are left blank '
            f'rather than shown as zero — a fabricated 0% reads as "comfortably '
            f'within limits", which is the opposite of what an unknown salary means.',
            header='How affordability is measured'))

        return {
            'company': company,
            'sub_title': ('Over-threshold borrowers' if only_over
                          else f'All borrowers with an open {flavour.noun}'),
            'sections': sections,
        }

    @staticmethod
    def _by_employee(records, gross):
        """One row per borrower — three small agreements is the risk a per-record
        view hides."""
        buckets = {}
        for record in records:
            bucket = buckets.get(record.employee_id)
            if bucket is None:
                bucket = buckets[record.employee_id] = {
                    **employee_facts(record.employee),
                    'count': 0, 'installment': ZERO, 'outstanding': ZERO}
            bucket['count'] += 1
            bucket['installment'] += to_decimal(record.installment_amount)
            bucket['outstanding'] += to_decimal(record.remaining_balance)

        rows = []
        for employee_id, bucket in buckets.items():
            position = affordability(bucket['installment'], bucket['outstanding'],
                                     gross.get(employee_id))
            flags = []
            if position['over_installment']:
                flags.append('Installment')
            if position['over_exposure']:
                flags.append('Exposure')
            rows.append({**bucket,
                         'monthly_gross': position['monthly_gross'],
                         'installment_pct': position['installment_pct'],
                         'exposure_multiple': position['exposure_multiple'],
                         'over_installment': position['over_installment'],
                         'over_exposure': position['over_exposure'],
                         'flags': ' + '.join(flags) if flags else '—'})
        return rows

    @staticmethod
    def _rollup(rows, key, label, header):
        grouped, _ = fold(rows, key, ['installment', 'outstanding'])
        # No excel_agg: this groups employee-level rows the detail table also
        # carries, but a folded "Other" row would break a SUMIF, so the section
        # stays literal in the workbook too.
        return breakdown_section(
            header, grouped,
            [column(key, label, width=1.4),
             column('count', 'Borrowers', FMT_INT, width=0.7),
             column('installment', 'Monthly Deduction', FMT_MONEY, width=1.0),
             column('outstanding', 'Outstanding', FMT_MONEY, width=1.0)],
            chart=chart('bar', key, 'outstanding', title=f'Outstanding by {label}'),
            share_column='outstanding',
            totals={'count': 'sum', 'installment': 'sum', 'outstanding': 'sum'})
