from rest_framework import status
from rest_framework.exceptions import ValidationError
from django.shortcuts import get_object_or_404
from django.db import transaction
from django.db.models import Q
from system_manager.utils.metadata_builder import MetadataBuilder
from system_manager.utils.private_user_data import PrivateUserData
from system_manager.utils.audit_log import AuditLogMixin
from system_manager.utils.pagination import Pagination
from business_company.serializers import CompanyListSerializer
from ...models import SalaryGrade
from ...serializers import SalaryGradeSerializer,SalaryGradeCreateSerializer,SalaryGradeUpdateSerializer


class SalaryGradeUtils(AuditLogMixin):

    def __init__(self, request):
        self.request = request
        self.companies, self.locations = PrivateUserData._get_user_company_and_location(self.request)

    def utils(self):
        builder = MetadataBuilder(self.request)
        static = self.request.query_params.get("static", "false")
        if static == "true":
            builder.add_serializer("companies", self.companies, CompanyListSerializer)

        return builder.build()

    def fetch_salary_grades(self):
        try:
            company_id = self.request.query_params.get("company_id")
            is_active = self.request.query_params.get("is_active",False)
            min_salary = self.request.query_params.get("min_salary")
            max_salary = self.request.query_params.get("max_salary")
            search = self.request.query_params.get("search")

            if not company_id:
                raise ValidationError("Company ID is required")
            PrivateUserData.can_action(self.request, company_id)
            queryset = SalaryGrade.objects.filter(company_id=company_id).order_by("-created_at")

            if is_active:
                queryset = queryset.filter(is_active=is_active)
            if min_salary:
                queryset = queryset.filter(min_salary__gte=min_salary)
            if max_salary:
                queryset = queryset.filter(max_salary__lte=max_salary)
            if search:
                queryset = queryset.filter(Q(grade_code__icontains=search) | Q(grade_name__icontains=search))

            paginator = Pagination()
            page = paginator.paginate_queryset(queryset, self.request)
            serializer = SalaryGradeSerializer(page, many=True)
            data = paginator.get_paginated_response(serializer.data)
            self.log_action(
                request=self.request,
                action='READ',
                model_name='SalaryGrade',
                record_id='All'
            )
            return data

        except Exception:
            raise

    @transaction.atomic
    def create_salary_grade(self):
        try:
            company_id = self.request.data.get("company")
            if not company_id:
                raise ValidationError("Company ID is required")
            PrivateUserData.can_action(self.request, company_id)
            serializer = SalaryGradeCreateSerializer(data=self.request.data)
            serializer.is_valid(raise_exception=True)
            salary_grade = serializer.save()
            self.log_action(
                request=self.request,
                action='CREATE',
                model_name='SalaryGrade',
                record_id=salary_grade.pk,
                changes=serializer.data
            )
            return SalaryGradeSerializer(salary_grade).data
        except Exception:
            raise

    @transaction.atomic
    def update_salary_grade(self, salary_grade_id):
        try:
            salary_grade = get_object_or_404(SalaryGrade, pk=salary_grade_id)
            PrivateUserData.can_action(self.request, salary_grade.company_id)
            serializer = SalaryGradeUpdateSerializer(salary_grade, data=self.request.data, partial=True)
            serializer.is_valid(raise_exception=True)
            updated_salary_grade = serializer.save()
            self.log_action(
                request=self.request,
                action='UPDATE',
                model_name='SalaryGrade',
                record_id=updated_salary_grade.pk,
                changes=serializer.data
            )
            return SalaryGradeSerializer(updated_salary_grade).data
        except Exception:
            raise

    @transaction.atomic
    def clone_salary_grade(self, salary_grade_id):
        """Copy a grade, optionally into another company; any field in the body overrides the source."""
        try:
            source = get_object_or_404(SalaryGrade, pk=salary_grade_id)
            PrivateUserData.can_action(self.request, source.company_id)

            max_name_length = SalaryGrade._meta.get_field('grade_name').max_length
            data = {
                'company': source.company_id,
                'grade_name': f"{source.grade_name} (Copy)"[:max_name_length],
                'min_salary': source.min_salary,
                'max_salary': source.max_salary,
                'description': source.description,
                'is_active': source.is_active,
            }
            data.update(self.request.data.items())
            if str(data['company']) != str(source.company_id):
                PrivateUserData.can_action(self.request, data['company'])

            serializer = SalaryGradeCreateSerializer(data=data)
            serializer.is_valid(raise_exception=True)
            salary_grade = serializer.save()
            self.log_action(
                request=self.request,
                action='CREATE',
                model_name='SalaryGrade',
                record_id=salary_grade.pk,
                changes={'cloned_from': source.pk, **serializer.data}
            )
            return SalaryGradeSerializer(salary_grade).data
        except Exception:
            raise

    @transaction.atomic
    def delete_salary_grade(self, salary_grade_id):
        try:
            salary_grade = get_object_or_404(SalaryGrade, pk=salary_grade_id)
            PrivateUserData.can_action(self.request, salary_grade.company_id)
            salary_grade.delete()
            self.log_action(
                request=self.request,
                action='DELETE',
                model_name='SalaryGrade',
                record_id=salary_grade_id
            )
            return {"detail": "Salary grade deleted successfully."}
        except Exception:
            raise