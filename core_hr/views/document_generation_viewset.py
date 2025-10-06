from rest_framework import viewsets, status
from rest_framework.decorators import action
from rest_framework.response import Response
from rest_framework.permissions import IsAuthenticated
from django_filters.rest_framework import DjangoFilterBackend
from django.shortcuts import get_object_or_404
from django.http import HttpResponse
from django.template.loader import render_to_string
from employee.models import EmployeeBasicInformation
from core_hr.models import EmployeeDocumentType, DocumentTemplate, DocumentGeneration,EmployeeDocumentTag
from core_hr.serializers import (
    EmployeeDocumentTypeSerializer,
    DocumentTemplateSerializer,
    DocumentGenerationSerializer,
    NewEmployeeDocumentGenerationSerializer,
    ExistingEmployeeDocumentGenerationSerializer,
    GenerateDocumentSerializer
)
from django.db import models


class EmployeeDocumentTypeViewSet(viewsets.ModelViewSet):
    """ViewSet for Employee Document Types"""
    
    queryset = EmployeeDocumentType.objects.all()
    serializer_class = EmployeeDocumentTypeSerializer
    permission_classes = [IsAuthenticated]
    filter_backends = [DjangoFilterBackend]
    filterset_fields = ['category', 'is_active']
    search_fields = ['name', 'description']
    ordering_fields = ['name', 'category', 'created_at']
    ordering = ['category', 'name']


class DocumentTemplateViewSet(viewsets.ModelViewSet):
    """ViewSet for Document Templates"""
    
    queryset = DocumentTemplate.objects.all()
    serializer_class = DocumentTemplateSerializer
    permission_classes = [IsAuthenticated]
    filter_backends = [DjangoFilterBackend]
    filterset_fields = ['document_type', 'is_active', 'is_default']
    search_fields = ['name', 'document_type__name']
    ordering_fields = ['name', 'created_at']
    ordering = ['-created_at']

    @action(detail=False, methods=['get'])
    def by_document_type(self, request):
        """Get templates by document type"""
        document_type_id = request.query_params.get('document_type_id')
        if not document_type_id:
            return Response(
                {"error": "document_type_id parameter is required"}, 
                status=status.HTTP_400_BAD_REQUEST
            )
        
        templates = self.queryset.filter(
            document_type_id=document_type_id, 
            is_active=True
        )
        serializer = self.get_serializer(templates, many=True)
        return Response(serializer.data)


