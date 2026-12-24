"""
Turn a template's blocks plus one application into a document — as JSON for the
editor's live preview, or as a PDF.

Both go through :meth:`ApplicationRenderer.resolve`, so the preview an author
sees while editing is built from exactly the bytes the PDF is built from. The
only difference downstream is whether the resolved blocks are handed to
ReportLab or serialised.
"""

import re

from reportlab.lib import colors
from reportlab.lib.enums import TA_CENTER, TA_LEFT, TA_RIGHT
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import inch
from reportlab.platypus import Paragraph, Spacer, Table, TableStyle

from report_engine.branding import company_logo_file
from report_engine.document_pdf_utils import BOX_COLOR, GRID_COLOR, DocumentPDFExportUtil
from report_engine.formatting import build_report_filename
from report_engine.pdf_base import SECTION_BAND_COLOR
from report_engine.text_safety import UNICODE_FONT

from . import blocks as block_schema
from . import placeholders as placeholder_lib

HISTORY_COLUMNS = ['S/L', 'Type', 'Date', 'Amount', 'Installments', 'Paid',
                   'Outstanding', 'Status', 'Conduct']
#: Sized off the widest figure each column must hold at DENSE_FONT_SIZE — see
#: DocumentPDFExportUtil for why an even split breaks money columns.
HISTORY_WEIGHTS = [24, 82, 62, 66, 56, 66, 70, 60, 56]

HISTORY_COLUMNS_NO_STATUS = ['S/L', 'Type', 'Date', 'Amount', 'Installments',
                             'Paid', 'Outstanding']
HISTORY_WEIGHTS_NO_STATUS = [26, 104, 72, 78, 66, 78, 82]

#: Approval boxes per line before the strip wraps.
SIGNATORIES_PER_ROW = 5


