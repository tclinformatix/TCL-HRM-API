from service_leave_management.utils.utils_service_leavel_management import ServiceLeaveManagementUtils
from employee.models import EmployeeBasicInformation

class AgenticLeaveUtils:

    def __init__(self,request):
        self.request = request
        self.leave_mangement = ServiceLeaveManagementUtils()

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
                    "frontend_url": "https://your-frontend.com/leave-balance"
                }
            }
            return result
        except EmployeeBasicInformation.DoesNotExist:
            raise
        except Exception:
            raise

    