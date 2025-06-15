from rest_framework.decorators import action
from rest_framework import viewsets
from rest_framework.response import Response
from django.forms import ValidationError
from django.shortcuts import get_object_or_404
from django.db import transaction
from django.utils import timezone
from rest_framework import viewsets, status
from rest_framework.decorators import action
from rest_framework.response import Response
from rest_framework.permissions import IsAuthenticated,AllowAny
from .audit_utils import AuditLogMixin
from . serializers import *
from . models import *
from business_company.models import Company

class CategoryViewset(AuditLogMixin,viewsets.ViewSet):
    """
    CRUD operation for category
    """
    permission_classes = [AllowAny]

    def get_queryset(self):
        return Category.objects.all()
    

    @action(detail=False,methods=['get'],url_path='get-all-category')
    def fetch_all(self,request,pk=None):
        """Fetch all categories"""
        queryset = self.get_queryset()
        company_id=request.query_params.get('company_id',None)
        if not company_id:
            return Response({"error": "Company id is required"}, status=status.HTTP_400_BAD_REQUEST)
        if company_id:
            queryset=queryset.filter(company_id=company_id)
        serializer=CategorySerializer(queryset,many=True)
        self.log_action(
            request=request,
            action='READ',
            model_name='Category',
            record_id='all'
        )
        
        return Response(serializer.data)
    
    @action(detail=True,methods=['get'],url_path='get-category')
    def fetch_category(self,request,pk=None):
        """Fetch a single category"""
        try:
            category = get_object_or_404(Category, pk=pk)
            serializer = CategorySerializer(category)
            
            # Log the read action
            self.log_action(
                request=request,
                action='READ',
                model_name='Category',
                record_id=pk
            )
            
            return Response(serializer.data)
        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_404_NOT_FOUND)

    @action(detail=False, methods=['post'], url_path='create-category')
    def create_category(self, request, pk=None):
        """create a category"""
        data = request.data.copy()
        
        # Get company_id from request data or query params
        company_id = data.get('company_id') or request.query_params.get('company_id')
        
        if not company_id:
            return Response({"error": "Company id is required"}, status=status.HTTP_400_BAD_REQUEST)
        
        # Add company_id to the data
        data['company'] = company_id
        
        serializer = CategorySerializer(data=data)
        if serializer.is_valid():
            with transaction.atomic():
                category = serializer.save()

                self.log_action(
                    request=request,
                    action='CREATE',
                    model_name='Category',
                    record_id=str(category.id),
                    changes=serializer.data
                )
                
                return Response(serializer.data, status=status.HTTP_201_CREATED)
        return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)
    
    @action(detail=True, methods=['patch'],url_path='update-category')
    def update_category(self, request, pk=None):

        """Update an existing category"""
        try:
            category = get_object_or_404(Category, pk=pk)
            
            # Get old data for change tracking
            old_data = CategorySerializer(category).data
            
            serializer = CategorySerializer(category, data=request.data)
            if serializer.is_valid():
                with transaction.atomic():
                    serializer.save()
                    
                    # Get new data and compare for changes
                    new_data = serializer.data
                    changes = self._get_changes(old_data, new_data)
                    
                    # Log the update action
                    self.log_action(
                        request=request,
                        action='UPDATE',
                        model_name='Category',
                        record_id=pk,
                        changes=changes
                    )
                    
                    return Response(serializer.data)
            return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)
        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_404_NOT_FOUND)
        
    @action(detail=True, methods=['delete'],url_path='delete-category')
    def delete_category(self, request, pk=None):

        """Delete a category"""
        try:
            category = get_object_or_404(Category, pk=pk)
            
            # Get data for logging before deleting
            category_data = CategorySerializer(category).data
            
            with transaction.atomic():
                category.delete()
                
                # Log the delete action
                self.log_action(
                    request=request,
                    action='DELETE',
                    model_name='Category',
                    record_id=pk,
                    changes=category_data
                )
                
                return Response(status=status.HTTP_204_NO_CONTENT)
        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_404_NOT_FOUND)
        

