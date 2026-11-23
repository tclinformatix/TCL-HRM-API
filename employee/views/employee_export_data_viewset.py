from rest_framework import viewsets, status
from rest_framework.decorators import action
from rest_framework.response import Response
from rest_framework.permissions import IsAuthenticated
from django.http import HttpResponse
import csv
import io
import logging
# For Excel export
try:
    import pandas as pd
    EXCEL_AVAILABLE = True
except ImportError:
    EXCEL_AVAILABLE = False

# For PDF export
try:
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import letter, A4, landscape,legal,A3
    from reportlab.platypus import SimpleDocTemplate, Table, TableStyle, Paragraph, Spacer
    from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
    from reportlab.lib.units import inch
    from reportlab.pdfgen import canvas
    PDF_AVAILABLE = True
except ImportError:
    PDF_AVAILABLE = False
from ..audit_utils import AuditLogMixin
from reportlab.lib.enums import TA_CENTER, TA_LEFT
from reportlab.platypus import Image, Spacer
import os
from manage_permissions.manage_permission_decorators import require_permission
from employee.utils.employee_export import EmployeeExport
from system_manager.utils.numbered_canvas import NumberedCanvas
from utils.storage_helpers import field_file_exists, read_field_file

logger = logging.getLogger(__name__)

class EmployeeExportViewSet(AuditLogMixin, viewsets.ViewSet):
    """
    ViewSet for exporting employee information in various formats (CSV, PDF, Excel)
    """
    permission_classes = [IsAuthenticated]
    
    @require_permission(['restricted'],['view'])
    @action(detail=False, methods=['get'], url_name='export-csv', url_path='export-csv')
    def export_csv(self, request):
        """Export employee data as CSV"""
        try:
            # Get filtered queryset
            company_id = request.query_params.get('company_id')
            if not company_id:
                return Response(
                    {"error": "Company ID is required for CSV export"}, 
                    status=status.HTTP_400_BAD_REQUEST
                )
            
            employee_export = EmployeeExport()
            queryset_result = employee_export.apply_filters(employee_export.get_queryset(), request)
            if isinstance(queryset_result, dict) and 'error' in queryset_result:
                return Response(queryset_result, status=status.HTTP_400_BAD_REQUEST)
            
            # Get export parameters
            include_detailed = request.query_params.get('detailed', 'false').lower() == 'true'
            
            # Get data
            data = employee_export.get_export_data(queryset_result, include_detailed)
            
            if not data:
                return Response(
                    {"message": "No data found for export"}, 
                    status=status.HTTP_404_NOT_FOUND
                )
            
            # Process data with column mapping and exclusions
            processed_data = employee_export._process_export_data(data, include_detailed)
            
            # Create CSV response
            response = HttpResponse(content_type='text/csv')
            filename = employee_export._generate_filename(request, 'csv')
            response['Content-Disposition'] = f'attachment; filename="{filename}"'
            
            # Write CSV data
            if processed_data:
                writer = csv.DictWriter(response, fieldnames=processed_data[0].keys())
                writer.writeheader()
                writer.writerows(processed_data)
            
            # Log the export action
            self.log_action(
                request=request,
                action='EXPORT',
                model_name='EmployeeInformation',
                record_id='csv_export',
                changes={
                    'format': 'CSV',
                    'count': len(processed_data),
                    'detailed': include_detailed,
                    'filters': dict(request.query_params)
                }
            )
            
            return response
            
        except Exception as e:
            logger.error(f"CSV export error: {str(e)}")
            return Response(
                {"error": f"Export failed: {str(e)}"}, 
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )
    
    @require_permission(['employee-list'],['excel_export'])
    @action(detail=False, methods=['get'], url_name='export-excel', url_path='export-excel')
    def export_excel(self, request):
        """Export employee data as Excel"""
        company_id = request.query_params.get('company_id')
        if not company_id:
            return Response(
                {"error": "Company ID is required for Excel export"}, 
                status=status.HTTP_400_BAD_REQUEST
            )
        
        if not EXCEL_AVAILABLE:
            return Response(
                {"error": "Excel export not available. Please install pandas and openpyxl."}, 
                status=status.HTTP_501_NOT_IMPLEMENTED
            )
        
        try:
            # Get filtered queryset
            employee_export = EmployeeExport()
            queryset_result = employee_export.apply_filters(employee_export.get_queryset(), request)
            if isinstance(queryset_result, dict) and 'error' in queryset_result:
                return Response(queryset_result, status=status.HTTP_400_BAD_REQUEST)
            
            # Get export parameters
            include_detailed = request.query_params.get('detailed', 'false').lower() == 'true'
            print(include_detailed)
            
            # Get data
            data = employee_export.get_export_data(queryset_result, include_detailed)
            
            if not data:
                return Response(
                    {"message": "No data found for export"}, 
                    status=status.HTTP_404_NOT_FOUND
                )
            
            # Process data with column mapping and exclusions
            processed_data = employee_export._process_export_data(data, include_detailed)
            
            # Create Excel file
            output = io.BytesIO()
            
            # Create DataFrame
            df = pd.DataFrame(processed_data)
            
            # Create Excel writer with multiple sheets if detailed
            with pd.ExcelWriter(output, engine='openpyxl') as writer:
                if include_detailed:
                    # Main employee data
                    df.to_excel(writer, sheet_name='Employee Data', index=False)
                    
                    # Get the workbook and worksheet
                    workbook = writer.book
                    worksheet = writer.sheets['Employee Data']
                    
                    # Apply formatting
                    employee_export._format_excel_sheet(worksheet, df)
                    
                    # Add summary sheet
                    summary_data = employee_export._create_summary_data(queryset_result)
                    summary_df = pd.DataFrame(summary_data)
                    summary_df.to_excel(writer, sheet_name='Summary', index=False)
                    summary_worksheet = writer.sheets['Summary']
                    employee_export._format_excel_sheet(summary_worksheet, summary_df)
                    
                else:
                    # Simple export
                    df.to_excel(writer, sheet_name='Employees', index=False)
                    worksheet = writer.sheets['Employees']
                    employee_export._format_excel_sheet(worksheet, df)
            
            output.seek(0)
            
            # Create response
            response = HttpResponse(
                output.getvalue(),
                content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'
            )
            
            filename = employee_export._generate_filename(request, 'xlsx')
            response['Content-Disposition'] = f'attachment; filename="{filename}"'
            
            # Log the export action
            self.log_action(
                request=request,
                action='EXPORT',
                model_name='EmployeeInformation',
                record_id='excel_export',
                changes={
                    'format': 'Excel',
                    'count': len(processed_data),
                    'detailed': include_detailed,
                    'filters': dict(request.query_params)
                }
            )
            
            return response
            
        except Exception as e:
            logger.error(f"Excel export error: {str(e)}")
            return Response(
                {"error": f"Export failed: {str(e)}"}, 
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )
    
    @require_permission(['employee-list'],['export'])
    @action(detail=False, methods=['get'], url_name='export-pdf', url_path='export-pdf')
    def export_pdf(self, request):
        """Export employee data as PDF"""
        company_id = request.query_params.get('company_id')
        if not company_id:
            return Response(
                {"error": "Company ID is required for PDF export"}, 
                status=status.HTTP_400_BAD_REQUEST
            )
        
        if not PDF_AVAILABLE:
            return Response(
                {"error": "PDF export not available. Please install reportlab."}, 
                status=status.HTTP_501_NOT_IMPLEMENTED
            )
        
        try:
            # Get filtered queryset
            employee_export = EmployeeExport()
            queryset_result = employee_export.apply_filters(employee_export.get_queryset(), request)
            if isinstance(queryset_result, dict) and 'error' in queryset_result:
                return Response(queryset_result, status=status.HTTP_400_BAD_REQUEST)
            
            # Get export parameters
            layout = request.query_params.get('layout', 'landscape')  # portrait or landscape
            
            # Get data specifically for PDF (no detailed option)
            data = employee_export.get_pdf_export_data(queryset_result)
            
            if not data:
                return Response(
                    {"message": "No data found for export"}, 
                    status=status.HTTP_404_NOT_FOUND
                )
            
            # Process data with column mapping and exclusions
            processed_data = employee_export._process_export_data(data, False)
            
            # Create PDF
            buffer = io.BytesIO()
            
            # Set page size based on layout
            if layout == 'landscape':
                page_size = landscape(A3)
            else:
                page_size = landscape(legal)
            
            doc = SimpleDocTemplate(
                buffer, 
                pagesize=page_size, 
                rightMargin=0.2*inch,  
                leftMargin=0.2*inch,   
                topMargin=0.4*inch,    
                bottomMargin=0.7*inch  
            )
            
            # Calculate available width for table
            available_width = page_size[0] - 0.4*inch  
            
            # Build PDF content
            story = []
            styles = getSampleStyleSheet()
            
            # Title
            title_style = ParagraphStyle(
                'CustomTitle',
                parent=styles['Title'],
                fontSize=18,
                spaceAfter=20,
                alignment=1  
            )
            subtitle_style = ParagraphStyle(
                'CustomSubtitle',
                parent=styles['Normal'],
                fontSize=14,
                leading=14,
                alignment=TA_CENTER,
                textColor=colors.grey,
                fontName='Helvetica'
            )
            
            from business_company.models import Company, CompanyLocation
        

            company = Company.objects.get(pk=company_id)

            if company.logo and field_file_exists(company.logo):
                logo = Image(read_field_file(company.logo), width=120, height=120) 
            else:
                logo = Spacer(1, 120)  

            nexora_logo = NumberedCanvas.get_nexora_logo()

            title_content = []
            title_content.append(Paragraph(f"{company.name}", title_style))
            title_content.append(Spacer(1, 5))  # Small space between title and subtitle
            title_content.append(Paragraph(f"Employee List", subtitle_style))


            logo_width = 130 
            spacer_width = (available_width - logo_width) * 0.15  
            text_width = (available_width - logo_width) * 0.935  

            header_table = Table(
                [[logo, title_content,nexora_logo]], 
                colWidths=[logo_width, text_width,spacer_width ],  # Logo | small spacer | text
                hAlign='LEFT'
            )

            header_table.setStyle(TableStyle([
                ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),  
                ('ALIGN', (0, 0), (0, 0), 'LEFT'),       
                ('ALIGN', (2, 0), (2, 0), 'LEFT'),    
                ('LEFTPADDING', (0, 0), (-1, -1), 0),
                ('RIGHTPADDING', (0, 0), (-1, -1), 0),
                ('TOPPADDING', (0, 0), (-1, -1), 0),
                ('BOTTOMPADDING', (0, 0), (-1, -1), 0),
            ]))

            story.append(header_table)
            story.append(Spacer(1, 20))
            
            # Location information - collected from employee data
            location_info = []

            # Get unique locations from the queryset
            appointment_locations = set()
            working_locations = set()
            
            for employee in queryset_result:
                if employee.employee_appointment_location:
                    appointment_locations.add(employee.employee_appointment_location.name)
                if employee.employee_working_location:
                    working_locations.add(employee.employee_working_location.name)
            
            # Combine all unique locations
            all_locations = appointment_locations.union(working_locations)
            
            # If filtering by specific location, show that
            location_id = request.query_params.get('location_id')
            if location_id:
                try:
                    location = CompanyLocation.objects.get(pk=location_id)
                    location_info.append(['Location:', location.name])
                except CompanyLocation.DoesNotExist:
                    location_info.append(['Location:', 'Unknown'])
            else:
                # No filter: show all locations found in data
                if all_locations:
                    locations_str = ', '.join(sorted(all_locations))
                    location_info.append(['Locations:', locations_str])
            
            # Show total employee count
            location_info.append(['Total Employees:', str(len(processed_data))])
            
            # Build location table aligned with ID column (0.6*inch width)
            if location_info:
                # Create paragraph styles for text wrapping
                location_value_style = ParagraphStyle(
                    'LocationValueStyle',
                    fontSize=9,
                    alignment=TA_LEFT,
                    textColor=colors.Color(0.3, 0.3, 0.3),
                    fontName='Helvetica',
                    leading=10,
                    wordWrap='CJK'
                )
                
                # Process each row for proper table structure
                table_rows = []
                for label, value in location_info:
                    # Only wrap the value (second column) with Paragraph for long text
                    if len(str(value)) > 50:  # Wrap only long values
                        wrapped_value = Paragraph(str(value), location_value_style)
                    else:
                        wrapped_value = str(value)
                    
                    table_rows.append([str(label), wrapped_value])
                
                # Create table with fixed column widths
                location_table = Table(
                    table_rows, 
                    colWidths=[1.2*inch, available_width - 1.2*inch],  # Slightly wider label column
                    hAlign='LEFT'
                )
                
                location_table.setStyle(TableStyle([
                    # Label column (first column)
                    ('FONTNAME', (0, 0), (0, -1), 'Helvetica-Bold'),
                    ('FONTSIZE', (0, 0), (0, -1), 9),
                    ('TEXTCOLOR', (0, 0), (0, -1), colors.black),
                    ('ALIGN', (0, 0), (0, -1), 'LEFT'),
                    
                    # Value column (second column)
                    ('FONTNAME', (1, 0), (1, -1), 'Helvetica'),
                    ('FONTSIZE', (1, 0), (1, -1), 9),
                    ('TEXTCOLOR', (1, 0), (1, -1), colors.Color(0.3, 0.3, 0.3)),
                    ('ALIGN', (1, 0), (1, -1), 'LEFT'),
                    
                    # General formatting
                    ('VALIGN', (0, 0), (-1, -1), 'TOP'),
                    ('LEFTPADDING', (0, 0), (-1, -1), 2),
                    ('RIGHTPADDING', (0, 0), (-1, -1), 2),
                    ('TOPPADDING', (0, 0), (-1, -1), 3),
                    ('BOTTOMPADDING', (0, 0), (-1, -1), 3),
                ]))
                
                story.append(location_table)
                story.append(Spacer(1, 15))

            header_style = ParagraphStyle(
                'HeaderStyle',
                fontSize=9,
                leading=11,
                alignment=1,  # Center align
                textColor=colors.whitesmoke,
                wordWrap='CJK',
            )
            
            # Employee data table headers
            headers = [
                'Employee ID', 'Name', 'Department', 'Designation', 'Phone',
                'Hire Date', 'Join Date', 'Appointment Location', 'Work Location', 
                'Bank Name', 'Account Number','Status'
            ]
            header_paragraphs = [Paragraph(h, header_style) for h in headers]
            
            
            # Define column widths (relative sizing)
            col_widths = [
                0.8*inch,   # ID
                1.8*inch,   # Full Name
                1.3*inch,   # Department
                1.3*inch,   # Designation
                1.0*inch,   # Phone
                0.9*inch,   # Hire Date
                0.9*inch,   # Join Date
                1.5*inch,   # Appt Location
                1.5*inch,   # Work Location
                1.0*inch,   # Bank
                1.0*inch,   # Account Number
                0.7*inch    # Status - now at end
            ]
            
            total_width = sum(col_widths)
            if total_width != available_width:
                scale_factor = available_width / total_width
                col_widths = [w * scale_factor for w in col_widths]
            
            # Paragraph style for table cells (wrapping)
            cell_style = ParagraphStyle(
                'CellStyle',
                fontSize=9,
                leading=12,
                alignment=1,  
                wordWrap='CJK'  
            )
            cell_style_center = ParagraphStyle(
                'CellStyleCenter',
                fontSize=9,
                leading=12,
                alignment=1,  # Center
                wordWrap='CJK'
            )

            cell_style_left = ParagraphStyle(
                'CellStyleLeft',
                fontSize=9,
                leading=12,
                alignment=0,  # Left
                wordWrap='CJK'
            )
            
            table_data = [header_paragraphs]           
            for employee in processed_data:
                row = [
                    employee.get('Employee ID', ''),
                    employee.get('Full Name', ''),
                    employee.get('Department', ''),
                    employee.get('Designation', ''),
                    employee.get('Phone Number', ''),
                    employee.get('Hire Date', ''),
                    employee.get('Join Date', ''),
                    employee.get('Appointment Location', ''),
                    employee.get('Working Location', ''),
                    employee.get('Bank Name', ''),
                    employee.get('Account Number', ''),
                    employee.get('Status', '')  # Status at end
                ]
                
                # Convert to Paragraphs for wrapping
                processed_row = []
                for i, value in enumerate(row):
                    if i in [1, 2, 3]:  # Name, Department, Designation (indexes 1, 2, 3)
                        processed_row.append(Paragraph(str(value), cell_style_left))
                    else:
                        processed_row.append(Paragraph(str(value), cell_style_center))
                
                table_data.append(processed_row)
            
            table = Table(table_data, colWidths=col_widths, repeatRows=1)
            table.setStyle(TableStyle([
                # Header style
                ('BACKGROUND', (0, 0), (-1, 0), colors.green),
                ('TEXTCOLOR', (0, 0), (-1, 0), colors.whitesmoke),
                ('ALIGN', (0, 0), (-1, 0), 'CENTER'),  # Headers center-aligned
                ('FONTNAME', (0, 0), (-1, 0), 'Helvetica-Bold'),
                ('FONTSIZE', (0, 0), (-1, 0), 10),
                ('BOTTOMPADDING', (0, 0), (-1, 0), 4),
                ('TOPPADDING', (0, 0), (-1, 0), 4),
                
                # Data style - NO table alignment rules for data rows
                ('BACKGROUND', (0, 1), (-1, -1), colors.beige),
                ('TEXTCOLOR', (0, 1), (-1, -1), colors.black),
                ('FONTNAME', (0, 1), (-1, -1), 'Helvetica'),
                ('FONTSIZE', (0, 1), (-1, -1), 6),
                ('BOTTOMPADDING', (0, 1), (-1, -1), 3),
                ('TOPPADDING', (0, 1), (-1, -1), 3),
                ('GRID', (0, 0), (-1, -1), 0.5, colors.black),
                ('ROWBACKGROUNDS', (0, 1), (-1, -1), [colors.white, colors.lightgrey]),
                ('VALIGN', (0, 0), (-1, -1), 'TOP'),
                ('LEFTPADDING', (0, 0), (-1, -1), 2),
                ('RIGHTPADDING', (0, 0), (-1, -1), 2),
            ]))
            table.hAlign = 'LEFT'
            table.splitByRow = True
            
            story.append(table)
            
            # Build PDF
            doc.build(story, canvasmaker=lambda *args, **kwargs: NumberedCanvas(*args, request=request, **kwargs))
            
            buffer.seek(0)
            
            response = HttpResponse(buffer.getvalue(), content_type='application/pdf')
            filename = employee_export._generate_filename(request, 'pdf')
            response['Content-Disposition'] = f'attachment; filename="{filename}"'
            
            # Log the export action
            self.log_action(
                request=request,
                action='EXPORT',
                model_name='EmployeeInformation',
                record_id='pdf_export',
                changes={
                    'format': 'PDF',
                    'count': len(processed_data),
                    'layout': layout,
                    'filters': dict(request.query_params)
                }
            )
            
            return response
        
        except Exception as e:
            logger.error(f"PDF export error: {str(e)}")
            return Response(
                {"error": f"Export failed: {str(e)}"}, 
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )
    
    @require_permission(['employee-list'],['view'])
    @action(detail=False, methods=['get'], url_name='export-formats', url_path='export-formats')
    def export_formats(self, request):
        """Get available export formats and their status"""
        formats = {
            'csv': {
                'available': True,
                'description': 'Comma-separated values format'
            },
            'excel': {
                'available': EXCEL_AVAILABLE,
                'description': 'Microsoft Excel format',
                'requirements': 'pandas, openpyxl' if not EXCEL_AVAILABLE else None
            },
            'pdf': {
                'available': PDF_AVAILABLE,
                'description': 'Portable Document Format',
                'requirements': 'reportlab' if not PDF_AVAILABLE else None
            }
        }
        
        # Log the formats request
        self.log_action(
            request=request,
            action='READ',
            model_name='EmployeeExportFormats',
            record_id='format_info'
        )
        
        return Response(formats)
    
    @require_permission(['employee-list'],['export'])
    @action(detail=False, methods=['get'], url_name='export-preview', url_path='export-preview')
    def export_preview(self, request):
        """Preview export data without downloading"""
        try:
            # Get filtered queryset (limit to first 10 for preview)
            company_id = request.query_params.get('company_id')
            if not company_id:
                return Response(
                    {"error": "Company ID is required for preview"}, 
                    status=status.HTTP_400_BAD_REQUEST
                )
            employee_export = EmployeeExport()
            limit_rate = int(request.query_params.get('limit_rate', '10'))
            queryset_result = employee_export.apply_filters(employee_export.get_queryset(), request)
            
            if isinstance(queryset_result, dict) and 'error' in queryset_result:
                return Response(queryset_result, status=status.HTTP_400_BAD_REQUEST)
            
            limited_queryset = queryset_result[:limit_rate]
            include_detailed = request.query_params.get('detailed', 'false').lower() == 'true'
            
            # Get data
            data = employee_export.get_export_data(limited_queryset, include_detailed)
            
            # Process data with column mapping and exclusions
            processed_data = employee_export._process_export_data(data, include_detailed)
            
            preview_info = {
                'total_records_found': queryset_result.count(),
                'preview_records': len(processed_data),
                'fields': list(processed_data[0].keys()) if processed_data else [],
                'sample_data': processed_data[:limit_rate], 
                'filters_applied': dict(request.query_params)
            }
            
            # Log the preview action
            self.log_action(
                request=request,
                action='READ',
                model_name='EmployeeExportPreview',
                record_id='preview',
                changes={'filters': dict(request.query_params)}
            )
            
            return Response(preview_info)
            
        except Exception as e:
            return Response(
                {"error": f"Preview failed: {str(e)}"}, 
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )