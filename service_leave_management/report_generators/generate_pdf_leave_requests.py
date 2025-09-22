import os,io
import traceback
from datetime import datetime
from typing import Dict, List, Optional, Tuple, Any
from django.http import HttpResponse, Http404
from django.conf import settings
from django.db import transaction
from django.contrib.auth import get_user_model
from django.shortcuts import get_object_or_404
from django.core.exceptions import ValidationError

from reportlab.lib import colors
from reportlab.lib.pagesizes import A4, letter
from reportlab.lib.units import inch, cm, mm
from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
from reportlab.lib.enums import TA_LEFT, TA_CENTER, TA_RIGHT, TA_JUSTIFY
from reportlab.platypus import (
    SimpleDocTemplate, Paragraph, Spacer, Table, TableStyle, 
    PageBreak, Frame, NextPageTemplate, PageTemplate, Image
)
from reportlab.pdfgen import canvas
from reportlab.lib.utils import ImageReader

from ..models import (
    LeaveRequest, LeaveRequestApproval, CompanyLeaveSignatoryLayer
)
from ..utils import ServiceLeaveManagementUtils

from employee.models import EmployeeBasicInformation,EmployeeContactInformation
from business_company.models import Company
from audit.models import CRUDLog
from audit.utils import AuditLogMixin

User=get_user_model()

