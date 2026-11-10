"""
Everything an application document needs, gathered once.

Both the on-screen preview and the PDF go through this builder, which is what
makes the preview trustworthy: the two cannot disagree about a number because
there is only one place either can get it from — the same property
``BaseSectionReport.preview()`` gives the reports.
"""

import logging
from decimal import Decimal

from report_engine.formatting import ZERO, fmt_date, fmt_number, fmt_percent, to_decimal
from signatory_bridge.client import ERPSignatoryClient

from ...models import ApplicationTemplate, EmployeeLoan, SalaryAdvance
from ...reports.base.recovery import (
    ADVANCE_OPEN_STATUSES, LOAN_OPEN_STATUSES, loan_arrears, loan_conduct,
    default_as_of, monthly_gross_map, periods_for_company, skipped_employee_ids_by_period,
)
from . import blocks as block_schema
from . import placeholders as placeholder_lib

logger = logging.getLogger(__name__)

MODULE_LOAN = ApplicationTemplate.MODULE_LOAN
MODULE_ADVANCE = ApplicationTemplate.MODULE_SALARY_ADVANCE
MODULE_PAYMENT_COLLECTION = ApplicationTemplate.MODULE_PAYROLL_PAYMENT_COLLECTION

#: The task type the signatory bridge knows each module by.
SIGNATORY_TASK_TYPE = {
    MODULE_LOAN: 'employee_loan',
    MODULE_ADVANCE: 'salary_advance',
    MODULE_PAYMENT_COLLECTION: 'payroll_payment_collection',
}

#: Record statuses at which a loan / advance has cleared its approval chain.
#: Anything earlier (Draft, Pending) or off the path (Rejected, Cancelled)
#: prints no approvals at all.
APPROVED_RECORD_STATUSES = {
    MODULE_LOAN: ('APPROVED', 'DISBURSED', 'ACTIVE', 'COMPLETED'),
    MODULE_ADVANCE: ('APPROVED', 'PARTIALLY_DISBURSED', 'DISBURSED', 'PAID', 'RECOVERED'),
}


def _sequence_sort_key(key):
    """Order approval layers 1, 2, ... 10 rather than "1", "10", "2".

    JSON turns the bridge's integer sequence numbers into object keys, so sorting
    them as strings reorders the signature strip once a chain reaches ten layers.
    """
    try:
        return (0, int(key), '')
    except (TypeError, ValueError):
        return (1, 0, str(key))


