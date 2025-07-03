from django.db import transaction
from django.shortcuts import get_object_or_404
from django.db.models import Q
from rest_framework import viewsets, status
from rest_framework.decorators import action
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from audit.utils import AuditLogMixin
from service_inventory.models import ItemCategory
from service_inventory.serializers import ItemCategorySerializer, ItemCategoryListSerializer


class ItemCategoryViewSet(AuditLogMixin, viewsets.ViewSet):
    """
    ViewSet for managing item categories.
    Provides CRUD operations with audit logging.
    """
    permission_classes = [IsAuthenticated]
    
    def get_queryset(self):
        return ItemCategory.objects.all().prefetch_related('subcategories', 'materials')
    
    @action(detail=False, methods=['get'])
    def fetch_all(self, request):
        """Fetch all item categories"""
        try:
            queryset = self.get_queryset()
            serializer = ItemCategorySerializer(queryset, many=True)
            
            # Log the read action
            self.log_action(
                request=request,
                action='READ',
                model_name='ItemCategory',
                record_id='all'
            )
            
            return Response(serializer.data, status=status.HTTP_200_OK)
        except Exception as e:
            return Response(
                {"error": f"Failed to fetch categories: {str(e)}"}, 
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )
    
    @action(detail=True, methods=['get'])
    def fetch_category(self, request, pk=None):
        """Fetch a single item category"""
        try:
            category = get_object_or_404(ItemCategory, pk=pk)
            serializer = ItemCategorySerializer(category)
            
            # Log the read action
            self.log_action(
                request=request,
                action='READ',
                model_name='ItemCategory',
                record_id=str(pk),
                operation='fetch_category'
            )
            
            return Response(serializer.data, status=status.HTTP_200_OK)
        except Exception as e:
            return Response(
                {"error": f"Category not found: {str(e)}"}, 
                status=status.HTTP_404_NOT_FOUND
            )
    
    @action(detail=False, methods=['get'])
    def search_categories(self, request):
        """Search categories by name"""
        search_term = request.query_params.get('search')
        if not search_term:
            return Response(
                {"error": "search parameter is required"}, 
                status=status.HTTP_400_BAD_REQUEST
            )
        
        try:
            queryset = self.get_queryset().filter(
                Q(name__icontains=search_term) | 
                Q(description__icontains=search_term)
            )
            serializer = ItemCategoryListSerializer(queryset, many=True)
            
            # Log the read action
            self.log_action(
                request=request,
                action='READ',
                model_name='ItemCategory',
                record_id=f'search_{search_term}',
                operation='search_categories'
            )
            
            return Response(serializer.data, status=status.HTTP_200_OK)
        except Exception as e:
            return Response(
                {"error": "Search failed"}, 
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )
    
    @action(detail=False, methods=['post'])
    def create_category(self, request):
        """Create a new item category"""
        serializer = ItemCategorySerializer(data=request.data)
        
        if serializer.is_valid():
            with transaction.atomic():
                category = serializer.save()
                
                # Log the create action
                self.log_action(
                    request=request,
                    action='CREATE',
                    model_name='ItemCategory',
                    record_id=str(category.id),
                    changes=serializer.data,
                )
                
                return Response(serializer.data, status=status.HTTP_201_CREATED)
        return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)
    
    @action(detail=True, methods=['put'])
    def update_category(self, request, pk=None):
        """Update an existing item category"""
        try:
            category = get_object_or_404(ItemCategory, pk=pk)
            
            # Get old data for logging
            old_data = ItemCategorySerializer(category).data
            
            serializer = ItemCategorySerializer(category, data=request.data)
            if serializer.is_valid():
                with transaction.atomic():
                    category = serializer.save()
                    
                    # Get new data and track changes
                    new_data = ItemCategorySerializer(category).data
                    changes = self._get_changes(old_data, new_data)
                    
                    # Log the update action
                    self.log_action(
                        request=request,
                        action='UPDATE',
                        model_name='ItemCategory',
                        record_id=str(pk),
                        changes=changes
                    )
                    
                    return Response(serializer.data, status=status.HTTP_200_OK)
            return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)
        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_404_NOT_FOUND)
    
    @action(detail=True, methods=['delete'])
    def delete_category(self, request, pk=None):
        """Delete an item category"""
        try:
            category = get_object_or_404(ItemCategory, pk=pk)
            
            # Check if category has subcategories or items
            if category.subcategories.exists():
                return Response(
                    {"error": "Cannot delete category with existing subcategories"}, 
                    status=status.HTTP_400_BAD_REQUEST
                )
            
            if category.materials.exists():
                return Response(
                    {"error": "Cannot delete category with existing items"}, 
                    status=status.HTTP_400_BAD_REQUEST
                )
            
            # Get data for logging before deleting
            category_data = ItemCategorySerializer(category).data
            
            with transaction.atomic():
                category.delete()
                
                # Log the delete action
                self.log_action(
                    request=request,
                    action='DELETE',
                    model_name='ItemCategory',
                    record_id=str(pk),
                    changes=category_data
                )
                
                return Response(status=status.HTTP_204_NO_CONTENT)
        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_404_NOT_FOUND)