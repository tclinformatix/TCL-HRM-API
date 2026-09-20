"""
Approval Center endpoints, HRM half.

Read-only, like ERP's. Approving still happens on each module's own endpoint,
where the model's `save()` re-runs the layer rules inside a transaction. A
dashboard that could mutate approvals would have to reimplement six different
sets of guards and keep them in step forever.

Reachable by anyone who can open a dashboard: `approval-center:view` OR
`analytics:view`.

`approval-center:view` alone is what made this panel missing for most of the
people it exists for. Work arrives in this queue by SIGNATORY MEMBERSHIP, which
is configured in each module's signatory screen and grants no permission as a
side effect -- so an approver with eight layers to their name opened the
workspace to no Approval Center at all, while the requests sat waiting on them.
The screen was gated on something unrelated to the thing that fills it.

Widening it changes nothing about what the data is protected by, which was
always the row filter and not the feature: a caller only sees rows they are
personally named on, or (for termination, which has no signatory layer at all)
rows their module permission already covers -- and that permission is still
checked, per row, by `permission_gate`. Someone with neither signatory rows nor
an approval grant now gets an empty panel instead of a 403.
"""
import logging

from rest_framework import viewsets
from rest_framework.decorators import action
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from manage_permissions.manage_permission_decorators import require_permission

from dashboard.core import features as F
from dashboard.core import params as param_utils
from dashboard.core.context import AnalyticsContext
from dashboard.core.errors import AnalyticsError

from .registry import WORKFLOWS
from .service import ApprovalCenterService

logger = logging.getLogger(__name__)


class ApprovalCenterViewSet(viewsets.ViewSet):

    permission_classes = [IsAuthenticated]

    def _service(self, request):
        return ApprovalCenterService(AnalyticsContext.build(request))

    @require_permission([F.APPROVAL_CENTER, F.ANALYTICS], [F.VIEW])
    @action(detail=False, methods=['GET'], url_path='summary')
    def summary(self, request):
        try:
            return Response(self._service(request).summary())
        except AnalyticsError as exc:
            return Response(exc.as_payload(), status=exc.status_code)
        except Exception:
            logger.exception('Approval Center summary failed')
            return Response(
                {'error': 'The approval summary could not be built.',
                 'code': 'ProviderError'},
                status=500,
            )

    @require_permission([F.APPROVAL_CENTER, F.ANALYTICS], [F.VIEW])
    @action(detail=False, methods=['GET'], url_path='queue')
    def queue(self, request):
        try:
            limit, offset = param_utils.get_pagination(request.query_params)
            workflow = param_utils.get_str(
                request.query_params, 'workflow', choices=tuple(WORKFLOWS),
            )
            sort = param_utils.get_str(
                request.query_params, 'sort', default='age', choices=('age', 'recent'),
            )
            return Response(self._service(request).queue(
                workflow_key=workflow, limit=limit, offset=offset, sort=sort,
            ))
        except AnalyticsError as exc:
            return Response(exc.as_payload(), status=exc.status_code)
        except Exception:
            logger.exception('Approval Center queue failed')
            return Response(
                {'error': 'The approval queue could not be built.',
                 'code': 'ProviderError'},
                status=500,
            )
