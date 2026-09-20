"""
The Approval Center's HRM half.

Produces exactly the envelope ERP's half produces, so the frontend panel
concatenates the two services' `groups` and sums their `total` without knowing
which module a row came from.

The shape mirrors ERP's deliberately: a bounded SQL prefilter for "rows where I
am named as an approver", then the authorisation decision in Python by
delegating to each model's own method. Doing the decision in SQL would mean
reimplementing six different layer-walk rules and keeping them in step with the
originals forever -- and leave's rule alone spans policy flags, line managers,
department leads and a highest-layer override.

The prefilter is what keeps that cheap. An approver is named on tens of rows,
not thousands, so `is_current_approver` runs over a small set.

Still read-only. Rows now carry an `actions` block naming the owning module's own
approve and reject endpoints, so the panel can offer the buttons -- but the
approval itself is performed by that module, inside its own transaction, with its
own guards re-run. Naming an endpoint is not reimplementing it, and this service
holds no approval logic of its own.
"""
import logging

from django.db.models import Q
from django.utils import timezone

from dashboard.core.scope import ScopeFilter

from . import descriptors  # noqa: F401 - importing registers the workflows
from .registry import all_workflows, get as get_workflow

logger = logging.getLogger(__name__)

SERVICE = 'hrm'
QUEUE_PATH = '/api/dashboard/approvals/queue/'

AGING_BUCKETS = (
    ('0_3', 0, 3),
    ('4_7', 4, 7),
    ('8_14', 8, 14),
    ('15_plus', 15, None),
)


