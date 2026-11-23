"""
Salary change history exports (PDF and Excel).

The layout code is unchanged from the old ``SalaryAppraisalReportViewSet``; only the
query and the request handling moved here.
"""
from system_manager.utils.numbered_canvas import NumberedCanvas
from django.http import HttpResponse
from datetime import datetime
import io
import os
from reportlab.lib import colors
from reportlab.lib.pagesizes import landscape, legal
from reportlab.platypus import SimpleDocTemplate, Table, TableStyle, Paragraph, Spacer, Image
from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
from reportlab.lib.units import inch
from reportlab.lib.enums import TA_CENTER, TA_LEFT, TA_RIGHT
from reportlab.pdfgen import canvas
from django.conf import settings
import pandas as pd
from openpyxl import Workbook
from openpyxl.styles import Font, Alignment, PatternFill, Border, Side
from openpyxl.utils.dataframe import dataframe_to_rows
from django.utils import timezone
from openpyxl.utils import get_column_letter
from openpyxl.drawing.image import Image as OpenpyxlImage
import openpyxl
from reportlab.lib.pagesizes import A4
from rest_framework.exceptions import ValidationError
from business_company.models import Company
from system_manager.utils.audit_log import AuditLogMixin
from system_manager.utils.private_user_data import PrivateUserData
from ..models import SalaryChangeHistory
from utils.storage_helpers import field_file_exists, read_field_file


