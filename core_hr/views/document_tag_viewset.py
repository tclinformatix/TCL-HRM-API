from rest_framework import viewsets, status
from rest_framework.decorators import action
from rest_framework.response import Response
from rest_framework.permissions import IsAuthenticated,AllowAny
from django.shortcuts import get_object_or_404
from django.db import transaction
from core_hr.models import *
from core_hr.serializers import DocumentTagSerializer
from employee.models import *

class DocumentTagViewSet(viewsets.ModelViewSet):
    queryset = DocumentTag.objects.all()
    serializer_class = DocumentTagSerializer  # You'll need to create this
    permission_classes = [AllowAny]

    @action(detail=False, methods=['post'], url_path='tag-to-additional-documents')
    def tag_to_additional_documents(self, request):
        """Create EmployeeAdditionalDocuments record and tag document to it"""
        document_file_id = request.data.get('document_file_id')
        employee_id = request.data.get('employee_id')
        notes = request.data.get('notes', '')

        if not document_file_id or not employee_id:
            return Response(
                {'error': 'document_file_id and employee_id are required'}, 
                status=status.HTTP_400_BAD_REQUEST
            )

        # Get the related objects
        document_file = get_object_or_404(DocumentFile, id=document_file_id)
        employee = get_object_or_404(EmployeeBasicInformation, employee_id=employee_id)

        with transaction.atomic():
            # Create new EmployeeAdditionalDocuments record
            employee_additional_doc = EmployeeAdditionalDocuments.objects.create(
                employee_id=employee,
                document=document_file.document_file  # Assuming DocumentFile has a file field
            )

            tagged_by_user = request.user if request.user.is_authenticated else None
            if not tagged_by_user:
                # For testing - get any HRMUser or create one
                from django.contrib.auth import get_user_model
                User = get_user_model()
                tagged_by_user = User.objects.first()
                
            document_tag = DocumentTag.objects.create(
                document_file=document_file,
                employee_id=employee,
                employee_other_documents=employee_additional_doc,
                tagged_by=tagged_by_user,
                notes=notes
            )

        return Response({
            'message': 'Employee additional document created and tagged successfully',
            'additional_document_id': employee_additional_doc.id,
            'tag_id': document_tag.id
        }, status=status.HTTP_201_CREATED)
    
    @action(detail=False, methods=['post'], url_path='tag-to-work-experience')
    def tag_to_work_experience(self, request):
        """Create EmployeeWorkExperience record and tag document to it"""
        document_file_id = request.data.get('document_file_id')
        employee_id = request.data.get('employee_id')
        notes = request.data.get('notes', '')
        if not document_file_id or not employee_id:
            return Response(
                {'error': 'document_file_id and employee_id are required'}, 
                status=status.HTTP_400_BAD_REQUEST
            )

        document_file = get_object_or_404(DocumentFile, id=document_file_id)
        employee = get_object_or_404(EmployeeBasicInformation, employee_id=employee_id)

        if EmployeeWorkExperience.objects.filter(employee_id=employee).exists():
            return Response(
                {'error': 'Work experience record already exists for this employee'}, 
                status=status.HTTP_400_BAD_REQUEST
            )

        with transaction.atomic():
            # Create new EmployeeWorkExperience record
            employee_work_exp = EmployeeWorkExperience.objects.create(
                employee_id=employee,
                employee_previous_organization_experience_certificate=document_file.document_file
            )

            # Create the tag
            tagged_by_user = request.user if request.user.is_authenticated else None
            if not tagged_by_user:
                from django.contrib.auth import get_user_model
                User = get_user_model()
                tagged_by_user = User.objects.first()
                
            document_tag = DocumentTag.objects.create(
                document_file=document_file,
                employee_id=employee,
                employee_work_info=employee_work_exp,
                tagged_by=tagged_by_user,
                notes=notes
            )

        return Response({
            'message': 'Employee work experience created and tagged successfully',
            'work_experience_id': employee_work_exp.id,
            'tag_id': document_tag.id
        }, status=status.HTTP_201_CREATED)
    
    @action(detail=False, methods=['post'], url_path='tag-to-educational-info')
    def tag_to_educational_info(self, request):
        """Tag document(s) to employee educational information certificate fields"""
        document_file_ids = request.data.get('document_file_ids', [])
        document_file_id = request.data.get('document_file_id')  # Support single document too
        employee_id = request.data.get('employee_id')
        certificate_types = request.data.get('certificate_types', [])  # ['ssc', 'hsc', 'bachelor']
        certificate_type = request.data.get('certificate_type')  # 'bachelor' for single
        institution_name = request.data.get('institution_name', 'Default Institution')
        highest_degree = request.data.get('highest_degree', 'Bachelor')
        notes = request.data.get('notes', '')

        # Handle both single document and multiple documents
        if document_file_id and not document_file_ids:
            document_file_ids = [document_file_id]
        
        # Handle both single certificate_type and multiple certificate_types
        if certificate_type and not certificate_types:
            certificate_types = [certificate_type]

        if not document_file_ids or not employee_id:
            return Response(
                {'error': 'document_file_ids (or document_file_id) and employee_id are required'}, 
                status=status.HTTP_400_BAD_REQUEST
            )

        # If no certificate types specified, return error
        if not certificate_types:
            return Response(
                {'error': 'certificate_types (or certificate_type) is required'}, 
                status=status.HTTP_400_BAD_REQUEST
            )

        # Ensure we have certificate_type for each document
        if len(certificate_types) < len(document_file_ids):
            # Extend certificate_types by repeating the last one
            last_cert_type = certificate_types[-1] if certificate_types else 'bachelor'
            certificate_types.extend([last_cert_type] * (len(document_file_ids) - len(certificate_types)))

        employee = get_object_or_404(EmployeeBasicInformation, employee_id=employee_id)

        certificate_field_map = {
            'ssc': 'employee_ssc_certificate',
            'hsc': 'employee_hsc_certificate',
            'diploma': 'employee_diploma_certificate',
            'bachelor': 'employee_bachelor_certificate',
            'master': 'employee_master_certificate',
            'phd': 'employee_phd_certificate',
        }

        created_tags = []
        field_updates = {}

        with transaction.atomic():
            # Get tagged_by user for all documents
            tagged_by_user = request.user if request.user.is_authenticated else None
            if not tagged_by_user:
                # For testing - get any HRMUser or create one
                from django.contrib.auth import get_user_model
                User = get_user_model()
                tagged_by_user = User.objects.first()

            # Get or create EmployeeEducationalInformation record
            employee_edu_info, created = EmployeeEducationalInformation.objects.get_or_create(
                employee_id=employee,
                defaults={
                    'employee_highest_achieved_degree': highest_degree,
                    'employee_highest_achieving_institution_name': institution_name,
                }
            )

            # Process each document and create tags
            for index, doc_file_id in enumerate(document_file_ids):
                document_file = get_object_or_404(DocumentFile, id=doc_file_id)
                cert_type = certificate_types[index].lower()
                
                # Set the appropriate certificate field
                if cert_type in certificate_field_map:
                    field_name = certificate_field_map[cert_type]
                    # Only set if the field is currently empty/null
                    current_value = getattr(employee_edu_info, field_name)
                    if not current_value:
                        setattr(employee_edu_info, field_name, document_file.document_file)
                        field_updates[cert_type] = doc_file_id
                    else:
                        # Field already has a file, skip but still create tag
                        field_updates[cert_type] = f"already_exists (kept existing file)"
                
                # Create the tag
                document_tag = DocumentTag.objects.create(
                    document_file=document_file,
                    employee_id=employee,
                    employee_educational_info=employee_edu_info,
                    tagged_by=tagged_by_user,
                    notes=f"{notes} - {cert_type.upper()} certificate" if notes else f"{cert_type.upper()} certificate"
                )
                created_tags.append(document_tag.id)

            # Save the educational info with updated certificate fields
            employee_edu_info.save()

        return Response({
            'message': f'Educational information {"created" if created else "updated"} and {len(document_file_ids)} document(s) tagged successfully',
            'educational_info_id': employee_edu_info.id,
            'tag_ids': created_tags,
            'total_processed': len(document_file_ids),
            'field_updates': field_updates,
            'record_created': created
        }, status=status.HTTP_201_CREATED)