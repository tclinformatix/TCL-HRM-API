"""
The tab manifest and the user's dashboard preferences.

The manifest is the one call the workspace makes before it can render anything:
it answers "which tabs do I get, which widgets are in them, where do I fetch
each one, and what may I download". Everything after that is a widget fetch.

It is served by HRM even for ERP tabs. HRM owns `Feature`, `Action`,
`Permission` and `Role`; ERP has no permission tables at all and round-trips
every check back to HRM over HMAC, so an ERP-served manifest would be
HRM -> HTTP -> HRM. One JWT works on both hosts, so one manifest is enough.

Cost: one Redis GET for the caller's entire permission set, one query each for
the company and location names, and one for the preference row. Deciding forty
widgets costs the same as deciding one.
"""
import logging

from django.utils.cache import patch_cache_control, patch_vary_headers
from django.utils.http import quote_etag
from rest_framework import status, viewsets
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from business_company.models import Company, CompanyDepartment, CompanyLocation
from manage_permissions.cache import get_version as get_permission_version
from manage_permissions.manage_permission_decorators import require_permission
from rest_framework.decorators import action

from dashboard.core import features as F
from dashboard.core.context import AnalyticsContext
from dashboard.core.errors import AnalyticsError
from dashboard.core.services import base_urls
from dashboard.manifest import catalog
from dashboard.models import UserDashboardPreference
from dashboard.providers.self_service import identity

logger = logging.getLogger(__name__)


def _private(response):
    """
    Mark a response as one reader's, for every cache between here and them.

    The ETag now varies per user, so a correct cache cannot confuse two callers.
    This is for the ones that never get as far as comparing it: a 200 carrying
    an `ETag` and no `Cache-Control` is heuristically cacheable, and a browser
    keys its store by URL -- not by the `Authorization` header that is the only
    thing telling these requests apart. `private` keeps it out of any shared
    cache, `no-cache` allows it to be stored but forces revalidation (which is
    what preserves the 304 this endpoint exists to serve), and `Vary` states the
    headers the answer actually depends on.

    `patch_vary_headers` merges rather than assigns, so the `Accept` that DRF's
    content negotiation adds later survives.
    """
    patch_cache_control(response, private=True, no_cache=True)
    patch_vary_headers(response, ('Authorization', 'Cookie'))
    return response


def _preferences_for(user):
    return UserDashboardPreference.objects.filter(user=user).first()


def _preferences_payload(preference):
    if preference is None:
        return {'default_tab': '', 'pinned_widgets': {}, 'saved_filters': {}, 'updated_at': None}
    return {
        'default_tab': preference.default_tab,
        'pinned_widgets': preference.pinned_widgets or {},
        'saved_filters': preference.saved_filters or {},
        'updated_at': preference.updated_at.isoformat() if preference.updated_at else None,
    }


