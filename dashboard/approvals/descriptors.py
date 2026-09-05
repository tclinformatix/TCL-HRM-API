"""
The registered HRM approval workflows.

Six, not ten. The four missing ones are deliberate and are the most important
thing in this file.

`payroll_run`, `salary_advance`, `employee_loan` and
`attendance_regularization_request` are all registered ERP-bridge task types --
`signatory_bridge/registry.py` has a `register_task_handler` call for each, and
their approvals live in ERP's `ERPSignatoryApproval` against an
`HRMTaskSnapshot`. They reach the Approval Center through ERP's half, and
registering them here as well would double-count them.

`PayrollSignatoryApprovalLayer` in particular has no remaining write or approve
call site outside `admin.py` and `reports/`: the block in the old
`pending_requests` that queried it was reading a table nothing writes any more,
which is why that section of the HR dashboard had quietly been empty.

Importing this module registers everything; `dashboard/approvals/__init__.py`
does that, and the service imports the package.
"""
from employee.models import (
    EmployeeWorkingLocationTransferSignatoryApprovalLayer,
    InvestmentSignatoryApproval,
    TerminationApproval,
)
from salary_appraisal.models import SalaryIncrementSignatoryApprovalLayer
from service_leave_management.models import (
    EncashmentSignatoryApprovalLayer,
    LeaveRequestApproval,
)

from .registry import (
    WorkflowDescriptor,
    layer_people_gate,
    permission_gate,
    register,
    row_method_gate,
)


def _name(employee):
    if employee is None:
        return ''
    full_name = getattr(employee, 'employee_full_name', None)
    return full_name() if callable(full_name) else (full_name or str(employee))


register(WorkflowDescriptor(
    key='leave_request',
    label='Leave Request',
    module='Leave Management',
    model=LeaveRequestApproval,
    parent_path='leave_request',
    subject_path='leave_request__employee',
    # Three columns, any of which can name the acting approver.
    approver_paths=('signatory_employee', 'line_manager', 'department_lead'),
    # Per-row rather than per-layer: policy flags decide whether the line
    # manager, the department lead or a signatory row is live, and
    # `_can_user_act_now` already encodes all of it.
    is_current_approver=row_method_gate('_can_user_act_now'),
    deep_link='/leave-management/leave-request?id={parent_pk}',
    select_related=(
        'leave_request', 'leave_request__employee', 'leave_request__leave_policy',
        'signatory_employee', 'line_manager', 'department_lead',
    ),
    title=lambda row: (
        f"{_name(row.leave_request.employee)} - "
        f"{getattr(row.leave_request.leave_policy, 'leave_type', 'Leave')}"
    ),
    subtitle=lambda row: (
        f"{row.leave_request.leave_start_date} to {row.leave_request.leave_end_date}"
    ),
))

register(WorkflowDescriptor(
    key='leave_encashment',
    label='Leave Encashment',
    module='Leave Management',
    model=EncashmentSignatoryApprovalLayer,
    parent_path='encashment_request',
    subject_path='encashment_request__employee',
    approver_paths=('signatory__signatory',),
    is_current_approver=layer_people_gate(
        EncashmentSignatoryApprovalLayer, 'encashment_request',
    ),
    deep_link='/leave-management/encashment-request?id={parent_pk}',
    select_related=('encashment_request', 'encashment_request__employee', 'signatory'),
    title=lambda row: f"{_name(row.encashment_request.employee)} - Encashment",
    subtitle=lambda row: (
        f"{row.encashment_request.number_of_days_requested} day(s)"
    ),
))

register(WorkflowDescriptor(
    key='employee_investment',
    label='Investment Declaration',
    module='Investment',
    model=InvestmentSignatoryApproval,
    parent_path='investment',
    subject_path='investment__employee',
    approver_paths=('signatory_layer__signatory_employee',),
    is_current_approver=layer_people_gate(InvestmentSignatoryApproval, 'investment'),
    deep_link='/investment/employee-investment?id={parent_pk}',
    # `approval_status`, not `status` -- and both cases exist in the table,
    # because the field default is lowercase while the choices are capitalised.
    status_field='approval_status',
    pending_values=('Pending', 'pending'),
    created_path='approval_date',
    select_related=('investment', 'investment__employee', 'signatory_layer'),
    title=lambda row: f"{_name(row.investment.employee)} - Investment",
    subtitle=lambda row: str(getattr(row.investment, 'investment_type', '') or ''),
))

register(WorkflowDescriptor(
    key='working_location_transfer',
    label='Working Location Transfer',
    module='Employees',
    model=EmployeeWorkingLocationTransferSignatoryApprovalLayer,
    parent_path='transfer_request',
    subject_path='transfer_request__employee',
    approver_paths=('signatory__signatory',),
    is_current_approver=layer_people_gate(
        EmployeeWorkingLocationTransferSignatoryApprovalLayer, 'transfer_request',
    ),
    deep_link='/employees/working-location-transfer?id={parent_pk}',
    select_related=('transfer_request', 'transfer_request__employee', 'signatory'),
    title=lambda row: f"{_name(row.transfer_request.employee)} - Transfer",
    subtitle=lambda row: str(getattr(row.transfer_request, 'transfer_date', '') or ''),
))

register(WorkflowDescriptor(
    key='salary_increment',
    label='Salary Increment',
    module='Salary Appraisal',
    model=SalaryIncrementSignatoryApprovalLayer,
    parent_path='salary_increment_request',
    subject_path='salary_increment_request__employee',
    # `signatory` is nullable here: a department-lead-first layer has no
    # signatory row, so the department lead column is the approver instead.
    approver_paths=('signatory__signatory', 'department_lead'),
    is_current_approver=layer_people_gate(
        SalaryIncrementSignatoryApprovalLayer, 'salary_increment_request',
    ),
    deep_link='/salary-appraisal/salary-increment-request?id={parent_pk}',
    select_related=(
        'salary_increment_request', 'salary_increment_request__employee', 'signatory',
    ),
    title=lambda row: f"{_name(row.salary_increment_request.employee)} - Increment",
    subtitle=lambda row: (
        f"{row.salary_increment_request.increment_percentage}%"
        if getattr(row.salary_increment_request, 'increment_percentage', None) is not None
        else ''
    ),
))

register(WorkflowDescriptor(
    key='termination_approval',
    label='Resignation / Termination',
    module='Employees',
    model=TerminationApproval,
    parent_path='employee_resignation',
    subject_path='employee_resignation__employee',
    # No approver column that names an employee: `approved_by` is an `HRMUser`.
    approver_paths=(),
    # And therefore no way to ask "am I the current approver". Permission-gated,
    # and marked as such in the payload so the UI does not imply a personal
    # assignment that does not exist.
    is_current_approver=permission_gate('employee-resignation', 'approve'),
    deep_link='/employees/resignation?id={parent_pk}',
    status_field='approval_status',
    pending_values=('pending',),
    select_related=(
        'employee_resignation', 'employee_resignation__employee', 'company_termination',
    ),
    title=lambda row: (
        f"{_name(getattr(row.employee_resignation, 'employee', None))} - "
        f"{row.get_approval_type_display()}"
        if row.employee_resignation else f"Termination - {row.get_approval_type_display()}"
    ),
    subtitle=lambda row: str(getattr(row.employee_resignation, 'last_working_day', '') or ''),
    extra={'gated_by': 'permission'},
))