class ApplicationContextBuilder:
    """Resolves one application into everything the blocks can render."""

    def __init__(self, record, module, request=None):
        self.record = record
        self.module = module
        self.request = request
        self.is_loan = module == MODULE_LOAN
        self.is_payment_collection = module == MODULE_PAYMENT_COLLECTION
        self.employee = record.employee
        self.company = self.employee.employee_company

    # ── public ──────────────────────────────────────────────────────────────
    def build(self):
        if self.is_payment_collection:
            return self._build_payment_collection()

        salary = self.salary_context()
        return {
            'module': self.module,
            'record': self.record,
            'employee': self.employee,
            'company': self.company,
            'placeholders': placeholder_lib.build_context(
                self.record, self.module, employee=self.employee,
                company=self.company, salary=salary),
            'request_details': self.request_details(salary),
            'advance_deductions': None if self.is_loan else self.advance_deductions(),
            'salary': salary,
            'salary_rows': self.salary_rows(salary),
            'history': self.history(),
            'signatories': self.signatories(),
        }

    def _build_payment_collection(self):
        """Context for a payroll payment collection application.

        No affordability / prior-borrowing sections — the payroll breakdown
        block carries the figures instead. ``salary`` / ``salary_rows`` /
        ``history`` are still present but empty so the renderer's generic block
        handlers stay safe if a template happens to include one.
        """
        return {
            'module': self.module,
            'record': self.record,
            'employee': self.employee,
            'company': self.company,
            'placeholders': placeholder_lib.build_context(
                self.record, self.module, employee=self.employee,
                company=self.company, salary={}),
            'request_details': self.request_details(),
            'advance_deductions': None,
            'payroll_breakdown': self.payroll_breakdown(),
            'salary': {},
            'salary_rows': {},
            'history': [],
            'signatories': self.signatories(),
        }

    # ── request details ─────────────────────────────────────────────────────
    def request_details(self, salary=None):
        """``{field_key: (label, display_value)}`` for the whole allowed set.

        The whole set is resolved regardless of which fields the template
        selected — the block picks from this, and the preview can show an author
        what a field they have not enabled would look like.
        """
        record = self.record
        if self.is_payment_collection:
            payroll_run = record.payroll_run
            pay_period = getattr(payroll_run, 'pay_period', None)
            values = {
                'payroll_run': getattr(payroll_run, 'run_name', '') or '—',
                'pay_period': getattr(pay_period, 'period_name', '') or '—',
                'amount': fmt_number(record.amount),
                'bank_account': self.bank_account() or 'N/A',
                'reason': record.reason or '—',
                'remarks': record.remarks or '—',
                'status': record.get_status_display(),
            }
            labels = dict(block_schema.REQUEST_DETAIL_FIELDS[self.module])
            return {key: (labels.get(key, key.replace('_', ' ').title()), value)
                    for key, value in values.items()}
        if self.is_loan:
            values = {
                'loan_type': record.loan_type.loan_name,
                'purpose': record.get_purpose_display() if record.purpose else '—',
                'loan_amount': fmt_number(record.loan_amount),
                'interest_rate': f'{record.interest_rate}%',
                'total_installments': str(record.total_installments),
                'installment_amount': fmt_number(record.installment_amount),
                'loan_date': fmt_date(record.loan_date),
                'repayment_start_date': (
                    (record.repayment_start_date or record.loan_date).strftime('%B %Y')),
                'status': record.get_status_display(),
                'monthly_gross': (fmt_number(salary['monthly_gross'])
                                  if salary and salary['monthly_gross'] is not None
                                  else 'Not assigned'),
                'bank_account': self.bank_account_with_bank() or 'N/A',
            }
        else:
            period = getattr(record, 'recovery_start_period', None)
            values = {
                'purpose': record.get_purpose_display() if record.purpose else '—',
                'advance_amount': fmt_number(record.advance_amount),
                'recovery_installments': str(record.recovery_installments),
                'installment_amount': fmt_number(record.installment_amount),
                'advance_date': fmt_date(record.advance_date),
                'recovery_start_period': period.period_name if period else '—',
                'status': record.get_status_display(),
                'monthly_gross': (fmt_number(salary['monthly_gross'])
                                  if salary and salary['monthly_gross'] is not None
                                  else 'Not assigned'),
                'bank_account': self.bank_account_with_bank() or 'N/A',
            }
        labels = dict(block_schema.REQUEST_DETAIL_FIELDS[self.module])
        return {key: (labels.get(key, key.replace('_', ' ').title()), value)
                for key, value in values.items()}

    def advance_deductions(self):
        """What the recovery period's salary already loses, as request_details rows.

        The same evaluation the advance form's headroom card runs, so the letter
        lists the deductions behind the figure the applicant was shown. Ends with
        a bold ``Total Deduction`` row, which stands alone (at 0.00) when there is
        nothing to deduct. ``None`` when the figures cannot be worked out — a
        printed 0.00 would claim a salary is untouched when it is merely unknown.
        """
        from ..utils_salary_advance.utils_advance_headroom import AdvanceHeadroom

        record = self.record
        period = getattr(record, 'recovery_start_period', None)
        if period is None:
            return None
        try:
            evaluation = AdvanceHeadroom(self.employee, period, exclude_pk=record.pk).evaluate()
        except Exception:
            logger.exception('Could not project deductions for salary advance %s', record.pk)
            return None

        rows = []
        for item in (evaluation.get('projection') or {}).get('deductions') or []:
            # Once disbursed, payroll recovers this advance itself; it is the
            # request, not a deduction standing against it.
            if item.get('advance_id') == record.pk:
                continue
            amount = to_decimal(item['amount'])
            # The engine always emits a tax line, 0.00 when none is due; a row
            # that takes nothing is not a deduction.
            if amount > ZERO:
                rows.append({'label': item['label'], 'amount': amount})
        # Advances the payroll engine cannot see yet still come off this salary.
        pending = to_decimal((evaluation.get('headroom') or {}).get('pending_same_period_advances'))
        if pending > ZERO:
            rows.append({'label': f'Other Advances Recovering from {period.period_name}',
                         'amount': pending})

        total = sum((row['amount'] for row in rows), ZERO)
        return ([{**row, 'value': fmt_number(row['amount'])} for row in rows]
                + [{'label': 'Total Deduction', 'value': fmt_number(total),
                    'amount': total, 'is_total': True}])

    # ── payroll breakdown (payment collection only) ─────────────────────────
    def payroll_breakdown(self):
        """The employee's payroll figures for the run, as ``{group: rows}``.

        Uses the same helper the detail API serialises, so the printed letter
        and the on-screen request can never disagree about a number.
        """
        from ...serializers import payroll_collection_breakdown

        data = payroll_collection_breakdown(self.record)
        if not data:
            return None

        totals = data['totals']
        sections = {section['key']: section for section in data['sections']}

        def _row(label, amount, is_total=False):
            return {'label': label, 'value': fmt_number(amount),
                    'amount': amount, 'is_total': is_total}

        def _rows(items):
            return [_row(item['label'], item['amount']) for item in items]

        def _total_row(section):
            return _row(section['total_label'], section['total'], is_total=True)

        def _prune(rows):
            """Drop a group that has nothing to say.

            A group with no line items and a zero total still costs a heading, a
            bordered box and the spacing around it — most of an inch of page for
            a single ``0.00``. Suppressing it is what keeps a plain application
            on one sheet.
            """
            if any(not row['is_total'] for row in rows):
                return rows
            return [] if all(row['amount'] == ZERO for row in rows) else rows

        def _section_rows(key):
            section = sections[key]
            return _prune(_rows(section['items']) + [_total_row(section)])

        def _other_rows(exclude_tax):
            is_tax = (lambda item: item['family'] == 'tax_deductions')
            return [item for item in sections['other_deductions']['items']
                    if is_tax(item) != exclude_tax]

        def _subtotalled(items, label):
            total = sum((item['amount'] for item in items), Decimal('0.00'))
            return _rows(items) + [_row(label, total, is_total=True)]

        # The letter prints the same ladder the API serialises, in the same
        # order, so a reader can follow the arithmetic from gross salary down to
        # the net wage.
        return {
            'summary': [
                _row('Gross Salary', totals['gross_salary'], is_total=True),
                # Earned pay: Gross Pay is built from the earned salary, and the unpaid
                # days are stated, not subtracted - see payroll_collection_breakdown.
                *([_row('Earned Salary', totals['earned_salary'], is_total=True),
                   _row('Unpaid Days (not paid, for information)',
                        totals['total_unpaid_attendance'], is_total=True)]
                  if totals.get('salary_basis') == 'EARNED' else []),
                _row('Total Allowance', totals['total_allowance'], is_total=True),
                _row('Gross Pay', totals['gross_pay'], is_total=True),
                _row('Total Attendance Deduction',
                     totals['total_attendance_deduction'], is_total=True),
                _row('Total Income', totals['total_income'], is_total=True),
                _row('Total Deduction', totals['total_deduction'], is_total=True),
                _row('Net Wage', totals['net_wage'], is_total=True),
            ],
            # Overtime and bonus are part of `total_allowance`, so they belong in
            # this group for it to add up; the group is named on each row.
            'allowances': _prune([
                _row((item['label'] if item['group'] == 'Allowance'
                      else f"{item['label']} ({item['group']})"), item['amount'])
                for item in sections['benefits']['items']
            ] + [_total_row(sections['benefits'])]),
            # Tax keeps its own group in the letter, so it is split out here
            # rather than listed twice — and each group carries the subtotal of
            # the rows actually printed under it.
            # Not labelled plain "Total Deduction": that name is already the
            # summary's figure for the whole of section 6, tax included, and two
            # different numbers under one label in one letter is how a reader
            # concludes the document does not add up.
            'deductions': (_section_rows('attendance_deduction')
                           + _prune(_subtotalled(_other_rows(exclude_tax=True),
                                                 'Total Other Deduction (excl. Tax)'))),
            'taxes': _prune(_subtotalled(_other_rows(exclude_tax=False), 'Total Tax')),
            'outstanding': _section_rows('outstanding_this_month'),
        }

    def bank_account(self):
        """The applicant's salary account number, or None if none is on file."""
        try:
            return self.employee.employeebankinformation.account_number or None
        except Exception:
            return None

    def bank_account_with_bank(self):
        """``'0016-0316015051 - TBL'``: the account and the bank it is held at."""
        from ..bank_advice_templates.generation import bank_short_code

        account = self.bank_account()
        if not account:
            return None
        try:
            bank = bank_short_code(self.employee.employeebankinformation.bank_name)
        except Exception:
            bank = ''
        return f'{account} - {bank}' if bank else account

    # ── salary context ──────────────────────────────────────────────────────
    def salary_context(self):
        """Monthly salary and what this request does to take-home pay.

        ``existing_deduction`` deliberately excludes this record: an approver is
        asking "what does approving this cost them", so the existing burden and
        the new installment have to be separable.
        """
        gross = monthly_gross_map({self.employee.pk}).get(self.employee.pk)
        this_installment = to_decimal(self.record.installment_amount)

        existing = ZERO
        loan_qs = (EmployeeLoan.objects
                   .filter(employee=self.employee, status__in=LOAN_OPEN_STATUSES,
                           remaining_balance__gt=0))
        advance_qs = (SalaryAdvance.objects
                      .filter(employee=self.employee, status__in=ADVANCE_OPEN_STATUSES,
                              remaining_balance__gt=0))
        if self.is_loan:
            loan_qs = loan_qs.exclude(pk=self.record.pk)
        else:
            advance_qs = advance_qs.exclude(pk=self.record.pk)
        for queryset in (loan_qs, advance_qs):
            for other in queryset:
                existing += to_decimal(other.installment_amount)

        total = existing + this_installment
        net = (to_decimal(gross) - total) if gross else None
        pct = (float(total / to_decimal(gross) * 100)
               if gross and to_decimal(gross) > ZERO else None)

        return {
            'monthly_gross': to_decimal(gross) if gross else None,
            'bank_account': self.bank_account(),
            'existing_deduction': existing,
            'this_installment': this_installment,
            'total_deduction': total,
            'net_after_deduction': net,
            'installment_pct': pct,
        }

    def salary_rows(self, salary):
        """``{field_key: (label, display_value)}`` for the salary_context block."""
        labels = dict(block_schema.SALARY_CONTEXT_FIELDS)
        unknown = 'Not assigned'
        return {
            'monthly_gross': (labels['monthly_gross'],
                              fmt_number(salary['monthly_gross'])
                              if salary['monthly_gross'] is not None else unknown),
            'bank_account': (labels['bank_account'], salary['bank_account'] or 'N/A'),
            'existing_deduction': (labels['existing_deduction'],
                                   fmt_number(salary['existing_deduction'])),
            'this_installment': (labels['this_installment'],
                                 fmt_number(salary['this_installment'])),
            'total_deduction': (labels['total_deduction'],
                                fmt_number(salary['total_deduction'])),
            'net_after_deduction': (labels['net_after_deduction'],
                                    fmt_number(salary['net_after_deduction'])
                                    if salary['net_after_deduction'] is not None
                                    else unknown),
            'installment_pct': (labels['installment_pct'],
                                fmt_percent(salary['installment_pct'])
                                if salary['installment_pct'] is not None else unknown),
        }

    # ── prior borrowing ─────────────────────────────────────────────────────
    def history(self, limit=10, include_closed=True):
        """
        The applicant's earlier agreements with a repayment-conduct verdict.

        This is what lets an approver judge the application in front of them
        against how the same person repaid last time, on the same sheet of
        paper. Conduct comes from the same arrears maths the Arrears report
        uses, so the document and the report can never disagree.
        """
        if self.is_loan:
            queryset = (EmployeeLoan.objects
                        .filter(employee=self.employee)
                        .exclude(pk=self.record.pk)
                        .select_related('loan_type').order_by('-loan_date'))
            if not include_closed:
                queryset = queryset.filter(status__in=LOAN_OPEN_STATUSES)
            records = list(queryset[:limit])
            periods = periods_for_company(self.company) if self.company else []
            skips = skipped_employee_ids_by_period(self.company) if self.company else {}
            as_of = default_as_of(self.company)
            rows = []
            for loan in records:
                position = loan_arrears(loan, periods, as_of, skips)
                rows.append({
                    'type': loan.loan_type.loan_name,
                    'date': fmt_date(loan.loan_date),
                    'amount': fmt_number(loan.loan_amount),
                    'installments': f'{loan.total_installments}',
                    'paid': fmt_number(loan.total_paid),
                    'outstanding': fmt_number(loan.remaining_balance),
                    'status': loan.get_status_display(),
                    'conduct': loan_conduct(loan, position),
                })
            return rows

        queryset = (SalaryAdvance.objects
                    .filter(employee=self.employee)
                    .exclude(pk=self.record.pk)
                    .order_by('-advance_date'))
        if not include_closed:
            queryset = queryset.filter(status__in=ADVANCE_OPEN_STATUSES)
        rows = []
        for advance in queryset[:limit]:
            recovered = to_decimal(advance.total_recovered)
            principal = to_decimal(advance.advance_amount)
            rows.append({
                'type': 'Salary Advance',
                'date': fmt_date(advance.advance_date),
                'amount': fmt_number(principal),
                'installments': f'{advance.recovery_installments}',
                'paid': fmt_number(recovered),
                'outstanding': fmt_number(advance.remaining_balance),
                'status': advance.get_status_display(),
                'conduct': ('Cleared' if advance.status == 'RECOVERED'
                            else 'Running' if advance.status in ADVANCE_OPEN_STATUSES
                            else advance.get_status_display()),
            })
        return rows

    # ── approval chain ──────────────────────────────────────────────────────
    def signatories(self):
        """
        One box per approval layer, **including Pending and Rejected**.

        Loans and salary advances are the exception: until the record itself is
        approved they print no approvals at all, and once it is, only the
        layers that were actually approved — see ``APPROVED_RECORD_STATUSES``.

        ``all_false=True`` is what asks the bridge for every layer rather than
        only the completed ones. That matters on a printed document: an
        application whose chain is half-finished must not read as approved just
        because the unfinished layers were omitted.

        A bridge failure degrades to no boxes rather than failing the download —
        the applicant still needs their document, and a missing signature strip
        is obvious on sight in a way a 500 is not.
        """
        approved = APPROVED_RECORD_STATUSES.get(self.module)
        if approved is not None and self.record.status not in approved:
            return []
        try:
            response = ERPSignatoryClient().get_signatory_details(
                task_type=SIGNATORY_TASK_TYPE[self.module],
                hrm_object_id=self.record.pk,
                all_false=True,
            )
        except Exception:
            return []
        boxes = self._flatten_signatories(response)
        if self.module in APPROVED_RECORD_STATUSES:
            # Loans and advances print only the people who actually approved.
            boxes = [box for box in boxes if box['status'] == 'Approved']
        return boxes

    @staticmethod
    def _flatten_signatories(response):
        """The bridge returns layers keyed by sequence; the document wants a list."""
        if not response:
            return []
        data = response.json() if hasattr(response, 'json') else response
        if isinstance(data, dict):
            data = data.get('data', data)
        if isinstance(data, dict):
            # {sequence: [approver, ...]} — lowest layer first on the page.
            entries = []
            for sequence in sorted(data.keys(), key=_sequence_sort_key):
                entry = data[sequence]
                entries.extend(ApplicationContextBuilder._collapse_layer(
                    entry if isinstance(entry, list) else [entry]))
        elif isinstance(data, list):
            entries = data
        else:
            return []
        return [ApplicationContextBuilder._signatory_box(entry)
                for entry in entries if isinstance(entry, dict)]

    @staticmethod
    def _collapse_layer(entries):
        """One layer's entries -> the ones that belong on the page.

        The bridge returns one entry per *assigned* approver, and once any member
        of a multi-person layer acts, every entry in that layer carries the same
        ``action_by_information`` — so printing them all repeated the actor once
        per member. An acted-on layer keeps one box per distinct actor; a layer
        nobody has touched yet keeps every assigned approver, since any of them
        may still sign.
        """
        entries = [e for e in entries if isinstance(e, dict)]
        acted, seen = [], set()
        for entry in entries:
            actor = entry.get('action_by_information') or {}
            if not actor.get('full_name'):
                continue
            key = actor.get('id') or actor.get('full_name')
            if key in seen:
                continue
            seen.add(key)
            acted.append(entry)
        return acted or entries

    @staticmethod
    def _signatory_box(entry):
        """One bridge entry -> the flat keys ``_build_signatory_box`` reads.

        The bridge nests the person under ``sequence_approver_informtion`` (ERP's
        spelling, not a typo to fix here — it is the wire format), so handing the
        entry through unflattened printed a box with a status and a date over an
        empty signature rule. The payroll export already digs the same nest out —
        see the signatories block in ``utils_payroll.utils_payroll``.

        A layer that has been acted on names *who acted*, which is not always the
        approver it was assigned to — an override, or one member of a multi-person
        layer. The assigned approver is the fallback, so a Pending layer still
        prints the name it is waiting on.
        """
        assigned = entry.get('sequence_approver_informtion') or {}
        acted = entry.get('action_by_information') or {}
        person = acted if acted.get('full_name') else assigned

        return {
            'status': entry.get('status') or assigned.get('layer_status') or 'Pending',
            'action_at': entry.get('action_at') or '',
            'full_name': person.get('full_name') or '',
            'employee_id': person.get('id') or '',
            'designation_title': person.get('designation_title') or '',
            'department_name': person.get('department_name') or '',
            # Comments are recorded against the approval itself, so they stay on
            # the assigned side regardless of who ended up acting.
            'comments': assigned.get('comments') or entry.get('comments') or '',
        }


