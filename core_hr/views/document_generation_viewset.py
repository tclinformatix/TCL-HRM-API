from rest_framework import viewsets, status
from rest_framework.decorators import action
from rest_framework.response import Response
from rest_framework.permissions import IsAuthenticated
from django_filters.rest_framework import DjangoFilterBackend
from django.shortcuts import get_object_or_404
from django.http import HttpResponse
from django.template.loader import render_to_string
from employee.models import EmployeeBasicInformation
from core_hr.models import EmployeeDocumentType, DocumentTemplate, DocumentGeneration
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
        """Download generated document as DOCX"""
        document_generation = get_object_or_404(DocumentGeneration, pk=pk)

        if document_generation.status != 'generated':
            return Response(
                {"error": "Document must be generated before download"}, 
                status=status.HTTP_400_BAD_REQUEST
            )
        from htmldocx import HtmlToDocx
        from docx import Document
        from io import BytesIO
        # Get HTML content
        html_content = document_generation.generated_content

        # Create a new Word document
        doc = Document()
        parser = HtmlToDocx()

        # Parse HTML into the docx
        parser.add_html_to_document(html_content, doc)

        # Save to memory
        doc_io = BytesIO()
        doc.save(doc_io)
        doc_io.seek(0)

        # Return DOCX as response
        response = HttpResponse(
            doc_io.read(),
            content_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document"
        )
        response['Content-Disposition'] = f'attachment; filename="{document_generation.document_number}.docx"'
        return response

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

