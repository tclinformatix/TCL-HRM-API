# from rest_framework.decorators import action
# from rest_framework import viewsets
# from rest_framework.response import Response
# from django.forms import ValidationError
# from django.shortcuts import get_object_or_404
# from django.db import transaction
# from django.utils import timezone
# from rest_framework import viewsets, status
# from rest_framework.decorators import action
# from rest_framework.response import Response
# from rest_framework.permissions import IsAuthenticated,AllowAny
# from .audit_utils import AuditLogMixin
# from . serializers import *
# from . models import *
# from business_company.models import Company, CompanyLocation
# import qrcode
# import io
# import base64
# from django.http import HttpResponse
# import logging

# logger = logging.getLogger(__name__)



# class StoreViewset(AuditLogMixin, viewsets.ViewSet):
#     """
#     CRUD operations for Store
#     """
#     permission_classes = [AllowAny]

#     def get_queryset(self):
#         return Store.objects.select_related('company', 'location').filter(is_active=True)
    
#     def get_serializer(self, *args, **kwargs):
#         """Get serializer instance"""
#         return StoreSerializer(*args, **kwargs)

#     @action(detail=False, methods=['get'], url_path='get-store')
#     def fetch_store(self, request, pk=None):
#         """Fetch stores based on company_id and location parameters"""
        
#         # Get query parameters
#         company_id = request.query_params.get('company_id', None)
#         location_id = request.query_params.get('location', None)
        
#         # Start with base queryset (active stores only)
#         queryset = self.get_queryset().filter(is_active=True)
        
#         # Filter by company if provided
#         if company_id:
#             try:
#                 queryset = queryset.filter(company_id=company_id)
#             except ValueError:
#                 return Response(
#                     {'error': 'Invalid company_id format'}, 
#                     status=status.HTTP_400_BAD_REQUEST
#                 )
        
#         # Filter by location if provided
#         if location_id:
#             try:
#                 queryset = queryset.filter(location_id=location_id)
#             except ValueError:
#                 return Response(
#                     {'error': 'Invalid location format'}, 
#                     status=status.HTTP_400_BAD_REQUEST
#                 )
        
#         # If no filters provided, return error
#         if not company_id and not location_id:
#             return Response(
#                 {'error': 'Please provide company_id or location parameter'}, 
#                 status=status.HTTP_400_BAD_REQUEST
#             )
        
#         # Serialize and return data
#         serializer = self.get_serializer(queryset, many=True)
        
#         return Response({
#             'count': queryset.count(),
#             'stores': serializer.data
#         }, status=status.HTTP_200_OK)

#     @action(detail=False, methods=['post'], url_path='create-store')
#     def create_store(self, request):
#         """Create a new store using request body data"""
#         try:
#             # Check if request has data
#             if not request.data:
#                 return Response({
#                     'error': 'No data provided in request body',
#                     'required_fields': ['name', 'company', 'location']
#                 }, status=status.HTTP_400_BAD_REQUEST)

#             # Get all data from request body
#             name = request.data.get('name')
#             company_id = request.data.get('company')
#             location_id = request.data.get('location')
            
#             # Validate required fields
#             required_fields = {
#                 'name': name,
#                 'company': company_id,
#                 'location': location_id
#             }
            
#             missing_fields = [field for field, value in required_fields.items() if not value]
            
#             if missing_fields:
#                 return Response({
#                     'error': 'Missing required fields',
#                     'missing_fields': missing_fields,
#                     'required_fields': ['name', 'company', 'location'],
#                     'provided_data': request.data
#                 }, status=status.HTTP_400_BAD_REQUEST)
            
#             # Create serializer with request data
#             serializer = self.get_serializer(data=request.data)
            
#             if serializer.is_valid():
#                 with transaction.atomic():
#                     # Save the new store
#                     store = serializer.save()
                    
#                 return Response({
#                     'success': True,
#                     'message': 'Store created successfully',
#                     'store': self.get_serializer(store).data
#                 }, status=status.HTTP_201_CREATED)
            
#             return Response({
#                 'success': False,
#                 'error': 'Validation failed',
#                 'errors': serializer.errors,
#                 'provided_data': request.data
#             }, status=status.HTTP_400_BAD_REQUEST)
            
#         except Exception as e:
#             return Response({
#                 'success': False,
#                 'error': f'Failed to create store: {str(e)}'
#             }, status=status.HTTP_500_INTERNAL_SERVER_ERROR)

#     @action(detail=True, methods=['patch', 'put'], url_path='update-store')
#     def update_store(self, request, pk=None):
#         """Update an existing store"""
#         try:
#             # Get the store object
#             try:
#                 store = self.get_queryset().get(pk=pk)
#             except Store.DoesNotExist:
#                 return Response({
#                     'success': False,
#                     'error': 'Store not found'
#                 }, status=status.HTTP_404_NOT_FOUND)
            
#             # Check if store is active (optional check)
#             if not store.is_active:
#                 return Response({
#                     'success': False,
#                     'error': 'Cannot update inactive store',
#                     'message': 'Activate the store first before updating'
#                 }, status=status.HTTP_400_BAD_REQUEST)
            
#             # Determine if it's a partial update (PATCH) or full update (PUT)
#             partial = request.method == 'PATCH'
            
#             # Create serializer with existing store and new data
#             serializer = self.get_serializer(store, data=request.data, partial=partial)
            
#             if serializer.is_valid():
#                 with transaction.atomic():
#                     # Save the updated store
#                     updated_store = serializer.save()
                    
#                 return Response({
#                     'success': True,
#                     'message': 'Store updated successfully',
#                     'store': self.get_serializer(updated_store).data,
#                     'update_type': 'partial' if partial else 'full'
#                 }, status=status.HTTP_200_OK)
            
#             return Response({
#                 'success': False,
#                 'error': 'Validation failed',
#                 'errors': serializer.errors
#             }, status=status.HTTP_400_BAD_REQUEST)
            
#         except Exception as e:
#             return Response({
#                 'success': False,
#                 'error': f'Failed to update store: {str(e)}'
#             }, status=status.HTTP_500_INTERNAL_SERVER_ERROR)

#     @action(detail=False, methods=['get'], url_path='get-all-stores')
#     def fetch_all_stores(self, request):
#         """Fetch ALL stores (including inactive) - Admin only"""
#         try:
#             # Use all_queryset to get inactive stores too
#             queryset = self.get_queryset()
            
#             # Optional filtering
#             include_inactive = request.query_params.get('include_inactive', 'true').lower() == 'true'
#             if not include_inactive:
#                 queryset = queryset.filter(is_active=True)
            
#             company_id = request.query_params.get('company_id')
#             location_id = request.query_params.get('location_id')
            
#             if company_id:
#                 queryset = queryset.filter(company_id=company_id)
#             if location_id:
#                 queryset = queryset.filter(location_id=location_id)
            
#             serializer = self.get_serializer(queryset, many=True)
#             return Response({
#                 'count': queryset.count(),
#                 'active_count': queryset.filter(is_active=True).count(),
#                 'inactive_count': queryset.filter(is_active=False).count(),
#                 'stores': serializer.data
#             }, status=status.HTTP_200_OK)
            