def resolve_template(company, module, template_id=None, enforce_default=None):
    """
    Which template to render with.

    An explicit ``template_id`` wins unless the company has switched
    ``enforce_default_template`` on — that flag is precisely the company saying
    "everyone uses our layout", so honouring an override would defeat it.
    Falling back: the company default, then any active template, then None
    (which the renderer treats as "use the built-in default blocks").
    """
    queryset = ApplicationTemplate.objects.filter(
        company=company, module=module, is_active=True)

    if enforce_default is None:
        enforce_default = _enforce_default_for(company, module)

    if template_id and not enforce_default:
        chosen = queryset.filter(pk=template_id).first()
        if chosen:
            return chosen

    return (queryset.filter(is_default=True).first()
            or queryset.order_by('name').first())


def _enforce_default_for(company, module):
    from ...models import (
        LoanSettings, PayrollPaymentCollectionSettings, SalaryAdvanceSettings,
    )
    model = {
        MODULE_LOAN: LoanSettings,
        MODULE_ADVANCE: SalaryAdvanceSettings,
        MODULE_PAYMENT_COLLECTION: PayrollPaymentCollectionSettings,
    }[module]
    settings = model.objects.filter(company=company).first()
    # No settings row yet means the company has not opted out, and the safe
    # reading of "no decision recorded" for a document layout is the default one.
    return True if settings is None else settings.enforce_default_template
