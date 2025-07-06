from django.db import transaction
from django.shortcuts import get_object_or_404
from django.db.models import Q
from rest_framework import viewsets, status
from rest_framework.decorators import action
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from audit.utils import AuditLogMixin
from service_inventory.models import  Units
from service_inventory.serializers import UnitsSerializer, UnitsListSerializer

class UnitsViewSet(AuditLogMixin, viewsets.ViewSet):
    """
    ViewSet for managing units.
    Provides CRUD operations with audit logging.
    """
    permission_classes = [IsAuthenticated]
    
    def get_queryset(self):
        return Units.objects.all().prefetch_related('items')
    
    @action(detail=False, methods=['get'])
    def fetch_all(self, request):
        """Fetch all units"""
        try:
            queryset = self.get_queryset()
            serializer = UnitsSerializer(queryset, many=True)
            
            # Log the read action
            self.log_action(
                request=request,
                action='READ',
                model_name='Units',
                record_id='all'
            )
            
            return Response(serializer.data, status=status.HTTP_200_OK)
        except Exception as e:
            return Response(
                {"error": f"Failed to fetch units: {str(e)}"}, 
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )
    
    @action(detail=True, methods=['get'])
    def fetch_unit(self, request, pk=None):
        """Fetch a single unit"""
        try:
            unit = get_object_or_404(Units, pk=pk)
            serializer = UnitsSerializer(unit)
            
            # Log the read action
            self.log_action(
                request=request,
                action='READ',
                model_name='Units',
                record_id=str(pk)
            )
            
            return Response(serializer.data, status=status.HTTP_200_OK)
        except Exception as e:
            return Response(
                {"error": f"Unit not found: {str(e)}"}, 
                status=status.HTTP_404_NOT_FOUND
            )
    
    @action(detail=False, methods=['get'])
    def search_units(self, request):
        """Search units by name or symbol"""
        search_term = request.query_params.get('search')
        if not search_term:
            return Response(
                {"error": "search parameter is required"}, 
                status=status.HTTP_400_BAD_REQUEST
            )
        
        try:
            queryset = self.get_queryset().filter(
                Q(name__icontains=search_term) | 
                Q(symbol__icontains=search_term)
            )
            serializer = UnitsListSerializer(queryset, many=True)
            
            # Log the read action
            self.log_action(
                request=request,
                action='READ',
                model_name='Units',
                record_id=f'search_{search_term}'
            )
            
            return Response(serializer.data, status=status.HTTP_200_OK)
        except Exception as e:
            return Response(
                {"error": "Search failed"}, 
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )
    
    @action(detail=False, methods=['post'])
    def create_unit(self, request):
        """Create a new unit"""
        serializer = UnitsSerializer(data=request.data)
        
        if serializer.is_valid():
            with transaction.atomic():
                unit = serializer.save()
                
                # Log the create action
                self.log_action(
                    request=request,
                    action='CREATE',
                    model_name='Units',
                    record_id=str(unit.id),
                    changes=serializer.data
                )
                
                return Response(serializer.data, status=status.HTTP_201_CREATED)
        return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)
    
    @action(detail=True, methods=['put'])
    def update_unit(self, request, pk=None):
        """Update an existing unit"""
        try:
            unit = get_object_or_404(Units, pk=pk)
            
            # Get old data for logging
            old_data = UnitsSerializer(unit).data
            
            serializer = UnitsSerializer(unit, data=request.data)
            if serializer.is_valid():
                with transaction.atomic():
                    unit = serializer.save()
                    
                    # Get new data and track changes
                    new_data = UnitsSerializer(unit).data
                    changes = self._get_changes(old_data, new_data)
                    
                    # Log the update action
                    self.log_action(
                        request=request,
                        action='UPDATE',
                        model_name='Units',
                        record_id=str(pk),
                        changes=changes
                    )
                    
                    return Response(serializer.data, status=status.HTTP_200_OK)
            return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)
        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_404_NOT_FOUND)
    
    @action(detail=True, methods=['delete'])
    def delete_unit(self, request, pk=None):
        """Delete a unit"""
        try:
            unit = get_object_or_404(Units, pk=pk)
            
            # Check if unit has items
            if unit.items.exists():
                return Response(
                    {"error": "Cannot delete unit with existing items"}, 
                    status=status.HTTP_400_BAD_REQUEST
                )
            
            # Get data for logging before deleting
            unit_data = UnitsSerializer(unit).data
            
            with transaction.atomic():
                unit.delete()
                
                # Log the delete action
                self.log_action(
                    request=request,
                    action='DELETE',
                    model_name='Units',
                    record_id=str(pk),
                    changes=unit_data
                )
                
                return Response(status=status.HTTP_204_NO_CONTENT)
        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_404_NOT_FOUND)