#         except Exception as e:
#             return Response(
#                 {'error': f'Failed to fetch all stores: {str(e)}'}, 
#                 status=status.HTTP_500_INTERNAL_SERVER_ERROR
#             )

#     @action(detail=True, methods=['delete'], url_path='delete-store')
#     def delete_store(self, request, pk=None):
#         """Delete a store (soft delete)"""
#         try:
#             # Get the store object from ALL stores (not just active)
#             try:
#                 store = self.get_queryset().get(pk=pk)
#             except Store.DoesNotExist:
#                 return Response({
#                     'success': False,
#                     'error': 'Store not found'
#                 }, status=status.HTTP_404_NOT_FOUND)
            
#             # Check if store is already inactive
#             if not store.is_active:
#                 return Response({
#                     'success': False,
#                     'message': 'Store is already deleted'
#                 }, status=status.HTTP_200_OK)
            
#             # Check for associated items/categories
#             item_count = getattr(store, 'item', Store.objects.none()).filter(is_active=True).count()
#             category_count = getattr(store, 'categories', Store.objects.none()).count()
            
#             # Prevent deletion if store has associated data
#             if (item_count > 0 or category_count > 0):
#                 return Response({
#                     'success': False,
#                     'error': 'Cannot delete store with associated data',
#                     'details': {
#                         'active_items': item_count,
#                         'categories': category_count
#                     },
#                     'message': 'Please remove all associated items and categories before deleting the store'
#                 }, status=status.HTTP_400_BAD_REQUEST)
            
#             with transaction.atomic():
#                 # Soft delete the store
#                 store.is_active = False
#                 store.save()
             
#             return Response({
#                 'success': True,
#                 'message': 'Store deleted successfully',
#                 'details': {
#                     'store_name': store.name,
#                     'note': 'Store is now hidden from regular listings'
#                 }
#             }, status=status.HTTP_200_OK)
            
#         except Exception as e:
#             return Response({
#                 'success': False,
#                 'error': f'Failed to delete store: {str(e)}'
#             }, status=status.HTTP_500_INTERNAL_SERVER_ERROR)



# class CategoryViewset(AuditLogMixin, viewsets.ViewSet):
#     """
#     CRUD operation for category
#     """
#     permission_classes = [AllowAny]

#     def get_queryset(self):
#         return Category.objects.all()
    
#     def get_serializer(self, *args, **kwargs):
#         """Get serializer instance"""
#         return CategorySerializer(*args, **kwargs)

#     @action(detail=False, methods=['get'], url_path='get-all-category')
#     def fetch_all(self, request, pk=None):
#         """Fetch all categories"""
#         queryset = self.get_queryset()
        
#         # Optional search by name
#         search = request.query_params.get('search', None)
#         if search:
#             queryset = queryset.filter(name__icontains=search)
        
#         serializer = CategorySerializer(queryset, many=True)
#         self.log_action(
#             request=request,
#             action='READ',
#             model_name='Category',
#             record_id='all'
#         )
        
#         return Response({
#             'count': queryset.count(),
#             'categories': serializer.data
#         })
    
#     @action(detail=True, methods=['get'], url_path='get-category')
#     def fetch_category(self, request, pk=None):
#         """Fetch a single category"""
#         try:
#             category = get_object_or_404(Category, pk=pk)
#             serializer = CategorySerializer(category)
            
#             # Log the read action
#             self.log_action(
#                 request=request,
#                 action='READ',
#                 model_name='Category',
#                 record_id=pk
#             )
            
#             return Response(serializer.data)
#         except Exception as e:
#             return Response({"error": str(e)}, status=status.HTTP_404_NOT_FOUND)

#     @action(detail=False, methods=['post'], url_path='create-category')
#     def create_category(self, request, pk=None):
#         """Create a category"""
        
#         # Validate required fields
#         name = request.data.get('name')
#         if not name or not name.strip():
#             return Response({
#                 "error": "Category name is required",
#                 "required_fields": ["name"]
#             }, status=status.HTTP_400_BAD_REQUEST)
        
#         serializer = CategorySerializer(data=request.data)
#         if serializer.is_valid():
#             with transaction.atomic():
#                 category = serializer.save()

#                 self.log_action(
#                     request=request,
#                     action='CREATE',
#                     model_name='Category',
#                     record_id=str(category.id),
#                     changes=serializer.data
#                 )
                
#                 return Response({
#                     'success': True,
#                     'message': 'Category created successfully',
#                     'category': serializer.data
#                 }, status=status.HTTP_201_CREATED)
        
#         return Response({
#             'success': False,
#             'error': 'Validation failed',
#             'errors': serializer.errors
#         }, status=status.HTTP_400_BAD_REQUEST)
    
#     @action(detail=True, methods=['patch'], url_path='update-category')
#     def update_category(self, request, pk=None):
#         """Update an existing category"""
#         try:
#             category = get_object_or_404(Category, pk=pk)
            
#             # Get old data for change tracking
#             old_data = CategorySerializer(category).data
            
#             serializer = CategorySerializer(category, data=request.data, partial=True)
#             if serializer.is_valid():
#                 with transaction.atomic():
#                     updated_category = serializer.save()
                    
#                     # Get new data and compare for changes
#                     new_data = CategorySerializer(updated_category).data
#                     changes = self._get_changes(old_data, new_data)
                    
#                     # Log the update action
#                     self.log_action(
#                         request=request,
#                         action='UPDATE',
#                         model_name='Category',
#                         record_id=pk,
#                         changes=changes
#                     )
                    
#                     return Response({
#                         'success': True,
#                         'message': 'Category updated successfully',
#                         'category': new_data
#                     })
            
#             return Response({
#                 'success': False,
#                 'error': 'Validation failed',
#                 'errors': serializer.errors
#             }, status=status.HTTP_400_BAD_REQUEST)
            
#         except Exception as e:
#             return Response({"error": str(e)}, status=status.HTTP_404_NOT_FOUND)
        
#     @action(detail=True, methods=['delete'], url_path='delete-category')
#     def delete_category(self, request, pk=None):
#         """Delete a category"""
#         try:
#             category = get_object_or_404(Category, pk=pk)
            
#             # Check if category has associated items
#             item_count = category.items.filter(is_active=True).count() if hasattr(category, 'items') else 0
            
#             if item_count > 0:
#                 return Response({
#                     'success': False,
#                     'error': 'Cannot delete category with associated items',
#                     'details': {
#                         'active_items': item_count
#                     },
#                     'message': 'Please remove all items from this category before deleting'
#                 }, status=status.HTTP_400_BAD_REQUEST)
            
#             # Get data for logging before deleting
#             category_data = CategorySerializer(category).data
#             category_name = category.name
            
#             with transaction.atomic():
#                 category.delete()
                
#                 # Log the delete action
#                 self.log_action(
#                     request=request,
#                     action='DELETE',
#                     model_name='Category',
#                     record_id=pk,
#                     changes=category_data
#                 )
                
