from celery import shared_task
from .models import EmployeeBasicInformation, EmployeeResignation, CompanyTermination
import logging

logger = logging.getLogger(__name__)

@shared_task
def update_employee_termination_status(employee_id, termination_type, termination_id):

    try:
        employee = EmployeeBasicInformation.objects.get(employee_id=employee_id)
        
        # Verify the termination is still valid
        if termination_type == 'resignation':
            termination = EmployeeResignation.objects.get(id=termination_id, status='approved')
        elif termination_type == 'company_termination':
            termination = CompanyTermination.objects.get(id=termination_id, status='approved')
        else:
            logger.error(f"Invalid termination type: {termination_type}")
            return False
        
        # Update employee status
        employee.employee_status = 'Inactive'
        employee.employee_termination_date = termination.last_working_day
        employee.save()
        
        # Update termination status to completed
        termination.status = 'completed'
        termination.save()
        
        logger.info(f"Successfully updated employee {employee_id} status to inactive")
        return True
        
    except Exception as e:
        logger.error(f"Error updating employee termination status: {str(e)}")
        return False