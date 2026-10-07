"""
The registered HRM approval workflows.

One, not eleven. The ten missing ones are deliberate and are the most
important thing in this file.

`payroll_run`, `salary_advance`, `employee_loan`,
`attendance_regularization_request`, `employee_resignation`,
`employee_termination`, `employee_working_location_transfer`,
`employee_investment`, `leave_encashment` and `salary_increment_request` are all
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
from service_leave_management.models import LeaveRequestApproval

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
# The feature the approve/reject endpoint the Approval Center calls actually enforces.
LEAVE_MANAGEMENT = 'employee-leave-management'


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
    requires=_seen_by(LEAVE_APPROVAL, LEAVE_MANAGEMENT),
    actions=WorkflowActions(
        approve='/api/service_leave_management/leave-management/{approval_pk}/approve/',
        reject='/api/service_leave_management/leave-management/{approval_pk}/reject/',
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
