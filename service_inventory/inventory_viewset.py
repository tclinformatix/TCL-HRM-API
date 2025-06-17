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

    @action(detail=True, methods=['patch'], url_path='approve-and-assign')
    def approve_and_assign(self, request, pk=None):
        """Approve request and create item assignment"""
        try:
            item_request = get_object_or_404(ItemRequest, pk=pk)
            
            if item_request.status != 'pending':
                return Response({"error": "Only pending requests can be approved"}, 
                            status=status.HTTP_400_BAD_REQUEST)
            
            approved_quantity = int(request.data.get('approved_quantity', item_request.quantity))
            item = item_request.item
            
            if item.quantity_available < approved_quantity:
                return Response({
                    "error": f"Insufficient quantity. Available: {item.quantity_available}, Requested: {approved_quantity}"
                }, status=status.HTTP_400_BAD_REQUEST)
            
            # Simple transaction - update everything at once
            with transaction.atomic():
                # Update request
                item_request.status = 'approved'
                item_request.quantity = str(approved_quantity)
                item_request.save(update_fields=['status', 'quantity'])
                
                # Update item quantity
                item.quantity_available -= approved_quantity
                item.save(update_fields=['quantity_available'])
                
                # Create assignment
                assignment = ItemAssignment.objects.create(
                    employee=item_request.employee,
                    item=item,
                    item_request=item_request,
                    quantity_assigned=approved_quantity,
                    status='assigned'
                )
            
            # Return response
            return Response({
                'request': ItemRequestSerializer(item_request).data,
                'assignment': {
                    'assignment_id': assignment.id,
                    'employee_id': assignment.employee.employee_id,
                    'employee_name': assignment.employee.employee_full_name(),
                    'quantity_assigned': assignment.quantity_assigned,
                    'status': assignment.status
                },
                'message': f'{approved_quantity} items assigned to {item_request.employee.employee_full_name()}'
            })
            
        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)

    @action(detail=True, methods=['patch'], url_path='reverse-approval')
    def reverse_approval(self, request, pk=None):
        """Reverse an approved item request and add back to available quantity"""
        try:
            item_request = get_object_or_404(ItemRequest, pk=pk)
            
            if item_request.status != 'approved':
                return Response({
                    "error": f"Only approved requests can be reversed. Current status: '{item_request.status}'"
                }, status=status.HTTP_400_BAD_REQUEST)
            
            approved_quantity = int(item_request.quantity)
            item = item_request.item
            
            # Check for assignments
            assignments = ItemAssignment.objects.filter(item_request=item_request)
            
            # Simple transaction - update everything at once
            with transaction.atomic():
                # Delete assignments if they exist
                assignment_count = assignments.count()
                assignments.delete()
                
                # Update request status back to pending
                item_request.status = 'pending'
                item_request.save(update_fields=['status'])
                
                # Add back quantity to available stock
                item.quantity_available += approved_quantity
                item.save(update_fields=['quantity_available'])
            
            # Return response
            return Response({
                'request': ItemRequestSerializer(item_request).data,
                'reverse_info': {
                    'reversed_quantity': approved_quantity,
                    'new_available': item.quantity_available,
                    'assignments_deleted': assignment_count
                },
                'message': f'Approval reversed. {approved_quantity} items returned to inventory'
            })
            
        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)

    @action(detail=True, methods=['patch'], url_path='reject-request')
    def reject_request(self, request, pk=None):
        """Reject an item request"""
        try:
            item_request = get_object_or_404(ItemRequest, pk=pk)
            
            if item_request.status != 'pending':
                return Response({"error": "Only pending requests can be rejected"}, 
                            status=status.HTTP_400_BAD_REQUEST)
            
            # Store old status for logging
            old_status = item_request.status
            
            # Add optional rejection reason
            rejection_reason = request.data.get('rejection_reason', '')
            
            with transaction.atomic():
                item_request.status = 'rejected'
                item_request.save()
                
                # Log the action with reason if provided
                self.log_action(
                    request=request,
                    action='REJECT',
                    model_name='ItemRequest',
                    record_id=pk,
                    changes={
                        'status': {'old': old_status, 'new': 'rejected'},
                        'rejection_reason': rejection_reason
                    }
                )
            
            serializer = ItemRequestSerializer(item_request)
            return Response({
                'request': serializer.data,
                'rejection_info': {
                    'rejected_quantity': item_request.quantity,
                    'reason': rejection_reason if rejection_reason else 'No reason provided'
                },
                'message': 'Request rejected successfully'
            })
            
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
        

