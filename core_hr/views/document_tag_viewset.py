from rest_framework import viewsets, status
from rest_framework.decorators import action
from rest_framework.response import Response
from rest_framework.permissions import IsAuthenticated,AllowAny
from django.shortcuts import get_object_or_404
from django.db import transaction
from core_hr.models import *
from core_hr.serializers import DocumentTagSerializer
from employee.models import *
from manage_permissions.crud_permissions import permission_gated_crud
from manage_permissions.manage_permission_decorators import require_permission

@permission_gated_crud('restricted')
class DocumentTagViewSet(viewsets.ModelViewSet):
    queryset = DocumentTag.objects.all()
    serializer_class = DocumentTagSerializer 
    permission_classes = [IsAuthenticated]

    @require_permission(['restricted'],['view'])
    @action(detail=False, methods=['post'], url_path='tag-to-additional-documents')
    def tag_to_additional_documents(self, request):
        """Create EmployeeAdditionalDocuments record(s) and tag document(s) to it"""
        document_file_ids = request.data.get('document_file_ids', [])
        document_file_id = request.data.get('document_file_id')
        employee_id = request.data.get('employee_id')
        notes = request.data.get('notes', '')

        # Convert single document_file_id to list format
        if document_file_id and not document_file_ids:
            document_file_ids = [document_file_id]

        if not document_file_ids or not employee_id:
            return Response(
                {'error': 'document_file_ids (or document_file_id) and employee_id are required'}, 
                status=status.HTTP_400_BAD_REQUEST
            )

        # Get the employee object
        employee = get_object_or_404(EmployeeBasicInformation, employee_id=employee_id)

        created_additional_docs = []
        created_tags = []

        with transaction.atomic():
            # Use the authenticated user
            tagged_by_user = request.user

            for index, doc_file_id in enumerate(document_file_ids):
                document_file = get_object_or_404(DocumentFile, id=doc_file_id)
                
                # Create new EmployeeAdditionalDocuments record for each document
                employee_additional_doc = EmployeeAdditionalDocuments.objects.create(
                    employee_id=employee,
                    document=document_file.document_file  
                )
                created_additional_docs.append(employee_additional_doc.id)
                    
                # Create the tag for each document
                document_tag = DocumentTag.objects.create(
                    document_file=document_file,
                    employee_id=employee,
                    employee_other_documents=employee_additional_doc,
                    tagged_by=tagged_by_user,
                    notes=f"{notes} - Additional document {index + 1}" if notes else f"Additional document {index + 1}"
                )
                created_tags.append(document_tag.id)

        return Response({
            'message': f'{len(document_file_ids)} Employee additional document(s) created and tagged successfully',
            'additional_document_ids': created_additional_docs,
            'tag_ids': created_tags,
            'total_processed': len(document_file_ids)
        }, status=status.HTTP_201_CREATED)

    @require_permission(['restricted'],['view'])
    @action(detail=False, methods=['post'], url_path='tag-to-work-experience')
    def tag_to_work_experience(self, request):
        """Create EmployeeWorkExperience record and tag document(s) to it"""
        document_file_ids = request.data.get('document_file_ids', [])
        document_file_id = request.data.get('document_file_id')
        employee_id = request.data.get('employee_id')
        notes = request.data.get('notes', '')
        
        # Convert single document_file_id to list format
        if document_file_id and not document_file_ids:
            document_file_ids = [document_file_id]
        
        if not document_file_ids or not employee_id:
            return Response(
                {'error': 'document_file_ids (or document_file_id) and employee_id are required'}, 
                status=status.HTTP_400_BAD_REQUEST
            )

        employee = get_object_or_404(EmployeeBasicInformation, employee_id=employee_id)

        created_tags = []
        certificate_set = False

        with transaction.atomic():
            # Use the authenticated user
            tagged_by_user = request.user

            # Get or create EmployeeWorkExperience record (unique per employee)
            employee_work_exp, created = EmployeeWorkExperience.objects.get_or_create(
                employee_id=employee,
                defaults={}
            )

            for index, doc_file_id in enumerate(document_file_ids):
                document_file = get_object_or_404(DocumentFile, id=doc_file_id)
                
                # Set the certificate field for the first document if it's currently empty
                if index == 0 and not employee_work_exp.employee_previous_organization_experience_certificate:
                    employee_work_exp.employee_previous_organization_experience_certificate = document_file.document_file
                    certificate_set = True
                
                # Create the tag for each document (this is how ALL documents are stored/tracked)
                document_tag = DocumentTag.objects.create(
                    document_file=document_file,
                    employee_id=employee,
                    employee_work_info=employee_work_exp,
                    tagged_by=tagged_by_user,
                    notes=f"{notes} - Work experience document {index + 1}" if notes else f"Work experience document {index + 1}"
                )
                created_tags.append(document_tag.id)

            # Save the work experience record with updated certificate field (if applicable)
            employee_work_exp.save()

        return Response({
            'message': f'Employee work experience {"created" if created else "updated"} and {len(document_file_ids)} document(s) tagged successfully',
            'work_experience_id': employee_work_exp.id,
            'tag_ids': created_tags,
            'total_processed': len(document_file_ids),
            'certificate_field_set': certificate_set,
            'record_created': created,
            'note': 'Only first document is stored in certificate field. All documents are accessible via tags.'
        }, status=status.HTTP_201_CREATED)
    
    @require_permission(['restricted'],['view'])
    @action(detail=False, methods=['post'], url_path='tag-to-educational-info')
    def tag_to_educational_info(self, request):
        """Tag document(s) to employee educational information certificate fields"""
        document_file_ids = request.data.get('document_file_ids', [])
        document_file_id = request.data.get('document_file_id')  
        employee_id = request.data.get('employee_id')
        certificate_types = request.data.get('certificate_types', [])  
        certificate_type = request.data.get('certificate_type') 
        institution_name = request.data.get('institution_name', 'Default Institution')
        highest_degree = request.data.get('highest_degree', 'Bachelor')
        notes = request.data.get('notes', '')

        if document_file_id and not document_file_ids:
            document_file_ids = [document_file_id]
        
        if certificate_type and not certificate_types:
            certificate_types = [certificate_type]

        if not document_file_ids or not employee_id:
            return Response(
                {'error': 'document_file_ids (or document_file_id) and employee_id are required'}, 
                status=status.HTTP_400_BAD_REQUEST
            )

        if not certificate_types:
            return Response(
                {'error': 'certificate_types (or certificate_type) is required'}, 
                status=status.HTTP_400_BAD_REQUEST
            )

        if len(certificate_types) < len(document_file_ids):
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
            # Use the authenticated user
            tagged_by_user = request.user

            employee_edu_info, created = EmployeeEducationalInformation.objects.get_or_create(
                employee_id=employee,
                defaults={
                    'employee_highest_achieved_degree': highest_degree,
                    'employee_highest_achieving_institution_name': institution_name,
                }
            )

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