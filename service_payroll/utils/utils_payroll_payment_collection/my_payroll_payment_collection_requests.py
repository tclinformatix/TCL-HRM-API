import logging
from django.db import transaction
from django.db.models import Q
from rest_framework.exceptions import ValidationError

from business_company.serializers import CompanyListSerializer
from employee.models import EmployeeBasicInformation
from signatory_bridge.client import ERPSignatoryClient
from system_manager.utils.audit_log import AuditLogMixin
from system_manager.utils.error_handler import flatten_error
from system_manager.utils.metadata_builder import MetadataBuilder
from system_manager.utils.name_search import NameSearch
from system_manager.utils.pagination import Pagination
from system_manager.utils.private_user_data import PrivateUserData

from service_payroll.models import ApplicationTemplate, PayrollPaymentCollection
from service_payroll.utils.application_templates.download import (
    application_template_options,
    build_application_pdf_response,
)
from service_payroll.serializers import (
    PayrollPaymentCollectionCreateSerializer,
    PayrollPaymentCollectionDetailSerializer,
    PayrollPaymentCollectionListSerializer,
    PayrollPaymentCollectionUpdateSerializer,
)

logger = logging.getLogger(__name__)

SIGNATORY_TASK_TYPE = 'payroll_payment_collection'
APPLICATION_MODULE = ApplicationTemplate.MODULE_PAYROLL_PAYMENT_COLLECTION


