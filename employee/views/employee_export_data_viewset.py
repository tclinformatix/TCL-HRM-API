from rest_framework import viewsets, status
from rest_framework.decorators import action
from rest_framework.response import Response
from rest_framework.permissions import IsAuthenticated,AllowAny
from django.http import HttpResponse
from django.utils import timezone
from django.db.models import Q
import csv
import io
import logging

# For Excel export
try:
    import pandas as pd
    from openpyxl.styles import Font, PatternFill, Alignment, Border, Side
    from openpyxl.utils.dataframe import dataframe_to_rows
    EXCEL_AVAILABLE = True
except ImportError:
    EXCEL_AVAILABLE = False

# For PDF export
try:
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import letter, A4, landscape
    from reportlab.platypus import SimpleDocTemplate, Table, TableStyle, Paragraph, Spacer, PageBreak
    from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
    from reportlab.lib.units import inch
    from reportlab.pdfgen import canvas
    PDF_AVAILABLE = True
except ImportError:
    PDF_AVAILABLE = False

from ..models import (
    EmployeeBasicInformation
)
from ..serializers import (
    EmployeeBasicInformationSerializer,
    EmployeeDetailSerializer
)
from ..audit_utils import AuditLogMixin
from business_company.models import Company, CompanyLocation, CompanyDepartment

logger = logging.getLogger(__name__)


