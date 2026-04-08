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

    def fetch_employee_leave_requests(self):
        try:
            employee_id = self.request.user.username
            data = self.leave_mangement.fetch_employee_leave_requests(self.request,employee_id)
            result = {
                "success":False,
                "data":data,
                "meta":{
                    "frontend_url": f"{self.common_utils.get_client_domain()}/leave-management/employee-leave"
                }
            }
            return result
        except Exception as e:
            logger.exception(f"Unexpected error fetching employee leave request: {str(e)}")
            raise

    def employee_leave_request(self):
        """Create leave requests when employee wants to create a leave requests on his own"""
        try:
            leave_policy_id = self.request.data.get('leave_policy_id')
            leave_start_date = self.request.data.get('leave_start_date')
            leave_end_date = self.request.data.get('leave_end_date')
            leave_reason = self.request.data.get('leave_reason')
            employee_id = self.request.user.username
            documents = self.request.FILES.get("documents",None)
            leave_created,data = self.leave_mangement.employee_requested_leave(self.request,
                                                                             leave_policy_id,
                                                                             leave_start_date,
                                                                             leave_end_date,
                                                                             leave_reason,
                                                                             employee_id,
                                                                             documents)
            
            if leave_created:
                data.pop('leave_request_pk', None)
                data.pop('changes', None)

                result = {
                    "success": True,
                    "data": data,
                    "meta":{
                        "frontend_url": f"{self.common_utils.get_client_domain()}/leave-management/employee-leave"
                    }
                }
            else:
                result = {
                    "success":False,
                    "data":data,
                    "meta":{
                        "frontend_url": f"{self.common_utils.get_client_domain()}/leave-management/employee-leave"
                    }
                }
            
            return result
        except Exception as e:
            logger.exception(f"Unexpected error creating leave: {str(e)}")
            raise

    def update_employee_leave_request(self):
        """Updates leave request for employee when he himself updates it"""
        try:
            leave_request_id = self.request.data.get('leave_request_id')
            leave_request_policy_id = self.request.data.get('leave_policy_id')
            leave_start_date = self.request.data.get('leave_start_date')
            leave_end_date = self.request.data.get('leave_end_date')
            leave_reason = self.request.data.get('leave_reason')
            removed_docs = self.request.data.get('removed_docs', [])
            documents = self.request.FILES.getlist('documents',[])
            updated, data = self.leave_mangement.employee_update_requested_leave(
                self.request,
                leave_request_id,
                leave_request_policy_id,
                leave_start_date,
                leave_end_date,
                leave_reason,
                removed_docs,
                documents
            )
            if updated:
                data.pop('changes',None)
                result = {
                    'success':True,
                    'data':data['data'],
                    "meta":{
                        "frontend_url": f"{self.common_utils.get_client_domain()}/leave-management/employee-leave"
                    }
                }
            else:
                result = {
                    "success":False,
                    "data":data,
                    "meta":{
                        "frontend_url": f"{self.common_utils.get_client_domain()}/leave-management/employee-leave"
                    }
                }
            return result
        except Exception as e:
            logger.exception(f"Unexpected error updating leave: {str(e)}")
            raise

    def cancel_employee_leave_request(self):
        """Cancel leave request by employee himself"""
        try:
            leave_request_id = self.request.data.get('leave_request_id')
            deleted,data = self.leave_mangement.employee_cancel_requested_leave(
                self.request,
                leave_request_id
            )
            if deleted:
                data.pop('changes',None)
                result = {
                    'success':True,
                    'data':data['data'],
                    "meta":{
                        "frontend_url": f"{self.common_utils.get_client_domain()}/leave-management/employee-leave"
                    }
                }
            else:
                result = {
                    'success':False,
                    'data':data['data'],
                    "meta":{
                        "frontend_url": f"{self.common_utils.get_client_domain()}/leave-management/employee-leave"
                    }
                }
            return result
        except Exception as e:
            logger.exception(f"Unexpected error cancelling leave: {str(e)}")
            raise
