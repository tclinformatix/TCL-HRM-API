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
    
    @action(detail=False, methods=['get'],url_path='get-all-item')
    def fetch_all(self,request,pk=None):
        """Fetch all items of a category"""