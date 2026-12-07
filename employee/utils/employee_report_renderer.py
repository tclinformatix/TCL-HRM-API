import os
import io
from decimal import Decimal

from django.conf import settings
from django.http import HttpResponse

from reportlab.lib import colors
from reportlab.lib.pagesizes import A4, landscape
from reportlab.lib.units import inch
from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
from reportlab.lib.enums import TA_LEFT, TA_CENTER, TA_RIGHT
from reportlab.platypus import (
    SimpleDocTemplate, Paragraph, Spacer, Table, TableStyle, Image
)
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.pdfbase import pdfmetrics

from openpyxl import Workbook
from openpyxl.styles import Font, Alignment, PatternFill, Border, Side
from openpyxl.utils import get_column_letter

from system_manager.utils.numbered_canvas import NumberedCanvas
from utils.storage_helpers import read_field_file

FONT_PATH = os.path.join(settings.BASE_DIR, 'utils', 'fonts', 'Kalpurush.ttf')
if 'BanglaFont' not in pdfmetrics.getRegisteredFontNames():
    pdfmetrics.registerFont(TTFont('BanglaFont', FONT_PATH))


# ---------------------------------------------------------------------------
# Formatting helpers, kept as free functions (not tied to reportlab) so the
# same `report_data` structures feed both the PDF and Excel renderers below.
# ---------------------------------------------------------------------------

def format_value(value, fmt='text'):
    if value is None or value == '':
        return ''
    if fmt == 'number':
        try:
            return f"{Decimal(value):,.2f}"
        except Exception:
            return str(value)
    if fmt == 'int':
        try:
            return str(int(value))
        except Exception:
            return str(value)
    if fmt == 'bool':
        return 'Yes' if value else 'No'
    if fmt == 'date':
        return value.strftime('%d/%m/%Y') if hasattr(value, 'strftime') else str(value)
    return str(value)


def is_link_fmt(fmt):
    return isinstance(fmt, str) and fmt.startswith('link:')


def link_display_text(fmt):
    return fmt.split(':', 1)[1]


# ---------------------------------------------------------------------------
# PDF rendering — header (company logo + company name + NEXORA logo), a
# summary key/value table, and a styled data table. Footer/page numbering is
# drawn by NumberedCanvas. Mirrors the shared NEXORA report design used by
# service_payroll's loan/advance reports (utils_loan_reports.py).
# ---------------------------------------------------------------------------