class ItemViewset(AuditLogMixin,viewsets.ViewSet):
    """
    CRUD operation for Item model
    """
    permission_classes=[AllowAny]

    def get_queryset(self):
        return Item.objects.all()
    
    @action(detail=False, methods=['get'], url_path='get-all-items')
    def fetch_all_items(self, request, pk=None):
        """Fetch all items of a category"""
        category_id = request.query_params.get('category', None)

        # Optional filtering
        company_id = request.query_params.get('company_id', None)
        
        if not category_id:
            return Response({"error": "Category id is required"}, status=status.HTTP_400_BAD_REQUEST)
        
        try:
            # Verify category exists
            category = get_object_or_404(Category, pk=category_id)
            
            # Get items for this category
            queryset = Item.objects.filter(category_id=category_id)
            
            # Optional: Filter by company if company_id is provided
            if company_id:
                queryset = queryset.filter(company_id=company_id)
            
            serializer = ItemSerializer(queryset, many=True)
            
            # Log the read action
            self.log_action(
                request=request,
                action='READ',
                model_name='Item',
                record_id=f'category_{category_id}'
            )
            
            return Response(serializer.data)
            
        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_404_NOT_FOUND)
        
    @action(detail=True, methods=['get'], url_path='get-item')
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
                record_id=pk
            )
            
            return Response(serializer.data)
            
        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_404_NOT_FOUND)
    
    @action(detail=False, methods=['post'], url_path='create-item')
    def create_item(self, request, pk=None):
        """Create an item under a category"""
        try:
            # Get category from request data
            category_id = request.data.get('category', None)
            
            if not category_id:
                return Response({"error": "Category id is required"}, status=status.HTTP_400_BAD_REQUEST)
            
            
            # Verify category exists and belongs to the company
            category = get_object_or_404(Category, pk=category_id)
            
            # Create the item
            serializer = ItemSerializer(data=request.data)
            if serializer.is_valid():
                item = serializer.save()
                
                # Log the create action
                self.log_action(
                    request=request,
                    action='CREATE',
                    model_name='Item',
                    record_id=item.id
                )
                
                return Response(serializer.data, status=status.HTTP_201_CREATED)
            else:
                return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)
                
        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)


    @action(detail=True,methods=['patch'],url_path='update-item')
    def update_item(self,request,pk=None):
        """Update an existing item"""
        try:
            item = get_object_or_404(Item, pk=pk)
            
            # Get old data for change tracking
            old_data = ItemSerializer(item).data
            
            serializer = ItemSerializer(item, data=request.data, partial=True)
            if serializer.is_valid():
                with transaction.atomic():
                    serializer.save()
                    
                    # Get new data and compare for changes
                    new_data = serializer.data
                    changes = self._get_changes(old_data, new_data)
                    
                    # Log the update action
                    self.log_action(
                        request=request,
                        action='UPDATE',
                        model_name='Item',
                        record_id=pk,
                        changes=changes
                    )
                    
                    return Response(serializer.data)
            return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)
        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_404_NOT_FOUND)
        
    @action(detail=True, methods=['delete'],url_path='delete-item')
    def delete_item(self, request, pk=None):

        """Delete a category"""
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
                    record_id=pk,
                    changes=item_data
                )
                
                return Response(status=status.HTTP_204_NO_CONTENT)
        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_404_NOT_FOUND)
        