class EmployeeExportViewSet(AuditLogMixin, viewsets.ViewSet):
    """
    ViewSet for exporting employee information in various formats (CSV, PDF, Excel)
    """
    permission_classes = [AllowAny]
    
    def get_queryset(self):
        """Get base queryset with applied filters"""
        queryset = EmployeeBasicInformation.objects.select_related(
            'employee_company',
            'employee_department', 
            'employee_designation',
            'employee_appointment_location',
            'employee_working_location'
        ).prefetch_related(
            'employeepersonalinformation',
            'employeeeducationalinformation',
            'employeeworkexperience',
            'employeenationalityinformation',
            'employeecontactinformation',
            'employeemedicalhistory',
            'employeepolicecaseinformation',
            'employeebankinformation'
        )
        return queryset
    
    def apply_filters(self, queryset, request):
        """Apply filters based on query parameters"""
        # Company filter
        company_id = request.query_params.get('company_id')
        if not company_id:
            return {
                "error": "Company ID is required"
            }
        try:
            company = Company.objects.get(pk=company_id)
            queryset = queryset.filter(employee_company=company)
        except Company.DoesNotExist:
            return {
                "error": "Company not found"
            }
        
        # Department filter
        department_id = request.query_params.get('department_id')
        if department_id:
            try:
                department = CompanyDepartment.objects.get(pk=department_id)
                queryset = queryset.filter(employee_department=department)
            except CompanyDepartment.DoesNotExist:
                pass
        
        # Location filter
        location_id = request.query_params.get('location_id')
        if location_id:
            try:
                location = CompanyLocation.objects.get(pk=location_id)
                queryset = queryset.filter(
                    Q(employee_appointment_location=location) | 
                    Q(employee_working_location=location)
                )
            except CompanyLocation.DoesNotExist:
                pass
        
        # Status filter
        status_filter = request.query_params.get('status')
        if status_filter:
            queryset = queryset.filter(employee_status=status_filter)
        
        # Date range filters
        hire_date_from = request.query_params.get('hire_date_from')
        hire_date_to = request.query_params.get('hire_date_to')
        if hire_date_from:
            queryset = queryset.filter(employee_hiring_date__gte=hire_date_from)
        if hire_date_to:
            queryset = queryset.filter(employee_hiring_date__lte=hire_date_to)
        
        # Search filter
        search = request.query_params.get('search')
        if search:
            queryset = queryset.filter(
                Q(employee_id__icontains=search) |
                Q(employee_first_name__icontains=search) |
                Q(employee_last_name__icontains=search) |
                Q(employee_middle_name__icontains=search)
            )
        
        return queryset
    
    def get_export_data(self, queryset, include_detailed=False):
        """Get formatted data for export"""
        if include_detailed:
            serializer = EmployeeDetailSerializer(queryset, many=True)
            return self._flatten_detailed_data(serializer.data)
        else:
            serializer = EmployeeBasicInformationSerializer(queryset, many=True)
            return serializer.data
    
    def _flatten_detailed_data(self, detailed_data):
        """Flatten nested detailed data for export"""
        flattened_data = []
        
        for employee in detailed_data:
            flat_record = {}
            
            # Basic information
            basic_fields = ['employee_id', 'employee_first_name', 'employee_middle_name', 
                          'employee_last_name', 'employee_status', 'employee_hiring_date', 
                          'employee_joining_date', 'employee_termination_date']
            
            for field in basic_fields:
                flat_record[field] = employee.get(field, '')
            
            # Company info
            flat_record['company_name'] = employee.get('employee_company_name', '')
            flat_record['department_name'] = employee.get('employee_department_name', '')
            flat_record['designation_name'] = employee.get('employee_designation_name', '')
            
            # Personal information
            personal_info = employee.get('personal_information', {})
            if personal_info:
                flat_record.update({
                    'gender': personal_info.get('employee_gender', ''),
                    'fathers_name': personal_info.get('employee_fathers_name', ''),
                    'mothers_name': personal_info.get('employee_mothers_name', ''),
                    'marital_status': personal_info.get('employee_marital_status', ''),
                    'spouse_name': personal_info.get('employee_spouse_name', ''),
                    'blood_group': personal_info.get('employee_blood_group', ''),
                    'date_of_birth': personal_info.get('employee_date_of_birth', ''),
                })
            
            # Contact information
            contact_info = employee.get('contact_information', {})
            if contact_info:
                flat_record.update({
                    'personal_contact': contact_info.get('employee_personal_contact_no', ''),
                    'personal_email': contact_info.get('employee_personal_email', ''),
                    'office_email': contact_info.get('employee_office_email', ''),
                    'present_address': contact_info.get('employee_present_address', ''),
                    'permanent_address': contact_info.get('employee_permanent_address', ''),
                })
            
            # Educational information
            education_info = employee.get('educational_information', {})
            if education_info:
                flat_record.update({
                    'highest_degree': education_info.get('employee_highest_achieved_degree', ''),
                    'institution_name': education_info.get('employee_highest_achieving_institution_name', ''),
                })
            
            # Nationality information
            nationality_info = employee.get('nationality_information', {})
            if nationality_info:
                flat_record.update({
                    'nationality': nationality_info.get('employee_nationality', ''),
                    'national_id': nationality_info.get('employee_national_id', ''),
                    'passport_number': nationality_info.get('employee_passport_number', ''),
                })
            
            # Bank information
            bank_info = employee.get('bank_information', {})
            if bank_info:
                flat_record.update({
                    'bank_name': bank_info.get('bank_name', ''),
                    'account_number': bank_info.get('account_number', ''),
                    'account_type': bank_info.get('account_type', ''),
                })
            
            flattened_data.append(flat_record)
        
        return flattened_data
    
    @action(detail=False, methods=['get'],url_name='export-csv',url_path='export-csv')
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
            queryset = self.apply_filters(self.get_queryset(), request)
            
            # Get export parameters
            include_detailed = request.query_params.get('detailed', 'false').lower() == 'true'
            
            # Get data
            data = self.get_export_data(queryset, include_detailed)
            
            if not data:
                return Response(
                    {"message": "No data found for export"}, 
                    status=status.HTTP_404_NOT_FOUND
                )
            
            # Create CSV response
            response = HttpResponse(content_type='text/csv')
            timestamp = timezone.now().strftime('%Y%m%d_%H%M%S')
            filename = f'employees_export_{timestamp}.csv'
            response['Content-Disposition'] = f'attachment; filename="{filename}"'
            
            # Write CSV data
            if data:
                writer = csv.DictWriter(response, fieldnames=data[0].keys())
                writer.writeheader()
                writer.writerows(data)
            
            # Log the export action
            self.log_action(
                request=request,
                action='EXPORT',
                model_name='EmployeeInformation',
                record_id='csv_export',
                changes={
                    'format': 'CSV',
                    'count': len(data),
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
    
    @action(detail=False, methods=['get'],url_name='export-excel',url_path='export-excel')
    def export_excel(self, request):
        """Export employee data as Excel"""

        company_id = request.query_params.get('company_id')
        if not company_id:
            return Response(
                {"error": "Company ID is required for CSV export"}, 
                status=status.HTTP_400_BAD_REQUEST
            )
        
        if not EXCEL_AVAILABLE:
            return Response(
                {"error": "Excel export not available. Please install pandas and openpyxl."}, 
                status=status.HTTP_501_NOT_IMPLEMENTED
            )
        
        try:
            # Get filtered queryset
            queryset = self.apply_filters(self.get_queryset(), request)
            
            # Get export parameters
            include_detailed = request.query_params.get('detailed', 'false').lower() == 'true'
            
            # Get data
            data = self.get_export_data(queryset, include_detailed)
            
            if not data:
                return Response(
                    {"message": "No data found for export"}, 
                    status=status.HTTP_404_NOT_FOUND
                )
            
            # Create Excel file
            output = io.BytesIO()
            
            # Create DataFrame
            df = pd.DataFrame(data)
            
            # Create Excel writer with multiple sheets if detailed
            with pd.ExcelWriter(output, engine='openpyxl') as writer:
                if include_detailed:
                    # Main employee data
                    df.to_excel(writer, sheet_name='Employee Data', index=False)
                    
                    # Get the workbook and worksheet
                    workbook = writer.book
                    worksheet = writer.sheets['Employee Data']
                    
                    # Apply formatting
                    self._format_excel_sheet(worksheet, df)
                    
                    # Add summary sheet
                    summary_data = self._create_summary_data(queryset)
                    summary_df = pd.DataFrame(summary_data)
                    summary_df.to_excel(writer, sheet_name='Summary', index=False)
                    summary_worksheet = writer.sheets['Summary']
                    self._format_excel_sheet(summary_worksheet, summary_df)
                    
                else:
                    # Simple export
                    df.to_excel(writer, sheet_name='Employees', index=False)
                    worksheet = writer.sheets['Employees']
                    self._format_excel_sheet(worksheet, df)
            
            output.seek(0)
            
            # Create response
            response = HttpResponse(
                output.getvalue(),
                content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'
            )
            
            timestamp = timezone.now().strftime('%Y%m%d_%H%M%S')
            filename = f'employees_export_{timestamp}.xlsx'
            response['Content-Disposition'] = f'attachment; filename="{filename}"'
            
            # Log the export action
            self.log_action(
                request=request,
                action='EXPORT',
                model_name='EmployeeInformation',
                record_id='excel_export',
                changes={
                    'format': 'Excel',
                    'count': len(data),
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
    
    @action(detail=False, methods=['get'],url_name='export-pdf',url_path='export-pdf')
    def export_pdf(self, request):
        """Export employee data as PDF"""

        company_id = request.query_params.get('company_id')
        if not company_id:
            return Response(
                {"error": "Company ID is required for CSV export"}, 
                status=status.HTTP_400_BAD_REQUEST
            )
        if not PDF_AVAILABLE:
            return Response(
                {"error": "PDF export not available. Please install reportlab."}, 
                status=status.HTTP_501_NOT_IMPLEMENTED
            )
        
        try:
            # Get filtered queryset
            queryset = self.apply_filters(self.get_queryset(), request)
            
            # Get export parameters
            include_detailed = request.query_params.get('detailed', 'false').lower() == 'true'
            layout = request.query_params.get('layout', 'portrait')  # portrait or landscape
            
            # Get data
            data = self.get_export_data(queryset, include_detailed)
            
            if not data:
                return Response(
                    {"message": "No data found for export"}, 
                    status=status.HTTP_404_NOT_FOUND
                )
            
            # Create PDF
            buffer = io.BytesIO()
            
            # Set page size based on layout
            page_size = landscape(A4) if layout == 'landscape' else A4
            
            doc = SimpleDocTemplate(
                buffer,
                pagesize=page_size,
                rightMargin=0.5*inch,
                leftMargin=0.5*inch,
                topMargin=1*inch,
                bottomMargin=0.5*inch
            )
            
            # Build PDF content
            story = []
            styles = getSampleStyleSheet()
            
            # Title
            title_style = ParagraphStyle(
                'CustomTitle',
                parent=styles['Title'],
                fontSize=16,
                spaceAfter=30,
                alignment=1  # Center alignment
            )
            
            timestamp = timezone.now().strftime('%Y-%m-%d %H:%M:%S')
            title = Paragraph(f"Employee Export Report<br/><font size=12>Generated on: {timestamp}</font>", title_style)
            story.append(title)
            story.append(Spacer(1, 20))
            
            # Summary information
            summary_info = [
                ['Total Employees:', str(len(data))],
                ['Export Type:', 'Detailed' if include_detailed else 'Basic'],
                ['Layout:', layout.title()],
            ]
            
            # Add filter information
            if request.query_params.get('company_id'):
                try:
                    company = Company.objects.get(pk=request.query_params.get('company_id'))
                    summary_info.append(['Company Filter:', company.name])
                except:
                    pass
            
            summary_table = Table(summary_info)
            summary_table.setStyle(TableStyle([
                ('BACKGROUND', (0, 0), (0, -1), colors.lightgrey),
                ('TEXTCOLOR', (0, 0), (-1, -1), colors.black),
                ('ALIGN', (0, 0), (-1, -1), 'LEFT'),
                ('FONTNAME', (0, 0), (-1, -1), 'Helvetica'),
                ('FONTSIZE', (0, 0), (-1, -1), 10),
                ('BOTTOMPADDING', (0, 0), (-1, -1), 12),
                ('GRID', (0, 0), (-1, -1), 1, colors.black)
            ]))
            
            story.append(summary_table)
            story.append(Spacer(1, 30))
            
            # Employee data table
            if include_detailed:
                # Select key fields for PDF to avoid overcrowding
                pdf_fields = [
                    'employee_id', 'employee_first_name', 'employee_last_name',
                    'company_name', 'department_name', 'designation_name',
                    'employee_status', 'personal_contact', 'personal_email'
                ]
                
                headers = [field.replace('_', ' ').title() for field in pdf_fields]
                table_data = [headers]
                
                for employee in data:
                    row = []
                    for field in pdf_fields:
                        value = str(employee.get(field, ''))
                        # Truncate long values
                        if len(value) > 20:
                            value = value[:17] + '...'
                        row.append(value)
                    table_data.append(row)
            else:
                # Basic fields
                headers = ['Employee ID', 'Full Name', 'Company', 'Department', 'Status']
                table_data = [headers]
                
                for employee in data:
                    full_name = f"{employee.get('employee_first_name', '')} {employee.get('employee_last_name', '')}".strip()
                    row = [
                        employee.get('employee_id', ''),
                        full_name,
                        employee.get('employee_company_name', ''),
                        employee.get('employee_department_name', ''),
                        employee.get('employee_status', '')
                    ]
                    table_data.append(row)
            
            # Create table
            table = Table(table_data)
            table.setStyle(TableStyle([
                # Header style
                ('BACKGROUND', (0, 0), (-1, 0), colors.darkblue),
                ('TEXTCOLOR', (0, 0), (-1, 0), colors.whitesmoke),
                ('ALIGN', (0, 0), (-1, -1), 'CENTER'),
                ('FONTNAME', (0, 0), (-1, 0), 'Helvetica-Bold'),
                ('FONTSIZE', (0, 0), (-1, 0), 9),
                ('BOTTOMPADDING', (0, 0), (-1, 0), 12),
                
                # Data style
                ('BACKGROUND', (0, 1), (-1, -1), colors.beige),
                ('TEXTCOLOR', (0, 1), (-1, -1), colors.black),
                ('FONTNAME', (0, 1), (-1, -1), 'Helvetica'),
                ('FONTSIZE', (0, 1), (-1, -1), 8),
                ('GRID', (0, 0), (-1, -1), 1, colors.black),
                
                # Alternating row colors
                ('ROWBACKGROUNDS', (0, 1), (-1, -1), [colors.white, colors.lightgrey]),
            ]))
            
            story.append(table)
            
            # Build PDF
            doc.build(story)
            
            buffer.seek(0)
            
            # Create response
            response = HttpResponse(buffer.getvalue(), content_type='application/pdf')
            timestamp = timezone.now().strftime('%Y%m%d_%H%M%S')
            filename = f'employees_export_{timestamp}.pdf'
            response['Content-Disposition'] = f'attachment; filename="{filename}"'
            
            # Log the export action
            self.log_action(
                request=request,
                action='EXPORT',
                model_name='EmployeeInformation',
                record_id='pdf_export',
                changes={
                    'format': 'PDF',
                    'count': len(data),
                    'detailed': include_detailed,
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
    
    def _format_excel_sheet(self, worksheet, df):
        """Apply formatting to Excel worksheet"""
        # Header formatting
        header_font = Font(bold=True, color='FFFFFF')
        header_fill = PatternFill(start_color='366092', end_color='366092', fill_type='solid')
        
        for cell in worksheet[1]:
            cell.font = header_font
            cell.fill = header_fill
            cell.alignment = Alignment(horizontal='center', vertical='center')
        
        # Auto-adjust column widths
        for column in worksheet.columns:
            max_length = 0
            column_letter = column[0].column_letter
            
            for cell in column:
                try:
                    if len(str(cell.value)) > max_length:
                        max_length = len(str(cell.value))
                except:
                    pass
            
            adjusted_width = min(max_length + 2, 50)
            worksheet.column_dimensions[column_letter].width = adjusted_width
        
        # Add borders
        thin_border = Border(
            left=Side(style='thin'),
            right=Side(style='thin'),
            top=Side(style='thin'),
            bottom=Side(style='thin')
        )
        
        for row in worksheet.iter_rows(min_row=1, max_row=len(df) + 1):
            for cell in row:
                cell.border = thin_border
    
    def _create_summary_data(self, queryset):
        """Create summary data for detailed export"""
        summary = []
        
        # Count by status
        status_counts = {}
        for employee in queryset:
            status = employee.employee_status
            status_counts[status] = status_counts.get(status, 0) + 1
        
        summary.append({'Metric': 'Employees by Status', 'Value': ''})
        for status, count in status_counts.items():
            summary.append({'Metric': f'  {status}', 'Value': count})
        
        # Count by department
        dept_counts = {}
        for employee in queryset:
            dept = employee.employee_department.name if employee.employee_department else 'No Department'
            dept_counts[dept] = dept_counts.get(dept, 0) + 1
        
        summary.append({'Metric': '', 'Value': ''})  # Empty row
        summary.append({'Metric': 'Employees by Department', 'Value': ''})
        for dept, count in sorted(dept_counts.items()):
            summary.append({'Metric': f'  {dept}', 'Value': count})
        
        return summary
    
    @action(detail=False, methods=['get'],url_name='export-formats',url_path='export-formats')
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
    
    @action(detail=False, methods=['get'], url_name='export-preview', url_path='export-preview')
    def export_preview(self, request):
        """Preview export data without downloading"""
        try:
            # Get filtered queryset (limit to first 10 for preview)
            company_id = request.query_params.get('company_id')
            if not company_id:
                return Response(
                    {"error": "Company ID is required for CSV export"}, 
                    status=status.HTTP_400_BAD_REQUEST
                )
            limit_rate = int(request.query_params.get('limit_rate', '10'))
            queryset = self.apply_filters(self.get_queryset(), request)[:limit_rate]
            
            include_detailed = request.query_params.get('detailed', 'false').lower() == 'true'
            
            # Get data
            data = self.get_export_data(queryset, include_detailed)
            
            preview_info = {
                'total_records_found': self.apply_filters(self.get_queryset(), request).count(),
                'preview_records': len(data),
                'fields': list(data[0].keys()) if data else [],
                'sample_data': data[:limit_rate], 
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