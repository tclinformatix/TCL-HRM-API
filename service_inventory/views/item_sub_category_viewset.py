from django.db import transaction
from django.shortcuts import get_object_or_404
from rest_framework import viewsets, status
from rest_framework.decorators import action
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from audit.utils import AuditLogMixin
from service_inventory.models import ItemSubCategory
from service_inventory.serializers import ItemSubCategorySerializer, ItemSubCategoryListSerializer
    

class ItemSubCategoryViewSet(AuditLogMixin, viewsets.ViewSet):
    """
    ViewSet for managing item subcategories.
    Provides CRUD operations with audit logging.
    """
    permission_classes = [IsAuthenticated]
    
    def get_queryset(self):
        return ItemSubCategory.objects.all().select_related('category').prefetch_related('materials')
    
    @action(detail=False, methods=['get'])
    def fetch_all(self, request):
        """Fetch all item subcategories"""
        try:
            queryset = self.get_queryset()
            serializer = ItemSubCategorySerializer(queryset, many=True)
            
            # Log the read action
            self.log_action(
                request=request,
                action='READ',
                model_name='ItemSubCategory',
                record_id='all'
            )
            
            return Response(serializer.data, status=status.HTTP_200_OK)
        except Exception as e:
            return Response(
                {"error": f"Failed to fetch subcategories: {str(e)}"}, 
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )
    
    @action(detail=True, methods=['get'])
    def fetch_subcategory(self, request, pk=None):
        """Fetch a single item subcategory"""
        try:
            subcategory = get_object_or_404(ItemSubCategory, pk=pk)
            serializer = ItemSubCategorySerializer(subcategory)
            
            # Log the read action
            self.log_action(
                request=request,
                action='READ',
                model_name='ItemSubCategory',
                record_id=str(pk),
                operation='fetch_subcategory'
            )
            
            return Response(serializer.data, status=status.HTTP_200_OK)
        except Exception as e:
            return Response(
                {"error": f"Subcategory not found: {str(e)}"}, 
                status=status.HTTP_404_NOT_FOUND
            )
    
    @action(detail=False, methods=['get'])
    def fetch_by_category(self, request):
        """Fetch subcategories by category"""
        try:
            category_id = request.query_params.get('category_id')
            if not category_id:
                return Response(
                    {"error": "category_id parameter is required"}, 
                    status=status.HTTP_400_BAD_REQUEST
                )
            
            queryset = self.get_queryset().filter(category_id=category_id)
            serializer = ItemSubCategoryListSerializer(queryset, many=True)
            
            # Log the read action
            self.log_action(
                request=request,
                action='READ',
                model_name='ItemSubCategory',
                record_id=f'category_{category_id}',
                operation='fetch_by_category'
            )
            
            return Response(serializer.data, status=status.HTTP_200_OK)
        except Exception as e:
            return Response(
                {"error": f"Failed to fetch subcategories: {str(e)}"}, 
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )
    
    @action(detail=False, methods=['post'])
    def create_subcategory(self, request):
        """Create a new item subcategory"""
        serializer = ItemSubCategorySerializer(data=request.data)
        
        if serializer.is_valid():
            with transaction.atomic():
                subcategory = serializer.save()
                
                # Log the create action
                self.log_action(
                    request=request,
                    action='CREATE',
                    model_name='ItemSubCategory',
                    record_id=str(subcategory.id),
                    changes=serializer.data
                )
                
                return Response(serializer.data, status=status.HTTP_201_CREATED)
        return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)
    
    @action(detail=True, methods=['put'])
    def update_subcategory(self, request, pk=None):
        """Update an existing item subcategory"""
        try:
            subcategory = get_object_or_404(ItemSubCategory, pk=pk)
            
            # Get old data for logging
            old_data = ItemSubCategorySerializer(subcategory).data
            
            serializer = ItemSubCategorySerializer(subcategory, data=request.data)
            if serializer.is_valid():
                with transaction.atomic():
                    subcategory = serializer.save()
                    
                    # Get new data and track changes
                    new_data = ItemSubCategorySerializer(subcategory).data
                    changes = self._get_changes(old_data, new_data)
                    
                    # Log the update action
                    self.log_action(
                        request=request,
                        action='UPDATE',
                        model_name='ItemSubCategory',
                        record_id=str(pk),
                        changes=changes
                    )
                    
                    return Response(serializer.data, status=status.HTTP_200_OK)
            return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)
        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_404_NOT_FOUND)
    
    @action(detail=True, methods=['delete'])
    def delete_subcategory(self, request, pk=None):
        """Delete an item subcategory"""
        try:
            subcategory = get_object_or_404(ItemSubCategory, pk=pk)
            
            # Check if subcategory has items
            if subcategory.materials.exists():
                return Response(
                    {"error": "Cannot delete subcategory with existing items"}, 
                    status=status.HTTP_400_BAD_REQUEST
                )
            
            # Get data for logging before deleting
            subcategory_data = ItemSubCategorySerializer(subcategory).data
            
            with transaction.atomic():
                subcategory.delete()
                
                # Log the delete action
                self.log_action(
                    request=request,
                    action='DELETE',
                    model_name='ItemSubCategory',
                    record_id=str(pk),
                    changes=subcategory_data
                )
                
                return Response(status=status.HTTP_204_NO_CONTENT)
        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_404_NOT_FOUND)