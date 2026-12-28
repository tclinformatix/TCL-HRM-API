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
from employee.models import EmployeeBasicInformation

logger = logging.getLogger(__name__)

class SalaryAdvanceUtils:

    def __init__(self,request):
        self.request = request
        self.companies,self.locations = PrivateUserData._get_user_company_and_location(self.request)

    def get_user_allowed_data(self,request):
        return PrivateUserData._get_user_company_and_location(request)
    
    def fetch_employee_utils(self):
        builder = MetadataBuilder(self.request)
        static = self.request.query_params.get("static","false")
        pay_period = self.request.query_params.get("pay_period")
        if static == "true":
            builder.add_choices("status",SalaryAdvance.STATUS_CHOICES)
            builder.add_serializer("companies",self.companies,CompanyListSerializer)
        if pay_period == "true":
            builder.add_pay_period(all=False, employee_id=self.request.user.username)

        return builder.build()

    @transaction.atomic
    def create_salary_advance_request(self):
        data = self.request.data
        employee = EmployeeBasicInformation.objects.select_related('employee_company').get(employee_id=self.request.data.get('employee'))
        PrivateUserData.can_action(self.request,employee.employee_company.pk)
        # Salary Advance Management: HR may adjust the employee's loan installments.
        serializer = SalaryAdvanceSerializer(data=data,context={'request': self.request,
                                                                'allow_loan_adjustments': True})
        if serializer.is_valid():
            instance = serializer.save(created_by_id=self.request.user.username)
            return SalaryAdvanceSerializer(instance, context={'request': self.request}).data
        else:
            raise ValidationError(serializer.errors)

    def create_employee_salary_advance_request(self):
        data = self.request.data
        data['employee'] = self.request.user.username
        employee = EmployeeBasicInformation.objects.select_related('employee_company').get(employee_id=data.get('employee'))
        PrivateUserData.can_action(self.request,employee.employee_company.pk)
        serializer = SalaryAdvanceSerializer(data=data,context={'request': self.request,'all_false':True})
        if serializer.is_valid():
            instance = serializer.save(created_by_id=self.request.user.username)
            return SalaryAdvanceSerializer(instance, context={'request': self.request,'all_false':True}).data
        else:
            raise ValidationError(serializer.errors)

    def _assert_own(self, instance):
        """Self-service acts on the signed-in employee's requests only; HR uses management."""
        if instance.employee.employee_id != self.request.user.username:
            raise ValidationError('Permission Denied')

    @transaction.atomic
    def submit(self,salary_advance_id,all_false=False,own_only=False):
        # Locked: a second submit must wait, or it would archive the chain this one creates.
        salary_advance = SalaryAdvance.objects.select_for_update(of=('self',)).select_related(
            'employee', 'employee__employee_company'
        ).get(pk=salary_advance_id)
        PrivateUserData.can_action(self.request,salary_advance.employee.employee_company.pk)
        if own_only:
            self._assert_own(salary_advance)
        if salary_advance.status != 'DRAFT':
            raise ValidationError("Only draft status can be submitted")
        self._assert_within_headroom(salary_advance)
        self._push_erp_signatory(salary_advance.pk)
        return SalaryAdvanceSerializer(salary_advance, context={'request': self.request,'all_false':all_false}).data

    @staticmethod
    def _assert_within_headroom(salary_advance):
        """A draft may have been saved days ago; the salary it is measured against moves."""
        from .utils_advance_headroom import AdvanceHeadroom

        if salary_advance.recovery_installments != 1:
            raise ValidationError(
                "This draft was raised with instalments. Salary advances are now repaid in "
                "full from one pay period — edit and save it before submitting."
            )
        refusal = AdvanceHeadroom(
            salary_advance.employee, salary_advance.recovery_start_period,
            exclude_pk=salary_advance.pk,
        ).refusal(salary_advance.advance_amount)
        if refusal:
            raise ValidationError({'advance_amount': [refusal]})

    def _push_erp_signatory(self, salary_advance_id):
        salary_advance = SalaryAdvance.objects.select_related(
            'employee', 'employee__employee_company'
        ).get(pk=salary_advance_id)

        if salary_advance.status != 'DRAFT':
            return

        employee = salary_advance.employee
        company = employee.employee_company
        if not company:
            raise ValueError(
                f"Cannot route salary advance {salary_advance_id} to ERP signatory engine: "
                f"employee {employee.employee_id} has no company."
            )
        salary_advance.status = 'PENDING'
        salary_advance.save(update_fields=['status'])

        line_managers = salary_advance._get_line_managers(employee) or []
        department_heads = salary_advance._get_department_heads(employee) or []
        project_managers = salary_advance._get_project_managers(employee) or []
        line_manager_ids = [m.employee_id for m in line_managers if m.pk != employee.pk]
        department_head_ids = [h.employee_id for h in department_heads if h.pk != employee.pk]
        project_manager_ids = [p.employee_id for p in project_managers if p.pk != employee.pk]
        ERPSignatoryClient().create_approvals(
            replace_stale=True,
            task_type='salary_advance',
            hrm_object_id=salary_advance.pk,
            company_id=company.id,
            submitter_employee_id=employee.employee_id,
            line_manager_employee_ids=line_manager_ids,
            department_head_employee_ids=department_head_ids,
            project_manager_employee_ids=project_manager_ids,
            status='pending',
            payload={
                'advance_amount': str(salary_advance.advance_amount),
                'reason': salary_advance.reason,
            },
        )

    def update_employee_salary_advance_request(self, salary_advance_pk):
        try:
            data = self.request.data
            instance = SalaryAdvance.objects.select_related('employee','employee__employee_company').get(pk=salary_advance_pk)
            PrivateUserData.can_action(self.request,instance.employee.employee_company.pk)
            self._assert_own(instance)
            if instance.status != 'DRAFT':
                raise ValidationError("Cannot update, as not in draft status")    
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
            instance = SalaryAdvance.objects.select_related('employee','employee__employee_company').get(pk=salary_advance_pk)
            PrivateUserData.can_action(self.request,instance.employee.employee_company.pk)
            if instance.status != 'DRAFT':
                raise ValidationError("Cannot update, as not in draft status")    
            serializer = SalaryAdvanceSerializer(instance=instance,data=data, partial=True,
                                                 context={'request': self.request,
                                                          'allow_loan_adjustments': True})
            if serializer.is_valid():
                serializer.save(updated_by_id=self.request.user.username)
                return dict(serializer.data)  
            else:
                raise ValidationError(serializer.errors)    
        except Exception as e:
            raise ValidationError(f"Error: {flatten_error(e)}")
        
    def delete_salary_advance_request(self,salary_advance_pk,own_only=False):
        try:
            instance = SalaryAdvance.objects.select_related('employee','employee__employee_company').get(pk=salary_advance_pk)
            PrivateUserData.can_action(self.request,instance.employee.employee_company.pk)
            if own_only:
                self._assert_own(instance)
            if instance.status != 'DRAFT':
                raise ValidationError("Cannot delete, as not in draft status")    
            with transaction.atomic():
                # An emergency record this draft was raised for reopens (see the
                # emergency record's pre_delete hook on SalaryAdvance).
                instance.delete()
            return {'id':f'id:{salary_advance_pk} deleted'}
        except Exception as e:
            raise ValidationError(f"Error: {flatten_error(e)}")