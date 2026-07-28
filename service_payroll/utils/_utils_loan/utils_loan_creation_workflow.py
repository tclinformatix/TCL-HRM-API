from employee.models import (EmployeeBasicInformation)
from rest_framework.response import Response
from rest_framework import status
from ...serializers import (EmployeeLoanSerializer)
from ...models import (EmployeeLoan)
from notification.utils.service import notification_service
from system_manager.utils.private_user_data import PrivateUserData
from business_company.serializers import CompanyListSerializer
from system_manager.utils.metadata_builder import MetadataBuilder
from signatory_bridge.client import ERPSignatoryClient
from django.db import transaction
from rest_framework.exceptions import ValidationError

class LoanUtils:

    def __init__(self,request):
        self.request = request
    
    def utils(self):
        builder = MetadataBuilder(self.request)

        static = self.request.query_params.get("static","false")
        employee = self.request.query_params.get("employee","false")
        pay_period = self.request.query_params.get("pay_period","false")
        loan_type = self.request.query_params.get("loan_type","false")

        if static == "true":
            companies,locations = PrivateUserData._get_user_company_and_location(self.request)
            builder.add_choices("status",EmployeeLoan.STATUS_CHOICES)
            builder.add_serializer("companies",companies,CompanyListSerializer)
        if employee == "true":
            builder.add_employee()
        if pay_period == "true":
            builder.add_pay_period()
        if loan_type == "true":
            builder.add_loan_type()

        return builder.build()

    def create_loan_request(self):
        data = self.request.data
        serializer = EmployeeLoanSerializer(data=data,context={'request': self.request})
        if serializer.is_valid():
            instance = serializer.save(created_by_id=self.request.user.username)
            return EmployeeLoanSerializer(instance,context={'request': self.request}).data
        else:
            raise ValidationError(serializer.errors)

    def create_employee_loan_request(self):
        data = self.request.data
        data['employee'] = self.request.user.username
        serializer = EmployeeLoanSerializer(data=data,context={'request': self.request,'all_false':True})
        if serializer.is_valid():
            instance = serializer.save(created_by_id=self.request.user.username)
            return EmployeeLoanSerializer(instance,context={'request': self.request,'all_false':True}).data
        else:
            raise ValidationError(serializer.errors)

    def submit(self,loan_id,all_false=False):
        instance = EmployeeLoan.objects.get(pk=loan_id)
        if instance.status != 'DRAFT':
            raise ValidationError('Only draft status can be submitted')
        transaction.on_commit(
            lambda: self._push_erp_signatory(instance.pk)
        )
        return EmployeeLoanSerializer(instance,context={'request': self.request,'all_false':all_false}).data

    def _push_erp_signatory(self, employee_loan_id):
        employee_loan = EmployeeLoan.objects.select_related(
            'employee', 'employee__employee_company'
        ).get(pk=employee_loan_id)

        if employee_loan.status != 'DRAFT':
            return

        employee_loan.status = 'PENDING'
        employee_loan.save(update_fields=['status'])

        employee = employee_loan.employee
        company = employee.employee_company
        if not company:
            raise ValueError(
                f"Cannot route employee loan {employee_loan_id} to ERP signatory engine: "
                f"employee {employee.employee_id} has no company."
            )

        line_managers = employee_loan._get_line_managers(employee) or []
        department_heads = employee_loan._get_department_heads(employee) or []
        line_manager_ids = [m.employee_id for m in line_managers if m.pk != employee.pk]
        department_head_ids = [h.employee_id for h in department_heads if h.pk != employee.pk]
        ERPSignatoryClient().create_approvals(
            task_type='employee_loan',
            hrm_object_id=employee_loan.pk,
            company_id=company.id,
            submitter_employee_id=employee.employee_id,
            line_manager_employee_ids=line_manager_ids,
            department_head_employee_ids=department_head_ids,
            status='pending',
            payload={
                'loan_amount': str(employee_loan.loan_amount)
            },
        )
       
    def update_employee_loan_request(self, loan_pk):
        try:
            data = self.request.data
            data['employee'] = self.request.user.username
            instance = EmployeeLoan.objects.get(pk=loan_pk)
            if instance.status != 'DRAFT':
                raise ValidationError('Cannot update, as not in draft status')
            serializer = EmployeeLoanSerializer(instance=instance,data=data, partial=True,context={'request':self.request,'all_false':True})
            if serializer.is_valid():
                serializer.save(updated_by_id=self.request.user.username)
                return dict(serializer.data)  
            else:
                raise ValidationError(serializer.errors)
        except Exception as e:
            raise ValidationError(f'Error updating employee loan: {str(e)}')
        
    def update_loan_request(self, loan_pk):
        try:
            data = self.request.data
            instance = EmployeeLoan.objects.get(pk=loan_pk)
            if instance.status != 'DRAFT':
                raise ValidationError('Cannot update, as not in draft status')
            serializer = EmployeeLoanSerializer(instance=instance,data=data, partial=True,context={'request':self.request})
            if serializer.is_valid():
                serializer.save(updated_by_id=self.request.user.username)
                return dict(serializer.data)  
            else:
                raise ValidationError(serializer.errors)  
        except Exception as e:
           raise ValidationError(f'Error updating loan: {str(e)}')
        
    def delete_loan_request(self,loan_pk):
        try:
            instance = EmployeeLoan.objects.get(pk=loan_pk)
            if instance.status != 'DRAFT':
                raise ValidationError('Cannot delete, as not in draft status')
            instance.delete()
            return {'id':f'id:{loan_pk} deleted'}
        except Exception as e:
            raise ValidationError(f'Error deleting loan: {str(e)}')