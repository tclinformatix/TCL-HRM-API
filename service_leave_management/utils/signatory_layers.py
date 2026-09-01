from django.db import transaction
from django.db.models import Q, Max
from django.shortcuts import get_object_or_404
from rest_framework.exceptions import ValidationError

from system_manager.utils.audit_log import AuditLogMixin
from system_manager.utils.metadata_builder import MetadataBuilder
from system_manager.utils.pagination import Pagination
from system_manager.utils.private_user_data import PrivateUserData
from business_company.serializers import CompanyListSerializer

from ..models import CompanyLeaveSignatoryLayer
from ..serializer.signatory_layer_serializer import (
    SignatoryLayerListSerializer,
    SignatoryLayerDetailSerializer,
    SignatoryLayerCreateSerializer,
    SignatoryLayerUpdateSerializer,
)

MODEL_NAME = 'CompanyLeaveSignatoryLayer'


class LeaveSignatoryLayerUtils(AuditLogMixin):

    def __init__(self, request):
        self.request = request

    # ------------------------------------------------------------------ helpers
    def _scoped_queryset(self):
        companies, _ = PrivateUserData._get_user_company_and_location(self.request)
        return CompanyLeaveSignatoryLayer.objects.filter(
            company_leave_policy__company__in=companies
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
            companies, _ = PrivateUserData._get_user_company_and_location(self.request)
            builder.add_serializer('companies', companies, CompanyListSerializer)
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

    # ------------------------------------------------------------------ read
    def fetch(self):
        company_id = self.request.query_params.get('company_id')
        if not company_id:
            raise ValidationError('Company ID is required')

        queryset = self._scoped_queryset().filter(
            company_leave_policy__company__id=company_id
        ).order_by('-created_at')

        policy_id = self.request.query_params.get('policy_id')
        location_id = self.request.query_params.get('location_id')
        department_id = self.request.query_params.get('department_id')
        search = self.request.query_params.get('search')

        if policy_id:
            queryset = queryset.filter(company_leave_policy__id=policy_id)
        if location_id:
            queryset = queryset.filter(signatory_location__id=location_id)
        if department_id:
            queryset = queryset.filter(signatory_department__id=department_id)
        if search:
            queryset = queryset.filter(
                Q(company_leave_policy__leave_type__icontains=search)
                | Q(signatory_location__name__icontains=search)
                | Q(signatory_department__name__icontains=search)
                | Q(signatories__employee_id__icontains=search)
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
    def update_layer(self, pk):
        layer = get_object_or_404(self._scoped_queryset(), pk=pk)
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