class ApprovalCenterService:
    """Summary and queue reads for one caller."""

    def __init__(self, context, now=None):
        self.context = context
        self.scope = ScopeFilter(context)
        self.now = now or timezone.now()

    # ------------------------------------------------------------------

    def visible_workflows(self):
        """
        The workflows whose queue this caller is allowed to be shown.

        Two ways in, and the first one is the fix for a panel that was empty for
        the people it is for:

        **Being named as an approver.** A workflow with `approver_paths` is
        prefiltered by `_named_approver` to rows that name the caller in one of
        those columns, and then decided per row by the model's own rule. So
        membership of the signatory layer IS the authorisation, and requiring a
        *feature grant on top of it* only ever subtracted. It subtracted a lot:
        signatory layers are configured in each module's signatory screen, with
        no permission granted as a side effect, so somebody added to the
        investment and transfer layers holds neither `investment-approval` nor
        `employee-working-location-transfer-approval` and saw neither queue --
        while the requests genuinely sat waiting on them. That is the reported
        "I am in the signatory layer for several modules and they do not appear".

        **Holding the module's grant.** Still the only way in for a workflow
        with NO approver column -- termination, whose `approved_by` is an
        `HRMUser` and whose gate is `permission_gate`. There the row filter
        cannot narrow anything, so the permission has to, and it does: both here
        and again per row.
        """
        return [
            workflow for workflow in all_workflows()
            if workflow.approver_paths or self.context.has_any(workflow.requires)
        ]

    def actionable(self, workflow):
        """Rows of one workflow the caller can act on right now."""
        employee = self.context.employee
        if employee is None:
            return []

        queryset = workflow.pending_queryset()
        queryset = self._scoped(queryset, workflow)
        queryset = self._named_approver(queryset, workflow)
        if queryset is None:
            return []

        rows = list(queryset.distinct())
        actionable = []
        for row in rows:
            if workflow.exclude_self_requests:
                subject = workflow.subject_of(row)
                if subject is not None and subject.pk == employee.pk:
                    continue
            try:
                if workflow.is_current_approver(row, employee):
                    actionable.append(row)
            except Exception:
                # One malformed legacy row must not empty the whole queue.
                logger.exception(
                    'Approval gate failed for %s row %s', workflow.key, row.pk,
                )
        return actionable

    def _scoped(self, queryset, workflow):
        """
        Company and location scoping, through the subject employee.

        The endpoint this replaces applied none at all: anyone holding the
        approve permission saw every pending request in every company.
        """
        return self.scope.by_employee(queryset, path=workflow.subject_prefix)

    def _named_approver(self, queryset, workflow):
        """
        Cheap SQL prefilter: rows that name the caller anywhere as an approver.

        Not the authorisation decision -- `is_current_approver` is. This exists
        so that decision runs over tens of rows rather than every pending
        approval in the company.

        A workflow with no approver column (termination) has nothing to filter
        on, so the permission gate carries it alone; that is why it returns the
        queryset unchanged rather than `none()`.
        """
        if not workflow.approver_paths:
            return queryset

        predicate = Q()
        for path in workflow.approver_paths:
            predicate |= Q(**{path: self.context.employee})
        return queryset.filter(predicate)

    # ------------------------------------------------------------------

    def age_days(self, row, workflow):
        created = workflow.created_at_of(row)
        if created is None:
            return 0
        if timezone.is_naive(created):
            created = timezone.make_aware(created)
        return max((self.now - created).days, 0)

    def summary(self):
        groups = []
        total = 0

        for workflow in self.visible_workflows():
            rows = self.actionable(workflow)
            if not rows:
                continue
            ages = [self.age_days(row, workflow) for row in rows]
            total += len(rows)
            groups.append({
                'key': workflow.key,
                'label': workflow.label,
                'module': workflow.module,
                'count': len(rows),
                'oldest_days': max(ages) if ages else 0,
                'aging': self._aging(ages),
                'queue_url': f'{QUEUE_PATH}?workflow={workflow.key}',
                **workflow.extra,
            })

        groups.sort(key=lambda entry: (-entry['count'], entry['label']))
        return self._envelope({'total': total, 'groups': groups})

    def queue(self, workflow_key=None, limit=25, offset=0, sort='age'):
        workflows = self.visible_workflows()
        if workflow_key:
            workflow = get_workflow(workflow_key)
            workflows = [workflow] if workflow in workflows else []

        collected = []
        for workflow in workflows:
            for row in self.actionable(workflow):
                collected.append((workflow, row))

        collected.sort(
            key=lambda pair: self.age_days(pair[1], pair[0]),
            reverse=(sort == 'age'),
        )

        total = len(collected)
        page = collected[offset:offset + limit]
        return self._envelope({
            'total': total,
            'limit': limit,
            'offset': offset,
            'rows': [self._serialise(workflow, row) for workflow, row in page],
        })

    # ------------------------------------------------------------------

    def _serialise(self, workflow, row):
        parent = workflow.parent_of(row)
        subject = workflow.subject_of(row)
        created = workflow.created_at_of(row)

        return {
            'source': SERVICE,
            'module': workflow.module,
            'workflow': workflow.key,
            'label': workflow.label,
            'approval_id': row.pk,
            'record_id': getattr(parent, 'pk', None),
            'title': self._safe(workflow.title, row) or workflow.label,
            'subtitle': self._safe(workflow.subtitle, row) or '',
            'requested_by': (
                subject.employee_full_name()
                if subject is not None and callable(getattr(subject, 'employee_full_name', None))
                else ''
            ),
            'requested_at': created.isoformat() if created else None,
            'age_days': self.age_days(row, workflow),
            # Relative. The old endpoint baked DEVELOPMENT_BASE_LINK /
            # PRODUCTION_BASE_LINK into the body off an environment variable read
            # inside every loop iteration.
            'deep_link': (
                workflow.deep_link.format(parent_pk=getattr(parent, 'pk', ''))
                if parent is not None else None
            ),
            # Where Approve and Reject post to, matching the shape ERP's half
            # already emits so the panel has one contract across both services.
            # These are the owning module's own endpoints: this service names
            # them, it does not perform the approval, so the layer rules and the
            # re-authorisation still happen exactly where they always did.
            'actions': workflow.actions.serialize(
                approval_pk=row.pk, parent_pk=getattr(parent, 'pk', ''),
            ),
            **workflow.extra,
        }

    @staticmethod
    def _safe(builder, row):
        """A title that raises must not take the queue down with it."""
        if builder is None:
            return None
        try:
            return builder(row)
        except Exception:
            logger.debug('Could not build a label for %s', row, exc_info=True)
            return None

    @staticmethod
    def _aging(ages):
        buckets = {name: 0 for name, _, _ in AGING_BUCKETS}
        for age in ages:
            for name, low, high in AGING_BUCKETS:
                if age >= low and (high is None or age <= high):
                    buckets[name] += 1
                    break
        return buckets

    @staticmethod
    def _envelope(data):
        return {
            'service': SERVICE,
            'generated_at': timezone.now().isoformat(),
            'is_stale': False,
            'cache': 'bypass',
            **data,
        }
