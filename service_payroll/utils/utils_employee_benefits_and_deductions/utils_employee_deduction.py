from system_manager.utils.private_user_data import PrivateUserData
from system_manager.utils.metadata_builder import MetadataBuilder
from system_manager.utils.pagination import Pagination
from system_manager.utils.name_search import NameSearch
from system_manager.utils.error_handler import flatten_error
from rest_framework.exceptions import ValidationError
from system_manager.utils.audit_log import AuditLogMixin
from business_company.serializers import CompanyListSerializer
from business_company.models import Company
from django.db import transaction
from django.db.models import Q
from django.shortcuts import get_object_or_404
from ...models import EmployeeDeduction
from ...serializers import EmployeeDeductionListSerializer,EmployeeDeductionDetailSerializer,EmployeeDeductionCreateSerializer,EmployeeDeductionUpdateSerializer


class EmployeeDeductionsUtils(AuditLogMixin):

    def __init__(self,request):
        self.request = request
        self.companies,self.locations = PrivateUserData._get_user_company_and_location(self.request)

    def utils(self):
        builder = MetadataBuilder(self.request)
        static = self.request.query_params.get("static","false")
        employee = self.request.query_params.get("employee","false")
        deduction_type = self.request.query_params.get("deduction_type","false")

        if static == "true":
            builder.add_serializer("companies",self.companies,CompanyListSerializer)
        if employee == "true":
            builder.add_employee(status=['Active'])
        if deduction_type == "true":
            builder.add_deduction_type()
        return builder.build()

    def _base_queryset(self):
        return EmployeeDeduction.objects.select_related('employee','deduction_type').filter(
            employee__employee_working_location__in=self.locations
        )

    def _get_employee_deduction(self,pk,lock=False):
        queryset = EmployeeDeduction.objects.select_related('employee','deduction_type')
        if lock:
            queryset = queryset.select_for_update(of=('self',))
        employee_deduction = get_object_or_404(queryset,pk=pk)
        PrivateUserData.can_action(
            self.request,
            employee_deduction.employee.employee_company_id,
            employee_deduction.employee.employee_working_location_id
        )
        return employee_deduction

    def _get_company(self,company_id):
        if not company_id:
            raise ValidationError("Company ID is required")
        PrivateUserData.can_action(self.request,company_id)
        return get_object_or_404(Company,pk=company_id)

    def _check_employee_access(self,employee):
        PrivateUserData.can_action(
            self.request,
            employee.employee_company_id,
            employee.employee_working_location_id,
            message=f"You do not have permission for employee '{employee.employee_id}'"
        )

    def fetch_all(self):
        try:
            company_id = self.request.query_params.get("company_id")
            search = self.request.query_params.get("search")
            deduction_type_id = self.request.query_params.get("deduction_type_id")

            if not company_id:
                raise ValidationError("Company ID is required")
            PrivateUserData.can_action(self.request,company_id)

            queryset = self._base_queryset().filter(
                employee__employee_company__id=company_id
            ).order_by('-created_at')

            if deduction_type_id:
                queryset = queryset.filter(deduction_type__id=deduction_type_id)
            if search:
                queryset = NameSearch.annotate(
                    queryset,
                    name_fields=(
                        'employee__employee_first_name',
                        'employee__employee_middle_name',
                        'employee__employee_last_name',
                    ),
                )
                queryset = queryset.filter(
                    NameSearch.build_q(search)|
                    Q(employee__employee_id__icontains=search)|
                    Q(deduction_type__deduction_name__icontains=search)|
                    Q(deduction_type__deduction_code__icontains=search)
                )

            paginator = Pagination()
            page = paginator.paginate_queryset(queryset, self.request)
            serializer = EmployeeDeductionListSerializer(page, many=True)
            data = paginator.get_paginated_response(serializer.data)
            self.log_action(
                request=self.request,
                action='READ',
                model_name='EmployeeDeduction',
                record_id='all'
            )
            return data
        except Exception:
            raise

    def details(self,pk):
        try:
            return EmployeeDeductionDetailSerializer(self._get_employee_deduction(pk)).data
        except Exception:
            raise

    @transaction.atomic
    def create(self):
        try:
            serializer = EmployeeDeductionCreateSerializer(data=self.request.data)
            serializer.is_valid(raise_exception=True)
            self._check_employee_access(serializer.validated_data['employee'])
            employee_deduction = serializer.save()
            data = EmployeeDeductionDetailSerializer(employee_deduction).data
            self.log_action(
                request=self.request,
                action='CREATE',
                model_name='EmployeeDeduction',
                record_id=employee_deduction.pk,
                changes=data
            )
            return data
        except Exception:
            raise

    @transaction.atomic
    def update(self,pk):
        try:
            employee_deduction = self._get_employee_deduction(pk,lock=True)
            old_data = EmployeeDeductionDetailSerializer(employee_deduction).data
            serializer = EmployeeDeductionUpdateSerializer(employee_deduction,data=self.request.data,partial=True)
            serializer.is_valid(raise_exception=True)
            if not serializer.validated_data:
                raise ValidationError("No valid fields provided for update.")
            employee_deduction = serializer.save()
            new_data = EmployeeDeductionDetailSerializer(employee_deduction).data
            self.log_action(
                request=self.request,
                action='UPDATE',
                model_name='EmployeeDeduction',
                record_id=pk,
                changes=self._get_changes(old_data,new_data)
            )
            return new_data
        except Exception:
            raise

    @transaction.atomic
    def delete(self,pk):
        try:
            employee_deduction = self._get_employee_deduction(pk,lock=True)
            employee_deduction_data = EmployeeDeductionDetailSerializer(employee_deduction).data
            employee_deduction.delete()
            self.log_action(
                request=self.request,
                action='DELETE',
                model_name='EmployeeDeduction',
                record_id=pk,
                changes=employee_deduction_data
            )
            return {'success':"Deleted Successfully"}
        except Exception:
            raise

    @transaction.atomic
    def bulk_create(self):
        """All-or-nothing create from a JSON list under `deductions`."""
        try:
            deductions_data = self.request.data.get('deductions',[])
            if not isinstance(deductions_data,list) or not deductions_data:
                raise ValidationError("deductions must be a non-empty list")

            serializers_ = []
            errors = []
            for index,deduction_data in enumerate(deductions_data):
                serializer = EmployeeDeductionCreateSerializer(data=deduction_data)
                if not serializer.is_valid():
                    errors.append({'index':index,'errors':serializer.errors})
                    continue
                try:
                    self._check_employee_access(serializer.validated_data['employee'])
                except ValidationError as e:
                    errors.append({'index':index,'errors':flatten_error(e)})
                    continue
                serializers_.append(serializer)

            if errors:
                raise ValidationError({'details':errors})

            created = [EmployeeDeductionDetailSerializer(serializer.save()).data for serializer in serializers_]
            self.log_action(
                request=self.request,
                action='CREATE',
                model_name='EmployeeDeduction',
                record_id='bulk',
                changes={
                    'action':'bulk_create_deductions',
                    'count':len(created),
                    'deductions':created
                }
            )
            return {
                'message':f'Successfully created {len(created)} deductions',
                'deductions':created
            }
        except Exception:
            raise
