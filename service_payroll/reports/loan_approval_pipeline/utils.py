"""
Loan Approval Pipeline — which applications are stuck, where, and for how long.

``LoanSignatoryLayer`` and ``LoanSignatoryApprovalLayer`` have existed since the
approval workflow shipped and no report has ever touched them. The consequence
is that an application sitting unapproved for six weeks is invisible unless
somebody opens that specific loan.

For each pending application this reports the layer it is waiting at, who owns
that layer, and the age of the wait — measured from when the *current* layer
became the blocking one, not from when the application was raised, so a fast
approver behind a slow one is not blamed for the whole delay.
"""

from datetime import date

from django.utils.timezone import localtime

from ...models import EmployeeLoan, LoanSignatoryApprovalLayer
from ..base import (
    FMT_DATE, FMT_INT, FMT_MONEY, BaseLoanReport, ZERO, breakdown_section, card,
    cards_section, chart, column, countif, fmt_int, fmt_number, info_section,
    note_section, table_section, to_decimal,
)
from ..base.filters import (
    EMPLOYEE_SELECT_RELATED, apply_workforce_filters, employee_facts,
)

#: Waiting-time buckets, in days.
AGE_BUCKETS = ((3, '0-3 days'), (7, '4-7 days'), (14, '8-14 days'), (30, '15-30 days'))
AGE_OVERFLOW = 'Over 30 days'
AGE_ORDER = [label for _, label in AGE_BUCKETS] + [AGE_OVERFLOW]

#: Applications that are waiting on somebody. DRAFT has not been submitted, so
#: it is not stuck in the pipeline — it is stuck with the applicant.
PENDING_STATUSES = ('PENDING',)

DETAIL_COLUMNS = [
    column('employee', 'Applicant', width=1.6),
    column('employee_code', 'Emp ID', align='center', width=0.7),
    column('department', 'Department', width=1.1),
    column('loan_type', 'Type', width=1.0),
    column('loan_amount', 'Amount', FMT_MONEY, width=0.9),
    column('applied_on', 'Applied', FMT_DATE, width=0.8),
    column('layer_label', 'Waiting At', width=1.3),
    column('layer_order', 'Layer', FMT_INT, width=0.5),
    column('approver', 'Approver', width=1.4),
    column('waiting_since', 'Waiting Since', FMT_DATE, width=0.85),
    column('days_waiting', 'Days', FMT_INT, width=0.5),
    column('age_bucket', 'Age', align='center', width=0.85),
    column('layers_done', 'Cleared', width=0.7),
]


