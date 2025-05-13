from rest_framework import viewsets, status
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from django.db import transaction
import json
from audit.models import CRUDLog
from utils import crud_logging
from utils.crud_logging import CRUDLoggingMixin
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
        model_name = self.get_serializer_class().Meta.model.__name__
        record_id = str(instance.pk) if instance else None
        
        # Get IP address and user agent from request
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

class IndustryViewSet(viewsets.ModelViewSet):
    queryset = Industry.objects.all()
    serializer_class = IndustrySerializer
    permission_classes = [IsAuthenticated]
    
    def create(self, request, *args, **kwargs):
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        with transaction.atomic():
            instance = serializer.save()
            self.log_action('CREATE', instance, serializer.data)
        headers = self.get_success_headers(serializer.data)
        return Response(serializer.data, status=status.HTTP_201_CREATED, headers=headers)