#                 return Response({
#                     'success': True,
#                     'message': 'Category deleted successfully',
#                     'details': {
#                         'category_name': category_name
#                     }
#                 }, status=status.HTTP_200_OK)
                
#         except Exception as e:
#             return Response({"error": str(e)}, status=status.HTTP_404_NOT_FOUND)
        

# class ItemViewset(AuditLogMixin, viewsets.ViewSet):
#     """
#     CRUD operation for Item model
#     """
#     permission_classes = [AllowAny]

#     def get_queryset(self):
#         return Item.objects.select_related('store', 'category').filter(is_active=True)
    
#     def get_all_queryset(self):
#         """Get all items including inactive ones"""
#         return Item.objects.select_related('store', 'category').all()
    
#     def get_serializer(self, *args, **kwargs):
#         """Get serializer instance"""
#         return ItemSerializer(*args, **kwargs)
    
#     @action(detail=False, methods=['get'], url_path='get-all-items')
#     def fetch_all_items(self, request, pk=None):
#         """Fetch all items of a store and category"""
#         store_id = request.query_params.get('store_id', None)
#         category_id = request.query_params.get('category_id', None)
        
#         # Validate required parameters
#         if not store_id:
#             return Response({
#                 "error": "Store id is required"
#             }, status=status.HTTP_400_BAD_REQUEST)
        
#         if not category_id:
#             return Response({
#                 "error": "Category id is required"
#             }, status=status.HTTP_400_BAD_REQUEST)
        
#         try:
#             # Verify store exists and is active
#             store = get_object_or_404(Store, pk=store_id, is_active=True)
            
#             # Verify category exists
#             category = get_object_or_404(Category, pk=category_id)
            
#             # Get items for this store and category
#             queryset = self.get_queryset().filter(
#                 store_id=store_id,
#                 category_id=category_id
#             )
            
#             # Optional search filter
#             search = request.query_params.get('search', None)
#             if search:
#                 queryset = queryset.filter(name__icontains=search)
            
#             # Optional brand filter
#             brand = request.query_params.get('brand', None)
#             if brand:
#                 queryset = queryset.filter(brand__icontains=brand)
            
#             serializer = ItemSerializer(queryset, many=True)
            
#             # Log the read action
#             self.log_action(
#                 request=request,
#                 action='READ',
#                 model_name='Item',
#                 record_id=f'store_{store_id}_category_{category_id}'
#             )
            
#             return Response({
#                 'store': {
#                     'id': store.id,
#                     'name': store.name,
#                     'location': store.location.name
#                 },
#                 'category': {
#                     'id': category.id,
#                     'name': category.name
#                 },
#                 'count': queryset.count(),
#                 'items': serializer.data
#             })
            
#         except Exception as e:
#             return Response({"error": str(e)}, status=status.HTTP_404_NOT_FOUND)
        
    
#     @action(detail=False, methods=['post'], url_path='create-item')
#     def create_item(self, request, pk=None):
#         """Create an item under a store and category"""
#         try:
#             print(f"DEBUG: Received request data: {request.data}")  # Debug log
            
#             # Get store and category from request data
#             store_id = request.data.get('store_id') or request.data.get('store') or request.query_params.get('store_id')
#             category_id = request.data.get('category_id') or request.data.get('category') or request.query_params.get('category_id')
            
#             print(f"DEBUG: Extracted store_id: {store_id}, category_id: {category_id}")  # Debug log
            
#             # Validate required fields
#             if not store_id:
#                 return Response({
#                     "success": False,
#                     "error": "Store id is required",
#                     "field_errors": {"store": ["Store is required"]}
#                 }, status=status.HTTP_400_BAD_REQUEST)
            
#             if not category_id:
#                 return Response({
#                     "success": False,
#                     "error": "Category id is required",
#                     "field_errors": {"category": ["Category is required"]}
#                 }, status=status.HTTP_400_BAD_REQUEST)
            
#             # Verify store exists and is active
#             try:
#                 store = Store.objects.get(pk=store_id, is_active=True)
#                 print(f"DEBUG: Found store: {store.name}")  # Debug log
#             except Store.DoesNotExist:
#                 return Response({
#                     "success": False,
#                     "error": "Store not found or inactive",
#                     "field_errors": {"store": ["Invalid store selected"]}
#                 }, status=status.HTTP_400_BAD_REQUEST)
            
#             # Verify category exists
#             try:
#                 category = Category.objects.get(pk=category_id)
#                 print(f"DEBUG: Found category: {category.name}")  # Debug log
#             except Category.DoesNotExist:
#                 return Response({
#                     "success": False,
#                     "error": "Category not found",
#                     "field_errors": {"category": ["Invalid category selected"]}
#                 }, status=status.HTTP_400_BAD_REQUEST)
            
#             # Prepare data for serializer
#             item_data = request.data.copy()
            
#             # Ensure we're using the correct field names for the serializer
#             item_data['store'] = int(store_id)
#             item_data['category'] = int(category_id)
            
#             # Clean up and validate numeric fields
#             try:
#                 if 'total_quantity' in item_data:
#                     item_data['total_quantity'] = int(item_data['total_quantity']) if item_data['total_quantity'] != '' else 0
#                 if 'quantity_available' in item_data:
#                     item_data['quantity_available'] = int(item_data['quantity_available']) if item_data['quantity_available'] != '' else 0
#             except (ValueError, TypeError) as e:
#                 return Response({
#                     "success": False,
#                     "error": "Invalid quantity values",
#                     "field_errors": {"quantity": ["Quantities must be valid numbers"]}
#                 }, status=status.HTTP_400_BAD_REQUEST)
            
#             print(f"DEBUG: Prepared item_data: {item_data}")  # Debug log
            
#             # Create the item
#             serializer = ItemSerializer(data=item_data)
#             if serializer.is_valid():
#                 try:
#                     with transaction.atomic():
#                         item = serializer.save()
                        
#                         print(f"DEBUG: Item created successfully: {item.id}")  # Debug log
                        
#                         # Log the create action
#                         self.log_action(
#                             request=request,
#                             action='CREATE',
#                             model_name='Item',
#                             record_id=str(item.id),
#                             changes=serializer.data
#                         )
                        
#                         return Response({
#                             'success': True,
#                             'message': 'Item created successfully',
#                             'item': serializer.data
#                         }, status=status.HTTP_201_CREATED)
#                 except Exception as save_error:
#                     print(f"DEBUG: Error saving item: {str(save_error)}")  # Debug log
#                     return Response({
#                         "success": False,
#                         "error": f"Failed to save item: {str(save_error)}"
#                     }, status=status.HTTP_500_INTERNAL_SERVER_ERROR)
#             else:
#                 print(f"DEBUG: Serializer validation errors: {serializer.errors}")  # Debug log
                
#                 # Format errors for frontend
#                 formatted_errors = {}
#                 for field, errors in serializer.errors.items():
#                     if field == 'non_field_errors':
#                         formatted_errors['general'] = errors
#                     else:
#                         formatted_errors[field] = errors
                