from django.db.models import Q

import logging

logger = logging.getLogger(__name__)


class ItemAssignmentViewSet(AuditLogMixin, viewsets.ViewSet):
    """
    ViewSet for managing item assignments with comprehensive filtering options.
    
    Provides endpoints for retrieving item assignments with support for:
    - Employee-based filtering
    - Company-based filtering  
    - Status-based filtering
    - Combined filtering options
    """
    
    permission_classes = [AllowAny]  
    
    def get_queryset(self):
        """
        Get base queryset for ItemAssignment with optimized database queries.
        
        Returns:
            QuerySet: Optimized queryset with related objects prefetched
        """
        return ItemAssignment.objects.select_related(
            'employee', 
            'item',
            'item_request'
        ).order_by('-assigned_date', 'id')
    
    @action(detail=False, methods=['get'], url_path='get-all-assignments')
    def fetch_all(self, request, pk=None):
        """
        Fetch all item assignments with comprehensive filtering options.
        
        Query Parameters:
        - employee_id (int): Filter by specific employee ID
        - company_id (int): Filter by specific company ID
        - status (str): Filter by assignment status
        - search (str): Search in employee name or item name
        - ordering (str): Order results by field (default: -assigned_date)
        
        Returns:
            Response: JSON response with filtered assignment data
        """
        try:
            queryset = self.get_queryset()
            
            # Company-wise filtering (through employee relationship)
            company_id = request.query_params.get('company_id', None)
            if company_id:
                try:
                    company_id = int(company_id)
                    # Assuming company is accessed through employee
                    queryset = queryset.filter(employee__company_id=company_id)
                except (ValueError, TypeError):
                    return Response(
                        {'error': 'Invalid company_id format. Must be an integer.'},
                        status=status.HTTP_400_BAD_REQUEST
                    )
            
            # Employee-wise filtering
            employee_id = request.query_params.get('employee_id', None)
            if employee_id:
                try:
                    employee_id = int(employee_id)
                    queryset = queryset.filter(employee_id=employee_id)
                except (ValueError, TypeError):
                    return Response(
                        {'error': 'Invalid employee_id format. Must be an integer.'},
                        status=status.HTTP_400_BAD_REQUEST
                    )
            
            # Status filtering
            status_filter = request.query_params.get('status', None)
            if status_filter:
                # Validate status against model choices if defined
                valid_statuses = [choice[0] for choice in ItemAssignment.STATUS_CHOICES] if hasattr(ItemAssignment, 'STATUS_CHOICES') else None
                if valid_statuses and status_filter not in valid_statuses:
                    return Response(
                        {'error': f'Invalid status. Valid options: {", ".join(valid_statuses)}'},
                        status=status.HTTP_400_BAD_REQUEST
                    )
                queryset = queryset.filter(status=status_filter)
            
            # Search functionality
            search_query = request.query_params.get('search', None)
            if search_query:
                queryset = queryset.filter(
                    Q(employee__first_name__icontains=search_query) |
                    Q(employee__last_name__icontains=search_query) |
                    Q(item__name__icontains=search_query) |
                    Q(notes__icontains=search_query)
                )
            
            # Custom ordering
            ordering = request.query_params.get('ordering', '-assigned_date')
            valid_ordering_fields = [
                'assigned_date', '-assigned_date',
                'employee__first_name', '-employee__first_name',
                'status', '-status',
                'quantity_assigned', '-quantity_assigned'
            ]
            if ordering in valid_ordering_fields:
                queryset = queryset.order_by(ordering)
            
            # Date range filtering
            date_from = request.query_params.get('date_from', None)
            date_to = request.query_params.get('date_to', None)
            
            if date_from:
                queryset = queryset.filter(assigned_date__gte=date_from)
            if date_to:
                queryset = queryset.filter(assigned_date__lte=date_to)
            
            # Serialize the data
            serializer = ItemAssignmentSerializer(queryset, many=True)
            
            # Log the action with correct model name
            self.log_action(
                request=request,
                action='READ',
                model_name='ItemAssignment',
                record_id='filtered_list'
            )
            
            # Return response with metadata
            return Response({
                'count': queryset.count(),
                'results': serializer.data,
                'filters_applied': {
                    'company_id': company_id,
                    'employee_id': employee_id,
                    'status': status_filter,
                    'search': search_query,
                    'ordering': ordering
                }
            }, status=status.HTTP_200_OK)
            
        except Exception as e:
            logger.error(f"Error in fetch_all: {str(e)}", exc_info=True)
            
            # Log the error action
            self.log_action(
                request=request,
                action='ERROR',
                model_name='ItemAssignment',
                record_id='fetch_all_error'
            )
            
            return Response(
                {'error': 'An error occurred while fetching assignments.'},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )
        
    @action(detail=False, methods=['get'], url_path='get-assignment/(?P<assignment_id>[^/.]+)')
    def fetch_single(self, request, assignment_id=None):
        """
        Fetch a single item assignment by ID.
        
        Args:
            assignment_id (int): The ID of the assignment to fetch
            
        Query Parameters:
        - include_details (bool): Include related item and employee details
        
        Returns:
            Response: JSON response with assignment data or error message
        """
        try:
            if not assignment_id:
                return Response(
                    {'error': 'Assignment ID is required.'},
                    status=status.HTTP_400_BAD_REQUEST
                )
            
            try:
                assignment_id = int(assignment_id)
            except (ValueError, TypeError):
                return Response(
                    {'error': 'Invalid assignment ID format. Must be an integer.'},
                    status=status.HTTP_400_BAD_REQUEST
                )
            
            # Get the assignment with related data
            queryset = self.get_queryset()
            
            # Optional: Add company-based filtering for security
            # Uncomment if you want to restrict access based on user's company
            # if hasattr(request.user, 'employee') and hasattr(request.user.employee, 'company'):
            #     queryset = queryset.filter(employee__company=request.user.employee.company)
            
            try:
                assignment = queryset.get(id=assignment_id)
            except ItemAssignment.DoesNotExist:
                return Response(
                    {'error': f'Assignment with ID {assignment_id} not found.'},
                    status=status.HTTP_404_NOT_FOUND
                )
            
            # Serialize the assignment
            include_details = request.query_params.get('include_details', 'true').lower() == 'true'
            
            if include_details:
                serializer = ItemAssignmentSerializer(assignment)
            else:
                # You can create a minimal serializer if needed
                serializer = ItemAssignmentSerializer(assignment)
            
            # Log the action
            self.log_action(
                request=request,
                action='READ',
                model_name='ItemAssignment',
                record_id=str(assignment_id)
            )
            
            return Response({
                'assignment': serializer.data,
                'message': 'Assignment retrieved successfully.'
            }, status=status.HTTP_200_OK)
            
        except Exception as e:
            logger.error(f"Error in fetch_single: {str(e)}", exc_info=True)
            
            # Log the error action
            self.log_action(
                request=request,
                action='ERROR',
                model_name='ItemAssignment',
                record_id=f'fetch_single_error_{assignment_id}'
            )
            
            return Response(
                {'error': 'An error occurred while fetching the assignment.'},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )

