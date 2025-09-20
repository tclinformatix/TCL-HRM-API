from celery import shared_task
from .models import EmployeeBasicInformation, EmployeeResignation, CompanyTermination
from django_celery_beat.models import PeriodicTask
import logging

logger = logging.getLogger(__name__)

@shared_task
def update_employee_termination_status(employee_id, termination_type, termination_id):
    task_name = f"{termination_type}_status_update_{termination_id}_{employee_id}"
    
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
        
        # Delete the periodic task since it's completed and no longer needed
        try:
            task = PeriodicTask.objects.filter(name=task_name)
            if task.exists():
                task.delete()
                logger.info(f"Deleted completed termination task: {task_name}")
        except Exception as task_delete_error:
            logger.warning(f"Failed to delete completed task {task_name}: {str(task_delete_error)}")
            # Don't fail the main task if task deletion fails
        
        logger.info(f"Successfully updated employee {employee_id} status to inactive and cleaned up task")
        return True
        
    except EmployeeBasicInformation.DoesNotExist:
        logger.error(f"Employee {employee_id} not found")
        # Delete the task since employee doesn't exist
        try:
            PeriodicTask.objects.filter(name=task_name).delete()
        except:
            pass
        return False
        
    except (EmployeeResignation.DoesNotExist, CompanyTermination.DoesNotExist):
        logger.error(f"Termination record not found or not approved: {termination_type} {termination_id}")
        # Delete the task since termination doesn't exist or isn't approved
        try:
            PeriodicTask.objects.filter(name=task_name).delete()
        except:
            pass
        return False
        
    except Exception as e:
        logger.error(f"Error updating employee termination status: {str(e)}")
        # Keep the task for potential retry - don't delete on unexpected errors
        return False