class EmployeeReportPDFRenderer:

    PAGE_SIZE = landscape(A4)
    PAGE_WIDTH, PAGE_HEIGHT = PAGE_SIZE
    MARGIN = 0.4 * inch

    LOGO_MAX_WIDTH = 60
    LOGO_MAX_HEIGHT = 60

    HEADER_BG_COLOR = colors.HexColor('#D3D3D3')
    ALT_ROW_COLOR_1 = colors.white
    ALT_ROW_COLOR_2 = colors.HexColor('#F2F2F2')
    GRID_COLOR = colors.HexColor('#bfbfbf')

    def __init__(self, request):
        self.request = request
        self.styles = getSampleStyleSheet()
        self._setup_custom_styles()

    def _setup_custom_styles(self):
        self.title_style = ParagraphStyle(
            'Title', parent=self.styles['Heading1'], fontSize=14,
            alignment=TA_CENTER, spaceAfter=2, wordWrap='CJK'
        )
        self.company_header_style = ParagraphStyle(
            'CompanyHeader', parent=self.styles['Normal'], fontSize=12,
            alignment=TA_CENTER, fontName='Helvetica-Bold',
        )
        self.section_header_style = ParagraphStyle(
            'SectionHeader', parent=self.styles['Normal'], fontSize=9,
            fontName='Helvetica-Bold', textColor=colors.black, leading=12, wordWrap='CJK'
        )
        self.stat_key_style = ParagraphStyle(
            'StatKey', parent=self.styles['Normal'], fontSize=8,
            fontName='Helvetica-Bold', alignment=TA_LEFT, wordWrap='CJK', leading=10
        )
        self.stat_value_style = ParagraphStyle(
            'StatValue', parent=self.styles['Normal'], fontSize=8,
            alignment=TA_LEFT, wordWrap='CJK', leading=10
        )
        self.table_header_style = ParagraphStyle(
            'TableHeader', parent=self.styles['Normal'], fontSize=7,
            fontName='Helvetica-Bold', alignment=TA_CENTER, textColor=colors.black,
            wordWrap='CJK', leading=9
        )
        self.table_cell_style = ParagraphStyle(
            'BanglaCellCenter', parent=self.styles['Normal'], fontSize=7,
            fontName='BanglaFont', alignment=TA_CENTER, wordWrap='CJK', leading=9
        )
        self.table_cell_style_left = ParagraphStyle(
            'BanglaCellLeft', parent=self.table_cell_style, alignment=TA_LEFT
        )
        self.table_cell_style_right = ParagraphStyle(
            'NumberCellRight', parent=self.styles['Normal'], fontSize=7,
            fontName='Helvetica', alignment=TA_RIGHT, leading=9
        )
        self.table_cell_style_link = ParagraphStyle(
            'BanglaCellLink', parent=self.table_cell_style, textColor=colors.HexColor('#1a73e8')
        )

    def _get_available_width(self):
        return self.PAGE_WIDTH - 2 * self.MARGIN

    def _get_company_logo(self, company):
        if not company or not company.logo:
            return None
        try:
            logo_data = read_field_file(company.logo)
            if logo_data:
                logo = Image(logo_data, width=self.LOGO_MAX_WIDTH, height=self.LOGO_MAX_HEIGHT)
                logo.hAlign = 'LEFT'
                return logo
            return None
        except Exception:
            return None

    def _build_header_element(self, company, title):
        elements = []
        company_logo = self._get_company_logo(company)
        nexora_logo = NumberedCanvas.get_nexora_logo()
        company_name = Paragraph(
            f"<b>{company.name.upper()}</b>" if company else '', self.company_header_style
        )

        available_width = self._get_available_width()
        header_data = [[
            company_logo if company_logo else '',
            company_name,
            nexora_logo if nexora_logo else ''
        ]]
        header_table = Table(
            header_data,
            colWidths=[available_width * 0.15, available_width * 0.7, available_width * 0.15]
        )
        header_table.setStyle(TableStyle([
            ('ALIGN', (0, 0), (0, 0), 'LEFT'),
            ('ALIGN', (1, 0), (1, 0), 'CENTER'),
            ('ALIGN', (2, 0), (2, 0), 'RIGHT'),
            ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
        ]))
        elements.append(header_table)
        elements.append(Spacer(1, 0.1 * inch))
        elements.append(Paragraph(title, self.title_style))
        return elements

    def _build_section_header_table(self, text):
        available_width = self._get_available_width()
        header_table = Table(
            [[Paragraph(text, self.section_header_style)]], colWidths=[available_width]
        )
        header_table.setStyle(TableStyle([
            ('BACKGROUND', (0, 0), (-1, -1), self.HEADER_BG_COLOR),
            ('LEFTPADDING', (0, 0), (-1, -1), 6),
            ('RIGHTPADDING', (0, 0), (-1, -1), 6),
            ('TOPPADDING', (0, 0), (-1, -1), 4),
            ('BOTTOMPADDING', (0, 0), (-1, -1), 4),
        ]))
        return header_table

    def _build_keyvalue_table_element(self, items, section_title='Summary'):
        elements = []
        if section_title:
            elements.append(self._build_section_header_table(section_title))
            elements.append(Spacer(1, 0.05 * inch))

        padded = list(items)
        if len(padded) % 2 != 0:
            padded.append(('', ''))

        available_width = self._get_available_width()
        col_w = available_width / 4

        table_data = []
        for i in range(0, len(padded), 2):
            item1, item2 = padded[i], padded[i + 1]
            label1, value1 = item1[0], item1[1]
            fmt1 = item1[2] if len(item1) > 2 else 'text'
            label2, value2 = item2[0], item2[1]
            fmt2 = item2[2] if len(item2) > 2 else 'text'
            table_data.append([
                Paragraph(f'{label1}:' if label1 else '', self.stat_key_style),
                Paragraph(format_value(value1, fmt1) if label1 else '', self.stat_value_style),
                Paragraph(f'{label2}:' if label2 else '', self.stat_key_style),
                Paragraph(format_value(value2, fmt2) if label2 else '', self.stat_value_style),
            ])

        table = Table(table_data, colWidths=[col_w] * 4)
        table.setStyle(TableStyle([
            ('ALIGN', (0, 0), (0, -1), 'RIGHT'),
            ('ALIGN', (2, 0), (2, -1), 'RIGHT'),
            ('ALIGN', (1, 0), (1, -1), 'LEFT'),
            ('ALIGN', (3, 0), (3, -1), 'LEFT'),
            ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
            ('GRID', (0, 0), (-1, -1), 0.5, self.GRID_COLOR),
            ('TOPPADDING', (0, 0), (-1, -1), 3),
            ('BOTTOMPADDING', (0, 0), (-1, -1), 3),
            ('LEFTPADDING', (0, 0), (-1, -1), 5),
            ('RIGHTPADDING', (0, 0), (-1, -1), 5),
        ]))
        elements.append(table)
        elements.append(Spacer(1, 0.15 * inch))
        return elements

    def _cell_style(self, align):
        return {
            'left': self.table_cell_style_left,
            'right': self.table_cell_style_right,
        }.get(align, self.table_cell_style)

    def _build_data_table_element(self, columns, rows):
        """columns: list of (label, width_inches, align, fmt). rows contain raw
        values (Decimal/date/str/bool) — formatting happens here via `fmt`,
        keeping the data-builder output reusable for the Excel writer."""
        available_width = self._get_available_width()
        defined_widths = [c[1] for c in columns]
        scale = available_width / (sum(defined_widths) * inch)
        col_widths = [w * inch * scale for w in defined_widths]

        data = [[Paragraph(c[0], self.table_header_style) for c in columns]]

        for row in rows:
            cells = []
            for value, (_, __, align, fmt) in zip(row, columns):
                if is_link_fmt(fmt):
                    if value:
                        text = f'<link href="{value}">{link_display_text(fmt)}</link>'
                        cells.append(Paragraph(text, self.table_cell_style_link))
                    else:
                        cells.append(Paragraph('', self._cell_style(align)))
                else:
                    cells.append(Paragraph(format_value(value, fmt), self._cell_style(align)))
            data.append(cells)

        table = Table(data, colWidths=col_widths, repeatRows=1)
        num_rows = len(data)

        style_commands = [
            ('BACKGROUND', (0, 0), (-1, 0), self.HEADER_BG_COLOR),
            ('TEXTCOLOR', (0, 0), (-1, 0), colors.black),
            ('VALIGN', (0, 0), (-1, -1), 'TOP'),
            ('FONTSIZE', (0, 0), (-1, 0), 7),
            ('TOPPADDING', (0, 0), (-1, 0), 4),
            ('BOTTOMPADDING', (0, 0), (-1, 0), 4),
            ('TOPPADDING', (0, 1), (-1, -1), 3),
            ('BOTTOMPADDING', (0, 1), (-1, -1), 3),
            ('LEFTPADDING', (0, 0), (-1, -1), 3),
            ('RIGHTPADDING', (0, 0), (-1, -1), 3),
            ('GRID', (0, 0), (-1, -1), 0.5, self.GRID_COLOR),
        ]
        for i in range(1, num_rows):
            bg = self.ALT_ROW_COLOR_1 if i % 2 == 1 else self.ALT_ROW_COLOR_2
            style_commands.append(('BACKGROUND', (0, i), (-1, i), bg))

        table.setStyle(TableStyle(style_commands))
        return table

    def render(self, report_data):
        flowables = []
        flowables.extend(self._build_header_element(report_data.get('company'), report_data['title']))
        flowables.extend(self._build_keyvalue_table_element(report_data['summary'], section_title='Summary'))

        for section in report_data.get('sections', []):
            if section.get('header'):
                flowables.append(self._build_section_header_table(section['header']))
                flowables.append(Spacer(1, 0.05 * inch))
            flowables.append(self._build_data_table_element(section['columns'], section['rows']))
            flowables.append(Spacer(1, 0.15 * inch))

        return flowables

    def build_pdf_response(self, report_data):
        buffer = io.BytesIO()
        doc = SimpleDocTemplate(
            buffer, pagesize=self.PAGE_SIZE,
            leftMargin=self.MARGIN, rightMargin=self.MARGIN,
            topMargin=self.MARGIN, bottomMargin=self.MARGIN + 0.5 * inch,
            title=report_data['title']
        )
        flowables = self.render(report_data)
        doc.build(
            flowables,
            canvasmaker=lambda *args, **kwargs: NumberedCanvas(*args, request=self.request, **kwargs)
        )
        buffer.seek(0)
        response = HttpResponse(buffer.getvalue(), content_type='application/pdf')
        response['Content-Disposition'] = f'attachment; filename="{report_data["filename"]}"'
        return response


