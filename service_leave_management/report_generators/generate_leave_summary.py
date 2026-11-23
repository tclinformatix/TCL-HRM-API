import os
import io
import traceback
from datetime import date
from typing import Dict, List, Optional
from django.http import HttpResponse
from django.core.exceptions import ValidationError
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4, landscape
from reportlab.lib.units import inch
from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
from reportlab.lib.enums import TA_LEFT, TA_CENTER
from reportlab.platypus import (
    SimpleDocTemplate, Paragraph, Spacer, Table, TableStyle,
    Image
)

from ..models import LeaveRequest, LeaveRequestApproval
from employee.models import EmployeeBasicInformation
from business_company.models import Company
from django.conf import settings
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.pdfbase import pdfmetrics
from system_manager.utils.numbered_canvas import NumberedCanvas
from utils.storage_helpers import read_field_file

FONT_PATH = os.path.join(settings.BASE_DIR, 'utils', 'fonts', 'Kalpurush.ttf')
pdfmetrics.registerFont(TTFont('BanglaFont', FONT_PATH))


class LeaveSummaryPDFGenerator:
    """PDF generator for leave summary — header/footer, colors and table style
    follow the shared NEXORA report design (see requisition_management reports
    in the ERP project, header/footer via system_manager.utils.numbered_canvas)."""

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
            'Title',
            parent=self.styles['Heading1'],
            fontSize=14,
            alignment=TA_CENTER,
            spaceAfter=2,
            wordWrap='CJK'
        )
        self.subtitle_style = ParagraphStyle(
            'Subtitle',
            parent=self.styles['Normal'],
            fontSize=10,
            alignment=TA_CENTER,
            spaceAfter=8,
            wordWrap='CJK'
        )
        self.company_header_style = ParagraphStyle(
            'CompanyHeader',
            parent=self.styles['Normal'],
            fontSize=12,
            alignment=TA_CENTER,
            fontName='Helvetica-Bold',
        )
        self.section_header_style = ParagraphStyle(
            'SectionHeader',
            parent=self.styles['Normal'],
            fontSize=9,
            fontName='Helvetica-Bold',
            textColor=colors.black,
            leading=12,
            wordWrap='CJK'
        )
        self.stat_key_style = ParagraphStyle(
            'StatKey',
            parent=self.styles['Normal'],
            fontSize=8,
            fontName='Helvetica-Bold',
            alignment=TA_LEFT,
            wordWrap='CJK',
            leading=10
        )
        self.stat_value_style = ParagraphStyle(
            'StatValue',
            parent=self.styles['Normal'],
            fontSize=8,
            alignment=TA_LEFT,
            wordWrap='CJK',
            leading=10
        )
        self.table_header_style = ParagraphStyle(
            'TableHeader',
            parent=self.styles['Normal'],
            fontSize=7,
            fontName='Helvetica-Bold',
            alignment=TA_CENTER,
            textColor=colors.black,
            wordWrap='CJK',
            leading=9
        )
        # Bangla-capable body font — employee names/reasons may contain Bangla text.
        self.table_cell_style = ParagraphStyle(
            'BanglaCell',
            parent=self.styles['Normal'],
            fontSize=7,
            fontName='BanglaFont',
            alignment=TA_CENTER,
            wordWrap='CJK',
            leading=9
        )
        self.table_cell_style_left = ParagraphStyle(
            'BanglaCellLeft', parent=self.table_cell_style, alignment=TA_LEFT
        )

    def _get_available_width(self):
        return self.PAGE_WIDTH - 2 * self.MARGIN

    def _get_company_logo(self, company: Company) -> Optional[Image]:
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

    def _build_header_element(self, company: Company):
        elements = []
        company_logo = self._get_company_logo(company)
        nexora_logo = NumberedCanvas.get_nexora_logo()
        company_name = Paragraph(
            f"<b>{company.name.upper()}</b>" if company else '',
            self.company_header_style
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

        title_para = Paragraph("Leave Request Summary", self.title_style)
        elements.append(title_para)

        return elements

    def _build_section_header_table(self, text):
        available_width = self._get_available_width()
        header_table = Table(
            [[Paragraph(text, self.section_header_style)]],
            colWidths=[available_width]
        )
        header_table.setStyle(TableStyle([
            ('BACKGROUND', (0, 0), (-1, -1), self.HEADER_BG_COLOR),
            ('LEFTPADDING', (0, 0), (-1, -1), 6),
            ('RIGHTPADDING', (0, 0), (-1, -1), 6),
            ('TOPPADDING', (0, 0), (-1, -1), 4),
            ('BOTTOMPADDING', (0, 0), (-1, -1), 4),
        ]))
        return header_table

    def _build_summary_stats(self, leave_requests, date_subtitle, company):
        """Statistics/summary shown as the header table in place of a record-info
        table (this report lists many requests, not a single record)."""
        total = len(leave_requests)
        status_counts = {'Pending': 0, 'Approved': 0, 'Rejected': 0, 'Cancelled': 0}
        total_days = 0
        for leave_request in leave_requests:
            status_counts[leave_request.status] = status_counts.get(leave_request.status, 0) + 1
            total_days += leave_request.leave_days or 0

        return {
            'company': company.name if company else 'All Companies',
            'period': date_subtitle,
            'total_requests': total,
            'total_leave_days': total_days,
            'pending': status_counts.get('Pending', 0),
            'approved': status_counts.get('Approved', 0),
            'rejected': status_counts.get('Rejected', 0),
            'cancelled': status_counts.get('Cancelled', 0),
        }

    def _build_summary_table_element(self, stats):
        elements = [self._build_section_header_table('Summary'), Spacer(1, 0.05 * inch)]

        available_width = self._get_available_width()
        col_w = available_width / 4

        labels = [
            ('company', 'Company'), ('period', 'Period'),
            ('total_requests', 'Total Requests'), ('total_leave_days', 'Total Leave Days'),
            ('pending', 'Pending'), ('approved', 'Approved'),
            ('rejected', 'Rejected'), ('cancelled', 'Cancelled'),
        ]

        table_data = []
        for i in range(0, len(labels), 2):
            key1, label1 = labels[i]
            key2, label2 = labels[i + 1]
            table_data.append([
                Paragraph(f'{label1}:', self.stat_key_style),
                Paragraph(str(stats.get(key1, '')), self.stat_value_style),
                Paragraph(f'{label2}:', self.stat_key_style),
                Paragraph(str(stats.get(key2, '')), self.stat_value_style),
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

    def _get_employee_info(self, employee) -> Dict[str, str]:
        try:
            basic_info = EmployeeBasicInformation.objects.get(employee_id=employee)
        except Exception:
            basic_info = None

        return {
            'name': employee.employee_full_name() or 'N/A',
            'employee_id': employee.employee_id or 'N/A',
            'department': basic_info.employee_department.name if basic_info and basic_info.employee_department else 'N/A',
            'designation': basic_info.employee_designation.title if basic_info and basic_info.employee_designation else 'N/A',
            'location': basic_info.employee_working_location.name if basic_info and basic_info.employee_working_location else 'N/A'
        }

    def _get_last_leave_info(self, leave_request: LeaveRequest) -> str:
        try:
            last_leave = LeaveRequest.objects.filter(
                employee=leave_request.employee,
                status='Approved'
            ).exclude(
                id=leave_request.id
            ).order_by('-leave_end_date').first()

            if last_leave:
                # The module's own day count, matching the Days column in this table;
                # the calendar span differs whenever the policy excludes non-working days.
                last_leave_days = last_leave.leave_days or 0
                return f"{last_leave.leave_start_date.strftime('%d/%m/%y')}-{last_leave.leave_end_date.strftime('%d/%m/%y')} ({last_leave_days}d)"
            return "N/A"
        except Exception:
            return "N/A"

    def _get_signatory_approvals(self, leave_request: LeaveRequest) -> str:
        try:
            approvals = LeaveRequestApproval.objects.filter(
                leave_request=leave_request,
                action_taker=True
            ).exclude(
                status__in=['Pending', 'Bypassed']
            ).select_related(
                'signatory_layer',
                'signatory_employee',
                'department_lead',
                'line_manager'
            ).order_by('signatory_layer__signatory_layer')

            if not approvals.exists():
                return f"<b>Status:</b> {leave_request.status}"

            approval_list = []
            layer_groups = {}
            for approval in approvals:
                if approval.line_manager:
                    layer_key = 'Line Manager'
                elif approval.department_lead:
                    layer_key = 'Department Head'
                elif approval.signatory_layer:
                    layer_key = f"Layer {approval.signatory_layer.signatory_layer}"
                else:
                    layer_key = 'Unknown'

                if layer_key not in layer_groups:
                    layer_groups[layer_key] = []
                layer_groups[layer_key].append(approval)

            for layer_name, layer_approvals in layer_groups.items():
                action_taker = layer_approvals[0]

                if action_taker.line_manager:
                    approver_name = action_taker.line_manager.employee_full_name()
                elif action_taker.department_lead:
                    approver_name = action_taker.department_lead.employee_full_name()
                elif action_taker.signatory_employee:
                    approver_name = action_taker.signatory_employee.employee_full_name()
                else:
                    approver_name = "Unknown"

                approval_list.append(f"{layer_name} - {approver_name}: {action_taker.status}")

            return "<br/>".join(approval_list) if approval_list else f"<b>Status:</b> {leave_request.status}"

        except Exception as e:
            print(f"Error fetching approvals: {e}")
            traceback.print_exc()
            return f"<b>Status:</b> {leave_request.status}"

    # Column widths in inches — proportions preserved, scaled to fill the page
    # in _build_line_items_table_element so the grid always spans the full width.
    COLUMN_SPECS = [
        ('S/N', 0.4, 'center'),
        ('Employee&nbsp;ID', 0.75, 'center'),
        ('Name', 1.05, 'left'),
        ('Dept', 0.7, 'left'),
        ('Designation', 1.0, 'left'),
        ('Location', 0.7, 'left'),
        ('Leave&nbsp;Type', 0.85, 'left'),
        ('From<br/><font size="6">dd/mm/yyyy</font>', 0.65, 'center'),
        ('To<br/><font size="6">dd/mm/yyyy</font>', 0.65, 'center'),
        ('Days', 0.45, 'center'),
        ('Reason', 1.2, 'left'),
        ('Previous Leave', 0.9, 'center'),
        ('Approval', 1.1, 'left'),
        ('Status', 0.6, 'center'),
    ]

    def _build_table_data(self, leave_requests: List[LeaveRequest]) -> List:
        cell_styles = {'left': self.table_cell_style_left, 'center': self.table_cell_style}
        headers = [
            Paragraph(label, self.table_header_style) for label, _, _ in self.COLUMN_SPECS
        ]
        data = [headers]

        for idx, leave_request in enumerate(leave_requests, start=1):
            employee = leave_request.employee
            employee_info = self._get_employee_info(employee)

            leave_period_start = leave_request.leave_start_date.strftime('%d/%m/%y')
            leave_period_end = leave_request.leave_end_date.strftime('%d/%m/%y')
            last_leave_info = self._get_last_leave_info(leave_request)
            approvals = self._get_signatory_approvals(leave_request)
            reason = leave_request.leave_reason or "N/A"
            leave_type = leave_request.leave_policy.leave_type if leave_request.leave_policy else 'N/A'

            values = [
                str(idx), employee_info['employee_id'], employee_info['name'],
                employee_info['department'], employee_info['designation'], employee_info['location'],
                leave_type, leave_period_start, leave_period_end,
                str(leave_request.leave_days or 0), reason, last_leave_info, approvals, leave_request.status,
            ]
            row = [
                Paragraph(value, cell_styles[self.COLUMN_SPECS[i][2]])
                for i, value in enumerate(values)
            ]
            data.append(row)

        return data

    @staticmethod
    def _group_by_location(leave_requests):
        """Group requests by employee working location. Returns a list of
        (location_name, requests) sorted by location name — works the same
        whether one location or many were requested."""
        groups = {}
        for leave_request in leave_requests:
            location = leave_request.employee.employee_working_location
            location_name = location.name if location else 'Unassigned'
            groups.setdefault(location_name, []).append(leave_request)

        return sorted(groups.items(), key=lambda item: item[0])

    def _build_location_section_elements(self, location_name, leave_requests):
        elements = [
            self._build_section_header_table(f'Location: {location_name} ({len(leave_requests)})'),
            Spacer(1, 0.05 * inch),
            self._build_line_items_table_element(leave_requests),
            Spacer(1, 0.2 * inch),
        ]
        return elements

    def _build_line_items_table_element(self, leave_requests):
        table_data = self._build_table_data(leave_requests)
        available_width = self._get_available_width()

        defined_widths = [spec[1] for spec in self.COLUMN_SPECS]
        scale = available_width / (sum(defined_widths) * inch)
        col_widths = [w * inch * scale for w in defined_widths]

        table = Table(table_data, colWidths=col_widths, repeatRows=1)
        num_rows = len(table_data)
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
            bg_color = self.ALT_ROW_COLOR_1 if i % 2 == 1 else self.ALT_ROW_COLOR_2
            style_commands.append(('BACKGROUND', (0, i), (-1, i), bg_color))

        table.setStyle(TableStyle(style_commands))
        return table

    def generate_leave_summary_pdf(self, leave_status, selected_date: date = None,
                                    start_date: date = None, end_date: date = None,
                                    company: Company = None,
                                    location_ids=[]) -> HttpResponse:
        try:
            if selected_date and (start_date or end_date):
                raise ValidationError("Cannot specify both selected_date and date range")

            if (start_date and not end_date) or (end_date and not start_date):
                raise ValidationError("Both start_date and end_date required for date range")

            if not selected_date and not (start_date and end_date):
                raise ValidationError("Either selected_date or date range required")

            if not company:
                company = Company.objects.first()
                if not company:
                    raise ValidationError("No company found")

            if selected_date:
                leave_requests = LeaveRequest.objects.filter(leave_start_date=selected_date)
                date_subtitle = f"Requests Submitted on: {selected_date.strftime('%d %B, %Y')}"
                filename_date = selected_date.strftime('%Y-%m-%d')
            else:
                leave_requests = LeaveRequest.objects.filter(
                    leave_start_date__gte=start_date
                ).filter(leave_start_date__lte=end_date)
                date_subtitle = f"Requests Submitted: {start_date.strftime('%d %B, %Y')} to {end_date.strftime('%d %B, %Y')}"
                filename_date = f"{start_date.strftime('%Y-%m-%d')}_to_{end_date.strftime('%Y-%m-%d')}"

            leave_requests = leave_requests.filter(status__in=leave_status).select_related(
                'employee', 'employee__employee_working_location', 'leave_policy'
            ).order_by('employee__employee_working_location__name', 'created_at',
                       'employee__employee_first_name', 'employee__employee_last_name')

            if location_ids:
                leave_requests = leave_requests.filter(employee__employee_working_location__id__in=location_ids)

            leave_requests = list(leave_requests)

            buffer = io.BytesIO()
            doc = SimpleDocTemplate(
                buffer,
                pagesize=self.PAGE_SIZE,
                leftMargin=self.MARGIN,
                rightMargin=self.MARGIN,
                topMargin=self.MARGIN,
                bottomMargin=self.MARGIN + 0.5 * inch,
                title=f"Leave Summary - {filename_date}"
            )

            flowables = []
            flowables.extend(self._build_header_element(company))

            stats = self._build_summary_stats(leave_requests, date_subtitle, company)
            flowables.extend(self._build_summary_table_element(stats))

            for location_name, location_requests in self._group_by_location(leave_requests):
                flowables.extend(self._build_location_section_elements(location_name, location_requests))

            doc.build(
                flowables,
                canvasmaker=lambda *args, **kwargs: NumberedCanvas(*args, request=self.request, **kwargs)
            )

            buffer.seek(0)
            response = HttpResponse(buffer.getvalue(), content_type='application/pdf')
            company_name = '_'.join(
                str(company.name or '').translate(
                    {ord(c): None for c in '/\\:*?"<>|\n\r\t'}
                ).split()
            )
            filename = f"{company_name}_{filename_date}_Leave_Summary.pdf"
            response['Content-Disposition'] = f'attachment; filename="{filename}"'

            return response

        except ValidationError:
            raise
        except Exception as e:
            print(f"Error generating PDF: {e}")
            print(traceback.format_exc())
            raise ValidationError(f"Failed to generate PDF: {str(e)}")
