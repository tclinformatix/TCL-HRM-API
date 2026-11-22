"""
The house PDF chrome every section-spec report inherits: the company + NEXORA
logo header band, the grey section-header strip, the two-column info grid, and
the ``NumberedCanvas`` page-number/footer furniture.

ERP gets this by subclassing its requisition exporter; HRM has no equivalent, so
the pieces the report engine actually uses are assembled here instead. Kept
separate from :mod:`.pdf_export_utils` because the single-record application
document (:mod:`.document_pdf_utils`) needs the same chrome without any of the
section/table machinery.

Fonts
-----
Employee names, departments, designations and free-text remarks in HRM are
routinely Bangla, so every style that can carry data text uses
:data:`~.text_safety.UNICODE_FONT` (Kalpurush). Numeric and structural styles
stay on Helvetica, which hints and kerns Latin digits far better — see
:func:`~.text_safety.pdf_safe` for why the choice has to be explicit.
"""

from io import BytesIO

from django.http import HttpResponse
from reportlab.lib import colors
from reportlab.lib.enums import TA_CENTER, TA_LEFT, TA_RIGHT
from reportlab.lib.pagesizes import A4, landscape
from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
from reportlab.lib.units import inch
from reportlab.platypus import (
    Image, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle,
)

from system_manager.utils.numbered_canvas import NumberedCanvas

from .branding import company_logo_stream, nexora_logo_path
from .text_safety import UNICODE_FONT, escape_markup

SECTION_BAND_COLOR = colors.HexColor('#D3D3D3')
INFO_GRID_COLOR = colors.HexColor('#CCCCCC')

LOGO_SIZE = 50


