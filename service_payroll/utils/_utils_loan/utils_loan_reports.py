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

from ...models import EmployeeLoan, LoanRepayment, PayPeriod, EmployeeBasicInformation
from business_company.models import Company
from system_manager.utils.numbered_canvas import NumberedCanvas
from .utils_loan_statistics import EmployeeLoanStatistics, DISBURSED_STATUSES, ACTIVE_STATUSES
from system_manager.utils.private_user_data import PrivateUserData
FONT_PATH = os.path.join(settings.BASE_DIR, 'utils', 'fonts', 'Kalpurush.ttf')
if 'BanglaFont' not in pdfmetrics.getRegisteredFontNames():
    pdfmetrics.registerFont(TTFont('BanglaFont', FONT_PATH))


# ---------------------------------------------------------------------------
# Formatting helpers — shared by the PDF renderer below. Kept as free
# functions (not tied to reportlab) so a future Excel writer can reuse the
# same `report_data` structures produced by LoanReportDataBuilder and decide
# its own cell formatting/number_format from the same `fmt` hints.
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
# NEXORA report design (see service_leave_management/report_generators/
# generate_leave_summary.py). This renderer is generic: it consumes a plain
# `report_data` dict (title, company, summary key/values, and a list of
# sections that are either 'keyvalue' or 'table' blocks) so the same data
# structures built by LoanReportDataBuilder can later be handed to an Excel
# writer without touching the data-building code.
# ---------------------------------------------------------------------------

class LoanReportPDFRenderer:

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
# LoanReportPDFRenderer (title, company, summary, sections), one sheet per
# report with a title row, a key/value summary block, and a styled table per
# section.
# ---------------------------------------------------------------------------

class LoanReportExcelRenderer:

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
# ---------------------------------------------------------------------------

