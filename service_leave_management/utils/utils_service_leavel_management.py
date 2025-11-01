from employee.models import EmployeeBasicInformation
from ..models import (EmployeeLeaveBalance,CompanyLeavePolicy,LeaveRequestApproval,
                      CompanyLeaveSignatoryLayer)
from django.utils import timezone
from datetime import datetime
from django.core.exceptions import ValidationError

class ServiceLeaveManagementUtils:

    def _get_all_layer_statuses(self, leave_request):
        """Get status of all layers for highest layer view"""
        all_approvals = LeaveRequestApproval.objects.filter(
            leave_request=leave_request
        ).order_by('signatory__signatory_layer')
        
        return [
            {
                'layer': approval.signatory.signatory_layer if approval.signatory else approval.department_lead.employee_id if approval.department_lead else None,
                'signatory_name': approval.signatory.signatory.employee_full_name() if approval.signatory and approval.signatory.signatory else approval.department_lead.employee_full_name() if approval.department_lead else None,
                'department': approval.signatory.signatory_department.name if approval.signatory and approval.signatory.signatory_department else approval.department_lead.employee_department.name if approval.department_lead else None,
                'status': approval.status,
                'comments': approval.comments
            }
            for approval in all_approvals
        ]

    def _is_employees_turn_in_sequence(self, approval, employee):
        """Check if it's this employee's turn to approve in the sequence"""
        all_layers = CompanyLeaveSignatoryLayer.objects.filter(
            company_leave_policy=approval.leave_request.leave_policy
        ).order_by('signatory_layer')
        
        employee_layer_num = approval.signatory.signatory_layer
        
        # Check if all previous layers have been approved
        previous_layers = all_layers.filter(
            signatory_layer__lt=employee_layer_num
        )
        
        for prev_layer in previous_layers:
            try:
                prev_approval = LeaveRequestApproval.objects.get(
                    leave_request=approval.leave_request,
                    signatory=prev_layer
                )
                if prev_approval.status != 'Approved':
                    return False
            except LeaveRequestApproval.DoesNotExist:
                return False
        
        return True
    
    def encashment_earned_leave(self,employee_id,encashment_days):

        try:
            employee = EmployeeBasicInformation.objects.get(employee_id=employee_id)
            leave_policy = CompanyLeavePolicy.objects.filter(include_earned_leave=True).first()
            employee_current_earned_leave_balance = EmployeeLeaveBalance.objects.filter(employee=employee,
                                                                                year=timezone.now().year,
                                                                                leave_policy=leave_policy)
            encashment_policy = leave_policy.encashment_policy
            

        except Exception as e:
            raise ValidationError(f'Error occured during earned leave encashment for employee {employee_id}')
    
    @staticmethod
    def check_previous_date_leave_eligibility(leave_start_date,leave_policy_id):
        try:
            leave_policy = CompanyLeavePolicy.objects.get(pk=leave_policy_id)
            current_date = timezone.now().date()
            leave_start_date = datetime.strptime(leave_start_date, "%Y-%m-%d").date()
            if leave_policy.allow_previous_date and leave_start_date < current_date:
                return False
            return True
        except Exception as e:
            return False
    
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