class DocumentGenerationViewSet(viewsets.ModelViewSet):
    """ViewSet for Document Generation"""
    
    queryset = DocumentGeneration.objects.select_related(
        'employee', 'template', 'template__document_type', 'generated_by'
    )
    serializer_class = DocumentGenerationSerializer
    permission_classes = [IsAuthenticated]
    filter_backends = [DjangoFilterBackend]
    filterset_fields = ['status', 'employee_type', 'template__document_type']
    search_fields = [
        'document_number', 'employee__employee_id', 
        'employee__employee_first_name', 'employee__employee_last_name'
    ]
    ordering_fields = ['created_at', 'generated_at']
    ordering = ['-created_at']

    @action(detail=False, methods=['post'])
    def create_for_new_employee(self, request):
        """Create document generation for new employee"""
        serializer = NewEmployeeDocumentGenerationSerializer(data=request.data)
        if serializer.is_valid():
            document_generation = serializer.save()
            response_serializer = DocumentGenerationSerializer(document_generation)
            return Response(response_serializer.data, status=status.HTTP_201_CREATED)
        return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)

    @action(detail=False, methods=['post'])
    def create_for_existing_employee(self, request):
        """Create document generation for existing employee"""
        serializer = ExistingEmployeeDocumentGenerationSerializer(data=request.data)
        if serializer.is_valid():
            document_generation = serializer.save()

           
            response_serializer = DocumentGenerationSerializer(document_generation)
            return Response(response_serializer.data, status=status.HTTP_201_CREATED)
        return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)

    @action(detail=True, methods=['post'])
    def generate_document(self, request, pk=None):
        """Generate the actual document content"""
        document_generation = get_object_or_404(DocumentGeneration, pk=pk)
        
        if not document_generation.can_be_generated():
            return Response(
                {"error": "Document cannot be generated in current status"}, 
                status=status.HTTP_400_BAD_REQUEST
            )
        EmployeeDocumentTag.objects.get_or_create(
            document_generation=document_generation,
            generated_for=document_generation.employee
        )
        serializer = GenerateDocumentSerializer(data={'document_generation_id': pk})
        if serializer.is_valid():
            try:
                generated_document = serializer.generate_document(user=request.user)
                response_serializer = DocumentGenerationSerializer(generated_document)
                return Response(response_serializer.data, status=status.HTTP_200_OK)
            except Exception as e:
                return Response(
                    {"error": f"Failed to generate document: {str(e)}"}, 
                    status=status.HTTP_500_INTERNAL_SERVER_ERROR
                )
        return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)

    @action(detail=True, methods=['get'])
    def preview(self, request, pk=None):
        """Preview the document without saving"""
        document_generation = get_object_or_404(DocumentGeneration, pk=pk)
        
        try:
            # Get context data
            context_data = document_generation.get_context_data()
            
            # Render template
            from django.template import Template, Context
            template_content = document_generation.template.template_content
            template = Template(template_content)
            context = Context(context_data)
            rendered_content = template.render(context)
            
            return Response({
                "preview_content": rendered_content,
                "context_data": context_data
            }, status=status.HTTP_200_OK)
            
        except Exception as e:
            return Response(
                {"error": f"Failed to generate preview: {str(e)}"}, 
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )


    @action(detail=True, methods=['get'])
    def download_pdf(self, request, pk=None):
        """Download generated document as PDF"""
        document_generation = get_object_or_404(DocumentGeneration, pk=pk)

        if document_generation.status != 'generated':
            return Response(
                {"error": "Document must be generated before download"}, 
                status=status.HTTP_400_BAD_REQUEST
            )

        # Assume generated_content is HTML content
        html_content = document_generation.generated_content

        import weasyprint
        # Convert HTML to PDF using WeasyPrint
        pdf_file = weasyprint.HTML(string=html_content).write_pdf()

        # Return PDF as response
        response = HttpResponse(pdf_file, content_type="application/pdf")
        response['Content-Disposition'] = f'attachment; filename="{document_generation.document_number}.pdf"'
        return response

    @action(detail=True, methods=['get'])
    def download_docx(self, request, pk=None):
        """Download document as DOCX using native python-docx (better formatting control)"""
        document_generation = get_object_or_404(DocumentGeneration, pk=pk)

        if document_generation.status != 'generated':
            return Response(
                {"error": "Document must be generated before download"}, 
                status=status.HTTP_400_BAD_REQUEST
            )
        
        if not self._can_download_document(request.user, document_generation):
            return Response(
                {"error": "You are not authorized to download this document"}, 
                status=status.HTTP_403_FORBIDDEN
            )
        
        try:
            from docx import Document
            from docx.shared import Inches, Pt
            from docx.enum.text import WD_ALIGN_PARAGRAPH
            from docx.oxml.shared import OxmlElement, qn
            from io import BytesIO
            
            # Create new document
            doc = Document()
            
            # Set margins
            sections = doc.sections
            for section in sections:
                section.top_margin = Inches(1.5)      # Reduced from 1.5
                section.bottom_margin = Inches(0.5)   # Reduced from 1
                section.left_margin = Inches(0.8)     # Reduced from 1.5
                section.right_margin = Inches(0.8)
            
            # Get context data
            context = document_generation.get_context_data()
            
            # Build document content manually
            self.build_appointment_letter_docx(doc, context)
            
            # Save to memory
            doc_io = BytesIO()
            doc.save(doc_io)
            doc_io.seek(0)

            response = HttpResponse(
                doc_io.read(),
                content_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document"
            )
            response['Content-Disposition'] = f'attachment; filename="{document_generation.document_number}.docx"'
            return response
            
        except Exception as e:
            return Response(
                {"error": f"Failed to generate native DOCX: {str(e)}"}, 
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )


    @action(detail=False, methods=['get'])
    def by_employee(self, request):
        """Get document generations by employee ID"""
        employee_id = request.query_params.get('employee_id')
        if not employee_id:
            return Response(
                {"error": "employee_id parameter is required"}, 
                status=status.HTTP_400_BAD_REQUEST
            )
        
        documents = self.queryset.filter(employee__employee_id=employee_id)
        page = self.paginate_queryset(documents)
        if page is not None:
            serializer = self.get_serializer(page, many=True)
            return self.get_paginated_response(serializer.data)
        
        serializer = self.get_serializer(documents, many=True)
        return Response(serializer.data)

    @action(detail=False, methods=['get'])
    def statistics(self, request):
        """Get document generation statistics"""
        stats = {
            'total_documents': self.queryset.count(),
            'draft_documents': self.queryset.filter(status='draft').count(),
            'generated_documents': self.queryset.filter(status='generated').count(),
            'new_employee_documents': self.queryset.filter(employee_type='new').count(),
            'existing_employee_documents': self.queryset.filter(employee_type='existing').count(),
        }
        return Response(stats)

    def destroy(self, request, *args, **kwargs):
        """Override destroy to only allow deletion of draft documents"""
        document_generation = self.get_object()
        if document_generation.status != 'draft':
            return Response(
                {"error": "Only draft documents can be deleted"}, 
                status=status.HTTP_400_BAD_REQUEST
            )
        return super().destroy(request, *args, **kwargs)


    def build_appointment_letter_docx(self, doc, context):
        """Build appointment letter using native python-docx with proper spacing"""
        from docx.shared import Pt
        from docx.enum.text import WD_ALIGN_PARAGRAPH
        from docx.shared import Inches
        from docx.enum.text import WD_TAB_ALIGNMENT

        section = doc.sections[0]
        section.top_margin = Inches(2)    # more space for letterhead
        section.bottom_margin = Inches(1)
        section.left_margin = Inches(1.2)   
        section.right_margin = Inches(1)

        
        # Set default paragraph spacing to reduce gaps
        style = doc.styles['Normal']
        style.paragraph_format.space_before = Pt(0)
        style.paragraph_format.space_after = Pt(6)
        style.paragraph_format.line_spacing = 1.2
        
        # Header section - Start immediately, no extra paragraphs
        p = doc.add_paragraph()
        p.paragraph_format.space_before = Pt(0)
        p.paragraph_format.space_after = Pt(12)
        run = p.add_run(f"Reference: {context['document_number']}")
        run.font.name = 'Times New Roman'
        run.font.size = Pt(12)
        run.font.bold = True
        
        p = doc.add_paragraph()
        p.paragraph_format.space_before = Pt(0)
        p.paragraph_format.space_after = Pt(12)
        run = p.add_run(f"Date: {context['generated_date']}")
        run.font.name = 'Times New Roman'
        run.font.size = Pt(12)
        run.font.bold = True
        
        # Recipient section - Employee name
        p = doc.add_paragraph()
        p.paragraph_format.space_before = Pt(6)
        p.paragraph_format.space_after = Pt(3)
        run = p.add_run(context['employee_full_name'].upper())
        run.font.name = 'Times New Roman'
        run.font.size = Pt(12)
        
        # Employee address
        if context.get('employee_address'):
            p = doc.add_paragraph()
            p.paragraph_format.space_before = Pt(0)
            p.paragraph_format.space_after = Pt(0)
            run = p.add_run(context['employee_address'])
            run.font.name = 'Times New Roman'
            run.font.size = Pt(12)
        
        # Phone and email
        if context.get('employee_phone') or context.get('employee_email'):
            p = doc.add_paragraph()
            p.paragraph_format.space_before = Pt(0)
            p.paragraph_format.space_after = Pt(0)
            phone = context.get('employee_phone', '')
            email = context.get('employee_email', '')
            contact_line = []
            if phone:
                contact_line.append(f"Phone: {phone}")
            if email:
                contact_line.append(f"e-mail: {email}")
            run = p.add_run(", ".join(contact_line))
            run.font.name = 'Times New Roman'
            run.font.size = Pt(12)
        
        # Subject
        p = doc.add_paragraph()
        p.paragraph_format.space_before = Pt(12)
        p.paragraph_format.space_after = Pt(12)
        run = p.add_run(f"Subject: Appointment as {context['designation']}.")
        run.font.name = 'Times New Roman'
        run.font.size = Pt(12)
        run.font.bold = True
        
        # Dear line
        p = doc.add_paragraph()
        p.paragraph_format.space_before = Pt(6)
        p.paragraph_format.space_after = Pt(6)
        run = p.add_run(f"Dear {context['employee_first_name']},")
        run.font.name = 'Times New Roman'
        run.font.size = Pt(12)
        
        # Main paragraph
        p = doc.add_paragraph()
        p.paragraph_format.space_before = Pt(6)
        p.paragraph_format.space_after = Pt(12)
        run = p.add_run("In trail to your curriculum vitae and subsequent interview for the above position in our company, we are pleased to inform you that, the management of the company has decided to appoint you on the following terms & conditions.")
        run.font.name = 'Times New Roman'
        run.font.size = Pt(12)
        
        # Terms & Conditions header
        p = doc.add_paragraph()
        p.paragraph_format.space_before = Pt(12)
        p.paragraph_format.space_after = Pt(10)
        run = p.add_run("Terms & Conditions:")
        run.font.name = 'Times New Roman'
        run.font.size = Pt(12)
        run.font.bold = True
        run.font.underline = True
        
        # Terms list with better formatting
        terms = [
            f"Commencement of employment: Your employment will commence from {context['joining_date']}.",
            f"Job Responsibilities: Will work directly under supervision of {context.get('reports_to', 'your designated supervisor')}.",
            f"Place of posting: Primarily you will be posted at {context['working_location']}. May however be required to work at any place of Bangladesh which the company has, or later require.",
            "Probation period: During probation period of 6 (Six) months from the date of joining, your service may be terminated at any time without giving any prior notice. However, after the probation period, your service may be terminated with 2 (two) months of prior notice from either side.",
            "Employment clearance in case of resign or termination: Must obtain and submit necessary clearance from site office/head office before final payment.",
            "Special Condition: You have to serve this company at least 2 (two) years continuously from your joining date.",
            "Legal action: If you leave the company without prior notice or disobey the conditions then you may have to face legal actions."
        ]
        
        for i, term in enumerate(terms, 1):
            p = doc.add_paragraph()
            p.paragraph_format.left_indent = Inches(0.4)
            p.paragraph_format.first_line_indent = Inches(-0.25)
            p.paragraph_format.space_before = Pt(0)
            p.paragraph_format.space_after = Pt(0)
            
            # Add number manually for better control
            run = p.add_run(f"{i}.  ")
            run.font.name = 'Times New Roman'
            run.font.size = Pt(12)
            run.font.bold = True
            
            # Split term at the first colon
            if ':' in term:
                label, rest = term.split(':', 1)
                label += ':'  # include colon
                rest = rest.lstrip()  # remove leading space
            else:
                label, rest = term, ''

            # Label run (bold)
            run_label = p.add_run(label + ' ')
            run_label.font.name = 'Times New Roman'
            run_label.font.size = Pt(12)
            run_label.bold = True

            # Rest run (normal)
            if rest:
                run_rest = p.add_run(rest)
                run_rest.font.name = 'Times New Roman'
                run_rest.font.size = Pt(12)
                run_rest.bold = False
        
        doc.add_page_break()
        section = doc.add_section()
        section.top_margin = Inches(1.3)   
        section.bottom_margin = Inches(1)
        section.left_margin = Inches(1.2)   
        section.right_margin = Inches(1)
        
        # Job Details section header
        p = doc.add_paragraph()
        p.paragraph_format.left_indent = Inches(0.4) 
        p.paragraph_format.first_line_indent = Inches(0)
        p.paragraph_format.space_before = Pt(12)
        p.paragraph_format.space_after = Pt(12)
        run = p.add_run("Job Details:")
        run.font.name = 'Times New Roman'
        run.font.size = Pt(12)
        run.font.bold = True
        run.font.underline = True
        
        # Job details as indented paragraphs (matching document format)
        job_details = []
        
        # Build job details list conditionally
        job_details.append(('Position:', context['designation']))
        job_details.append(('Department:', context['department']))
        
        if context.get('reports_to'):
            job_details.append(('Reports to:', context['reports_to']))
        
        job_details.append(('Start Date:', context['joining_date']))
        job_details.append(('Employment Type:', 'Full time'))
        
        if context.get('custom_base_salary'):
            job_details.append(('Salary:', f"BDT. {context['custom_base_salary']} only per month"))
        
        # Format location with primary location if available
        location_text = context['working_location']
        if context.get('primary_location') and context.get('primary_location') != context['working_location']:
            location_text = f"{context['working_location']} (primarily at {context['primary_location']})"
        job_details.append(('Location:', location_text))
        
        if context.get('overtime'):
            job_details.append(('Overtime:', context.get('overtime')))
        job_details.append(('Eid Bonus:', '50% of salary (will not be eligible without completing the probation period)'))
        
        if context.get('mobile_bill'):
            job_details.append(('Mobile Bill:', context['mobile_bill']))
        
        job_details.append(('Transportation:', 'No transportation will be provided for regular office purpose. However, visits or travel for the purpose of company interest will be bearded by company'))
        
        # Render job details as indented paragraphs
        for label, value in job_details:
            if not value:
                continue
            
            p = doc.add_paragraph()
            
            # Set up tab stop at 2 inches for value alignment
            tab_stops = p.paragraph_format.tab_stops
            tab_stops.add_tab_stop(Inches(2.0), WD_TAB_ALIGNMENT.LEFT)
            
            # Set indents so wrapped lines align under the value, not the label
            p.paragraph_format.left_indent = Inches(2.0)      # Wrapped lines start at 2.0"
            p.paragraph_format.first_line_indent = Inches(-1.6) # First line pulls back to 0.4"
            p.paragraph_format.space_before = Pt(0)
            p.paragraph_format.space_after = Pt(0)
            
            # Add label (bold)
            run = p.add_run(f"{label}\t")  # Add tab after label
            run.font.name = 'Times New Roman'
            run.font.size = Pt(12)
            run.font.bold = True
            
            # Add value (normal)
            run = p.add_run(str(value))
            run.font.name = 'Times New Roman'
            run.font.size = Pt(12)
        
        # Closing paragraph with contact information
        p = doc.add_paragraph()
        p.paragraph_format.space_before = Pt(12)
        p.paragraph_format.space_after = Pt(6)
        
        contact_text = f'''Please sign and return a copy of this letter to indicate your acceptance of these terms and conditions. If you have any questions or concerns, please feel free to contact.

{context['hr_name']} at {context['hr_email']} or {context['hr_phone']}'''
        
        contact_parts = []
        if context.get('contact_person_name'):
            contact_parts.append(context['contact_person_name'])
        
        if context.get('contact_email') or context.get('contact_phone'):
            contact_details = []
            if context.get('contact_email'):
                contact_details.append(context['contact_email'])
            if context.get('contact_phone'):
                contact_details.append(context['contact_phone'])
            
            if contact_parts:
                contact_text += f" {contact_parts[0]} at {' or '.join(contact_details)}"
            else:
                contact_text += f" at {' or '.join(contact_details)}"
        elif contact_parts:
            contact_text += f" {contact_parts[0]}"
        
        contact_text += "."
        
        run = p.add_run(contact_text)
        run.font.name = 'Times New Roman'
        run.font.size = Pt(12)
        
        # Congratulations paragraph
        p = doc.add_paragraph()
        p.paragraph_format.space_before = Pt(6)
        p.paragraph_format.space_after = Pt(26)
        run = p.add_run(f"We look forward to welcoming you at {context['company_name']} and are excited about the contributions you will make to our team. Once again, congratulations on your appointment.")
        run.font.name = 'Times New Roman'
        run.font.size = Pt(12)
        
        p = doc.add_paragraph()
        # Managing Director's name (if available)
        if context.get('md_name'):
            p = doc.add_paragraph()
            p.alignment = WD_ALIGN_PARAGRAPH.LEFT  # Text is left-aligned
            p.paragraph_format.left_indent = Inches(4)  # Push the block to the right
            p.paragraph_format.space_before = Pt(36)
            p.paragraph_format.space_after = Pt(0)
            run = p.add_run(context['md_name'])
            run.font.name = 'Times New Roman'
            run.font.size = Pt(12)

        # Managing Director title
        p = doc.add_paragraph()
        p.alignment = WD_ALIGN_PARAGRAPH.LEFT  # Text is left-aligned
        p.paragraph_format.left_indent = Inches(4)  # Push the block to the right
        p.paragraph_format.space_before = Pt(0) if context.get('md_name') else Pt(36)
        p.paragraph_format.space_after = Pt(0)
        run = p.add_run("Managing Director")
        run.font.name = 'Times New Roman'
        run.font.size = Pt(12)

        # Company name
        p = doc.add_paragraph()
        p.alignment = WD_ALIGN_PARAGRAPH.LEFT  # Text is left-aligned
        p.paragraph_format.left_indent = Inches(4)  # Push the block to the right
        p.paragraph_format.space_before = Pt(0)
        p.paragraph_format.space_after = Pt(24)
        run = p.add_run(context['company_name'])
        run.font.name = 'Times New Roman'
        run.font.size = Pt(12)
        
        # Acceptance section header
        p = doc.add_paragraph()
        p.alignment = WD_ALIGN_PARAGRAPH.CENTER
        p.paragraph_format.space_before = Pt(24)
        p.paragraph_format.space_after = Pt(12)
        run = p.add_run("Acceptance of Employee")
        run.font.name = 'Times New Roman'
        run.font.size = Pt(14)
        run.font.bold = True
        run.font.underline = True
        
        # Signature line
        p = doc.add_paragraph()
        p.alignment = WD_ALIGN_PARAGRAPH.CENTER
        p.paragraph_format.space_before = Pt(36)
        p.paragraph_format.space_after = Pt(6)
        run = p.add_run("_" * 50)
        run.font.name = 'Times New Roman'
        run.font.size = Pt(12)
        
        # Acceptance text
        p = doc.add_paragraph()
        p.alignment = WD_ALIGN_PARAGRAPH.CENTER
        p.paragraph_format.space_before = Pt(6)
        p.paragraph_format.space_after = Pt(0)
        run = p.add_run("I hereby accept the terms and conditions outlined in this offer of employment.")
        run.font.name = 'Times New Roman'
        run.font.size = Pt(12)

    def _can_download_document(self, user, document_generation):
        """
        Check if a user can download the document.
        Returns True if user has an EmployeeDocumentTag for this document.
        """

        if document_generation.generated_by == user:
            return True
        
        if not hasattr(user, 'employee_profile'):
            return False
        
        tag_exists = EmployeeDocumentTag.objects.filter(
            document_generation=document_generation,
            generated_for=user.employee_profile 
        ).exists()
        
        return tag_exists
    
