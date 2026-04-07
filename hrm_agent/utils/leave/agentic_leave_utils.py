import logging
from service_leave_management.utils.utils_service_leavel_management import ServiceLeaveManagementUtils
from employee.models import EmployeeBasicInformation
from business_company.models import Company
from ..common.common_utils import CommonUtils

logger = logging.getLogger(__name__)

class AgenticLeaveUtils:

    def __init__(self,request):
        self.request = request
        self.leave_mangement = ServiceLeaveManagementUtils()
        self.common_utils = CommonUtils(self.request)

    def get_employee_leave_balance(self):
        try:
            username = self.request.user.username
            year = self.request.data.get('year')
            employee = EmployeeBasicInformation.objects.get(employee_id=username)
            employee_leave_balance = ServiceLeaveManagementUtils.calculate_leave_balance_for_year(year,employee)
            result = {
                "success": True,
                "data":employee_leave_balance,
                "meta": {
                    "frontend_url": f"{self.common_utils.get_client_domain()}/leave-management/employee-leave",
                    "tab_name":"Leave Balance"
                }
            }
            return result
        except EmployeeBasicInformation.DoesNotExist:
            logger.warning("Employee not found for user=%s", username)
            raise
        except Exception:
            logger.exception("Unexpected error fetching leave balance for user=%s", username)
            raise
    
    def get_company_leave_policies(self):
        try:
            company_id = self.request.data.get('company_id')
            company = Company.objects.get(pk=company_id)
            company_leave_policies = ServiceLeaveManagementUtils.get_company_leave_policies(company)
            for k, v in company_leave_policies.items():
                v.pop('max_carry_forward_days', None)
                v.pop('is_paid', None)
                v.pop('terms_and_conditions', None)
            result = {
                "success": True,
                "data":company_leave_policies,
                "meta": {
                    "frontend_url": f"{self.common_utils.get_client_domain()}/leave-management/leave-policy"
                }
            }
            return result
        except Company.DoesNotExist:
            logger.warning(f"Company not found with the id {company_id}")
            raise
        except Exception as e:
            logger.exception(f"Unexpected error fetching company leave policies: {str(e)}")
            raise
    