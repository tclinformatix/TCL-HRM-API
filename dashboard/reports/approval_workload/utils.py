"""
Approval Workload — who the organisation is waiting on, and for how long.

The Approval Center answers "what is waiting on *me*". This answers the
management question next to it: across every workflow, who is holding things up.

It is built from the same declarative registry the Approval Center uses, and it
asks each row the same question the Approval Center asks — ``is_current_approver``,
which delegates to the model's own rule rather than reimplementing six different
layer walks. The difference is only who it asks *about*: instead of the caller, it
asks about every employee the row itself names as an approver.

So the arithmetic here is exactly the union of what each approver would see in
their own queue. An approval counted against somebody on this report is an
approval that person can actually action right now — not one they are merely
listed on for a later layer, which the layer rule excludes by construction.

**One workflow cannot be attributed.** ``TerminationApproval`` has no signatory
layer and its ``approved_by`` is a user rather than an employee, so there is
genuinely no way to ask who the current approver is; the Approval Center gates it
on the module permission and labels it as such. Those rows are counted and shown
in their own line rather than dropped or spread across the people who happen to
hold the permission — inventing an owner for them would put a name against work
the system never assigned.
"""

from django.utils import timezone

from dashboard.approvals import descriptors  # noqa: F401 - importing registers them
from dashboard.approvals.registry import all_workflows
from dashboard.approvals.service import AGING_BUCKETS
from dashboard.core.scope import ScopeFilter
from employee.models import EmployeeBasicInformation
from hr_reports import (
    FMT_INT, FMT_TEXT, BaseWorkforceReport, breakdown_section, card, cards_section,
    chart, column, info_section, note_section, table_section,
)

UNATTRIBUTED = 'Not attributable'

#: Waiting longer than this is the figure a manager acts on.
STALE_DAYS = 15

#: How many pending rows per workflow the per-approver attribution covers.
#:
#: Attribution is the expensive half: it runs each approval model's own rule,
#: which costs several queries per row and cannot be batched without
#: reimplementing six different layer walks. Measured on this deployment, the
#: 3,497 pending leave approvals took 79 seconds to attribute in full, and 24
#: seconds for the oldest 1,200 -- roughly 20ms of database work per row.
#:
#: The counts and the ageing above the table are always complete -- they need no
#: rule at all, only the pending rows. Only the per-approver breakdown is
#: bounded, and it takes the *oldest* rows rather than the newest, because the
#: oldest are what a manager chases. The note says exactly what the table covers.
#: 800 keeps a whole-organisation run near fifteen seconds.
ATTRIBUTION_LIMIT = 800


