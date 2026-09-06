"""
The shared view machinery for analytics endpoints.

`AnalyticsViewSetMixin.serve(key)` is the whole body of every analytics action.
An action therefore looks like this and nothing more:

    class AttendanceAnalyticsViewSet(AnalyticsViewSetMixin, viewsets.ViewSet):
        permission_classes = [IsAuthenticated]

        @require_permission([FEATURE_HR_DASHBOARD], ['view'])
        @action(detail=False, methods=['GET'], url_path='summary')
        def summary(self, request):
            return self.serve('attendance.summary')

Actions stay explicit rather than collapsing into one catch-all route, because
`manage_permissions/registry.py` is built from `@require_permission` evaluated
with LITERAL arguments at import time. A regex route with a dynamic feature name
would register nothing, and `sync_permissions` would then delete the permissions
it could no longer see a use for.

The decorator and the provider's `requires` are not redundant. The decorator is
coarse -- one feature/action pair, checked against the caller's own company. The
provider's `requires` is per-widget and expresses OR across several features,
which a decorator cannot. Both run.
"""
import logging

from rest_framework.response import Response

from dashboard.core.context import AnalyticsContext
from dashboard.core.errors import AnalyticsError, ScopeDenied
from dashboard.core.provider import get_provider

logger = logging.getLogger(__name__)


class AnalyticsViewSetMixin:
    """Builds the context, runs a provider, and shapes failures safely."""

    def get_analytics_context(self, **kwargs):
        return AnalyticsContext.build(self.request, **kwargs)

    def serve(self, provider_key, context=None, **build_kwargs):
        try:
            context = context or self.get_analytics_context(**build_kwargs)
            provider = get_provider(provider_key)(context)

            # Defence in depth. The decorator already ran; this catches the case
            # where a widget is reachable from several features and the decorator
            # could only name one of them.
            if not provider.is_permitted():
                raise ScopeDenied('You do not have access to this dashboard widget.')

            return Response(provider.run())

        except AnalyticsError as exc:
            return Response(exc.as_payload(), status=exc.status_code)
        except Exception:
            # Nothing internal reaches the client. The endpoints this replaces
            # returned `{'error': f'An error occurred: {str(e)}'}` with a 500,
            # handing out model names and SQL fragments to anyone who could
            # provoke a failure.
            logger.exception('Unhandled failure serving analytics provider %s', provider_key)
            return Response(
                {'error': 'The dashboard could not build this widget.',
                 'code': 'ProviderError'},
                status=500,
            )

    def serve_many(self, provider_keys, context=None, **build_kwargs):
        """
        Run several providers under one context and return them as a bundle.

        Used where a tab would otherwise make four round trips for four small
        cards. Providers the caller may not see are omitted rather than reported,
        and one provider failing does not take the others down -- a broken tile
        is better than a broken tab.
        """
        try:
            context = context or self.get_analytics_context(**build_kwargs)
        except AnalyticsError as exc:
            return Response(exc.as_payload(), status=exc.status_code)

        widgets = {}
        for key in provider_keys:
            try:
                provider = get_provider(key)(context)
                if not provider.is_permitted():
                    continue
                widgets[key] = provider.run()
            except AnalyticsError as exc:
                widgets[key] = {'data': None, 'error': exc.as_payload()}
            except Exception:
                logger.exception('Unhandled failure in bundled provider %s', key)
                widgets[key] = {
                    'data': None,
                    'error': {'error': 'This widget could not be built.',
                              'code': 'ProviderError'},
                }

        return Response({
            'widgets': widgets,
            'meta': {'filters_applied': context.filters_applied()},
        })
