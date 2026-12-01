import logging

from django.db import transaction
from django.utils import timezone

from notification.utils.service import notification_service
from signatory_bridge.registry import SignatoryTaskHandler, register_task_handler
from signatory_bridge.status_sync import ERP_CANCELLED, ERP_PAID, register_status_sync

logger = logging.getLogger(__name__)

TASK_TYPE = 'payroll_payment_collection'


class PayrollPaymentCollectionSignatoryHandler(SignatoryTaskHandler):

    #: A request ERP may approve: awaiting a decision, or rejected at a layer and re-decided.
    APPROVABLE_STATUSES = ('PENDING', 'REJECTED')
    #: A request ERP may reject: awaiting a decision, or approved but not yet paid out.
    REJECTABLE_STATUSES = ('PENDING', 'APPROVED')
    #: The employee has been paid. The guards used to be a single ``== 'APPROVED'`` /
    #: ``== 'REJECTED'`` check, so a late approval regressed a PAID request to APPROVED —
    #: offering mark-as-paid a second time — and a late rejection relabelled money already
    #: handed over as REJECTED, which also freed the one-live-request-per-run constraint.
    MONEY_MOVED_STATUSES = ('PAID',)

    def _get_payroll_payment_collection(self, hrm_object_id, lock=False):
        from ...models import PayrollPaymentCollection
        queryset = PayrollPaymentCollection.objects.select_related(
            'employee', 'employee__employee_company',
        )
        if lock:
            queryset = queryset.select_for_update(of=('self',))
        return queryset.filter(pk=hrm_object_id).first()

    @staticmethod
    def _links(collection):
        # The admin list where approvers and payroll staff act on requests, and the
        # employee's own view. Both were empty strings, so every notification this handler
        # sent opened nothing.
        company_id = collection.employee.employee_company_id
        admin = notification_service.generate_link(
            f'salary/employee-early-payouts/{collection.pk}?company={company_id}'
        )
        own = notification_service.generate_link(
            f'salary/my-early-payouts/{collection.pk}?company={company_id}'
        )
        return admin, own

    def on_layer_advanced(self, hrm_object_id, pending_approvers, payload):
        collection = self._get_payroll_payment_collection(hrm_object_id)
        if not collection:
            return
        if collection.status == 'REJECTED':
            # A fresh round after a rejection: the request is back in front of approvers.
            collection.status = 'PENDING'
            collection.save(update_fields=['status'])

        admin_link, _ = self._links(collection)
        employee = collection.employee
        for approver in pending_approvers:
            def send(approver=approver):
                notification = notification_service.create_notification(
                    title="Approval Required for Payroll Payment Collection",
                    link=admin_link,
                    description=(
                        f"Employee, {employee.employee_full_name()}"
                        f"({employee.employee_id}), has a payroll payment collection "
                        f"request of amount: {collection.amount}"
                    ),
                    company=employee.employee_company,
                )
                notification_service.send_to_user(notification, approver.get('employee_id'))
            self.notify_safely(f'{TASK_TYPE}:{hrm_object_id} approver', send)

    def on_approved(self, hrm_object_id, payload):
        with transaction.atomic():
            collection = self._get_payroll_payment_collection(hrm_object_id, lock=True)
            if not collection:
                return
            if collection.status not in self.APPROVABLE_STATUSES:
                if collection.status != 'APPROVED':
                    self.refuse(TASK_TYPE, hrm_object_id, 'approval', collection.status)
                return

            collection.status = 'APPROVED'
            collection.approved_at = timezone.now()
            # `.get()` here raised DoesNotExist for an actor HRM does not know — an ERP
            # override by someone with no employee row — and failed the approval after the
            # status had already been saved on its own.
            collection.approved_by = self.actor_employee(payload)
            collection.save(update_fields=['status', 'approved_at', 'approved_by'])

        self.notify_safely(f'{TASK_TYPE}:{hrm_object_id} approved',
                           lambda: self._notify_decision(collection, approved=True))

    def on_rejected(self, hrm_object_id, payload):
        with transaction.atomic():
            collection = self._get_payroll_payment_collection(hrm_object_id, lock=True)
            if not collection:
                return
            if collection.status in self.MONEY_MOVED_STATUSES:
                self.refuse(TASK_TYPE, hrm_object_id, 'rejection', collection.status,
                            "The collection has been paid out; it cannot be rejected.")
                return
            if collection.status == 'CANCELLED':
                self.refuse(TASK_TYPE, hrm_object_id, 'rejection', collection.status,
                            "The salary was already paid through payroll; the request is "
                            "closed.")
                return
            if collection.status not in self.REJECTABLE_STATUSES:
                # Already REJECTED, or DRAFT — nothing to decide.
                return

            update_fields = ['status']
            if collection.status == 'APPROVED':
                # The approval no longer stands, so neither should the record of who gave it.
                collection.approved_at = None
                collection.approved_by = None
                update_fields += ['approved_at', 'approved_by']
            collection.status = 'REJECTED'
            collection.save(update_fields=update_fields)

        self.notify_safely(f'{TASK_TYPE}:{hrm_object_id} rejected',
                           lambda: self._notify_decision(collection, approved=False))

    def _notify_decision(self, collection, approved):
        employee = collection.employee
        company = employee.employee_company
        word = 'Approved' if approved else 'Rejected'
        admin_link, own_link = self._links(collection)

        if approved:
            description = (
                f"Your payroll payment collection of amount {collection.amount} has been approved."
            )
        else:
            description = (
                f"Payroll Payment Collection for employee, {employee.employee_full_name()}"
                f"({employee.employee_id}) has been rejected."
            )
        notification = notification_service.create_notification(
            title=f"Payroll Payment Collection {word}",
            description=description,
            link=own_link,
            company=company,
        )
        notification_service.send_to_user(notification, employee.employee_id)

        if collection.created_by_id and collection.created_by_id != employee.pk:
            notification = notification_service.create_notification(
                title=f"Payroll Payment Collection {word}",
                description=(
                    f"Payroll Payment Collection of Amount {collection.amount} has been {word} "
                    f"for the Employee: {employee.employee_full_name()}({employee.employee_id})."
                ),
                link=admin_link,
                company=company,
            )
            notification_service.send_to_user(notification, collection.created_by.employee_id)


def register():
    from ...models import PayrollPaymentCollection

    register_task_handler(TASK_TYPE, PayrollPaymentCollectionSignatoryHandler())
    register_status_sync(
        TASK_TYPE, PayrollPaymentCollection,
        {
            'DRAFT': 'draft',
            'PENDING': 'pending',
            'APPROVED': 'approved',
            'REJECTED': 'rejected',
            'PAID': ERP_PAID,
            'CANCELLED': ERP_CANCELLED,
        },
        company_getter=lambda collection: collection.employee.employee_company_id,
    )
