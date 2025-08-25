from django.forms import ValidationError
from django.shortcuts import get_object_or_404
from django.db import transaction
from django.utils import timezone
from rest_framework import viewsets, status
from rest_framework.decorators import action
from rest_framework.response import Response
from rest_framework.permissions import IsAuthenticated
from django.db.models import Q, Max
from employee.models import EmployeeBasicInformation
from business_company.models import Company

from ..models import (
    EmployeeInvestments,
    InvestmentSignatoryLayer, 
    InvestmentSignatoryApproval
)
from ..serializers import (
    EmployeeInvestmentsSerializer,
    InvestmentSignatoryLayerSerializer,
    InvestmentSignatoryApprovalSerializer
)
from system_manager.utils import PrivateUserData
from notification.service import notification_service
import os



class InvestmentSignatoryLayerViewSet(viewsets.ViewSet):

    permission_classes = [IsAuthenticated]
    
    def get_queryset(self, request):
        companies, locations = PrivateUserData._get_user_company_and_location(request)
        return InvestmentSignatoryLayer.objects.filter(company__in=companies)
    
    @action(detail=False, methods=['get'])
    def fetch_all(self, request):
        """Fetch all signatory layers"""
        queryset = self.get_queryset(request)
        
        # Filter by company if provided
        company_id = request.query_params.get('company_id', None)
        if company_id:
            queryset = queryset.filter(company_id=company_id)
            
        serializer = InvestmentSignatoryLayerSerializer(queryset, many=True)
        return Response(serializer.data)
    
    @action(detail=True, methods=['get'])
    def fetch_layer(self, request, pk=None):
        """Fetch a single signatory layer"""
        try:
            layer = get_object_or_404(InvestmentSignatoryLayer, pk=pk)
            serializer = InvestmentSignatoryLayerSerializer(layer)
            return Response(serializer.data)
        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_404_NOT_FOUND)
    
    @action(detail=False, methods=['post'])
    def create_layer(self, request):
        """Create a new signatory layer"""
        serializer = InvestmentSignatoryLayerSerializer(data=request.data)
        
        if serializer.is_valid():
            try:
                with transaction.atomic():
                    layer = serializer.save()
                    return Response(serializer.data, status=status.HTTP_201_CREATED)
            except ValidationError as e:
                return Response({"error": str(e)}, status=status.HTTP_400_BAD_REQUEST)
        return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)
    
    @action(detail=True, methods=['put'])
    def update_layer(self, request, pk=None):
        """Update an existing signatory layer"""
        try:
            layer = get_object_or_404(InvestmentSignatoryLayer, pk=pk)
            
            serializer = InvestmentSignatoryLayerSerializer(layer, data=request.data)
            if serializer.is_valid():
                try:
                    with transaction.atomic():
                        serializer.save()
                        return Response(serializer.data)
                except ValidationError as e:
                    return Response({"error": str(e)}, status=status.HTTP_400_BAD_REQUEST)
            return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)
        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_404_NOT_FOUND)
    
    @action(detail=True, methods=['delete'])
    def delete_layer(self, request, pk=None):
        """Delete a signatory layer"""
        try:
            layer = get_object_or_404(InvestmentSignatoryLayer, pk=pk)
            
            with transaction.atomic():
                layer.delete()
                return Response(status=status.HTTP_204_NO_CONTENT)
        except Exception as e:
            return Response({"error": str(e)}, status=status.HTTP_404_NOT_FOUND)
        