class DashboardManifestViewSet(viewsets.ViewSet):
    """`GET /api/dashboard/manifest/`"""

    permission_classes = [IsAuthenticated]

    @require_permission([F.ANALYTICS], [F.VIEW])
    @action(detail=False, methods=['GET'], url_path='manifest')
    def manifest(self, request):
        try:
            context = AnalyticsContext.build(request)
        except AnalyticsError as exc:
            return Response(exc.as_payload(), status=exc.status_code)

        preference = _preferences_for(request.user)

        # The ETag covers everything that can change the answer, and the first
        # of those is WHO IS ASKING.
        #
        # It did not, and that was a cross-user identity leak. The key was built
        # from the global permission version, the catalogue version, the
        # selected company and the preference timestamp -- not one of which
        # varies by user, so two colleagues in one company with no saved
        # preference produced byte-identical ETags. This response carries
        # `user.employee_id`, `user.username` and the whole `identity()` block,
        # and the URL is the same for everyone; a browser holding the first
        # user's copy revalidated, was told 304 Not Modified, and served the
        # first user's name, photo and employee id to the second. Every
        # dashboard that greets the reader from `manifest.user` showed the wrong
        # person. The Employee Workspace did not, because it reads `me.summary`
        # -- a `SelfServiceProvider`, uncached and resolved from `request.user`
        # -- which is why the fault looked like it was in the other pages.
        #
        # `user.pk` is the identity the payload is built from. The employee id
        # rides along so that relinking a profile to a different employee also
        # retires the copy, since that changes the body without touching
        # anything else in this key.
        #
        # A 304 is still the difference between the workspace costing one Redis
        # GET per navigation and costing a full rebuild -- it just has to be the
        # same reader's 304 now.
        etag = quote_etag(
            'u{}-e{}-perm{}-cat{}-c{}-pref{}'.format(
                getattr(request.user, 'pk', 'anon'),
                context.employee_id or 'none',
                get_permission_version(),
                catalog.CATALOG_VERSION,
                context.company_id or 'all',
                preference.updated_at.timestamp() if preference else 0,
            )
        )
        if request.headers.get('If-None-Match') == etag:
            return _private(
                Response(status=status.HTTP_304_NOT_MODIFIED, headers={'ETag': etag})
            )

        payload = catalog.serialize(
            context,
            base_urls=base_urls(),
            preferences=_preferences_payload(preference),
        )
        payload['user'] = {
            'employee_id': context.employee_id,
            'username': getattr(request.user, 'username', None),
            'is_superuser': context.is_superuser,
            # Who the caller IS, not just what they are called by the auth table.
            #
            # Every analytics page greets the reader, and until this existed the
            # only name available was `username` -- which in this deployment is
            # the employee id, so the HR page opened with "Good evening,
            # TCL10001". The employee workspace had a real name because it reads
            # `me.summary`; the HR page does not fetch that and should not start
            # a second request for a line of text. So the manifest, which every
            # page already calls once, carries the identity.
            #
            # `identity()` is the no-extra-query half of the workspace's own
            # person payload -- same fields, same source, so the two pages cannot
            # disagree about who you are.
            'employee': (
                identity(context.employee, request=request, as_of=context.as_of)
                if context.employee is not None else None
            ),
        }
        payload['scope'] = self._scope_payload(context)
        payload['preferences'] = _preferences_payload(preference)

        # Introspection for administrators only. Naming a denied tab tells the
        # caller the feature exists and what its slug is, which is precisely the
        # inference the scope rules exist to prevent -- so it is gated on the
        # same `analysis` action the hierarchy module uses for its own
        # diagnostics endpoints.
        if request.query_params.get('explain') and context.has(F.ANALYTICS, F.ANALYSIS):
            visible = {entry['key'] for entry in payload['tabs']}
            payload['denied_tabs'] = [
                {'key': tab.key, 'label': tab.label,
                 'requires': sorted({f'{f}:{a}' for w in tab.widgets for f, a in w.requires})}
                for tab in catalog.TABS if tab.key not in visible
            ]

        return _private(Response(payload, headers={'ETag': etag}))

    @staticmethod
    def _scope_payload(context):
        """
        The companies and locations the caller may pick between.

        Built from the ids the context already resolved, so the grant is
        computed once per request. Only permitted rows appear -- an unauthorised
        company must not be selectable, and must not be namable either.
        """
        companies = list(
            Company.objects.filter(id__in=context.company_ids)
            .values('id', 'name').order_by('name')
        ) if context.company_ids else []

        locations = list(
            CompanyLocation.objects.filter(id__in=context.location_ids)
            .values('id', 'name', 'company_id').order_by('name')
        ) if context.location_ids else []

        # Departments are not a permission dimension in NEXORA -- there is no
        # department grant -- so they are derived from the companies the caller
        # already holds. Listing them here rather than from a separate endpoint
        # keeps that derivation in one place: a department of a company outside
        # the grant is not namable.
        departments = list(
            CompanyDepartment.objects.filter(company_id__in=context.company_ids)
            .values('id', 'name', 'company_id', 'location_id').order_by('name')
        ) if context.company_ids else []

        return {
            'companies': companies,
            'locations': locations,
            'departments': departments,
            'selected_company': context.company_id,
            'selected_location': context.location_id,
            'default_company': context.company_id or (
                getattr(getattr(context.employee, 'employee_company', None), 'id', None)
            ),
        }


class DashboardPreferenceViewSet(viewsets.ViewSet):
    """
    `GET|PUT|PATCH /api/dashboard/preferences/`

    Stored server-side rather than in `localStorage` so the landing tab follows
    the user between devices. The row is created on first write, never on login.
    """

    permission_classes = [IsAuthenticated]

    @require_permission([F.ANALYTICS], [F.VIEW])
    def retrieve(self, request):
        return Response(_preferences_payload(_preferences_for(request.user)))

    @require_permission([F.ANALYTICS], [F.VIEW])
    def update(self, request):
        preference, _ = UserDashboardPreference.objects.get_or_create(user=request.user)

        if 'default_tab' in request.data:
            preference.default_tab = (request.data.get('default_tab') or '').strip()
        for field_name in ('pinned_widgets', 'saved_filters'):
            if field_name in request.data:
                value = request.data.get(field_name)
                if not isinstance(value, dict):
                    return Response(
                        {'error': f"'{field_name}' must be an object keyed by tab.",
                         'code': 'BadParameter'},
                        status=status.HTTP_400_BAD_REQUEST,
                    )
                setattr(preference, field_name, value)

        try:
            preference.full_clean()
        except Exception as exc:
            detail = getattr(exc, 'message_dict', None) or str(exc)
            return Response({'error': detail, 'code': 'BadParameter'},
                            status=status.HTTP_400_BAD_REQUEST)

        preference.save()
        return Response(_preferences_payload(preference))
