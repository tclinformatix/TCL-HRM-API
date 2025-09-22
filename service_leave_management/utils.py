from employee.models import EmployeeBasicInformation
from .models import EmployeeLeaveBalance,CompanyLeavePolicy

class ServiceLeaveManagementUtils:
    @staticmethod
    def calculate_leave_balance_for_year(current_year,employee:EmployeeBasicInformation):
        try:
            leave_balance_dict={}
            employee_leave_balances = EmployeeLeaveBalance.objects.filter(employee=employee, year=current_year)
            for leave_balance in employee_leave_balances:
                leave_balance_dict[leave_balance.leave_policy.leave_type] = {
                    'total_allocated': leave_balance.leave_policy.leave_days_per_year,
                    'used_leave': leave_balance.total_used_days,
                    'remaining_leave': ((leave_balance.leave_policy.leave_days_per_year or 0) - (leave_balance.total_used_days or 0))
                }
            return leave_balance_dict
        except EmployeeLeaveBalance.DoesNotExist:
            leave_policies=CompanyLeavePolicy.objects.filter(company=employee.employee_company)
            for policy in leave_policies:
                leave_balance_dict[policy.leave_type] = {
                    'total_allocated': policy.leave_days_per_year,
                    'used_leave': 0,
                    'remaining_leave': policy.leave_days_per_year
                }
            return leave_balance_dict
    @staticmethod
    def calculate_used_leave():
        pass
    @staticmethod
    def get_company_leave_policies(company):
        leave_policy_dict={}
        leave_policies=CompanyLeavePolicy.objects.filter(company=company)
        for policy in leave_policies:
            leave_policy_dict[policy.leave_type] = {
                'leave_type':policy.leave_type,
                'leave_days_per_year': policy.leave_days_per_year,
                'max_carry_forward_days': policy.max_carry_forward_days,
                'is_paid': policy.is_paid,
                'requires_approval': policy.requires_approval,
                'terms_and_conditions': policy.terms_and_conditions,
            }
        return leave_policy_dict