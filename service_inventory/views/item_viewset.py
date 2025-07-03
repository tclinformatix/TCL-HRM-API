from django.db import transaction
from django.shortcuts import get_object_or_404
from django.db.models import Q
from rest_framework import viewsets, status
from rest_framework.decorators import action
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from audit.utils import AuditLogMixin
from service_inventory.models import Item
from service_inventory.serializers import ItemSerializer, ItemListSerializer


class ItemViewSet(AuditLogMixin, viewsets.ViewSet):
    """
    ViewSet for managing items.
    Provides CRUD operations with audit logging.
    """
    permission_classes = [IsAuthenticated]
    
    def get_queryset(self):
        return Item.objects.all().select_related('category', 'subcategory', 'unit')
    
    @action(detail=False, methods=['get'])
    def fetch_all(self, request):
        """Fetch all items"""
        try:
            queryset = self.get_queryset()
            serializer = ItemListSerializer(queryset, many=True)
            
            # Log the read action
            self.log_action(
                request=request,
                action='READ',
                model_name='Item',
                record_id='all'
            )
            
            return Response(serializer.data, status=status.HTTP_200_OK)
        except Exception as e:
            return Response(
                {"error": f"Failed to fetch items: {str(e)}"}, 
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )
    
    @action(detail=True, methods=['get'])
    def fetch_item(self, request, pk=None):
        """Fetch a single item"""
        try:
            item = get_object_or_404(Item, pk=pk)
            serializer = ItemSerializer(item)
            
            # Log the read action
            self.log_action(
                request=request,
                action='READ',
                model_name='Item',
                record_id=str(pk),
                operation='fetch_item'
            )
            
            return Response(serializer.data, status=status.HTTP_200_OK)
        except Exception as e:
            return Response(
                {"error": f"Item not found: {str(e)}"}, 
                status=status.HTTP_404_NOT_FOUND
            )
    
    @action(detail=False, methods=['get'])
    def fetch_by_category(self, request):
        """Fetch items by category"""
        try:
            category_id = request.query_params.get('category_id')
            if not category_id:
                return Response(
                    {"error": "category_id parameter is required"}, 
                    status=status.HTTP_400_BAD_REQUEST
                )
            
            queryset = self.get_queryset().filter(category_id=category_id)
            serializer = ItemListSerializer(queryset, many=True)
            
            # Log the read action
            self.log_action(
                request=request,
                action='READ',
                model_name='Item',
                record_id=f'category_{category_id}',
                operation='fetch_by_category'
            )
            
            return Response(serializer.data, status=status.HTTP_200_OK)
        except Exception as e:
            return Response(
                {"error": f"Failed to fetch items: {str(e)}"}, 
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )
    
    @action(detail=False, methods=['get'])
    def fetch_by_subcategory(self, request):
        """Fetch items by subcategory"""
        try:
            subcategory_id = request.query_params.get('subcategory_id')
            if not subcategory_id:
                return Response(
                    {"error": "subcategory_id parameter is required"}, 
                    status=status.HTTP_400_BAD_REQUEST
                )
            
            queryset = self.get_queryset().filter(subcategory_id=subcategory_id)
            serializer = ItemListSerializer(queryset, many=True)
            
            # Log the read action
            self.log_action(
                request=request,
                action='READ',
                model_name='Item',
                record_id=f'subcategory_{subcategory_id}',
                operation='fetch_by_subcategory'
            )
            
            return Response(serializer.data, status=status.HTTP_200_OK)
        except Exception as e:
            return Response(
                {"error": f"Failed to fetch items: {str(e)}"}, 
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )
    
    @action(detail=False, methods=['get'])
    def search_items(self, request):
        """Search items by name or description"""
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
            serializer = ItemListSerializer(queryset, many=True)
            
            # Log the read action
            self.log_action(
                request=request,
                action='READ',
                model_name='Item',
                record_id=f'search_{search_term}'
            )
            
            return Response(serializer.data, status=status.HTTP_200_OK)
        except Exception as e:
            return Response(
                {"error": "Search failed"}, 
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )
    
    @action(detail=False, methods=['post'])
    def create_item(self, request):
        """Create a new item"""
        serializer = ItemSerializer(data=request.data)
        
        if serializer.is_valid():
            with transaction.atomic():
                item = serializer.save()
                
                # Log the create action
                self.log_action(
                    request=request,
                    action='CREATE',
                    model_name='Item',
                    record_id=str(item.id),
                    changes=serializer.data
                )
                
                return Response(serializer.data, status=status.HTTP_201_CREATED)
        return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)
    
    @action(detail=True, methods=['put'])
    def update_item(self, request, pk=None):
        """Update an existing item"""
        try:
            item = get_object_or_404(Item, pk=pk)
            
            # Get old data for logging
            old_data = ItemSerializer(item).data
            
            serializer = ItemSerializer(item, data=request.data)
            if serializer.is_valid():
                with transaction.atomic():
                    item = serializer.save()
                    
                    # Get new data and track changes
                    new_data = ItemSerializer(item).data
                    changes = self._get_changes(old_data, new_data)
                    
                    # Log the update action
                    self.log_action(
                        request=request,
                        action='UPDATE',
                        model_name='Item',
                        record_id=str(pk),
                        changes=changes
                    )
                    
                    return Response(serializer.data, status=status.HTTP_200_OK)
            return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)
        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_404_NOT_FOUND)
    
    @action(detail=True, methods=['delete'])
    def delete_item(self, request, pk=None):
        """Delete an item"""
        try:
            item = get_object_or_404(Item, pk=pk)
            
            # Get data for logging before deleting
            item_data = ItemSerializer(item).data
            
            with transaction.atomic():
                item.delete()
                
                # Log the delete action
                self.log_action(
                    request=request,
                    action='DELETE',
                    model_name='Item',
                    record_id=str(pk),
                    changes=item_data
                )
                
                return Response(status=status.HTTP_204_NO_CONTENT)
        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_404_NOT_FOUND)