class ApplicationRenderer:
    """Resolves blocks against one application's context."""

    def __init__(self, template, context, module):
        self.template = template
        self.context = context
        self.module = module
        self.warnings = set()

    @property
    def blocks(self):
        """The template's blocks, or the built-in starting set for no template."""
        raw = (self.template.blocks if self.template and self.template.blocks
               else block_schema.default_blocks(self.module))
        return [block_schema.normalise_block(block) for block in raw
                if block.get('type') in block_schema.BLOCK_SCHEMA]

    def _text(self, value):
        rendered, unknown = placeholder_lib.resolve(value, self.context['placeholders'])
        self.warnings |= unknown
        return rendered

    # ── resolution ──────────────────────────────────────────────────────────
    def resolve(self):
        """``[{type, ...resolved payload}]`` — the single source both outputs use."""
        resolved = []
        for block in self.blocks:
            handler = getattr(self, f"_resolve_{block['type']}", None)
            resolved.append(handler(block) if handler else dict(block))
        return resolved

    def _resolve_letterhead(self, block):
        company = self.context['company']
        return {
            **block,
            'company_name': getattr(company, 'name', '') or '',
            'company_address': (company.get_company_address()
                                if company and hasattr(company, 'get_company_address')
                                else ''),
            'logo_available': company_logo_file(company) is not None and block['show_logo'],
        }

    def _resolve_ref_date(self, block):
        return {**block,
                'reference': self._text(block['ref_format']),
                'date': self.context['placeholders']['today']}

    def _resolve_recipient(self, block):
        rendered = self._text(block['text'])
        lines = rendered.splitlines()
        if lines and lines[0].strip() in ('The Management', 'The Management Director'):
            lines[0] = 'The Managing Director'
            rendered = '\n'.join(lines)
        return {**block, 'rendered': rendered}

    _resolve_salutation = _resolve_recipient
    _resolve_declaration = _resolve_recipient
    _resolve_note = _resolve_recipient

    def _resolve_subject(self, block):
        rendered = self._text(block['text'])
        if (self.module == 'SALARY_ADVANCE'
                and rendered.strip() == 'Application for Salary Advance'):
            placeholders = self.context['placeholders']
            month = placeholders.get('advance_month') or ''
            year = placeholders.get('advance_year') or ''
            rendered = f'Application for Salary Advance for {month} - {year}'
        elif (self.module == 'PAYROLL_PAYMENT_COLLECTION'
                and rendered.strip() == 'Application for Payroll Payment Collection'):
            placeholders = self.context['placeholders']
            period = ' '.join(str(part) for part in (
                placeholders.get('pay_period_month'),
                placeholders.get('pay_period_year')) if part)
            if period:
                rendered = f'{rendered.strip()} - {period}'
        return {**block, 'rendered': rendered}

    #: The inline bank line older payroll-collection templates carry. The
    #: account now prints as its own Bank Details table, so saved templates
    #: drop the line rather than show the account twice.
    _INLINE_BANK_LINE = re.compile(
        r'[ \t]*Bank A/C & Bank:[ \t]*\{\{\s*bank_details\s*\}\}[ \t]*')

    def _resolve_body(self, block):
        text = block['text']
        if self.module == 'PAYROLL_PAYMENT_COLLECTION':
            text = self._INLINE_BANK_LINE.sub('', text or '')
        rendered = self._text(text)
        if self.module != 'LOAN':
            return {**block, 'rendered': rendered}

        placeholders = self.context['placeholders']
        amount = str(placeholders.get('amount') or '')
        month = str(placeholders.get('recovery_month') or '')
        year = str(placeholders.get('recovery_year') or '')
        if amount and month and year:
            phrase = re.compile(
                rf'loan of (?:\*\*)?{re.escape(amount)}(?:\*\*)? for the month of '
                rf'(?:\*\*)?{re.escape(month)} {re.escape(year)}(?:\*\*)?',
                flags=re.IGNORECASE)

            def highlight_loan_phrase(match):
                if (rendered[match.start() - 2:match.start()] == '=='
                        and rendered[match.end():match.end() + 2] == '=='):
                    return match.group(0)
                return f'=={match.group(0)}=='

            rendered = phrase.sub(highlight_loan_phrase, rendered, count=1)

        reason = str(placeholders.get('reason') or '')
        reason_label = re.search(r'\*{0,2}Reason:\*{0,2}', rendered, flags=re.IGNORECASE)
        if reason and reason_label:
            start = rendered.find(reason, reason_label.end())
            if start >= 0:
                end = start + len(reason)
                if rendered[start - 2:start] != '==' and rendered[end:end + 2] != '==':
                    rendered = f'{rendered[:start]}=={reason}=={rendered[end:]}'
        return {**block, 'rendered': rendered}

    def _resolve_request_details(self, block):
        available = self.context['request_details']
        emphasised = block_schema.EMPHASISED_REQUEST_DETAIL_FIELDS.get(self.module, set())
        if self.module == 'LOAN':
            chosen = block_schema.LOAN_REQUEST_DETAIL_LAYOUT
            rows = []
            for key in chosen:
                if key is None:
                    rows.append({'key': None, 'label': '', 'value': '',
                                 'is_total': False})
                elif key in available:
                    rows.append({'key': key, 'label': available[key][0],
                                 'value': available[key][1],
                                 'is_total': key in emphasised})
            return {**block, 'rows': rows}

        chosen = block['fields'] or list(available.keys())
        resolved = {**block,
                    'rows': [{'key': key, 'label': available[key][0],
                              'value': available[key][1],
                              'is_total': key in emphasised}
                             for key in chosen if key in available]}
        if self.module == 'SALARY_ADVANCE':
            period = available.get('recovery_start_period', (None, ''))[1]
            resolved['deduction_title'] = (
                f'Deductions from {period} Salary' if period and period != '—'
                else 'Deductions from Salary')
            resolved['deduction_rows'] = self.context.get('advance_deductions') or []
        return resolved

    def _resolve_salary_context(self, block):
        available = self.context['salary_rows']
        chosen = block['fields'] or list(available.keys())
        return {**block,
                'rows': [{'key': key, 'label': available[key][0],
                          'value': available[key][1]}
                         for key in chosen if key in available]}

    def _resolve_payroll_breakdown(self, block):
        rows = self.context.get('payroll_breakdown') or []
        return {**block, 'title': 'Salary Breakdown', 'rows': rows,
                'bank_title': 'Bank Details',
                'bank_rows': self.context.get('bank_details') or []}

    def _resolve_history(self, block):
        rows = self.context['history'][:max(block['limit'], 0) or None]
        if not block['include_closed']:
            rows = [row for row in rows if row['conduct'] == 'Running']
        return {**block, 'rows': rows,
                'title': ('Previous Loans & Repayment Conduct'
                          if self.module == 'LOAN'
                          else 'Previous Advances & Recovery Conduct')}

    _resolve_loan_history = _resolve_history
    _resolve_advance_history = _resolve_history

    def _resolve_signatories(self, block):
        boxes = self.context['signatories']
        if not block['show_pending']:
            boxes = [box for box in boxes
                     if (box.get('status') or 'Pending') != 'Pending']
        if not block['show_comments']:
            boxes = [{**box, 'comments': ''} for box in boxes]
        return {**block, 'boxes': boxes}

    def _resolve_applicant_signature(self, block):
        employee = self.context.get('employee')
        resolved = {**block,
                    'name': self.context['placeholders']['employee_name'],
                    'employee_id': self.context['placeholders']['employee_id']}
        if self.module == 'SALARY_ADVANCE':
            # The advance letter names only the project the applicant works at.
            resolved['working_location'] = (
                getattr(getattr(employee, 'employee_working_location', None),
                        'name', '') or '—')
        elif self.module == 'LOAN':
            resolved.update({
                'designation': (getattr(getattr(employee, 'employee_designation', None),
                                        'title', '') or '—'),
                'department': (getattr(getattr(employee, 'employee_department', None),
                                       'name', '') or '—'),
                'working_location': (
                    getattr(getattr(employee, 'employee_working_location', None),
                            'name', '') or '—'),
            })
        return resolved

    # ── JSON preview ────────────────────────────────────────────────────────
    def preview(self):
        resolved = self.resolve()
        return {
            'module': self.module,
            'template': ({'id': self.template.pk, 'name': self.template.name,
                          'is_default': self.template.is_default}
                         if self.template else None),
            'style': self.style(),
            'blocks': resolved,
            # Sorted so the editor's warning list is stable between keystrokes
            # and does not reorder itself while somebody is reading it.
            'unknown_placeholders': sorted(self.warnings),
        }

    def style(self):
        template = self.template
        return {
            'accent_color': getattr(template, 'accent_color', '#4f46e5'),
            'body_font_size': float(getattr(template, 'body_font_size', 10) or 10),
            'show_company_logo': getattr(template, 'show_company_logo', True),
            'show_letterhead': getattr(template, 'show_letterhead', True),
        }


