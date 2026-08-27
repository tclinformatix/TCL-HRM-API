"""
Turn a template's blocks plus one advice into a document — as JSON for the
editor's live preview, or as a PDF.

Both go through :meth:`BankAdviceRenderer.resolve`, so the preview an author
sees while editing is built from exactly the bytes the PDF is built from. The
only difference downstream is whether the resolved blocks are handed to
ReportLab or serialised.

ReportLab rather than HTML-to-PDF for the same reason as every other document in
both services: it is what the shared ``report_engine`` is built on, and ERP has
no HTML→PDF library at all.
"""

from reportlab.lib import colors
from reportlab.lib.enums import TA_LEFT, TA_RIGHT
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import inch
from reportlab.platypus import Paragraph, Spacer, Table, TableStyle

from report_engine.document_pdf_utils import DocumentPDFExportUtil
from report_engine.formatting import build_report_filename, fmt_money
from report_engine.text_safety import UNICODE_FONT

from . import blocks as block_schema
from . import placeholders as placeholder_lib


class BankAdviceRenderer:
    """Resolves blocks against one advice's context."""

    def __init__(self, template, context):
        self.template = template
        self.context = context
        self.warnings = set()

    @property
    def blocks(self):
        """The template's blocks, or the built-in reference letter for no template."""
        raw = (self.template.blocks if self.template and self.template.blocks
               else block_schema.default_blocks())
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

    def _resolve_ref_date(self, block):
        placeholders = self.context['placeholders']
        return {**block,
                'reference': placeholders['reference_no'],
                'date': placeholders['advice_date']}

    def _resolve_recipient(self, block):
        return {**block, 'rendered': self._text(block['text'])}

    _resolve_subject = _resolve_recipient
    _resolve_salutation = _resolve_recipient
    _resolve_body = _resolve_recipient
    _resolve_enclosure = _resolve_recipient
    _resolve_note = _resolve_recipient

    def _resolve_schedule_table(self, block):
        """Resolve the chosen columns into headings plus ordered cell values.

        A column the author selected that this build no longer knows about is
        dropped rather than rendered blank — the schema is closed, so it can only
        be a template written against an older column set.
        """
        labels = dict(block_schema.SCHEDULE_COLUMNS)
        chosen = [key for key in (block['columns'] or []) if key in labels]
        if not chosen:
            chosen = [key for key, _ in block_schema.SCHEDULE_COLUMNS]

        def cells(rows):
            return [[row[key] for key in chosen] for row in rows]

        rows = self.context['rows']
        resolved = {
            **block,
            'columns': chosen,
            'headings': [labels[key] for key in chosen],
            'weights': [block_schema.COLUMN_WEIGHTS.get(key, 60) for key in chosen],
            'heading': self._text(block['heading']),
            'rows': cells(rows),
            'total_display': self.context['total_display'],
            # Which column the total sits under. None means the author dropped
            # the amount column, in which case there is nothing to total.
            'total_column': (labels['amount'] if 'amount' in chosen else None),
        }
        if block['group_by_location']:
            number_format = self.context['number_format']
            resolved['groups'] = [
                {'location': group['location'],
                 'rows': cells(group['rows']),
                 'subtotal': fmt_money(group['subtotal'], number_format)}
                for group in self.context['groups']]
        return resolved

    def _resolve_totals(self, block):
        return {**block,
                'total': self.context['total_display'],
                'employee_count': self.context['employee_count']}

    def _resolve_amount_in_words(self, block):
        return {**block, 'words': self.context['placeholders']['amount_in_words']}

    def _resolve_signatory_block(self, block):
        return {**block,
                'closing_rendered': self._text(block['closing']),
                'company_rendered': self._text(block['company_line']),
                'name_rendered': self._text(block['name']),
                'designation_rendered': self._text(block['designation'])}

    # ── JSON preview ────────────────────────────────────────────────────────
    def preview(self):
        resolved = self.resolve()
        return {
            'template': ({'id': self.template.pk, 'name': self.template.name,
                          'is_default': self.template.is_default}
                         if self.template and self.template.pk else None),
            'style': self.style(),
            'blocks': resolved,
            'employee_count': self.context['employee_count'],
            'total': self.context['total_display'],
            # Sorted so the editor's warning list is stable between keystrokes
            # and does not reorder itself while somebody is reading it.
            'unknown_placeholders': sorted(self.warnings),
        }

    def style(self):
        template = self.template
        return {
            'accent_color': getattr(template, 'accent_color', '#1f4e79'),
            'body_font_size': float(getattr(template, 'body_font_size', 10) or 10),
            'show_letterhead': bool(getattr(template, 'show_letterhead', False)),
            'number_format': self.context['number_format'],
        }


