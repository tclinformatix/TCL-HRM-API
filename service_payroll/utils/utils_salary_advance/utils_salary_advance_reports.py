import os
import io
import traceback
from calendar import monthrange
from decimal import Decimal
from datetime import datetime as dt

from django.conf import settings
from django.core.exceptions import ValidationError
from django.http import HttpResponse
from django.db.models import Count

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

from ...models import SalaryAdvance, AdvanceRecovery, PayPeriod, EmployeeBasicInformation
from business_company.models import Company
from system_manager.utils.numbered_canvas import NumberedCanvas
from .utils_salary_advance_statistics import SalaryAdvanceStatistics, DISBURSED_STATUSES, ACTIVE_STATUSES
from system_manager.utils.private_user_data import PrivateUserData
FONT_PATH = os.path.join(settings.BASE_DIR, 'utils', 'fonts', 'Kalpurush.ttf')
if 'BanglaFont' not in pdfmetrics.getRegisteredFontNames():
    pdfmetrics.registerFont(TTFont('BanglaFont', FONT_PATH))


# ---------------------------------------------------------------------------
# Formatting helpers — shared by the PDF renderer below. Kept as free
# functions (not tied to reportlab) so a future Excel writer can reuse the
# same `report_data` structures produced by SalaryAdvanceReportDataBuilder and
# decide its own cell formatting/number_format from the same `fmt` hints.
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
    if fmt == 'percent':
        return f"{value}%"
    if fmt == 'date':
        return value.strftime('%d/%m/%Y') if hasattr(value, 'strftime') else str(value)
    return str(value)


def format_date_label(value):
    if not value:
        return None
    if hasattr(value, 'strftime'):
        return value.strftime('%d %B, %Y')
    try:
        return dt.strptime(str(value), '%Y-%m-%d').strftime('%d %B, %Y')
    except ValueError:
        return str(value)


def period_label(start_date=None, end_date=None):
    if start_date and end_date:
        return f"{format_date_label(start_date)} to {format_date_label(end_date)}"
    if start_date:
        return f"From {format_date_label(start_date)}"
    if end_date:
        return f"Up to {format_date_label(end_date)}"
    return "All Time"


def employee_label(employee):
    if not employee:
        return 'N/A'
    return f"{employee.employee_full_name()} ({employee.employee_id})"


def safe_full_name(employee):
    return f"{employee.employee_full_name()} ({employee.employee_id})" if employee else 'N/A'


# ---------------------------------------------------------------------------
# PDF rendering — header/footer, colors and table style follow the shared
# NEXORA report design (see utils_loan_reports.LoanReportPDFRenderer, which
# this mirrors). This renderer is generic: it consumes a plain `report_data`
# dict (title, company, summary key/values, and a list of sections that are
# either 'keyvalue' or 'table' blocks) so the same data structures built by
# SalaryAdvanceReportDataBuilder can later be handed to an Excel writer
# without touching the data-building code.
# ---------------------------------------------------------------------------