#                 return Response({
#                     'success': False,
#                     'error': 'Validation failed',
#                     'errors': formatted_errors,
#                     'details': serializer.errors
#                 }, status=status.HTTP_400_BAD_REQUEST)
                
#         except Exception as e:
#             print(f"DEBUG: Unexpected error in create_item: {str(e)}")  # Debug log
#             import traceback
#             traceback.print_exc()
#             return Response({
#                 "success": False,
#                 "error": f"Unexpected error: {str(e)}"
#             }, status=status.HTTP_500_INTERNAL_SERVER_ERROR)

#     @action(detail=True, methods=['patch'], url_path='update-item')
#     def update_item(self, request, pk=None):
#         """Update an existing item"""
#         try:
#             store_id = request.query_params.get('store_id', None)
            
#             if not store_id:
#                 return Response({
#                     "error": "Store id is required"
#                 }, status=status.HTTP_400_BAD_REQUEST)
            
#             # Verify store exists and is active
#             store = get_object_or_404(Store, pk=store_id, is_active=True)
            
#             # Get item for this store
#             item = get_object_or_404(Item, pk=pk, store_id=store_id)
            
#             # Get old data for change tracking
#             old_data = ItemSerializer(item).data
            
#             serializer = ItemSerializer(item, data=request.data, partial=True)
#             if serializer.is_valid():
#                 with transaction.atomic():
#                     updated_item = serializer.save()
                    
#                     # Get new data and compare for changes
#                     new_data = ItemSerializer(updated_item).data
#                     changes = self._get_changes(old_data, new_data)
                    
#                     # Log the update action
#                     self.log_action(
#                         request=request,
#                         action='UPDATE',
#                         model_name='Item',
#                         record_id=pk,
#                         changes=changes
#                     )
                    
#                     return Response({
#                         'success': True,
#                         'message': 'Item updated successfully',
#                         'item': new_data
#                     })
            
#             return Response({
#                 'success': False,
#                 'error': 'Validation failed',
#                 'errors': serializer.errors
#             }, status=status.HTTP_400_BAD_REQUEST)
            
#         except Exception as e:
#             return Response({"error": str(e)}, status=status.HTTP_404_NOT_FOUND)
        
#     @action(detail=True, methods=['delete'], url_path='delete-item')
#     def delete_item(self, request, pk=None):
#         """Delete an item (soft delete)"""
#         try:
#             store_id = request.query_params.get('store_id', None)
            
#             if not store_id:
#                 return Response({
#                     "error": "Store id is required"
#                 }, status=status.HTTP_400_BAD_REQUEST)
            
#             # Verify store exists and is active
#             store = get_object_or_404(Store, pk=store_id, is_active=True)
            
#             # Get item for this store
#             item = get_object_or_404(Item, pk=pk, store_id=store_id)
            
#             # Check if item is already inactive
#             if not item.is_active:
#                 return Response({
#                     'success': False,
#                     'message': 'Item is already deleted'
#                 }, status=status.HTTP_200_OK)
            
#             # Check if item has pending assignments/requests
#             pending_requests = item.item_requests.filter(status='pending').count() if hasattr(item, 'item_requests') else 0
#             active_assignments = item.assignments.filter(status='assigned').count() if hasattr(item, 'assignments') else 0
            
#             if pending_requests > 0 or active_assignments > 0:
#                 return Response({
#                     'success': False,
#                     'error': 'Cannot delete item with pending requests or active assignments',
#                     'details': {
#                         'pending_requests': pending_requests,
#                         'active_assignments': active_assignments
#                     },
#                     'message': 'Please handle all pending requests and assignments before deleting'
#                 }, status=status.HTTP_400_BAD_REQUEST)
            
#             # Get data for logging before deleting
#             item_data = ItemSerializer(item).data
#             item_name = item.name
            
#             with transaction.atomic():
#                 # Soft delete the item
#                 item.is_active = False
#                 item.save()
                
#                 # Log the delete action
#                 self.log_action(
#                     request=request,
#                     action='DELETE',
#                     model_name='Item',
#                     record_id=pk,
#                     changes=item_data
#                 )
                
#                 return Response({
#                     'success': True,
#                     'message': 'Item deleted successfully',
#                     'details': {
#                         'item_name': item_name
#                     }
#                 }, status=status.HTTP_200_OK)
                
#         except Exception as e:
#             return Response({"error": str(e)}, status=status.HTTP_404_NOT_FOUND)

    
#     @action(detail=False, methods=['get'], url_path='get-by-store')
#     def fetch_by_store(self, request):
#         """Fetch all items for a specific store"""
#         store_id = request.query_params.get('store_id', None)
        
#         if not store_id:
#             return Response({
#                 "error": "Store id is required"
#             }, status=status.HTTP_400_BAD_REQUEST)
        
#         try:
#             # Verify store exists and is active
#             store = get_object_or_404(Store, pk=store_id, is_active=True)
            
#             # Get all items for this store
#             queryset = self.get_queryset().filter(store_id=store_id)
            
#             # Optional category filter
#             category_id = request.query_params.get('category_id')
#             if category_id:
#                 queryset = queryset.filter(category_id=category_id)
            
#             # Optional search
#             search = request.query_params.get('search')
#             if search:
#                 queryset = queryset.filter(name__icontains=search)
            
#             serializer = ItemSerializer(queryset, many=True)
            
#             return Response({
#                 'store': {
#                     'id': store.id,
#                     'name': store.name,
#                     'location': store.location.name,
#                     'company': store.company.name
#                 },
#                 'count': queryset.count(),
#                 'items': serializer.data
#             })
            
#         except Exception as e:
#             return Response({"error": str(e)}, status=status.HTTP_404_NOT_FOUND)
        
#     @action(detail=True, methods=['get'], url_path='generate-qr')
#     def generate_qr_code(self, request, pk=None):
#         """Generate QR code for an item"""
#         try:
#             store_id = request.query_params.get('store_id', None)
            
#             if not store_id:
#                 return Response({
#                     "error": "Store id is required"
#                 }, status=status.HTTP_400_BAD_REQUEST)
            
#             # Verify store exists and is active
#             store = get_object_or_404(Store, pk=store_id, is_active=True)
            
#             # Get item for this store
#             item = get_object_or_404(Item, pk=pk, store_id=store_id, is_active=True)
            
#             # Create QR code data (item ID for scanning)
#             qr_data = f"ITEM:{item.id}"
            
#             # Generate QR code
#             qr = qrcode.QRCode(
#                 version=1,
#                 error_correction=qrcode.constants.ERROR_CORRECT_L,
#                 box_size=10,
#                 border=4,
#             )
#             qr.add_data(qr_data)
#             qr.make(fit=True)
            
#             # Create QR code image
#             qr_image = qr.make_image(fill_color="black", back_color="white")
            
#             # Convert to base64 for API response
#             buffer = io.BytesIO()
#             qr_image.save(buffer, format='PNG')
#             qr_code_base64 = base64.b64encode(buffer.getvalue()).decode()
            
