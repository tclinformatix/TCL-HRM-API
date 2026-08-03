from system_manager.utils.private_user_data import PrivateUserData
from system_manager.utils.metadata_builder import MetadataBuilder
from system_manager.utils.pagination import Pagination
from rest_framework.exceptions import ValidationError
from attendance.models import WorkShift
from service_payroll.audit_utils import AuditLogMixin
from business_company.serializers import CompanyListSerializer
from ...serializers.workshift_serializer import WorkShiftSerializer,WorkShiftListSerializer
from django.db import transaction
from django.db.models import Q
from django.shortcuts import get_object_or_404

class WorkShiftUtils(AuditLogMixin):

    def __init__(self,request):
        self.request = request

    def utils(self):

        builder = MetadataBuilder(self.request)
        static = self.request.query_params.get("static","false")
        location = self.request.query_params.get("location","false")
        department = self.request.query_params.get("department","false")

        if static == "true":
            companies,locations = PrivateUserData._get_user_company_and_location(self.request)
            builder.add_serializer("companies",companies,CompanyListSerializer)
        if location == "true":
            builder.add_location()
        if department == "true":
            builder.add_department()

        return builder.build()

    def fetch_workshifts(self):
        try:
            company_id = self.request.query_params.get("company_id")
            if not company_id:
                raise ValidationError("Company ID is required")
            queryset = WorkShift.objects.filter(company__id=company_id).order_by('-created_at')

            location_id = self.request.query_params.get('location_id')
            department_id = self.request.query_params.get('department_id')
            search = self.request.query_params.get('search')

            if location_id:
                queryset = queryset.filter(location__id=location_id)
            if department_id:
                queryset = queryset.filter(department__id=department_id)
            if search:
                queryset = queryset.filter(
                    Q(name__icontains=search)|
                    Q(location__name__icontains=search)|
                    Q(department__name__icontains=search)
                )

            paginator = Pagination()
            page = paginator.paginate_queryset(queryset, self.request)
            serializer = WorkShiftListSerializer(page, many=True)
            data = paginator.get_paginated_response(serializer.data)
            self.log_action(
                request=self.request,
                action='READ',
                model_name='WorkShift',
                record_id='all'
            )
            return data
        except Exception:
            raise

    def detail(self,pk):
        try:
            workshift = get_object_or_404(WorkShift, id=pk)
            
        except Exception:
            raise