"""
A declarative description of each HRM approval workflow.

HRM has nine hand-rolled approval model pairs, each a copy of the same
`SignatoryLayer` + `SignatoryApprovalLayer` shape with its own slightly
different field names. The dashboard's answer to that was
`HRDashboardViewSet.pending_requests`: seven copy-pasted blocks, each building
its own queryset and its own deep link, with no company or location scoping at
all -- and a leaked loop variable that made four of the seven link to the wrong
record.

Here a workflow is DATA. Adding one is a `WorkflowDescriptor(...)`; the service
that reads them does not change. The two fields that absorb the inconsistency
are `status_field` and `pending_values`, so the drift lives in the descriptor
rather than as a branch in the query code:

  * most models use `status`; `InvestmentSignatoryApproval` and
    `TerminationApproval` use `approval_status`;
  * most use `'Pending'`; `TerminationApproval` uses lowercase `'pending'`, and
    `InvestmentSignatoryApproval` has BOTH in the table because its field
    default is lowercase while its choices are capitalised.

`is_current_approver` never reimplements approval logic. Each descriptor adapts
the model's own method -- `get_current_approval_layer_people`, or leave's
`_can_user_act_now` -- so this module cannot disagree with the engine that
actually performs the approval.
"""
from dataclasses import dataclass, field
from typing import Callable

from dashboard.core import features as F

# key -> WorkflowDescriptor
WORKFLOWS = {}


@dataclass(frozen=True)
class WorkflowActions:
    """
    Where a row's Approve and Reject buttons post to.

    These are the OWNING MODULE'S OWN endpoints, named rather than reimplemented.
    Every one of them re-runs its layer rules inside its own transaction and
    re-authorises the caller, so the dashboard is a launcher for an approval, not
    a second implementation of one -- which is the only way inline approval is
    safe across seven engines with seven different sets of guards.

    Each path takes the APPROVAL ROW's pk, which is what the queue already emits
    as `approval_id`. Verified per workflow: leave's
    `approve_leave` does `get_object_or_404(LeaveRequestApproval, pk=pk)`,
    encashment's `approve_encashment_request` does
    `EncashmentSignatoryApprovalLayer.objects.get(pk=approve_id)`, and so on.

    `requires_form` marks a workflow whose approve endpoint takes decisions this
    panel does not collect. Salary increment is the case: it accepts a
    recommended salary structure, designation, location and department, and
    posting it with those blank would record an approval that silently threw the
    recommendation away. Such a row gets no Approve button -- it gets a link.
    """

    approve: str = None
    reject: str = None
    method: str = 'POST'
    # `comments` is in the body of every one of these; some reject endpoints
    # reject an empty one, so the UI asks for it before it posts.
    comment_required_on_reject: bool = True
    requires_form: bool = False

    def serialize(self, **substitutions):
        # `requires_form` still ships with no paths: the panel has to be able to
        # tell "this workflow offers no inline action" from "this workflow needs
        # a decision form", because the first renders a bare Open link and the
        # second renders one that says why.
        if not self.approve and not self.reject and not self.requires_form:
            return {}
        payload = {
            'service': 'hrm',
            'method': self.method,
            'comment_required_on_reject': self.comment_required_on_reject,
            'requires_form': self.requires_form,
        }
        if self.approve and not self.requires_form:
            payload['approve'] = self.approve.format(**substitutions)
        if self.reject and not self.requires_form:
            payload['reject'] = self.reject.format(**substitutions)
        return payload


