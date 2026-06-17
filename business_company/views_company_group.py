import os

from django.db import transaction, IntegrityError
from django.db.models import Q
from rest_framework import viewsets, status
from rest_framework.decorators import action
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from .models import (
    CompanyGroup, CompanyRelationship
)
from .serializers import (
    CompanyGroupSerializer, CompanyRelationshipSerializer
)
from .utils_audit import AuditLogMixin
from system_manager.utils.private_user_data import PrivateUserData
from manage_permissions.manage_permission_decorators import require_permission


class CompanyGroupViewSet(AuditLogMixin, viewsets.ModelViewSet):
    queryset = CompanyGroup.objects.all()
    permission_classes = [IsAuthenticated]
    
    @require_permission(['company','company-group'],['view'])
    @action(detail=False, methods=['GET'], url_path='fetch-all', url_name='fetch-all')
    def fetch_all_company_groups(self, request):
        """
        Retrieves all Company Groups.
        """
        company_groups = CompanyGroup.objects.all().order_by('-pk')
        serializer = CompanyGroupSerializer(company_groups, many=True,context={'request': request})
        self.log_action(
            request=request,
            action='READ',
            model_name='CompanyGroup',
            record_id='All',
        )
        return Response(serializer.data, status=status.HTTP_200_OK)
    
    @require_permission(['restricted'],['view'])
    @action(detail=True, methods=['GET'], url_path='fetch-company-group', url_name='fetch-company-group')
    def fetch_company_group(self, request, pk=None):
        """
        Retrieves a single company group by ID.
        """
        try:
            company_group = CompanyGroup.objects.get(pk=pk)
            serializer = CompanyGroupSerializer(company_group,context={'request': request})
            self.log_action(
                request=request,
                action='READ',
                model_name='CompanyGroup',
                record_id=company_group.pk,
            )
            return Response(serializer.data, status=status.HTTP_200_OK)
        except CompanyGroup.DoesNotExist:
            return Response({'error': 'Company Group not found'}, status=status.HTTP_404_NOT_FOUND)
    
    @require_permission(['company-group'],['create'])
    @action(detail=False, methods=['POST'], url_path='create', url_name='create')
    def create_company_group(self, request):
        """
        Creates a new company group.
        """
        serializer = CompanyGroupSerializer(data=request.data)
        if serializer.is_valid():
            try:
                with transaction.atomic():
                    instance = serializer.save()
                    self.log_action(
                        request=request,
                        action='CREATE',
                        model_name='CompanyGroup',
                        record_id=instance.pk,
                        changes=serializer.data
                    )
                return Response(serializer.data, status=status.HTTP_201_CREATED)
            except IntegrityError as e:
                return Response({'error': 'Duplicate Company Group name exists'}, status=status.HTTP_400_BAD_REQUEST)
        return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)

    @require_permission(['company-group'],['update'])
    @action(detail=True, methods=['PUT'], url_path='update', url_name='update')
    def update_company_group(self, request, pk=None):
        """
        Updates an existing company group.
        """
        try:
            company_group = CompanyGroup.objects.get(pk=pk)
            old_data = CompanyGroupSerializer(company_group,context={'request': request}).data
            serializer = CompanyGroupSerializer(company_group, data=request.data,context={'request': request})
            if serializer.is_valid():
                with transaction.atomic():
                    instance = serializer.save()
                    changes = self._get_changes(old_data, serializer.data)
                    self.log_action(
                        request=request,
                        action='UPDATE',
                        model_name='CompanyGroup',
                        record_id=instance.pk,
                        changes=changes
                    )
                return Response(serializer.data, status=status.HTTP_200_OK)
            return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)
        except CompanyGroup.DoesNotExist:
            return Response({'error': 'Company Group not found'}, status=status.HTTP_404_NOT_FOUND)
    
    @require_permission(['company-group'],['delete'])
    @action(detail=True, methods=['DELETE'], url_path='delete', url_name='delete')
    def delete_company_group(self, request, pk=None):
        """
        Deletes a company group.
        """
        try:
            company = CompanyGroup.objects.get(pk=pk)
            company_data = CompanyGroupSerializer(company,context={'request': request}).data
            with transaction.atomic():
                self.log_action(
                    request=request,
                    action='DELETE',
                    model_name='CompanyGroup',
                    record_id=company.pk,
                    changes=company_data
                )
                if company.logo:
                    path = company.logo.path
                    if os.path.isfile(path):
                        os.remove(path)
                if company.big_logo:
                    path = company.big_logo.path
                    if os.path.isfile(path):
                        os.remove(path)

                if company.small_logo:
                    path = company.small_logo.path
                    if os.path.isfile(path):
                        os.remove(path)

                if company.favicon:
                    path = company.favicon.path
                    if os.path.isfile(path):
                        os.remove(path)
                company.delete()
            return Response({'message': 'Company Group deleted successfully'}, status=status.HTTP_204_NO_CONTENT)
        except CompanyGroupSerializer.DoesNotExist:
            return Response({'error': 'Company Group not found'}, status=status.HTTP_404_NOT_FOUND)

