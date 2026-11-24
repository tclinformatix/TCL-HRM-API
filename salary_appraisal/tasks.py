from celery import shared_task
from django.db import transaction
from django.utils import timezone
from decimal import Decimal
from datetime import datetime, timedelta

from .models import SalaryIncrementRequest, SalaryChangeHistory,SalaryAppraisal,CompanySalaryAppraisalSettings
import os
from employee.models import EmployeeBasicInformation
from service_payroll.models import EmployeeSalaryStructure, SalaryStructure
from business_company.models import Designation,Company
from notification.utils.service import notification_service
from manage_permissions.models import Permission
from manage_permissions.utils.util_manage_permission import ManagePermission
from .utils.utils_schedule import appraisal_task_name, cancel as cancel_schedule, increment_task_name

@shared_task(bind=True,max_retries=3)
def apply_company_salary_increment_policy(self,company_id=None,policy=None):
    try:
        company = Company.objects.get(id=company_id)
        company_policy = CompanySalaryAppraisalSettings.objects.get(company=company)
        policy = company_policy.policy
        employee_salary_structures = EmployeeSalaryStructure.objects.select_related('employee','employee__employee_designation','employee__employee_working_location','employee__employee_department').filter(employee__employee_company=company,employee__employee_status='Active',is_active=True)
        skipped_employee_ids = set(company_policy.skip_employees.values_list('pk', flat=True))

        for _ in employee_salary_structures:
            if _.employee_id not in skipped_employee_ids:
                salary_appraisal = SalaryAppraisal.objects.create(
                    company = company,
                    employee = _.employee,
                    appraisal_type = 'increment',
                    current_designation = _.employee.employee_designation,
                    current_salary_structure = _.salary_structure,
                    current_salary = _.salary_amount,
                    current_working_location = _.employee.employee_working_location,
                    current_department = _.employee.employee_department,
                    change_by = policy,
                    auto_created = True
                )
                salary_appraisal.final_salary = salary_appraisal.get_final_salary()
                salary_appraisal.save()
        company_policy.skip_employees.clear()
        company_policy.save()

        permissions = Permission.objects.filter(
            feature__name='auto-created-appraisals',
            action__name__in=['approve', 'reject']
        )
        users = ManagePermission.get_users_with_permission(permissions)

        if os.environ.get('PROJECT_ENVIRONMENT') == 'development':
            link = ''
        else:
            link = ''

        notification_description = f"Salary Incremented for all employees by {policy}%"

        notification = notification_service.create_notification(
            title=f"Salary Increment",
            description=notification_description,
            link=link,
            company=company
        )
        notification_service.send_to_multiple_users(notification=notification, users=users)

        return {
                'success': True,
                'message': f'Salary increment applied for year end, for all employees'
            }

    except Exception as e:
        # Retry logic
        error_msg = f'Error applying company salary increment: {str(e)}'
        
        # Retry the task with exponential backoff
        try:
            raise self.retry(exc=e, countdown=60 * (2 ** self.request.retries))
        except self.MaxRetriesExceededError:
            return {
                'success': False,
                'error': f'Max retries exceeded. {error_msg}'
            }

