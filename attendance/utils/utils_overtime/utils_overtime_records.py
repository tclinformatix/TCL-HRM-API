from system_manager.utils.private_user_data import PrivateUserData
from system_manager.utils.metadata_builder import MetadataBuilder
from system_manager.utils.pagination import Pagination
from rest_framework.exceptions import ValidationError
from system_manager.utils.audit_log import AuditLogMixin
from service_payroll.models import OvertimeRecord
from business_company.serializers import CompanyListSerializer
from service_payroll.serializers import OvertimeRecordListSerializer,OvertimeRecordSerializer,OvertimeRecordApprovalSerializer
from django.db import transaction
from django.db.models import Q
from django.shortcuts import get_object_or_404
from employee.models import EmployeeBasicInformation
from system_manager.utils.name_search import NameSearch

class OvertimeRecordsUtils(AuditLogMixin):

    def __init__(self,request):
        self.request = request
        self.companies,self.locations = PrivateUserData._get_user_company_and_location(self.request)

    def utils(self):
        builder = MetadataBuilder(self.request)

        static = self.request.query_params.get("static","false")
        overtime_type = self.request.query_params.get("overtime_type","false")
        employee = self.request.query_params.get("employee","false")
        pay_period = self.request.query_params.get("pay_period","false")
        if static == "true":
            builder.add_serializer("companies",self.companies,CompanyListSerializer)
            builder.add_choices("status",OvertimeRecord.STATUS_CHOICES)
        if overtime_type == "true":
            builder.add_overtime_type()
        if employee == "true":
            builder.add_employee(status=['Active'])
        if pay_period == "true":
            builder.add_pay_period()

        return builder.build()

    def fetch_all(self):
        try:
            company_id = self.request.query_params.get("company_id")
            if not company_id:
                raise ValidationError("Company ID is required")
            PrivateUserData.can_action(self.request,company_id)

            overtime_type_id = self.request.query_params.get("overtime_type_id")
            employee_id = self.request.query_params.get("employee_id")
            status = self.request.query_params.get("status")
            search = self.request.query_params.get("search")

            queryset = OvertimeRecord.objects.filter(employee__employee_company__id=company_id,
                                                     employee__employee_working_location__in=self.locations).order_by('-created_at')
            if overtime_type_id:
                queryset = queryset.filter(overtime_type__id=overtime_type_id)
            if employee_id:
                queryset = queryset.filter(employee__employee_id=employee_id)
            if status:
                queryset = queryset.filter(status=status)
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
                    Q(overtime_type__overtime_name__icontains=search)|
                    Q(overtime_type__overtime_code__icontains=search)
                )

            paginator = Pagination()
            page = paginator.paginate_queryset(queryset, self.request)
            serializer = OvertimeRecordListSerializer(page, many=True)
            data = paginator.get_paginated_response(serializer.data)
            self.log_action(
                request=self.request,
                action='READ',
                model_name='OvertimeRecord',
                record_id='all'
            )
            return data
        except Exception:
            raise

    def details(self,pk):
        try:
            overtime_record = get_object_or_404(OvertimeRecord,pk=pk)
            PrivateUserData.can_action(self.request,overtime_record.employee.employee_company.pk)
            return OvertimeRecordSerializer(overtime_record).data
        except Exception:
            raise

    @transaction.atomic
    def create(self):
        try:
            employee = EmployeeBasicInformation.objects.select_related('employee_company').get(employee_id=self.request.data.get('employee'))
            PrivateUserData.can_action(self.request,employee.employee_company.pk)
            serializer = OvertimeRecordSerializer(data=self.request.data)
            serializer.is_valid(raise_exception=True)
            overtime_record = serializer.save()
            self.log_action(
                request=self.request,
                action='CREATE',
                model_name='OvertimeRecord',
                record_id=overtime_record.pk,
                changes=serializer.data
            )
            return OvertimeRecordSerializer(overtime_record).data
        except Exception:
            raise

    @transaction.atomic
    def update(self,pk):
        try:
            overtime_record = get_object_or_404(OvertimeRecord, pk=pk)
            PrivateUserData.can_action(self.request,overtime_record.employee.employee_company.pk)
            if overtime_record.status == 'PAID':
                raise ValidationError("Cannot update paid overtime records.")
            old_data = OvertimeRecordSerializer(overtime_record).data
            serializer = OvertimeRecordSerializer(overtime_record, data=self.request.data)
            serializer.is_valid(raise_exception=True)
            serializer.save()
            new_data = serializer.data
            changes = self._get_changes(old_data, new_data)
            self.log_action(
                request=self.request,
                action='UPDATE',
                model_name='OvertimeRecord',
                record_id=pk,
                changes=changes
            )
            return OvertimeRecordSerializer(overtime_record).data
        except Exception:
            raise

    @transaction.atomic
    def delete(self,pk):
        try:
            overtime_record = get_object_or_404(OvertimeRecord, pk=pk)
            PrivateUserData.can_action(self.request,overtime_record.employee.employee_company.pk)
            if overtime_record.status in ['APPROVED', 'PAID']:
                raise ValidationError("Cannot delete approved or paid overtime records.")
            overtime_record_data = OvertimeRecordSerializer(overtime_record).data
            overtime_record.delete()
            self.log_action(
                request=self.request,
                action='DELETE',
                model_name='OvertimeRecord',
                record_id=pk,
                changes=overtime_record_data
            )
            return {'successful':"Deleted Successfully"}
        except Exception:
            raise

    @transaction.atomic
    def approve_or_reject_record(self,pk):
        try:
            overtime_record = get_object_or_404(OvertimeRecord, pk=pk)
            PrivateUserData.can_action(self.request,overtime_record.employee.employee_company.pk)
            if overtime_record.status != 'PENDING':
                raise ValidationError("Only pending overtime records can be approved/rejected.")
            old_data = OvertimeRecordSerializer(overtime_record).data
            approval_data = self.request.data.copy()
            if hasattr(self.request.user, 'employee_profile') and self.request.user.employee_profile:
                approval_data['approved_by'] = self.request.user.employee_profile.pk
            else:
                approval_data['approved_by'] = None
    
            serializer = OvertimeRecordApprovalSerializer(overtime_record, data=approval_data, partial=True)
            serializer.is_valid(raise_exception=True)
            serializer.save()
            new_data = OvertimeRecordSerializer(overtime_record).data
            changes = self._get_changes(old_data, new_data)
            self.log_action(
                request=self.request,
                action='UPDATE',
                model_name='OvertimeRecord',
                record_id=pk,
                changes=changes
            )
            return OvertimeRecordApprovalSerializer(overtime_record).data
        except Exception:
            raise