@dataclass(frozen=True)
class WorkflowDescriptor:
    """One approval workflow, described rather than coded."""

    key: str
    label: str
    module: str

    # The approval-row model, and the path from it to the thing being approved.
    model: type
    parent_path: str

    # Paths from the approval row to an employee who may act on it. OR'd
    # together as a cheap SQL prefilter -- NOT as the authorisation decision,
    # which is `is_current_approver`'s job. Leave has three because its row
    # carries a signatory, a line manager and a department lead in separate
    # columns.
    approver_paths: tuple

    # Path from the approval row to the employee the request is ABOUT, used for
    # company/location scoping and for the row's subtitle.
    subject_path: str

    # The gate. `(row, employee) -> bool`. Must delegate to the model.
    is_current_approver: Callable

    # Relative frontend path. `{parent_pk}` is substituted.
    deep_link: str

    # Approve/reject endpoints for this workflow. Empty means link-only.
    actions: WorkflowActions = field(default_factory=WorkflowActions)

    status_field: str = 'status'
    pending_values: tuple = ('Pending',)
    created_path: str = 'created_at'

    # A requester may not approve their own request. Applied uniformly because
    # only some of the legacy models enforce it themselves.
    exclude_self_requests: bool = True

    title: Callable = None
    subtitle: Callable = None

    select_related: tuple = ()
    prefetch_related: tuple = ()

    # (feature, action) pairs, OR'd, deciding whether this workflow appears in
    # the Approval Center at all.
    #
    # The default is HR's grant, and every descriptor overrides it to ALSO name
    # the module's own approval feature. Without that override the panel was
    # empty for exactly the people it is for: a line manager approving their
    # team's leave holds `leave-approval`, not `hr-dashboard`, so the queue
    # computed their rows correctly and then filtered every one of them away.
    # Widening here is safe because it is not what protects the data -- the row
    # filter is, and it only ever returns rows the caller is personally named on.
    requires: tuple = ((F.HR_DASHBOARD, F.VIEW),)

    extra: dict = field(default_factory=dict)

    # ------------------------------------------------------------------

    @property
    def subject_prefix(self):
        """ORM path prefix from the approval row to the subject employee."""
        return self.subject_path

    def pending_queryset(self):
        queryset = self.model.objects.filter(
            **{f'{self.status_field}__in': self.pending_values}
        )
        if self.select_related:
            queryset = queryset.select_related(*self.select_related)
        if self.prefetch_related:
            queryset = queryset.prefetch_related(*self.prefetch_related)
        return queryset

    def parent_of(self, row):
        return getattr(row, self.parent_path, None)

    def subject_of(self, row):
        """The employee the request is about, walking `subject_path`."""
        current = row
        for part in self.subject_path.split('__'):
            current = getattr(current, part, None)
            if current is None:
                return None
        return current

    def created_at_of(self, row):
        return getattr(row, self.created_path, None)


def register(descriptor):
    """
    Add a workflow. Duplicate keys raise at import time rather than silently
    replacing, so two modules cannot both claim `leave_request`.
    """
    if descriptor.key in WORKFLOWS and WORKFLOWS[descriptor.key] is not descriptor:
        raise ValueError(f'Workflow key {descriptor.key!r} is already registered.')
    WORKFLOWS[descriptor.key] = descriptor
    return descriptor


def get(key):
    return WORKFLOWS.get(key)


def all_workflows():
    return tuple(WORKFLOWS.values())


# ----------------------------------------------------------------------------
# gate adapters


def layer_people_gate(model, parent_attr):
    """
    "Is this employee in the current layer?", answered by the model.

    Four of the six workflows expose `get_current_approval_layer_people(parent)`
    returning an `EmployeeBasicInformation` queryset. Calling it rather than
    reimplementing the layer walk is what keeps this module honest: if the rule
    changes, it changes in one place and the dashboard follows.
    """
    def gate(row, employee):
        parent = getattr(row, parent_attr, None)
        if parent is None:
            return False
        people = model.get_current_approval_layer_people(parent)
        return people.filter(pk=employee.pk).exists()

    return gate


def row_method_gate(method_name):
    """
    A gate delegating to a method on the approval row itself.

    Used for leave, whose rule is per-row rather than per-layer: a leave request
    can have a line-manager row, a department-lead row and several signatory
    rows live at once, with policy flags deciding which of them is actionable.
    `LeaveRequestApproval._can_user_act_now` already encodes all of that.
    """
    def gate(row, employee):
        method = getattr(row, method_name, None)
        if method is None:
            return False
        try:
            return bool(method())
        except Exception:
            # A malformed legacy row must not take the whole queue down.
            return False

    # The row's own method takes no employee, so the answer is a property of the
    # row: every approver named on it gets the same verdict. The personal queue
    # asks once and does not care, but the workload report asks about every named
    # approver in turn -- and without this it would run the model's rule (several
    # queries each) three times over for every leave approval in the company.
    gate.decides_per_row = True
    return gate


def permission_gate(feature, action):
    """
    For a workflow with no signatory layer at all.

    `TerminationApproval` has no layer table and its `approved_by` is an
    `HRMUser` rather than an employee, so there is genuinely no way to ask "am I
    the current approver". Gating on the module permission is the honest
    approximation, and the payload marks these rows `gated_by: 'permission'` so
    the UI can say so rather than implying a personal assignment.
    """
    def gate(row, employee, _feature=feature, _action=action):
        from manage_permissions.manage_permission_decorators import check_user_permission

        user = getattr(employee, 'user_account', None)
        if user is None:
            return False
        return check_user_permission(user, _feature, _action)

    return gate