@shared_task(bind=True, max_retries=3)
def apply_salary_increment(self, salary_increment_request_id):

    try:
        with transaction.atomic():
            # Get the salary increment request
            salary_request = SalaryIncrementRequest.objects.select_for_update().get(
                pk=salary_increment_request_id
            )
            
            cancel_schedule(increment_task_name(salary_request))

            # Only a request the signatory chain approved is applied
            if salary_request.status != 'approved':
                return {
                    'success': False,
                    'error': f'Salary increment request is not approved. Status: {salary_request.status}'
                }
            
            # Check if already applied
            if salary_request.is_applied:
                return {
                    'success': False,
                    'error': 'Salary increment has already been applied'
                }
            
            employee = salary_request.employee
            
            # Store current state for history
            current_designation = employee.employee_designation
            current_salary_structure = None
            current_salary = salary_request.current_salary
            current_department = employee.employee_department
            current_location = employee.employee_working_location
            
            # Get current salary structure
            current_emp_salary = EmployeeSalaryStructure.objects.filter(
                employee=employee,
                is_active=True
            ).first()
            
            if current_emp_salary:
                current_salary_structure = current_emp_salary.salary_structure
                current_salary = current_emp_salary.salary_amount
            
            if not current_emp_salary:
                return {
                    'success': False,
                    'error': f'No active salary structure found for employee {employee.employee_id}'
                }

            # 1. Update Employee Designation (if provided)
            if salary_request.final_designation:
                employee.employee_designation = salary_request.final_designation
                employee.save(update_fields=['employee_designation'])

            if salary_request.final_department:
                employee.employee_department = salary_request.final_department
                employee.save(update_fields=['employee_department'])

            if salary_request.final_working_location:
                employee.employee_working_location = salary_request.final_working_location
                employee.save(update_fields=['employee_working_location'])
            
            # 2. Update Employee Salary Structure
            effective_from = salary_request.effective_from or timezone.localdate()
            effective_to = salary_request.effective_to or None
            
            # Determine final salary structure
            final_salary_structure = (
                salary_request.final_salary_structure 
                if salary_request.final_salary_structure 
                else current_emp_salary.salary_structure
            )
            
            # Update existing salary structure assignment
            current_emp_salary.salary_structure = final_salary_structure
            current_emp_salary.custom_base_salary = salary_request.final_salary
            current_emp_salary.effective_from = effective_from
            current_emp_salary.effective_to = effective_to
            current_emp_salary.remarks = f"Applied from salary increment request #{salary_request.id}"
            current_emp_salary.save()
            
            # 3. Create Salary Change History
            salary_history = SalaryChangeHistory(
                employee=employee,
                change_type='salary_change',
                current_salary=current_salary,
                current_designation=current_designation,
                current_salary_structure=current_salary_structure,
                current_working_location=current_location,
                current_department=current_department,
                final_salary=salary_request.final_salary,
                final_designation=salary_request.final_designation if salary_request.final_designation else current_designation,
                final_salary_structure=final_salary_structure,
                final_working_location=salary_request.final_working_location if salary_request.final_working_location else current_location,
                final_department = salary_request.final_department if salary_request.final_department else current_department,
                effective_from=effective_from,
                effective_to=effective_to
            )
            salary_history.save()
            
            # 4. Mark salary increment request as applied
            salary_request.is_applied = True
            salary_request.applied_at = timezone.now()
            salary_request.save(update_fields=['is_applied', 'applied_at'])
            
            # 5. Send notification to employee
            _notify_employee_increment_applied(salary_request, employee)
            
            return {
                'success': True,
                'message': f'Salary increment applied successfully for employee {employee.employee_id}',
                'employee_id': employee.employee_id,
                'employee_name': employee.employee_full_name(),
                'new_salary': str(salary_request.final_salary),
                'new_designation': salary_request.final_designation.title if salary_request.final_designation else None,
                'new_department':salary_request.final_department.name if salary_request.final_department else None,
                'new_working_location':salary_request.final_working_location.name if salary_request.final_working_location else None,
                'effective_from': str(effective_from)
            }
            
    except SalaryIncrementRequest.DoesNotExist:
        error_msg = f'SalaryIncrementRequest with id {salary_increment_request_id} does not exist'
        return {
            'success': False,
            'error': error_msg
        }
    
    except Exception as e:
        # Retry logic
        error_msg = f'Error applying salary increment: {str(e)}'
        
        # Retry the task with exponential backoff
        try:
            raise self.retry(exc=e, countdown=60 * (2 ** self.request.retries))
        except self.MaxRetriesExceededError:
            return {
                'success': False,
                'error': f'Max retries exceeded. {error_msg}'
            }



def _notify_employee_increment_applied(salary_request, employee):
    """
    Helper function to notify employee that their salary increment has been applied
    """
    try:
        import os
        
        if os.environ.get('PROJECT_ENVIRONMENT') == 'development':
            link = '?'
        else:
            link = '?'
        
        title = "Salary Increment Applied"
        description = f"Your salary increment has been applied. New salary: {salary_request.final_salary}"
        
        if salary_request.final_designation:
            description += f". New designation: {salary_request.final_designation.title}"
        
        notification = notification_service.create_notification(
            title=title,
            link=link,
            description=description,
            company=employee.employee_company
        )
        notification_service.send_to_user(notification, employee.employee_id)
        
    except Exception as e:
        print(f"Notification error: {str(e)}")

