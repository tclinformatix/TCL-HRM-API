from employee.models import EmployeeBasicInformation
from ..models import (EmployeeLeaveBalance,CompanyLeavePolicy,LeaveRequestApproval,
                      CompanyLeaveSignatoryLayer)
from django.utils import timezone
from datetime import datetime
from notification.utils.service import notification_service
from django.shortcuts import get_object_or_404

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
    
    def create_employee_balance(self,requesting_employee):
        try:
            all_leave_types = CompanyLeavePolicy.objects.filter(company=requesting_employee.employee_company)
            for _ in all_leave_types:
                if not EmployeeLeaveBalance.objects.filter(employee=requesting_employee,year=timezone.now().year,leave_policy=_).exists():
                    EmployeeLeaveBalance.objects.create(
                        employee = requesting_employee,
                        year = timezone.now().year,
                        leave_policy = _,
                        total_used_days = 0,
                        leave_balance = _.leave_days_per_year   
                    )
        except Exception as e:
            return False
    
    def create_leave_request(self,leave_request,requesting_employee):

        try:
            
            data = self.check_requesting_employee_is_department_head_or_signatory(leave_request,requesting_employee)
            if data['is_signatory']:
                self.create_leave_request_for_signatories(leave_request,requesting_employee)
            elif data['is_department_head']:
                self.create_leave_request_for_department_heads(leave_request,requesting_employee)
            elif data['normal_employee']:
                self.create_leave_request_for_employee(leave_request,requesting_employee)

            return True
        except Exception as e:
            return False
        
    def create_leave_request_for_department_heads(self,leave_request,requesting_employee):

        try:
            all_layer = CompanyLeaveSignatoryLayer.objects.filter(
                company_leave_policy=leave_request.leave_policy,
                signatory_location=requesting_employee.employee_working_location
            ).order_by('signatory_layer')

            if not all_layer.exists():
                all_layer = CompanyLeaveSignatoryLayer.objects.filter(
                    company_leave_policy=leave_request.leave_policy,
                    signatory_location__isnull=True
                ).order_by('signatory_layer')

            first_layer = all_layer.first()

            counter = 1
            for _ in all_layer:
                leave_request_approval = LeaveRequestApproval.objects.create(
                    leave_request=leave_request,
                    signatory=_,
                    status='Pending'
                )
                if counter == 1:
                    signatory_description = f"Leave request from {leave_request.employee.employee_id} for {leave_request.leave_policy.leave_type} ({leave_request.leave_days} days) requires your approval."
                    signatory_title = "Leave Request for Approval"
                    signatory_link = notification_service.generate_link(f'leave-management/leave-approval?id={leave_request_approval.pk}')                   
                    signatory_notification = notification_service.create_notification(
                        title=signatory_title,
                        link=signatory_link,
                        description=signatory_description,
                        company=requesting_employee.employee_company
                    )
                    notification_service.send_to_user(signatory_notification, first_layer.signatory.employee_id)
                counter += 1
            return True

        except Exception as e:
            print("Error in creating leave request for department head")
            return False
        
    def create_leave_request_for_signatories(self,leave_request,requesting_employee):
        try:
            next_layer = None
            company_leave_signatory_layers = CompanyLeaveSignatoryLayer.objects.filter(company_leave_policy=leave_request.leave_policy)
            for _ in company_leave_signatory_layers:
                if _.signatory == requesting_employee:
                    next_layer = _.get_next_layer()

            if next_layer:
                leave_request_approval = LeaveRequestApproval.objects.create(
                    leave_request=leave_request,
                    signatory=next_layer,
                    status='Pending'
                )
                signatory_description = f"Leave request from {leave_request.employee.employee_id} for {leave_request.leave_policy.leave_type} ({leave_request.leave_days} days) requires your approval."
                signatory_title = "Leave Request for Approval"
                signatory_link = notification_service.generate_link(f'leave-management/leave-approval?id={leave_request_approval.pk}')                   
                signatory_notification = notification_service.create_notification(
                    title=signatory_title,
                    link=signatory_link,
                    description=signatory_description,
                    company=requesting_employee.employee_company
                )
                notification_service.send_to_user(signatory_notification, next_layer.signatory.employee_id)
                next_layer = next_layer.get_next_layer()
                while (next_layer):
                    leave_request_approval = LeaveRequestApproval.objects.create(
                    leave_request=leave_request,
                    signatory=next_layer,
                    status='Pending'
                    )
                    next_layer = next_layer.get_next_layer()
            else:
                leave_request.status='Approved'
                leave_request.leave_reason = f"{leave_request.leave_reason}.\n Auto Approved."
                leave_request.save()
            return True
        
        except Exception as e:
            print("Error in creating leave request for signatory")
            return False
    
    def create_leave_request_for_employee(self,leave_request,requesting_employee,created_by_hr=False):

        try:

            if leave_request.leave_policy.is_department_lead_first_signatory and not created_by_hr:
                department_heads =  leave_request.get_department_head()

                for department_head in department_heads:
                    leave_approval = LeaveRequestApproval.objects.create(
                        leave_request=leave_request,
                        department_lead=department_head,
                        status='Pending'
                    )
                    department_head_description = f"Leave request from {leave_request.employee.employee_id} for {leave_request.leave_policy.leave_type} ({leave_request.leave_days} days) requires your approval."
                    department_head_title = "Leave Request for Approval"
                    department_head_link = notification_service.generate_link(f'leave-management/leave-approval?id={leave_approval.pk}')                   
                    department_head_notification = notification_service.create_notification(
                        title=department_head_title,
                        link=department_head_link,
                        description=department_head_description,
                        company=requesting_employee.employee_company
                    )
                    notification_service.send_to_user(department_head_notification, department_head.employee_id)
                company_leave_signatory_layers = CompanyLeaveSignatoryLayer.objects.filter(company_leave_policy=leave_request.leave_policy)
                for _ in company_leave_signatory_layers:
                    leave_request_approval = LeaveRequestApproval.objects.create(
                        leave_request=leave_request,
                        signatory=_,
                        status='Pending'
                        )
            else:
                all_layer = CompanyLeaveSignatoryLayer.objects.filter(
                    company_leave_policy=leave_request.leave_policy,
                    signatory_location=requesting_employee.employee_working_location
                ).order_by('signatory_layer').first()

                if not all_layer.exists():
                    all_layer = CompanyLeaveSignatoryLayer.objects.filter(
                        company_leave_policy=leave_request.leave_policy,
                        signatory_location__isnull=True
                    ).order_by('signatory_layer').first()
                counter = 1
                for _ in all_layer:
                    leave_request_approval = LeaveRequestApproval.objects.create(
                        leave_request=leave_request,
                        signatory=_,
                        status='Pending'
                    )
                    if counter == 1:
                        signatory_description = f"Leave request from {leave_request.employee.employee_id} for {leave_request.leave_policy.leave_type} ({leave_request.leave_days} days) requires your approval."
                        signatory_title = "Leave Request for Approval"
                        signatory_link = notification_service.generate_link(f'leave-management/leave-approval?id={leave_request_approval.pk}')                   
                        signatory_notification = notification_service.create_notification(
                            title=signatory_title,
                            link=signatory_link,
                            description=signatory_description,
                            company=requesting_employee.employee_company
                        )
                        notification_service.send_to_user(signatory_notification, _.signatory.employee_id)
                    counter += 1

                return True

        except Exception as e:
            print("Error in creating leave request for employee")
            return False
    
    def check_requesting_employee_is_department_head_or_signatory(self,leave_request,requesting_employee):

        try:
            department_heads = leave_request.get_department_head()
            company_leave_signatory_layers = CompanyLeaveSignatoryLayer.objects.filter(company_leave_policy=leave_request.leave_policy)
            
            requesting_employee_is_signatory = False
            requesting_employee_is_department_head = False
            data = {
                'normal_employee':False,
                'is_signatory':False,
                'is_department_head':False,
                'current_layer' : None,
                'next_layer' : None
            }
            for _ in company_leave_signatory_layers:
                if _.signatory == requesting_employee:
                    requesting_employee_is_signatory = True
                    data['is_signatory'] = True
                    data['current_layer'] = _
                    data['next_layer'] = _.get_next_layer()
                    break
            if requesting_employee in department_heads:
                requesting_employee_is_department_head = True
                data['is_department_head'] = True
            
            if not requesting_employee_is_department_head and not requesting_employee_is_signatory:
                data['normal_employee'] = True

            return data
        except Exception as e:
            return False
      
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