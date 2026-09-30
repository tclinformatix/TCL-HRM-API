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
from ...models import EmployeeAllowance
from ...serializers import EmployeeAllowanceListSerializer,EmployeeAllowanceDetailSerializer,EmployeeAllowanceCreateSerializer,EmployeeAllowanceUpdateSerializer


class EmployeeBenefitsUtils(AuditLogMixin):

    def __init__(self,request):
        self.request = request
        self.companies,self.locations = PrivateUserData._get_user_company_and_location(self.request)

    def utils(self):
        builder = MetadataBuilder(self.request)
        static = self.request.query_params.get("static","false")
        employee = self.request.query_params.get("employee","false")
        allowance_type = self.request.query_params.get("allowance_type","false")

        if static == "true":
            builder.add_serializer("companies",self.companies,CompanyListSerializer)
        if employee == "true":
            builder.add_employee(status=['Active'])
        if allowance_type == "true":
            builder.add_allowance_type()
        return builder.build()

    def _base_queryset(self):
        return EmployeeAllowance.objects.select_related('employee','allowance_type').filter(
            employee__employee_working_location__in=self.locations
        )

    def _get_employee_allowance(self,pk,lock=False):
        queryset = EmployeeAllowance.objects.select_related('employee','allowance_type')
        if lock:
            queryset = queryset.select_for_update(of=('self',))
        employee_allowance = get_object_or_404(queryset,pk=pk)
        PrivateUserData.can_action(
            self.request,
            employee_allowance.employee.employee_company_id,
            employee_allowance.employee.employee_working_location_id
        )
        return employee_allowance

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
            allowance_type_id = self.request.query_params.get("allowance_type_id")

            if not company_id:
                raise ValidationError("Company ID is required")
            PrivateUserData.can_action(self.request,company_id)

            queryset = self._base_queryset().filter(
                employee__employee_company__id=company_id
            ).order_by('-created_at')

            if allowance_type_id:
                queryset = queryset.filter(allowance_type__id=allowance_type_id)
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
                    Q(allowance_type__allowance_name__icontains=search)|
                    Q(allowance_type__allowance_code__icontains=search)
                )

            paginator = Pagination()
            page = paginator.paginate_queryset(queryset, self.request)
            serializer = EmployeeAllowanceListSerializer(page, many=True)
            data = paginator.get_paginated_response(serializer.data)
            self.log_action(
                request=self.request,
                action='READ',
                model_name='EmployeeAllowance',
                record_id='all'
            )
            return data
        except Exception:
            raise

    def details(self,pk):
        try:
            return EmployeeAllowanceDetailSerializer(self._get_employee_allowance(pk)).data
        except Exception:
            raise

    @transaction.atomic
    def create(self):
        try:
            serializer = EmployeeAllowanceCreateSerializer(data=self.request.data)
            serializer.is_valid(raise_exception=True)
            self._check_employee_access(serializer.validated_data['employee'])
            employee_allowance = serializer.save()
            data = EmployeeAllowanceDetailSerializer(employee_allowance).data
            self.log_action(
                request=self.request,
                action='CREATE',
                model_name='EmployeeAllowance',
                record_id=employee_allowance.pk,
                changes=data
            )
            return data
        except Exception:
            raise

    @transaction.atomic
    def update(self,pk):
        try:
            employee_allowance = self._get_employee_allowance(pk,lock=True)
            old_data = EmployeeAllowanceDetailSerializer(employee_allowance).data
            serializer = EmployeeAllowanceUpdateSerializer(employee_allowance,data=self.request.data,partial=True)
            serializer.is_valid(raise_exception=True)
            if not serializer.validated_data:
                raise ValidationError("No valid fields provided for update.")
            employee_allowance = serializer.save()
            new_data = EmployeeAllowanceDetailSerializer(employee_allowance).data
            self.log_action(
                request=self.request,
                action='UPDATE',
                model_name='EmployeeAllowance',
                record_id=pk,
                changes=self._get_changes(old_data,new_data)
            )
            return new_data
        except Exception:
            raise

    @transaction.atomic
    def delete(self,pk):
        try:
            employee_allowance = self._get_employee_allowance(pk,lock=True)
            employee_allowance_data = EmployeeAllowanceDetailSerializer(employee_allowance).data
            employee_allowance.delete()
            self.log_action(
                request=self.request,
                action='DELETE',
                model_name='EmployeeAllowance',
                record_id=pk,
                changes=employee_allowance_data
            )
            return {'success':"Deleted Successfully"}
        except Exception:
            raise

    @transaction.atomic
    def bulk_create(self):
        """All-or-nothing create from a JSON list under `allowances`."""
        try:
            allowances_data = self.request.data.get('allowances',[])
            if not isinstance(allowances_data,list) or not allowances_data:
                raise ValidationError("allowances must be a non-empty list")

            serializers_ = []
            errors = []
            for index,allowance_data in enumerate(allowances_data):
                serializer = EmployeeAllowanceCreateSerializer(data=allowance_data)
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

            created = [EmployeeAllowanceDetailSerializer(serializer.save()).data for serializer in serializers_]
            self.log_action(
                request=self.request,
                action='CREATE',
                model_name='EmployeeAllowance',
                record_id='bulk',
                changes={
                    'action':'bulk_create_allowances',
                    'count':len(created),
                    'allowances':created
                }
            )
            return {
                'message':f'Successfully created {len(created)} allowances',
                'allowances':created
            }
        except Exception:
            raise