class SalaryAdvanceReportPDFRenderer:

    PAGE_SIZE = landscape(A4)
    PAGE_WIDTH, PAGE_HEIGHT = PAGE_SIZE
    MARGIN = 0.4 * inch

    LOGO_MAX_WIDTH = 60
    LOGO_MAX_HEIGHT = 60

    HEADER_BG_COLOR = colors.HexColor('#D3D3D3')
    ALT_ROW_COLOR_1 = colors.white
    ALT_ROW_COLOR_2 = colors.HexColor('#F2F2F2')
    GRID_COLOR = colors.HexColor('#bfbfbf')
    TOTAL_ROW_COLOR = colors.HexColor('#E8E8E8')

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
        # Bangla-capable, CJK-wrapping style for text fields (names, remarks) that
        # may be long or contain Bangla — numbers deliberately use a plain,
        # non-wrapping style below since short numeric strings never need wrapping.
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
        self.table_total_style = ParagraphStyle(
            'TotalCellCenter', parent=self.table_cell_style, fontName='BanglaFont',
            alignment=TA_CENTER
        )
        self.table_total_style_left = ParagraphStyle(
            'TotalCellLeft', parent=self.table_total_style, alignment=TA_LEFT
        )
        self.table_total_style_right = ParagraphStyle(
            'TotalCellRight', parent=self.styles['Normal'], fontSize=7,
            fontName='Helvetica-Bold', alignment=TA_RIGHT, leading=9
        )

    def _get_available_width(self):
        return self.PAGE_WIDTH - 2 * self.MARGIN

    def _get_company_logo(self, company):
        if not company or not company.logo:
            return None
        try:
            logo_path = company.logo.path
            if os.path.exists(logo_path):
                logo = Image(logo_path, width=self.LOGO_MAX_WIDTH, height=self.LOGO_MAX_HEIGHT)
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

    def _cell_style(self, align, bold=False):
        if bold:
            return {
                'left': self.table_total_style_left,
                'right': self.table_total_style_right,
            }.get(align, self.table_total_style)
        return {
            'left': self.table_cell_style_left,
            'right': self.table_cell_style_right,
        }.get(align, self.table_cell_style)

    def _build_data_table_element(self, columns, rows, totals_row=None):
        """columns: list of (label, width_inches, align, fmt). rows/totals_row
        contain raw values (Decimal/date/str/int) — formatting happens here via
        `fmt`, keeping the data-builder output reusable for an Excel writer."""
        available_width = self._get_available_width()
        defined_widths = [c[1] for c in columns]
        scale = available_width / (sum(defined_widths) * inch)
        col_widths = [w * inch * scale for w in defined_widths]

        data = [[Paragraph(c[0], self.table_header_style) for c in columns]]

        for row in rows:
            cells = []
            for value, (_, __, align, fmt) in zip(row, columns):
                cells.append(Paragraph(format_value(value, fmt), self._cell_style(align)))
            data.append(cells)

        if totals_row:
            cells = []
            for value, (_, __, align, fmt) in zip(totals_row, columns):
                text = format_value(value, fmt) if value not in (None, '') else ''
                cells.append(Paragraph(text, self._cell_style(align, bold=True)))
            data.append(cells)

        table = Table(data, colWidths=col_widths, repeatRows=1)
        num_rows = len(data)
        last_data_row = num_rows - 2 if totals_row else num_rows - 1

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
        for i in range(1, last_data_row + 1):
            bg = self.ALT_ROW_COLOR_1 if i % 2 == 1 else self.ALT_ROW_COLOR_2
            style_commands.append(('BACKGROUND', (0, i), (-1, i), bg))

        if totals_row:
            total_row_index = num_rows - 1
            style_commands.append(('BACKGROUND', (0, total_row_index), (-1, total_row_index), self.TOTAL_ROW_COLOR))
            style_commands.append(('LINEABOVE', (0, total_row_index), (-1, total_row_index), 1, colors.black))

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

            if section['type'] == 'keyvalue':
                flowables.extend(self._build_keyvalue_table_element(section['items'], section_title=None))
            else:
                flowables.append(self._build_data_table_element(
                    section['columns'], section['rows'], section.get('totals_row')
                ))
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
# SalaryAdvanceReportPDFRenderer (title, company, summary, sections), one
# sheet per report with a title row, a key/value summary block, and a styled
# table per section.
# ---------------------------------------------------------------------------

