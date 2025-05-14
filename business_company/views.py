from rest_framework import viewsets, status
from rest_framework.decorators import action
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from django.db import transaction, IntegrityError, DatabaseError
from audit.models import CRUDLog
from .models import (
    Industry, CompanyGroup, Company, CompanyRelationship,
    CompanyDocument, ExternalContact, CompanyLocation,
    DepartmentType, CompanyDepartment, Designation
)
from .serializers import (
    IndustrySerializer, CompanyGroupSerializer, CompanySerializer,
    CompanyRelationshipSerializer, CompanyDocumentSerializer,
    ExternalContactSerializer, CompanyLocationSerializer,
    DepartmentTypeSerializer, CompanyDepartmentSerializer,
    DesignationSerializer
)

class AuditLogMixin:
    """Mixin to add audit logging functionality to viewsets"""
    
    def log_action(self, action, instance=None, changes=None):
        """Create an audit log entry"""
        model_name = instance.__class__.__name__ if instance else self.queryset.model.__name__
        record_id = str(instance.pk) if instance else None
        
        ip_address = self.request.META.get('REMOTE_ADDR')
        user_agent = self.request.META.get('HTTP_USER_AGENT', '')
        
        CRUDLog.objects.create(
            user=self.request.user,
            action=action,
            model_name=model_name,
            record_id=record_id,
            ip_address=ip_address,
            user_agent=user_agent,
            changes=changes
        )
    
    def get_changes_dict(self, old_instance, new_data):
        """Get dictionary of changes between old and new data"""
        changes = {}
        for key, new_value in new_data.items():
            old_value = getattr(old_instance, key, None)
            if old_value != new_value:
                changes[key] = {
                    'old': str(old_value) if old_value is not None else None,
                    'new': str(new_value) if new_value is not None else None
                }
        return changes

class IndustryViewSet(AuditLogMixin, viewsets.ViewSet):
    """
    ViewSet for Industry model providing CRUD operations.
    All operations are logged for audit purposes.
    """
    
    queryset = Industry.objects.all()
    permission_classes = [IsAuthenticated]
    
    @action(detail=False, methods=['GET'], url_path='fetch-all', url_name='fetch-all')
    def fetch_all_industries(self, request):
        """
        Retrieves all industries.
        """
        industries = Industry.objects.all().order_by('-pk')
        serializer = IndustrySerializer(industries, many=True)
        self.log_action('READ')
        return Response(serializer.data, status=status.HTTP_200_OK)
    
    @action(detail=True, methods=['GET'], url_path='fetch-industry', url_name='fetch-industry')
    def fetch_industry(self, request, pk=None):
        """
        Retrieves a single industry by ID.
        """
        try:
            industry = Industry.objects.get(pk=pk)
            serializer = IndustrySerializer(industry)
            self.log_action('READ', industry)
            return Response(serializer.data, status=status.HTTP_200_OK)
        except Industry.DoesNotExist:
            return Response({'error': 'Industry not found'}, status=status.HTTP_404_NOT_FOUND)
    
    @action(detail=False, methods=['POST'], url_path='create', url_name='create')
    def create_industry(self, request):
        """
        Creates a new industry.
        """
        serializer = IndustrySerializer(data=request.data)
        if serializer.is_valid():
            try:
                with transaction.atomic():
                    instance = serializer.save()
                    self.log_action('CREATE', instance, serializer.data)
                return Response(serializer.data, status=status.HTTP_201_CREATED)
            except IntegrityError as e:
                return Response({'error': 'Duplicate industry name'}, status=status.HTTP_400_BAD_REQUEST)
        return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)

    @action(detail=True, methods=['PUT'], url_path='update', url_name='update')
    def update_industry(self, request, pk=None):
        """
        Updates an existing industry.
        """
        try:
            industry = Industry.objects.get(pk=pk)
            old_data = IndustrySerializer(industry).data
            serializer = IndustrySerializer(industry, data=request.data)
            if serializer.is_valid():
                with transaction.atomic():
                    changes = self.get_changes_dict(industry, serializer.validated_data)
                    instance = serializer.save()
                    self.log_action('UPDATE', instance, changes)
                return Response(serializer.data, status=status.HTTP_200_OK)
            return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)
        except Industry.DoesNotExist:
            return Response({'error': 'Industry not found'}, status=status.HTTP_404_NOT_FOUND)
    
    @action(detail=True, methods=['DELETE'], url_path='delete', url_name='delete')
    def delete_industry(self, request, pk=None):
        """
        Deletes an industry.
        """
        try:
            industry = Industry.objects.get(pk=pk)
            industry_data = IndustrySerializer(industry).data
            with transaction.atomic():
                self.log_action('DELETE', industry, industry_data)
                industry.delete()
            return Response({'message': 'Industry deleted successfully'}, status=status.HTTP_204_NO_CONTENT)
        except Industry.DoesNotExist:
            return Response({'error': 'Industry not found'}, status=status.HTTP_404_NOT_FOUND)