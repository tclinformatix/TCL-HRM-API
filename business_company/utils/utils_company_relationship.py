from django.contrib.auth import get_user_model
from rest_framework import status
from rest_framework.exceptions import ValidationError
from django.shortcuts import get_object_or_404
from django.db import transaction
from django.db.models import Q
from django.utils import timezone

from system_manager.utils.metadata_builder import MetadataBuilder
from system_manager.utils.private_user_data import PrivateUserData
from system_manager.utils.audit_log import AuditLogMixin
from system_manager.utils.pagination import Pagination

from ..models import CompanyRelationship, Company
from ..serializers import CompanyListSerializer
from ..serializer.company_relationship_serializer import (
    CompanyRelationshipListSerializer,
    CompanyRelationshipDetailSerializer,
    CompanyRelationshipCreateSerializer,
    CompanyRelationshipUpdateSerializer,
)


class CompanyRelationshipUtils(AuditLogMixin):
    """Business logic and data access layer for Company Relationships."""

    def __init__(self, request):
        self.request = request
        self.companies, self.locations = PrivateUserData._get_user_company_and_location(self.request)

    def company_relationship_utils(self):
        """Build metadata for relationship filters, forms, hierarchy, and lookups."""
        builder = MetadataBuilder(self.request)
        static = self.request.query_params.get("static", "false")
        hierarchy = self.request.query_params.get("hierarchy", "false")
        subsidiaries = self.request.query_params.get("subsidiaries", "false")
        sisters = self.request.query_params.get("sisters", "false")
        partners = self.request.query_params.get("partners", "false")
        by_company = self.request.query_params.get("by_company", "false")

        company_id = self.request.query_params.get("company_id")

        if static == "true":
            builder.add_serializer("companies", self.companies, CompanyListSerializer)
            builder.add_serializer("user_companies", self.companies, CompanyListSerializer)
            builder.add_choices("relationship_types", CompanyRelationship.RELATIONSHIP_TYPES)

        if hierarchy == "true" and company_id and company_id != "global":
            hierarchy_data = self.get_hierarchy(company_id)
            builder.data["hierarchy"] = hierarchy_data

        if subsidiaries == "true" and company_id and company_id != "global":
            sub_data = self.fetch_subsidiaries(company_id)
            builder.data["subsidiaries"] = sub_data.get("subsidiaries", [])

        if sisters == "true" and company_id and company_id != "global":
            sister_data = self.fetch_sisters(company_id)
            builder.data["sister_concerns"] = sister_data.get("sister_concerns", [])

        if partners == "true" and company_id and company_id != "global":
            partner_data = self.fetch_partners(company_id)
            builder.data["partners"] = partner_data.get("partners", [])

        if by_company == "true" and company_id and company_id != "global":
            comp_data = self.fetch_by_company(company_id)
            builder.data["company_relationships"] = comp_data.get("relationships", [])

        return builder.build()

    def fetch_all_company_relationships(self):
        """Retrieve paginated company relationships filtered by company, type, active status, and search."""
        try:
            queryset = (
                CompanyRelationship.objects.select_related('from_company', 'to_company')
                .order_by('-created_at')
            )

            if not self.request.user.is_superuser and self.companies:
                queryset = queryset.filter(Q(from_company__in=self.companies) | Q(to_company__in=self.companies))

            company_id = self.request.query_params.get("company_id")
            if company_id and company_id != "global":
                queryset = queryset.filter(Q(from_company__id=company_id) | Q(to_company__id=company_id))

            from_company_id = self.request.query_params.get("from_company_id")
            if from_company_id and from_company_id != "global":
                queryset = queryset.filter(from_company__id=from_company_id)

            to_company_id = self.request.query_params.get("to_company_id")
            if to_company_id and to_company_id != "global":
                queryset = queryset.filter(to_company__id=to_company_id)

            relationship_type = self.request.query_params.get("relationship_type")
            if relationship_type:
                queryset = queryset.filter(relationship_type=relationship_type)

            is_active = self.request.query_params.get("is_active")
            if is_active is not None and is_active != "":
                today = timezone.now().date()
                if is_active.lower() == 'true':
                    queryset = queryset.filter(Q(end_date__isnull=True) | Q(end_date__gte=today))
                elif is_active.lower() == 'false':
                    queryset = queryset.filter(end_date__lt=today)

            search = self.request.query_params.get("search")
            if search:
                queryset = queryset.filter(
                    Q(from_company__name__icontains=search) |
                    Q(from_company__short_name__icontains=search) |
                    Q(to_company__name__icontains=search) |
                    Q(to_company__short_name__icontains=search) |
                    Q(relationship_type__icontains=search) |
                    Q(description__icontains=search)
                ).distinct()

            paginator = Pagination()
            page = paginator.paginate_queryset(queryset, self.request)
            serializer = CompanyRelationshipListSerializer(page, many=True, context={'request': self.request})
            data = paginator.get_paginated_response(serializer.data)

            self.log_action(
                request=self.request,
                action='READ',
                model_name='CompanyRelationship',
                record_id='All'
            )
            return data

        except Exception:
            raise

    def details(self, pk):
        """Retrieve full details for a single company relationship."""
        try:
            instance = get_object_or_404(
                CompanyRelationship.objects.select_related('from_company', 'to_company'),
                pk=pk
            )
            if not self.request.user.is_superuser and self.companies:
                if instance.from_company not in self.companies and instance.to_company not in self.companies:
                    raise ValidationError("You do not have access to this company relationship.")

            data = CompanyRelationshipDetailSerializer(instance, context={'request': self.request}).data
            self.log_action(
                request=self.request,
                action='READ',
                model_name='CompanyRelationship',
                record_id=instance.pk
            )
            return data
        except Exception:
            raise

    @transaction.atomic
    def create_company_relationship(self):
        """Create a new company relationship."""
        try:
            serializer = CompanyRelationshipCreateSerializer(data=self.request.data, context={'request': self.request})
            serializer.is_valid(raise_exception=True)

            if not self.request.user.is_superuser and self.companies:
                from_comp = serializer.validated_data.get('from_company')
                to_comp = serializer.validated_data.get('to_company')
                if from_comp not in self.companies and to_comp not in self.companies:
                    raise ValidationError({"from_company": "You can only create relationships for companies you are authorized to manage."})

            instance = serializer.save()

            self.log_action(
                request=self.request,
                action='CREATE',
                model_name='CompanyRelationship',
                record_id=instance.pk,
                changes=serializer.data
            )
            return CompanyRelationshipDetailSerializer(instance, context={'request': self.request}).data
        except Exception:
            raise

    @transaction.atomic
    def update_company_relationship(self, pk):
        """Update an existing company relationship."""
        try:
            instance = get_object_or_404(CompanyRelationship, pk=pk)
            if not self.request.user.is_superuser and self.companies:
                if instance.from_company not in self.companies and instance.to_company not in self.companies:
                    raise ValidationError("You do not have permission to update relationships for this company.")

            old_data = CompanyRelationshipDetailSerializer(instance, context={'request': self.request}).data
            serializer = CompanyRelationshipUpdateSerializer(
                instance,
                data=self.request.data,
                partial=True,
                context={'request': self.request}
            )
            serializer.is_valid(raise_exception=True)
            updated_instance = serializer.save()

            changes = self._get_changes(old_data, serializer.data)
            self.log_action(
                request=self.request,
                action='UPDATE',
                model_name='CompanyRelationship',
                record_id=instance.pk,
                changes=changes
            )
            return CompanyRelationshipDetailSerializer(updated_instance, context={'request': self.request}).data
        except Exception:
            raise

    @transaction.atomic
    def delete_company_relationship(self, pk):
        """Delete a company relationship."""
        try:
            instance = get_object_or_404(CompanyRelationship, pk=pk)
            if not self.request.user.is_superuser and self.companies:
                if instance.from_company not in self.companies and instance.to_company not in self.companies:
                    raise ValidationError("You do not have permission to delete relationships for this company.")

            self.log_action(
                request=self.request,
                action='DELETE',
                model_name='CompanyRelationship',
                record_id=instance.pk
            )
            instance.delete()
            return {"message": "Company relationship deleted successfully."}
        except Exception:
            raise

    def fetch_by_company(self, company_id):
        """Retrieve all relationships involving a specific company."""
        if not company_id:
            raise ValidationError("Company ID is required.")

        company = get_object_or_404(Company, pk=company_id)
        relationships = CompanyRelationship.objects.select_related('from_company', 'to_company').filter(
            Q(from_company=company) | Q(to_company=company)
        ).order_by('-created_at')

        serializer = CompanyRelationshipListSerializer(relationships, many=True, context={'request': self.request})
        return {
            'company': {
                'id': company.id,
                'name': company.name,
                'short_name': company.short_name,
            },
            'total_relationships': relationships.count(),
            'relationships': serializer.data,
        }

    def fetch_subsidiaries(self, company_id):
        """Retrieve all subsidiaries of a specific parent company."""
        if not company_id:
            raise ValidationError("Company ID is required.")

        company = get_object_or_404(Company, pk=company_id)
        subsidiaries = CompanyRelationship.objects.select_related('to_company').filter(
            from_company=company,
            relationship_type='SUBSIDIARY'
        ).order_by('-ownership_percentage')

        serializer = CompanyRelationshipListSerializer(subsidiaries, many=True, context={'request': self.request})
        return {
            'parent_company': company.name,
            'subsidiaries_count': subsidiaries.count(),
            'subsidiaries': serializer.data,
        }

    def fetch_sisters(self, company_id):
        """Retrieve all sister companies."""
        if not company_id:
            raise ValidationError("Company ID is required.")

        company = get_object_or_404(Company, pk=company_id)
        sisters = CompanyRelationship.objects.select_related('from_company', 'to_company').filter(
            Q(from_company=company) | Q(to_company=company),
            relationship_type='SISTER'
        )

        serializer = CompanyRelationshipListSerializer(sisters, many=True, context={'request': self.request})
        return {
            'company': company.name,
            'sisters_count': sisters.count(),
            'sister_concerns': serializer.data,
        }

    def fetch_partners(self, company_id):
        """Retrieve all business partners."""
        if not company_id:
            raise ValidationError("Company ID is required.")

        company = get_object_or_404(Company, pk=company_id)
        partners = CompanyRelationship.objects.select_related('from_company', 'to_company').filter(
            Q(from_company=company) | Q(to_company=company),
            relationship_type='PARTNER'
        )

        serializer = CompanyRelationshipListSerializer(partners, many=True, context={'request': self.request})
        return {
            'company': company.name,
            'partners_count': partners.count(),
            'partners': serializer.data,
        }

    def get_hierarchy(self, company_id):
        """Build corporate hierarchy tree (parent, subsidiaries, sister concerns)."""
        if not company_id:
            raise ValidationError("Company ID is required.")

        company = get_object_or_404(Company, pk=company_id)

        # Parents (where company is the subsidiary)
        parents = CompanyRelationship.objects.select_related('from_company').filter(
            to_company=company,
            relationship_type='SUBSIDIARY'
        )

        # Direct subsidiaries
        subsidiaries = CompanyRelationship.objects.select_related('to_company').filter(
            from_company=company,
            relationship_type='SUBSIDIARY'
        )

        # Sister concerns
        sisters = CompanyRelationship.objects.select_related('from_company', 'to_company').filter(
            Q(from_company=company) | Q(to_company=company),
            relationship_type='SISTER'
        )

        return {
            'company': {
                'id': company.id,
                'name': company.name,
                'short_name': company.short_name,
            },
            'parent_companies': [
                {
                    'id': p.from_company.id,
                    'name': p.from_company.name,
                    'ownership_percentage': p.ownership_percentage,
                }
                for p in parents
            ],
            'subsidiaries': [
                {
                    'id': s.to_company.id,
                    'name': s.to_company.name,
                    'ownership_percentage': s.ownership_percentage,
                }
                for s in subsidiaries
            ],
            'sister_concerns': [
                {
                    'id': (s.to_company if s.from_company_id == company.id else s.from_company).id,
                    'name': (s.to_company if s.from_company_id == company.id else s.from_company).name,
                }
                for s in sisters
            ],
        }