class SalaryAdvanceReportExcelRenderer:

    HEADER_FILL = PatternFill(start_color='D3D3D3', end_color='D3D3D3', fill_type='solid')
    TOTAL_FILL = PatternFill(start_color='E8E8E8', end_color='E8E8E8', fill_type='solid')
    THIN_SIDE = Side(style='thin', color='BFBFBF')
    THIN_BORDER = Border(left=THIN_SIDE, right=THIN_SIDE, top=THIN_SIDE, bottom=THIN_SIDE)

    NUMBER_FORMATS = {
        'number': '#,##0.00',
        'int': '#,##0',
        'percent': '0"%"',
        'date': 'dd/mm/yyyy',
    }

    def __init__(self, request):
        self.request = request

    @staticmethod
    def _raw_value(value, fmt):
        """Return a native Excel value (Decimal/int/date/str) rather than a
        pre-formatted string, so numeric cells stay sortable/summable."""
        if value is None or value == '':
            return ''
        if fmt in ('number', 'int', 'date'):
            return value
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

    def _write_data_table(self, ws, row, columns, rows, totals_row=None):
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
                cell = ws.cell(row=row, column=col_idx, value=self._raw_value(value, fmt))
                cell.alignment = Alignment(horizontal=align_map.get(align, 'left'))
                cell.border = self.THIN_BORDER
                if fmt in self.NUMBER_FORMATS:
                    cell.number_format = self.NUMBER_FORMATS[fmt]
            row += 1

        if totals_row:
            for col_idx, (value, (_, __, align, fmt)) in enumerate(zip(totals_row, columns), start=1):
                raw = self._raw_value(value, fmt) if value not in (None, '') else ''
                cell = ws.cell(row=row, column=col_idx, value=raw)
                cell.font = Font(bold=True)
                cell.fill = self.TOTAL_FILL
                cell.alignment = Alignment(horizontal=align_map.get(align, 'left'))
                cell.border = self.THIN_BORDER
                if fmt in self.NUMBER_FORMATS:
                    cell.number_format = self.NUMBER_FORMATS[fmt]
            row += 1

        for col_idx, (_, width_inches, __, ___) in enumerate(columns, start=1):
            ws.column_dimensions[get_column_letter(col_idx)].width = max(width_inches * 10, 8)

        return row + 1

    def render(self, report_data, ws):
        last_col = max(
            (len(section['columns']) for section in report_data.get('sections', []) if section['type'] == 'table'),
            default=4,
        )
        row = self._write_title(ws, 1, report_data['title'], report_data.get('company'), last_col)
        row = self._write_section_header(ws, row, 'Summary', last_col)
        row = self._write_keyvalue_block(ws, row, report_data['summary'], last_col)

        for section in report_data.get('sections', []):
            if section.get('header'):
                row = self._write_section_header(ws, row, section['header'], last_col)

            if section['type'] == 'keyvalue':
                row = self._write_keyvalue_block(ws, row, section['items'], last_col)
            else:
                row = self._write_data_table(ws, row, section['columns'], section['rows'], section.get('totals_row'))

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


# ---------------------------------------------------------------------------
# Data builders — pure functions returning plain dict/list structures with
# raw typed values (Decimal/date/str/int) and format hints. No reportlab
# usage here on purpose, so the same output can feed an Excel writer later.
#
# Unlike EmployeeLoan, SalaryAdvance has no per-run "skip" mechanism, so
# these builders never need a PayrollRun/skipped-employee lookup — every
# active advance is either due, already paid, or not yet due.
# ---------------------------------------------------------------------------