class SalaryAppraisalReportUtils(AuditLogMixin):

    def __init__(self, request):
        self.request = request

    def _queryset(self):
        """Salary change history for one company, narrowed by the optional filters."""
        params = self.request.query_params
        company_id = params.get('company_id')
        if not company_id:
            raise ValidationError("Company ID is required")
        PrivateUserData.can_action(self.request, company_id)
        company = Company.objects.filter(pk=company_id).first()
        if company is None:
            raise ValidationError("Company not found")

        queryset = SalaryChangeHistory.objects.filter(
            employee__employee_company=company
        ).select_related(
            'employee',
            'employee__employee_designation',
            'employee__employee_working_location',
            'employee__employee_department',
            'current_designation',
            'current_salary_structure',
            'current_working_location',
            'current_department',
            'final_designation',
            'final_salary_structure',
            'final_working_location',
            'final_department'
        ).order_by('-effective_from', 'employee__employee_id')

        location_id = params.get('location')
        if location_id:
            queryset = queryset.filter(employee__employee_working_location_id=location_id)
        department_id = params.get('department')
        if department_id:
            queryset = queryset.filter(employee__employee_department_id=department_id)
        employee_id = params.get('employee_id')
        if employee_id:
            queryset = queryset.filter(employee__employee_id=employee_id)

        for param, lookup in (('start_date', 'effective_from__gte'), ('end_date', 'effective_from__lte')):
            value = params.get(param)
            if value:
                try:
                    queryset = queryset.filter(**{lookup: datetime.strptime(value, '%Y-%m-%d').date()})
                except ValueError:
                    raise ValidationError(f"Invalid {param} format. Use YYYY-MM-DD")

        fiscal_year = params.get('fiscal_year')
        if fiscal_year:
            try:
                queryset = queryset.filter(fiscal_start_year=int(fiscal_year))
            except ValueError:
                raise ValidationError("Invalid fiscal_year format")

        if not queryset.exists():
            raise ValidationError("No salary change history found for the given filters")
        return queryset, company

    def _metadata(self, company, total_records):
        return {
            'company': company.name,
            'report_name': 'Salary Appraisal Report',
            'location': self.request.query_params.get('location_name', 'All Locations'),
            'date_range': self._get_date_range_text(),
            'total_records': total_records,
            'generated_on': timezone.now().strftime('%Y-%m-%d %H:%M:%S')
        }

    def _get_date_range_text(self):
        start_date = self.request.query_params.get('start_date')
        end_date = self.request.query_params.get('end_date')
        if start_date and end_date:
            return f"{start_date} to {end_date}"
        elif start_date:
            return f"From {start_date}"
        elif end_date:
            return f"Until {end_date}"
        return "All Time"

    def export_pdf(self):
        try:
            queryset, company = self._queryset()
            data = []
            for history in queryset:
                data.append({
                    'Employee ID': history.employee.employee_id,
                    'Employee Name': history.employee.employee_full_name(),
                    'Current Location': history.current_working_location.name if history.current_working_location else 'N/A',
                    'Final Location': history.final_working_location.name if history.final_working_location else 'N/A',
                    'Current Department': history.current_department.name if history.current_department else 'N/A',
                    'Final Department': history.final_department.name if history.final_department else 'N/A',
                    'Current Designation': history.current_designation.title if history.current_designation else 'N/A',
                    'Final Designation': history.final_designation.title if history.final_designation else 'N/A',
                    'Current Salary': f"{history.current_salary:,.2f}" if history.current_salary else '0.00',
                    'Final Salary': f"{history.final_salary:,.2f}" if history.final_salary else '0.00',
                    'Increment': f"{(history.final_salary - history.current_salary):,.2f}" if history.current_salary and history.final_salary else '0.00',
                    'Effective From': history.effective_from.strftime('%Y-%m-%d') if history.effective_from else 'N/A',
                    'Effective To': history.effective_to.strftime('%Y-%m-%d') if history.effective_to else 'Ongoing',
                    'Fiscal Year': f"{history.fiscal_start_year}-{history.fiscal_end_year}" if history.fiscal_start_year and history.fiscal_end_year else 'N/A'
                })

            pdf_buffer = self._generate_pdf(data, self._metadata(company, len(data)), company)
            response = HttpResponse(pdf_buffer.getvalue(), content_type='application/pdf')
            filename = f"{company.name}_Salary_Appraisal_Report_{timezone.now().strftime('%Y%m%d_%H%M%S')}.pdf"
            response['Content-Disposition'] = f'attachment; filename="{filename}"'
            self.log_action(request=self.request, action='READ', model_name='SalaryChangeHistory', record_id='export_pdf')
            return response
        except Exception:
            raise

    def export_excel(self):
        try:
            queryset, company = self._queryset()
            data = []
            for history in queryset:
                increment = (history.final_salary - history.current_salary) if history.current_salary and history.final_salary else 0
                percentage = ((increment / history.current_salary) * 100) if history.current_salary and history.current_salary > 0 else 0
                data.append({
                    'Employee ID': history.employee.employee_id,
                    'Employee Name': history.employee.employee_full_name(),
                    'Current Location': history.current_working_location.name if history.current_working_location else 'N/A',
                    'Final Location': history.final_working_location.name if history.final_working_location else 'N/A',
                    'Current Department': history.current_department.name if history.current_department else 'N/A',
                    'Final Department': history.final_department.name if history.final_department else 'N/A',
                    'Current Designation': history.current_designation.title if history.current_designation else 'N/A',
                    'Final Designation': history.final_designation.title if history.final_designation else 'N/A',
                    'Current Salary Structure': history.current_salary_structure.structure_name if history.current_salary_structure else 'N/A',
                    'Final Salary Structure': history.final_salary_structure.structure_name if history.final_salary_structure else 'N/A',
                    'Current Salary': float(history.current_salary) if history.current_salary else 0.0,
                    'Final Salary': float(history.final_salary) if history.final_salary else 0.0,
                    'Increment Amount': float(increment),
                    'Increment %': round(percentage, 2),
                    'Effective From': history.effective_from.strftime('%Y-%m-%d') if history.effective_from else 'N/A',
                    'Effective To': history.effective_to.strftime('%Y-%m-%d') if history.effective_to else 'Ongoing',
                    'Fiscal Year': f"{history.fiscal_start_year}-{history.fiscal_end_year}" if history.fiscal_start_year and history.fiscal_end_year else 'N/A',
                    'Created At': history.created_at.strftime('%Y-%m-%d %H:%M') if history.created_at else 'N/A'
                })

            excel_buffer = self._generate_excel(data, self._metadata(company, len(data)), company)
            response = HttpResponse(
                excel_buffer.getvalue(),
                content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'
            )
            filename = f"{company.name}_Salary_Appraisal_Report_{timezone.now().strftime('%Y%m%d_%H%M%S')}.xlsx"
            response['Content-Disposition'] = f'attachment; filename="{filename}"'
            self.log_action(request=self.request, action='READ', model_name='SalaryChangeHistory', record_id='export_excel')
            return response
        except Exception:
            raise

    def _generate_pdf(self, data, metadata, company):
        """Generate PDF document"""
        buffer = io.BytesIO()
        page_size = landscape(legal) 
        
        doc = SimpleDocTemplate(
            buffer,
            pagesize=page_size,
            rightMargin=20,
            leftMargin=20,
            topMargin=10,
            bottomMargin=50
        )
        
        elements = []
        styles = getSampleStyleSheet()
        
        # Styles
        title_style = ParagraphStyle(
            'CustomTitle',
            parent=styles['Heading1'],
            fontSize=16,
            spaceAfter=0,
            alignment=TA_CENTER,
            textColor=colors.black,
            fontName='Helvetica-Bold'
        )
        
        subtitle_style = ParagraphStyle(
            'CustomSubtitle',
            parent=styles['Normal'],
            fontSize=12,
            leading=14,
            alignment=TA_CENTER,
            textColor=colors.grey,
            fontName='Helvetica'
        )
        
        info_style = ParagraphStyle(
            'InfoStyle',
            fontSize=9,
            alignment=TA_CENTER,
            textColor=colors.Color(0.3, 0.3, 0.3),
            fontName='Helvetica',
            leading=11,
        )
        
        # Styles for table cells
        header_cell_style = ParagraphStyle(
            'HeaderCell',
            fontSize=7,  
            alignment=TA_CENTER,
            textColor=colors.whitesmoke,
            fontName='Helvetica-Bold',
            leading=9,
            wordWrap='CJK'
        )
        
        data_cell_style = ParagraphStyle(
            'DataCell',
            fontSize=6, 
            alignment=TA_LEFT,
            textColor=colors.black,
            fontName='Helvetica',
            leading=8,
            wordWrap='CJK'
        )
        
        # Header with company logo and Nexora logo
        if company.logo and field_file_exists(company.logo):
            company_logo = Image(read_field_file(company.logo), width=80, height=80)
            company_logo.hAlign = 'LEFT'
        else:
            company_logo = Spacer(1, 80)
        
        # Get Nexora logo
        nexora_logo = NumberedCanvas.get_nexora_logo(width=80, height=80)
        
        title = Paragraph(f"{metadata['company'].upper()}", title_style)
        sub_heading = Paragraph(metadata['report_name'], subtitle_style)
        
        header_table = Table(
            [[company_logo, title, nexora_logo]],
            colWidths=[90, doc.width - 180, 90]
        )
        header_table.setStyle(TableStyle([
            ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
            ('ALIGN', (0, 0), (0, 0), 'LEFT'),
            ('ALIGN', (1, 0), (1, 0), 'CENTER'),
            ('ALIGN', (2, 0), (2, 0), 'RIGHT'),
            ('LEFTPADDING', (0, 0), (-1, -1), 0),
            ('RIGHTPADDING', (0, 0), (-1, -1), 0),
        ]))
        
        elements.append(header_table)
        elements.append(Spacer(1, 5))
        elements.append(sub_heading)
        
        # Metadata info
        info_text = f"<b>Date Range:</b> {metadata['date_range']} | <b>Total Records:</b> {metadata['total_records']} | <b>Generated:</b> {metadata['generated_on']}"
        info_para = Paragraph(info_text, info_style)
        elements.append(Spacer(1, 10))
        elements.append(info_para)
        elements.append(Spacer(1, 15))
        
        # Data table
        if data:
            df = pd.DataFrame(data)
            
            # Prepare table data with Paragraphs for text wrapping
            # Wrap header cells
            header_row = [Paragraph(str(col), header_cell_style) for col in df.columns]
            
            # Wrap data cells
            data_rows = []
            for _, row in df.iterrows():
                data_row = [Paragraph(str(cell), data_cell_style) for cell in row]
                data_rows.append(data_row)
            
            table_data = [header_row] + data_rows
            
            # Calculate column widths
            num_cols = len(df.columns)
            col_width = (doc.width - 40) / num_cols
            col_widths = [col_width] * num_cols
            
            # Create table
            data_table = Table(table_data, colWidths=col_widths, repeatRows=1)
            
            # Table style with seagreen header
            table_style = TableStyle([
                # Header row
                ('BACKGROUND', (0, 0), (-1, 0), colors.seagreen),
                ('TEXTCOLOR', (0, 0), (-1, 0), colors.whitesmoke),
                ('VALIGN', (0, 0), (-1, 0), 'MIDDLE'),
                ('ALIGN', (0, 0), (-1, 0), 'CENTER'),
                ('FONTNAME', (0, 0), (-1, 0), 'Helvetica-Bold'),
                ('FONTSIZE', (0, 0), (-1, 0), 8),
                ('BOTTOMPADDING', (0, 0), (-1, 0), 6),
                ('TOPPADDING', (0, 0), (-1, 0), 6),
                
                # Data rows
                ('BACKGROUND', (0, 1), (-1, -1), colors.white),
                ('TEXTCOLOR', (0, 1), (-1, -1), colors.black),
                ('VALIGN', (0, 1), (-1, -1), 'TOP'),
                ('ALIGN', (0, 1), (-1, -1), 'LEFT'),
                ('FONTNAME', (0, 1), (-1, -1), 'Helvetica'),
                ('FONTSIZE', (0, 1), (-1, -1), 6),
                ('TOPPADDING', (0, 1), (-1, -1), 3),
                ('BOTTOMPADDING', (0, 1), (-1, -1), 3),
                ('LEFTPADDING', (0, 1), (-1, -1), 2),
                ('RIGHTPADDING', (0, 1), (-1, -1), 2),
                
                # Grid
                ('GRID', (0, 0), (-1, -1), 0.5, colors.grey),
                ('LINEBELOW', (0, 0), (-1, 0), 1.5, colors.seagreen),
                
                # Alternating row colors
                ('ROWBACKGROUNDS', (0, 1), (-1, -1), [colors.white, colors.Color(0.95, 0.95, 0.95)]),
            ])
            
            # Right align numeric columns using a separate style
            numeric_cols = ['Current Salary', 'Final Salary', 'Increment']
            numeric_cell_style = ParagraphStyle(
                'NumericCell',
                parent=data_cell_style,
                alignment=TA_RIGHT
            )
            
            # Re-apply numeric columns with right alignment
            for idx, col in enumerate(df.columns):
                if col in numeric_cols:
                    for row_idx in range(len(data_rows)):
                        table_data[row_idx + 1][idx] = Paragraph(
                            str(df.iloc[row_idx, idx]), 
                            numeric_cell_style
                        )
            
            data_table.setStyle(table_style)
            elements.append(data_table)
        
        # Build PDF with NumberedCanvas
        doc.build(elements, canvasmaker=lambda *args, **kwargs: NumberedCanvas(*args, request=self.request, **kwargs))
        buffer.seek(0)
        return buffer
    
    def _generate_excel(self, data, metadata, company):
        """Generate Excel document"""
        buffer = io.BytesIO()
        
        workbook = openpyxl.Workbook()
        worksheet = workbook.active
        worksheet.title = "Salary Appraisal Report"
        
        # Header section
        # Company logo (if exists)
        current_row = 1
        
        # Title
        worksheet.merge_cells(f'B{current_row}:F{current_row}')
        title_cell = worksheet[f'B{current_row}']
        title_cell.value = metadata['company'].upper()
        title_cell.font = Font(size=16, bold=True)
        title_cell.alignment = Alignment(horizontal='center', vertical='center')
        
        current_row += 1
        worksheet.merge_cells(f'B{current_row}:F{current_row}')
        subtitle_cell = worksheet[f'B{current_row}']
        subtitle_cell.value = metadata['report_name']
        subtitle_cell.font = Font(size=12, color='808080')
        subtitle_cell.alignment = Alignment(horizontal='center', vertical='center')
        
        current_row += 2
        
        # Metadata info
        info_text = f"Date Range: {metadata['date_range']} | Total Records: {metadata['total_records']} | Generated: {metadata['generated_on']}"
        worksheet.merge_cells(f'A{current_row}:F{current_row}')
        info_cell = worksheet[f'A{current_row}']
        info_cell.value = info_text
        info_cell.font = Font(size=9, color='4D4D4D')
        info_cell.alignment = Alignment(horizontal='left', vertical='center')
        
        current_row += 2
        
        # Data table
        if data:
            df = pd.DataFrame(data)
            
            # Write headers
            header_row = current_row
            for col_idx, column_name in enumerate(df.columns, start=1):
                cell = worksheet.cell(row=header_row, column=col_idx)
                cell.value = column_name
                cell.font = Font(bold=True, color='FFFFFF')
                cell.fill = PatternFill(start_color='2E8B57', end_color='2E8B57', fill_type='solid')  # seagreen
                cell.alignment = Alignment(horizontal='center', vertical='center', wrap_text=True)
                cell.border = Border(
                    left=Side(style='thin', color='808080'),
                    right=Side(style='thin', color='808080'),
                    top=Side(style='thin', color='808080'),
                    bottom=Side(style='thin', color='808080')
                )
            
            current_row += 1
            
            # Write data rows
            for row_idx, row_data in enumerate(df.values, start=current_row):
                for col_idx, value in enumerate(row_data, start=1):
                    cell = worksheet.cell(row=row_idx, column=col_idx)
                    cell.value = value
                    cell.alignment = Alignment(horizontal='left', vertical='top', wrap_text=True)
                    cell.border = Border(
                        left=Side(style='thin', color='808080'),
                        right=Side(style='thin', color='808080'),
                        top=Side(style='thin', color='808080'),
                        bottom=Side(style='thin', color='808080')
                    )
                    
                    # Alternating row colors
                    if (row_idx - current_row) % 2 == 0:
                        cell.fill = PatternFill(start_color='F2F2F2', end_color='F2F2F2', fill_type='solid')
            
            # Auto-adjust column widths and apply number formatting
            for col_idx, column_name in enumerate(df.columns, start=1):
                column_letter = get_column_letter(col_idx)
                
                # Set column width
                max_length = len(str(column_name))
                for row in worksheet.iter_rows(min_row=current_row, max_row=worksheet.max_row, 
                                            min_col=col_idx, max_col=col_idx):
                    for cell in row:
                        if cell.value:
                            max_length = max(max_length, len(str(cell.value)))
                
                adjusted_width = min(max_length + 2, 50)
                worksheet.column_dimensions[column_letter].width = adjusted_width
                
                # Right-align and format numeric columns
                if column_name in ['Current Salary', 'Final Salary', 'Increment Amount']:
                    for row in worksheet.iter_rows(min_row=current_row, max_row=worksheet.max_row,
                                                min_col=col_idx, max_col=col_idx):
                        for cell in row:
                            cell.alignment = Alignment(horizontal='right', vertical='top', wrap_text=True)
                            cell.number_format = '#,##0.00'
                
                elif column_name == 'Increment %':
                    for row in worksheet.iter_rows(min_row=current_row, max_row=worksheet.max_row,
                                                min_col=col_idx, max_col=col_idx):
                        for cell in row:
                            cell.alignment = Alignment(horizontal='right', vertical='top', wrap_text=True)
                            cell.number_format = '0.00"%"'
        
        workbook.save(buffer)
        buffer.seek(0)
        return buffer