#             # Log the action
#             self.log_action(
#                 request=request,
#                 action='QR_GENERATE',
#                 model_name='Item',
#                 record_id=pk
#             )
            
#             return Response({
#                 'success': True,
#                 'item': {
#                     'id': item.id,
#                     'name': item.name,
#                     'serial_number': item.serial_number,
#                     'store': store.name
#                 },
#                 'qr_code': qr_code_base64,
#                 'qr_data': qr_data,
#                 'message': 'QR code generated successfully'
#             })
            
#         except Exception as e:
#             return Response({
#                 'error': f'Failed to generate QR code: {str(e)}'
#             }, status=status.HTTP_500_INTERNAL_SERVER_ERROR)

#     @action(detail=False, methods=['get'], url_path='scan-qr')
#     def scan_qr_code(self, request):
#         """Get item information from QR scan"""
#         try:
#             # Get item ID from QR scan
#             qr_data = request.query_params.get('qr_data', None)
#             item_id = request.query_params.get('item_id', None)
            
#             if qr_data:
#                 # Extract item ID from QR data (format: "ITEM:123")
#                 if qr_data.startswith('ITEM:'):
#                     item_id = qr_data.replace('ITEM:', '')
#                 else:
#                     return Response({
#                         'error': 'Invalid QR code format'
#                     }, status=status.HTTP_400_BAD_REQUEST)
            
#             if not item_id:
#                 return Response({
#                     'error': 'Item ID or QR data is required'
#                 }, status=status.HTTP_400_BAD_REQUEST)
            
#             # Get item
#             item = get_object_or_404(Item, pk=item_id, is_active=True)
            
#             # Get current assignment (if any)
#             current_assignment = item.assignments.filter(status='assigned').first()
#             assigned_to = None
            
#             if current_assignment:
#                 assigned_to = {
#                     'employee_id': current_assignment.employee.employee_id,
#                     'employee_name': current_assignment.employee.employee_full_name(),
#                     'quantity_assigned': current_assignment.quantity_assigned,
#                     'assigned_date': current_assignment.assigned_date,
#                     'department': current_assignment.employee.employee_department.name if current_assignment.employee.employee_department else None
#                 }
            
#             # Prepare response data (non-sensitive information only)
#             item_info = {
#                 'item_details': {
#                     'id': item.id,
#                     'name': item.name,
#                     'description': item.description,
#                     'brand': item.brand,
#                     'model': item.model,
#                     'serial_number': item.serial_number,
#                     'category': item.category.name,
#                     'quantity_available': item.quantity_available,
#                     'total_quantity': item.total_quantity
#                 },
#                 'store_details': {
#                     'store_name': item.store.name,
#                     'location': item.store.location.name,
#                     'company': item.store.company.name
#                 },
#                 'assignment_details': assigned_to,
#                 'status': {
#                     'is_available': item.quantity_available > 0,
#                     'is_assigned': current_assignment is not None,
#                     'last_updated': item.created_at
#                 }
#             }
            
#             # Log the scan action
#             self.log_action(
#                 request=request,
#                 action='QR_SCAN',
#                 model_name='Item',
#                 record_id=item_id
#             )
            
#             return Response({
#                 'success': True,
#                 'scanned_item': item_info,
#                 'message': 'Item information retrieved successfully'
#             })
            
#         except Exception as e:
#             return Response({
#                 'error': f'Failed to scan QR code: {str(e)}'
#             }, status=status.HTTP_500_INTERNAL_SERVER_ERROR)

#     @action(detail=True, methods=['get'], url_path='download-qr')
#     def download_qr_code(self, request, pk=None):
#         """Download QR code for an item as PNG file"""
#         try:
#             store_id = request.query_params.get('store_id', None)
            
#             if not store_id:
#                 return Response({
#                     "error": "Store id is required"
#                 }, status=status.HTTP_400_BAD_REQUEST)
            
#             # Verify store exists and is active
#             store = get_object_or_404(Store, pk=store_id, is_active=True)
            
#             # Get item for this store
#             item = get_object_or_404(Item, pk=pk, store_id=store_id, is_active=True)
            
#             # Create QR code data (item ID for scanning)
#             qr_data = f"ITEM:{item.id}"
            
#             # Generate QR code
#             qr = qrcode.QRCode(
#                 version=1,
#                 error_correction=qrcode.constants.ERROR_CORRECT_L,
#                 box_size=10,
#                 border=4,
#             )
#             qr.add_data(qr_data)
#             qr.make(fit=True)
            
#             # Create QR code image
#             qr_image = qr.make_image(fill_color="black", back_color="white")
            
#             # Save image to buffer
#             buffer = io.BytesIO()
#             qr_image.save(buffer, format='PNG')
#             buffer.seek(0)
            
#             # Log the action
#             self.log_action(
#                 request=request,
#                 action='QR_DOWNLOAD',
#                 model_name='Item',
#                 record_id=pk
#             )
            
#             # Create filename
#             filename = f"item_{item.id}_{item.name.replace(' ', '_')}_qr.png"
            
#             # Return file response
#             response = HttpResponse(buffer.getvalue(), content_type='image/png')
#             response['Content-Disposition'] = f'attachment; filename="{filename}"'
            
#             return response
            
#         except Exception as e:
#             return Response({
#                 'error': f'Failed to download QR code: {str(e)}'
#             }, status=status.HTTP_500_INTERNAL_SERVER_ERROR)
            
#     @action(detail=False, methods=['get'], url_path='item-info')
#     def get_item_info(self, request):
#         """Get item information by item ID (alternative to QR scan)"""
#         try:
#             item_id = request.query_params.get('item_id', None)
            
#             if not item_id:
#                 return Response({
#                     'error': 'Item ID is required'
#                 }, status=status.HTTP_400_BAD_REQUEST)
            
#             # Get item
#             item = get_object_or_404(Item, pk=item_id, is_active=True)
            
#             # Get current assignments
#             current_assignments = item.assignments.filter(status='assigned')
#             assigned_employees = []
            
#             for assignment in current_assignments:
#                 assigned_employees.append({
#                     'employee_id': assignment.employee.employee_id,
#                     'employee_name': assignment.employee.employee_full_name(),
#                     'quantity_assigned': assignment.quantity_assigned,
#                     'assigned_date': assignment.assigned_date,
#                     'department': assignment.employee.employee_department.name if assignment.employee.employee_department else None
#                 })
            