class LeaveRequestPDFGenerator(AuditLogMixin):
    """
    Comprehensive PDF generator for leave request forms with dynamic data population,
    signatory layers, company branding, and CRUD operation logging.
    """
    # PDF Configuration
    PAGE_SIZE = A4
    PAGE_WIDTH, PAGE_HEIGHT = PAGE_SIZE
    MARGIN_LEFT = 1 * inch
    MARGIN_RIGHT = 1 * inch
    MARGIN_TOP = 1 * inch
    MARGIN_BOTTOM = 1 * inch
    
    # Company branding configuration
    LOGO_MAX_WIDTH = 120
    LOGO_MAX_HEIGHT = 80
    
    # Form styling
    FORM_STYLES = {
        'title': ParagraphStyle(
            'CustomTitle',
            parent=getSampleStyleSheet()['Title'],
            fontSize=18,
            spaceAfter=20,
            alignment=TA_CENTER,
            fontName='Helvetica-Bold',
            textColor=colors.black
        ),
        'company_header': ParagraphStyle(
            'CompanyHeader',
            parent=getSampleStyleSheet()['Normal'],
            fontSize=12,
            alignment=TA_CENTER,
            fontName='Helvetica-Bold',
            spaceAfter=10
        ),
        'section_header': ParagraphStyle(
            'SectionHeader',
            parent=getSampleStyleSheet()['Heading2'],
            fontSize=14,
            fontName='Helvetica-Bold',
            spaceAfter=8,
            spaceBefore=15,
            textColor=colors.black
        ),
        'field_label': ParagraphStyle(
            'FieldLabel',
            parent=getSampleStyleSheet()['Normal'],
            fontSize=10,
            fontName='Helvetica-Bold',
            spaceAfter=3
        ),
        'field_value': ParagraphStyle(
            'FieldValue',
            parent=getSampleStyleSheet()['Normal'],
            fontSize=10,
            fontName='Helvetica',
            spaceAfter=8
        ),
        'signature_section': ParagraphStyle(
            'SignatureSection',
            parent=getSampleStyleSheet()['Normal'],
            fontSize=10,
            fontName='Helvetica',
            alignment=TA_CENTER,
            spaceAfter=5
        )
    }
    def __init__(self, request=None, company_logo_path: Optional[str] = None):
        """
        Initialize the PDF generator.
        
        Args:
            request: Django request object for audit logging
            company_logo_path: Path to company logo file
        """
        self.request = request
        self.company_logo_path = company_logo_path
        self.styles = getSampleStyleSheet()
        self._setup_custom_styles()
        
    def _setup_custom_styles(self):
        """Setup custom styles for the PDF document."""
        for style_name, style_obj in self.FORM_STYLES.items():
            self.styles.add(style_obj)
    
    def _get_company_logo(self, company: Company) -> Optional[ImageReader]:
        """
        Get company logo for PDF header.
        
        Args:
            company: Company instance
            
        Returns:
            ImageReader object or None if logo not found
        """
        try:
            if self.company_logo_path and os.path.exists(self.company_logo_path):
                return ImageReader(self.company_logo_path)
            
            if hasattr(company, 'logo') and company.logo:
                return ImageReader(company.logo.path)
                
            # Default logo path
            default_logo_path = os.path.join(
                settings.STATIC_ROOT if settings.STATIC_ROOT else settings.STATICFILES_DIRS[0],
                "images",
                "nexora.png"
            )            
            if os.path.exists(default_logo_path):
                return ImageReader(default_logo_path)
                
        except Exception as e:
            print(f"Error loading company logo: {e}")
                        
        return None

    def _create_header_table(self, company: Company, logo_image: Optional[ImageReader]) -> Table:
        """
        Create the header section with company logo and information.
        
        Args:
            company: Company instance
            logo_image: Logo image reader
            
        Returns:
            Table object for header
        """
        if logo_image:
            # Create a table with logo and company info
            logo_cell = Image(logo_image, width=self.LOGO_MAX_WIDTH, height=self.LOGO_MAX_HEIGHT)
            company_info = [
                Paragraph(f"<b>{company.name.upper()}</b>", self.FORM_STYLES['company_header']),
                Paragraph("First Class Government Contractor", self.FORM_STYLES['company_header'])
            ]
            
            header_data = [[logo_cell, company_info]]
            header_table = Table(header_data, colWidths=[2*inch, 4*inch])
            header_table.setStyle(TableStyle([
                ('ALIGN', (0, 0), (-1, -1), 'CENTER'),
                ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
                ('LEFTPADDING', (0, 0), (-1, -1), 10),
                ('RIGHTPADDING', (0, 0), (-1, -1), 10),
            ]))
        else:
            # Header without logo
            company_info = Paragraph(
                f"<b>{company.name.upper()}</b><br/>First Class Government Contractor",
                self.FORM_STYLES['company_header']
            )
            header_data = [[company_info]]
            header_table = Table(header_data, colWidths=[6*inch])
            header_table.setStyle(TableStyle([
                ('ALIGN', (0, 0), (-1, -1), 'CENTER'),
                ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
            ]))
            
        return header_table
    
    def _create_employee_info_section(self, leave_request: LeaveRequest) -> List:
        """
        Create employee information section.
        
        Args:
            leave_request: LeaveRequest instance
            
        Returns:
            List of flowables for employee info section
        """
        employee = leave_request.employee
        replacement = leave_request.replacement_employee
        # Get additional employee information
        try:
            contact_info = EmployeeContactInformation.objects.get(employee_id=employee)
            work_info = EmployeeBasicInformation.objects.get(employee_id=employee)
        except:
            contact_info = None
            work_info = None
        
        # Employee basic information table
        employee_data = [
            ['Name:', employee.employee_full_name or '', 'Employee ID:', employee.employee_id or ''],
            ['Designation:', getattr(work_info, 'employee_designation', '') if work_info else '', 
             'Department:', getattr(work_info, 'employee_department', '') if work_info else ''],
            ['Site Name:', getattr(work_info, 'employee_working_location', '') if work_info else '', 
             'Replacement:', replacement.employee_full_name() or '' if replacement else '', 'Employee ID:',replacement.employee_id or '' if replacement else ''],
            ['Contact No (In case of emergency):', getattr(contact_info, 'employee_personal_contact_no', '') if contact_info else '', '', '']
        ]
        
        employee_table = Table(employee_data, colWidths=[1.5*inch, 2*inch, 1.5*inch, 2*inch])
        employee_table.setStyle(TableStyle([
            ('FONTNAME', (0, 0), (-1, -1), 'Helvetica'),
            ('FONTSIZE', (0, 0), (-1, -1), 10),
            ('FONTNAME', (0, 0), (0, -1), 'Helvetica-Bold'),  # First column bold
            ('FONTNAME', (2, 0), (2, -1), 'Helvetica-Bold'),  # Third column bold
            ('ALIGN', (0, 0), (-1, -1), 'LEFT'),
            ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
            ('BOTTOMPADDING', (0, 0), (-1, -1), 8),
            ('TOPPADDING', (0, 0), (-1, -1), 8),
            ('GRID', (0, 0), (-1, -1), 0.5, colors.black),
        ]))
        
        return [employee_table, Spacer(1, 15)]
    
    def _create_leave_details_section(self, leave_request: LeaveRequest) -> List:
        """
        Create leave details section.
        
        Args:
            leave_request: LeaveRequest instance
            
        Returns:
            List of flowables for leave details section
        """
        flowables = []
        
        # Leave Type section
        leave_types_text = f"Leave Type: &nbsp;<u>{leave_request.leave_policy.leave_type}</u>"
        leave_type_para = Paragraph(leave_types_text, self.FORM_STYLES['field_label'])
        flowables.extend([leave_type_para, Spacer(1, 10)])
        
        # Leave Requested section
        leave_requested_header = Paragraph("<b>Leave Requested:</b>", self.FORM_STYLES['field_label'])
        flowables.append(leave_requested_header)
        
        leave_request_data = [
            ['From: ', leave_request.leave_start_date.strftime('%d/%m/%Y'), 'To: ', 
             leave_request.leave_end_date.strftime('%d/%m/%Y'), 
             'No. of days: ', str(leave_request.leave_days)]
        ]
        
        leave_request_table = Table(leave_request_data, colWidths=[0.8*inch, 1.5*inch, 0.5*inch, 1.5*inch, 1*inch, 1*inch])
        
        leave_request_table.setStyle(TableStyle([
            ('FONTNAME', (0, 0), (-1, -1), 'Helvetica'),
            ('FONTSIZE', (0, 0), (-1, -1), 10),
            ('FONTNAME', (0, 0), (0, -1), 'Helvetica-Bold'),
            ('FONTNAME', (2, 0), (2, -1), 'Helvetica-Bold'),
            ('FONTNAME', (4, 0), (4, -1), 'Helvetica-Bold'),
            ('ALIGN', (0, 0), (-1, -1), 'LEFT'),
            ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
            ('BOTTOMPADDING', (0, 0), (-1, -1), 5),
        ]))
        
        flowables.extend([leave_request_table, Spacer(1, 10)])
        return_date = leave_request.return_date.strftime('%d/%m/%Y') if leave_request.return_date else 'N/A'

        return_date_text = f"Date of returning to work: {return_date}"
        return_date_para = Paragraph(return_date_text, self.FORM_STYLES['field_label'])
        flowables.extend([return_date_para, Spacer(1, 15)])
        
        return flowables

    def _create_leave_balance_section(self, leave_request: LeaveRequest) -> List:
        """
        Create previous availed leave section.
        
        Args:
            leave_request: LeaveRequest instance
            
        Returns:
            List of flowables for leave balance section
        """
        flowables = []
        # Section header
        balance_header = Paragraph("<b>Previous availed leave (No of Days):</b>", self.FORM_STYLES['field_label'])
        flowables.append(balance_header)
        
        employee_leave_balance_for_year=ServiceLeaveManagementUtils.calculate_leave_balance_for_year(current_year=datetime.now().year,employee=leave_request.employee)
        
        balance_data=[]
        
        for policy,balance in employee_leave_balance_for_year.items():
            balance_data.append([
                f"{policy} ({balance['total_allocated']})",
            ])
            balance_data.append([
                f"{balance['used_leave']}",
            ])
        
        balance_table = Table(balance_data, colWidths=[1.5*inch, 1.5*inch, 2*inch, 1.5*inch])
        balance_table.setStyle(TableStyle([
            ('FONTNAME', (0, 0), (-1, -1), 'Helvetica'),
            ('FONTSIZE', (0, 0), (-1, -1), 10),
            ('FONTNAME', (0, 0), (-1, 0), 'Helvetica-Bold'),
            ('ALIGN', (0, 0), (-1, -1), 'CENTER'),
            ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
            ('GRID', (0, 0), (-1, -1), 0.5, colors.black),
            ('BACKGROUND', (0, 0), (-1, 0), colors.lightgrey),
            ('BOTTOMPADDING', (0, 0), (-1, -1), 8),
            ('TOPPADDING', (0, 0), (-1, -1), 8),
        ]))
        
        flowables.extend([balance_table, Spacer(1, 15)])
        return flowables
    
    def _create_reason_section(self, leave_request: LeaveRequest) -> List:
        """
        Create reason for leave section.
        
        Args:
            leave_request: LeaveRequest instance
            
        Returns:
            List of flowables for reason section
        """
        flowables = []
        
        reason_header = Paragraph("<b>Reason for Leave:</b>", self.FORM_STYLES['section_header'])
        flowables.append(reason_header)
        
        # Reason text with some space for writing
        reason_text = leave_request.leave_reason or ''
        reason_para = Paragraph(f"{reason_text}", self.FORM_STYLES['field_value'])
        flowables.extend([reason_para, Spacer(1, 30)])          
        # Applicant signature section
        signature_data = [
            ['Date: _______________', 'Applicant\'s Signature', '___________________']
        ]
        
        signature_table = Table(signature_data, colWidths=[2*inch, 2*inch, 2*inch])
        signature_table.setStyle(TableStyle([
            ('FONTNAME', (0, 0), (-1, -1), 'Helvetica'),
            ('FONTSIZE', (0, 0), (-1, -1), 10),
            ('ALIGN', (0, 0), (0, -1), 'LEFT'),
            ('ALIGN', (1, 0), (1, -1), 'CENTER'),
            ('ALIGN', (2, 0), (2, -1), 'RIGHT'),
            ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
            ('BOTTOMPADDING', (0, 0), (-1, -1), 5),
        ]))
        
        flowables.extend([signature_table, Spacer(1, 20)])
        return flowables
    
    def _create_signatory_section(self, leave_request: LeaveRequest) -> List:
        """
        Create signatory layers section for approvals.
        
        Args:
            leave_request: LeaveRequest instance
            
        Returns:
            List of flowables for signatory section
        """
        flowables = []
        
        # Recommended By section header
        recommended_header = Paragraph("<b>Recommended By</b>", self.FORM_STYLES['section_header'])
        flowables.append(recommended_header)
        
        # Get signatory layers
        signatory_layers = CompanyLeaveSignatoryLayer.objects.filter(
            company_leave_policy=leave_request.leave_policy
        ).order_by('signatory_layer')
        
        if signatory_layers.exists():
            # Create signatory table
            signatory_data = []
            
            for layer in signatory_layers:
                signatory_name = ""
                department = ""
                
                if layer.signatory:
                    signatory_name = layer.signatory.employee_full_name() or str(layer.signatory.employee_id)
                
                if layer.signatory_department:
                    department = layer.signatory_department.name
                
                # Add approval status if available
                try:
                    approval = LeaveRequestApproval.objects.get(
                        leave_request=leave_request,
                        signatory=layer
                    )
                    status_text = f"{approval.status}"
                    if approval.comments:
                        status_text += f"\nComments: {approval.comments}"
                except LeaveRequestApproval.DoesNotExist:
                    status_text = "Pending"
                
                signatory_data.append([
                    f"Layer {layer.signatory_layer}\n{signatory_name}\n{department}",
                    "Signature\n\n___________________",
                    f"Date\n\n___________\n\n{status_text}"
                ])
            
            signatory_table = Table(signatory_data, colWidths=[2.5*inch, 2*inch, 2*inch])
            signatory_table.setStyle(TableStyle([
                ('FONTNAME', (0, 0), (-1, -1), 'Helvetica'),
                ('FONTSIZE', (0, 0), (-1, -1), 9),
                ('ALIGN', (0, 0), (-1, -1), 'CENTER'),
                ('VALIGN', (0, 0), (-1, -1), 'TOP'),
                ('GRID', (0, 0), (-1, -1), 0.5, colors.black),
                ('BOTTOMPADDING', (0, 0), (-1, -1), 15),
                ('TOPPADDING', (0, 0), (-1, -1), 10),
            ]))
            
            flowables.append(signatory_table)
        else:
            default_signatory_data = [
                ["Department Head\n\n___________________", "HR Manager\n\n___________________", "Managing Director\n\n___________________"],
                ["Date: _____________", "Date: _____________", "Date: _____________"]
            ]
            
            default_table = Table(default_signatory_data, colWidths=[2*inch, 2*inch, 2*inch])
            default_table.setStyle(TableStyle([
                ('FONTNAME', (0, 0), (-1, -1), 'Helvetica'),
                ('FONTSIZE', (0, 0), (-1, -1), 10),
                ('ALIGN', (0, 0), (-1, -1), 'CENTER'),
                ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
                ('GRID', (0, 0), (-1, -1), 0.5, colors.black),
                ('BOTTOMPADDING', (0, 0), (-1, -1), 15),
                ('TOPPADDING', (0, 0), (-1, -1), 10),
            ]))
            
            flowables.append(default_table)
        
        flowables.append(Spacer(1, 20))
        return flowables  
    
    def _create_hr_section(self, leave_request: LeaveRequest) -> List:
        """
        Create HR department section.
        
        Args:
            leave_request: LeaveRequest instance
            
        Returns:
            List of flowables for HR section
        """
        flowables = []
        
        hr_header = Paragraph("<b>To be filled by HR Dept</b>", self.FORM_STYLES['section_header'])
        flowables.append(hr_header)
        
        # HR comments and approval section
        hr_data = [
            ['Comments:', 'Signature:', ''],
            ['', '', ''],
            ['', '___________________', '']
        ]
        
        hr_table = Table(hr_data, colWidths=[1.5*inch, 2*inch, 2.5*inch], rowHeights=[20, 40, 20])
        hr_table.setStyle(TableStyle([
            ('FONTNAME', (0, 0), (-1, -1), 'Helvetica'),
            ('FONTSIZE', (0, 0), (-1, -1), 10),
            ('FONTNAME', (0, 0), (0, 0), 'Helvetica-Bold'),
            ('FONTNAME', (1, 0), (1, 0), 'Helvetica-Bold'),
            ('ALIGN', (0, 0), (-1, -1), 'LEFT'),
            ('VALIGN', (0, 0), (-1, -1), 'TOP'),
            ('GRID', (0, 0), (-1, -1), 0.5, colors.black),
            ('SPAN', (0, 1), (0, 2)),  # Merge comment cells
        ]))
        
        flowables.extend([hr_table, Spacer(1, 20)])
        
        # Managing Director final approval
        md_header = Paragraph("<b>Managing Director</b>", self.FORM_STYLES['section_header'])
        flowables.append(md_header)
        
        md_data = [
            ['☐ Approved   ☐ Not approved', 'Signature'],
            ['Date: _______________', '___________________']
        ]
        
        md_table = Table(md_data, colWidths=[3*inch, 2.5*inch])
        md_table.setStyle(TableStyle([
            ('FONTNAME', (0, 0), (-1, -1), 'Helvetica'),
            ('FONTSIZE', (0, 0), (-1, -1), 10),
            ('ALIGN', (0, 0), (-1, -1), 'LEFT'),
            ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
            ('GRID', (0, 0), (-1, -1), 0.5, colors.black),
            ('BOTTOMPADDING', (0, 0), (-1, -1), 8),
            ('TOPPADDING', (0, 0), (-1, -1), 8),
        ]))
        
        flowables.append(md_table)
        return flowables   
    
    def _create_footer(self, company: Company) -> List:
        """
        Create footer with company information.
        
        Args:
            company: Company instance
            
        Returns:
            List of flowables for footer
        """
        flowables = []
        
        # Company contact information
        
        company_address=f"{company.address_line1},{company.address_line2}, {company.city}, {company.state_province} - {company.postal_code},{company.country}" if company.address_line1 else "Rahman's Regnum Centre, 191/8 Bir Uttam Mir Shawkat Sarak, Dhaka 1208"
        current_time = datetime.now().strftime('%Y-%m-%d %H:%M:%S')
        footer_text = f"© This report was auto generated by the TCL HRM System at {current_time}."
        footer_text2 = "Developed by TCL Informatix."
        contact_info = (
            f"Corporate Office: {company_address}<br/>"
            f"Phone: {company.phone}<br/>"
            f"E-mail: {company.email}<br/>"
            f"{footer_text}<br/>{footer_text2}"
        )
        
        footer_para = Paragraph(contact_info, ParagraphStyle(
            'Footer',
            parent=self.styles['Normal'],
            fontSize=8,
            alignment=TA_CENTER,
            spaceAfter=10
        ))
        
        flowables.extend([Spacer(1, 30), footer_para])
        return flowables
    
    def generate_pdf(self, leave_request: LeaveRequest, output_path: Optional[str] = None) -> HttpResponse:
        """
        Generate PDF for leave request form.
        
        Args:
            leave_request_id: ID of the leave request
            output_path: Optional file path to save PDF
            
        Returns:
            HttpResponse with PDF content
            
        Raises:
            Http404: If leave request not found
            ValidationError: If required data is missing
        """
        try:            
            company = leave_request.leave_policy.company
            logo_image = self._get_company_logo(company)
            
            # Create PDF buffer
            buffer = io.BytesIO()
            
            # Create PDF document
            doc = SimpleDocTemplate(
                buffer,
                pagesize=self.PAGE_SIZE,
                leftMargin=self.MARGIN_LEFT,
                rightMargin=self.MARGIN_RIGHT,
                topMargin=self.MARGIN_TOP,
                bottomMargin=self.MARGIN_BOTTOM,
                title=f"Leave Request - {leave_request.employee.employee_id}",
                author="NEXORA",
            )
            
            # Build content
            flowables = []
            
            # Header section
            header_table = self._create_header_table(company, logo_image)
            flowables.extend([header_table, Spacer(1, 20)])
            
            # Title
            title = Paragraph("Leave Form", self.FORM_STYLES['title'])
            flowables.extend([title, Spacer(1, 20)])
            
            # Employee information section
            flowables.extend(self._create_employee_info_section(leave_request))
            
            # Leave details section
            flowables.extend(self._create_leave_details_section(leave_request))
            
            # Leave balance section
            flowables.extend(self._create_leave_balance_section(leave_request))
            
            # Reason section
            flowables.extend(self._create_reason_section(leave_request))
            
            # Signatory section
            flowables.extend(self._create_signatory_section(leave_request))
            
            # HR section
            flowables.extend(self._create_hr_section(leave_request))
            
            # Footer
            flowables.extend(self._create_footer(company))
            
            # Build PDF
            doc.build(flowables)
            
            if self.request:
                self.log_action(
                    request=self.request,
                    action='READ',
                    model_name='LeaveRequest',
                    record_id=str(leave_request.id),
                    changes={'action': 'PDF Generated', 'timestamp': datetime.now().isoformat()}
                )
            
            # Save to file if path provided
            if output_path:
                with open(output_path, 'wb') as f:
                    f.write(buffer.getvalue())
            
            # Prepare response
            buffer.seek(0)
            response = HttpResponse(buffer.getvalue(), content_type='application/pdf')
            response['Content-Disposition'] = f'attachment; filename="leave_request_{leave_request.employee.employee_id}_{leave_request.id}.pdf"'
            
            return response
            
        except Exception as e:
            if self.request:
                self.log_action(
                    request=self.request,
                    action='READ',
                    model_name='LeaveRequest',
                    record_id=str(leave_request.id),
                    changes={'error': str(e), 'action': 'PDF Generation Failed'}
                )
                print(traceback.format_exc())
            raise ValidationError(f"Failed to generate PDF: {str(e)}")

        
        