"""
The request-scoped value object every analytics provider is built from.

`AnalyticsContext` answers three questions once per request, so that no provider
has to ask them again:

  1. Which companies and locations may this caller see?
  2. Which permissions do they hold?
  3. What window and filters did they ask for?

It does NOT replace `PrivateUserData` -- it is built from it. The point is that
`PrivateUserData` answers question 1 and `manage_permissions.cache` answers
question 2, and before this every dashboard endpoint wired the two together by
hand (or, in four of the six existing actions, forgot to).

Cost per request: `PrivateUserData._get_user_company_and_location` is memoised
on the request object, and `get_effective_set` is a single Redis GET returning
the caller's entire `{"feature:action"}` surface. So a tab manifest that has to
decide 40 widgets costs the same as one that decides one.
"""
from dataclasses import dataclass, field
from datetime import date

from manage_permissions.cache import get_effective_set
from system_manager.utils.private_user_data import PrivateUserData

from . import params as param_utils
from . import periods
from .errors import ScopeDenied


@dataclass(frozen=True)
class AnalyticsContext:
    """Everything a provider needs, resolved once and immutable thereafter."""

    request: object
    user: object

    # The caller's own employee record. `None` for a superuser or service
    # account with no linked profile -- `HRMUser.employee_profile` is nullable,
    # and the old dashboard dereferenced it unguarded in three places.
    employee: object = None

    # The full grant. Never narrowed by a query parameter.
    company_ids: tuple = ()
    location_ids: tuple = ()

    permissions: frozenset = frozenset()
    is_superuser: bool = False

    # The caller's current selection, always a subset of the grant.
    company_id: int = None
    location_id: int = None
    department_id: int = None

    date_from: date = None
    date_to: date = None
    as_of: date = None
    granularity: str = 'day'
    refresh: bool = False

    extra: dict = field(default_factory=dict)

    # ------------------------------------------------------------------
    # construction

    @classmethod
    def build(cls, request, *, default_period=periods.MONTHLY, today=None):
        user = request.user
        query = request.query_params if hasattr(request, 'query_params') else request.GET

        company_ids, location_ids = PrivateUserData._get_user_company_and_location(
            request, only_id=True,
        )
        company_ids = tuple(company_ids or ())
        location_ids = tuple(location_ids or ())

        employee = getattr(user, 'employee_profile', None)
        is_superuser = bool(getattr(user, 'is_superuser', False))

        company_id = param_utils.get_int(query, 'company')
        if company_id is None:
            company_id = param_utils.get_int(query, 'company_id')
        location_id = param_utils.get_int(query, 'company_location')
        if location_id is None:
            location_id = param_utils.get_int(query, 'location')
        department_id = param_utils.get_int(query, 'department')

        # Validate the selection against the grant BEFORE anything reads it.
        # A caller who names a company they do not hold gets 403, not an empty
        # result set -- an empty result set is indistinguishable from "that
        # company has no data", which is itself a disclosure.
        if company_id is not None and company_id not in company_ids:
            raise ScopeDenied('You do not have access to the requested company.')
        if location_id is not None and location_id not in location_ids:
            raise ScopeDenied('You do not have access to the requested location.')

        # Permission scope follows the same rule the decorator uses: the caller's
        # selected company, falling back to their own. `None` means "any grant,
        # regardless of the company it is scoped to", which is the right answer
        # for a caller who has not chosen a company yet.
        permission_company_id = company_id
        if permission_company_id is None and employee is not None:
            permission_company_id = getattr(
                getattr(employee, 'employee_company', None), 'id', None,
            )

        permissions = frozenset(get_effective_set(user, permission_company_id) or ())

        period_type = param_utils.get_str(
            query, 'period', default=default_period, choices=periods.PERIOD_TYPES,
        )
        date_from, date_to = periods.resolve_range(
            date_from=param_utils.get_date(query, 'date_from'),
            date_to=param_utils.get_date(query, 'date_to'),
            period_type=period_type,
            today=today,
        )
        as_of = param_utils.get_date(query, 'as_of', default=today or date.today())

        granularity = param_utils.get_str(
            query, 'granularity',
            default=periods.default_granularity(date_from, date_to),
            choices=periods.GRANULARITIES,
        )

        return cls(
            request=request,
            user=user,
            employee=employee,
            company_ids=company_ids,
            location_ids=location_ids,
            permissions=permissions,
            is_superuser=is_superuser,
            company_id=company_id,
            location_id=location_id,
            department_id=department_id,
            date_from=date_from,
            date_to=date_to,
            as_of=as_of,
            granularity=granularity,
            refresh=param_utils.get_bool(query, 'refresh'),
        )

    # ------------------------------------------------------------------
    # permissions

    def has(self, feature, action='view'):
        if self.is_superuser:
            return True
        return f"{feature}:{action}" in self.permissions

    def has_any(self, pairs):
        """
        True if the caller holds ANY of the (feature, action) pairs.

        OR rather than AND because a widget is usually reachable from more than
        one direction -- the attendance summary is legitimate for someone with
        `hr-dashboard:view` and for someone with `attendance-reports:view`, and
        requiring both would hide it from everyone who holds exactly one.
        """
        if self.is_superuser:
            return True
        return any(f"{feature}:{action}" in self.permissions for feature, action in pairs)

    # ------------------------------------------------------------------
    # scope

    @property
    def scoped_company_ids(self):
        """The companies a query should actually cover: the selection, else the grant."""
        if self.company_id is not None:
            return (self.company_id,)
        return self.company_ids

    @property
    def scoped_location_ids(self):
        if self.location_id is not None:
            return (self.location_id,)
        return self.location_ids

    @property
    def employee_id(self):
        return getattr(self.employee, 'employee_id', None)

    @property
    def has_scope(self):
        """
        False when the caller holds no company at all.

        Providers must return empty rather than unfiltered in that case, which
        `ScopeFilter` enforces -- this property exists so a provider can skip the
        work entirely.
        """
        return bool(self.company_ids)

    # ------------------------------------------------------------------
    # description, for the response envelope

    def period_label(self):
        return periods.range_description(self.date_from, self.date_to)

    def filters_applied(self):
        """The echo the frontend renders in the header, so the user can see the scope."""
        return {
            'company': self.company_id,
            'location': self.location_id,
            'department': self.department_id,
            'date_from': self.date_from.isoformat() if self.date_from else None,
            'date_to': self.date_to.isoformat() if self.date_to else None,
            'as_of': self.as_of.isoformat() if self.as_of else None,
            'granularity': self.granularity,
            'period_label': self.period_label(),
        }