#             # Prepare detailed response
#             item_info = {
#                 'item_details': {
#                     'id': item.id,
#                     'name': item.name,
#                     'description': item.description,
#                     'brand': item.brand,
#                     'model': item.model,
#                     'serial_number': item.serial_number,
#                     'category': {
#                         'id': item.category.id,
#                         'name': item.category.name,
#                         'description': item.category.description
#                     },
#                     'quantity_available': item.quantity_available,
#                     'total_quantity': item.total_quantity,
#                     'created_at': item.created_at
#                 },
#                 'store_details': {
#                     'id': item.store.id,
#                     'store_name': item.store.name,
#                     'location': {
#                         'id': item.store.location.id,
#                         'name': item.store.location.name
#                     },
#                     'company': {
#                         'id': item.store.company.id,
#                         'name': item.store.company.name
#                     }
#                 },
#                 'assignment_details': {
#                     'total_assigned': sum(assignment.quantity_assigned for assignment in current_assignments),
#                     'assigned_employees': assigned_employees,
#                     'is_fully_assigned': item.quantity_available == 0
#                 },
#                 'status': {
#                     'is_available': item.quantity_available > 0,
#                     'has_assignments': len(assigned_employees) > 0,
#                     'assignment_count': len(assigned_employees)
#                 }
#             }
            
#             return Response({
#                 'success': True,
#                 'item_info': item_info,
#                 'message': 'Item information retrieved successfully'
#             })
            
#         except Exception as e:
#             return Response({
#                 'error': f'Failed to get item information: {str(e)}'
#             }, status=status.HTTP_500_INTERNAL_SERVER_ERROR)
# class ItemRequestViewSet(AuditLogMixin, viewsets.ViewSet):
#     """
#     CRUD operations for item requests
#     """
#     permission_classes = [AllowAny]

#     def get_queryset(self):
#         return ItemRequest.objects.select_related('employee', 'location', 'item', 'item__store').all()

#     def get_serializer(self, *args, **kwargs):
#         """Get serializer instance"""
#         return ItemRequestSerializer(*args, **kwargs)

#     @action(detail=False, methods=['get'], url_path='get-all-requests')
#     def fetch_all(self, request, pk=None):
#         """Fetch all item requests"""
#         queryset = self.get_queryset()
        
#         employee_id = request.query_params.get('employee_id', None)
#         if employee_id:
#             queryset = queryset.filter(employee_id=employee_id)
        
#         location_id = request.query_params.get('location_id', None)
#         if location_id:
#             queryset = queryset.filter(location_id=location_id)
        
#         status_filter = request.query_params.get('status', None)
#         if status_filter:
#             queryset = queryset.filter(status=status_filter)
        
#         serializer = self.get_serializer(queryset, many=True)
        
#         self.log_action(
#             request=request,
#             action='READ',
#             model_name='ItemRequest',
#             record_id='all'
#         )
        
#         return Response({
#             'count': queryset.count(),
#             'requests': serializer.data
#         })

#     @action(detail=True, methods=['get'], url_path='get-request')
#     def fetch_request(self, request, pk=None):
#         """Fetch a single item request"""
#         try:
#             item_request = get_object_or_404(ItemRequest, pk=pk)
#             serializer = self.get_serializer(item_request)
            
#             self.log_action(
#                 request=request,
#                 action='READ',
#                 model_name='ItemRequest',
#                 record_id=pk
#             )
            
#             return Response(serializer.data)
#         except Exception as e:
#             return Response({"error": str(e)}, status=status.HTTP_404_NOT_FOUND)

#     @action(detail=False, methods=['post'], url_path='create-request')
#     def create_request(self, request, pk=None):
#         """Create a new item request"""
#         try:
#             # Validate required fields
#             employee_id = request.data.get('employee')
#             item_id = request.data.get('item')
#             location_id=request.data.get('location')
            
#             if not employee_id:
#                 return Response({
#                     "error": "Employee is required"
#                 }, status=status.HTTP_400_BAD_REQUEST)
            
#             if not item_id:
#                 return Response({
#                     "error": "Item is required"
#                 }, status=status.HTTP_400_BAD_REQUEST)

#             if not location_id:
#                 return Response({
#                     "error":"Location is required"
#                 })
            
#             # Validate employee exists
#             employee = get_object_or_404(EmployeeBasicInformation, pk=employee_id)
            
#             # Validate item exists and is active
#             item = get_object_or_404(Item, pk=item_id, is_active=True)
            
#             # Validate location if provided
#             location_id = request.data.get('location')
#             if location_id:
#                 location = get_object_or_404(CompanyLocation, pk=location_id)
            
#             serializer = self.get_serializer(data=request.data)
#             if serializer.is_valid():
#                 with transaction.atomic():
#                     item_request = serializer.save()
                    
#                     self.log_action(
#                         request=request,
#                         action='CREATE',
#                         model_name='ItemRequest',
#                         record_id=str(item_request.id),
#                         changes=serializer.data
#                     )
                    
#                     return Response({
#                         'success': True,
#                         'message': 'Item request created successfully',
#                         'request': serializer.data
#                     }, status=status.HTTP_201_CREATED)
#             else:
#                 return Response({
#                     'success': False,
#                     'error': 'Validation failed',
#                     'errors': serializer.errors
#                 }, status=status.HTTP_400_BAD_REQUEST)
                
#         except Exception as e:
#             return Response({"error": str(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)

#     @action(detail=True, methods=['patch'], url_path='approve-and-assign')
#     def approve_and_assign(self, request, pk=None):
#         """Approve request and create item assignment"""
#         try:
#             item_request = get_object_or_404(ItemRequest, pk=pk)
            
#             if item_request.status != 'pending':
#                 return Response({"error": "Only pending requests can be approved"}, 
#                             status=status.HTTP_400_BAD_REQUEST)
            
#             approved_quantity = int(request.data.get('approved_quantity', item_request.quantity))
#             item = item_request.item
            
#             if item.quantity_available < approved_quantity:
#                 return Response({
#                     "error": f"Insufficient quantity. Available: {item.quantity_available}, Requested: {approved_quantity}"
#                 }, status=status.HTTP_400_BAD_REQUEST)
            
#             # Simple transaction - update everything at once
#             with transaction.atomic():
#                 # Update request
#                 item_request.status = 'approved'
#                 item_request.quantity = approved_quantity
#                 item_request.save(update_fields=['status', 'quantity'])
                
#                 # Update item quantity
#                 item.quantity_available -= approved_quantity
#                 item.save(update_fields=['quantity_available'])
                
#                 # Create assignment
#                 assignment = ItemAssignment.objects.create(
#                     employee=item_request.employee,
#                     item=item,
#                     item_request=item_request,
#                     quantity_assigned=approved_quantity,
#                     status='assigned'
#                 )
                
#                 # Log the approval action
#                 self.log_action(
#                     request=request,
#                     action='APPROVE',
#                     model_name='ItemRequest',
#                     record_id=pk,
#                     changes={
#                         'approved_quantity': approved_quantity
#                     }
#                 )
            
#             # Return response
#             return Response({
#                 'success': True,
#                 'message': f'{approved_quantity} items assigned to {item_request.employee.employee_full_name()}',
#                 'request': self.get_serializer(item_request).data,
#                 'assignment': {
#                     'assignment_id': assignment.id,
#                     'employee_id': assignment.employee.employee_id,
#                     'employee_name': assignment.employee.employee_full_name(),
#                     'quantity_assigned': assignment.quantity_assigned,
#                     'status': assignment.status
#                 }
#             })
            
#         except Exception as e:
#             return Response({"error": str(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)

