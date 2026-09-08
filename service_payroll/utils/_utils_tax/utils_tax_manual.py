import logging
from pytz import timezone
from system_manager.utils.private_user_data import PrivateUserData
from business_company.serializers import CompanyListSerializer
from system_manager.utils.metadata_builder import MetadataBuilder
from rest_framework.exceptions import ValidationError
from system_manager.utils.error_handler import flatten_error
from system_manager.utils.pagination import Pagination
from service_payroll.models import EmployeeTax
from service_payroll.serializers import EmployeeTaxListSerializer,EmployeeTaxCreateUpdateSerializer
from django.db import transaction
from django.db.models import Q
from system_manager.utils.audit_log import AuditLogMixin
from django.shortcuts import get_object_or_404

logger = logging.getLogger(__name__)

class ManualTaxUtils(AuditLogMixin):

    def __init__(self,request):
        self.request = request
        self.companies,self.locations = PrivateUserData._get_user_company_and_location(self.request)

    def utils(self):
        builder = MetadataBuilder(self.request)

        static = self.request.query_params.get('static', 'false')
        employee = self.request.query_params.get('employee','false')
        location = self.request.query_params.get('location','false')
        department = self.request.query_params.get('department','false')
        designation = self.request.query_params.get('designation','false')

        if static == "true":
            builder.add_serializer("companies",self.companies,CompanyListSerializer)
        if location == "true":
            builder.add_location()
        if employee == "true":
            builder.add_employee(status=['Active'])
        if department == "true":
            builder.add_department()
        if designation == "true":
            builder.add_designation()

        return builder.build()

    def fetch_all(self):
        try:
            company_id = self.request.query_params.get('company_id')
            if not company_id:
                raise ValidationError("Company ID is required.")

            employee_id = self.request.query_params.get('employee_id')
            location_id = self.request.query_params.get('location_id')
            department_id = self.request.query_params.get('department_id')
            designation_id = self.request.query_params.get('designation_id')
            search = self.request.query_params.get('search')

            if location_id:
                PrivateUserData.can_action(self.request,company_id,location_id)
            else:
                PrivateUserData.can_action(self.request,company_id)

            queryset = EmployeeTax.objects.filter(company__id=company_id,
                                                  employee__employee_working_location__in=self.locations).order_by('-created_at')
            if location_id:
                queryset = queryset.filter(employee__employee_working_location__id=location_id)
            if department_id:
                queryset = queryset.filter(employee__employee_department__id=department_id)
            if designation_id:
                queryset = queryset.filter(employee__employee_designation__id=designation_id)
            if employee_id:
                queryset = queryset.filter(employee__employee_id=employee_id)
            if search:
                queryset = queryset.filter(Q(employee__employee_first_name__icontains=search) |
                                           Q(employee__employee_last_name__icontains=search) |
                                           Q(employee__employee_middle_name__icontains=search) |
                                           Q(employee__employee_id__icontains=search))

            paginator = Pagination()
            page = paginator.paginate_queryset(queryset, self.request)
            serializer = EmployeeTaxListSerializer(page, many=True)
            data = paginator.get_paginated_response(serializer.data)
            self.log_action(
                request=self.request,
                action='READ',
                model_name='EmployeeTax',
                record_id='all',
            )
            return data
        except Exception:
            raise

    def detail(self,pk):
        try:
            tax = EmployeeTax.objects.select_related('company').get(pk=pk)
            PrivateUserData.can_action(self.request,tax.company.pk)
            serializer = EmployeeTaxListSerializer(tax)
            self.log_action(
                request=self.request,
                action='READ',
                model_name='EmployeeTax',
                record_id=pk,
            )
            return serializer.data
        except Exception:
            raise

    def create(self):
        try:
            PrivateUserData.can_action(self.request,self.request.data.get('company'))
            serializer = EmployeeTaxCreateUpdateSerializer(data=self.request.data)
            serializer.is_valid(raise_exception=True)
            tax = serializer.save()
            self.log_action(
                request=self.request,
                action='CREATE',
                model_name='EmployeeTax',
                record_id=str(tax.id),
                changes=serializer.data
            )
            return serializer.data
        except Exception:
            raise

    def update(self,pk):
        try:
            tax = get_object_or_404(EmployeeTax, pk=pk)
            PrivateUserData.can_action(self.request,tax.company.pk)
            serializer = EmployeeTaxCreateUpdateSerializer(tax, data=self.request.data, partial=True)
            serializer.is_valid(raise_exception=True)
            tax = serializer.save()
            self.log_action(
                request=self.request,
                action='UPDATE',
                model_name='EmployeeTax',
                record_id=str(tax.id),
                changes=serializer.data
            )
            return serializer.data
        except Exception:
            raise

    def delete(self,pk):
        try:
            tax = get_object_or_404(EmployeeTax, pk=pk)
            PrivateUserData.can_action(self.request,tax.company.pk)
            tax.delete()
            self.log_action(
                request=self.request,
                action='DELETE',
                model_name='EmployeeTax',
                record_id=str(pk),
            )
            return {"success": "Employee Tax deleted successfully."}
        except Exception:
            raise
