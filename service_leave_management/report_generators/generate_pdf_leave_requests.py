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
    PageBreak, Frame, NextPageTemplate, PageTemplate, Image,Flowable
)
from reportlab.pdfgen import canvas
from reportlab.lib.utils import ImageReader

from ..models import (
    LeaveRequest, LeaveRequestApproval, CompanyLeaveSignatoryLayer
)
from ..utils import ServiceLeaveManagementUtils

from employee.models import EmployeeBasicInformation,EmployeeContactInformation,Designation,CompanyDepartment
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
    MARGIN_LEFT = 0.3 * inch
    MARGIN_RIGHT = 0 * inch
    MARGIN_TOP = 0.2 * inch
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
            alignment=TA_RIGHT,
            fontName='Helvetica-Bold',
            spaceAfter=10
        ),
        'sub_company_header': ParagraphStyle(
            'SubCompanyHeader',
            parent=getSampleStyleSheet()['Normal'],
            fontSize=8,
            alignment=TA_RIGHT,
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
            spaceAfter=1,
            leftIndent=0,         # ✅ start from left
            firstLineIndent=0     # ✅ align first line as well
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
    
    def _get_company_logo(self, company: Company, width=100, height=100) -> Optional[Image]:
        """
        Get company logo for PDF header.

        Args:
            company: Company instance
            width: logo width
            height: logo height

        Returns:
            ReportLab Image object or None if not found
        """
        logo = None
        if company.logo:
            try:
                logo_path = os.path.normpath(company.logo.path)
                print(f"Trying to load logo from database path: {logo_path}")

                if os.path.exists(logo_path):
                    logo = Image(logo_path, width=80, height=80)  # bigger size
                    logo.hAlign = 'LEFT'
                    print("Logo loaded successfully from database")
                else:
                    print("Logo file not found at path")
                    logo = None

            except Exception as e:
                print(f"Error loading company logo from database: {e}")
                logo = None
        else:
            print("No logo found in company database record")
            logo = None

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
                Paragraph("First Class Government Contractor", self.FORM_STYLES['sub_company_header'])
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
        Create employee information section in aligned two-column style without using a table.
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

        styles = getSampleStyleSheet()
        big_text = ParagraphStyle(
            'BigText',
            parent=styles["Normal"],
            fontSize=12,
            leading=16,
            alignment=TA_LEFT
        )

        designation = work_info.employee_designation.title if work_info and work_info.employee_designation else ''
        department = work_info.employee_department.name if work_info and work_info.employee_department else ''
        site_name = work_info.employee_working_location.name if work_info and work_info.employee_working_location else ''

        flowables = []

        # Inline class for a two-column row
        class TwoColRow(Flowable):
            def __init__(self, left, right, style, gap=250):
                super().__init__()
                self.left = Paragraph(left, style)
                self.right = Paragraph(right, style)
                self.gap = gap
                self.height = max(self.left.wrap(gap, 0)[1],
                                self.right.wrap(gap, 0)[1])

            def wrap(self, availWidth, availHeight):
                return availWidth, self.height

            def draw(self):
                self.left.wrap(self.gap, self.height)
                self.left.drawOn(self.canv, 0, 0)

                self.right.wrap(self.gap, self.height)
                self.right.drawOn(self.canv, self.gap + 40, 0)  # 40 = gap between columns

        # Add rows
        flowables.append(TwoColRow(f"<b>Name:</b> {employee.employee_full_name() or ''}",
                                f"<b>Designation:</b> {designation}", big_text))
        flowables.append(TwoColRow(f"<b>Employee ID:</b> {employee.employee_id or ''}",
                                f"<b>Department:</b> {department}", big_text))
        flowables.append(TwoColRow(f"<b>Contact No:</b> {getattr(contact_info, 'employee_personal_contact_no', '') if contact_info else ''}",
                                f"<b>Location:</b> {site_name}", big_text))

        if replacement:
            flowables.append(TwoColRow(f"<b>Replacement:</b> {replacement.employee_full_name() or ''}",
                                    f"<b>Replacement Employee ID:</b> {replacement.employee_id or ''}", big_text))

        flowables.append(Spacer(1, 20))

        return flowables

    
    def _create_leave_details_section(self, leave_request: LeaveRequest) -> List:
        """
        Create leave details section without splitting into table cells.
        """
        flowables = []

        # Custom bigger font style
        big_text = ParagraphStyle(
            'BigText',
            parent=self.FORM_STYLES['field_label'],
            fontSize=12,   # increase font size
            leading=16,
            alignment=0   # line spacing
        )

        # Leave Type
        leave_types_text = f"<b>Leave Type:</b> <u>{leave_request.leave_policy.leave_type}</u>"
        flowables.extend([Paragraph(leave_types_text, big_text), Spacer(1, 10)])

        # Leave Requested (inline row)
        leave_requested_text = (
            f"<b>Leave Requested:</b><br/> "
            f"From: {leave_request.leave_start_date.strftime('%d/%m/%Y')} &nbsp;&nbsp; "
            f"To: {leave_request.leave_end_date.strftime('%d/%m/%Y')} &nbsp;&nbsp; "
            f"No. of days: {leave_request.leave_days}"
        )
        flowables.extend([Paragraph(leave_requested_text, big_text), Spacer(1, 10)])

        # Return Date
        return_date = leave_request.return_date.strftime('%d/%m/%Y') if leave_request.return_date else 'N/A'
        return_date_text = f"<b>Date of returning to work:</b> <u>{return_date}</u>"
        flowables.extend([Paragraph(return_date_text, big_text), Spacer(1, 15)])

        return flowables

    def _create_leave_balance_section(self, leave_request: LeaveRequest) -> List:
        """
        Create previous availed leave section as a single horizontal table.
        """
        flowables = []

        # Section header
        balance_header = Paragraph("<b>Previous availed leave (No of Days):</b>", self.FORM_STYLES['field_label'])
        flowables.append(balance_header)
        flowables.append(Spacer(1, 5))

        # Get leave balances
        employee_leave_balance_for_year = ServiceLeaveManagementUtils.calculate_leave_balance_for_year(
            current_year=datetime.now().year,
            employee=leave_request.employee
        )

        # Prepare table data for horizontal display
        headers = []
        used_values = []
        for policy, balance in employee_leave_balance_for_year.items():
            headers.append(f"{policy} ({balance['total_allocated']})")
            used_values.append(f"{balance['used_leave']}")

        balance_data = [
            headers,       # First row: leave type + allocated
            used_values    # Second row: used leave
        ]

        # Table
        balance_table = Table(balance_data, colWidths=[1.5*inch]*len(headers))
        balance_table.setStyle(TableStyle([
            ('FONTNAME', (0, 0), (-1, -1), 'Helvetica'),
            ('FONTSIZE', (0, 0), (-1, -1), 10),
            ('FONTNAME', (0, 0), (-1, 0), 'Helvetica-Bold'),  # bold headers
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
        Create reason for leave section with Date aligned with reason text.
        """
        flowables = []

        # Section header
        reason_header = Paragraph("<b>Reason for Leave:</b>", self.FORM_STYLES['section_header'])
        flowables.append(reason_header)

        # Reason text
        reason_text = leave_request.leave_reason or ''
        reason_para = Paragraph(f"{reason_text}", self.FORM_STYLES['field_value'])
        flowables.append(reason_para)

        # Spacer between reason and signature
        flowables.append(Spacer(1, 15))

        # Get request date (fallback: today's date if not present)
        request_date = getattr(leave_request, "requested_at", None)
        if request_date:
            date_str = request_date.strftime("%d-%m-%Y")
        else:
            date_str = datetime.today().strftime("%d-%m-%Y")

        # Create a custom style that matches field_value exactly
        aligned_style = ParagraphStyle(
            'AlignedStyle',
            parent=self.FORM_STYLES['field_value'],
            fontSize=10,
            fontName='Helvetica',
            leftIndent=0,
            firstLineIndent=0,
            spaceAfter=1
        )

        # Date and Signature on same line
        date_para = Paragraph(f"<b>Date:</b> {date_str}", aligned_style)
        signature_para = Paragraph("____________________<br/>Applicant's Signature", aligned_style)

        # Table to align Date and Signature - compensate for document margin
        signature_table = Table(
            [[date_para, signature_para]],
            colWidths=[2.5 * inch, 3.5 * inch]
        )

        signature_table.setStyle(TableStyle([
            ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
            ('ALIGN', (0, 0), (0, 0), 'LEFT'),   # Date aligned left
            ('ALIGN', (1, 0), (1, 0), 'LEFT'),   # Signature aligned left in its column
            ('BOTTOMPADDING', (0, 0), (-1, -1), 10),
            ('TOPPADDING', (0, 0), (-1, -1), 10),
            ('LEFTPADDING', (0, 0), (0, 0), -0.3*inch),  # Negative padding to compensate for document margin
            ('LEFTPADDING', (1, 0), (1, 0), 0),   # No extra padding for signature
            ('RIGHTPADDING', (0, 0), (-1, -1), 0),
        ]))

        flowables.extend([signature_table, Spacer(1, 20)])
        return flowables


    
    def _create_signatory_section(self, leave_request: LeaveRequest) -> List:
        """
        Create signatory section with proper table structure for consistent alignment.
        """
        flowables = []
        
        # Use section_header style to match other titles like "Reason for Leave:"
        recommended_header = Paragraph("<b>Recommended By</b>", self.FORM_STYLES['section_header'])
        flowables.append(recommended_header)
        flowables.append(Spacer(1, 5))
        
        # Get signatory layers
        signatory_layers = CompanyLeaveSignatoryLayer.objects.filter(
            company_leave_policy=leave_request.leave_policy
        ).order_by('signatory_layer')

        if not signatory_layers:
            return flowables

        # Collect all signatory data
        signatories = []
        max_comment_lines = 0
        
        for layer in signatory_layers:
            signatory_name = layer.signatory.employee_full_name() if layer.signatory else ""
            designation = getattr(layer.signatory.employee_designation, 'title', '') if layer.signatory else ''
            department = layer.signatory_department.name if layer.signatory_department else ''

            try:
                approval = LeaveRequestApproval.objects.get(
                    leave_request=leave_request,
                    signatory=layer
                )
                status_text = approval.status
                comments_text = approval.comments if approval.comments else ""
                date_text = f"Date: {approval.created_at.strftime('%d/%m/%Y')}" if approval.created_at else ""
            except LeaveRequestApproval.DoesNotExist:
                status_text = "Status: Pending"
                comments_text = ""
                date_text = "Date: ___________"

            # Count comment lines to determine max height needed
            comment_lines = len(comments_text.split('\n')) if comments_text else 1
            max_comment_lines = max(max_comment_lines, comment_lines)
            
            signatories.append({
                'status': status_text,
                'comments': comments_text,
                'date': date_text,
                'name': signatory_name,
                'designation': designation,
                'department': department
            })

        # Process signatories in groups of 3
        for i in range(0, len(signatories), 3):
            group = signatories[i:i+3]
            # Don't add empty columns - use actual number of signatories

            # Create table data with proper row structure
            table_data = []
            
            # Status row
            status_row = [Paragraph(sig['status'], self.FORM_STYLES['field_value']) for sig in group]
            table_data.append(status_row)
            
            # Comments rows (create enough rows for longest comment)
            for line_num in range(max_comment_lines):
                comment_row = []
                for sig in group:
                    if sig['comments']:
                        comment_lines = sig['comments'].split('\n')
                        line_text = comment_lines[line_num] if line_num < len(comment_lines) else ""
                    else:
                        line_text = ""
                    comment_row.append(Paragraph(line_text, self.FORM_STYLES['field_value']))
                table_data.append(comment_row)
            
            # Date row
            date_row = [Paragraph(sig['date'], self.FORM_STYLES['field_value']) for sig in group]
            table_data.append(date_row)
            
            # Signature line row
            signature_row = [Paragraph("___________________", self.FORM_STYLES['field_value']) for sig in group]
            table_data.append(signature_row)
            
            # Name row
            name_row = [Paragraph(sig['name'], self.FORM_STYLES['field_value']) for sig in group]
            table_data.append(name_row)
            
            # Designation row
            designation_row = [Paragraph(sig['designation'], self.FORM_STYLES['field_value']) for sig in group]
            table_data.append(designation_row)
            
            # Department row
            department_row = [Paragraph(sig['department'], self.FORM_STYLES['field_value']) for sig in group]
            table_data.append(department_row)

            # Create the signatory table with dynamic column widths
            num_columns = len(group)
            signatory_table = Table(table_data, colWidths=[2.5*inch]*num_columns)
            signatory_table.setStyle(TableStyle([
                ('VALIGN', (0, 0), (-1, -1), 'TOP'),
                ('ALIGN', (0, 0), (-1, -1), 'LEFT'),
                ('BOTTOMPADDING', (0, 0), (-1, -1), 2),
                ('TOPPADDING', (0, 0), (-1, -1), 2),
                ('LEFTPADDING', (0, 0), (-1, -1), 0),
                ('RIGHTPADDING', (0, 0), (-1, -1), 0),
            ]))
            
            flowables.append(signatory_table)
            if i + 3 < len(signatories):  # Add space between groups
                flowables.append(Spacer(1, 10))

        return flowables
    
    # def _create_hr_section(self, leave_request: LeaveRequest) -> List:
    #     """
    #     Create HR department section.
        
    #     Args:
    #         leave_request: LeaveRequest instance
            
    #     Returns:
    #         List of flowables for HR section
    #     """
    #     flowables = []
        
    #     hr_header = Paragraph("<b>To be filled by HR Dept</b>", self.FORM_STYLES['section_header'])
    #     flowables.append(hr_header)
        
    #     # HR comments and approval section
    #     hr_data = [
    #         ['Comments:', 'Signature:', ''],
    #         ['', '', ''],
    #         ['', '___________________', '']
    #     ]
        
    #     hr_table = Table(hr_data, colWidths=[1.5*inch, 2*inch, 2.5*inch], rowHeights=[20, 40, 20])
    #     hr_table.setStyle(TableStyle([
    #         ('FONTNAME', (0, 0), (-1, -1), 'Helvetica'),
    #         ('FONTSIZE', (0, 0), (-1, -1), 10),
    #         ('FONTNAME', (0, 0), (0, 0), 'Helvetica-Bold'),
    #         ('FONTNAME', (1, 0), (1, 0), 'Helvetica-Bold'),
    #         ('ALIGN', (0, 0), (-1, -1), 'LEFT'),
    #         ('VALIGN', (0, 0), (-1, -1), 'TOP'),
    #         ('GRID', (0, 0), (-1, -1), 0.5, colors.black),
    #         ('SPAN', (0, 1), (0, 2)),  # Merge comment cells
    #     ]))
        
    #     flowables.extend([hr_table, Spacer(1, 20)])
        
    #     # Managing Director final approval
    #     md_header = Paragraph("<b>Managing Director</b>", self.FORM_STYLES['section_header'])
    #     flowables.append(md_header)
        
    #     md_data = [
    #         ['☐ Approved   ☐ Not approved', 'Signature'],
    #         ['Date: _______________', '___________________']
    #     ]
        
    #     md_table = Table(md_data, colWidths=[3*inch, 2.5*inch])
    #     md_table.setStyle(TableStyle([
    #         ('FONTNAME', (0, 0), (-1, -1), 'Helvetica'),
    #         ('FONTSIZE', (0, 0), (-1, -1), 10),
    #         ('ALIGN', (0, 0), (-1, -1), 'LEFT'),
    #         ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
    #         ('GRID', (0, 0), (-1, -1), 0.5, colors.black),
    #         ('BOTTOMPADDING', (0, 0), (-1, -1), 8),
    #         ('TOPPADDING', (0, 0), (-1, -1), 8),
    #     ]))
        
    #     flowables.append(md_table)
    #     return flowables   
    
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
            # f"Corporate Office: {company_address}<br/>"
            # f"Phone: {company.phone}<br/>"
            # f"E-mail: {company.email}<br/>"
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
            # flowables.extend(self._create_hr_section(leave_request))
            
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

        
        