#     @action(detail=True, methods=['patch'], url_path='reverse-approval')
#     def reverse_approval(self, request, pk=None):
#         """Reverse an approved item request and add back to available quantity"""
#         try:
#             item_request = get_object_or_404(ItemRequest, pk=pk)
            
#             if item_request.status != 'approved':
#                 return Response({
#                     "error": f"Only approved requests can be reversed. Current status: '{item_request.status}'"
#                 }, status=status.HTTP_400_BAD_REQUEST)
            
#             approved_quantity = int(item_request.quantity)
#             item = item_request.item
            
#             # Check for assignments
#             assignments = ItemAssignment.objects.filter(item_request=item_request)
            
#             # Simple transaction - update everything at once
#             with transaction.atomic():
#                 # Delete assignments if they exist
#                 assignment_count = assignments.count()
#                 assignments.delete()
                
#                 # Update request status back to pending
#                 item_request.status = 'pending'
#                 item_request.save(update_fields=['status'])
                
#                 # Add back quantity to available stock
#                 item.quantity_available += approved_quantity
#                 item.save(update_fields=['quantity_available'])
                
#                 # Log the reversal action
#                 self.log_action(
#                     request=request,
#                     action='REVERSE',
#                     model_name='ItemRequest',
#                     record_id=pk,
#                     changes={
#                         'reversed_quantity': approved_quantity
#                     }
#                 )
            
#             # Return response
#             return Response({
#                 'success': True,
#                 'message': f'Approval reversed. {approved_quantity} items returned to inventory',
#                 'request': self.get_serializer(item_request).data,
#                 'reverse_info': {
#                     'reversed_quantity': approved_quantity,
#                     'new_available': item.quantity_available,
#                     'assignments_deleted': assignment_count
#                 }
#             })
            
#         except Exception as e:
#             return Response({"error": str(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)

#     @action(detail=True, methods=['patch'], url_path='reject-request')
#     def reject_request(self, request, pk=None):
#         """Reject an item request"""
#         try:
#             item_request = get_object_or_404(ItemRequest, pk=pk)
            
#             if item_request.status != 'pending':
#                 return Response({"error": "Only pending requests can be rejected"}, 
#                             status=status.HTTP_400_BAD_REQUEST)
            
#             # Store old status for logging
#             old_status = item_request.status
            
#             # Add optional rejection reason
#             rejection_reason = request.data.get('rejection_reason', '')
            
#             with transaction.atomic():
#                 item_request.status = 'rejected'
#                 item_request.save()
                
#                 # Log the action with reason
#                 self.log_action(
#                     request=request,
#                     action='REJECT',
#                     model_name='ItemRequest',
#                     record_id=pk,
#                     changes={
#                         'status': {'old': old_status, 'new': 'rejected'},
#                         'rejection_reason': rejection_reason
#                     }
#                 )
            
#             return Response({
#                 'success': True,
#                 'message': 'Request rejected successfully',
#                 'request': self.get_serializer(item_request).data,
#                 'rejection_info': {
#                     'rejected_quantity': item_request.quantity,
#                     'reason': rejection_reason if rejection_reason else 'No reason provided'
#                 }
#             })
            
#         except Exception as e:
#             return Response({"error": str(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)

#     @action(detail=True, methods=['patch'], url_path='update-request')
#     def update_request(self, request, pk=None):
#         """Update an existing item request"""
#         try:
#             item_request = get_object_or_404(ItemRequest, pk=pk)
            
#             if item_request.status != 'pending':
#                 return Response({"error": "Only pending requests can be updated"}, 
#                               status=status.HTTP_400_BAD_REQUEST)
            
#             # Get old data for change tracking
#             old_data = self.get_serializer(item_request).data
            
#             serializer = self.get_serializer(item_request, data=request.data, partial=True)
#             if serializer.is_valid():
#                 with transaction.atomic():
#                     updated_request = serializer.save()
                    
#                     # Get new data and compare for changes
#                     new_data = self.get_serializer(updated_request).data
#                     changes = self._get_changes(old_data, new_data)
                    
#                     self.log_action(
#                         request=request,
#                         action='UPDATE',
#                         model_name='ItemRequest',
#                         record_id=pk,
#                         changes=changes
#                     )
                    
#                     return Response({
#                         'success': True,
#                         'message': 'Item request updated successfully',
#                         'request': new_data
#                     })
            
#             return Response({
#                 'success': False,
#                 'error': 'Validation failed',
#                 'errors': serializer.errors
#             }, status=status.HTTP_400_BAD_REQUEST)
            
#         except Exception as e:
#             return Response({"error": str(e)}, status=status.HTTP_404_NOT_FOUND)
        
#         pass

#     @action(detail=True, methods=['delete'], url_path='delete-request')
#     def delete_request(self, request, pk=None):
#         """Delete an existing item request"""
#         try:
#             item_request = get_object_or_404(ItemRequest, pk=pk)
            
#             # Only allow deletion of pending requests
#             if item_request.status != 'pending':
#                 return Response({
#                     "error": f"Only pending requests can be deleted. Current status: '{item_request.status}'"
#                 }, status=status.HTTP_400_BAD_REQUEST)
            
#             # Store data for logging before deletion
#             request_data = self.get_serializer(item_request).data
            
#             with transaction.atomic():
#                 # Log the deletion action before actually deleting
#                 self.log_action(
#                     request=request,
#                     action='DELETE',
#                     model_name='ItemRequest',
#                     record_id=pk,
#                     changes={
#                         'deleted_request': request_data
#                     }
#                 )
                
#                 # Delete the item request
#                 item_request.delete()
            
#             return Response({
#                 'success': True,
#                 'message': 'Item request deleted successfully',
#                 'deleted_request_id': pk
#             }, status=status.HTTP_200_OK)
            
#         except ItemRequest.DoesNotExist:
#             return Response({
#                 "error": "Item request not found"
#             }, status=status.HTTP_404_NOT_FOUND)
#         except Exception as e:
#             return Response({
#                 "error": str(e)
#             }, status=status.HTTP_500_INTERNAL_SERVER_ERROR)



# class ItemAssignmentViewSet(AuditLogMixin, viewsets.ViewSet):
#     """
#     ViewSet for managing item assignments with comprehensive filtering options.
#     """
    
#     permission_classes = [AllowAny]  
    
#     def get_queryset(self):
#         """Get base queryset for ItemAssignment with optimized database queries."""
#         return ItemAssignment.objects.select_related(
#             'employee', 
#             'item',
#             'item_request'
#         ).order_by('-assigned_date', 'id')
    
#     def get_serializer(self, *args, **kwargs):
#         """Get serializer instance"""
#         return ItemAssignmentSerializer(*args, **kwargs)
    
#     @action(detail=False, methods=['get'], url_path='get-all-assignments')
#     def fetch_all(self, request, pk=None):
#         """Fetch all item assignments with comprehensive filtering options."""
#         try:
#             queryset = self.get_queryset()
            
