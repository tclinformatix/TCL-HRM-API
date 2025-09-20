from rest_framework import viewsets, status
from rest_framework.decorators import action
from rest_framework.response import Response
from rest_framework.permissions import IsAuthenticated
from django.shortcuts import get_object_or_404
from django.db import transaction
from django.core.exceptions import ValidationError
from django.template import Template, Context
from django.utils import timezone
from audit.utils import AuditLogMixin
import logging

from core_hr.models import EmployeeDocumentType, DocumentTemplate, DocumentGeneration
from core_hr.serializers import (
    EmployeeDocumentTypeSerializer,
    DocumentTemplateSerializer,
    DocumentGenerationSerializer,
    DocumentGenerationCreateSerializer,
    DocumentGenerationUpdateSerializer,
    DocumentTemplatePreviewSerializer
)


class EmployeeDocumentTypeViewSet(AuditLogMixin, viewsets.ModelViewSet):
    """ViewSet for Employee Document Types"""
    
    permission_classes = [IsAuthenticated]
    serializer_class = EmployeeDocumentTypeSerializer
    
    def get_queryset(self):
        queryset = EmployeeDocumentType.objects.all()
        
        # Filter by active status if requested
        if self.request.query_params.get('active_only') == 'true':
            queryset = queryset.filter(is_active=True)
        
        # Filter by category if requested
        category = self.request.query_params.get('category')
        if category:
            queryset = queryset.filter(category=category)
            
        return queryset.order_by('category', 'name')


class DocumentTemplateViewSet(AuditLogMixin, viewsets.ModelViewSet):
    """ViewSet for Document Templates"""
    
    permission_classes = [IsAuthenticated]
    serializer_class = DocumentTemplateSerializer
    
    def get_queryset(self):
        queryset = DocumentTemplate.objects.select_related('document_type', 'created_by')
        
        # Filter by active status
        if self.request.query_params.get('active_only') == 'true':
            queryset = queryset.filter(is_active=True)
        
        # Filter by document type
        document_type = self.request.query_params.get('document_type')
        if document_type:
            queryset = queryset.filter(document_type=document_type)
            
        return queryset.order_by('-created_at')
    
    @action(detail=True, methods=['post'], url_path='preview')
    def preview_template(self, request, pk=None):
        """Preview template with sample data"""
        try:
            template = get_object_or_404(DocumentTemplate, pk=pk)
            serializer = DocumentTemplatePreviewSerializer(data=request.data)
            
            if serializer.is_valid():
                sample_data = serializer.validated_data.get('sample_data', {})
                
                # Default sample data
                default_data = {
                    'employee_name': 'John Doe',
                    'department': 'IT Department',
                    'designation': 'Software Developer',
                    'company_name': 'Sample Company Ltd',
                    'base_salary': 75000,
                    'joining_date': '2024-04-01',
                    'generated_date': timezone.now().strftime('%Y-%m-%d'),
                    'document_number': 'DOC-PREVIEW-001'
                }
                
                # Merge with provided sample data
                context_data = {**default_data, **sample_data}
                
                # Render template
                django_template = Template(template.template_content)
                context = Context(context_data)
                rendered_content = django_template.render(context)
                
                self.log_action(
                    request=request,
                    action='READ',
                    model_name='DocumentTemplate',
                    record_id=pk
                )
                
                return Response({
                    "template_name": template.name,
                    "rendered_content": rendered_content,
                    "sample_data": context_data
                }, status=status.HTTP_200_OK)
            else:
                return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)
                
        except Exception as e:
            logging.getLogger('document_generation').error(f"Template preview error: {str(e)}")
            return Response(
                {"error": f"Failed to preview template: {str(e)}"},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )


