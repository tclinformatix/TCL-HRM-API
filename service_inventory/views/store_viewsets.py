from django.db import transaction
from django.shortcuts import get_object_or_404
from rest_framework import viewsets, status
from rest_framework.decorators import action
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from audit.utils import AuditLogMixin
from service_inventory.models import Store
from service_inventory.serializers import StoreSerializer,StoreListSerializer
from system_manager.utils import PrivateUserData

class StoreViewSet(AuditLogMixin, viewsets.ViewSet):
    """
    ViewSet for managing stores.
    Provides CRUD operations with audit logging.
    """
    permission_classes = [IsAuthenticated]
    
    def get_queryset(self,request):
        companies,locations = PrivateUserData._get_user_company_and_location(request)
        return Store.objects.filter(company__in=companies, location__in=locations).select_related('company', 'location')
    
    @action(detail=False, methods=['get'])
    def fetch_all(self, request):
        """Fetch all stores"""
        try:
            queryset = self.get_queryset(request)
            serializer = StoreListSerializer(queryset, many=True)
            
            # Log the read action
            self.log_action(
                request=request,
                action='READ',
                model_name='Store',
                record_id='all'
            )
            
            return Response(serializer.data, status=status.HTTP_200_OK)
        except Exception as e:
            return Response(
                {"error": f"Failed to fetch stores: {str(e)}"}, 
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )
    
    @action(detail=True, methods=['get'])
    def fetch_store(self, request, pk=None):
        """Fetch a single store"""
        try:
            store = get_object_or_404(Store, pk=pk)
            serializer = StoreSerializer(store)
            
            # Log the read action
            self.log_action(
                request=request,
                action='READ',
                model_name='Store',
                record_id=str(pk),
            )
            
            return Response(serializer.data, status=status.HTTP_200_OK)
        except Exception as e:
            return Response(
                {"error": f"Store not found: {str(e)}"}, 
                status=status.HTTP_404_NOT_FOUND
            )
    
    @action(detail=False, methods=['get'])
    def fetch_by_company(self, request):
        """Fetch stores by company"""
        try:
            company_id = request.query_params.get('company_id')
            if not company_id:
                return Response(
                    {"error": "company_id parameter is required"}, 
                    status=status.HTTP_400_BAD_REQUEST
                )
            
            queryset = self.get_queryset(request).filter(company_id=company_id)
            serializer = StoreListSerializer(queryset, many=True)
            
            # Log the read action
            self.log_action(
                request=request,
                action='READ',
                model_name='Store',
                record_id=f'company_{company_id}',
                operation='fetch_by_company'
            )
            
            return Response(serializer.data, status=status.HTTP_200_OK)
        except Exception as e:
            return Response(
                {"error": f"Failed to fetch stores: {str(e)}"}, 
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )
    
    @action(detail=False, methods=['get'])
    def fetch_by_location(self, request):
        """Fetch stores by location"""
        try:
            location_id = request.query_params.get('location_id')
            if not location_id:
                return Response(
                    {"error": "location_id parameter is required"}, 
                    status=status.HTTP_400_BAD_REQUEST
                )
            
            queryset = self.get_queryset(request).filter(location_id=location_id)
            serializer = StoreListSerializer(queryset, many=True)
            
            # Log the read action
            self.log_action(
                request=request,
                action='READ',
                model_name='Store',
                record_id=f'location_{location_id}',
                operation='fetch_by_location'
            )
            
            return Response(serializer.data, status=status.HTTP_200_OK)
        except Exception as e:
            return Response(
                {"error": f"Failed to fetch stores: {str(e)}"}, 
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )
    
    @action(detail=False, methods=['post'])
    def create_store(self, request):
        """Create a new store"""
        serializer = StoreSerializer(data=request.data)
        
        if serializer.is_valid():
            with transaction.atomic():
                store = serializer.save()
                
                # Log the create action
                self.log_action(
                    request=request,
                    action='CREATE',
                    model_name='Store',
                    record_id=str(store.id),
                    changes=serializer.data
                )
                
                return Response(serializer.data, status=status.HTTP_201_CREATED)
        return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)
    
    @action(detail=True, methods=['put'])
    def update_store(self, request, pk=None):
        """Update an existing store"""
        try:
            store = get_object_or_404(Store, pk=pk)
            
            # Get old data for logging
            old_data = StoreSerializer(store).data
            
            serializer = StoreSerializer(store, data=request.data)
            if serializer.is_valid():
                with transaction.atomic():
                    store = serializer.save()
                    
                    # Get new data and track changes
                    new_data = StoreSerializer(store).data
                    changes = self._get_changes(old_data, new_data)
                    
                    # Log the update action
                    self.log_action(
                        request=request,
                        action='UPDATE',
                        model_name='Store',
                        record_id=str(pk),
                        changes=changes
                    )
                    
                    return Response(serializer.data, status=status.HTTP_200_OK)
            return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)
        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_404_NOT_FOUND)
    
    @action(detail=True, methods=['delete'])
    def delete_store(self, request, pk=None):
        """Delete a store"""
        try:
            store = get_object_or_404(Store, pk=pk)
            
            # Get data for logging before deleting
            store_data = StoreSerializer(store).data
            
            with transaction.atomic():
                store.delete()
                
                # Log the delete action
                self.log_action(
                    request=request,
                    action='DELETE',
                    model_name='Store',
                    record_id=str(pk),
                    changes=store_data
                )
                
                return Response(status=status.HTTP_204_NO_CONTENT)
        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_404_NOT_FOUND)
    
    @action(detail=True, methods=['patch'])
    def toggle_active(self, request, pk=None):
        """Toggle active status of store"""
        try:
            store = get_object_or_404(Store, pk=pk)
            
            old_status = store.is_active
            store.is_active = not store.is_active
            store.save()
            
            # Log the update action
            self.log_action(
                request=request,
                action='UPDATE',
                model_name='Store',
                record_id=str(pk),
                changes={
                    'is_active': {
                        'old': old_status,
                        'new': store.is_active
                    }
                }
            )
            
            serializer = StoreSerializer(store)
            return Response(serializer.data, status=status.HTTP_200_OK)
        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_404_NOT_FOUND)