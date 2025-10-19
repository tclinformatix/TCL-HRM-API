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
    GenerateDocumentSerializer,BulkExistingEmployeeDocumentGenerationSerializer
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
    filterset_fields = ['document_type', 'is_active', 'is_default','company']
    search_fields = ['name', 'document_type__name']
    ordering_fields = ['name', 'created_at']
    ordering = ['-created_at']

    @action(detail=False, methods=['get'])
    def by_document_type(self, request):
        """Get templates by document type"""
        company_id=request.query_params.get('company')
        document_type_id = request.query_params.get('document_type_id')

        if not company_id:
            return Response(
                {"error":"Company is required"},status=status.HTTP_400_BAD_REQUEST
            )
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
        serializer = NewEmployeeDocumentGenerationSerializer(data=request.data,context={'request': request})
        if serializer.is_valid():
            document_generation = serializer.save()
            response_serializer = DocumentGenerationSerializer(document_generation)
            return Response(response_serializer.data, status=status.HTTP_201_CREATED)
        return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)

    @action(detail=False, methods=['post'])
    def create_for_existing_employee(self, request):
        """
        Create document generation for existing employee(s) - single or multiple.
        If document already exists, returns the existing one instead of creating duplicate.
        """
        
        # BULK: Multiple employees
        if 'employee_ids' in request.data:
            serializer = BulkExistingEmployeeDocumentGenerationSerializer(
                data=request.data,
                context={'request': request}
            )
            if serializer.is_valid():
                document_generations = serializer.save()
                response_serializer = DocumentGenerationSerializer(
                    document_generations, 
                    many=True
                )
                
                # Get creation stats if available
                stats = getattr(document_generations, '_creation_stats', {
                    'total': len(document_generations),
                    'created': 0,
                    'existing': len(document_generations)
                })
                
                return Response(
                    {
                        'count': stats['total'],
                        'created': stats['created'],
                        'existing': stats['existing'],
                        'message': f"Processed {stats['total']} employees: {stats['created']} new documents created, {stats['existing']} existing documents returned",
                        'results': response_serializer.data
                    },
                    status=status.HTTP_200_OK  
                )
            return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)
        
        # SINGLE: One employee
        elif 'employee_id' in request.data:
            serializer = ExistingEmployeeDocumentGenerationSerializer(
                data=request.data,
                context={'request': request}
            )
            if serializer.is_valid():
                document_generation = serializer.save()
                response_serializer = DocumentGenerationSerializer(document_generation)
                from django.utils import timezone
                from datetime import timedelta
                is_new = (timezone.now() - document_generation.created_at) < timedelta(seconds=5)
                
                return Response(
                    {
                        'is_new': is_new,
                        'message': 'Document created successfully' if is_new else 'Document already exists, returning existing document',
                        'data': response_serializer.data
                    },
                    status=status.HTTP_201_CREATED if is_new else status.HTTP_200_OK
                )
            return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)
        
        # Neither field provided
        else:
            return Response(
                {
                    'error': 'Either employee_id (for single) or employee_ids (for multiple) must be provided'
                },
                status=status.HTTP_400_BAD_REQUEST
            )

    @action(detail=True, methods=['post'])
    def generate_document(self, request, pk=None):
        """Generate the actual document content"""
        document_generation = get_object_or_404(DocumentGeneration, pk=pk)
        
        if document_generation.status == 'generated':
            return Response(
                {
                    "error": "Document has already been generated",
                    "message": "This document was already generated and cannot be regenerated",
                    "document_number": document_generation.document_number,
                    "generated_at": document_generation.generated_at
                }, 
                status=status.HTTP_400_BAD_REQUEST
            )
    
        if not document_generation.can_be_generated():
            return Response(
                {"error": "Document cannot be generated in current status"}, 
                status=status.HTTP_400_BAD_REQUEST
            )
        
        # Create or get the employee document tag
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


    @action(detail=False, methods=['post'], url_path='download-appointment-docx')
    def download_docx(self, request):
        """
        Universal download endpoint - handles both single and bulk downloads.
        
        For single document:
        {
            "document_generation_id": 1
        }
        
        For multiple documents:
        {
            "document_generation_ids": [1, 2, 3, 4, 5]
        }
        
        Single document: Returns the DOCX file directly for immediate download
        Multiple documents: Returns JSON with base64-encoded files for frontend to download
        """
        
        # Check if it's single or bulk download
        single_id = request.data.get('document_generation_id')
        multiple_ids = request.data.get('document_generation_ids')
        
        if not single_id and not multiple_ids:
            return Response(
                {"error": "Either 'document_generation_id' or 'document_generation_ids' is required"},
                status=status.HTTP_400_BAD_REQUEST
            )
        
        if single_id and multiple_ids:
            return Response(
                {"error": "Provide either 'document_generation_id' or 'document_generation_ids', not both"},
                status=status.HTTP_400_BAD_REQUEST
            )
        
        # SINGLE DOWNLOAD
        if single_id:
            return self._download_single_docx(request, single_id)
        
        # BULK DOWNLOAD
        else:
            return self._download_bulk_docx(request, multiple_ids)


    def _download_single_docx(self, request, doc_id):
        """Handle single document download - returns DOCX file directly"""
        try:
            document_generation = get_object_or_404(DocumentGeneration, pk=doc_id)
            
            # Check authorization
            if not self._can_download_document(request.user, document_generation):
                return Response(
                    {"error": "You are not authorized to download this document"}, 
                    status=status.HTTP_403_FORBIDDEN
                )
            
            # If not generated, generate it first
            if document_generation.status != 'generated':
                if document_generation.can_be_generated():
                    try:
                        # Create or get the employee document tag
                        EmployeeDocumentTag.objects.get_or_create(
                            document_generation=document_generation,
                            generated_for=document_generation.employee
                        )
                        
                        # Generate the document
                        from core_hr.serializers import GenerateDocumentSerializer
                        serializer = GenerateDocumentSerializer(
                            data={'document_generation_id': doc_id}
                        )
                        
                        if serializer.is_valid():
                            document_generation = serializer.generate_document(user=request.user)
                        else:
                            return Response(
                                {"error": "Failed to generate document", "details": serializer.errors}, 
                                status=status.HTTP_400_BAD_REQUEST
                            )
                    except Exception as e:
                        return Response(
                            {"error": f"Failed to generate document: {str(e)}"}, 
                            status=status.HTTP_500_INTERNAL_SERVER_ERROR
                        )
                else:
                    return Response(
                        {"error": "Document cannot be generated in current status"}, 
                        status=status.HTTP_400_BAD_REQUEST
                    )
            
            # Generate DOCX file
            from docx import Document
            from docx.shared import Inches
            from io import BytesIO
            
            doc = Document()
            
            # Set margins
            sections = doc.sections
            for section in sections:
                section.top_margin = Inches(1.5)
                section.bottom_margin = Inches(0.5)
                section.left_margin = Inches(0.8)
                section.right_margin = Inches(0.8)
            
            # Get context data
            context = document_generation.get_context_data()
            
            # Build document content
            self.build_appointment_letter_docx(doc, context)
            
            # Save to memory
            doc_io = BytesIO()
            doc.save(doc_io)
            doc_io.seek(0)

            # Return file for direct download
            response = HttpResponse(
                doc_io.read(),
                content_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document"
            )
            response['Content-Disposition'] = f'attachment; filename="{document_generation.document_number}.docx"'
            return response
            
        except Exception as e:
            return Response(
                {"error": f"Failed to download document: {str(e)}"}, 
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )


    def _download_bulk_docx(self, request, document_generation_ids):
        """Handle bulk document download - returns ZIP file for direct download"""

        if not isinstance(document_generation_ids, list):
            return Response(
                {"error": "document_generation_ids must be a list"},
                status=status.HTTP_400_BAD_REQUEST
            )

        if not document_generation_ids:
            return Response(
                {"error": "document_generation_ids cannot be empty"},
                status=status.HTTP_400_BAD_REQUEST
            )

        try:
            import io
            import zipfile
            from docx import Document
            from docx.shared import Inches

            zip_buffer = io.BytesIO()
            newly_generated = []
            failed_documents = []
            successful_count = 0

            with zipfile.ZipFile(zip_buffer, "w", zipfile.ZIP_DEFLATED) as zip_file:
                for doc_id in document_generation_ids:
                    try:
                        # Fetch the document
                        document_generation = get_object_or_404(DocumentGeneration, pk=doc_id)

                        # Authorization
                        if not self._can_download_document(request.user, document_generation):
                            failed_documents.append({
                                'id': doc_id,
                                'employee': document_generation.employee.employee_full_name(),
                                'employee_id': document_generation.employee.employee_id,
                                'reason': 'Not authorized to download this document'
                            })
                            continue

                        was_already_generated = document_generation.status == 'generated'

                        # Generate document if not ready
                        if not was_already_generated:
                            if document_generation.can_be_generated():
                                try:
                                    from core_hr.serializers import GenerateDocumentSerializer
                                    serializer = GenerateDocumentSerializer(
                                        data={'document_generation_id': doc_id}
                                    )

                                    if serializer.is_valid():
                                        document_generation = serializer.generate_document(user=request.user)
                                        newly_generated.append({
                                            'id': doc_id,
                                            'document_number': document_generation.document_number,
                                            'employee': document_generation.employee.employee_full_name(),
                                            'employee_id': document_generation.employee.employee_id
                                        })
                                    else:
                                        failed_documents.append({
                                            'id': doc_id,
                                            'employee': document_generation.employee.employee_full_name(),
                                            'employee_id': document_generation.employee.employee_id,
                                            'reason': 'Failed to generate document',
                                            'errors': serializer.errors
                                        })
                                        continue
                                except Exception as e:
                                    failed_documents.append({
                                        'id': doc_id,
                                        'employee': document_generation.employee.employee_full_name(),
                                        'employee_id': document_generation.employee.employee_id,
                                        'reason': f'Error during generation: {str(e)}'
                                    })
                                    continue
                            else:
                                failed_documents.append({
                                    'id': doc_id,
                                    'employee': document_generation.employee.employee_full_name(),
                                    'employee_id': document_generation.employee.employee_id,
                                    'reason': 'Document cannot be generated in current status'
                                })
                                continue

                        # Build DOCX
                        doc = Document()
                        for section in doc.sections:
                            section.top_margin = Inches(1.5)
                            section.bottom_margin = Inches(0.5)
                            section.left_margin = Inches(0.8)
                            section.right_margin = Inches(0.8)

                        context = document_generation.get_context_data()
                        self.build_appointment_letter_docx(doc, context)

                        # Save document to memory
                        doc_io = io.BytesIO()
                        doc.save(doc_io)
                        doc_io.seek(0)

                        filename = f"{document_generation.document_number}_{document_generation.employee.employee_id}.docx"
                        zip_file.writestr(filename, doc_io.read())
                        successful_count += 1

                    except DocumentGeneration.DoesNotExist:
                        failed_documents.append({
                            'id': doc_id,
                            'reason': 'Document generation not found'
                        })
                    except Exception as e:
                        failed_documents.append({
                            'id': doc_id,
                            'reason': f'Unexpected error: {str(e)}'
                        })

            # Finalize ZIP
            zip_buffer.seek(0)
            response = HttpResponse(
                zip_buffer.getvalue(),
                content_type='application/zip'
            )
            response['Content-Disposition'] = 'attachment; filename="documents.zip"'

            # Optional headers for summary info
            response['X-Total-Requested'] = str(len(document_generation_ids))
            response['X-Successful'] = str(successful_count)
            response['X-Newly-Generated'] = str(len(newly_generated))
            response['X-Failed'] = str(len(failed_documents))

            return response

        except Exception as e:
            return Response(
                {"error": f"Failed to prepare downloads: {str(e)}"},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )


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
        run = p.add_run(f"Dear {context['employee_full_name']},")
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
            p.paragraph_format.space_before = Pt(26)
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
    
    @action(detail=False, methods=['get'], url_path='get_all_generated_documents')
    def get_all_generated_documents(self, request):
        """
        This api is for all generated documents list so that HR doesn't have to regenerate documents again.
        Returns all documents with 'generated' status.
        
        Query parameters:
        - employee_id: Filter by specific employee
        - document_type: Filter by document type
        - date_from: Filter documents generated from this date (YYYY-MM-DD)
        - date_to: Filter documents generated until this date (YYYY-MM-DD)
        """
        queryset = DocumentGeneration.objects.filter(
            status='generated'
        ).select_related(
            'employee',
            'employee__employee_company',
            'employee__employee_department',
            'employee__employee_designation',
            'template',
            'template__document_type',
            'generated_by'
        ).order_by('-generated_at')
    
        employee_id = request.query_params.get('employee_id')
        if employee_id:
            queryset = queryset.filter(employee__employee_id=employee_id)
        
        document_type = request.query_params.get('document_type')
        if document_type:
            queryset = queryset.filter(template__document_type__slug=document_type)
        
        date_from = request.query_params.get('date_from')
        if date_from:
            from django.utils.dateparse import parse_date
            date_from_parsed = parse_date(date_from)
            if date_from_parsed:
                queryset = queryset.filter(generated_at__date__gte=date_from_parsed)
        
        date_to = request.query_params.get('date_to')
        if date_to:
            from django.utils.dateparse import parse_date
            date_to_parsed = parse_date(date_to)
            if date_to_parsed:
                queryset = queryset.filter(generated_at__date__lte=date_to_parsed)
        
        if hasattr(request.user, 'employee_profile') and request.user.employee_profile:
            user_company = request.user.employee_profile.employee_company
            queryset = queryset.filter(employee__employee_company=user_company)
        
        serializer = self.get_serializer(queryset, many=True)
        return Response({
            'count': queryset.count(),
            'results': serializer.data
        }, status=status.HTTP_200_OK)
    

    @action(detail=True, methods=['delete'], url_path='delete_generated_document')
    def delete_generated_document(self, request, pk=None):
        """
        Delete a single generated document.
        """
        document_generation = get_object_or_404(DocumentGeneration, pk=pk)
        
        document_number = document_generation.document_number
        employee_name = document_generation.employee.employee_full_name()
        
        try:
            # Delete associated tags first
            EmployeeDocumentTag.objects.filter(
                document_generation=document_generation
            ).delete()
            
            document_generation.delete()
            
            return Response({
                "message": f"Document {document_number} for {employee_name} deleted successfully"
            }, status=status.HTTP_200_OK)
            
        except Exception as e:
            return Response(
                {"error": f"Failed to delete document: {str(e)}"}, 
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )
        
    @action(detail=False, methods=['get'], url_path='download-appointment-letter-template')
    def download_appointment_letter_template(self, request):
        """
        Download a blank appointment letter template with placeholder data
        to show the structure and format of the appointment letter.
        """
        try:
            from docx import Document
            from docx.shared import Inches, Pt
            from io import BytesIO
            
            # Create new document
            doc = Document()
            
            # Set more compact margins for template
            sections = doc.sections
            for section in sections:
                section.top_margin = Inches(0.8)
                section.bottom_margin = Inches(0.5)
                section.left_margin = Inches(0.8)
                section.right_margin = Inches(0.8)
            
            # Create placeholder context data
            placeholder_context = {
                'employee_full_name': '[EMPLOYEE FULL NAME]',
                'employee_first_name': '[EMPLOYEE FIRST NAME]',
                'employee_last_name': '[EMPLOYEE LAST NAME]',
                'employee_address': '[EMPLOYEE ADDRESS]',
                'employee_phone': '[PHONE NUMBER]',
                'employee_email': '[EMAIL ADDRESS]',
                'department': '[DEPARTMENT NAME]',
                'designation': '[DESIGNATION]',
                'reports_to': '[REPORTING MANAGER DESIGNATION]',
                'mobile_bill': '[MOBILE BILL AMOUNT]',
                'overtime': '[OVERTIME DETAILS]',
                'working_location': '[WORKING LOCATION]',
                'appointment_location': '[APPOINTMENT LOCATION]',
                'company_name': '[COMPANY NAME]',
                'joining_date': '[JOINING DATE - YYYY-MM-DD]',
                'hiring_date': '[HIRING DATE - YYYY-MM-DD]',
                'document_number': '[DOCUMENT NUMBER]',
                'generated_date': '[GENERATED DATE - YYYY-MM-DD]',
                'hr_name': '[HR MANAGER NAME]',
                'hr_email': '[HR EMAIL]',
                'hr_phone': '[HR PHONE]',
                'custom_base_salary': '[SALARY AMOUNT]',
                'md_name': '[MANAGING DIRECTOR NAME]',
                'primary_location': '[PRIMARY LOCATION]',
                'contact_person_name': '[CONTACT PERSON NAME]',
                'contact_email': '[CONTACT EMAIL]',
                'contact_phone': '[CONTACT PHONE]'
            }
            
            # Build document using the existing method
            self.build_appointment_letter_docx(doc, placeholder_context)
            
            # Reduce font sizes and spacing throughout the document for template
            for paragraph in doc.paragraphs:
                # Reduce paragraph spacing
                paragraph.paragraph_format.space_before = Pt(max(0, (paragraph.paragraph_format.space_before or Pt(0)).pt - 2))
                paragraph.paragraph_format.space_after = Pt(max(0, (paragraph.paragraph_format.space_after or Pt(0)).pt - 2))
                
                # Reduce font size for all runs in the paragraph
                for run in paragraph.runs:
                    if run.font.size:
                        # Reduce font size by 1.5 points
                        run.font.size = Pt(max(9, run.font.size.pt - 1.5))
            
            # Adjust section margins after building
            for section in doc.sections:
                section.top_margin = Inches(0.8)
                section.bottom_margin = Inches(0.5)
                section.left_margin = Inches(0.8)
                section.right_margin = Inches(0.8)
            
            # Save to memory
            doc_io = BytesIO()
            doc.save(doc_io)
            doc_io.seek(0)
            
            # Return as downloadable file
            response = HttpResponse(
                doc_io.read(),
                content_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document"
            )
            response['Content-Disposition'] = 'attachment; filename="Appointment_Letter_Template.docx"'
            return response
            
        except Exception as e:
            return Response(
                {"error": f"Failed to generate template: {str(e)}"}, 
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )
        
    
    @action(detail=True,methods=['post'],url_path='download-agreement-letter')
    def download_agreement_letter(self,request,pk=None):
        """
        Download agreement letter for a single document generation for employees.
        Requires that an appointment letter has already been generated for this employee
        """

        try:
            document_generation=get_object_or_404(DocumentGeneration,pk=pk)

            appointment_letter_type=EmployeeDocumentType.objects.filter(
                slug='appointment-letter'
            ).first()

            """check if appointment letter is generated for this employee"""
            appointment_letter_exists=DocumentGeneration.objects.filter(
                employee=document_generation.employee,
                template__document_type=appointment_letter_type,
                status='generated'
            )

            if not appointment_letter_exists:
                return Response({
                    "error":"Appointment letter not found for this employee",
                    "message":"An appointment letter must be generated before creating agreement letter",
                    "employee":document_generation.employee.employee_id,
                    "employee_name":document_generation.employee.employee_full_name()
                })
            from docx import Document
            from docx.shared import Inches
            from io import BytesIO
            
            doc = Document()
            
            # Set margins
            sections = doc.sections
            for section in sections:
                section.top_margin = Inches(1.5)
                section.bottom_margin = Inches(0.5)
                section.left_margin = Inches(0.8)
                section.right_margin = Inches(0.8)
            
            # Get context data
            context = document_generation.get_context_data()
            
            # Build agreement letter document content
            self.build_agreement_letter_docx(doc, context)
            
            # Save to memory
            doc_io = BytesIO()
            doc.save(doc_io)
            doc_io.seek(0)

            # Return file for direct download
            response = HttpResponse(
                doc_io.read(),
                content_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document"
            )
            filename = f"{document_generation.document_number}_Agreement.docx"
            response['Content-Disposition'] = f'attachment; filename="{filename}"'
            return response
        
        except Exception as e:
            return Response(
                {"error": f"Failed to download agreement letter: {str(e)}"}, 
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )
        
    def build_agreement_letter_docx(self, doc, context):
        """
        Build agreement letter using native python-docx with proper spacing.
        Customize this method based on your agreement letter format.
        """
        from docx.shared import Pt
        from docx.enum.text import WD_ALIGN_PARAGRAPH
        from docx.shared import Inches
        
        context_bn={
            "employee_full_name":self.translate_to_bangla(context['employee_full_name']),
            'designation': self.translate_to_bangla(context['designation']),
            'department': self.translate_to_bangla(context['department']),
            'company_name': self.translate_to_bangla(context['company_name']),
            'working_location': self.translate_to_bangla(context['working_location']),
            'joining_date': self.translate_to_bangla(context['joining_date']),
            'document_number': self.translate_to_bangla(context['document_number']),
            'generated_date':self.translate_to_bangla(context['generated_date']),
            'employee_address':self.translate_to_bangla(context['employee_address']),
            'employee_phone':self.translate_to_bangla(context['employee_phone']),
            

        }
        # Set document margins
        section = doc.sections[0]
        section.top_margin = Inches(2)
        section.bottom_margin = Inches(1)
        section.left_margin = Inches(1.2)
        section.right_margin = Inches(1)
        
        # Set default paragraph spacing
        style = doc.styles['Normal']
        style.paragraph_format.space_before = Pt(0)
        style.paragraph_format.space_after = Pt(6)
        style.paragraph_format.line_spacing = 1.2
        
        # Title in Bangla
        p = doc.add_paragraph()
        p.alignment = WD_ALIGN_PARAGRAPH.CENTER
        p.paragraph_format.space_before = Pt(0)
        p.paragraph_format.space_after = Pt(24)
        run = p.add_run("চুক্তিপত্র")  # "Employment Agreement" in Bangla
        run.font.name = 'SutonnyMJ'  # Use a Bangla font
        run.font.size = Pt(16)
        run.font.bold = True
        
        # Reference and Date
        p = doc.add_paragraph()
        p.paragraph_format.space_before = Pt(12)
        p.paragraph_format.space_after = Pt(12)
        run = p.add_run(f"স্মারক: {context_bn['document_number']}")
        run.font.name = 'SutonnyMJ'
        run.font.size = Pt(12)
        run.font.bold = True
        
        p = doc.add_paragraph()
        p.paragraph_format.space_before = Pt(0)
        p.paragraph_format.space_after = Pt(12)
        run = p.add_run(f"তারিখ: {context_bn['generated_date']}")
        run.font.name = 'SutonnyMJ'
        run.font.size = Pt(12)
        run.font.bold = True
        
        # Introduction paragraph with translated data
        p = doc.add_paragraph()
        p.paragraph_format.space_before = Pt(12)
        p.paragraph_format.space_after = Pt(12)
        intro_text = f"এই চুক্তিপত্র {context_bn['joining_date']} তারিখে {context_bn['company_name']} ('নিয়োগকর্তা') এবং {context_bn['employee_full_name']} এর মধ্যে স্বাক্ষরিত হয়েছে। {context_bn['designation']} {context_bn['employee_address']}"
        run = p.add_run(intro_text)
        run.font.name = 'SutonnyMJ'
        run.font.size = Pt(12)

    def translate_to_bangla(self,text):
        """
        Translate english text to bangla using google translate
        returns the original text if translation fails
        """

        if not text:
            return text
        try:
            from googletrans import Translator
            translator=Translator()
            translated=translator.translate(str(text),src='en',dest='bn')
            return translated.text
        except Exception as e:
            print(f"Error {str(e)}")
            return text