class LoanReportDataBuilder:

    COMPANY_LOAN_COLUMNS = [
        ('S/N', 0.35, 'center', 'text'),
        ('Employee ID', 0.7, 'center', 'text'),
        ('Employee Name', 1.15, 'left', 'text'),
        ('Loan Type', 0.9, 'left', 'text'),
        ('Loan Amount', 0.8, 'right', 'number'),
        ('Interest Rate', 0.6, 'center', 'percent'),
        ('Loan Date', 0.65, 'center', 'date'),
        ('Installment Amt', 0.75, 'right', 'number'),
        ('Total Inst.', 0.5, 'center', 'int'),
        ('Inst. Remaining', 0.65, 'center', 'int'),
        ('Total Collection Amount', 0.8, 'right', 'number'),
        ('Remaining Balance', 0.9, 'right', 'number'),
        ('Status', 0.65, 'center', 'text'),
    ]

    @staticmethod
    def build_company_loan_report(company_id, start_date=None, end_date=None, status_filter=None):
        company = Company.objects.get(pk=company_id)

        loans_qs = EmployeeLoan.objects.filter(
            employee__employee_company_id=company_id
        ).select_related(
            'employee', 'employee__employee_department', 'employee__employee_designation', 'loan_type'
        ).annotate(repayments_count=Count('repayments'))

        if start_date:
            loans_qs = loans_qs.filter(loan_date__gte=start_date)
        if end_date:
            loans_qs = loans_qs.filter(loan_date__lte=end_date)
        if status_filter:
            loans_qs = loans_qs.filter(status=status_filter)

        loans = list(loans_qs.order_by('employee__employee_id', '-loan_date'))

        rows = []
        total_loan_amount = Decimal('0.00')
        total_paid = Decimal('0.00')
        total_remaining = Decimal('0.00')

        for idx, loan in enumerate(loans, start=1):
            installments_remaining = max(loan.total_installments - loan.repayments_count, 0)
            total_loan_amount += loan.loan_amount
            total_paid += loan.total_paid
            total_remaining += loan.remaining_balance
            rows.append([
                idx, loan.employee.employee_id, safe_full_name(loan.employee),
                loan.loan_type.loan_name, loan.loan_amount, loan.interest_rate,
                loan.loan_date, loan.installment_amount, loan.total_installments,
                installments_remaining, loan.total_paid, loan.remaining_balance,
                loan.get_status_display(),
            ])

        totals_row = ['', '', 'Total', '', total_loan_amount, '', '', '', '', '', total_paid, total_remaining, '']

        summary = [
            ('Company', company.name, 'text'),
            ('Period', period_label(start_date, end_date), 'text'),
            ('Status Filter', status_filter or 'All', 'text'),
            ('Total Loans', len(loans), 'int'),
            ('Total Loan Amount Paid', total_loan_amount, 'number'),
            ('Total Collection Amount', total_paid, 'number'),
            ('Total Remaining Balance', total_remaining, 'number'),
        ]

        filename_date = f"{start_date or 'all'}_to_{end_date or 'all'}"

        return {
            'title': 'Company Loan Report',
            'company': company,
            'summary': summary,
            'sections': [
                {'type': 'table', 'header': None, 'columns': LoanReportDataBuilder.COMPANY_LOAN_COLUMNS,
                 'rows': rows, 'totals_row': totals_row},
            ],
            'filename': f'{company.name}_Loan_Report_{filename_date}.pdf',
        }

    PAY_PERIOD_COLUMNS = [
        ('S/N', 0.35, 'center', 'text'),
        ('Employee ID', 0.75, 'center', 'text'),
        ('Employee Name', 1.2, 'left', 'text'),
        ('Loan Type', 1.0, 'left', 'text'),
        ('Installment Amount', 0.85, 'right', 'number'),
        ('Loan Status', 0.75, 'center', 'text'),
        ('Balance Before Period', 1.0, 'right', 'number'),
        ('Amount This Period', 0.95, 'right', 'number'),
        ('Balance After Period', 1.0, 'right', 'number'),
        ('Skipped', 0.55, 'center', 'text'),
        ('Remarks', 1.3, 'left', 'text'),
    ]

    @staticmethod
    def build_pay_period_report(pay_period_id,company_id):
        period = PayPeriod.objects.select_related('company').get(company__id=company_id,pk=pay_period_id)
        company = period.company
        is_processed = period.payroll_processed_date is not None

        payroll_run = EmployeeLoanStatistics._get_payroll_run(company, period)
        skipped_ids = EmployeeLoanStatistics._skipped_employee_ids(payroll_run)

        entries = []
        skipped_count = 0
        skipped_amount = Decimal('0.00')

        if is_processed:
            repayments = LoanRepayment.objects.filter(pay_period=period).select_related(
                'loan__employee', 'loan__loan_type'
            ).order_by('loan__employee__employee_id')

            covered_loan_ids = set()
            for repayment in repayments:
                loan = repayment.loan
                covered_loan_ids.add(loan.id)
                balance_before = loan.remaining_balance + repayment.amount_paid
                entries.append([
                    loan.employee.employee_id, safe_full_name(loan.employee), loan.loan_type.loan_name,
                    loan.installment_amount, loan.get_status_display(), balance_before, repayment.amount_paid,
                    loan.remaining_balance, 'No', '',
                ])

            if skipped_ids:
                skipped_loans = EmployeeLoan.objects.filter(
                    employee_id__in=skipped_ids, employee__employee_company=company
                ).exclude(id__in=covered_loan_ids).select_related('employee', 'loan_type')

                for loan in skipped_loans:
                    would_be_due = min(loan.installment_amount, loan.remaining_balance)
                    skipped_count += 1
                    skipped_amount += would_be_due
                    entries.append([
                        loan.employee.employee_id, safe_full_name(loan.employee), loan.loan_type.loan_name,
                        loan.installment_amount, loan.get_status_display(), loan.remaining_balance, Decimal('0.00'),
                        loan.remaining_balance, 'Yes', f''
                        # loan.remaining_balance, 'Yes', f'Skipped (if deducted, final balance would be {format_value(would_be_due, "number")})',
                    ])
        else:
            active_loans = EmployeeLoan.objects.filter(
                employee__employee_company=company, status__in=ACTIVE_STATUSES, remaining_balance__gt=0
            ).select_related('employee', 'loan_type')

            for loan in active_loans:
                if loan.employee_id in skipped_ids:
                    would_be_due = min(loan.installment_amount, loan.remaining_balance)
                    skipped_count += 1
                    skipped_amount += would_be_due
                    entries.append([
                        loan.employee.employee_id, safe_full_name(loan.employee), loan.loan_type.loan_name,
                        loan.installment_amount, loan.get_status_display(), loan.remaining_balance, Decimal('0.00'),
                        loan.remaining_balance, 'Yes', f''
                        #loan.remaining_balance, 'Yes', f'Skipped (if deducted, final balance would be {format_value(would_be_due, "number")})',
                    ])
                    continue

                breakdown = EmployeeLoanStatistics.compute_loan_breakdown(loan, period, payroll_run=payroll_run)
                due_amount = breakdown['current_period']['due_amount']
                if due_amount <= 0:
                    continue

                balance_before = loan.remaining_balance
                balance_after = balance_before - due_amount
                entries.append([
                    loan.employee.employee_id, safe_full_name(loan.employee), loan.loan_type.loan_name,
                    loan.installment_amount, loan.get_status_display(), balance_before, due_amount,
                    balance_after, 'No', '',
                ])

        rows = []
        total_before = total_during = total_after = Decimal('0.00')
        for idx, entry in enumerate(entries, start=1):
            total_before += entry[5]
            total_during += entry[6]
            total_after += entry[7]
            rows.append([idx] + entry)

        totals_row = ['', '', 'Total', '', '', '', total_before, total_during, total_after, '', '']

        summary = [
            ('Pay Period', period.period_name, 'text'),
            ('Period Dates', period_label(period.start_date, period.end_date), 'text'),
            ('Status', 'Processed' if is_processed else 'Pending', 'text'),
            ('Total Employees', len(rows), 'int'),
            ('Total Balance Before', total_before, 'number'),
            ('Total Amount This Period', total_during, 'number'),
            ('Total Balance After', total_after, 'number'),
        ]
        if skipped_count:
            summary.append(('Skipped Loans', skipped_count, 'int'))
            summary.append(('Skipped Amount', skipped_amount, 'number'))

        return {
            'title': 'Pay Period Loan Summary',
            'company': company,
            'summary': summary,
            'sections': [
                {'type': 'table', 'header': None, 'columns': LoanReportDataBuilder.PAY_PERIOD_COLUMNS,
                 'rows': rows, 'totals_row': totals_row},
            ],
            'filename': f'{company.name}_Pay_Period_Loan_Report_{pay_period_id}.pdf',
        }

    REPAYMENT_BREAKDOWN_COLUMNS = [
        ('S/N', 0.4, 'center', 'text'),
        ('Pay Period', 1.5, 'left', 'text'),
        ('Repayment Date', 1.0, 'center', 'text'),
        ('Amount Paid', 1.2, 'right', 'text'),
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
    def _build_repayment_breakdown_rows(loan, repayments, company):
        """Single table combining actual repayments with the expected future
        deduction schedule, walking every PayPeriod in order (not just the
        ones with a repayment on file) so periods the loan was skipped in
        show up explicitly instead of leaving a silent gap. Once existing
        PayPeriod records run out, remaining periods are auto-named by
        advancing one month at a time rather than lumped into 'Unscheduled'."""
        rows = []
        running_balance = loan.loan_amount
        total_paid = Decimal('0.00')
        total_due = Decimal('0.00')
        idx = 1

        repayments_by_period = {r.pay_period_id: r for r in repayments if r.pay_period_id}
        manual_repayments = sorted((r for r in repayments if not r.pay_period_id), key=lambda r: r.repayment_date)
        manual_idx = 0

        def flush_manual(up_to_date):
            nonlocal manual_idx, idx, running_balance, total_paid, installments_consumed
            while manual_idx < len(manual_repayments) and manual_repayments[manual_idx].repayment_date <= up_to_date:
                repayment = manual_repayments[manual_idx]
                running_balance -= repayment.amount_paid
                if running_balance < 0:
                    running_balance = Decimal('0.00')
                total_paid += repayment.amount_paid
                installments_consumed += 1
                rows.append([
                    idx, 'Manual', format_value(repayment.repayment_date, 'date'),
                    format_value(repayment.amount_paid, 'number'), format_value(running_balance, 'number'),
                ])
                idx += 1
                manual_idx += 1

        anchor_date = loan.repayment_start_date or loan.loan_date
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
        max_iterations = loan.total_installments + len(periods) + 12  # safety cap against unexpected loops
        iterations = 0

        while running_balance > 0 and installments_consumed < loan.total_installments and iterations < max_iterations:
            iterations += 1

            if period_index < len(periods):
                period = periods[period_index]
                period_index += 1
                period_name, period_date, is_virtual = period.period_name, period.start_date, False
            else:
                last_period_date, period_name = LoanReportDataBuilder._next_period_name(last_period_date)
                period_date, is_virtual = last_period_date, True

            flush_manual(period_date)

            repayment = None if is_virtual else repayments_by_period.get(period.id)

            if repayment:
                running_balance -= repayment.amount_paid
                if running_balance < 0:
                    running_balance = Decimal('0.00')
                total_paid += repayment.amount_paid
                installments_consumed += 1
                rows.append([
                    idx, period_name, format_value(repayment.repayment_date, 'date'),
                    format_value(repayment.amount_paid, 'number'), format_value(running_balance, 'number'),
                ])
                idx += 1
                continue

            payroll_run = None if is_virtual else EmployeeLoanStatistics._get_payroll_run(company, period)
            skipped_ids = EmployeeLoanStatistics._skipped_employee_ids(payroll_run) if payroll_run else set()
            is_skipped = loan.employee_id in skipped_ids
            is_past = (not is_virtual) and last_processed_date is not None and period_date <= last_processed_date

            if is_skipped:
                tag = 'Skipped' if is_past else 'Expected Skip'
                rows.append([
                    idx, period_name, tag,
                    f"{format_value(Decimal('0.00'), 'number')} ({tag})",
                    f"{format_value(running_balance, 'number')} ({tag})",
                ])
                idx += 1
                continue

            if is_past:
                # Past period, not skipped, but no repayment on file for this
                # loan — it wasn't due in this period (e.g. loan not yet
                # approved, or an unprocessed placeholder period); move on
                # without consuming an installment.
                continue

            due_amount = min(loan.installment_amount, running_balance)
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

        totals_row = ['', 'Total', '', format_value(total_paid + total_due, 'number'), ''] if rows else None
        return rows, totals_row

    @staticmethod
    def build_loan_detail_report(loan_id):
        loan = EmployeeLoan.objects.select_related(
            'employee', 'employee__employee_department', 'employee__employee_designation',
            'loan_type', 'approved_by', 'created_by'
        ).get(pk=loan_id)
        company = loan.employee.employee_company

        repayments = list(loan.repayments.select_related('pay_period').order_by('repayment_date'))
        breakdown_rows, breakdown_totals = LoanReportDataBuilder._build_repayment_breakdown_rows(
            loan, repayments, company
        )

        summary = [
            ('Employee', employee_label(loan.employee), 'text'),
            ('Department', loan.employee.employee_department.name if loan.employee.employee_department else 'N/A', 'text'),
            ('Designation', loan.employee.employee_designation.title if loan.employee.employee_designation else 'N/A', 'text'),
            ('Loan Type', loan.loan_type.loan_name, 'text'),
            ('Loan Amount', loan.loan_amount, 'number'),
            ('Interest Rate', loan.interest_rate, 'percent'),
            ('Loan Date', loan.loan_date, 'date'),
            ('Status', loan.get_status_display(), 'text'),
            ('Total Installments', loan.total_installments, 'int'),
            ('Installment Amount', loan.installment_amount, 'number'),
            ('Total Paid', loan.total_paid, 'number'),
            ('Remaining Balance', loan.remaining_balance, 'number'),
            ('Approved By', safe_full_name(loan.approved_by) if loan.approved_by else 'N/A', 'text'),
            ('Created By', safe_full_name(loan.created_by) if loan.created_by else 'N/A', 'text'),
        ]
        if loan.remarks:
            summary.append(('Remarks', loan.remarks, 'text'))

        sections = []
        if breakdown_rows:
            sections.append({
                'type': 'table', 'header': 'Repayment Breakdown',
                'columns': LoanReportDataBuilder.REPAYMENT_BREAKDOWN_COLUMNS,
                'rows': breakdown_rows, 'totals_row': breakdown_totals,
            })
        else:
            sections.append({
                'type': 'keyvalue', 'header': 'Repayment Breakdown',
                'items': [('Status', 'No repayment records and no future obligations for this loan.', 'text')],
            })

        return {
            'title': f'Loan Statement',
            'company': company,
            'summary': summary,
            'sections': sections,
            'filename': f'{loan.employee.employee_full_name()}_Loan_Statement.pdf',
        }

    @staticmethod
    def build_employee_loan_report(company_id, employee_id):
        employee = EmployeeBasicInformation.objects.select_related(
            'employee_company', 'employee_department', 'employee_designation'
        ).get(employee_id=employee_id, employee_company_id=company_id)

        loans = EmployeeLoan.objects.filter(employee=employee).select_related(
            'loan_type', 'approved_by', 'created_by'
        ).prefetch_related('repayments__pay_period').order_by('-loan_date')

        lifetime_taken = Decimal('0.00')
        lifetime_recovered = Decimal('0.00')
        lifetime_outstanding = Decimal('0.00')
        sections = []
        loan_count = 0

        for loan in loans:
            loan_count += 1
            if loan.status in DISBURSED_STATUSES:
                lifetime_taken += loan.loan_amount
                lifetime_recovered += loan.total_paid
            if loan.status in (['PENDING'] + ACTIVE_STATUSES):
                lifetime_outstanding += loan.remaining_balance

            repayments = sorted(loan.repayments.all(), key=lambda r: r.repayment_date)
            breakdown_rows, breakdown_totals = LoanReportDataBuilder._build_repayment_breakdown_rows(
                loan, repayments, employee.employee_company
            )

            section_header = (
                f"Loan #{loan.id} - {loan.loan_type.loan_name} | Amount: "
                f"{format_value(loan.loan_amount, 'number')} | Status: {loan.get_status_display()}"
            )
            sections.append({
                'type': 'keyvalue', 'header': section_header,
                'items': [
                    ('Loan Date', loan.loan_date, 'date'),
                    ('Interest Rate', loan.interest_rate, 'percent'),
                    ('Total Installments', loan.total_installments, 'int'),
                    ('Installment Amount', loan.installment_amount, 'number'),
                    ('Total Paid', loan.total_paid, 'number'),
                    ('Remaining Balance', loan.remaining_balance, 'number'),
                ],
            })
            if breakdown_rows:
                sections.append({
                    'type': 'table', 'header': 'Repayment Breakdown',
                    'columns': LoanReportDataBuilder.REPAYMENT_BREAKDOWN_COLUMNS,
                    'rows': breakdown_rows, 'totals_row': breakdown_totals,
                })

        summary = [
            ('Employee', employee_label(employee), 'text'),
            ('Department', employee.employee_department.name if employee.employee_department else 'N/A', 'text'),
            ('Designation', employee.employee_designation.title if employee.employee_designation else 'N/A', 'text'),
            ('Total Loans', loan_count, 'int'),
            ('Lifetime Amount Taken', lifetime_taken, 'number'),
            ('Lifetime Amount Recovered', lifetime_recovered, 'number'),
            ('Lifetime Outstanding', lifetime_outstanding, 'number'),
        ]

        if not sections:
            sections.append({
                'type': 'keyvalue', 'header': None,
                'items': [('Status', 'This employee has no loan records.', 'text')],
            })

        return {
            'title': 'Employee Loan Report',
            'company': employee.employee_company,
            'summary': summary,
            'sections': sections,
            'filename': f'{employee.employee_company.name}_{employee.employee_full_name()}_Report_{employee_id}.pdf',
        }


# ---------------------------------------------------------------------------
# Public facade used by the viewset — wires the data builders to the PDF
# renderer and normalizes errors the same way generate_leave_summary_pdf does.
# ---------------------------------------------------------------------------

class LoanReportGenerator:

    def __init__(self, request):
        self.request = request
        self.renderer = LoanReportPDFRenderer(request)
        self.excel_renderer = LoanReportExcelRenderer(request)

    def _render(self, report_data):
        return self.renderer.build_pdf_response(report_data)

    def _render_excel(self, report_data):
        return self.excel_renderer.build_excel_response(report_data)

    def generate_company_loan_report_pdf(self, company_id, start_date=None, end_date=None, status_filter=None):
        try:
            report_data = LoanReportDataBuilder.build_company_loan_report(
                company_id=company_id, start_date=start_date, end_date=end_date, status_filter=status_filter
            )
            return self._render(report_data)
        except ValidationError:
            raise
        except Exception as e:
            print(f"Error generating company loan report: {e}")
            print(traceback.format_exc())
            raise ValidationError(f"Failed to generate company loan report: {str(e)}")

    def generate_pay_period_report_pdf(self, pay_period_id,company_id):
        try:
            report_data = LoanReportDataBuilder.build_pay_period_report(pay_period_id=pay_period_id,company_id=company_id)
            return self._render(report_data)
        except ValidationError:
            raise
        except Exception as e:
            print(f"Error generating pay period loan report: {e}")
            print(traceback.format_exc())
            raise ValidationError(f"Failed to generate pay period loan report: {str(e)}")

    def generate_loan_detail_report_pdf(self, loan_id):
        try:
            loan = EmployeeLoan.objects.select_related(
                'employee', 'employee__employee_department', 'employee__employee_designation',
                'loan_type', 'approved_by', 'created_by'
            ).get(pk=loan_id)
            PrivateUserData.can_action(self.request,loan.employee.employee_company.pk)
            report_data = LoanReportDataBuilder.build_loan_detail_report(loan_id=loan_id)
            return self._render(report_data)
        except ValidationError:
            raise
        except Exception as e:
            print(f"Error generating loan detail report: {e}")
            print(traceback.format_exc())
            raise ValidationError(f"Failed to generate loan detail report: {str(e)}")

    def generate_employee_loan_report_pdf(self, company_id, employee_id):
        try:
            report_data = LoanReportDataBuilder.build_employee_loan_report(
                company_id=company_id, employee_id=employee_id
            )
            return self._render(report_data)
        except ValidationError:
            raise
        except Exception as e:
            print(f"Error generating employee loan report: {e}")
            print(traceback.format_exc())
            raise ValidationError(f"Failed to generate employee loan report: {str(e)}")

    def generate_company_loan_report_excel(self, company_id, start_date=None, end_date=None, status_filter=None):
        try:
            report_data = LoanReportDataBuilder.build_company_loan_report(
                company_id=company_id, start_date=start_date, end_date=end_date, status_filter=status_filter
            )
            return self._render_excel(report_data)
        except ValidationError:
            raise
        except Exception as e:
            print(f"Error generating company loan report: {e}")
            print(traceback.format_exc())
            raise ValidationError(f"Failed to generate company loan report: {str(e)}")

    def generate_pay_period_report_excel(self, pay_period_id, company_id):
        try:
            report_data = LoanReportDataBuilder.build_pay_period_report(pay_period_id=pay_period_id, company_id=company_id)
            return self._render_excel(report_data)
        except ValidationError:
            raise
        except Exception as e:
            print(f"Error generating pay period loan report: {e}")
            print(traceback.format_exc())
            raise ValidationError(f"Failed to generate pay period loan report: {str(e)}")

    def generate_loan_detail_report_excel(self, loan_id):
        try:
            loan = EmployeeLoan.objects.select_related(
                'employee', 'employee__employee_department', 'employee__employee_designation',
                'loan_type', 'approved_by', 'created_by'
            ).get(pk=loan_id)
            PrivateUserData.can_action(self.request,loan.employee.employee_company.pk)
            report_data = LoanReportDataBuilder.build_loan_detail_report(loan_id=loan_id)
            return self._render_excel(report_data)
        except ValidationError:
            raise
        except Exception as e:
            print(f"Error generating loan detail report: {e}")
            print(traceback.format_exc())
            raise ValidationError(f"Failed to generate loan detail report: {str(e)}")

    def generate_employee_loan_report_excel(self, company_id, employee_id):
        try:
            report_data = LoanReportDataBuilder.build_employee_loan_report(
                company_id=company_id, employee_id=employee_id
            )
            return self._render_excel(report_data)
        except ValidationError:
            raise
        except Exception as e:
            print(f"Error generating employee loan report: {e}")
            print(traceback.format_exc())
            raise ValidationError(f"Failed to generate employee loan report: {str(e)}")