class DocumentGenerationViewSet(AuditLogMixin, viewsets.ModelViewSet):
    """ViewSet for Document Generation"""
    
    permission_classes = [IsAuthenticated]
    
    def get_queryset(self):
        queryset = DocumentGeneration.objects.select_related(
            'employee', 'template__document_type', 'created_by', 'generated_by'
        ).prefetch_related('template')
        
        # Filter by employee
        employee_id = self.request.query_params.get('employee')
        if employee_id:
            queryset = queryset.filter(employee_id=employee_id)
        
        # Filter by status
        status_filter = self.request.query_params.get('status')
        if status_filter:
            queryset = queryset.filter(status=status_filter)
        
        # Filter by document type
        document_type = self.request.query_params.get('document_type')
        if document_type:
            queryset = queryset.filter(template__document_type=document_type)
            
        return queryset.order_by('-created_at')
    
    def get_serializer_class(self):
        """Use different serializers for different actions"""
        if self.action == 'create':
            return DocumentGenerationCreateSerializer
        elif self.action in ['update', 'partial_update']:
            return DocumentGenerationUpdateSerializer
        return DocumentGenerationSerializer
    
    @action(detail=True, methods=['patch'], url_path='generate-content')
    def generate_content(self, request, pk=None):
        """Generate document content"""
        try:
            document_generation = get_object_or_404(DocumentGeneration, pk=pk)
            
            if not document_generation.can_be_generated():
                return Response(
                    {"error": "Document cannot be generated in current status"},
                    status=status.HTTP_400_BAD_REQUEST
                )
            
            with transaction.atomic():
                template = document_generation.template
                
                # Get effective data using model method
                context_data = document_generation.get_effective_data()
                
                # Add document metadata
                context_data.update({
                    'document_number': document_generation.document_number,
                    'generated_date': timezone.now().strftime('%Y-%m-%d')
                })
                
                # Create employee object for template compatibility
                employee = document_generation.employee
                context_data['employee'] = type('obj', (object,), {
                    'employee_full_name': lambda: context_data.get('employee_name', ''),
                    'employee_first_name': employee.employee_first_name,
                    'employee_last_name': employee.employee_last_name,
                    'employee_joining_date': context_data.get('employee_joining_date'),
                    'employee_department': type('obj', (object,), {
                        'department_name': context_data.get('department', 'N/A')
                    })() if context_data.get('department') else None,
                    'employee_designation': type('obj', (object,), {
                        'designation_name': context_data.get('designation', 'N/A')
                    })() if context_data.get('designation') else None,
                    'employee_working_location': type('obj', (object,), {
                        'location_name': context_data.get('working_location', 'N/A')
                    })() if context_data.get('working_location') else None,
                    'employee_company': type('obj', (object,), {
                        'company_name': context_data.get('company_name', '')
                    })() if context_data.get('company_name') else employee.employee_company
                })()
                
                # Create salary object for template compatibility
                context_data['salary'] = type('obj', (object,), {
                    'base_salary': context_data.get('base_salary', 0),
                    'salary_amount': context_data.get('salary_amount', context_data.get('base_salary', 0)),
                    'custom_base_salary': context_data.get('custom_base_salary')
                })()
                
                # Render template
                django_template = Template(template.template_content)
                context = Context(context_data)
                rendered_content = django_template.render(context)
                
                # Update document using model method
                document_generation.generated_content = rendered_content
                document_generation.mark_as_generated(request.user)
                
                self.log_action(
                    request=request,
                    action='UPDATE',
                    model_name='DocumentGeneration',
                    record_id=pk
                )
            
            serializer = DocumentGenerationSerializer(document_generation)
            return Response({
                "message": "Document content generated successfully",
                "data": serializer.data,
                "employee_type": document_generation.employee_type
            }, status=status.HTTP_200_OK)
            
        except ValidationError as e:
            return Response({"error": str(e)}, status=status.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logging.getLogger('document_generation').error(
                f"Error in generate_content: {str(e)}", exc_info=True
            )
            return Response(
                {"error": f"Failed to generate document: {str(e)}"},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )
    
    @action(detail=True, methods=['patch'], url_path='regenerate')
    def regenerate_content(self, request, pk=None):
        """Reset document for regeneration"""
        try:
            document_generation = get_object_or_404(DocumentGeneration, pk=pk)
            
            with transaction.atomic():
                # Update field values if provided
                new_field_values = request.data.get('field_values')
                if new_field_values:
                    document_generation.field_values = new_field_values
                    document_generation.save()
                
                # Reset using model method
                document_generation.regenerate()
                
                self.log_action(
                    request=request,
                    action='UPDATE',
                    model_name='DocumentGeneration',
                    record_id=pk
                )
            
            serializer = DocumentGenerationSerializer(document_generation)
            return Response({
                "message": "Document reset for regeneration successfully",
                "data": serializer.data
            }, status=status.HTTP_200_OK)
            
        except ValidationError as e:
            return Response({"error": str(e)}, status=status.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logging.getLogger('document_generation').error(
                f"Error in regenerate_content: {str(e)}"
            )
            return Response(
                {"error": "Failed to reset document"},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )
    
    @action(detail=False, methods=['get'], url_path='by-employee/(?P<employee_id>[^/.]+)')
    def by_employee(self, request, employee_id=None):
        """Get all documents for a specific employee"""
        try:
            queryset = self.get_queryset().filter(employee_id=employee_id)
            serializer = DocumentGenerationSerializer(queryset, many=True)
            
            self.log_action(
                request=request,
                action='READ',
                model_name='DocumentGeneration',
                record_id=f'employee-{employee_id}'
            )
            
            return Response({
                "employee_id": employee_id,
                "documents": serializer.data,
                "count": queryset.count()
            }, status=status.HTTP_200_OK)
            
        except Exception as e:
            return Response(
                {"error": f"Failed to fetch employee documents: {str(e)}"},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )
    
 