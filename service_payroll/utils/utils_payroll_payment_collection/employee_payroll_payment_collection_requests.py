import logging
from django.db import transaction
from django.db.models import Q
from django.utils import timezone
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
from service_payroll.utils.utils_payroll.payroll_location import payroll_location_q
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


class EmployeePayrollPaymentCollectionRequestUtils(AuditLogMixin):
    """HR / admin flow: create and manage payroll payment collection requests on
    behalf of employees. Mirrors ``MyPayrollPaymentCollectionRequestUtils`` but
    scoped by company instead of the current user."""

    def __init__(self, request):
        self.request = request
        self.companies,self.locations = PrivateUserData._get_user_company_and_location(self.request)

    def _require_company_id(self):
        company_id = self.request.query_params.get('company_id')
        if not company_id:
            raise ValidationError("Company ID is required.")
        PrivateUserData.can_action(self.request, company_id)
        return company_id

    def _get_target_employee(self, employee_id, company_id):
        employee = EmployeeBasicInformation.objects.select_related('employee_company').filter(
            employee_id=employee_id, employee_company__id=company_id
        ).first()
        if not employee:
            raise ValidationError(
                f"No employee found with the ID: {employee_id} in the selected company."
            )
        return employee

    def _get_instance(self, pk):
        instance = PayrollPaymentCollection.objects.select_related(
            'employee', 'employee__employee_company', 'payroll_run', 'payroll_run__pay_period'
        ).filter(pk=pk).first()
        if not instance:
            raise ValidationError(f"No payment collection request found with id: {pk}")
        PrivateUserData.can_action(self.request, instance.employee.employee_company.pk)
        return instance

    def _current_actor(self):
        return EmployeeBasicInformation.objects.filter(
            employee_id=self.request.user.username
        ).first()

    def utils(self):
        builder = MetadataBuilder(self.request)

        static = self.request.query_params.get('static', "false")
        payroll_run = self.request.query_params.get('payroll_run', "false")
        employee = self.request.query_params.get('employee', "false")

        if static == "true":
            builder.add_serializer("companies", self.companies, CompanyListSerializer)
            builder.add_choices("status", PayrollPaymentCollection.STATUS_CHOICES)
        if payroll_run == "true":
            builder.add_payroll_run(status=['APPROVED'])
        if employee == "true":
            builder.add_employee_in_payroll_run()

        return builder.build()

    def fetch_payroll_payment_collection_requests(self):
        company_id = self._require_company_id()
        PrivateUserData.can_action(self.request,company_id)
        queryset = PayrollPaymentCollection.objects.select_related(
            'employee', 'payroll_run', 'payroll_run__pay_period'
        ).filter(
            payroll_location_q(self.locations),
            employee__employee_company__id=company_id,
        )

        payroll_run_id = self.request.query_params.get('payroll_run_id')
        employee_id = self.request.query_params.get('employee_id')
        status = self.request.query_params.get('status')
        search = self.request.query_params.get('search')

        if payroll_run_id:
            queryset = queryset.filter(payroll_run__id=payroll_run_id)
        if employee_id:
            queryset = queryset.filter(employee__employee_id=employee_id)
        if status:
            queryset = queryset.filter(status=status)
        if search:
            name_fields = (
                'employee__employee_first_name',
                'employee__employee_middle_name',
                'employee__employee_last_name',
            )
            queryset = NameSearch.annotate(queryset, name_fields=name_fields)
            queryset = queryset.filter(
                NameSearch.build_q(search) |
                Q(employee__employee_id__icontains=search) |
                Q(payroll_run__run_name__icontains=search) |
                Q(payroll_run__pay_period__period_name__icontains=search) |
                Q(status__icontains=search)
            )

        queryset = queryset.order_by('-created_at')

        paginator = Pagination()
        page = paginator.paginate_queryset(queryset, self.request)
        serializer = PayrollPaymentCollectionListSerializer(
            page, many=True, context={'request': self.request}
        )
        data = paginator.get_paginated_response(serializer.data)

        self.log_action(
            request=self.request,
            action='READ',
            model_name='PayrollPaymentCollection',
            record_id='all',
        )
        return data

    def fetch_payroll_payment_collection_request(self, pk):
        instance = self._get_instance(pk)
        self.log_action(
            request=self.request,
            action='READ',
            model_name='PayrollPaymentCollection',
            record_id=str(pk),
        )
        return PayrollPaymentCollectionDetailSerializer(
            instance, context={'request': self.request, 'all_false': False}
        ).data

    @transaction.atomic
    def create_payroll_payment_collection_request(self):
        company_id = self.request.data.get('company_id')
        employee_id = self.request.data.get('employee') or self.request.data.get('employee_id')
        if not employee_id:
            raise ValidationError({'employee': 'Employee ID is required.'})
        employee = self._get_target_employee(employee_id, company_id)

        actor = self._current_actor() or employee

        serializer = PayrollPaymentCollectionCreateSerializer(
            data=self.request.data,
            context={'request': self.request, 'employee': employee},
        )
        serializer.is_valid(raise_exception=True)
        instance = serializer.save(
            created_by=actor,
            updated_by=actor,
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
        instance = self._get_instance(pk)
        if instance.status != 'DRAFT':
            raise ValidationError("Cannot update, as not in draft status")

        serializer = PayrollPaymentCollectionUpdateSerializer(
            instance=instance, data=self.request.data, partial=True,
            context={'request': self.request},
        )
        serializer.is_valid(raise_exception=True)
        serializer.save(updated_by=self._current_actor() or instance.employee)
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
        instance = self._get_instance(pk)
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
        instance = self._get_instance(pk)
        if instance.status != 'DRAFT':
            raise ValidationError("Only draft status can be submitted")

        record = instance.payroll_record()
        if not record:
            raise ValidationError("No payroll record found for this payroll run.")
        if record.is_paid:
            raise ValidationError("This payroll has already been paid; nothing to collect.")
        from service_payroll.utils.utils_payroll.utils_payroll_hold import PayrollHoldUtils
        if record.employee_id in PayrollHoldUtils.active_hold_employee_ids(record.payroll_run):
            raise ValidationError(
                "This salary is on hold, so it cannot be collected until HR releases it.")

        # Re-snapshot the amount from the payroll record at submit time: what is still
        # owed, which is the whole net salary unless part of it has already been paid.
        instance.amount = record.outstanding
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

    def mark_as_paid(self, pk):
        """Pay out an approved payment collection request.

        Deliberately a thin guard around ``PayrollUtils.mark_as_paid`` called
        with this one employee, rather than a second implementation of the
        same thing. That method already pays an arbitrary subset of a run -
        it posts the ERP disbursement voucher *before* anything is marked
        paid, flips the linked overtime and bonus records, mirrors onto
        ``PayrollRecordSystemGenerated``, back-fills the employee's
        ``PaymentMethod``, settles the bank advice and moves the run to PAID
        once everybody in it has been paid. Reimplementing any of that here
        would mean two code paths that have to be kept in agreement about how
        money leaves the business, and they would not stay in agreement.

        So the only thing this adds is *when* it may happen: the request has
        to have cleared its own ERP signatory chain, and there has to be an
        unpaid payroll record left to pay.
        """
        from service_payroll.utils.utils_payroll.utils_payroll import PayrollUtils

        instance = self._get_instance(pk)

        if instance.status != 'APPROVED':
            raise ValidationError(
                "This payment collection request has not been approved yet, so the "
                "payroll cannot be paid against it."
            )

        payroll_run = instance.payroll_run
        if payroll_run.status != 'APPROVED':
            raise ValidationError(
                "Payroll run must be approved before marking as paid."
            )

        record = instance.payroll_record()
        if not record:
            raise ValidationError("No payroll record found for this payroll run.")
        if record.is_paid:
            raise ValidationError("This payroll has already been paid; nothing to collect.")

        payment_date = self.request.data.get('payment_date') or timezone.localdate()
        send_emails = self.request.data.get('send_emails', True)

        # The same body the payroll run's mark-as-paid endpoint takes: method,
        # the bank or cash account behind it, cheque details and per-employee
        # overrides. Omitted entirely means the company's Payroll Disbursement
        # Settings decide. `erp_bank_account_id` at the top level is the older
        # shape, still accepted so an unmigrated client does not silently pay
        # out of the wrong account.
        disbursement = self.request.data.get('disbursement')
        if disbursement is None and self.request.data.get('erp_bank_account_id'):
            disbursement = {
                'method': 'BANK',
                'erp_bank_account_id': self.request.data.get('erp_bank_account_id'),
            }

        from service_payroll.utils.utils_payroll_payment_collection.resolution import (
            paying_request,
        )
        # This request is paid by its own flow below, not closed as "paid elsewhere".
        with paying_request(instance.pk):
            PayrollUtils(self.request).mark_as_paid(
                self.request, payroll_run, [instance.employee.employee_id],
                payment_date, send_emails, disbursement=disbursement,
            )
        instance.status = 'PAID'
        instance.save(update_fields=['status'])

        # The per-PayrollRecord audit rows are written inside the call above.
        # This one records that a collection request is what triggered it.
        self.log_action(
            request=self.request,
            action='UPDATE',
            model_name='PayrollPaymentCollection',
            record_id=str(pk),
            changes={
                'action': 'MARK_AS_PAID',
                'payment_date': str(payment_date),
                'employee_id': instance.employee.employee_id,
                'employee_full_name': instance.employee.employee_full_name(),
                'amount': str(instance.amount),
                'payroll_run': payroll_run.run_name,
            },
        )

        instance.refresh_from_db()
        return PayrollPaymentCollectionDetailSerializer(
            instance, context={'request': self.request, 'all_false': True}
        ).data

    def download_application(self, pk, template_id=None):
        instance = self._get_instance(pk)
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
        instance = self._get_instance(pk)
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
