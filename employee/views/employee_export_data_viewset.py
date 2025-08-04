from rest_framework import viewsets, status
from rest_framework.decorators import action
from rest_framework.response import Response
from rest_framework.permissions import IsAuthenticated, AllowAny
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
        queryset = queryset.order_by('employee_id')
        
        return queryset
    
    def get_export_data(self, queryset, include_detailed=False):
        """Get formatted data for export with proper names instead of PKs"""
        data = []
        
        for employee in queryset:
            if include_detailed:
                record = self._get_detailed_employee_data(employee)
            else:
                record = self._get_basic_employee_data(employee)
            data.append(record)
        
        return data
    
    def _get_basic_employee_data(self, employee):
        """Get basic employee data with proper names"""
        return {
            'employee_id': employee.employee_id or '',
            'employee_first_name': employee.employee_first_name or '',
            'employee_middle_name': employee.employee_middle_name or '',
            'employee_last_name': employee.employee_last_name or '',
            'full_name': f"{employee.employee_first_name or ''} {employee.employee_middle_name or ''} {employee.employee_last_name or ''}".replace('  ', ' ').strip(),
            'employee_status': employee.employee_status or '',
            'employee_hiring_date': employee.employee_hiring_date.strftime('%Y-%m-%d') if employee.employee_hiring_date else '',
            'employee_joining_date': employee.employee_joining_date.strftime('%Y-%m-%d') if employee.employee_joining_date else '',
            'employee_termination_date': employee.employee_termination_date.strftime('%Y-%m-%d') if employee.employee_termination_date else '',
            'company_name': employee.employee_company.name if employee.employee_company else '',
            'department_name': employee.employee_department.name if employee.employee_department else '',
            'designation_name': employee.employee_designation.title if employee.employee_designation else '',
            'appointment_location_name': employee.employee_appointment_location.name if employee.employee_appointment_location else '',
            'working_location_name': employee.employee_working_location.name if employee.employee_working_location else '',
        }
    
    def _get_detailed_employee_data(self, employee):
        """Get detailed employee data with all related information"""
        # Start with basic data
        record = self._get_basic_employee_data(employee)
        
        # Add personal information
        try:
            personal_info = employee.employeepersonalinformation
            record.update({
                'gender': personal_info.employee_gender or '',
                'fathers_name': personal_info.employee_fathers_name or '',
                'mothers_name': personal_info.employee_mothers_name or '',
                'marital_status': personal_info.employee_marital_status or '',
                'spouse_name': personal_info.employee_spouse_name or '',
                'blood_group': personal_info.employee_blood_group or '',
                'date_of_birth': personal_info.employee_date_of_birth.strftime('%Y-%m-%d') if personal_info.employee_date_of_birth else '',
            })
            record['full_name'] = f"{employee.employee_first_name or ''} {employee.employee_middle_name or ''} {employee.employee_last_name or ''}".replace('  ', ' ').strip()

        except:
            record.update({
                'gender': '',
                'fathers_name': '',
                'mothers_name': '',
                'marital_status': '',
                'spouse_name': '',
                'blood_group': '',
                'date_of_birth': '',
            })
            record['full_name'] = ''
        
        # Add contact information
        try:
            contact_info = employee.employeecontactinformation
            record.update({
                'personal_contact': contact_info.employee_personal_contact_no or '',
                'alternative_contact': contact_info.employee_alternative_contact_no or '',
                'office_contact': contact_info.employee_office_contact_no or '',
                'personal_email': contact_info.employee_personal_email or '',
                'office_email': contact_info.employee_office_email or '',
                'present_address': contact_info.employee_present_address or '',
                'permanent_address': contact_info.employee_permanent_address or '',
            })
        except:
            record.update({
                'personal_contact': '',
                'alternative_contact': '',
                'office_contact': '',
                'personal_email': '',
                'office_email': '',
                'present_address': '',
                'permanent_address': '',
            })
        
        # Add educational information
        try:
            education_info = employee.employeeeducationalinformation
            record.update({
                'highest_degree': education_info.employee_highest_achieved_degree or '',
                'institution_name': education_info.employee_highest_achieving_institution_name or '',
            })
        except:
            record.update({
                'highest_degree': '',
                'institution_name': '',
            })
        
        # Add nationality information
        try:
            nationality_info = employee.employeenationalityinformation
            record.update({
                'nationality': nationality_info.employee_nationality or '',
                'national_id': nationality_info.employee_national_id or '',
                'passport_number': nationality_info.employee_passport_number or '',
                'ssn': nationality_info.employe_ssn or '',
            })
        except:
            record.update({
                'nationality': '',
                'national_id': '',
                'passport_number': '',
                'ssn': '',
            })
        
        # Add bank information
        try:
            bank_info = employee.employeebankinformation
            record.update({
                'bank_name': bank_info.bank_name or '',
                'branch_name': bank_info.branch_name or '',
                'bank_address': bank_info.bank_address or '',
                'account_holder_name': bank_info.account_holder_name or '',
                'account_number': bank_info.account_number or '',
                'account_type': bank_info.account_type or '',
            })
        except:
            record.update({
                'bank_name': '',
                'branch_name': '',
                'bank_address': '',
                'account_holder_name': '',
                'account_number': '',
                'account_type': '',
            })
        
        # Add work experience
        try:
            work_experience = employee.employeeworkexperience
            record.update({
                'previous_organization': work_experience.employee_previous_organization_name or '',
                'previous_designation': work_experience.employee_previous_organization_designation or '',
                'previous_joining_date': work_experience.employee_previous_organization_joining_date.strftime('%Y-%m-%d') if work_experience.employee_previous_organization_joining_date else '',
                'previous_leaving_date': work_experience.employee_previous_organization_leaving_date.strftime('%Y-%m-%d') if work_experience.employee_previous_organization_leaving_date else '',
            })
        except:
            record.update({
                'previous_organization': '',
                'previous_designation': '',
                'previous_joining_date': '',
                'previous_leaving_date': '',
            })
        
        # Add medical history
        try:
            medical_info = employee.employeemedicalhistory
            record.update({
                'asthma_history': 'Yes' if medical_info.asthma_history else 'No',
                'diabetes_history': 'Yes' if medical_info.diabetes_history else 'No',
                'heart_disease_history': 'Yes' if medical_info.heart_disease_history else 'No',
                'epilepsy_history': 'Yes' if medical_info.epilepsy_history else 'No',
                'kidney_disease_history': 'Yes' if medical_info.kidney_disease_history else 'No',
                'blood_pressure_history': 'Yes' if medical_info.blood_pressure_history else 'No',
                'allergy_history': medical_info.allergy_history or '',
            })
        except:
            record.update({
                'asthma_history': 'No',
                'diabetes_history': 'No',
                'heart_disease_history': 'No',
                'epilepsy_history': 'No',
                'kidney_disease_history': 'No',
                'blood_pressure_history': 'No',
                'allergy_history': '',
            })
        
        # Add police case information
        try:
            police_info = employee.employeepolicecaseinformation
            record.update({
                'police_case_history': 'Yes' if police_info.police_case_history else 'No',
                'police_case_description': police_info.police_case_description or '',
            })
        except:
            record.update({
                'police_case_history': 'No',
                'police_case_description': '',
            })
        
        return record
    
    def _generate_filename(self, request, format_type):
        """Generate filename with company name and filters"""
        # Human readable timestamp
        timestamp = timezone.now().strftime('%b-%d-%Y_%I-%M-%S-%p')  # e.g., Aug-02-2024_02-30-22-PM
        
        # Build filter parts
        filter_parts = []

        company_id = request.query_params.get('company_id')
        if company_id:
            try:
                company = Company.objects.get(pk=company_id)
                company_name = company.name
                filter_parts.append(f"{company_name}")
            except Company.DoesNotExist:
                filter_parts.append(f"company_{company_id}")
        
        # Department filter
        department_id = request.query_params.get('department_id')
        if department_id:
            try:
                department = CompanyDepartment.objects.get(pk=department_id)
                dept_name = ''.join(c for c in department.name if c.isalnum() or c in (' ', '-', '_')).replace(' ', '_')
                filter_parts.append(f"{dept_name}")
            except CompanyDepartment.DoesNotExist:
                filter_parts.append(f"dept_{department_id}")
        
        # Location filter
        location_id = request.query_params.get('location_id')
        if location_id:
            try:
                location = CompanyLocation.objects.get(pk=location_id)
                loc_name = ''.join(c for c in location.name if c.isalnum() or c in (' ', '-', '_')).replace(' ', '_')
                filter_parts.append(f"{loc_name}")
            except CompanyLocation.DoesNotExist:
                filter_parts.append(f"loc_{location_id}")
        
        # Status filter
        status_filter = request.query_params.get('status')
        if status_filter:
            filter_parts.append(f"status_{status_filter}")
        
        # Date range filters
        hire_date_from = request.query_params.get('hire_date_from')
        hire_date_to = request.query_params.get('hire_date_to')
        if hire_date_from or hire_date_to:
            date_part = "dates"
            if hire_date_from:
                date_part += f"_from_{hire_date_from}"
            if hire_date_to:
                date_part += f"_to_{hire_date_to}"
            filter_parts.append(date_part)
        
        # Search filter
        search = request.query_params.get('search')
        if search:
            search_clean = ''.join(c for c in search if c.isalnum())[:10]  # Limit length
            filter_parts.append(f"{search_clean}")
        
        # Detailed flag
        include_detailed = request.query_params.get('detailed', 'false').lower() == 'true'
        if include_detailed:
            filter_parts.append("detailed")
        
        # Combine parts
        filters_str = "_".join(filter_parts) if filter_parts else "all"
        
        # Create filename in the format: Employee_query_filters_timestamp.extension
        filename = f"{filters_str}_{timestamp}_employee_details.{format_type}"
        
        return filename
    
    def _get_column_mapping(self):
        """Define column name mappings and columns to exclude"""
        # Column name mappings (original_name: display_name)
        column_mapping = {
            'id': 'SL no.',
            'employee_id': 'Employee ID',
            'employee_first_name': 'First Name',
            'employee_middle_name': 'Middle Name',
            'employee_last_name': 'Last Name',
            'full_name': 'Full Name',
            'employee_status': 'Status',
            'employee_hiring_date': 'Hire Date',
            'employee_joining_date': 'Join Date',
            'employee_termination_date': 'Termination Date',
            'company_name': 'Company',
            'department_name': 'Department',
            'designation_name': 'Designation',
            'appointment_location_name': 'Appointment Location',
            'working_location_name': 'Working Location',
            'gender': 'Gender',
            'fathers_name': 'Father\'s Name',
            'mothers_name': 'Mother\'s Name',
            'marital_status': 'Marital Status',
            'spouse_name': 'Spouse Name',
            'blood_group': 'Blood Group',
            'date_of_birth': 'Date of Birth',
            'personal_contact': 'Phone Number',
            'alternative_contact': 'Alternative Phone',
            'office_contact': 'Office Phone',
            'personal_email': 'Personal Email',
            'office_email': 'Office Email',
            'present_address': 'Present Address',
            'permanent_address': 'Permanent Address',
            'highest_degree': 'Highest Degree',
            'institution_name': 'Institution',
            'nationality': 'Nationality',
            'national_id': 'National ID',
            'passport_number': 'Passport Number',
            'ssn': 'SSN',
            'bank_name': 'Bank Name',
            'branch_name': 'Branch Name',
            'bank_address': 'Bank Address',
            'account_holder_name': 'Account Holder',
            'account_number': 'Account Number',
            'account_type': 'Account Type',
            'previous_organization': 'Previous Company',
            'previous_designation': 'Previous Position',
            'previous_joining_date': 'Previous Join Date',
            'previous_leaving_date': 'Previous Leave Date',
            'asthma_history': 'Asthma History',
            'diabetes_history': 'Diabetes History',
            'heart_disease_history': 'Heart Disease History',
            'epilepsy_history': 'Epilepsy History',
            'kidney_disease_history': 'Kidney Disease History',
            'blood_pressure_history': 'Blood Pressure History',
            'allergy_history': 'Allergy History',
            'police_case_history': 'Police Case History',
            'police_case_description': 'Police Case Description',
        }
        
        # Columns to exclude from export
        excluded_columns = [
            'employee_first_name', 
            'employee_last_name',       
            'employee_middle_name',
            'employee_termination_date', 
            'spouse_name',
            'mothers_name', 
            'alternative_contact',  
            'ssn',  
            'allergy_history',  
            'police_case_description',  
            'highest_degree',
            'institution_name',
            'passport_number',
            'ssn',
            'bank_address',
            'previous_organization',
            'previous_designation',
            'previous_joining_date',
            'previous_leaving_date',
            'asthma_history',
            'diabetes_history',
            'heart_disease_history',
            'epilepsy_history',
            'kidney_disease_history',
            'blood_pressure_history',
            'police_case_history'
            ]
        
        return column_mapping, excluded_columns
    
    def _process_export_data(self, data, include_detailed=False):
        """Process data with column mapping and exclusions"""
        if not data:
            return data
        
        column_mapping, excluded_columns = self._get_column_mapping()
        
        processed_data = []
        for index, record in enumerate(data, start=1): 
            new_record = {}
            new_record['SL no.'] = index
            for key, value in record.items():
                # Skip excluded columns
                if key in excluded_columns:
                    continue
                
                # Use mapped name if available, otherwise use original
                display_name = column_mapping.get(key, key.replace('_', ' ').title())
                new_record[display_name] = value
            
            processed_data.append(new_record)
        
        return processed_data
    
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
            
            queryset_result = self.apply_filters(self.get_queryset(), request)
            if isinstance(queryset_result, dict) and 'error' in queryset_result:
                return Response(queryset_result, status=status.HTTP_400_BAD_REQUEST)
            
            # Get export parameters
            include_detailed = request.query_params.get('detailed', 'false').lower() == 'true'
            
            # Get data
            data = self.get_export_data(queryset_result, include_detailed)
            
            if not data:
                return Response(
                    {"message": "No data found for export"}, 
                    status=status.HTTP_404_NOT_FOUND
                )
            
            # Process data with column mapping and exclusions
            processed_data = self._process_export_data(data, include_detailed)
            
            # Create CSV response
            response = HttpResponse(content_type='text/csv')
            filename = self._generate_filename(request, 'csv')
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
            queryset_result = self.apply_filters(self.get_queryset(), request)
            if isinstance(queryset_result, dict) and 'error' in queryset_result:
                return Response(queryset_result, status=status.HTTP_400_BAD_REQUEST)
            
            # Get export parameters
            include_detailed = request.query_params.get('detailed', 'false').lower() == 'true'
            
            # Get data
            data = self.get_export_data(queryset_result, include_detailed)
            
            if not data:
                return Response(
                    {"message": "No data found for export"}, 
                    status=status.HTTP_404_NOT_FOUND
                )
            
            # Process data with column mapping and exclusions
            processed_data = self._process_export_data(data, include_detailed)
            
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
                    self._format_excel_sheet(worksheet, df)
                    
                    # Add summary sheet
                    summary_data = self._create_summary_data(queryset_result)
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
            
            filename = self._generate_filename(request, 'xlsx')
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
            queryset_result = self.apply_filters(self.get_queryset(), request)
            if isinstance(queryset_result, dict) and 'error' in queryset_result:
                return Response(queryset_result, status=status.HTTP_400_BAD_REQUEST)
            
            # Get export parameters
            include_detailed = request.query_params.get('detailed', 'false').lower() == 'true'
            layout = request.query_params.get('layout', 'portrait')  # portrait or landscape
            
            # Get data
            data = self.get_export_data(queryset_result, include_detailed)
            
            if not data:
                return Response(
                    {"message": "No data found for export"}, 
                    status=status.HTTP_404_NOT_FOUND
                )
            
            # Process data with column mapping and exclusions
            processed_data = self._process_export_data(data, include_detailed)
            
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
                ['Total Employees:', str(len(processed_data))],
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
            if include_detailed and processed_data:
                # Select key fields for PDF to avoid overcrowding
                pdf_fields = [
                    'Employee ID', 'First Name', 'Last Name',
                    'Company', 'Department', 'Designation',
                    'Status', 'Phone Number', 'Personal Email'
                ]
                
                # Filter available fields
                available_fields = [field for field in pdf_fields if field in processed_data[0].keys()]
                headers = available_fields
                table_data = [headers]
                
                for employee in processed_data:
                    row = []
                    for field in available_fields:
                        value = str(employee.get(field, ''))
                        # Truncate long values
                        if len(value) > 20:
                            value = value[:17] + '...'
                        row.append(value)
                    table_data.append(row)
            else:
                # Basic fields
                headers = ['Employee ID', 'First Name', 'Last Name', 'Company', 'Department', 'Status']
                table_data = [headers]
                
                for employee in processed_data:
                    row = [
                        employee.get('Employee ID', ''),
                        employee.get('First Name', ''),
                        employee.get('Last Name', ''),
                        employee.get('Company', ''),
                        employee.get('Department', ''),
                        employee.get('Status', '')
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
            filename = self._generate_filename(request, 'pdf')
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
            
            limit_rate = int(request.query_params.get('limit_rate', '10'))
            queryset_result = self.apply_filters(self.get_queryset(), request)
            
            if isinstance(queryset_result, dict) and 'error' in queryset_result:
                return Response(queryset_result, status=status.HTTP_400_BAD_REQUEST)
            
            limited_queryset = queryset_result[:limit_rate]
            include_detailed = request.query_params.get('detailed', 'false').lower() == 'true'
            
            # Get data
            data = self.get_export_data(limited_queryset, include_detailed)
            
            # Process data with column mapping and exclusions
            processed_data = self._process_export_data(data, include_detailed)
            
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