class ApprovalPipelineReport(BaseLoanReport):
    """Shared body; the two modules bind their own models below.

    Parameterised rather than duplicated because the approval workflow is
    genuinely identical between the two — same layer types, same statuses, same
    ordering — and only the model names and the FK back to the record differ.
    """

    RECORD_MODEL = None
    LAYER_MODEL = None
    #: Name of the FK on the layer model pointing back at the record.
    LAYER_RECORD_FIELD = 'loan'
    RAISED_FIELD = 'loan_date'
    AMOUNT_FIELD = 'loan_amount'
    HAS_TYPE = True
    NOUN = 'loan'

    def build(self, params):
        company = self.ctx.resolve_company(params, required=True)
        date_from, date_to = self.ctx.resolve_period(params)

        queryset = (self.RECORD_MODEL.objects
                    .filter(status__in=PENDING_STATUSES)
                    .select_related(*EMPLOYEE_SELECT_RELATED,
                                    *(('loan_type',) if self.HAS_TYPE else ())))
        queryset = self.ctx.scope(queryset, company)

        loan_type = self.ctx.resolve_loan_type(params) if self.HAS_TYPE else None
        if loan_type:
            queryset = queryset.filter(loan_type=loan_type)
        queryset, labels = apply_workforce_filters(queryset, params)
        if date_from:
            queryset = queryset.filter(**{f'{self.RAISED_FIELD}__gte': date_from})
        if date_to:
            queryset = queryset.filter(**{f'{self.RAISED_FIELD}__lte': date_to})

        loans = list(queryset)
        layers_by_loan = self._layers_for(loans)
        today = date.today()

        rows = []
        for loan in loans:
            layers = layers_by_loan.get(loan.pk, [])
            blocking = next((layer for layer in layers if layer.status == 'Pending'), None)
            cleared = sum(1 for layer in layers
                          if layer.status in ('Approved', 'Bypassed'))
            since = self._waiting_since(loan, layers, blocking)
            days = (today - since).days if since else 0
            rows.append({
                **employee_facts(loan.employee),
                'loan_type': (loan.loan_type.loan_name if self.HAS_TYPE else '—'),
                'loan_amount': to_decimal(getattr(loan, self.AMOUNT_FIELD)),
                'applied_on': getattr(loan, self.RAISED_FIELD),
                'layer_label': self._layer_label(blocking),
                'layer_order': blocking.layer_order if blocking else 0,
                'approver': self._approver_label(blocking),
                'waiting_since': since,
                'days_waiting': days,
                'age_bucket': self._age_bucket(days),
                'layers_done': (f'{cleared} / {len(layers)}' if layers
                                else 'Not routed'),
                'unrouted': not layers,
            })

        rows.sort(key=lambda row: -row['days_waiting'])

        amount = sum((row['loan_amount'] for row in rows), ZERO)
        stalled = sum(1 for row in rows if row['days_waiting'] > 7)
        unrouted = sum(1 for row in rows if row['unrouted'])
        oldest = max((row['days_waiting'] for row in rows), default=0)

        sections = [
            cards_section([
                card('Awaiting Approval', fmt_int(len(rows)), 'warning', fmt=FMT_INT),
                card('Value Pending', fmt_number(amount), 'primary',
                     excel_sum='loan_amount', fmt=FMT_MONEY),
                card('Waiting Over 7 Days', fmt_int(stalled),
                     'danger' if stalled else 'muted', fmt=FMT_INT),
                card('Oldest Wait', f'{oldest} day{"" if oldest == 1 else "s"}',
                     'danger' if oldest > 14 else 'info'),
                card('Not Routed', fmt_int(unrouted),
                     'danger' if unrouted else 'muted', fmt=FMT_INT),
            ]),
            info_section({
                'company': self.ctx.company_label(company),
                **({'loan_type': loan_type.loan_name if loan_type else 'All loan types'}
                   if self.HAS_TYPE else {}),
                'department': labels['department'],
                'designation': labels['designation'],
                'applied_between': self.ctx.period_label(date_from, date_to),
                'generated_by': self.ctx.generated_by(),
            }),
        ]

        if rows:
            sections.append(self._by_age(rows))
            sections.append(self._by_approver(rows))

        sections.append(table_section(
            'Pending Applications', DETAIL_COLUMNS, rows,
            totals={'loan_amount': 'sum'},
            empty_text=f'No {self.NOUN} application is awaiting approval.'))

        sections.append(note_section(
            'Days is measured from when the current layer became the blocking one '
            '— the moment the previous layer approved — not from when the '
            'application was raised, so an approver is only aged against their own '
            'wait. "Not routed" means the application is PENDING but has no '
            'approval layers at all, which usually means the submission to the '
            'signatory engine did not complete; those need attention before any '
            'approver can act. Draft applications are excluded: they are waiting '
            'on the applicant, not on the company.',
            header='How waiting time is measured'))

        return {
            'company': company,
            'sub_title': (f'{len(rows)} {self.NOUN} application'
                          f'{"" if len(rows) == 1 else "s"} awaiting approval'),
            'sections': sections,
        }


    def _layers_for(self, records):
        """``{record_id: [layer, ...]}`` in approval order, in one query."""
        if not records:
            return {}
        field = self.LAYER_RECORD_FIELD
        layers = (self.LAYER_MODEL.objects
                  .filter(**{f'{field}__in': records})
                  .select_related('signatory', 'line_manager_lead', 'department_lead')
                  .order_by('layer_order', 'pk'))
        grouped = {}
        for layer in layers:
            grouped.setdefault(getattr(layer, f'{field}_id'), []).append(layer)
        return grouped

    @staticmethod
    def _waiting_since(loan, layers, blocking):
        """When the blocking layer started blocking.

        The previous layer's action time if there is one; otherwise the moment
        the application entered the pipeline.
        """
        def as_date(value):
            if not value:
                return None
            return localtime(value).date() if hasattr(value, 'tzinfo') else value

        if blocking is not None:
            earlier = [layer for layer in layers
                       if layer.layer_order < blocking.layer_order
                       and layer.status != 'Pending']
            if earlier:
                latest = max(earlier, key=lambda layer: layer.updated_at)
                return as_date(latest.updated_at)
            return as_date(blocking.created_at)
        return as_date(loan.updated_at) or loan.loan_date

    @staticmethod
    def _layer_label(layer):
        if layer is None:
            return 'Not routed to any approver'
        return layer.get_layer_type_display()

    @staticmethod
    def _approver_label(layer):
        if layer is None:
            return '—'
        if layer.layer_type == 'LINE_MANAGER' and layer.line_manager_lead:
            return layer.line_manager_lead.employee_full_name()
        if layer.layer_type == 'DEPARTMENT_HEAD' and layer.department_lead:
            return layer.department_lead.employee_full_name()
        if layer.signatory_id:
            names = [employee.employee_full_name()
                     for employee in layer.signatory.signatory.all()[:3]]
            return ', '.join(names) if names else f'Signatory layer {layer.signatory.signatory_layer}'
        return '—'

    @staticmethod
    def _age_bucket(days):
        for bound, label in AGE_BUCKETS:
            if days <= bound:
                return label
        return AGE_OVERFLOW

    @staticmethod
    def _by_age(rows):
        buckets = {}
        for row in rows:
            bucket = buckets.setdefault(row['age_bucket'], {
                'age_bucket': row['age_bucket'], 'applications': 0, 'loan_amount': ZERO})
            bucket['applications'] += 1
            bucket['loan_amount'] += row['loan_amount']
        ordered = sorted(buckets.values(), key=lambda b: AGE_ORDER.index(b['age_bucket']))
        return breakdown_section(
            'By Waiting Time', ordered,
            [column('age_bucket', 'Waiting', width=1.0),
             column('applications', 'Applications', FMT_INT, width=0.8,
                    excel_agg=countif('age_bucket', 'age_bucket')),
             column('loan_amount', 'Value', FMT_MONEY, width=1.0)],
            chart=chart('bar', 'age_bucket', 'applications',
                        title='Applications by Waiting Time'),
            share_column='loan_amount',
            totals={'applications': 'sum', 'loan_amount': 'sum'})

    @staticmethod
    def _by_approver(rows):
        buckets = {}
        for row in rows:
            bucket = buckets.setdefault(row['approver'], {
                'approver': row['approver'], 'applications': 0,
                'loan_amount': ZERO, 'oldest': 0})
            bucket['applications'] += 1
            bucket['loan_amount'] += row['loan_amount']
            bucket['oldest'] = max(bucket['oldest'], row['days_waiting'])
        ordered = sorted(buckets.values(), key=lambda b: b['oldest'], reverse=True)[:12]
        return breakdown_section(
            'By Approver', ordered,
            [column('approver', 'Approver', width=1.6),
             column('applications', 'Waiting On Them', FMT_INT, width=0.8),
             column('loan_amount', 'Value', FMT_MONEY, width=1.0),
             column('oldest', 'Oldest (days)', FMT_INT, width=0.7)],
            chart=chart('bar', 'approver', 'applications',
                        title='Backlog by Approver'),
            share_column='loan_amount',
            empty_text='No application is waiting at a named approver.')


class LoanApprovalPipelineReport(ApprovalPipelineReport):
    REPORT_NAME = 'Loan Approval Pipeline'
    SHEET_TITLE = 'Approval Pipeline'
    RECORD_MODEL = EmployeeLoan
    LAYER_MODEL = LoanSignatoryApprovalLayer
    LAYER_RECORD_FIELD = 'loan'
    RAISED_FIELD = 'loan_date'
    AMOUNT_FIELD = 'loan_amount'
    HAS_TYPE = True
    NOUN = 'loan'
