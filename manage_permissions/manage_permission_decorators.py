from manage_permissions.models import (UserRole, RoleExtentededPermission,
                                       UserExtentededPermission,RolePermission,UserPermission)
from django.utils import timezone
from functools import wraps
from rest_framework.response import Response
from rest_framework import status
from django.utils import timezone
from django.db.models import Q, Exists, OuterRef


def require_permission(feature_name, action_name=None):
    def decorator(func):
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

            location_id = getattr(
                getattr(user.employee_profile, 'employee_working_location', None), 'id', None
            ) if hasattr(user, 'employee_profile') else None

            has_permission = any(
                check_user_permission(user, feature, action, company_id)
                for feature in feature_names
                for action in action_names
            )

            # has_extended_permission = check_extended_permission(
            #     user, company_id, location_id
            # ) if (company_id or location_id) else False
            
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
    current_time = timezone.now()
    
    company_filter = Q()
    if company_id:
        company_filter = Q(permission__company__id=company_id)
    
    deny_exists = UserPermission.objects.filter(
        user=user,
        is_active=True,
        permission_type='DENY',
        effective_from__lte=current_time,
        permission__feature__name=feature_name,
        permission__actions__name=action_name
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
        permission__actions__name=action_name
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
                permission__feature__name=feature_name,
                permission__actions__name=action_name
            ).filter(company_filter)
        )
    ).exists()
    
    return role_permission_exists