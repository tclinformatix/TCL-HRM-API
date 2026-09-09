from django.db import transaction
from django.db.models import Q, Max
from django.shortcuts import get_object_or_404
from rest_framework.exceptions import ValidationError

from system_manager.utils.audit_log import AuditLogMixin
from system_manager.utils.metadata_builder import MetadataBuilder
from system_manager.utils.pagination import Pagination
from system_manager.utils.private_user_data import PrivateUserData
from business_company.serializers import CompanyListSerializer
from business_company.models import CompanyLocation

from ..models import CompanyLeaveSignatoryLayer, CompanyLeavePolicy
from ..serializer.signatory_layer_serializer import (
    SignatoryLayerListSerializer,
    SignatoryLayerDetailSerializer,
    SignatoryLayerCreateSerializer,
    SignatoryLayerUpdateSerializer,
    SignatoryLayerBulkCreateSerializer,
)

MODEL_NAME = 'CompanyLeaveSignatoryLayer'


class LeaveSignatoryLayerUtils(AuditLogMixin):

    def __init__(self, request):
        self.request = request
        self.companies,self.locations = PrivateUserData._get_user_company_and_location(self.request)

    # ------------------------------------------------------------------ helpers
    def _scoped_queryset(self):
        return CompanyLeaveSignatoryLayer.objects.filter(
            company_leave_policy__company__in=self.companies,
            signatory_location__in=self.locations,
            company_leave_policy__is_active=True,
        )

    # ------------------------------------------------------------------ metadata
    def utils(self):
        builder = MetadataBuilder(self.request)

        static = self.request.query_params.get('static', 'false')
        leave = self.request.query_params.get('leave', 'false')
        location = self.request.query_params.get('location', 'false')
        department = self.request.query_params.get('department', 'false')
        employee = self.request.query_params.get('employee', 'false')

        if static == 'true':
            builder.add_serializer('companies', self.companies, CompanyListSerializer)
        if leave == 'true':
            builder.add_leave()
        if location == 'true':
            builder.add_location()
        if department == 'true':
            builder.add_department()
        if employee == 'true':
            # Only Active employees can be added as signatories.
            builder.add_employee(status=['Active'])

        return builder.build()

    # ------------------------------------------------------------------ cascade
    def _paginated(self, rows, record_id):
        paginator = Pagination()
        page = paginator.paginate_queryset(rows, self.request)
        data = paginator.get_paginated_response(list(page))
        self.log_action(
            request=self.request, action='READ', model_name=MODEL_NAME, record_id=record_id
        )
        return data

    def fetch_companies(self):
        """Step 0: list the companies the current user has access to."""
        companies = self.companies
        search = self.request.query_params.get('search')
        if search:
            search_lower = search.lower()
            companies = [
                company for company in companies
                if company.name and search_lower in company.name.lower()
            ]
        paginator = Pagination()
        page = paginator.paginate_queryset(companies, self.request)
        serializer = CompanyListSerializer(page, many=True)
        data = paginator.get_paginated_response(serializer.data)
        self.log_action(
            request=self.request, action='READ', model_name=MODEL_NAME, record_id='companies'
        )
        return data

    def fetch_locations(self):
        """Step 1: given a company, list the active company locations the current
        user has access to."""
        company_id = self.request.query_params.get('company_id')
        if not company_id:
            raise ValidationError('Company ID is required')

        company_ids, location_ids = PrivateUserData._get_user_company_and_location(
            self.request, only_id=True
        )

        rows = CompanyLocation.objects.filter(
            company__id=company_id,
            id__in=location_ids,
            is_active=True,
        )
        search = self.request.query_params.get('search')
        if search:
            rows = rows.filter(name__icontains=search)
        rows = list(
            rows.values('id', 'name').distinct().order_by('name')
        )
        return self._paginated(rows, 'locations')

    def fetch_leave_types(self):
        """Step 2: given a company + location, list the active leave policies for
        that company."""
        company_id = self.request.query_params.get('company_id')
        location_id = self.request.query_params.get('location_id')
        if not company_id:
            raise ValidationError('Company ID is required')
        if not location_id:
            raise ValidationError('Location ID is required')

        rows = CompanyLeavePolicy.objects.filter(
            company__id=company_id,
            is_active=True,
        )
        search = self.request.query_params.get('search')
        if search:
            rows = rows.filter(leave_type__icontains=search)
        rows = [
            {'id': row['id'], 'leave_type': row['leave_type']}
            for row in rows.values('id', 'leave_type').distinct().order_by('leave_type')
        ]
        return self._paginated(rows, 'leave-types')

    # ------------------------------------------------------------------ read
    def fetch(self):
        """Step 3: given a company + location + leave policy, list the signatory layers."""
        company_id = self.request.query_params.get('company_id')
        location_id = self.request.query_params.get('location_id')
        policy_id = self.request.query_params.get('policy_id')
        if not company_id:
            raise ValidationError('Company ID is required')
        if not location_id:
            raise ValidationError('Location ID is required')
        if not policy_id:
            raise ValidationError('Leave policy ID is required')

        queryset = self._scoped_queryset().filter(
            company_leave_policy__company__id=company_id,
            signatory_location__id=location_id,
            company_leave_policy__id=policy_id,
        ).order_by('signatory_layer').prefetch_related(
            'signatories__employee_designation',
            'signatories__employee_department',
            'signatories__employee_working_location',
        )

        department_id = self.request.query_params.get('department_id')
        search = self.request.query_params.get('search')

        if department_id:
            queryset = queryset.filter(signatory_department__id=department_id)
        if search:
            queryset = queryset.filter(
                Q(signatories__employee_id__icontains=search)
                | Q(signatories__employee_first_name__icontains=search)
                | Q(signatories__employee_middle_name__icontains=search)
                | Q(signatories__employee_last_name__icontains=search)
            ).distinct()

        paginator = Pagination()
        page = paginator.paginate_queryset(queryset, self.request)
        serializer = SignatoryLayerListSerializer(page, many=True)
        data = paginator.get_paginated_response(serializer.data)
        self.log_action(
            request=self.request, action='READ', model_name=MODEL_NAME, record_id='all'
        )
        return data

    def get_details(self, pk):
        layer = get_object_or_404(self._scoped_queryset(), pk=pk)
        PrivateUserData.can_action(self.request,layer.company_leave_policy.company.pk,layer.signatory_location.pk)
        self.log_action(
            request=self.request, action='READ', model_name=MODEL_NAME, record_id=str(pk)
        )
        return SignatoryLayerDetailSerializer(layer).data

    # ------------------------------------------------------------------ write
    @transaction.atomic
    def create_layer(self):
        serializer = SignatoryLayerCreateSerializer(data=self.request.data)
        serializer.is_valid(raise_exception=True)
        layer = serializer.save()
        data = SignatoryLayerDetailSerializer(layer).data
        self.log_action(
            request=self.request,
            action='CREATE',
            model_name=MODEL_NAME,
            record_id=str(layer.id),
            changes=data,
        )
        return data

    @transaction.atomic
    def bulk_create_layers(self):
        """Create the same signatory layers (same location/department and the same
        people per layer) for multiple leave policies in one shot.

        If a signatory layer already exists for any (leave policy, location) pair
        the whole batch is rejected and rolled back.
        """
        serializer = SignatoryLayerBulkCreateSerializer(data=self.request.data)
        serializer.is_valid(raise_exception=True)
        layers = serializer.save()

        data = SignatoryLayerDetailSerializer(layers, many=True).data
        for layer in layers:
            self.log_action(
                request=self.request,
                action='CREATE',
                model_name=MODEL_NAME,
                record_id=str(layer.id),
                changes=SignatoryLayerDetailSerializer(layer).data,
            )
        return data

    @transaction.atomic
    def update_layer(self, pk):
        layer = get_object_or_404(self._scoped_queryset(), pk=pk)
        PrivateUserData.can_action(self.request,layer.company_leave_policy.company.pk,layer.signatory_location.pk)
        old_data = SignatoryLayerDetailSerializer(layer).data

        serializer = SignatoryLayerUpdateSerializer(layer, data=self.request.data, partial=True)
        serializer.is_valid(raise_exception=True)
        layer = serializer.save()

        new_data = SignatoryLayerDetailSerializer(layer).data
        self.log_action(
            request=self.request,
            action='UPDATE',
            model_name=MODEL_NAME,
            record_id=str(pk),
            changes=self._get_changes(old_data, new_data),
        )
        return new_data

    @transaction.atomic
    def delete_layer(self, pk):
        layer = get_object_or_404(self._scoped_queryset(), pk=pk)
        PrivateUserData.can_action(self.request,layer.company_leave_policy.company.pk,layer.signatory_location.pk)

        # Rule 2: a layer in the middle cannot be removed - deletion must walk
        # from the last layer back to the first.
        highest = CompanyLeaveSignatoryLayer.objects.filter(
            company_leave_policy=layer.company_leave_policy,
            signatory_location=layer.signatory_location,
        ).aggregate(Max('signatory_layer'))['signatory_layer__max']
        if highest is not None and layer.signatory_layer != highest:
            raise ValidationError(
                f"Cannot delete signatory layer {layer.signatory_layer}. Delete layers from "
                f"the last (layer {highest}) down to the first."
            )

        layer_data = SignatoryLayerDetailSerializer(layer).data
        layer.delete()
        self.log_action(
            request=self.request,
            action='DELETE',
            model_name=MODEL_NAME,
            record_id=str(pk),
            changes=layer_data,
        )
        return None
