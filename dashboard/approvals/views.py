"""
Approval Center endpoints, HRM half.

Read-only, like ERP's. Approving still happens on each module's own endpoint,
where the model's `save()` re-runs the layer rules inside a transaction. A
dashboard that could mutate approvals would have to reimplement six different
sets of guards and keep them in step forever.

Gated on `approval-center`, a feature of its own rather than the union of the
six modules' permissions. The union would be grantable to almost nobody; any-of
would let someone holding only `investment:view` learn that resignations are
pending. What actually protects the data is the row filter -- a caller only sees
rows they are personally named on, or (for termination, which has no signatory
layer at all) rows their module permission already covers.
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

    @require_permission([F.APPROVAL_CENTER], [F.VIEW])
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

    @require_permission([F.APPROVAL_CENTER], [F.VIEW])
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
