from datetime import timedelta

from celery import shared_task
from .models import EmployeeBasicInformation, EmployeeResignation, CompanyTermination, EmployeeWorkingLocationTransferRequest
from django_celery_beat.models import PeriodicTask
import logging
from notification.utils.service import notification_service

logger = logging.getLogger(__name__)


def _exit_date_after(last_working_day):
    """The exit date to store for an exit whose last working day is ``last_working_day``.

    An exit date is the first day gone, so it is the day after. A missing last working
    day falls back to today, the same day the signatory handler schedules the task for.
    """
    from django.utils import timezone

    return (last_working_day or timezone.localdate()) + timedelta(days=1)


@shared_task
def apply_employee_working_location_transfer(transfer_request_id):
    from django.db import transaction
    from employee.utils.utils_employee_working_location_transfer.utils_signatory_handler import EmployeeWorkingLocationTransferSignatoryHandler

    with transaction.atomic():
        transfer_request = (
            EmployeeWorkingLocationTransferRequest.objects
            .select_for_update(of=('self',))
            .select_related('employee', 'employee__employee_company', 'transferred_location', 'initiated_by')
            .filter(pk=transfer_request_id)
            .first()
        )
        if not transfer_request:
            logger.error(f'No Employee Working Location Transfer Request found with this id:{transfer_request_id}')
            return False

        PeriodicTask.objects.filter(
            name=EmployeeWorkingLocationTransferSignatoryHandler._transfer_task_name(transfer_request)
        ).delete()

        if transfer_request.status != 'Approved' or transfer_request.transfer_applied:
            logger.info(
                f'Employee Working Location Transfer Request {transfer_request_id} is {transfer_request.status} '
                f'(applied={transfer_request.transfer_applied}), skipping location update'
            )
            return False

        employee = EmployeeBasicInformation.objects.select_for_update().get(pk=transfer_request.employee_id)
        employee.employee_working_location_id = transfer_request.transferred_location_id
        employee.save(update_fields=['employee_working_location'])
        transfer_request.transfer_applied = True
        transfer_request.save(update_fields=['transfer_applied'])

    new_location = transfer_request.transferred_location
    try:
        notification = notification_service.create_notification(
            title="Your Working Location has been Transferred",
            description=f"Your Working Location has been transferred to {new_location.name}. Welcome to {new_location.name}",
            link=EmployeeWorkingLocationTransferSignatoryHandler._request_link(transfer_request),
            company=employee.employee_company,
        )
        notification_service.send_to_user(notification, employee.employee_id)
        initiator = transfer_request.initiated_by
        if initiator and initiator.pk != employee.pk:
            notification = notification_service.create_notification(
                title="Employee Working Location Transferred",
                description=f"Employee, {employee.employee_full_name()}({employee.employee_id}) has been transferred to {new_location.name}.",
                link=EmployeeWorkingLocationTransferSignatoryHandler._management_link(transfer_request),
                company=employee.employee_company,
            )
            notification_service.send_to_user(notification, initiator.employee_id)
    except Exception:
        logger.exception(f'Working location transfer {transfer_request_id} applied, but its notification failed')

    logger.info(f'Employee {employee.employee_id} moved to location {new_location.pk} from transfer request {transfer_request_id}')
    return True

@shared_task
def apply_employee_resignation(resignation_id):
    from django.db import transaction
    from employee.utils.utils_employee_resignation.utils_signatory_handler import EmployeeResignationSignatoryHandler
    from employee.models import EmployeeStatusChangeAudit
    from employee.serializer.employee_serializer.employee_basic_information_serializer import EXIT_STATUS_DATE_FIELDS

    with transaction.atomic():
        resignation = (
            EmployeeResignation.objects
            .select_for_update(of=('self',))
            .select_related('employee')
            .filter(pk=resignation_id)
            .first()
        )
        if not resignation:
            logger.error(f'No Employee Resignation found with this id:{resignation_id}')
            return False

        PeriodicTask.objects.filter(
            name=EmployeeResignationSignatoryHandler._resignation_task_name(resignation)
        ).delete()

        if resignation.status != 'approved':
            logger.info(f'Employee Resignation {resignation_id} is {resignation.status}, skipping status update')
            return False

        employee = EmployeeBasicInformation.objects.select_for_update().get(pk=resignation.employee_id)
        old_status = employee.employee_status
        old_date_field = EXIT_STATUS_DATE_FIELDS.get(old_status)
        old_status_date = getattr(employee, old_date_field, None) if old_date_field else None

        employee.employee_status = 'Resigned'
        employee.employee_resigned_date = _exit_date_after(resignation.last_working_day)
        employee.save(update_fields=['employee_status', 'employee_resigned_date'])

        if old_status != employee.employee_status:
            EmployeeStatusChangeAudit.objects.create(
                employee=employee,
                old_status=old_status,
                new_status=employee.employee_status,
                old_status_date=old_status_date,
                new_status_date=employee.employee_resigned_date,
                changed_by_name='System',
            )

    logger.info(f'Employee {employee.employee_id} marked as Resigned from resignation {resignation_id}')
    return True

@shared_task
def apply_employee_termination(termination_id):
    from django.db import transaction
    from employee.utils.utils_employee_termination.utils_signatory_handler import EmployeeTerminationSignatoryHandler
    from employee.models import EmployeeStatusChangeAudit
    from employee.serializer.employee_serializer.employee_basic_information_serializer import EXIT_STATUS_DATE_FIELDS

    with transaction.atomic():
        termination = (
            CompanyTermination.objects
            .select_for_update(of=('self',))
            .select_related('employee')
            .filter(pk=termination_id)
            .first()
        )
        if not termination:
            logger.error(f'No Employee Termination found with this id:{termination_id}')
            return False

        PeriodicTask.objects.filter(
            name=EmployeeTerminationSignatoryHandler._termination_task_name(termination)
        ).delete()

        if termination.status != 'approved':
            logger.info(f'Employee Termination {termination_id} is {termination.status}, skipping status update')
            return False

        employee = EmployeeBasicInformation.objects.select_for_update().get(pk=termination.employee_id)
        old_status = employee.employee_status
        old_date_field = EXIT_STATUS_DATE_FIELDS.get(old_status)
        old_status_date = getattr(employee, old_date_field, None) if old_date_field else None

        employee.employee_status = 'Terminated'
        employee.employee_termination_date = _exit_date_after(termination.last_working_day)
        employee.save(update_fields=['employee_status', 'employee_termination_date'])

        if old_status != employee.employee_status:
            EmployeeStatusChangeAudit.objects.create(
                employee=employee,
                old_status=old_status,
                new_status=employee.employee_status,
                old_status_date=old_status_date,
                new_status_date=employee.employee_termination_date,
                changed_by_name='System',
            )

    logger.info(f'Employee {employee.employee_id} marked as Termination from termination {termination_id}')
    return True