def apply_appraisal(salary_appraisal):
    """
    Apply ``salary_appraisal`` to its employee: designation, department, location, salary
    structure and salary, plus a salary change history row. The caller holds the row lock
    and the transaction. Returns the task-style result dict.
    """
    if salary_appraisal.is_applied:
        return {
            'success': False,
            'error': 'Salary appraisal has already been applied'
        }

    employee = salary_appraisal.employee

    # Store current state for history
    current_designation = employee.employee_designation
    current_salary = salary_appraisal.current_salary
    current_department = employee.employee_department
    current_working_location  = employee.employee_working_location

    # Get current active salary structure
    current_emp_salary = EmployeeSalaryStructure.objects.filter(
        employee=employee,
        is_active=True
    ).first()

    if not current_emp_salary:
        return {
            'success': False,
            'error': f'No active salary structure found for employee {employee.employee_id}'
        }

    current_salary_structure = current_emp_salary.salary_structure
    current_salary = current_emp_salary.salary_amount

    # 1. Update Employee Designation, Department, Location (if provided)
    if salary_appraisal.final_designation:
        employee.employee_designation = salary_appraisal.final_designation
        employee.save(update_fields=['employee_designation'])

    if salary_appraisal.final_department:
        employee.employee_department = salary_appraisal.final_department
        employee.save(update_fields=['employee_department'])

    if salary_appraisal.final_working_location:
        employee.employee_working_location = salary_appraisal.final_working_location
        employee.save(update_fields=['employee_working_location'])

    # 2. Update Employee Salary Structure
    effective_from = salary_appraisal.effective_from or timezone.localdate()
    effective_to = salary_appraisal.effective_to or None

    final_salary_structure = (
        salary_appraisal.final_salary_structure 
        if salary_appraisal.final_salary_structure 
        else current_emp_salary.salary_structure
    )

    current_emp_salary.salary_structure = final_salary_structure
    current_emp_salary.custom_base_salary = salary_appraisal.final_salary
    current_emp_salary.effective_from = effective_from
    current_emp_salary.effective_to = effective_to
    current_emp_salary.remarks = (
        f"Updated from appraisal #{salary_appraisal.id} - "
        f"{salary_appraisal.get_action_type_display()} ({salary_appraisal.get_appraisal_type_display().lower()})"
    )
    current_emp_salary.save()

    # 3. Create Salary Change History
    SalaryChangeHistory(
        employee=employee,
        change_type=salary_appraisal.action_type,
        current_salary=current_salary,
        current_designation=current_designation,
        current_salary_structure=current_salary_structure,
        current_working_location = current_working_location,
        current_department = current_department,
        final_salary=salary_appraisal.final_salary,
        final_designation=salary_appraisal.final_designation if salary_appraisal.final_designation else current_designation,
        final_salary_structure=final_salary_structure,
        final_working_location = salary_appraisal.final_working_location if salary_appraisal.final_working_location else current_working_location,
        final_department = salary_appraisal.final_department if salary_appraisal.final_department else current_department,
        effective_from=effective_from,
        effective_to=effective_to
    ).save()

    # 4. Mark salary appraisal as applied
    salary_appraisal.is_applied = True
    salary_appraisal.applied_at = timezone.now()
    salary_appraisal.save(update_fields=['is_applied', 'applied_at', 'updated_at'])

    # 5. Send notification to employee
    _notify_employee_appraisal_applied(salary_appraisal, employee)

    return {
        'success': True,
        'message': f'Salary appraisal applied successfully for employee {employee.employee_id}',
        'employee_id': employee.employee_id,
        'employee_name': employee.employee_full_name(),
        'action_type': salary_appraisal.action_type,
        'appraisal_type': salary_appraisal.appraisal_type,
        'change_amount': str(salary_appraisal.change_by),
        'new_salary': str(salary_appraisal.final_salary),
        'new_designation': salary_appraisal.final_designation.title if salary_appraisal.final_designation else None,
        'new_working_location':salary_appraisal.final_working_location.name if salary_appraisal.final_working_location else None,
        'new_department':salary_appraisal.final_department.name if salary_appraisal.final_department else None,
        'effective_from': str(effective_from)
    }


@shared_task(bind=True, max_retries=3)
def apply_salary_appraisal(self, salary_appraisal_id):

    try:
        with transaction.atomic():
            salary_appraisal = SalaryAppraisal.objects.select_for_update().get(
                pk=salary_appraisal_id
            )
            cancel_schedule(appraisal_task_name(salary_appraisal))
            return apply_appraisal(salary_appraisal)
            
    except SalaryAppraisal.DoesNotExist:
        error_msg = f'SalaryAppraisal with id {salary_appraisal_id} does not exist'
        return {
            'success': False,
            'error': error_msg
        }
    
    except Exception as e:
        error_msg = f'Error applying salary appraisal: {str(e)}'
        
        # Retry the task with exponential backoff
        try:
            raise self.retry(exc=e, countdown=60 * (2 ** self.request.retries))
        except self.MaxRetriesExceededError:
            return {
                'success': False,
                'error': f'Max retries exceeded. {error_msg}'
            }


def _notify_employee_appraisal_applied(salary_appraisal, employee):
    """
    Helper function to notify employee that their salary appraisal has been applied
    """
    try:
        if os.environ.get('PROJECT_ENVIRONMENT') == 'development':
            link = '?'
        else:
            link = '?'
        
        salary_text = {
            'increment': 'Salary Increment',
            'decrement': 'Salary Adjustment',
        }.get(salary_appraisal.appraisal_type)
        if salary_appraisal.action_type in ('promotion', 'demotion'):
            action_text = salary_appraisal.get_action_type_display()
            title = f"{action_text} & {salary_text} Applied" if salary_text else f"{action_text} Applied"
            description = f"Your {action_text.lower()} has been applied."
        else:
            title = f"{salary_text or 'Salary Change'} Applied"
            description = f"Your {(salary_text or 'salary change').lower()} has been applied."

        if salary_appraisal.final_designation:
            description += f" Designation: {salary_appraisal.final_designation.title}."
        if salary_text:
            description += f" New salary: {salary_appraisal.final_salary}."
        
        notification = notification_service.create_notification(
            title=title,
            link=link,
            description=description,
            company=employee.employee_company
        )
        notification_service.send_to_user(notification, employee.employee_id)
        
    except Exception as e:
        print(f"Notification error: {str(e)}")