class CompanyRelationshipViewSet(AuditLogMixin, viewsets.ModelViewSet):
    """
    ViewSet for CompanyRelationship model providing CRUD operations.
    Handles relationships between companies with audit logging.
    """
    queryset = CompanyRelationship.objects.all()
    permission_classes = [IsAuthenticated]
    
    @require_permission(['company-relationship'],['view'])
    @action(detail=False, methods=['GET'], url_path='fetch-all', url_name='fetch-all')
    def fetch_all_relationships(self, request):
        """
        Retrieves all company relationships.
        """

        companies,locations = PrivateUserData._get_user_company_and_location(request)
        relationships = CompanyRelationship.objects.filter(Q(from_company__in=companies) | Q(to_company__in=companies))
        serializer = CompanyRelationshipSerializer(relationships, many=True)
        self.log_action(
            request=request,
            action='READ',
            model_name='CompanyRelationship',
            record_id='All',
            changes={
                'operation': 'fetch_all_relationships',
            }
        )
        return Response(serializer.data, status=status.HTTP_200_OK)

    @require_permission(['restricted'],['view'])
    @action(detail=True, methods=['GET'], url_path='fetch-relationship', url_name='fetch-relationship')
    def fetch_relationship(self, request, pk=None):
        """
        Retrieves a single relationship by ID.
        """
        try:
            relationship = CompanyRelationship.objects.get(pk=pk)
            serializer = CompanyRelationshipSerializer(relationship)
            self.log_action(
                request=request,
                action='READ',
                model_name='CompanyRelationship',
                record_id=relationship.pk,
            )
            return Response(serializer.data, status=status.HTTP_200_OK)
        except CompanyRelationship.DoesNotExist:
            return Response({'error': 'Relationship not found'}, status=status.HTTP_404_NOT_FOUND)

    @require_permission(['company-relationship'],['create'])
    @action(detail=False, methods=['POST'], url_path='create', url_name='create')
    def create_relationship(self, request):
        """
        Creates a new company relationship.
        """
        serializer = CompanyRelationshipSerializer(data=request.data)
        if serializer.is_valid():
            try:
                with transaction.atomic():
                    instance = serializer.save()
                    self.log_action(
                        request=request,
                        action='READ',
                        model_name='CompanyRelationship',
                        record_id=instance.pk,
                        changes=serializer.data
                    )
                return Response(serializer.data, status=status.HTTP_201_CREATED)
            except IntegrityError as e:
                return Response({
                    'error': 'Duplicate relationship exists',
                    'detail': 'A relationship of this type already exists between these companies'
                }, status=status.HTTP_400_BAD_REQUEST)
        return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)
    
    @require_permission(['company-relationship'],['update'])
    @action(detail=True, methods=['PUT'], url_path='update', url_name='update')
    def update_relationship(self, request, pk=None):
        """
        Updates an existing relationship.
        """
        try:
            relationship = CompanyRelationship.objects.get(pk=pk)
            serializer = CompanyRelationshipSerializer(relationship, data=request.data)
            if serializer.is_valid():
                with transaction.atomic():
                    changes = self._get_changes(CompanyRelationshipSerializer(relationship).data, serializer.data)
                    instance = serializer.save()
                    self.log_action(
                        request=request,
                        action='UPDATE',
                        model_name='CompanyRelationship',
                        record_id=instance.pk,
                        changes=changes
                    )
                return Response(serializer.data, status=status.HTTP_200_OK)
            return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)
        except CompanyRelationship.DoesNotExist:
            return Response({'error': 'Relationship not found'}, status=status.HTTP_404_NOT_FOUND)
    
    @require_permission(['company-relationship'],['delete'])
    @action(detail=True, methods=['DELETE'], url_path='delete', url_name='delete')
    def delete_relationship(self, request, pk=None):
        """
        Deletes a relationship.
        """
        try:
            relationship = CompanyRelationship.objects.get(pk=pk)
            relationship_data = CompanyRelationshipSerializer(relationship).data
            with transaction.atomic():
                self.log_action(
                    request=request,
                    action='DELETE',
                    model_name='CompanyRelationship',
                    record_id=relationship.pk,
                    changes=relationship_data
                )
                relationship.delete()
            return Response({'message': 'Relationship deleted successfully'}, status=status.HTTP_204_NO_CONTENT)
        except CompanyRelationship.DoesNotExist:
            return Response({'error': 'Relationship not found'}, status=status.HTTP_404_NOT_FOUND)
    
    @require_permission(['restricted'],['view'])
    @action(detail=False, methods=['GET'], url_path='by-company/(?P<company_id>[^/.]+)', url_name='by-company')
    def fetch_by_company(self, request, company_id=None):
        """
        Retrieves all relationships for a specific company (both from and to).
        """
        relationships = CompanyRelationship.objects.filter(
            Q(from_company_id=company_id) | Q(to_company_id=company_id)
        ).order_by('-created_at')
        
        serializer = CompanyRelationshipSerializer(relationships, many=True)
        self.log_action(
            request=request,
            action='READ',
            model_name='CompanyRelationship',
            record_id='All',
            changes={
            'company_id': company_id,
            'count': relationships.count(),
            'operation': 'fetch_by_company'
        })
        return Response(serializer.data, status=status.HTTP_200_OK)
    
    @require_permission(['restricted'],['view'])
    @action(detail=False, methods=['GET'], url_path='from-company/(?P<company_id>[^/.]+)', url_name='from-company')
    def fetch_from_company(self, request, company_id=None):
        """
        Retrieves all relationships where the specified company is the 'from' company.
        """
        relationships = CompanyRelationship.objects.filter(
            from_company_id=company_id
        ).order_by('-created_at')
        
        serializer = CompanyRelationshipSerializer(relationships, many=True)
        self.log_action(
            request=request,
            action='READ',
            model_name='CompanyRelationship',
            record_id='All',
            changes={
            'from_company_id': company_id,
            'count': relationships.count(),
            'operation': 'fetch_from_company'
        })
        return Response(serializer.data, status=status.HTTP_200_OK)

    @require_permission(['restricted'],['view'])
    @action(detail=False, methods=['GET'], url_path='to-company/(?P<company_id>[^/.]+)', url_name='to-company')
    def fetch_to_company(self, request, company_id=None):
        """
        Retrieves all relationships where the specified company is the 'to' company.
        """
        relationships = CompanyRelationship.objects.filter(
            to_company_id=company_id
        ).order_by('-created_at')
        
        serializer = CompanyRelationshipSerializer(relationships, many=True)
        self.log_action(
            request=request,
            action='READ',
            model_name='CompanyRelationship',
            record_id='All',
            changes={
                'to_company_id': company_id,
                'count': relationships.count(),
                'operation': 'fetch_to_company'
            }
        )
        return Response(serializer.data, status=status.HTTP_200_OK)
    
    @require_permission(['restricted'],['view'])
    @action(detail=False, methods=['GET'], url_path='by-type/(?P<relationship_type>[^/.]+)', url_name='by-type')
    def fetch_by_type(self, request, relationship_type=None):
        """
        Retrieves all relationships of a specific type.
        """
        relationships = CompanyRelationship.objects.filter(
            relationship_type=relationship_type.upper()
        ).order_by('-created_at')
        
        serializer = CompanyRelationshipSerializer(relationships, many=True)
        self.log_action(
            request=request,
            action='READ',
            model_name='CompanyRelationship',
            record_id='All',
            changes={
            'relationship_type': relationship_type,
            'count': relationships.count(),
            'operation': 'fetch_by_type'
        })
        return Response(serializer.data, status=status.HTTP_200_OK)
    
    @require_permission(['restricted'],['view'])
    @action(detail=False, methods=['POST'], url_path='check-exists', url_name='check-exists')
    def check_relationship_exists(self, request):
        """
        Checks if a relationship exists between two companies.
        """
        from_company_id = request.data.get('from_company')
        to_company_id = request.data.get('to_company')
        relationship_type = request.data.get('relationship_type')
        
        if not all([from_company_id, to_company_id]):
            return Response({
                'error': 'Both from_company and to_company are required'
            }, status=status.HTTP_400_BAD_REQUEST)
        
        query = CompanyRelationship.objects.filter(
            from_company_id=from_company_id,
            to_company_id=to_company_id
        )
        
        if relationship_type:
            query = query.filter(relationship_type=relationship_type)
        
        exists = query.exists()
        
        self.log_action(
            request=request,
            action='READ',
            model_name='CompanyRelationship',
            record_id='All',
            changes={
            'from_company_id': from_company_id,
            'to_company_id': to_company_id,
            'relationship_type': relationship_type,
            'exists': exists,
            'operation': 'check_exists'
        })
        
        return Response({
            'exists': exists,
            'count': query.count() if exists else 0,
            'relationships': CompanyRelationshipSerializer(query, many=True).data if exists else []
        }, status=status.HTTP_200_OK)
