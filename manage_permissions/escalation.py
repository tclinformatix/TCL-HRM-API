"""
Stop permission managers from granting themselves more access.

Holding `role-permissions:create` or `employee-permissions:create` let a user
add any permission to their own account, or to a role they hold, and so give
themselves everything. The rule here: a non-superuser may change grants that
reach themselves only with permissions they already hold. Grants to other
people are unaffected, so administrators keep working as before.
"""

from django.utils import timezone
from rest_framework import status
from rest_framework.response import Response

from . import cache as permission_cache


def _active_role_ids(user):
    from django.db.models import Q
    from .models import UserRole

    now = timezone.now()
    return {
        str(role_id)
        for role_id in UserRole.objects.filter(
            user=user, is_active=True, effective_from__lte=now,
        ).filter(
            Q(effective_to__isnull=True) | Q(effective_to__gte=now)
        ).values_list('role__id', flat=True)
        if role_id is not None
    }


def _keys(permissions):
    return {
        f"{p.feature.name}:{p.action.name}"
        for p in permissions
        if getattr(p, 'feature', None) is not None and getattr(p, 'action', None) is not None
    }


def escalation_response(actor, permissions, target_user=None, target_role_ids=()):
    """
    A 403 Response if granting ``permissions`` to ``target_user`` / the roles in
    ``target_role_ids`` would give ``actor`` access they do not already have,
    else None.
    """
    if actor is None or not getattr(actor, 'is_authenticated', False) or actor.is_superuser:
        return None

    reaches_actor = target_user is not None and str(target_user.pk) == str(actor.pk)
    if not reaches_actor and target_role_ids:
        reaches_actor = bool({str(r) for r in target_role_ids} & _active_role_ids(actor))
    if not reaches_actor:
        return None

    missing = sorted(_keys(permissions) - permission_cache.get_effective_set(actor))
    if not missing:
        return None
    return Response({
        'error': 'You cannot grant yourself permissions you do not already hold.',
        'permissions': missing,
    }, status=status.HTTP_403_FORBIDDEN)


def role_permissions(role_ids):
    """Every Permission the given roles grant."""
    from .models import Permission
    return list(
        Permission.objects.filter(role_permissions__role__id__in=list(role_ids))
        .select_related('feature', 'action').distinct()
    )