class ApplicationPDFRenderer(DocumentPDFExportUtil):
    """Walks the resolved blocks and emits flowables. A4 portrait."""

    DOCUMENT_LABEL = 'Application'
    INFO_LABEL_OVERRIDES = {
        'nid_no': 'NID No', 'loan_id': 'Loan ID', 'advance_id': 'Advance ID',
    }

    def __init__(self, request, renderer, **kwargs):
        self.renderer = renderer
        context = renderer.context
        company = context['company']
        # Loan and advance application documents get a modest size increase
        # across their dense tables and signature details. Other documents keep
        # the shared renderer's established sizing.
        self.DENSE_FONT_SIZE = 8 if renderer.module in ('LOAN', 'SALARY_ADVANCE') else 7
        module_name = block_schema.MODULE_LABELS.get(renderer.module, 'Application')
        self.DOCUMENT_LABEL = f'{module_name} Application'
        super().__init__(
            request=request, company=company,
            title=getattr(company, 'name', '') or 'NEXORA',
            sub_header=None,   # the blocks carry their own heading
            **kwargs)
        self._setup_application_styles(renderer.style())

    def _setup_application_styles(self, style):
        size = style['body_font_size'] + (
            1 if self.renderer.module in ('LOAN', 'SALARY_ADVANCE') else 0)
        accent = self._accent(style['accent_color'])
        self.letter_body = ParagraphStyle(
            'LetterBody', parent=self.styles['Normal'], fontName=UNICODE_FONT,
            fontSize=size, leading=size * 1.45, alignment=TA_LEFT,
            wordWrap='CJK', spaceAfter=size * 0.35)
        self.applicant_signature_style = ParagraphStyle(
            'ApplicantSignature', parent=self.letter_body,
            alignment=TA_CENTER, spaceAfter=0)
        self.letter_subject = ParagraphStyle(
            'LetterSubject', parent=self.letter_body, fontName='Helvetica-Bold',
            fontSize=size + 1, alignment=TA_CENTER, spaceAfter=size * 0.6)
        self.letter_ref = ParagraphStyle(
            'LetterRef', parent=self.styles['Normal'], fontSize=size - 1,
            alignment=TA_LEFT, leading=size * 1.3)
        self.letter_date = ParagraphStyle(
            'LetterDate', parent=self.letter_ref, alignment=TA_RIGHT)
        self.company_name_style = ParagraphStyle(
            'LetterCompany', parent=self.styles['Normal'], fontName='Helvetica-Bold',
            fontSize=size + 4, alignment=TA_CENTER, leading=(size + 4) * 1.3,
            textColor=accent)
        self.company_address_style = ParagraphStyle(
            'LetterAddress', parent=self.styles['Normal'], fontName=UNICODE_FONT,
            fontSize=size - 1.5, alignment=TA_CENTER, leading=size * 1.25,
            wordWrap='CJK')
        self.breakdown_group = ParagraphStyle(
            'BreakdownGroup', parent=self.styles['Normal'], fontName='Helvetica-Bold',
            fontSize=self.DENSE_FONT_SIZE - 0.5,
            leading=self.DENSE_FONT_SIZE + 1, alignment=TA_LEFT)
        self.block_heading = ParagraphStyle(
            'BlockHeading', parent=self.styles['Normal'], fontName='Helvetica-Bold',
            fontSize=size - 0.5, alignment=TA_LEFT, leading=size * 1.3,
            textColor=accent, spaceAfter=3)
        # The Salary Breakdown is the letter's only table of figures, so it reads
        # at near body size rather than the dense size the wider tables need.
        breakdown_size = 9
        self.breakdown_cell_left = ParagraphStyle(
            'BreakdownLeft', parent=self.dense_cell_left,
            fontSize=breakdown_size, leading=breakdown_size + 3)
        self.breakdown_cell_right = ParagraphStyle(
            'BreakdownRight', parent=self.dense_cell_right,
            fontSize=breakdown_size, leading=breakdown_size + 3)
        self.breakdown_total_left = ParagraphStyle(
            'BreakdownTotalLeft', parent=self.breakdown_cell_left,
            fontName='Helvetica-Bold')
        self.breakdown_total_right = ParagraphStyle(
            'BreakdownTotalRight', parent=self.breakdown_cell_right,
            fontName='Helvetica-Bold')
        self.accent = accent

    @staticmethod
    def _accent(value):
        try:
            return colors.HexColor(value if str(value).startswith('#') else f'#{value}')
        except (ValueError, TypeError):
            return colors.HexColor('#4f46e5')

    def _build_section_header_table(self, text):
        """The shared section band, with an application's padding.

        A report prints a handful of these down a page it owns. An application
        stacks Request Details, Salary Breakdown and Approvals into what has to
        remain one sheet, so the band keeps its colour and weight but gives back
        the padding it does not need.
        """
        table = super()._build_section_header_table(text)
        table.setStyle(TableStyle([
            ('TOPPADDING', (0, 0), (-1, -1), 2),
            ('BOTTOMPADDING', (0, 0), (-1, -1), 2),
        ]))
        return table

    # ── per-block flowables ─────────────────────────────────────────────────
    def build_document_elements(self, _context=None):
        elements = []
        blocks = self._with_signatories(self.renderer.resolve())
        for block in blocks:
            handler = getattr(self, f"_draw_{block['type']}", None)
            if handler:
                elements.extend(handler(block))

        # Trailing whitespace still has to *fit*. Every block ends with a spacer
        # to separate it from the next one, and after the last block there is no
        # next one — but ReportLab will still open a second page to place that
        # spacer, giving a document whose page two holds nothing but the footer.
        while elements and isinstance(elements[-1], Spacer):
            elements.pop()
        return elements

    def _with_signatories(self, blocks):
        """Guarantee the approvals strip, whatever the template says.

        ``default_blocks`` includes a ``signatories`` block, but a company may
        author a template without one, and a printed application that carries no
        record of who approved it cannot be filed. Appended rather than inserted,
        so an author who *did* place the block keeps their placement.
        """
        if any(block['type'] == 'signatories' for block in blocks):
            return blocks
        appended = block_schema.normalise_block({'type': 'signatories'})
        return blocks + [self.renderer._resolve_signatories(appended)]

    def _draw_letterhead(self, block):
        elements = []
        logo = self._get_company_logo() if block['show_logo'] else ''
        name = Paragraph(self._escape(block['company_name']), self.company_name_style)
        # The product mark sits top right on every application, as it does on
        # the reports, whether or not the company logo is shown.
        width = self._get_available_width()
        header = Table([[logo, name, self._get_nexora_logo()]],
                       colWidths=[width * 0.18, width * 0.64, width * 0.18])
        header.setStyle(TableStyle([
            ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
            ('ALIGN', (0, 0), (0, 0), 'LEFT'),
            ('ALIGN', (1, 0), (1, 0), 'CENTER'),
            ('ALIGN', (2, 0), (2, 0), 'RIGHT'),
        ]))
        elements.append(header)
        if block['show_address'] and block['company_address']:
            elements.append(Paragraph(self._escape(block['company_address']),
                                      self.company_address_style))
        elements.append(Spacer(1, 0.05 * inch))
        # A rule under the letterhead is what makes the page read as company
        # stationery rather than as a form.
        rule = Table([['']], colWidths=[self._get_available_width()], rowHeights=[1])
        rule.setStyle(TableStyle([('BACKGROUND', (0, 0), (-1, -1), self.accent)]))
        elements += [rule, Spacer(1, 0.16 * inch)]
        return elements

    def _draw_ref_date(self, block):
        width = self._get_available_width()
        cells = [Paragraph(self._escape(f"Ref: {block['reference']}"), self.letter_ref),
                 Paragraph(self._escape(f"Date: {block['date']}") if block['show_date']
                           else '', self.letter_date)]
        table = Table([cells], colWidths=[width * 0.6, width * 0.4])
        table.setStyle(TableStyle([('VALIGN', (0, 0), (-1, -1), 'TOP'),
                                   ('LEFTPADDING', (0, 0), (-1, -1), 0),
                                   ('RIGHTPADDING', (0, 0), (-1, -1), 0)]))
        return [table, Spacer(1, 0.12 * inch)]

    def _draw_recipient(self, block):
        return self._build_paragraphs(block['rendered'], self.letter_body)

    def _draw_subject(self, block):
        return [Paragraph(self._escape(f"Subject: {block['rendered']}"),
                          self.letter_subject)]

    _draw_salutation = _draw_recipient
    _draw_body = _draw_recipient
    _draw_declaration = _draw_recipient

    def _draw_note(self, block):
        return self._build_paragraphs(block['rendered'], self.note_style)

    def _draw_spacer(self, block):
        return [Spacer(1, max(int(block['height']), 0))]

    def _draw_request_details(self, block):
        groups = [(None, block['rows'])]
        if block.get('deduction_rows'):
            groups.append((block['deduction_title'], block['deduction_rows']))
        return self._compact_pairs_element('Request Details', groups, value_align='left')

    def _draw_salary_context(self, block):
        if not block['rows']:
            return []
        data = {row['label']: row['value'] for row in block['rows']}
        return self._build_info_table_element(data, 'Salary & Affordability')

    def _compact_pairs_element(self, title, groups, value_align='right'):
        """One bordered table of ``label: value`` pairs, two pairs to a row.

        Used instead of :meth:`_build_info_table_element` for the two biggest
        blocks on an application. That helper is built for a report that owns its
        page — a heading, a bordered table and a fifth of an inch of air *per
        group*. The payroll breakdown has five groups, so drawn that way it spent
        most of a sheet on furniture and pushed the signatures onto page two.
        Here the groups become banded rows inside a single table.

        ``groups`` is ``[(group_label_or_None, rows)]``; a ``None`` label draws no
        band, which is how a single ungrouped block (the request details) reuses
        this. A row marked ``is_total`` is set in bold.
        """
        groups = [(label, rows) for label, rows in groups if rows]
        if not groups:
            return []

        width = self._get_available_width()
        # Money never needs much room, so the label columns take the slack; text
        # values get an even split instead.
        weights = ((0.32, 0.18) if value_align == 'right' else (0.25, 0.25))
        col_widths = [width * weights[0], width * weights[1]] * 2
        value_left = value_align == 'left'
        table_data, styles = [], []

        for label, rows in groups:
            if label:
                index = len(table_data)
                table_data.append(
                    [Paragraph(self._escape(label), self.breakdown_group), '', '', ''])
                styles += [
                    ('SPAN', (0, index), (3, index)),
                    ('BACKGROUND', (0, index), (3, index), SECTION_BAND_COLOR),
                    # A band is a label, not data: it does not need the breathing
                    # room the figures get.
                    ('TOPPADDING', (0, index), (3, index), 1),
                    ('BOTTOMPADDING', (0, index), (3, index), 1),
                ]
            # Two pairs per row halves the height of every group.
            for i in range(0, len(rows), 2):
                cells = []
                for row in rows[i:i + 2]:
                    is_total = row.get('is_total')
                    key_style = (self.dense_total_left if is_total
                                 else self.dense_cell_left)
                    if value_left:
                        value_style = (self.dense_total_left if is_total
                                       else self.dense_cell_left)
                    else:
                        value_style = (self.dense_total_right if is_total
                                       else self.dense_cell_right)
                    label = self._escape(row['label'])
                    cells += [Paragraph(label + (':' if label else ''), key_style),
                              Paragraph(self._escape(row['value']), value_style)]
                table_data.append(cells + [''] * (4 - len(cells)))

        table = Table(table_data, colWidths=col_widths)
        table.setStyle(TableStyle([
            ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
            ('GRID', (0, 0), (-1, -1), 0.25, GRID_COLOR),
            ('BOX', (0, 0), (-1, -1), 0.6, BOX_COLOR),
            ('TOPPADDING', (0, 0), (-1, -1), 1),
            ('BOTTOMPADDING', (0, 0), (-1, -1), 1),
            ('LEFTPADDING', (0, 0), (-1, -1), 4),
            ('RIGHTPADDING', (0, 0), (-1, -1), 4),
        ] + styles))

        return [self._build_section_header_table(title),
                Spacer(1, 0.04 * inch), table, Spacer(1, 0.08 * inch)]

    def _draw_payroll_breakdown(self, block):
        """Salary Breakdown: one ``label | amount`` pair per row, totals in bold,
        followed by the Bank Details table."""
        rows = block.get('rows') or []
        if not rows:
            return self._bank_details_elements(block)
        width = self._get_available_width()
        table_data = []
        for row in rows:
            is_total = row.get('is_total')
            table_data.append([
                Paragraph(self._escape(row['label']),
                          self.breakdown_total_left if is_total
                          else self.breakdown_cell_left),
                Paragraph(self._escape(row['value']),
                          self.breakdown_total_right if is_total
                          else self.breakdown_cell_right),
            ])
        table = Table(table_data, colWidths=[width * 0.65, width * 0.35])
        table.setStyle(TableStyle([
            ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
            ('GRID', (0, 0), (-1, -1), 0.25, GRID_COLOR),
            ('BOX', (0, 0), (-1, -1), 0.6, BOX_COLOR),
            ('TOPPADDING', (0, 0), (-1, -1), 1),
            ('BOTTOMPADDING', (0, 0), (-1, -1), 1),
            ('LEFTPADDING', (0, 0), (-1, -1), 4),
            ('RIGHTPADDING', (0, 0), (-1, -1), 4),
        ]))
        return [self._build_section_header_table(block['title']),
                Spacer(1, 0.04 * inch), table, Spacer(1, 0.06 * inch),
                *self._bank_details_elements(block)]

    def _bank_details_elements(self, block):
        """Bank Details: one ``label | value`` pair per row, in plain text."""
        rows = block.get('bank_rows') or []
        if not rows:
            return []
        width = self._get_available_width()
        table = Table(
            [[Paragraph(self._escape(row['label']), self.breakdown_cell_left),
              Paragraph(self._escape(row['value']), self.breakdown_cell_left)]
             for row in rows],
            colWidths=[width * 0.35, width * 0.65])
        table.setStyle(TableStyle([
            ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
            ('GRID', (0, 0), (-1, -1), 0.25, GRID_COLOR),
            ('BOX', (0, 0), (-1, -1), 0.6, BOX_COLOR),
            ('TOPPADDING', (0, 0), (-1, -1), 1),
            ('BOTTOMPADDING', (0, 0), (-1, -1), 1),
            ('LEFTPADDING', (0, 0), (-1, -1), 4),
            ('RIGHTPADDING', (0, 0), (-1, -1), 4),
        ]))
        return [self._build_section_header_table(block['bank_title']),
                Spacer(1, 0.04 * inch), table, Spacer(1, 0.08 * inch)]

    def _draw_history(self, block):
        rows = block['rows']
        if block['show_status']:
            columns, weights = HISTORY_COLUMNS, HISTORY_WEIGHTS
            body = [[str(i + 1), r['type'], r['date'], r['amount'], r['installments'],
                     r['paid'], r['outstanding'], r['status'], r['conduct']]
                    for i, r in enumerate(rows)]
        else:
            columns, weights = HISTORY_COLUMNS_NO_STATUS, HISTORY_WEIGHTS_NO_STATUS
            body = [[str(i + 1), r['type'], r['date'], r['amount'], r['installments'],
                     r['paid'], r['outstanding']]
                    for i, r in enumerate(rows)]
        return self._build_table_element(
            columns, body, block['title'], weights=weights,
            empty_text=('This is the applicant\'s first request — there is no prior '
                        'borrowing on record.'))

    _draw_loan_history = _draw_history
    _draw_advance_history = _draw_history

    def _draw_applicant_signature(self, block):
        width = self._get_available_width()
        label = Paragraph(self._escape(block['label']), self.applicant_signature_style)
        name = Paragraph(self._escape(f"{block['name']} ({block['employee_id']})"),
                         self.applicant_signature_style)
        applicant_details = [
            Paragraph(self._escape(f"{block[key]}"), self.applicant_signature_style)
            for key in ('designation', 'department', 'working_location')
            if key in block
        ]
        box = Table([[''], [name], *[[detail] for detail in applicant_details], [label]],
                    colWidths=[width * 0.34],
                    rowHeights=[0.32 * inch] + [None] * (len(applicant_details) + 2))
        box.setStyle(TableStyle([
            ('ALIGN', (0, 0), (-1, -1), 'CENTER'),
            ('VALIGN', (0, 0), (-1, -1), 'BOTTOM'),
            ('LINEBELOW', (0, 0), (-1, 0), 0.75, colors.black, 0, [2, 2]),
            ('TOPPADDING', (0, 0), (-1, -1), 1),
            ('BOTTOMPADDING', (0, 0), (-1, -1), 1),
        ]))
        wrapper = Table([[box, '']], colWidths=[width * 0.34, width * 0.66],
                        hAlign='LEFT')
        wrapper.setStyle(TableStyle([('VALIGN', (0, 0), (-1, -1), 'TOP')]))
        return [Spacer(1, 0.1 * inch), wrapper, Spacer(1, 0.06 * inch)]

    def _draw_signatories(self, block):
        """The approvals strip, ``SIGNATORIES_PER_ROW`` boxes to a line.

        Laid out here rather than through ``_build_signature_boxes``, which fits
        as many 1.6 inch boxes as the page allows and pads for a page it does not
        have to share; an application has a letter, a request table and a full
        breakdown above it, and those 0.1 inch gaps are the difference between
        one sheet and two. The boxes themselves are still the shared ones.
        """
        boxes = block['boxes']
        if not boxes:
            return []

        # A fixed number per row rather than "as many 1.6 inch boxes as fit",
        # so the strip wraps at the same place on every application.
        box_width = self._get_available_width() / SIGNATORIES_PER_ROW
        elements = [self._build_section_header_table('Approvals'),
                    Spacer(1, 0.05 * inch)]
        for i in range(0, len(boxes), SIGNATORIES_PER_ROW):
            chunk = boxes[i:i + SIGNATORIES_PER_ROW]
            row = Table([[self._build_signatory_box(box, box_width) for box in chunk]],
                        colWidths=[box_width] * len(chunk), hAlign='LEFT')
            row.setStyle(TableStyle([
                ('VALIGN', (0, 0), (-1, -1), 'TOP'),
                ('ALIGN', (0, 0), (-1, -1), 'CENTER'),
                ('LEFTPADDING', (0, 0), (-1, -1), 2),
                ('RIGHTPADDING', (0, 0), (-1, -1), 2),
            ]))
            elements += [row, Spacer(1, 0.05 * inch)]
        return elements

    # ── output ──────────────────────────────────────────────────────────────
    def render_response(self, file_name=None):
        record = self.renderer.context['record']
        company = self.renderer.context['company']
        name = file_name or build_report_filename(
            company, f'{self.DOCUMENT_LABEL}-{record.pk}')
        return self.render({'document_title': f'{self.DOCUMENT_LABEL} #{record.pk}'},
                           name)