class BasePDFExportUtil:
    """Page geometry, house styles and the header band. Renderers subclass this."""

    def __init__(self, request, company=None, title='Report', sub_header=None,
                 is_landscape=False, left_margin=0.5 * inch, right_margin=0.5 * inch,
                 top_margin=0.5 * inch, bottom_margin=0.85 * inch):
        self.request = request
        self.company = company
        self.title = title
        self.sub_header = sub_header
        self.is_landscape = is_landscape
        self.left_margin = left_margin
        self.right_margin = right_margin
        self.top_margin = top_margin
        # The NumberedCanvas footer occupies the bottom ~0.65in; leave room for
        # it or the last table row prints on top of the page number.
        self.bottom_margin = bottom_margin

        self.page_size = landscape(A4) if is_landscape else A4
        self.styles = getSampleStyleSheet()
        self._setup_base_styles()

    # ── styles ──────────────────────────────────────────────────────────────
    def _setup_base_styles(self):
        self.title_style = ParagraphStyle(
            'DocTitle', parent=self.styles['Heading1'], fontSize=14,
            fontName=UNICODE_FONT, alignment=TA_CENTER, spaceAfter=2, wordWrap='CJK')
        self.sub_header_style = ParagraphStyle(
            'DocSubHeader', parent=self.styles['Normal'], fontSize=10,
            alignment=TA_CENTER, spaceAfter=8, wordWrap='CJK')
        self.section_header_style = ParagraphStyle(
            'SectionHeader', parent=self.styles['Normal'], fontSize=9,
            fontName='Helvetica-Bold', textColor=colors.black, leading=12, wordWrap='CJK')
        self.info_key_style = ParagraphStyle(
            'InfoKey', parent=self.styles['Normal'], fontSize=8,
            fontName='Helvetica-Bold', alignment=TA_LEFT, wordWrap='CJK', leading=10)
        self.info_value_style = ParagraphStyle(
            'InfoValue', parent=self.styles['Normal'], fontSize=8,
            fontName=UNICODE_FONT, alignment=TA_LEFT, wordWrap='CJK', leading=10)

    # ── geometry ────────────────────────────────────────────────────────────
    def _get_available_width(self):
        return self.page_size[0] - self.left_margin - self.right_margin

    # ── text safety ─────────────────────────────────────────────────────────
    @staticmethod
    def _escape(text, font=UNICODE_FONT):
        """Glyph-safe + XML-escaped. Defaults to the Unicode font: widening what
        survives is harmless, dropping a Bangla name is not."""
        return escape_markup(text, font=font)

    # ── logos ───────────────────────────────────────────────────────────────
    def _logo_flowable(self, source, align):
        """``source`` is a file path or a file-like object (ReportLab takes both)."""
        if not source:
            return ''
        try:
            image = Image(source, width=LOGO_SIZE, height=LOGO_SIZE)
        except Exception:
            return ''
        image.hAlign = align
        return image

    def _get_company_logo(self):
        return self._logo_flowable(company_logo_stream(self.company), 'LEFT')

    def _get_nexora_logo(self):
        return self._logo_flowable(nexora_logo_path(), 'RIGHT')

    # ── document chrome ─────────────────────────────────────────────────────
    def _build_header_element(self):
        available_width = self._get_available_width()
        header_table = Table(
            [[self._get_company_logo(),
              Paragraph(self.title or '', self.title_style),
              self._get_nexora_logo()]],
            colWidths=[available_width * 0.15, available_width * 0.70, available_width * 0.15])
        header_table.setStyle(TableStyle([
            ('ALIGN', (0, 0), (0, 0), 'LEFT'),
            ('ALIGN', (1, 0), (1, 0), 'CENTER'),
            ('ALIGN', (2, 0), (2, 0), 'RIGHT'),
            ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
        ]))

        elements = [header_table, Spacer(1, 0.1 * inch)]
        if self.sub_header:
            elements.append(Paragraph(self.sub_header, self.sub_header_style))
            elements.append(Spacer(1, 0.1 * inch))
        return elements

    def _build_section_header_table(self, text):
        available_width = self._get_available_width()
        header_table = Table([[Paragraph(self._escape(text), self.section_header_style)]],
                             colWidths=[available_width])
        header_table.setStyle(TableStyle([
            ('BACKGROUND', (0, 0), (-1, -1), SECTION_BAND_COLOR),
            ('LEFTPADDING', (0, 0), (-1, -1), 6),
            ('RIGHTPADDING', (0, 0), (-1, -1), 6),
            ('TOPPADDING', (0, 0), (-1, -1), 4),
            ('BOTTOMPADDING', (0, 0), (-1, -1), 4),
        ]))
        return header_table

    def _build_info_table_element(self, info_data, header_name):
        """A bordered ``key: value`` grid, two pairs per row."""
        if not info_data:
            return []

        elements = [self._build_section_header_table(header_name), Spacer(1, 0.05 * inch)]

        col_w = self._get_available_width() / 4
        items = list(info_data.items())
        table_data = []

        for i in range(0, len(items), 2):
            key1, val1 = items[i]
            row = [
                Paragraph(str(key1).replace('_', ' ').title() + ':', self.info_key_style),
                Paragraph(self._escape(val1), self.info_value_style),
            ]
            if i + 1 < len(items):
                key2, val2 = items[i + 1]
                row += [
                    Paragraph(str(key2).replace('_', ' ').title() + ':', self.info_key_style),
                    Paragraph(self._escape(val2), self.info_value_style),
                ]
            else:
                row += [Paragraph('', self.info_key_style), Paragraph('', self.info_value_style)]
            table_data.append(row)

        table = Table(table_data, colWidths=[col_w] * 4)
        table.setStyle(TableStyle([
            ('ALIGN', (0, 0), (0, -1), 'RIGHT'),
            ('ALIGN', (2, 0), (2, -1), 'RIGHT'),
            ('ALIGN', (1, 0), (1, -1), 'LEFT'),
            ('ALIGN', (3, 0), (3, -1), 'LEFT'),
            ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
            ('GRID', (0, 0), (-1, -1), 0.5, INFO_GRID_COLOR),
            ('TOPPADDING', (0, 0), (-1, -1), 3),
            ('BOTTOMPADDING', (0, 0), (-1, -1), 3),
            ('LEFTPADDING', (0, 0), (-1, -1), 5),
            ('RIGHTPADDING', (0, 0), (-1, -1), 5),
        ]))
        elements += [table, Spacer(1, 0.15 * inch)]
        return elements

    # ── output ──────────────────────────────────────────────────────────────
    def _doc_template(self, buffer, doc_title=None):
        return SimpleDocTemplate(
            buffer, pagesize=self.page_size,
            leftMargin=self.left_margin, rightMargin=self.right_margin,
            topMargin=self.top_margin, bottomMargin=self.bottom_margin,
            title=doc_title or self.title or 'Report', author='NEXORA')

    def _build_pdf_response(self, elements, file_name, doc_title=None, disposition='inline'):
        buffer = BytesIO()
        self._doc_template(buffer, doc_title).build(
            elements,
            canvasmaker=lambda *args, **kwargs: NumberedCanvas(
                *args, request=self.request, **kwargs))
        buffer.seek(0)
        response = HttpResponse(buffer.getvalue(), content_type='application/pdf')
        # `inline` so the browser renders it in the tab the user opened; the
        # filename is what the viewer's Download button saves it as.
        response['Content-Disposition'] = f'{disposition}; filename="{file_name}.pdf"'
        return response


__all__ = ['BasePDFExportUtil', 'TA_CENTER', 'TA_LEFT', 'TA_RIGHT']
