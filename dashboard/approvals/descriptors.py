"""
The registered HRM approval workflows.

Three, not eleven. The eight missing ones are deliberate and are the most
important thing in this file.

`payroll_run`, `salary_advance`, `employee_loan`,
`attendance_regularization_request`, `employee_resignation`,
`employee_termination`, `employee_working_location_transfer` and
`employee_investment` are all
registered ERP-bridge task types -- each has a
`register_task_handler` call, and their approvals live in ERP's
`ERPSignatoryApproval` against an `HRMTaskSnapshot`. They reach the Approval
Center through ERP's half, and registering them here as well would double-count
them.

`PayrollSignatoryApprovalLayer` in particular has no remaining write or approve
call site outside `admin.py` and `reports/`: the block in the old
`pending_requests` that queried it was reading a table nothing writes any more,
which is why that section of the HR dashboard had quietly been empty.

Importing this module registers everything; `dashboard/approvals/__init__.py`
does that, and the service imports the package.
"""
from dashboard.core import features as F
from salary_appraisal.models import SalaryIncrementSignatoryApprovalLayer
from service_leave_management.models import (
    EncashmentSignatoryApprovalLayer,
    LeaveRequestApproval,
)

from .registry import (
    WorkflowActions,
    WorkflowDescriptor,
    layer_people_gate,
    register,
    row_method_gate,
)

# Approval features that already exist, one per workflow. Named here rather than
# inline so the widening is auditable in one place: every slug below is a real
# `Feature` row today, granted to the people who approve that kind of request.
LEAVE_APPROVAL = 'leave-approval'
ENCASHMENT_APPROVAL = 'encashment-approval'
INCREMENT_APPROVAL = 'salary-increment-approval'


def _seen_by(*features):
    """HR's grant, plus the module's own -- view or approve is enough."""
    pairs = [(F.HR_DASHBOARD, F.VIEW)]
    for feature in features:
        pairs.append((feature, F.VIEW))
        pairs.append((feature, F.APPROVE))
    return tuple(pairs)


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
    deep_link='/leave-management/employee-leave-management/{parent_pk}',
    requires=_seen_by(LEAVE_APPROVAL),
    actions=WorkflowActions(
        approve='/api/service_leave_management/approvals/{approval_pk}/approve/',
        reject='/api/service_leave_management/approvals/{approval_pk}/reject/',
    ),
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
    deep_link='/leave-management/encashment-approval?id={parent_pk}',
    requires=_seen_by(ENCASHMENT_APPROVAL),
    actions=WorkflowActions(
        approve='/api/service_leave_management/encashment-approve/{approval_pk}/approve/',
        reject='/api/service_leave_management/encashment-approve/{approval_pk}/reject/',
    ),
    select_related=('encashment_request', 'encashment_request__employee', 'signatory'),
    title=lambda row: f"{_name(row.encashment_request.employee)} - Encashment",
    subtitle=lambda row: (
        f"{row.encashment_request.number_of_days_requested} day(s)"
    ),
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
    deep_link='/salary-appraisal/salary-increment-approval?id={parent_pk}',
    requires=_seen_by(INCREMENT_APPROVAL),
    # Link-only, deliberately. `SalaryIncrementSignatoryApprovalLayerViewSet.approve`
    # accepts a recommended salary structure, increment percentage, designation,
    # working location and department. A dashboard button posting none of those
    # would record an approval that threw the approver's recommendation away
    # silently -- so this row opens the page that can collect them.
    actions=WorkflowActions(requires_form=True),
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
