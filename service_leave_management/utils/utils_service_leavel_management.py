from employee.models import EmployeeBasicInformation
from django.utils import timezone
from datetime import timedelta
from business_company.utils.utils_employee_specific_holiday_funcs import EmployeeSpecificHolidayUtil

class ServiceLeaveManagementUtils:

    def _get_all_layer_statuses(self, leave_request):
        from service_leave_management.models import LeaveRequestApproval

        """Get status of all layers for highest layer view"""
        all_approvals = LeaveRequestApproval.objects.filter(
            leave_request=leave_request
        ).order_by('signatory_layer__signatory_layer')
        
        layer_statuses = []
        
        for approval in all_approvals:
            if approval.department_lead:
                # Department head approval
                layer_statuses.append({
                    'layer': -100,
                    'layer_type': 'Department Head',
                    'signatory_name': approval.department_lead.employee_full_name(),
                    'employee_id': approval.department_lead.employee_id,
                    'department': approval.department_lead.employee_department.name if approval.department_lead.employee_department else None,
                    'status': approval.status,
                    'comments': approval.comments,
                    'action_date': approval.updated_at
                })
            elif approval.signatory_layer:
                # Signatory layer approval
                layer_statuses.append({
                    'layer': approval.signatory_layer.signatory_layer,
                    'layer_type': f'Signatory Layer {approval.signatory_layer.signatory_layer}',
                    'signatory_name': approval.signatory_employee.employee_full_name() if approval.signatory_employee else None,
                    'employee_id': approval.signatory_employee.employee_id if approval.signatory_employee else None,
                    'department': approval.signatory_layer.signatory_department.name if approval.signatory_layer.signatory_department else None,
                    'location': approval.signatory_layer.signatory_location.name if approval.signatory_layer.signatory_location else 'All Locations',
                    'status': approval.status,
                    'comments': approval.comments,
                    'action_date': approval.updated_at
                })
        
        return layer_statuses

    def _is_employees_turn_in_sequence(self, approval, employee):
        """Check if it's this employee's turn to approve in the sequence"""
        from service_leave_management.models import LeaveRequestApproval,CompanyLeaveSignatoryLayer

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
    
    @staticmethod
    def check_previous_date_leave_eligibility(leave_policy_id):
        from service_leave_management.models import CompanyLeavePolicy
        try:
            leave_policy = CompanyLeavePolicy.objects.get(pk=leave_policy_id)
            if leave_policy.allow_previous_date:
                return True
            else:
                return False
        except Exception as e:
            return False
    
    @staticmethod
    def calculate_leave_balance_for_year(current_year,employee:EmployeeBasicInformation):

        from service_leave_management.models import EmployeeLeaveBalance
        from service_leave_management.models import CompanyLeavePolicy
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
            leave_policies=CompanyLeavePolicy.objects.filter(company=employee.employee_company,is_active=True)
            for policy in leave_policies:
                leave_balance_dict[policy.leave_type] = {
                    'total_allocated': policy.leave_days_per_year,
                    'used_leave': 0,
                    'remaining_leave': policy.leave_days_per_year
                }
            return leave_balance_dict
    
    @staticmethod
    def get_company_leave_policies(company):
        from service_leave_management.models import CompanyLeavePolicy

        leave_policy_dict={}
        leave_policies=CompanyLeavePolicy.objects.filter(company=company,is_active=True)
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
    
    @staticmethod
    def has_no_regular_leave_balance(employee):
        from service_leave_management.models import EmployeeLeaveBalance

        current_year = timezone.now().year
        balances = EmployeeLeaveBalance.objects.filter(
            employee=employee,
            year=current_year,
            leave_policy__is_special_leave=False
        )
        if not balances.exists():
            return True
        
        return all(balance.leave_balance == 0 for balance in balances)
    
    @staticmethod
    def can_take_earned_leave(employee,leave_policy):

        current_date = timezone.now().year
        if not (abs(current_date - employee.employee_joining_date.year))*12 >= leave_policy.employee_eligibilty:
            return False
        else:
            return True
        
    @staticmethod
    def update_attendance_record_on_approval(status,leave_policy,employee,leave_start_date,leave_end_date):

        from attendance.models import AttendanceRecord
        from business_company.models import Holiday
        current_date = leave_start_date
        while current_date <= leave_end_date:
            try:
                attendance_record = AttendanceRecord.objects.get(employee=employee, date=current_date)
                if hasattr(attendance_record, 'is_locked') and attendance_record.is_locked:
                    return {'error': f'Attendance for {current_date} is locked, cannot update.'}
                
                if status == 'Approved':
                    attendance_record.status = 'on leave'
                    if leave_policy.include_holidays:
                        attendance_record.status = 'on leave'
                    else:
                        if Holiday.is_date_off(employee.employee_company,current_date,employee.employee_working_location) or EmployeeSpecificHolidayUtil.employee_has_specific_holiday(employee,current_date):
                            attendance_record.status = 'holiday'
                        else:
                            attendance_record.status = 'on leave'
                    attendance_record.save()
                elif status in ['Cancelled','Rejected']:
                    attendance_record.status = 'absent'
                    attendance_record.save()

            except AttendanceRecord.DoesNotExist:
                attendance_record = AttendanceRecord.objects.create(
                    employee=employee,
                    date=current_date
                )
                if status == 'Approved':
                    attendance_record.status = 'on leave'
                    if leave_policy.include_holidays:
                        attendance_record.status = 'on leave'
                    else:
                        if Holiday.is_date_off(employee.employee_company,current_date,employee.employee_working_location) or EmployeeSpecificHolidayUtil.employee_has_specific_holiday(employee,current_date):
                            attendance_record.status = 'holiday'
                        else:
                            attendance_record.status = 'on leave'
                    attendance_record.save()
                elif status in ['Cancelled','Rejected']:
                    attendance_record.status = 'absent'
                    attendance_record.save()

            current_date += timedelta(days=1) 

        return {'success': 'Attendance updated for leave period.'}