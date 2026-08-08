import logging
from notification.utils.service import notification_service
from signatory_bridge.registry import SignatoryTaskHandler, register_task_handler

logger = logging.getLogger(__name__)


class AttendanceRegularizationSignatoryHandler(SignatoryTaskHandler):

    def _get_regularization(self, hrm_object_id):
        from attendance.models import AttendanceRegularizationRequest
        return AttendanceRegularizationRequest.objects.select_related('employee', 'employee__employee_company').filter(
            pk=hrm_object_id
        ).first()

    def on_layer_advanced(self, hrm_object_id, pending_approvers, payload):
        regularization_req = self._get_regularization(hrm_object_id)
        if not regularization_req:
            return
        link = notification_service.generate_link(
            f''
        )
        if regularization_req.status == 'rejected':
            regularization_req.status = 'pending'
            regularization_req.save(update_fields=['status'])
            
        for approver in pending_approvers:
            notification = notification_service.create_notification(
                title="Approval Required for Attendance Regularization Request",
                link=link,
                description=(
                    f"Employee, {regularization_req.employee.employee_full_name()}"
                    f"({regularization_req.employee.employee_id}), has a regularization request "
                    f"on: {regularization_req.date}"
                ),
                company=regularization_req.employee.employee_company,
            )
            notification_service.send_to_user(notification, approver.get('employee_id'))

    def on_approved(self, hrm_object_id, payload):
        regularization_req = self._get_regularization(hrm_object_id)
        if not regularization_req or regularization_req.status == 'approved':
            return

        regularization_req.status = 'approved'
        regularization_req.save(update_fields=['status'])

        link = notification_service.generate_link(
            f''
        )
        notification = notification_service.create_notification(
            title="Regularization Request Approved",
            description=f"Your regularization request on {regularization_req.date} has been approved.",
            link=link,
            company=regularization_req.employee.employee_company,
        )
        notification_service.send_to_user(notification, regularization_req.employee.employee_id)


    def on_rejected(self, hrm_object_id, payload):
        regularization_req = self._get_regularization(hrm_object_id)
        if not regularization_req or regularization_req.status == 'rejected':
            return

        regularization_req.status = 'rejected'
        regularization_req.save(update_fields=['status'])

        link = notification_service.generate_link(
            f''
        )
        notification = notification_service.create_notification(
            title="Regularization Request Rejected",
            description=f"Your regularization request on {regularization_req.date} has been rejected.",
            link=link,
            company=regularization_req.employee.employee_company,
        )
        notification_service.send_to_user(notification, regularization_req.employee.employee_id)

    def update_attendance_record(self,regularization_request):
        ...


def register():
    register_task_handler('attendance_regularization_request', AttendanceRegularizationSignatoryHandler())