class ItemRequestViewSet(AuditLogMixin, viewsets.ViewSet):
    """
    CRUD operations for item requests
    """
    permission_classes = [AllowAny]

    def get_queryset(self):
        return ItemRequest.objects.all()

    @action(detail=False, methods=['get'], url_path='get-all-requests')
    def fetch_all(self, request, pk=None):
        """Fetch all item requests"""
        queryset = self.get_queryset()
        
        employee_id = request.query_params.get('employee_id', None)
        if employee_id:
            queryset = queryset.filter(employee_id=employee_id)
        
        status_filter = request.query_params.get('status', None)
        if status_filter:
            queryset = queryset.filter(status=status_filter)
        
        serializer = ItemRequestSerializer(queryset, many=True)
        
        self.log_action(
            request=request,
            action='READ',
            model_name='ItemRequest',
            record_id='all'
        )
        
        return Response(serializer.data)

    @action(detail=True, methods=['get'], url_path='get-request')
    def fetch_request(self, request, pk=None):
        """Fetch a single item request"""
        try:
            item_request = get_object_or_404(ItemRequest, pk=pk)
            serializer = ItemRequestSerializer(item_request)
            
            self.log_action(
                request=request,
                action='read',
                model_name='ItemRequest',
                record_id=pk
            )
            
            return Response(serializer.data)
        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_404_NOT_FOUND)

    @action(detail=False, methods=['post'], url_path='create-request')
    def create_request(self, request, pk=None):
        """Create a new item request"""
        try:
            serializer = ItemRequestSerializer(data=request.data)
            if serializer.is_valid():
                item_request = serializer.save()
                
                self.log_action(
                    request=request,
                    action='CREATE',
                    model_name='ItemRequest',
                    record_id=item_request.id
                )
                
                return Response(serializer.data, status=status.HTTP_201_CREATED)
            else:
                return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)
                
        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)

    @action(detail=True, methods=['patch'], url_path='approve-request')
    def approve_request(self, request, pk=None):
        """Approve an item request and deduct from available quantity"""
        try:
            item_request = get_object_or_404(ItemRequest, pk=pk)
            
            if item_request.status != 'pending':
                return Response({"error": "Only pending requests can be approved"}, 
                            status=status.HTTP_400_BAD_REQUEST)
            
            # Get approved quantity from admin input or use requested quantity
            approved_quantity_input = request.data.get('approved_quantity', None)
            requested_quantity = int(item_request.quantity)
            
            if approved_quantity_input:
                try:
                    approved_quantity = int(approved_quantity_input)
                    if approved_quantity <= 0:
                        return Response({"error": "Approved quantity must be greater than 0"}, 
                                    status=status.HTTP_400_BAD_REQUEST)
                except ValueError:
                    return Response({"error": "Approved quantity must be a valid number"}, 
                                status=status.HTTP_400_BAD_REQUEST)
            else:
                approved_quantity = requested_quantity
            
            item = item_request.item
            
            # Check if enough quantity is available
            if item.quantity_available < approved_quantity:
                return Response({
                    "error": f"Insufficient quantity. Available: {item.quantity_available}, Approved: {approved_quantity}"
                }, status=status.HTTP_400_BAD_REQUEST)
            
            with transaction.atomic():
                # Update request status
                item_request.status = 'approved'
                
                # Update the quantity in the request to reflect what was actually approved
                item_request.quantity = str(approved_quantity)
                item_request.save()
                
                # Deduct from available quantity
                item.quantity_available -= approved_quantity
                item.save()
                
                self.log_action(
                    request=request,
                    action='APPROVE',
                    model_name='ItemRequest',
                    record_id=pk,
                    changes={
                        'requested_quantity': requested_quantity,
                        'approved_quantity': approved_quantity,
                        'remaining_quantity': item.quantity_available
                    }
                )
            
            serializer = ItemRequestSerializer(item_request)
            return Response({
                'request': serializer.data,
                'approved_quantity': approved_quantity,
                'remaining_quantity': item.quantity_available,
                'message': f'Request approved with quantity {approved_quantity}'
            })
            
        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)


   
   

    @action(detail=True, methods=['patch'], url_path='reverse-approval')
    def reverse_approval(self, request, pk=None):
        """Reverse an approved item request and add back to available quantity"""
        try:
            item_request = get_object_or_404(ItemRequest, pk=pk)
            
            if item_request.status != 'approved':
                return Response({"error": "Only approved requests can be reversed"}, 
                            status=status.HTTP_400_BAD_REQUEST)
            
            # Refresh from database to get latest data
            item_request.refresh_from_db()
            item = item_request.item
            item.refresh_from_db()
            
            approved_quantity = int(item_request.quantity)
            current_available = item.quantity_available
            total_quantity = item.total_quantity
            
            print(f"  Item ID: {item.id}")
            print(f"  Total quantity: {total_quantity}")
            print(f"  Current available: {current_available}")
            print(f"  Approved quantity: {approved_quantity}")
            print(f"  Expected after reverse: {current_available + approved_quantity}")
            
            with transaction.atomic():
                # Update request status
                item_request.status = 'pending'
                item_request.save()
                
                # Calculate new available quantity
                new_available_quantity = current_available + approved_quantity
                
                # Ensure we don't exceed total quantity
                if new_available_quantity > total_quantity:
                    new_available_quantity = total_quantity
                    print(f"WARNING - Capped available quantity to total: {total_quantity}")
                
                # Update item quantity
                item.quantity_available = new_available_quantity
                item.save()
                
                # Verify the save worked
                item.refresh_from_db()
                final_available = item.quantity_available
                
                print(f"  Final available: {final_available}")
                print(f"  Save successful: {final_available == new_available_quantity}")
                
                self.log_action(
                    request=request,
                    action='REVERSE_APPROVAL',
                    model_name='ItemRequest',
                    record_id=pk,
                    changes={
                        'reversed_quantity': approved_quantity,
                        'old_available_quantity': current_available,
                        'new_available_quantity': final_available,
                        'total_quantity': total_quantity
                    }
                )
            
            serializer = ItemRequestSerializer(item_request)
            return Response({
                'request': serializer.data,
                'info': {
                    'reversed_quantity': approved_quantity,
                    'old_available': current_available,
                    'new_available': item.quantity_available,
                    'total_quantity': total_quantity,
                },
                'message': f'Approval reversed. {approved_quantity} items added back to stock'
            })
            
        except Exception as e:
            print(f"ERROR in reverse_approval: {str(e)}")
            return Response({"error": str(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)
        
    @action(detail=True, methods=['patch'], url_path='reject-request')
    def reject_request(self, request, pk=None):
        """Reject an item request"""
        try:
            item_request = get_object_or_404(ItemRequest, pk=pk)
            
            if item_request.status != 'pending':
                return Response({"error": "Only pending requests can be rejected"}, 
                              status=status.HTTP_400_BAD_REQUEST)
            
            item_request.status = 'rejected'
            item_request.save()
            
            self.log_action(
                request=request,
                action='REJECT',
                model_name='ItemRequest',
                record_id=pk
            )
            
            serializer = ItemRequestSerializer(item_request)
            return Response(serializer.data)
            
        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)

    @action(detail=True, methods=['patch'], url_path='update-request')
    def update_request(self, request, pk=None):
        """Update an existing item request"""
        try:
            item_request = get_object_or_404(ItemRequest, pk=pk)
            
            if item_request.status != 'pending':
                return Response({"error": "Only pending requests can be updated"}, 
                              status=status.HTTP_400_BAD_REQUEST)
            
            serializer = ItemRequestSerializer(item_request, data=request.data, partial=True)
            if serializer.is_valid():
                serializer.save()
                
                self.log_action(
                    request=request,
                    action='UPDATE',
                    model_name='ItemRequest',
                    record_id=pk
                )
                
                return Response(serializer.data)
            return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)
        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_404_NOT_FOUND)