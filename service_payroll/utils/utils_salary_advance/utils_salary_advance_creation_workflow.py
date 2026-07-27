import logging
from ...serializers import (SalaryAdvanceSerializer)
from ...models import (SalaryAdvance)
from system_manager.utils.private_user_data import PrivateUserData
from business_company.serializers import CompanyListSerializer
from system_manager.utils.metadata_builder import MetadataBuilder
from rest_framework.exceptions import ValidationError
from signatory_bridge.client import ERPSignatoryClient
from system_manager.utils.error_handler import flatten_error
from django.db import transaction

logger = logging.getLogger(__name__)

class SalaryAdvanceUtils:

    def __init__(self,request):
        self.request = request

    def get_user_allowed_data(self,request):
        return PrivateUserData._get_user_company_and_location(request)
    
    def fetch_employee_utils(self):
        builder = MetadataBuilder(self.request)
        static = self.request.query_params.get("static","false")
        pay_period = self.request.query_params.get("pay_period")
        if static == "true":
            companies = PrivateUserData._get_user_company_and_location(self.request)[0]
            builder.add_choices("status",SalaryAdvance.STATUS_CHOICES)
            builder.add_serializer("companies",companies,CompanyListSerializer)
        if pay_period == "true":
            builder.add_pay_period(all=False)

        return builder.build()

    def create_salary_advance_request(self):
        data = self.request.data
        serializer = SalaryAdvanceSerializer(data=data,context={'request': self.request})
        if serializer.is_valid():
            instance = serializer.save(created_by_id=self.request.user.username)
            transaction.on_commit(
                lambda: self._push_erp_signatory(instance.id)
            )
            return SalaryAdvanceSerializer(instance, context={'request': self.request}).data
        else:
            raise ValidationError(serializer.errors)

    def create_employee_salary_advance_request(self):
        data = self.request.data
        data['employee'] = self.request.user.username
        serializer = SalaryAdvanceSerializer(data=data,context={'request': self.request,'all_false':True})
        if serializer.is_valid():
            instance = serializer.save(created_by_id=self.request.user.username)
            transaction.on_commit(
                lambda: self._push_erp_signatory(instance.id)
            )
            return SalaryAdvanceSerializer(instance, context={'request': self.request,'all_false':True}).data
        else:
            raise ValidationError(serializer.errors)

    def _push_erp_signatory(self, salary_advance_id):
        """
        Create this salary advance's approval chain in ERP's signatory
        engine, which is the sole authority for approve/reject/override
        decisions from here on (see the generic /api/signatory/ endpoints in
        signatory_bridge.views) — no local SalaryAdvanceSignatoryApprovalLayer
        rows are created or consulted anywhere in this flow anymore.

        Raises on failure (does not swallow) — a salary advance that fails to
        get an ERP approval chain must not silently exist in 'PENDING' with
        no way to ever be approved; the caller lets this abort the creation
        transaction instead.
        """
        salary_advance = SalaryAdvance.objects.select_related(
            'employee', 'employee__employee_company'
        ).get(pk=salary_advance_id)
        print(salary_advance)

        if salary_advance.status != 'PENDING':
            return

        employee = salary_advance.employee
        company = employee.employee_company
        if not company:
            raise ValueError(
                f"Cannot route salary advance {salary_advance_id} to ERP signatory engine: "
                f"employee {employee.employee_id} has no company."
            )
        line_managers = salary_advance._get_line_managers(employee) or []
        department_heads = salary_advance._get_department_heads(employee) or []
        line_manager_ids = [m.employee_id for m in line_managers if m.pk != employee.pk]
        department_head_ids = [h.employee_id for h in department_heads if h.pk != employee.pk]
        ERPSignatoryClient().create_approvals(
            task_type='salary_advance',
            hrm_object_id=salary_advance.pk,
            company_id=company.id,
            submitter_employee_id=employee.employee_id,
            line_manager_employee_ids=line_manager_ids,
            department_head_employee_ids=department_head_ids,
            status='pending',
            payload={
                'advance_amount': str(salary_advance.advance_amount),
                'reason': salary_advance.reason,
            },
        )

    def update_employee_salary_advance_request(self, salary_advance_pk):
        try:
            data = self.request.data
            data['employee'] = self.request.user.username
            instance = SalaryAdvance.objects.get(pk=salary_advance_pk)
            if instance.status != 'PENDING':
                raise ValidationError("Cannot update, as not in pending status")    
            serializer = SalaryAdvanceSerializer(instance=instance,data=data, partial=True,context={'request': self.request,'all_false':True})
            if serializer.is_valid():
                serializer.save(updated_by_id=self.request.user.username)
                return dict(serializer.data)  
            else:
                raise ValidationError(serializer.errors)    
        except Exception as e:
            raise ValidationError(f"Error: {flatten_error(e)}")
        
    def update_salary_advance_request(self, salary_advance_pk):
        try:
            data = self.request.data
            instance = SalaryAdvance.objects.get(pk=salary_advance_pk)
            if instance.status != 'PENDING':
                raise ValidationError("Cannot update, as not in pending status")    
            serializer = SalaryAdvanceSerializer(instance=instance,data=data, partial=True,context={'request': self.request})
            if serializer.is_valid():
                serializer.save(updated_by_id=self.request.user.username)
                return dict(serializer.data)  
            else:
                raise ValidationError(serializer.errors)    
        except Exception as e:
            raise ValidationError(f"Error: {flatten_error(e)}")
        
    def delete_salary_advance_request(self,salary_advance_pk):
        try:
            instance = SalaryAdvance.objects.get(pk=salary_advance_pk)
            if instance.status != 'PENDING':
                raise ValidationError("Cannot update, as not in pending status")    
            instance.delete()
            return {'id':f'id:{salary_advance_pk} deleted'}
        except Exception as e:
            raise ValidationError(f"Error: {flatten_error(e)}")