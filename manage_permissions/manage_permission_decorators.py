from manage_permissions.models import (UserRole, RoleExtentededPermission,
                                       UserExtentededPermission,RolePermission,UserPermission)
from django.utils import timezone
from functools import wraps
from rest_framework.response import Response
from rest_framework import status
from django.utils import timezone
from django.db.models import Q, Exists, OuterRef

from .registry import register_requirement


def require_permission(feature_name, action_name=None):
    def decorator(func):
        # Runs at class-body evaluation, i.e. import time, with the literal
        # arguments — this is what makes the registry complete and free.
        register_requirement(
            feature_name,
            action_name,
            source=f"{func.__module__}.{getattr(func, '__qualname__', func.__name__)}",
        )

        @wraps(func)
        def wrapper(self, *args, **kwargs):
            if args and hasattr(args[0], 'user'):
                request = args[0]
            elif hasattr(self, 'request'):
                request = self.request
            else:
                raise AttributeError("Could not find request object")

            user = request.user
            if user.is_superuser:
                return func(self, *args, **kwargs)

            feature_names = feature_name if isinstance(feature_name, list) else [feature_name]
            if not feature_names or feature_names == [None]:
                feature_names = []
            action_names = action_name if isinstance(action_name, list) else [action_name or 'view']

            company_id = getattr(
                getattr(user.employee_profile, 'employee_company', None), 'id', None
            ) if hasattr(user, 'employee_profile') else None

            has_permission = any(
                check_user_permission(user, feature, action, company_id)
                for feature in feature_names
                for action in action_names
            )

            if not has_permission:
                return Response(
                    {
                        'error': 'Permission denied',
                        'detail': 'You do not have permission or access to perform this action.'
                    },
                    status=status.HTTP_403_FORBIDDEN
                )

            return func(self, *args, **kwargs)

        return wrapper
    return decorator

def check_user_permission(user, feature_name, action_name, company_id=None):
    """
    Does `user` hold `feature_name` x `action_name` (optionally within a company)?

    Served from the cached effective set when caching is on, falling back to the
    original queries otherwise. Both paths implement the same precedence: a
    direct DENY beats a direct GRANT, which beats a role grant.
    """
    from .cache import CACHE_ENABLED, has_permission as cached_has_permission

    # Enabled after `manage.py verify_permission_cache` showed the two paths
    # agree across 36,903 (user, company, feature, action) combinations spanning
    # 63 users -- including every user holding a direct GRANT or DENY row, which
    # is where the precedence rules actually bite. Re-run that command before
    # changing either implementation.
    if CACHE_ENABLED:
        return cached_has_permission(user, feature_name, action_name, company_id)

    return _check_user_permission_uncached(user, feature_name, action_name, company_id)


def _check_user_permission_uncached(user, feature_name, action_name, company_id=None):
    current_time = timezone.now()

    # Company scope now lives on the grant, not on the Permission definition.
    #
    # The old form built `Q(permission__company__id=...)` and applied it in a
    # SEPARATE `.filter()` from the feature/action predicate. Django compiles
    # successive filters on a multi-valued relation into INDEPENDENT joins, so
    # the query really asked "holds feature+action somewhere" AND "holds any
    # permission at all in company X" — two different rows satisfied the two
    # halves, and company scoping enforced nothing.
    #
    # Here the two conditions are relations of the SAME grant row, which is
    # exactly the intended meaning. An empty `companies` means the grant applies
    # everywhere, so scoping is opt-in rather than something every row must be
    # backfilled with before it works at all.
    company_filter = Q()
    if company_id:
        company_filter = Q(companies__isnull=True) | Q(companies__id=company_id)

    from .cache import pair_is_active
    if not pair_is_active(feature_name, action_name):
        return False

    deny_exists = UserPermission.objects.filter(
        user=user,
        is_active=True,
        permission_type='DENY',
        effective_from__lte=current_time,
        permission__feature__name=feature_name,
        permission__action__name=action_name
    ).filter(
        Q(effective_to__isnull=True) | Q(effective_to__gte=current_time)
    ).filter(company_filter).exists()

    if deny_exists:
        return False

    grant_exists = UserPermission.objects.filter(
        user=user,
        is_active=True,
        permission_type='GRANT',
        effective_from__lte=current_time,
        permission__feature__name=feature_name,
        permission__action__name=action_name
    ).filter(
        Q(effective_to__isnull=True) | Q(effective_to__gte=current_time)
    ).filter(company_filter).exists()

    if grant_exists:
        return True

    role_permission_exists = UserRole.objects.filter(
        user=user,
        is_active=True,
        effective_from__lte=current_time
    ).filter(
        Q(effective_to__isnull=True) | Q(effective_to__gte=current_time)
    ).filter(
        Exists(
            RolePermission.objects.filter(
                role__in=OuterRef('role'),
                role__is_active=True,
                permission__feature__name=feature_name,
                permission__action__name=action_name
            ).filter(company_filter)
        )
    ).exists()

    return role_permission_exists