class BankAdvicePDFRenderer(DocumentPDFExportUtil):
    """Walks the resolved blocks and emits flowables. A4 portrait."""

    DOCUMENT_LABEL = 'Bank Advice'

    def __init__(self, request, renderer, **kwargs):
        self.renderer = renderer
        context = renderer.context
        super().__init__(
            request=request, company=context['company'],
            title=getattr(context['company'], 'name', '') or 'NEXORA',
            sub_header=None,   # the blocks carry their own heading
            **kwargs)
        self._setup_advice_styles(renderer.style())

    def _setup_advice_styles(self, style):
        size = style['body_font_size']
        accent = self._accent(style['accent_color'])
        self.show_letterhead = style['show_letterhead']

        self.letter_body = ParagraphStyle(
            'AdviceBody', parent=self.styles['Normal'], fontName=UNICODE_FONT,
            fontSize=size, leading=size * 1.6, alignment=TA_LEFT,
            wordWrap='CJK', spaceAfter=size * 0.5)
        self.letter_subject = ParagraphStyle(
            'AdviceSubject', parent=self.letter_body, fontName='Helvetica-Bold',
            fontSize=size, alignment=TA_LEFT, spaceAfter=size * 0.8)
        self.letter_ref = ParagraphStyle(
            'AdviceRef', parent=self.styles['Normal'], fontSize=size - 0.5,
            alignment=TA_LEFT, leading=size * 1.35)
        self.letter_date = ParagraphStyle(
            'AdviceDate', parent=self.letter_ref, alignment=TA_RIGHT)
        self.words_style = ParagraphStyle(
            'AdviceWords', parent=self.letter_body, fontName='Helvetica-Bold',
            fontSize=size - 0.5, spaceAfter=size * 0.4)
        self.signatory_line = ParagraphStyle(
            'AdviceSignatory', parent=self.styles['Normal'], fontName=UNICODE_FONT,
            fontSize=size - 0.5, alignment=TA_LEFT, leading=size * 1.35,
            wordWrap='CJK')
        self.signatory_bold = ParagraphStyle(
            'AdviceSignatoryBold', parent=self.signatory_line,
            fontName='Helvetica-Bold')
        self.accent = accent

    @staticmethod
    def _accent(value):
        try:
            return colors.HexColor(value if str(value).startswith('#') else f'#{value}')
        except (ValueError, TypeError):
            return colors.HexColor('#1f4e79')

    # ── per-block flowables ─────────────────────────────────────────────────
    def build_document_elements(self, _context=None):
        # The header band is drawn only if the company asked for it. These
        # letters print on pre-printed letterhead paper, so the default is off —
        # see BankAdviceTemplate.show_letterhead.
        elements = list(self._build_header_element()) if self.show_letterhead else []
        for block in self.renderer.resolve():
            handler = getattr(self, f"_draw_{block['type']}", None)
            if handler:
                elements.extend(handler(block))
        return elements

    def _draw_ref_date(self, block):
        width = self._get_available_width()
        ref = (f"{block['ref_label']}: {block['reference']}"
               if block['show_ref'] and block['reference'] else '')
        date = (f"{block['date_label']}: {block['date']}"
                if block['show_date'] and block['date'] else '')
        table = Table([[Paragraph(self._escape(ref), self.letter_ref),
                        Paragraph(self._escape(date), self.letter_date)]],
                      colWidths=[width * 0.6, width * 0.4])
        table.setStyle(TableStyle([('VALIGN', (0, 0), (-1, -1), 'TOP'),
                                   ('LEFTPADDING', (0, 0), (-1, -1), 0),
                                   ('RIGHTPADDING', (0, 0), (-1, -1), 0)]))
        return [table, Spacer(1, 0.14 * inch)]

    def _draw_recipient(self, block):
        return self._build_paragraphs(block['rendered'], self.letter_body)

    _draw_salutation = _draw_recipient
    _draw_body = _draw_recipient
    _draw_enclosure = _draw_recipient

    def _draw_subject(self, block):
        text = self._escape(f"Subject: {block['rendered']}")
        if block['underline']:
            text = f'<u>{text}</u>'
        return [Paragraph(text, self.letter_subject)]

    def _draw_note(self, block):
        return self._build_paragraphs(block['rendered'], self.note_style)

    def _draw_spacer(self, block):
        return [Spacer(1, max(int(block['height']), 0))]

    def _draw_schedule_table(self, block):
        empty = ('No employees were selected for this advice — the schedule '
                 'cannot be sent to the bank as it stands.')
        totals = ({block['total_column']: block['total_display']}
                  if block['show_totals'] and block['total_column'] else None)

        if not block.get('groups'):
            return self._build_table_element(
                block['headings'], block['rows'], block['heading'],
                weights=block['weights'], totals=totals, empty_text=empty)

        # Grouped: one sub-table per location, each with its own subtotal, then
        # the whole-advice total underneath. What a company wants when a single
        # letter covers several sites and the bank posts them separately.
        elements = []
        for group in block['groups']:
            elements += self._build_table_element(
                block['headings'], group['rows'],
                f"{block['heading']} — {group['location']}",
                weights=block['weights'],
                totals=({block['total_column']: group['subtotal']}
                        if block['show_totals'] and block['total_column'] else None),
                empty_text=empty)
        if block['show_totals']:
            elements += self._build_totals_block(
                [('Grand Total', block['total_display'], True)])
        return elements

    def _draw_totals(self, block):
        rows = []
        if block['show_employee_count']:
            rows.append(('Number of Employees', str(block['employee_count']), False))
        rows.append((block['label'], block['total'], True))
        return self._build_totals_block(rows)

    def _draw_amount_in_words(self, block):
        if not block['words']:
            return []
        return [Paragraph(self._escape(f"{block['label']}: {block['words']}"),
                          self.words_style),
                Spacer(1, 0.08 * inch)]

    def _draw_signatory_block(self, block):
        elements = [Spacer(1, 0.12 * inch)]
        elements += self._build_paragraphs(block['closing_rendered'],
                                           self.signatory_line)
        elements += self._build_paragraphs(block['company_rendered'],
                                           self.signatory_line)

        # Space for a wet signature, then the name and designation under a rule.
        # A bank will not act on an advice that arrives unsigned, so the room for
        # the signature is part of the document rather than a nicety.
        width = self._get_available_width()
        cells = [[''],
                 [Paragraph(self._escape(block['name_rendered']), self.signatory_bold)],
                 [Paragraph(self._escape(block['designation_rendered']),
                            self.signatory_line)]]
        box = Table(cells, colWidths=[width * 0.36],
                    rowHeights=[0.55 * inch, None, None])
        style = [('VALIGN', (0, 0), (-1, -1), 'BOTTOM'),
                 ('LEFTPADDING', (0, 0), (-1, -1), 0),
                 ('TOPPADDING', (0, 0), (-1, -1), 1),
                 ('BOTTOMPADDING', (0, 0), (-1, -1), 1)]
        if block['show_rule']:
            style.append(('LINEBELOW', (0, 0), (-1, 0), 0.75, colors.black))
        box.setStyle(TableStyle(style))

        wrapper = Table([[box, '']], colWidths=[width * 0.36, width * 0.64],
                        hAlign='LEFT')
        wrapper.setStyle(TableStyle([('VALIGN', (0, 0), (-1, -1), 'TOP'),
                                     ('LEFTPADDING', (0, 0), (-1, -1), 0)]))
        elements += [wrapper, Spacer(1, 0.12 * inch)]
        return elements

    # ── output ──────────────────────────────────────────────────────────────
    def render_response(self, file_name=None):
        advice = self.renderer.context['advice']
        company = self.renderer.context['company']
        reference = getattr(advice, 'reference_no', '') or 'Draft'
        name = file_name or build_report_filename(
            company, f'Bank-Advice-{reference}')
        return self.render({'document_title': f'Bank Advice {reference}'}, name)