class SalaryAdvanceReportDataBuilder:

    COMPANY_ADVANCE_COLUMNS = [
        ('S/N', 0.35, 'center', 'text'),
        ('Employee ID', 0.75, 'center', 'text'),
        ('Employee Name', 1.5, 'left', 'text'),
        ('Advance Amount', 0.9, 'right', 'number'),
        ('Advance Date', 0.75, 'center', 'date'),
        ('Installment Amt', 0.85, 'right', 'number'),
        ('Total Inst.', 0.6, 'center', 'int'),
        ('Inst. Remaining', 0.75, 'center', 'int'),
        ('Total Collection Amount', 0.95, 'right', 'number'),
        ('Remaining Balance', 1.0, 'right', 'number'),
        ('Status', 0.75, 'center', 'text'),
    ]

    @staticmethod
    def build_company_advance_report(company_id, start_date=None, end_date=None, status_filter=None):
        company = Company.objects.get(pk=company_id)

        advances_qs = SalaryAdvance.objects.filter(
            employee__employee_company_id=company_id
        ).select_related(
            'employee', 'employee__employee_department', 'employee__employee_designation'
        ).annotate(recoveries_count=Count('recoveries'))

        if start_date:
            advances_qs = advances_qs.filter(advance_date__gte=start_date)
        if end_date:
            advances_qs = advances_qs.filter(advance_date__lte=end_date)
        if status_filter:
            advances_qs = advances_qs.filter(status=status_filter)

        advances = list(advances_qs.order_by('employee__employee_id', '-advance_date'))

        rows = []
        total_advance_amount = Decimal('0.00')
        total_recovered = Decimal('0.00')
        total_remaining = Decimal('0.00')

        for idx, advance in enumerate(advances, start=1):
            installments_remaining = max(advance.recovery_installments - advance.recoveries_count, 0)
            total_advance_amount += advance.advance_amount
            total_recovered += advance.total_recovered
            total_remaining += advance.remaining_balance
            rows.append([
                idx, advance.employee.employee_id, safe_full_name(advance.employee),
                advance.advance_amount, advance.advance_date, advance.installment_amount,
                advance.recovery_installments, installments_remaining,
                advance.total_recovered, advance.remaining_balance, advance.get_status_display(),
            ])

        totals_row = ['', '', 'Total', total_advance_amount, '', '', '', '', total_recovered, total_remaining, '']

        summary = [
            ('Company', company.name, 'text'),
            ('Period', period_label(start_date, end_date), 'text'),
            ('Status Filter', status_filter or 'All', 'text'),
            ('Total Advances', len(advances), 'int'),
            ('Total Advance Amount', total_advance_amount, 'number'),
            ('Total Collection Amount', total_recovered, 'number'),
            ('Total Remaining Balance', total_remaining, 'number'),
        ]

        filename_date = f"{start_date or 'all'}_to_{end_date or 'all'}"

        return {
            'title': 'Company Advance Report',
            'company': company,
            'summary': summary,
            'sections': [
                {'type': 'table', 'header': None, 'columns': SalaryAdvanceReportDataBuilder.COMPANY_ADVANCE_COLUMNS,
                 'rows': rows, 'totals_row': totals_row},
            ],
            'filename': f'{company.name}_Advance_Report_{filename_date}.pdf',
        }

    PAY_PERIOD_COLUMNS = [
        ('S/N', 0.35, 'center', 'text'),
        ('Employee ID', 0.75, 'center', 'text'),
        ('Employee Name', 1.4, 'left', 'text'),
        ('Installment Amount', 0.95, 'right', 'number'),
        ('Advance Status', 0.85, 'center', 'text'),
        ('Balance Before Period', 1.1, 'right', 'number'),
        ('Amount This Period', 1.0, 'right', 'number'),
        ('Balance After Period', 1.1, 'right', 'number'),
        ('Remarks', 1.5, 'left', 'text'),
    ]

    @staticmethod
    def build_pay_period_report(pay_period_id, company_id):
        period = PayPeriod.objects.select_related('company').get(company__id=company_id, pk=pay_period_id)
        company = period.company
        is_processed = period.payroll_processed_date is not None

        entries = []

        if is_processed:
            recoveries = AdvanceRecovery.objects.filter(
                pay_period=period, advance__employee__employee_company=company
            ).select_related(
                'advance__employee__employee_department', 'advance__employee__employee_designation'
            ).order_by('advance__employee__employee_id')

            for recovery in recoveries:
                advance = recovery.advance
                balance_before = advance.remaining_balance + recovery.amount_recovered
                entries.append([
                    advance.employee.employee_id, safe_full_name(advance.employee),
                    advance.installment_amount, advance.get_status_display(), balance_before,
                    recovery.amount_recovered, advance.remaining_balance, recovery.remarks,
                ])

        else:
            active_advances = SalaryAdvance.objects.filter(
                employee__employee_company=company, status__in=ACTIVE_STATUSES, remaining_balance__gt=0
            ).select_related('employee__employee_department', 'employee__employee_designation')

            for advance in active_advances:
                breakdown = SalaryAdvanceStatistics.compute_advance_breakdown(advance, period)
                due_amount = breakdown['current_period']['due_amount']
                if due_amount <= 0:
                    continue

                balance_before = advance.remaining_balance
                balance_after = balance_before - due_amount
                entries.append([
                    advance.employee.employee_id, safe_full_name(advance.employee),
                    advance.installment_amount, advance.get_status_display(), balance_before,
                    due_amount, balance_after, '',
                ])

        rows = []
        total_before = total_during = total_after = Decimal('0.00')
        for idx, entry in enumerate(entries, start=1):
            total_before += entry[4]
            total_during += entry[5]
            total_after += entry[6]
            rows.append([idx] + entry)

        totals_row = ['', '', 'Total', '', '', total_before, total_during, total_after, '']

        summary = [
            ('Pay Period', period.period_name, 'text'),
            ('Period Dates', period_label(period.start_date, period.end_date), 'text'),
            ('Status', 'Processed' if is_processed else 'Pending', 'text'),
            ('Total Employees', len(rows), 'int'),
            ('Total Balance Before', total_before, 'number'),
            ('Total Amount This Period', total_during, 'number'),
            ('Total Balance After', total_after, 'number'),
        ]

        return {
            'title': 'Pay Period Advance Summary',
            'company': company,
            'summary': summary,
            'sections': [
                {'type': 'table', 'header': None, 'columns': SalaryAdvanceReportDataBuilder.PAY_PERIOD_COLUMNS,
                 'rows': rows, 'totals_row': totals_row},
            ],
            'filename': f'{company.name}_Pay_Period_Advance_Report_{pay_period_id}.pdf',
        }

    RECOVERY_BREAKDOWN_COLUMNS = [
        ('S/N', 0.4, 'center', 'text'),
        ('Pay Period', 1.5, 'left', 'text'),
        ('Recovery Date', 1.0, 'center', 'text'),
        ('Amount Recovered', 1.2, 'right', 'text'),
        ('Remaining Balance', 1.3, 'right', 'text'),
    ]

    @staticmethod
    def _next_period_name(from_date):
        """Auto-name a not-yet-created pay period one month after `from_date`,
        using the same '%B %Y' convention PayPeriod.period_name already uses."""
        year = from_date.year + (from_date.month // 12)
        month = from_date.month % 12 + 1
        day = min(from_date.day, monthrange(year, month)[1])
        next_date = from_date.replace(year=year, month=month, day=day)
        return next_date, next_date.strftime('%B %Y')

    @staticmethod
    def _build_recovery_breakdown_rows(advance, recoveries, company):
        """Single table combining actual recoveries with the expected future
        deduction schedule, walking every PayPeriod in order (not just the
        ones with a recovery on file) so the sequence stays intact. Once
        existing PayPeriod records run out, remaining periods are auto-named
        by advancing one month at a time rather than lumped into 'Unscheduled'.
        Unlike loans, advances are never skipped for a payroll run, so a past
        period either has a recovery on file or simply wasn't due yet
        (e.g. advance not approved at the time) — there is no skip tag."""
        rows = []
        running_balance = advance.advance_amount
        total_recovered = Decimal('0.00')
        total_due = Decimal('0.00')
        idx = 1

        recoveries_by_period = {r.pay_period_id: r for r in recoveries if r.pay_period_id}
        manual_recoveries = sorted((r for r in recoveries if not r.pay_period_id), key=lambda r: r.recovery_date)
        manual_idx = 0

        def flush_manual(up_to_date):
            nonlocal manual_idx, idx, running_balance, total_recovered, installments_consumed
            while manual_idx < len(manual_recoveries) and manual_recoveries[manual_idx].recovery_date <= up_to_date:
                recovery = manual_recoveries[manual_idx]
                running_balance -= recovery.amount_recovered
                if running_balance < 0:
                    running_balance = Decimal('0.00')
                total_recovered += recovery.amount_recovered
                installments_consumed += 1
                rows.append([
                    idx, 'Manual', format_value(recovery.recovery_date, 'date'),
                    format_value(recovery.amount_recovered, 'number'), format_value(running_balance, 'number'),
                ])
                idx += 1
                manual_idx += 1

        anchor_date = advance.recovery_start_period.start_date
        periods = list(PayPeriod.objects.filter(company=company, start_date__gte=anchor_date).order_by('start_date'))

        # A period counts as "past" if its start_date falls at or before the
        # latest period payroll has actually processed — not just by its own
        # payroll_processed_date, since unprocessed placeholder periods can
        # exist interleaved before real processing history and would
        # otherwise be mistaken for upcoming/due periods.
        processed_dates = [p.start_date for p in periods if p.payroll_processed_date]
        last_processed_date = max(processed_dates) if processed_dates else None

        installments_consumed = 0
        period_index = 0
        last_period_date = periods[-1].start_date if periods else anchor_date
        max_iterations = advance.recovery_installments + len(periods) + 12  # safety cap against unexpected loops
        iterations = 0

        while running_balance > 0 and installments_consumed < advance.recovery_installments and iterations < max_iterations:
            iterations += 1

            if period_index < len(periods):
                period = periods[period_index]
                period_index += 1
                period_name, period_date, is_virtual = period.period_name, period.start_date, False
            else:
                last_period_date, period_name = SalaryAdvanceReportDataBuilder._next_period_name(last_period_date)
                period_date, is_virtual = last_period_date, True

            flush_manual(period_date)

            recovery = None if is_virtual else recoveries_by_period.get(period.id)

            if recovery:
                running_balance -= recovery.amount_recovered
                if running_balance < 0:
                    running_balance = Decimal('0.00')
                total_recovered += recovery.amount_recovered
                installments_consumed += 1
                rows.append([
                    idx, period_name, format_value(recovery.recovery_date, 'date'),
                    format_value(recovery.amount_recovered, 'number'), format_value(running_balance, 'number'),
                ])
                idx += 1
                continue

            is_past = (not is_virtual) and last_processed_date is not None and period_date <= last_processed_date

            if is_past:
                # Past period, no recovery on file for this advance — it
                # wasn't due in this period (e.g. advance not yet approved,
                # or an unprocessed placeholder period); move on without
                # consuming an installment.
                continue

            due_amount = min(advance.installment_amount, running_balance)
            if due_amount <= 0:
                break
            running_balance -= due_amount
            if running_balance < 0:
                running_balance = Decimal('0.00')
            total_due += due_amount
            installments_consumed += 1
            rows.append([
                idx, period_name, 'Expected',
                f"{format_value(due_amount, 'number')} (Expected)",
                f"{format_value(running_balance, 'number')} (Expected)",
            ])
            idx += 1

        flush_manual(dt.max.date())

        totals_row = ['', 'Total', '', format_value(total_recovered + total_due, 'number'), ''] if rows else None
        return rows, totals_row

    @staticmethod
    def build_advance_detail_report(advance_id):
        advance = SalaryAdvance.objects.select_related(
            'employee', 'employee__employee_department', 'employee__employee_designation',
            'approved_by', 'created_by', 'recovery_start_period'
        ).get(pk=advance_id)
        company = advance.employee.employee_company

        recoveries = list(advance.recoveries.select_related('pay_period').order_by('recovery_date'))
        breakdown_rows, breakdown_totals = SalaryAdvanceReportDataBuilder._build_recovery_breakdown_rows(
            advance, recoveries, company
        )

        summary = [
            ('Employee', employee_label(advance.employee), 'text'),
            ('Department', advance.employee.employee_department.name if advance.employee.employee_department else 'N/A', 'text'),
            ('Designation', advance.employee.employee_designation.title if advance.employee.employee_designation else 'N/A', 'text'),
            ('Advance Amount', advance.advance_amount, 'number'),
            ('Advance Date', advance.advance_date, 'date'),
            ('Status', advance.get_status_display(), 'text'),
            ('Recovery Start Period', advance.recovery_start_period.period_name, 'text'),
            ('Total Installments', advance.recovery_installments, 'int'),
            ('Installment Amount', advance.installment_amount, 'number'),
            ('Total Recovered', advance.total_recovered, 'number'),
            ('Remaining Balance', advance.remaining_balance, 'number'),
            ('Approved By', safe_full_name(advance.approved_by) if advance.approved_by else 'N/A', 'text'),
            ('Created By', safe_full_name(advance.created_by) if advance.created_by else 'N/A', 'text'),
        ]
        if advance.reason:
            summary.append(('Reason', advance.reason, 'text'))
        if advance.remarks:
            summary.append(('Remarks', advance.remarks, 'text'))

        sections = []
        if breakdown_rows:
            sections.append({
                'type': 'table', 'header': 'Recovery Breakdown',
                'columns': SalaryAdvanceReportDataBuilder.RECOVERY_BREAKDOWN_COLUMNS,
                'rows': breakdown_rows, 'totals_row': breakdown_totals,
            })
        else:
            sections.append({
                'type': 'keyvalue', 'header': 'Recovery Breakdown',
                'items': [('Status', 'No recovery records and no future obligations for this advance.', 'text')],
            })

        return {
            'title': f'Advance Statement',
            'company': company,
            'summary': summary,
            'sections': sections,
            'filename': f'{advance.employee.employee_company.name}_{advance.employee.employee_full_name()}_Advance_Statement_{advance.id}.pdf',
        }

    @staticmethod
    def build_employee_advance_report(company_id, employee_id):
        employee = EmployeeBasicInformation.objects.select_related(
            'employee_company', 'employee_department', 'employee_designation'
        ).get(employee_id=employee_id, employee_company_id=company_id)

        advances = SalaryAdvance.objects.filter(employee=employee).select_related(
            'approved_by', 'created_by', 'recovery_start_period'
        ).prefetch_related('recoveries__pay_period').order_by('-advance_date')

        lifetime_taken = Decimal('0.00')
        lifetime_recovered = Decimal('0.00')
        lifetime_outstanding = Decimal('0.00')
        sections = []
        advance_count = 0

        for advance in advances:
            advance_count += 1
            if advance.status in DISBURSED_STATUSES:
                lifetime_taken += advance.advance_amount
                lifetime_recovered += advance.total_recovered
            if advance.status in (['PENDING'] + ACTIVE_STATUSES):
                lifetime_outstanding += advance.remaining_balance

            recoveries = sorted(advance.recoveries.all(), key=lambda r: r.recovery_date)
            breakdown_rows, breakdown_totals = SalaryAdvanceReportDataBuilder._build_recovery_breakdown_rows(
                advance, recoveries, employee.employee_company
            )

            section_header = (
                f"Advance #{advance.id} | Amount: {format_value(advance.advance_amount, 'number')} | "
                f"Status: {advance.get_status_display()}"
            )
            sections.append({
                'type': 'keyvalue', 'header': section_header,
                'items': [
                    ('Advance Date', advance.advance_date, 'date'),
                    ('Total Installments', advance.recovery_installments, 'int'),
                    ('Installment Amount', advance.installment_amount, 'number'),
                    ('Total Recovered', advance.total_recovered, 'number'),
                    ('Remaining Balance', advance.remaining_balance, 'number'),
                ],
            })
            if breakdown_rows:
                sections.append({
                    'type': 'table', 'header': 'Recovery Breakdown',
                    'columns': SalaryAdvanceReportDataBuilder.RECOVERY_BREAKDOWN_COLUMNS,
                    'rows': breakdown_rows, 'totals_row': breakdown_totals,
                })

        summary = [
            ('Employee', employee_label(employee), 'text'),
            ('Department', employee.employee_department.name if employee.employee_department else 'N/A', 'text'),
            ('Designation', employee.employee_designation.title if employee.employee_designation else 'N/A', 'text'),
            ('Total Advances', advance_count, 'int'),
            ('Lifetime Amount Taken', lifetime_taken, 'number'),
            ('Lifetime Amount Recovered', lifetime_recovered, 'number'),
            ('Lifetime Outstanding', lifetime_outstanding, 'number'),
        ]

        if not sections:
            sections.append({
                'type': 'keyvalue', 'header': None,
                'items': [('Status', 'This employee has no salary advance records.', 'text')],
            })

        return {
            'title': 'Employee Advance Report',
            'company': employee.employee_company,
            'summary': summary,
            'sections': sections,
            'filename': f'{employee.employee_company.name}_{employee.employee_full_name()}_Advance_Report_{employee_id}.pdf',
        }


# ---------------------------------------------------------------------------
# Public facade used by the viewset — wires the data builders to the PDF
# renderer and normalizes errors the same way LoanReportGenerator does.
# ---------------------------------------------------------------------------

class SalaryAdvanceReportGenerator:

    def __init__(self, request):
        self.request = request
        self.renderer = SalaryAdvanceReportPDFRenderer(request)
        self.excel_renderer = SalaryAdvanceReportExcelRenderer(request)

    def _render(self, report_data):
        return self.renderer.build_pdf_response(report_data)

    def _render_excel(self, report_data):
        return self.excel_renderer.build_excel_response(report_data)

    def generate_company_advance_report_pdf(self, company_id, start_date=None, end_date=None, status_filter=None):
        try:
            report_data = SalaryAdvanceReportDataBuilder.build_company_advance_report(
                company_id=company_id, start_date=start_date, end_date=end_date, status_filter=status_filter
            )
            return self._render(report_data)
        except ValidationError:
            raise
        except Exception as e:
            print(f"Error generating company advance report: {e}")
            print(traceback.format_exc())
            raise ValidationError(f"Failed to generate company advance report: {str(e)}")

    def generate_pay_period_advance_report_pdf(self, pay_period_id, company_id):
        try:
            report_data = SalaryAdvanceReportDataBuilder.build_pay_period_report(
                pay_period_id=pay_period_id, company_id=company_id
            )
            return self._render(report_data)
        except ValidationError:
            raise
        except Exception as e:
            print(f"Error generating pay period advance report: {e}")
            print(traceback.format_exc())
            raise ValidationError(f"Failed to generate pay period advance report: {str(e)}")

    def generate_advance_detail_report_pdf(self, advance_id):
        try:
            advance = SalaryAdvance.objects.select_related(
                'employee', 'employee__employee_department', 'employee__employee_designation',
                'approved_by', 'created_by', 'recovery_start_period'
            ).get(pk=advance_id)
            PrivateUserData.can_action(self.request,advance.employee.employee_company.pk)
            report_data = SalaryAdvanceReportDataBuilder.build_advance_detail_report(advance_id=advance_id)
            return self._render(report_data)
        except ValidationError:
            raise
        except Exception as e:
            print(f"Error generating advance detail report: {e}")
            print(traceback.format_exc())
            raise ValidationError(f"Failed to generate advance detail report: {str(e)}")

    def generate_employee_advance_report_pdf(self, company_id, employee_id):
        try:
            report_data = SalaryAdvanceReportDataBuilder.build_employee_advance_report(
                company_id=company_id, employee_id=employee_id
            )
            return self._render(report_data)
        except ValidationError:
            raise
        except Exception as e:
            print(f"Error generating employee advance report: {e}")
            print(traceback.format_exc())
            raise ValidationError(f"Failed to generate employee advance report: {str(e)}")

    def generate_company_advance_report_excel(self, company_id, start_date=None, end_date=None, status_filter=None):
        try:
            report_data = SalaryAdvanceReportDataBuilder.build_company_advance_report(
                company_id=company_id, start_date=start_date, end_date=end_date, status_filter=status_filter
            )
            return self._render_excel(report_data)
        except ValidationError:
            raise
        except Exception as e:
            print(f"Error generating company advance report: {e}")
            print(traceback.format_exc())
            raise ValidationError(f"Failed to generate company advance report: {str(e)}")

    def generate_pay_period_advance_report_excel(self, pay_period_id, company_id):
        try:
            report_data = SalaryAdvanceReportDataBuilder.build_pay_period_report(
                pay_period_id=pay_period_id, company_id=company_id
            )
            return self._render_excel(report_data)
        except ValidationError:
            raise
        except Exception as e:
            print(f"Error generating pay period advance report: {e}")
            print(traceback.format_exc())
            raise ValidationError(f"Failed to generate pay period advance report: {str(e)}")

    def generate_advance_detail_report_excel(self, advance_id):
        try:
            advance = SalaryAdvance.objects.select_related(
                'employee', 'employee__employee_department', 'employee__employee_designation',
                'approved_by', 'created_by', 'recovery_start_period'
            ).get(pk=advance_id)
            PrivateUserData.can_action(self.request,advance.employee.employee_company.pk)
            report_data = SalaryAdvanceReportDataBuilder.build_advance_detail_report(advance_id=advance_id)
            return self._render_excel(report_data)
        except ValidationError:
            raise
        except Exception as e:
            print(f"Error generating advance detail report: {e}")
            print(traceback.format_exc())
            raise ValidationError(f"Failed to generate advance detail report: {str(e)}")

    def generate_employee_advance_report_excel(self, company_id, employee_id):
        try:
            report_data = SalaryAdvanceReportDataBuilder.build_employee_advance_report(
                company_id=company_id, employee_id=employee_id
            )
            return self._render_excel(report_data)
        except ValidationError:
            raise
        except Exception as e:
            print(f"Error generating employee advance report: {e}")
            print(traceback.format_exc())
            raise ValidationError(f"Failed to generate employee advance report: {str(e)}")
