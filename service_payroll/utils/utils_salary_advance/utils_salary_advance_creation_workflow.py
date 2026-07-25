import logging
from rest_framework.response import Response
from rest_framework import status
from ...serializers import (SalaryAdvanceSerializer)
from ...models import (SalaryAdvance,PayPeriod)
from system_manager.utils.private_user_data import PrivateUserData
from business_company.models import Company
from business_company.serializers import CompanyListSerializer
from django.utils import timezone
import io,os
from datetime import datetime
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4, landscape
from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
from reportlab.lib.units import inch
from reportlab.platypus import SimpleDocTemplate, Table, TableStyle, Paragraph, Spacer, Image
from system_manager.utils.numbered_canvas import NumberedCanvas
from django.http import HttpResponse
from system_manager.utils.metadata_builder import MetadataBuilder
from signatory_bridge.client import ERPSignatoryClient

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
            instance = serializer.save()
            # Deliberately not caught here: a failed ERP push means this
            # advance has no approval chain at all, which is worse than
            # failing the request — letting it propagate up through the
            # view's transaction.atomic() rolls back the SalaryAdvance
            # created above, and the view's own exception handler turns it
            # into a clean {"error": ...} response.
            self._push_erp_signatory(instance.id)
            # Re-serialize after the ERP push so signatory_details/
            # signatory_history (which query ERP) reflect the approval chain
            # that now actually exists, instead of the pre-push empty state.
            return SalaryAdvanceSerializer(instance, context={'request': self.request}).data
        else:
            return serializer.errors

    def create_employee_salary_advance_request(self):
        data = self.request.data
        data['employee'] = self.request.user.username
        serializer = SalaryAdvanceSerializer(data=data,context={'request': self.request,'all_false':True})
        if serializer.is_valid():
            instance = serializer.save()
            self._push_erp_signatory(instance.id)
            return SalaryAdvanceSerializer(instance, context={'request': self.request,'all_false':True}).data
        else:
            return serializer.errors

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

        if salary_advance.status != 'PENDING':
            # Already resolved (e.g. the requester is themselves the
            # top-level signatory) — nothing to route.
            return

        employee = salary_advance.employee
        company = employee.employee_company
        if not company:
            raise ValueError(
                f"Cannot route salary advance {salary_advance_id} to ERP signatory engine: "
                f"employee {employee.employee_id} has no company."
            )

        # HRM resolves *who* the current line manager(s) / department head(s)
        # are (the one thing the engine can't compute itself — no reporting-
        # hierarchy data on the ERP side); whether they're actually used as a
        # layer is entirely the engine's call
        # (allow_line_manager_first_signatory / allow_department_head_first_signatory).
        line_managers = salary_advance._get_line_managers(employee) or []
        department_heads = salary_advance._get_department_heads(employee) or []
        line_manager_ids = [m.employee_id for m in line_managers if m.pk != employee.pk]
        department_head_ids = [h.employee_id for h in department_heads if h.pk != employee.pk]

        # company_id/status/payload create-or-update the HRMTaskSnapshot on
        # ERP's side synchronously as part of this same call — no dependency
        # on the async hrm_task outbox push having landed first.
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
                return {'error': 'Cannot update, as not in pending status'}
            serializer = SalaryAdvanceSerializer(instance=instance,data=data, partial=True,context={'request': self.request,'all_false':True})
            if serializer.is_valid():
                serializer.save()
                return dict(serializer.data)  
            else:
                return {'error': serializer.errors}      
        except SalaryAdvance.DoesNotExist:
            return {'error': 'Salary Advance not found'}
        except Exception as e:
            return {'error': f'Error updating salary advance: {str(e)}'}
        
    def update_salary_advance_request(self, salary_advance_pk):
        try:
            data = self.request.data
            instance = SalaryAdvance.objects.get(pk=salary_advance_pk)
            if instance.status != 'PENDING':
                return {'error': 'Cannot update, as not in pending status'}
            serializer = SalaryAdvanceSerializer(instance=instance,data=data, partial=True,context={'request': self.request})
            if serializer.is_valid():
                serializer.save()
                return dict(serializer.data)  
            else:
                return {'error': serializer.errors}      
        except SalaryAdvance.DoesNotExist:
            return {'error': 'Salary Advance not found'}
        except Exception as e:
            return {'error': f'Error updating salary advance: {str(e)}'}
        
    def delete_salary_advance_request(self,salary_advance_pk):
        try:
            instance = SalaryAdvance.objects.get(pk=salary_advance_pk)
            if instance.status != 'PENDING':
                return {'error':'Cannot cancel, as not in pending status'}
            instance.delete()
            return {'id':f'id:{salary_advance_pk} deleted'}
        except Exception as e:
            return {'error':f'Error deleting salary advance: {str(e)}'}