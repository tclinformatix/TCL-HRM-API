"""
The AI assistant's read-only door into `dashboard.core`'s governed providers.

Nothing here computes a figure. Both actions below reuse the exact machinery
every dashboard tab already goes through -- `AnalyticsContext.build`,
`get_provider`, `ScopeFilter`, `AnalyticsViewSetMixin.serve` -- so an attendance
rate the AI reports is scoped, cached and computed by the identical code path
as the one a person sees on screen. The one thing this app adds is the
allowlist: `AnalyticsProvider.ai_summary` is `None` by default (see
`dashboard.core.provider`), so a provider is only reachable here once someone
has deliberately declared it safe for the assistant to query, however many
permissions the calling employee happens to hold.

Authentication is the ordinary DRF pipeline (`HRMJWTAuthentication`, wired
globally in settings) -- the AI service forwards the end user's own JWT, so
`request.user` here is the same person whose dashboard this would otherwise be,
and `AnalyticsContext.build` resolves their real company/location grant exactly
as it does for `dashboard`'s own endpoints. There is no separate "AI" identity
and no widened scope.
"""
import logging

from rest_framework import viewsets
from rest_framework.decorators import action
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from dashboard.core import params as param_utils
from dashboard.core.errors import AnalyticsError, BadParameter
from dashboard.core.provider import PROVIDERS
from dashboard.views.analytics_views import AnalyticsViewSetMixin

logger = logging.getLogger(__name__)


def _ai_datasets():
    """Provider classes explicitly declared safe for the AI assistant.

    Filters `PROVIDERS` by `ai_summary is not None` on every call rather than
    caching the result -- the registry only ever grows at import time (see
    `dashboard.core.provider.register`), so this costs nothing that matters
    and never needs invalidating.
    """
    return {key: cls for key, cls in PROVIDERS.items() if cls.ai_summary is not None}


class AIAccessViewSet(AnalyticsViewSetMixin, viewsets.ViewSet):
    """Two actions: what is there to ask, and asking it.

    No single `@require_permission` feature gates this viewset, deliberately --
    the datasets exposed here span more than one feature already (attendance
    today, payroll and leave as Phase 3's rollout continues) and will span more
    services later. Permission is decided per dataset, the same way the
    manifest decides per widget: each provider's own `requires` is checked by
    `is_permitted()`, and a dataset the caller may not see is omitted rather
    than flagged -- see `dashboard.manifest.catalog`'s module docstring for why
    that is the rule everywhere in this layer, not just here.
    """

    permission_classes = [IsAuthenticated]

    @action(detail=False, methods=['GET'], url_path='datasets')
    def datasets(self, request):
        try:
            context = self.get_analytics_context()
        except AnalyticsError as exc:
            return Response(exc.as_payload(), status=exc.status_code)

        entries = []
        for key, provider_cls in _ai_datasets().items():
            provider = provider_cls(context)
            if not provider.is_permitted():
                continue
            entries.append({
                'dataset': key,
                'summary': provider_cls.ai_summary,
                'metrics': [
                    {'name': m.name, 'unit': m.unit, 'definition': m.definition_key}
                    for m in provider_cls.ai_metrics
                ],
                'params': [
                    {'name': p.name, 'type': p.type, 'choices': list(p.choices or ()),
                     'required': p.required}
                    for p in provider_cls.ai_params
                ],
            })
        return Response({'datasets': entries})

    # `methods` here is vestigial -- `ai_access/urls.py` binds this action's
    # HTTP verb directly via `.as_view({'get': 'query'})` rather than a DRF
    # router, so this is documentation, not enforcement. Kept in sync with
    # the URLconf by hand; see that file's comment for why GET, not POST.
    @action(detail=False, methods=['GET'], url_path='query')
    def query(self, request):
        ai_datasets = _ai_datasets()
        dataset = param_utils.get_str(request.query_params, 'dataset')

        if not dataset or dataset not in ai_datasets:
            exc = BadParameter(
                f"{dataset!r} is not a dataset this endpoint exposes. "
                f"See GET /api/ai-access/datasets/ for what is available."
            )
            return Response(exc.as_payload(), status=exc.status_code)

        response = self.serve(dataset)

        # `serve()` already ran the provider and shaped every failure; this
        # only ever touches a genuine 200. `ai_strip` first, since a provider
        # that redacts something (see `LeaveSummaryProvider`) must never have
        # the redacted rows land back in via `?limit=` reordering them into
        # view -- stripping before truncating means truncation always sees
        # the already-safe shape.
        if response.status_code == 200:
            provider_cls = ai_datasets[dataset]
            response.data['data'] = provider_cls.ai_strip(response.data.get('data') or {})

            list_field = provider_cls.ai_list_field
            if list_field:
                try:
                    limit = param_utils.get_int(request.query_params, 'limit')
                except AnalyticsError as exc:
                    return Response(exc.as_payload(), status=exc.status_code)
                if limit is not None:
                    rows = (response.data.get('data') or {}).get(list_field)
                    if isinstance(rows, list) and len(rows) > limit:
                        response.data['data'][list_field] = rows[:limit]
                        response.data.setdefault('meta', {})['truncated'] = True

        return response
