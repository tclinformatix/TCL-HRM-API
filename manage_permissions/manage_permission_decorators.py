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
            
            # Convert feature_name to list
            feature_names = []
            if feature_name:
                if isinstance(feature_name, list):
                    feature_names = feature_name
                else:
                    feature_names = [feature_name]
            
            # Convert action_name to list
            action_names = []
            if action_name:
                if isinstance(action_name, list):
                    action_names = action_name
                else:
                    action_names = [action_name]
            else:
                action_names = ['view']
            
            company_id = None
            location_id = None
            
            if hasattr(user, 'employee_profile') and user.employee_profile:
                if hasattr(user.employee_profile, 'employee_company') and user.employee_profile.employee_company:
                    company_id = user.employee_profile.employee_company.id
                
                if hasattr(user.employee_profile, 'employee_working_location') and user.employee_profile.employee_working_location:
                    location_id = user.employee_profile.employee_working_location.id
            
            # Check if user has ANY combination of (feature, action)
            has_permission = False
            for feature in feature_names:
                for action in action_names:
                    if check_user_permission(user, feature, action, company_id):
                        has_permission = True
                        break
                if has_permission:
                    break
            
            if not has_permission:
                features_str = ', '.join(feature_names)
                actions_str = ', '.join(action_names)
                return Response(
                    {
                        'error': 'Permission denied',
                        'detail': f'You do not have permission to do this' #perform [{actions_str}] on any of [{features_str}]
                    },
                    status=status.HTTP_403_FORBIDDEN
                )
            
            if company_id or location_id:
                has_extended_permission = check_extended_permission(
                    user,
                    company_id,
                    location_id
                )
                
                if not has_extended_permission:
                    return Response(
                        {
                            'error': 'Access denied',
                            'detail': 'You do not have access to do this'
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


def check_extended_permission(user, company_id=None, location_id=None):
    if not company_id and not location_id:
        return True
    
    current_time = timezone.now()
    
    user_extended_query = UserExtentededPermission.objects.filter(
        user=user,
        is_active=True
    )
    
    if company_id:
        user_has_company = user_extended_query.filter(companies__id=company_id).exists()
        if user_has_company:
            if location_id:
                if user_extended_query.filter(locations__id=location_id).exists():
                    return True
            else:
                return True
    
    if location_id and not company_id:
        if user_extended_query.filter(locations__id=location_id).exists():
            return True
    
    user_roles = UserRole.objects.filter(
        user=user,
        is_active=True,
        effective_from__lte=current_time
    ).filter(
        Q(effective_to__isnull=True) | Q(effective_to__gte=current_time)
    ).values_list('role', flat=True)
    
    if not user_roles:
        return False
    
    role_extended_query = RoleExtentededPermission.objects.filter(
        role__in=user_roles,
        is_active=True
    )
    
    if company_id:
        role_has_company = role_extended_query.filter(companies__id=company_id).exists()
        if role_has_company:
            if location_id:
                if role_extended_query.filter(locations__id=location_id).exists():
                    return True
            else:
                return True
    
    if location_id and not company_id:
        if role_extended_query.filter(locations__id=location_id).exists():
            return True
    
    return False