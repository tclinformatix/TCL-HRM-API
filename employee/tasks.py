from celery import shared_task
from .models import (EmployeeBasicInformation, EmployeeResignation, CompanyTermination, EmployeeWorkingLocationTransferSignatoryLayer, 
                     EmployeeWorkingLocationTransferSignatoryApprovalLayer,
                     EmployeeWorkingLocationTransferRequest)
from business_company.models import CompanyLocation
from django_celery_beat.models import PeriodicTask
import logging
from notification.utils.service import notification_service

logger = logging.getLogger(__name__)

@shared_task
def update_employee_working_location(transfer_request_id,employee_id,final_working_location_id):
    try:
        employee = EmployeeBasicInformation.objects.get(employee_id=employee_id)
        new_working_location = CompanyLocation.objects.get(pk=final_working_location_id)
        transfer_request = EmployeeWorkingLocationTransferRequest.objects.get(pk=transfer_request_id)
        employee.employee_working_location = new_working_location
        employee.save()
        transfer_request.transfer_applied = True
        transfer_request.save()

        #notify employee
        link = notification_service.generate_link(f'employees/employee-working-location-transfer?id={transfer_request.pk}')
        notification = notification_service.create_notification(title=f"Your Working Location has been Transferred",description=f"Your Working Location has been transferred to {new_working_location.name}. Welcome to {new_working_location.name}",
                                                            link=link,company=employee.employee_company)
        notification_service.send_to_user(notification,employee.employee_id)

        #notify all signatories
        all_action_taker = EmployeeWorkingLocationTransferSignatoryApprovalLayer.get_all_action_taken_employees(transfer_request)
        notification = notification_service.create_notification(title=f"Employee Working Location Transferred",description=f"Employee, {employee.employee_full_name()}({employee.employee_id}) has been transferred to {new_working_location.name}.",
                                                            link=link,company=employee.employee_company)
        for _ in all_action_taker:
            notification_service.send_to_user(notification,_.employee_id)

        #notify one who initiated the request
        initiator = transfer_request.initiated_by
        notification_service.send_to_user(notification,initiator.employee_id)


    except EmployeeBasicInformation.DoesNotExist:
        logger.error(f'No Employee Found with this employee_id:{employee_id}')
        return {'error':f'No Employee Found with this employee_id:{employee_id}'}
    except CompanyLocation.DoesNotExist:
        logger.error(f'No Location found wiht this id:{final_working_location_id}')
        return {'error':f'No Location found wiht this id:{final_working_location_id}'}
    except Exception as e:
        logger.error(f'Error:{e}')
        return {'error':f'Error: {e}'}
    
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
        employee.employee_resigned_date = resignation.last_working_day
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
        employee.employee_termination_date= termination.last_working_day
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