# ---------------------------------------------------------------------------
# Excel rendering — consumes the same generic `report_data` dict as
# EmployeeReportPDFRenderer (title, company, summary, sections): a title row,
# a key/value summary block, and a styled table per section.
# ---------------------------------------------------------------------------

class EmployeeReportExcelRenderer:

    HEADER_FILL = PatternFill(start_color='D3D3D3', end_color='D3D3D3', fill_type='solid')
    THIN_SIDE = Side(style='thin', color='BFBFBF')
    THIN_BORDER = Border(left=THIN_SIDE, right=THIN_SIDE, top=THIN_SIDE, bottom=THIN_SIDE)

    NUMBER_FORMATS = {
        'number': '#,##0.00',
        'int': '#,##0',
        'date': 'dd/mm/yyyy',
    }

    def __init__(self, request):
        self.request = request

    @staticmethod
    def _raw_value(value, fmt):
        if value is None or value == '':
            return ''
        if fmt in ('number', 'int', 'date'):
            return value
        if fmt == 'bool':
            return 'Yes' if value else 'No'
        return format_value(value, fmt)

    def _write_title(self, ws, row, title, company, last_col):
        ws.merge_cells(start_row=row, start_column=1, end_row=row, end_column=last_col)
        cell = ws.cell(row=row, column=1, value=f"{company.name.upper()} - {title}" if company else title)
        cell.font = Font(bold=True, size=14)
        cell.alignment = Alignment(horizontal='center')
        return row + 2

    def _write_section_header(self, ws, row, text, last_col):
        ws.merge_cells(start_row=row, start_column=1, end_row=row, end_column=last_col)
        cell = ws.cell(row=row, column=1, value=text)
        cell.font = Font(bold=True, size=10)
        cell.fill = self.HEADER_FILL
        return row + 1

    def _write_keyvalue_block(self, ws, row, items, last_col):
        for label, value, *fmt in items:
            fmt = fmt[0] if fmt else 'text'
            key_cell = ws.cell(row=row, column=1, value=f'{label}:' if label else '')
            key_cell.font = Font(bold=True)
            value_cell = ws.cell(row=row, column=2, value=self._raw_value(value, fmt))
            if fmt in self.NUMBER_FORMATS:
                value_cell.number_format = self.NUMBER_FORMATS[fmt]
            row += 1
        return row + 1

    def _write_data_table(self, ws, row, columns, rows):
        header_row = row
        for col_idx, (label, _, __, ___) in enumerate(columns, start=1):
            cell = ws.cell(row=header_row, column=col_idx, value=label)
            cell.font = Font(bold=True)
            cell.fill = self.HEADER_FILL
            cell.alignment = Alignment(horizontal='center', wrap_text=True)
            cell.border = self.THIN_BORDER
        row += 1

        align_map = {'left': 'left', 'right': 'right', 'center': 'center'}

        for data_row in rows:
            for col_idx, (value, (_, __, align, fmt)) in enumerate(zip(data_row, columns), start=1):
                if is_link_fmt(fmt):
                    if value:
                        cell = ws.cell(row=row, column=col_idx, value=link_display_text(fmt))
                        cell.hyperlink = value
                        cell.font = Font(color='1a73e8', underline='single')
                    else:
                        cell = ws.cell(row=row, column=col_idx, value='')
                else:
                    cell = ws.cell(row=row, column=col_idx, value=self._raw_value(value, fmt))
                    if fmt in self.NUMBER_FORMATS:
                        cell.number_format = self.NUMBER_FORMATS[fmt]
                cell.alignment = Alignment(horizontal=align_map.get(align, 'left'))
                cell.border = self.THIN_BORDER
            row += 1

        for col_idx, (_, width_inches, __, ___) in enumerate(columns, start=1):
            ws.column_dimensions[get_column_letter(col_idx)].width = max(width_inches * 10, 8)

        return row + 1

    def render(self, report_data, ws):
        last_col = max(
            (len(section['columns']) for section in report_data.get('sections', [])),
            default=4,
        )
        row = self._write_title(ws, 1, report_data['title'], report_data.get('company'), last_col)
        row = self._write_section_header(ws, row, 'Summary', last_col)
        row = self._write_keyvalue_block(ws, row, report_data['summary'], last_col)

        for section in report_data.get('sections', []):
            if section.get('header'):
                row = self._write_section_header(ws, row, section['header'], last_col)
            row = self._write_data_table(ws, row, section['columns'], section['rows'])

    def build_excel_response(self, report_data):
        wb = Workbook()
        ws = wb.active
        ws.title = report_data['title'][:31] or 'Report'
        self.render(report_data, ws)

        buffer = io.BytesIO()
        wb.save(buffer)
        buffer.seek(0)

        filename = report_data['filename'].rsplit('.', 1)[0] + '.xlsx'
        response = HttpResponse(
            buffer.getvalue(),
            content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'
        )
        response['Content-Disposition'] = f'attachment; filename="{filename}"'
        return response
