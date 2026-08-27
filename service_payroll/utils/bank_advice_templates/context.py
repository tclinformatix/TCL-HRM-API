"""
Everything a bank advice needs to render, gathered once.

The one real departure from ``application_templates.context``: that builder
resolves a *single record*, this one resolves a **collection**. An advice is a
covering letter wrapped around a schedule of employees, so the context carries
both a header dictionary and the row list, and the renderer's blocks draw from
whichever they need.

Both the on-screen preview and the PDF go through this builder, which is what
makes the preview trustworthy — the two cannot disagree about a figure because
there is only one place either can get it from.
"""

from report_engine.formatting import (
    FORMAT_SOUTH_ASIAN, ZERO, amount_in_words, fmt_date, fmt_money, to_decimal,
)

#: The Project column shows this when an employee has no location on record.
UNASSIGNED = 'Unassigned'


class BankAdviceContextBuilder:
    """Resolves one :class:`BankAdvice` into everything the blocks can render."""

    def __init__(self, advice, template=None):
        self.advice = advice
        self.template = template or advice.template
        self.company = advice.company
        self.number_format = getattr(self.template, 'number_format',
                                     FORMAT_SOUTH_ASIAN) or FORMAT_SOUTH_ASIAN

    # ── public ──────────────────────────────────────────────────────────────
    def build(self):
        rows = self.rows()
        total = sum((to_decimal(row['amount_value']) for row in rows), ZERO)
        return {
            'advice': self.advice,
            'company': self.company,
            'template': self.template,
            'number_format': self.number_format,
            'placeholders': self.placeholder_context(rows, total),
            'rows': rows,
            'groups': self.groups(rows),
            'total_amount': total,
            'total_display': fmt_money(total, self.number_format),
            'employee_count': len(rows),
        }

    # ── the schedule ────────────────────────────────────────────────────────
    def rows(self):
        """One dict per line, with every column key the schedule may show.

        Every column is resolved regardless of which ones the template selected:
        the block picks from this, and the editor's preview can then show an
        author what a column they have not enabled would look like.
        """
        resolved = []
        for index, line in enumerate(self.advice.lines.all(), start=1):
            amount = to_decimal(line.amount)
            resolved.append({
                'serial': str(line.serial or index),
                'employee_code': line.employee_code or '',
                'employee_name': line.employee_name or '',
                'designation': line.designation or '',
                'project_code': line.project_code or '',
                'account_number': line.account_number or '',
                'purpose': line.purpose or '',
                'remarks': line.remarks or '',
                'amount': fmt_money(amount, self.number_format),
                # Kept alongside the display string so subtotals are summed from
                # the number rather than parsed back out of the formatted text.
                'amount_value': amount,
            })
        return resolved

    @staticmethod
    def groups(rows):
        """The schedule broken up by location, in first-appearance order.

        Only used when the template asks for it. Insertion order rather than
        alphabetical, because the generator emits employees ordered by location
        and then by employee id — so the groups come out in the order the
        company's own site list is kept in.
        """
        buckets = {}
        for row in rows:
            key = row['project_code'] or UNASSIGNED
            buckets.setdefault(key, []).append(row)
        return [{'location': key, 'rows': group,
                 'subtotal': sum((row['amount_value'] for row in group), ZERO)}
                for key, group in buckets.items()]

    # ── the covering letter ─────────────────────────────────────────────────
    def placeholder_context(self, rows, total):
        """The value for every registered placeholder, pre-formatted.

        Formatting happens here rather than in the renderer so the on-screen
        preview and the PDF show byte-identical text.
        """
        advice = self.advice
        company = self.company
        period = getattr(advice.payroll_run, 'pay_period', None)

        locations = advice.location_names()
        shorts = [short for short in
                  (location.short_name for location in advice.locations.all()) if short]

        return {
            'company_name': getattr(company, 'name', '') or '',
            'company_short': getattr(company, 'short_name', '') or '',
            'company_address': (company.get_company_address()
                                if company and hasattr(company, 'get_company_address')
                                else ''),
            'company_account_no': advice.company_account_no or '',

            'bank_name': advice.bank_name or '',
            'bank_short': advice.bank_short or '',
            'branch_name': advice.branch_name or '',
            'city': advice.branch_city or '',
            'recipient_designation': advice.recipient_designation or '',

            # An advice usually covers one location, which is why these read as
            # singular. When it covers several they are listed — a letter that
            # named only the first would be wrong rather than merely terse.
            'location_full_name': ', '.join(locations) or 'all locations',
            'location_short_name': ', '.join(shorts) or '',

            'reference_no': advice.reference_no or '',
            'advice_date': fmt_date(advice.advice_date),
            'amount_figures': fmt_money(total, self.number_format),
            'amount_in_words': (advice.amount_in_words
                                or amount_in_words(total,
                                                   number_format=self.number_format)),
            'employee_count': len(rows),
            'purpose': advice.purpose or 'Salary',

            'month_name': (period.start_date.strftime('%B') if period else ''),
            'year': (period.start_date.year if period else ''),
            'period_start': fmt_date(getattr(period, 'start_date', None)),
            'period_end': fmt_date(getattr(period, 'end_date', None)),
            'run_name': getattr(advice.payroll_run, 'run_name', '') or '',

            'md_name': advice.signatory_name or '',
            'md_designation': advice.signatory_designation or '',

            'today': fmt_date(_today()),
        }


def _today():
    from django.utils.timezone import localtime, now
    return localtime(now()).date()


def resolve_template(company, template_id=None):
    """
    Which template to render an advice with.

    An explicit ``template_id`` wins, then the company's pinned
    ``PayrollDisbursementSettings.default_advice_template``, then the company
    default, then any active template, then ``None`` — which the renderer treats
    as "use the built-in blocks", so a company with no templates at all still
    gets the reference letter.
    """
    from ...models import BankAdviceTemplate, PayrollDisbursementSettings

    queryset = BankAdviceTemplate.objects.filter(company=company, is_active=True)

    if template_id:
        chosen = queryset.filter(pk=template_id).first()
        if chosen:
            return chosen

    settings = PayrollDisbursementSettings.for_company(company)
    pinned = settings.default_advice_template
    if pinned and pinned.is_active and pinned.company_id == getattr(company, 'pk', company):
        return pinned

    return (queryset.filter(is_default=True).first()
            or queryset.order_by('name').first())


__all__ = ['BankAdviceContextBuilder', 'resolve_template', 'UNASSIGNED']
