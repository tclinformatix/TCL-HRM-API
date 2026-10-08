from system_manager.utils.private_user_data import PrivateUserData
from system_manager.utils.metadata_builder import MetadataBuilder
from system_manager.utils.pagination import Pagination
from rest_framework.exceptions import ValidationError
from system_manager.utils.audit_log import AuditLogMixin
from service_payroll.models import OvertimeType
from business_company.serializers import CompanyListSerializer
from service_payroll.serializers import OvertimeTypeSerializer
from django.db import transaction
from django.db.models import Q
from django.shortcuts import get_object_or_404

class OvertimeTypeUtils(AuditLogMixin):

    def __init__(self,request):
        self.request = request
        self.companies,self.locations = PrivateUserData._get_user_company_and_location(self.request)

    def utils(self):
        builder = MetadataBuilder(self.request)

        static = self.request.query_params.get("static","false")

        if static == "true":
            builder.add_serializer("companies",self.companies,CompanyListSerializer)
            builder.add_choices("calculation_type",OvertimeType.CALCULATION_TYPE_CHOICES)
        return builder.build()

    def fetch_overtime_types(self):
        try:
            company_id = self.request.query_params.get("company_id")
            if not company_id:
                raise ValidationError("Company ID is required")
            PrivateUserData.can_action(self.request,company_id)

            search = self.request.query_params.get("search")
            queryset = OvertimeType.objects.filter(company__id=company_id).order_by('-created_at')
            if search:
                queryset = queryset.filter(
                    Q(overtime_name__icontains=search)|
                    Q(overtime_code__icontains=search)
                )

            paginator = Pagination()
            page = paginator.paginate_queryset(queryset, self.request)
            serializer = OvertimeTypeSerializer(page, many=True)
            data = paginator.get_paginated_response(serializer.data)
            self.log_action(
                request=self.request,
                action='READ',
                model_name='Holiday',
                record_id='all'
            )
            return data
        except Exception:
            raise

    @transaction.atomic
    def create_overtime_type(self):
        try:
            PrivateUserData.can_action(self.request,self.request.data.get("company"))
            serializer = OvertimeTypeSerializer(data=self.request.data)
            serializer.is_valid(raise_exception=True)
            overtime_type = serializer.save()
            self.log_action(
                request=self.request,
                action='CREATE',
                model_name='OvertimeType',
                record_id=overtime_type.pk,
                changes=serializer.data
            )
            return OvertimeTypeSerializer(overtime_type).data
        except Exception:
            raise

    @transaction.atomic
    def update_overtime_type(self,pk):
        try:
            overtime_type = get_object_or_404(OvertimeType, pk=pk)
            PrivateUserData.can_action(self.request,overtime_type.company.pk)
            old_data = OvertimeTypeSerializer(overtime_type).data
            serializer = OvertimeTypeSerializer(overtime_type, data=self.request.data)
            serializer.is_valid(raise_exception=True)
            new_company = serializer.validated_data.get('company')
            if new_company:
                PrivateUserData.can_action(self.request, new_company.pk)
            serializer.save()
            new_data = serializer.data
            changes = self._get_changes(old_data, new_data)
            self.log_action(
                request=self.request,
                action='UPDATE',
                model_name='OvertimeType',
                record_id=pk,
                changes=changes
            )
            return new_data
        except Exception:
            raise

    @transaction.atomic
    def delete_overtime_type(self,pk):
        try:
            overtime_type = get_object_or_404(OvertimeType, pk=pk)
            PrivateUserData.can_action(self.request,overtime_type.company.pk)
            if overtime_type.overtimerecord_set.exists():
                raise ValidationError("Cannot delete overtime type that is being used in overtime records.")
            overtime_type_data = OvertimeTypeSerializer(overtime_type).data
            overtime_type.delete()
            self.log_action(
                request=self.request,
                action='DELETE',
                model_name='OvertimeType',
                record_id=pk,
                changes=overtime_type_data
            )
            return {'success':"Deleted Successfully"}
        except Exception:
            raise