class MyPayrollPaymentCollectionRequestUtils(AuditLogMixin):

    def __init__(self, request):
        self.request = request
    def _current_employee(self):
        try:
            return EmployeeBasicInformation.objects.select_related('employee_company').get(
                employee_id=self.request.user.username
            )
        except EmployeeBasicInformation.DoesNotExist:
            raise ValidationError(f"No employee found with the ID: {self.request.user.username}")

    def _get_own_instance(self, pk):
        instance = PayrollPaymentCollection.objects.select_related(
            'employee', 'employee__employee_company', 'payroll_run', 'payroll_run__pay_period'
        ).filter(pk=pk).first()
        if not instance:
            raise ValidationError(f"No payment collection request found with id: {pk}")
        if instance.employee.employee_id != self.request.user.username:
            raise ValidationError("You can only act on your own payment collection requests.")
        PrivateUserData.can_action(self.request, instance.employee.employee_company.pk)
        return instance

    def utils(self):
        builder = MetadataBuilder(self.request)

        static = self.request.query_params.get('static', "false")
        payroll_run = self.request.query_params.get('payroll_run', "false")

        if static == "true":
            companies, locations = PrivateUserData._get_user_company_and_location(self.request)
            builder.add_serializer("companies", companies, CompanyListSerializer)
            builder.add_choices("status", PayrollPaymentCollection.STATUS_CHOICES)
        if payroll_run == "true":
            builder.add_employee_approved_payroll_runs()

        return builder.build()


    def fetch_payroll_payment_collection_requests(self):
        employee = self._current_employee()
        PrivateUserData.can_action(self.request, employee.employee_company.pk)
        employee_id = self.request.user.username
        queryset = PayrollPaymentCollection.objects.select_related(
            'employee', 'payroll_run', 'payroll_run__pay_period'
        ).filter(employee__employee_id=employee_id)

        payroll_run_id = self.request.query_params.get('payroll_run_id')
        status = self.request.query_params.get('status')
        search = self.request.query_params.get('search')

        if payroll_run_id:
            queryset = queryset.filter(payroll_run__id=payroll_run_id)
        if status:
            queryset = queryset.filter(status=status)
        if search:
            queryset = queryset.filter(
                Q(payroll_run__run_name__icontains=search) |
                Q(payroll_run__pay_period__period_name__icontains=search) |
                Q(status__icontains=search)
            )

        queryset = queryset.order_by('-created_at')

        paginator = Pagination()
        page = paginator.paginate_queryset(queryset, self.request)
        serializer = PayrollPaymentCollectionListSerializer(page, many=True, context={'request': self.request})
        data = paginator.get_paginated_response(serializer.data)

        self.log_action(
            request=self.request,
            action='READ',
            model_name='PayrollPaymentCollection',
            record_id='all',
        )
        return data

    def fetch_payroll_payment_collection_request(self, pk):
        instance = self._get_own_instance(pk)
        self.log_action(
            request=self.request,
            action='READ',
            model_name='PayrollPaymentCollection',
            record_id=str(pk),
        )
        return PayrollPaymentCollectionDetailSerializer(
            instance, context={'request': self.request, 'all_false': True}
        ).data

    @transaction.atomic
    def create_payroll_payment_collection_request(self):
        employee = self._current_employee()
        PrivateUserData.can_action(self.request, employee.employee_company.pk)

        serializer = PayrollPaymentCollectionCreateSerializer(
            data=self.request.data, context={'request': self.request}
        )
        serializer.is_valid(raise_exception=True)
        instance = serializer.save(
            created_by=employee,
            updated_by=employee,
        )
        self.log_action(
            request=self.request,
            action='CREATE',
            model_name='PayrollPaymentCollection',
            record_id=str(instance.pk),
        )
        return PayrollPaymentCollectionDetailSerializer(
            instance, context={'request': self.request, 'all_false': True}
        ).data

    @transaction.atomic
    def update_payroll_payment_collection_request(self, pk):
        instance = self._get_own_instance(pk)
        if instance.status != 'DRAFT':
            raise ValidationError("Cannot update, as not in draft status")

        serializer = PayrollPaymentCollectionUpdateSerializer(
            instance=instance, data=self.request.data, partial=True,
            context={'request': self.request},
        )
        serializer.is_valid(raise_exception=True)
        serializer.save(updated_by=instance.employee)
        self.log_action(
            request=self.request,
            action='UPDATE',
            model_name='PayrollPaymentCollection',
            record_id=str(pk),
        )
        return PayrollPaymentCollectionDetailSerializer(
            instance, context={'request': self.request, 'all_false': True}
        ).data

    @transaction.atomic
    def delete_payroll_payment_collection_request(self, pk):
        instance = self._get_own_instance(pk)
        if instance.status != 'DRAFT':
            raise ValidationError("Cannot delete, as not in draft status")
        instance.delete()
        self.log_action(
            request=self.request,
            action='DELETE',
            model_name='PayrollPaymentCollection',
            record_id=str(pk),
        )
        return {'id': f'id:{pk} deleted'}

    @transaction.atomic
    def submit(self, pk):
        instance = self._get_own_instance(pk)
        if instance.status != 'DRAFT':
            raise ValidationError("Only draft status can be submitted")

        record = instance.payroll_record()
        if not record:
            raise ValidationError("No payroll record found for this payroll run.")
        if record.is_paid:
            raise ValidationError("This payroll has already been paid; nothing to collect.")

        # Re-snapshot the amount from the payroll record at submit time.
        instance.amount = record.net_salary
        instance.status = 'PENDING'
        instance.save(update_fields=['amount', 'status'])

        self._push_erp_signatory(instance)

        instance.refresh_from_db()
        self.log_action(
            request=self.request,
            action='UPDATE',
            model_name='PayrollPaymentCollection',
            record_id=str(pk),
        )
        return PayrollPaymentCollectionDetailSerializer(
            instance, context={'request': self.request, 'all_false': True}
        ).data

    def download_application(self, pk, template_id=None):
        instance = self._get_own_instance(pk)
        if instance.status != 'APPROVED':
            raise ValidationError(
                "The application document is available only once your request is fully approved."
            )
        self.log_action(
            request=self.request,
            action='READ',
            model_name='PayrollPaymentCollection',
            record_id=str(pk),
        )
        return build_application_pdf_response(
            self.request, instance, APPLICATION_MODULE, template_id
        )

    def application_template_options(self, pk):
        instance = self._get_own_instance(pk)
        return application_template_options(
            instance.employee.employee_company, APPLICATION_MODULE
        )

    def _push_erp_signatory(self, instance):
        employee = instance.employee
        company = employee.employee_company
        if not company:
            raise ValidationError(
                f"Cannot route payment collection request {instance.pk} to the ERP signatory "
                f"engine: employee {employee.employee_id} has no company."
            )

        client = ERPSignatoryClient()
        payload = {
            'amount': str(instance.amount),
            'payroll_run': instance.payroll_run.run_name,
            'reason': instance.reason,
        }
        try:
            if client.check_existing_layers(SIGNATORY_TASK_TYPE, instance.pk):
                client.reset_approvals(SIGNATORY_TASK_TYPE, instance.pk)
            else:
                line_managers = instance._get_line_managers(employee) or []
                department_heads = instance._get_department_heads(employee) or []
                project_managers = instance._get_project_managers(employee) or []
                client.create_approvals(
                    task_type=SIGNATORY_TASK_TYPE,
                    hrm_object_id=instance.pk,
                    company_id=company.id,
                    submitter_employee_id=employee.employee_id,
                    line_manager_employee_ids=[m.employee_id for m in line_managers if m.pk != employee.pk],
                    department_head_employee_ids=[h.employee_id for h in department_heads if h.pk != employee.pk],
                    project_manager_employee_ids=[p.employee_id for p in project_managers if p.pk != employee.pk],
                    status='pending',
                    payload=payload,
                )
        except Exception as e:
            logger.exception("Failed to push payment collection request %s to ERP signatory", instance.pk)
            raise ValidationError(f"Error routing to signatory engine: {flatten_error(e)}")