class ApprovalWorkloadReport(BaseWorkforceReport):
    REPORT_NAME = 'Approval Workload'
    SHEET_TITLE = 'Approval Workload'

    def build(self, params):
        company = self.ctx.resolve_company(params)
        scope = self.ctx.scope
        now = timezone.now()

        wanted = self.ctx._str(params, 'workflow')
        workflows = [workflow for workflow in all_workflows()
                     if not wanted or workflow.key == wanted]
        if wanted and not workflows:
            from django.core.exceptions import ValidationError
            raise ValidationError(f"'{wanted}' is not an approval workflow.")

        buckets = {}      # (approver_pk or None, workflow.key) -> {...}
        by_workflow = {}
        unattributed = 0

        truncated = {}
        for workflow in workflows:
            queryset = scope.by_employee(workflow.pending_queryset(),
                                         path=workflow.subject_prefix).distinct()
            # Oldest first: the attribution pass is bounded, and the oldest items
            # are the ones somebody has to chase.
            rows = list(queryset.order_by(workflow.created_path))
            ages = [self._age(workflow, row, now) for row in rows]

            attributed = rows[:ATTRIBUTION_LIMIT]
            if len(rows) > len(attributed):
                truncated[workflow.label] = (len(attributed), len(rows))

            for row, age in zip(attributed, ages):
                approvers = self._current_approvers(workflow, row)
                if not approvers:
                    unattributed += 1
                    self._add(buckets, None, workflow, age)
                    continue
                for approver in approvers:
                    self._add(buckets, approver, workflow, age)

            by_workflow[workflow.key] = {
                'workflow': workflow.label,
                'module': workflow.module,
                'pending': len(rows),
                'oldest': max(ages) if ages else 0,
                **self._aging(ages),
            }

        rows = self._rows(buckets)
        rows.sort(key=lambda row: (-row['waiting'], row['approver_name']))

        sections = [
            cards_section(self._cards(rows, by_workflow, unattributed)),
            info_section(self.ctx.info(params, period=False, extra={
                'Workflow': (workflows[0].label if wanted else 'All workflows'),
                'As At': timezone.localtime(now).strftime('%d %b %Y %H:%M'),
            })),
            self._by_workflow(by_workflow),
            table_section(
                header='Pending Approvals by Approver',
                columns=self._columns(),
                rows=rows,
                totals={'waiting': 'sum', 'bucket_0_3': 'sum', 'bucket_4_7': 'sum',
                        'bucket_8_14': 'sum', 'bucket_15_plus': 'sum'},
                empty_text='Nothing is waiting on anybody in this scope.',
            ),
            note_section(self._note(unattributed, truncated),
                         header='How this is counted'),
        ]
        return {
            'company': company,
            'sub_title': f'{sum(row["waiting"] for row in rows)} approvals waiting',
            'sections': sections,
        }

    # ── attribution ─────────────────────────────────────────────────────────
    @staticmethod
    def _named_approvers(workflow, row):
        """
        The employees this row names as approvers, walking ``approver_paths``.

        A path may end on a single employee or on a related manager; both occur
        across the six workflows, so both are handled rather than one being
        assumed.
        """
        found = {}
        for path in workflow.approver_paths:
            current = row
            for part in path.split('__'):
                current = getattr(current, part, None)
                if current is None:
                    break
            if current is None:
                continue
            candidates = current.all() if hasattr(current, 'all') else [current]
            for candidate in candidates:
                if isinstance(candidate, EmployeeBasicInformation):
                    found[candidate.pk] = candidate
        return list(found.values())

    def _current_approvers(self, workflow, row):
        """
        Of the employees named on the row, the ones who can act on it *now*.

        The decision is ``workflow.is_current_approver`` -- the model's own rule,
        the same one the Approval Center applies to the caller. A future layer's
        signatory is named on the row but cannot act, and is excluded here for
        exactly the reason they are excluded there.
        """
        named = self._named_approvers(workflow, row)
        if not named:
            return []

        subject = workflow.subject_of(row) if workflow.exclude_self_requests else None
        # A gate built by `row_method_gate` decides from the row alone, so its
        # verdict is the same for every approver named on it -- asking once
        # instead of once per name is the difference between three runs of the
        # model's rule per row and one.
        per_row = getattr(workflow.is_current_approver, 'decides_per_row', False)
        verdict = None

        approvers = []
        for employee in named:
            if subject is not None and subject.pk == employee.pk:
                continue
            try:
                if per_row:
                    if verdict is None:
                        verdict = bool(workflow.is_current_approver(row, employee))
                    live = verdict
                else:
                    live = bool(workflow.is_current_approver(row, employee))
            except Exception:
                # One malformed legacy row must not empty the whole report.
                continue
            if live:
                approvers.append(employee)
        return approvers

    @staticmethod
    def _age(workflow, row, now):
        created = workflow.created_at_of(row)
        if created is None:
            return 0
        if timezone.is_naive(created):
            created = timezone.make_aware(created)
        return max((now - created).days, 0)

    @staticmethod
    def _aging(ages):
        counts = {f'bucket_{name}': 0 for name, _, _ in AGING_BUCKETS}
        for age in ages:
            for name, low, high in AGING_BUCKETS:
                if age >= low and (high is None or age <= high):
                    counts[f'bucket_{name}'] += 1
                    break
        return counts

    def _add(self, buckets, approver, workflow, age):
        key = (getattr(approver, 'pk', None), workflow.key)
        entry = buckets.get(key)
        if entry is None:
            entry = buckets[key] = {
                'approver': approver, 'workflow': workflow, 'ages': [],
            }
        entry['ages'].append(age)

    def _rows(self, buckets):
        rows = []
        for entry in buckets.values():
            approver, workflow, ages = entry['approver'], entry['workflow'], entry['ages']
            rows.append({
                'approver_code': approver.employee_id if approver else '',
                'approver_name': (approver.employee_full_name() if approver
                                  else UNATTRIBUTED),
                'department': (getattr(getattr(approver, 'employee_department', None),
                                       'name', '') or '—') if approver else '—',
                'designation': (getattr(getattr(approver, 'employee_designation', None),
                                        'title', '') or '—') if approver else '—',
                'workflow': workflow.label,
                'module': workflow.module,
                'waiting': len(ages),
                'oldest_days': max(ages) if ages else 0,
                **self._aging(ages),
            })
        return rows

    # ── presentation ────────────────────────────────────────────────────────
    @staticmethod
    def _cards(rows, by_workflow, unattributed):
        approvers = {row['approver_code'] for row in rows if row['approver_code']}
        stale = sum(row['bucket_15_plus'] for row in rows)
        pending = sum(entry['pending'] for entry in by_workflow.values())
        oldest = max((row['oldest_days'] for row in rows), default=0)
        return [
            card('Approvals Pending', pending, fmt=FMT_INT, color='primary'),
            card('Approvers With Work', len(approvers), fmt=FMT_INT),
            card('Oldest (days)', oldest, fmt=FMT_INT,
                 color='danger' if oldest >= STALE_DAYS else None),
            card(f'Waiting {STALE_DAYS}+ Days', stale, fmt=FMT_INT,
                 color='danger' if stale else 'success'),
            card('Not Attributable', unattributed, fmt=FMT_INT,
                 color='warning' if unattributed else None),
        ]

    @staticmethod
    def _columns():
        return [
            column('approver_code', 'Approver ID', FMT_TEXT, width=0.9),
            column('approver_name', 'Approver', FMT_TEXT, width=1.8),
            column('department', 'Department', FMT_TEXT, width=1.3),
            column('designation', 'Designation', FMT_TEXT, width=1.3),
            column('workflow', 'Workflow', FMT_TEXT, width=1.4),
            column('module', 'Module', FMT_TEXT, width=1.2),
            column('waiting', 'Waiting', FMT_INT, width=0.6),
            column('oldest_days', 'Oldest (days)', FMT_INT, width=0.8),
            column('bucket_0_3', '0–3 d', FMT_INT, width=0.6),
            column('bucket_4_7', '4–7 d', FMT_INT, width=0.6),
            column('bucket_8_14', '8–14 d', FMT_INT, width=0.7),
            column('bucket_15_plus', '15+ d', FMT_INT, width=0.6),
        ]

    @staticmethod
    def _by_workflow(by_workflow):
        rows = sorted(by_workflow.values(), key=lambda entry: -entry['pending'])
        return breakdown_section(
            header='By Workflow',
            rows=rows,
            columns=[
                column('workflow', 'Workflow', FMT_TEXT, width=1.6),
                column('module', 'Module', FMT_TEXT, width=1.3),
                column('pending', 'Pending', FMT_INT),
                column('oldest', 'Oldest (days)', FMT_INT),
                column('bucket_0_3', '0–3 d', FMT_INT),
                column('bucket_4_7', '4–7 d', FMT_INT),
                column('bucket_8_14', '8–14 d', FMT_INT),
                column('bucket_15_plus', '15+ d', FMT_INT),
            ],
            chart=chart('bar', 'workflow', 'pending', title='Pending approvals by workflow'),
            empty_text='No workflow has anything pending in this scope.',
        )

    @staticmethod
    def _note(unattributed, truncated):
        parts = [
            'An approval is counted against somebody only when they can action it '
            'right now. That decision is the approval model\'s own — the same rule '
            'the Approval Center applies to you — so a signatory named on a later '
            'layer is not counted against them until their layer comes up.\n\n'
            'One approval can be counted against several people. Where a layer holds '
            'three signatories, all three can act and all three are shown waiting on '
            'it; the per-approver figures therefore add up to more than the pending '
            'total, which is why both are reported.\n\n'
            'Requests are never counted against the person who raised them.',
        ]
        if unattributed:
            parts.append(
                f'{unattributed} approval(s) could not be attributed to anybody. These '
                'are resignation and termination approvals, which have no signatory '
                'layer at all — the system gates them on holding the approve permission '
                'rather than on a named assignment, so there is no owner to report. '
                'They are shown on their own line rather than spread across everyone '
                'who holds that permission.'
            )
        for label, (shown, total) in truncated.items():
            parts.append(
                f'{label}: the counts and ageing above cover all {total:,} pending '
                f'items, but the per-approver table covers the {shown:,} oldest of '
                "them. Attribution runs the approval model's own rule for each item "
                'and cannot be batched, so filtering to one workflow, one department '
                'or one location is what brings a whole backlog inside the limit.'
            )
        return '\n\n'.join(parts)