#             # Company-wise filtering
#             company_id = request.query_params.get('company_id', None)
#             if company_id:
#                 try:
#                     company_id = int(company_id)
#                     queryset = queryset.filter(employee__employee_company_id=company_id)
#                 except (ValueError, TypeError):
#                     return Response(
#                         {'error': 'Invalid company_id format'},
#                         status=status.HTTP_400_BAD_REQUEST
#                     )
            
#             # Employee-wise filtering
#             employee_id = request.query_params.get('employee_id', None)
#             if employee_id:
#                 try:
#                     employee_id = int(employee_id)
#                     queryset = queryset.filter(employee_id=employee_id)
#                 except (ValueError, TypeError):
#                     return Response(
#                         {'error': 'Invalid employee_id format'},
#                         status=status.HTTP_400_BAD_REQUEST
#                     )
            
#             # Status filtering
#             status_filter = request.query_params.get('status', None)
#             if status_filter:
#                 valid_statuses = [choice[0] for choice in ItemAssignment.STATUS_CHOICES]
#                 if status_filter not in valid_statuses:
#                     return Response(
#                         {'error': f'Invalid status. Valid options: {", ".join(valid_statuses)}'},
#                         status=status.HTTP_400_BAD_REQUEST
#                     )
#                 queryset = queryset.filter(status=status_filter)
            
#             # Search functionality
#             search_query = request.query_params.get('search', None)
#             if search_query:
#                 from django.db.models import Q
#                 queryset = queryset.filter(
#                     Q(employee__employee_first_name__icontains=search_query) |
#                     Q(employee__employee_last_name__icontains=search_query) |
#                     Q(item__name__icontains=search_query) |
#                     Q(notes__icontains=search_query)
#                 )
            
#             # Date range filtering
#             date_from = request.query_params.get('date_from', None)
#             date_to = request.query_params.get('date_to', None)
            
#             if date_from:
#                 queryset = queryset.filter(assigned_date__gte=date_from)
#             if date_to:
#                 queryset = queryset.filter(assigned_date__lte=date_to)
            
#             # Serialize the data
#             serializer = self.get_serializer(queryset, many=True)
            
#             # Log the action
#             self.log_action(
#                 request=request,
#                 action='READ',
#                 model_name='ItemAssignment',
#                 record_id='all'
#             )
            
#             return Response({
#                 'count': queryset.count(),
#                 'assignments': serializer.data
#             }, status=status.HTTP_200_OK)
            
#         except Exception as e:
#             return Response(
#                 {'error': 'An error occurred while fetching assignments'},
#                 status=status.HTTP_500_INTERNAL_SERVER_ERROR
#             )
        
#     @action(detail=True, methods=['get'], url_path='get-assignment')
#     def fetch_single(self, request, pk=None):
#         """Fetch a single item assignment by ID."""
#         try:
#             assignment = get_object_or_404(ItemAssignment, pk=pk)
#             serializer = self.get_serializer(assignment)
            
#             # Log the action
#             self.log_action(
#                 request=request,
#                 action='read',
#                 model_name='ItemAssignment',
#                 record_id=pk
#             )
            
#             return Response(serializer.data, status=status.HTTP_200_OK)
            
#         except Exception as e:
#             return Response(
#                 {'error': 'Assignment not found'},
#                 status=status.HTTP_404_NOT_FOUND
#             )

#     @action(detail=True, methods=['patch'], url_path='return-items')
#     def return_items(self, request, pk=None):
#         """Return assigned items and update available quantity"""
#         try:
#             assignment = get_object_or_404(ItemAssignment, pk=pk)
            
#             # Check if assignment can be returned
#             if assignment.status != 'assigned':
#                 return Response({
#                     'error': f'Cannot return items. Current status: {assignment.status}'
#                 }, status=status.HTTP_400_BAD_REQUEST)
            
#             # Get return details
#             quantity_to_return = int(request.data.get('quantity_to_return', assignment.quantity_assigned - assignment.quantity_returned))
#             condition = request.data.get('condition', 'good')
#             reason = request.data.get('reason', '')
            
#             # Validate quantity
#             quantity_outstanding = assignment.quantity_assigned - assignment.quantity_returned
#             if quantity_to_return <= 0:
#                 return Response({
#                     'error': 'Return quantity must be greater than 0'
#                 }, status=status.HTTP_400_BAD_REQUEST)
            
#             if quantity_to_return > quantity_outstanding:
#                 return Response({
#                     'error': f'Cannot return {quantity_to_return} items. Only {quantity_outstanding} items are outstanding'
#                 }, status=status.HTTP_400_BAD_REQUEST)
            
#             # Validate condition
#             valid_conditions = [choice[0] for choice in ItemAssignment.RETURN_CONDITION_CHOICES]
#             if condition not in valid_conditions:
#                 return Response({
#                     'error': f'Invalid condition. Valid options: {", ".join(valid_conditions)}'
#                 }, status=status.HTTP_400_BAD_REQUEST)
            
#             # Process return
#             with transaction.atomic():
#                 # Update assignment
#                 assignment.quantity_returned += quantity_to_return
#                 assignment.return_condition = condition
#                 assignment.return_reason = reason
                
#                 # Set status and return date if fully returned
#                 if assignment.quantity_returned >= assignment.quantity_assigned:
#                     assignment.status = 'returned'
#                     if not assignment.return_date:
#                         from django.utils import timezone
#                         assignment.return_date = timezone.now()
                
#                 assignment.save()
                
#                 # Add back to available quantity only if condition is good
#                 quantity_added_back = 0
#                 if condition == 'good':
#                     assignment.item.quantity_available += quantity_to_return
#                     assignment.item.save(update_fields=['quantity_available'])
#                     quantity_added_back = quantity_to_return
                
#                 # Log the action
#                 self.log_action(
#                     request=request,
#                     action='RETURN',
#                     model_name='ItemAssignment',
#                     record_id=pk,
#                     changes={
#                         'quantity_returned': quantity_to_return,
#                         'condition': condition,
#                         'reason': reason,
#                         'quantity_added_back': quantity_added_back
#                     }
#                 )
            
#             return Response({
#                 'success': True,
#                 'message': f'{quantity_to_return} items returned successfully',
#                 'assignment': {
#                     'id': assignment.id,
#                     'status': assignment.status,
#                     'quantity_assigned': assignment.quantity_assigned,
#                     'quantity_returned': assignment.quantity_returned,
#                     'quantity_outstanding': assignment.quantity_assigned - assignment.quantity_returned,
#                     'return_condition': assignment.return_condition,
#                     'return_date': assignment.return_date
#                 },
#                 'item_inventory': {
#                     'item_name': assignment.item.name,
#                     'new_available_quantity': assignment.item.quantity_available,
#                     'quantity_added_back': quantity_added_back
#                 }
#             })
            
#         except ValueError:
#             return Response({
#                 'error': 'Invalid quantity format'
#             }, status=status.HTTP_400_BAD_REQUEST)
#         except Exception as e:
#             return Response({
#                 'error': f'Failed to return items: {str(e)}'
#             }, status=status.HTTP_500_INTERNAL_SERVER_ERROR)