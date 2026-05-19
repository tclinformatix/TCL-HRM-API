from ..models import LeaveRequest,CompanyLeavePolicy
from system_manager.utils.private_user_data import PrivateUserData
from business_company.serializers import CompanyListSerializer,CompanyLocationListSerializer
from employee.models import EmployeeBasicInformation
from employee.serializers import EmployeeBasicInformationListSerializer


class HrLeaveManagementUtils:

    def __init__(self,request):
        companies,locations = PrivateUserData._get_user_company_and_location(request)
        self.request = request
        self.companies = companies
        self.locations = locations


    def utility_information(self):
        try:
            information = {}
            company_id = self.request.query_params.get('company_id')
            information['companies'] = CompanyListSerializer(self.companies,many=True).data
            information['locations'] = CompanyLocationListSerializer(self.locations,many=True).data
            information['leave_status'] = dict(LeaveRequest.STATUS_CHOICES)
            if company_id:
                information['leave_type'] = self._get_leave_type(company_id)
                information['employees'] = self._get_employees(company_id)
            return information
        except Exception:
            raise

    def _get_leave_type(self,company_id):
        try:
            company_leave_policy = list(CompanyLeavePolicy.objects.filter(company__id=company_id).values('id','leave_type'))
            return company_leave_policy
        except Exception:
            raise

    def _get_employees(self,company_id):
        try:
            employees = EmployeeBasicInformation.objects.filter(employee_company__id=company_id).order_by('-employee_id')
            return EmployeeBasicInformationListSerializer(employees,many=True).data
        except Exception:
            raise