from rest_framework import viewsets, permissions, filters
from rest_framework.decorators import action
from rest_framework.response import Response
from django_filters.rest_framework import DjangoFilterBackend
from django.shortcuts import get_object_or_404
from django.apps import apps
from django.contrib.auth import get_user_model
from django.core.exceptions import PermissionDenied
from django.db.models import Q

from .models import CRUDLog
from .serializers import CRUDLogSerializer
from utils.crud_logging import log_crud_operation

User = get_user_model()

class CRUDLogViewSet(viewsets.ReadOnlyModelViewSet):
    """
    ViewSet for viewing CRUD audit logs with filtering capabilities
    """
    queryset = CRUDLog.objects.all()
    serializer_class = CRUDLogSerializer
    filter_backends = [DjangoFilterBackend, filters.SearchFilter, filters.OrderingFilter]
    filterset_fields = ['user', 'action', 'model_name', 'record_id']
    search_fields = ['model_name', 'record_id', 'changes']
    ordering_fields = ['timestamp', 'model_name', 'action']
    ordering = ['-timestamp']  # Default ordering
    
    def get_permissions(self):
        """
        Only staff users or users with proper permissions can access audit logs
        """
        permissions_classes = [permissions.IsAuthenticated]
        
        # Require additional permissions for list view
        if self.action == 'list':
            permissions_classes.append(permissions.IsAdminUser)
        
        return [permission() for permission in permissions_classes]
    
    def get_queryset(self):
        """
        Filter queryset based on user permissions
        """
        queryset = super().get_queryset()
        user = self.request.user
        
        # Admin users can see all logs
        if user.is_staff or user.is_superuser:
            return queryset
        
        # Regular users can only see their own logs or logs of records they have permission to view
        # This might need customization based on your permission model
        return queryset.filter(
            Q(user=user) |  # User's own actions
            Q(model_name__in=self._get_permitted_models(user))  # Models user has permissions for
        )
    
    def _get_permitted_models(self, user):
        """
        Get list of models the user has permission to view logs for
        """
        permitted_models = []
        
        # Check user permissions for each model
        for model in apps.get_models():
            model_name = model.__name__
            app_label = model._meta.app_label
            
            # Check if user has view permission for this model
            if user.has_perm(f'{app_label}.view_{model_name.lower()}'):
                permitted_models.append(model_name)
        
        return permitted_models
    
    @action(detail=False, methods=['get'], url_path='model/(?P<model_name>[^/.]+)')
    def model_logs(self, request, model_name=None):
        """
        Get audit logs for a specific model
        """
        # Check if model exists
        model_exists = False
        for model in apps.get_models():
            if model.__name__.lower() == model_name.lower():
                model_exists = True
                actual_model_name = model.__name__
                break
        
        if not model_exists:
            return Response({'error': f'Model {model_name} not found'}, status=404)
        
        # Filter logs for this model
        queryset = self.filter_queryset(self.get_queryset().filter(model_name=actual_model_name))
        
        # Paginate results
        page = self.paginate_queryset(queryset)
        if page is not None:
            serializer = self.get_serializer(page, many=True)
            return self.get_paginated_response(serializer.data)
        
        serializer = self.get_serializer(queryset, many=True)
        return Response(serializer.data)
    
    @action(detail=False, methods=['get'], url_path='record/(?P<model_name>[^/.]+)/(?P<record_id>[^/.]+)')
    def record_logs(self, request, model_name=None, record_id=None):
        """
        Get audit logs for a specific record
        """
        # Check if model exists
        model_exists = False
        for model in apps.get_models():
            if model.__name__.lower() == model_name.lower():
                model_exists = True
                actual_model_name = model.__name__
                model_class = model
                break
        
        if not model_exists:
            return Response({'error': f'Model {model_name} not found'}, status=404)
        
        # Try to find the record to check permissions
        try:
            record = model_class.objects.get(pk=record_id)
            
            # Check if user has permission to view this record
            if not request.user.is_staff and not request.user.is_superuser:
                app_label = model_class._meta.app_label
                if not request.user.has_perm(f'{app_label}.view_{model_class.__name__.lower()}'):
                    raise PermissionDenied("You don't have permission to view logs for this record")
        except model_class.DoesNotExist:
            # Record doesn't exist, but we still show logs if they have model permissions
            if not request.user.is_staff and not request.user.is_superuser:
                app_label = model_class._meta.app_label
                if not request.user.has_perm(f'{app_label}.view_{model_class.__name__.lower()}'):
                    raise PermissionDenied("You don't have permission to view logs for this model")
        
        # Log that someone viewed the audit trail (optional)
        log_crud_operation(
            request=request,
            action='READ',
            model_name='CRUDLog',
            record_id=f"{model_name}_{record_id}",
            changes=None
        )
        
        # Filter logs for this record
        queryset = self.filter_queryset(
            self.get_queryset().filter(
                model_name=actual_model_name,
                record_id=record_id
            )
        )
        
        # Paginate results
        page = self.paginate_queryset(queryset)
        if page is not None:
            serializer = self.get_serializer(page, many=True)
            return self.get_paginated_response(serializer.data)
        
        serializer = self.get_serializer(queryset, many=True)
        return Response(serializer.data)
    
    @action(detail=False, methods=['get'])
    def my_logs(self, request):
        """
        Get audit logs for the current user's actions
        """
        queryset = self.filter_queryset(self.get_queryset().filter(user=request.user))
        
        # Paginate results
        page = self.paginate_queryset(queryset)
        if page is not None:
            serializer = self.get_serializer(page, many=True)
            return self.get_paginated_response(serializer.data)
        
        serializer = self.get_serializer(queryset, many=True)
        return Response(serializer.data)