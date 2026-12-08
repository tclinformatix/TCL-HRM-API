"""Who hears about a salary change, and the page each message opens."""
import logging

from manage_permissions.models import Permission
from manage_permissions.utils.util_manage_permission import ManagePermission
from notification.utils.service import notification_service
from system_manager.utils.private_user_data import PrivateUserData

logger = logging.getLogger(__name__)

# HR's two pages are separate features: appraisals on one, increment requests on the other.
APPRAISAL_FEATURE = 'hr-salary-appraisal'
REQUEST_FEATURE = 'employee-salary-increment-management'
HR_PAGE = f'salary-appraisal/{APPRAISAL_FEATURE}'
MANAGEMENT_PAGE = f'salary-appraisal/{REQUEST_FEATURE}'
EMPLOYEE_PAGE = 'salary-appraisal/employee-salary-increment-request'


def page_link(page, company_id, record_id=None):
    path = page if record_id is None else f'{page}/{record_id}'
    return notification_service.generate_link(f'{path}?company={company_id}')


def _hr_users(feature, employee, actor):
    """Everyone who can open the ``feature`` page on this employee, except the employee and ``actor``."""
    permissions = Permission.objects.filter(feature__name=feature, action__name='view')
    users = []
    for user in ManagePermission.get_users_with_permission(permissions, company_id=employee.employee_company_id):
        if user.username in (employee.employee_id, actor):
            continue
        companies, locations = PrivateUserData._get_user_company_and_location_by_username(user.username)
        if (employee.employee_company_id in {company.pk for company in companies}
                and employee.employee_working_location_id in {location.pk for location in locations}):
            users.append(user)
    return users


def notify_employee(employee, title, description, link):
    """Never raises: the change it reports is already made."""
    try:
        notification = notification_service.create_notification(
            title=title, description=description, link=link, company=employee.employee_company,
        )
        notification_service.send_to_user(notification, employee.employee_id)
    except Exception:
        logger.exception("Could not notify employee %s: %s", employee.employee_id, title)


def _notify_hr(feature, employee, title, description, link, actor):
    """Never raises. The text carries no salary figures."""
    try:
        users = _hr_users(feature, employee, actor)
        if not users:
            return
        notification = notification_service.create_notification(
            title=title, description=description, link=link, company=employee.employee_company,
        )
        notification_service.send_to_multiple_users(notification=notification, users=users)
    except Exception:
        logger.exception("Could not notify HR: %s", title)


def notify_hr_of_request(salary_increment_request, event, actor=None):
    employee = salary_increment_request.employee
    _notify_hr(
        REQUEST_FEATURE,
        employee,
        f"Salary Increment Request {event.title()}",
        f"The salary increment request for {employee.employee_full_name()}({employee.employee_id}) has been {event}.",
        page_link(MANAGEMENT_PAGE, employee.employee_company_id, salary_increment_request.pk),
        actor,
    )


def notify_hr_of_appraisal(salary_appraisal, event, actor=None):
    employee = salary_appraisal.employee
    action = salary_appraisal.get_action_type_display()
    _notify_hr(
        APPRAISAL_FEATURE,
        employee,
        f"{action} {event.title()}",
        f"The {action.lower()} for {employee.employee_full_name()}({employee.employee_id}) has been {event}.",
        page_link(HR_PAGE, employee.employee_company_id, salary_appraisal.pk),
        actor,
    )
