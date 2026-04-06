
from django.utils import timezone
from django.apps import apps
from django.db import models
from django.forms.models import model_to_dict
from django.http import HttpRequest
import json
import inspect

from audit.models import CRUDLog
from system_manager.utils.private_user_data import PrivateUserData


def log_crud_operation(request=None, user=None, action=None, model_name=None, record_id=None, changes=None):
    """
    Log a CRUD operation to the database.
    
    Parameters:
    - request: The HTTP request object (optional)
    - user: The user performing the operation (optional, will be extracted from request if not provided)
    - action: The CRUD operation type (CREATE, READ, UPDATE, DELETE)
    - model_name: The name of the model being operated on
    - record_id: The ID of the record being operated on
    - changes: JSON-serializable dict of changes made (for CREATE: complete object, 
              for UPDATE: only changed fields, for DELETE: complete object before deletion)
    
    Returns:
    - The created CRUDLog instance
    """
    if request and not user:
        user = request.user if hasattr(request, 'user') and request.user.is_authenticated else None
    
    # Get IP address and user agent if request is provided
    ip_address = None
    user_agent = None
    if request and isinstance(request, HttpRequest):
        ip_address = PrivateUserData._get_client_ip(request)
        user_agent = request.META.get('HTTP_USER_AGENT', '')
    
    # Create the log entry
    log_entry = CRUDLog.objects.create(
        user=user,
        action=action,
        model_name=model_name,
        record_id=str(record_id),
        timestamp=timezone.now(),
        ip_address=ip_address,
        user_agent=user_agent,
        changes=changes
    )
    
    return log_entry

class CRUDLoggingMiddleware:
    """
    Middleware to automatically log CRUD operations for Django REST Framework views.
    
    This middleware inspects the request method and response to determine what CRUD 
    operations were performed and logs them accordingly.
    """
    
    def __init__(self, get_response):
        self.get_response = get_response
    
    def __call__(self, request):
        response = self.get_response(request)
        
        # Process the response (post-view)
        return self.process_response(request, response)
    
    def process_response(self, request, response):
        """Process the response to log CRUD operations"""
        # Skip logging for non-API requests
        if not request.path.startswith('/api/'):
            return response
        
        # Skip logging for authentication-related requests
        if '/auth/' in request.path:
            # Authentication logs are handled separately in the views
            return response
        
        # Determine CRUD operation based on HTTP method
        http_method = request.method.upper()
        
        # Map HTTP methods to CRUD operations
        method_to_crud = {
            'GET': 'READ',
            'POST': 'CREATE',
            'PUT': 'UPDATE',
            'PATCH': 'UPDATE',
            'DELETE': 'DELETE'
        }
        
        if http_method not in method_to_crud:
            return response
        
        action = method_to_crud[http_method]
        
        # Try to extract model name and record ID from the request path
        path_parts = request.path.strip('/').split('/')
        if len(path_parts) < 2:
            # Path doesn't provide enough information to determine model and ID
            return response
        
        # The API path typically follows a pattern like /api/app_name/model_name/[id]/
        app_name = path_parts[1] if len(path_parts) > 1 else None
        model_name_slug = path_parts[2] if len(path_parts) > 2 else None
        record_id = path_parts[3] if len(path_parts) > 3 else None
        
        # Skip if we can't determine model name
        if not app_name or not model_name_slug:
            return response
        
        # Try to find the model class
        model_class = None
        for model in apps.get_models():
            if model._meta.app_label == app_name and model._meta.model_name == model_name_slug:
                model_class = model
                break
            
        # If model not found, try inferring it from view name
        if not model_class and hasattr(request, 'resolver_match') and request.resolver_match:
            view_func = request.resolver_match.func
            view_class = view_func.view_class if hasattr(view_func, 'view_class') else None
            
            if view_class:
                # Try to infer model from view class name (e.g., UserViewSet -> User)
                view_name = view_class.__name__
                if view_name.endswith('ViewSet'):
                    inferred_model_name = view_name[:-7]  # Remove 'ViewSet'
                elif view_name.endswith('View'):
                    inferred_model_name = view_name[:-4]  # Remove 'View'
                
                # Try to find the model using the inferred name
                for model in apps.get_models():
                    if model.__name__ == inferred_model_name:
                        model_class = model
                        model_name_slug = model._meta.model_name
                        break
        
        # If we still can't determine the model, return without logging
        if not model_class:
            return response
        
        # Determine changes based on the operation and response
        changes = None
        
        # For CREATE and UPDATE, extract changes from request data
        if action in ['CREATE', 'UPDATE'] and hasattr(request, 'data'):
            changes = request.data
            
            # For CREATE with a successful response, try to get the created object's ID
            if action == 'CREATE' and response.status_code in [200, 201] and not record_id:
                if hasattr(response, 'data') and isinstance(response.data, dict) and 'id' in response.data:
                    record_id = response.data['id']
        
        # For DELETE, try to get the object data before deletion
        elif action == 'DELETE' and record_id:
            try:
                obj = model_class.objects.get(pk=record_id)
                changes = model_to_dict(obj)
            except (model_class.DoesNotExist, ValueError):
                # Object might already be deleted or invalid ID
                changes = {'id': record_id}
        
        # Log the operation
        if record_id:  # Only log if we have a record ID
            log_crud_operation(
                request=request,
                action=action,
                model_name=model_class.__name__,
                record_id=record_id,
                changes=changes
            )
        
        return response

class CRUDLoggingMixin:
    """
    Mixin to add CRUD logging to Django REST Framework views.
    This can be used if you prefer to handle logging at the view level 
    rather than through middleware.
    """
    
    def perform_create(self, serializer):
        """Log CREATE operations"""
        instance = serializer.save()
        changes = serializer.validated_data
        
        log_crud_operation(
            request=self.request,
            action='CREATE',
            model_name=instance.__class__.__name__,
            record_id=instance.pk,
            changes=changes
        )
        
        return instance
    
    def perform_update(self, serializer):
        """Log UPDATE operations"""
        instance = serializer.save()
        changes = serializer.validated_data
        
        log_crud_operation(
            request=self.request,
            action='UPDATE',
            model_name=instance.__class__.__name__,
            record_id=instance.pk,
            changes=changes
        )
        
        return instance
    
    def perform_destroy(self, instance):
        """Log DELETE operations"""
        # Save instance data before deletion
        changes = model_to_dict(instance)
        record_id = instance.pk
        model_name = instance.__class__.__name__
        
        # Delete the instance
        instance.delete()
        
        # Log after deletion
        log_crud_operation(
            request=self.request,
            action='DELETE',
            model_name=model_name,
            record_id=record_id,
            changes=changes
        )