from django.utils import timezone
from .models import UserRole, UserPermission
from authentication.models import HRMUser
from django.db.models import Q

class ManagePermission:

    @staticmethod
    def get_users_with_permission(permissions):

        current_time = timezone.now()
        
        # Get all users with permissions through roles
        role_users = HRMUser.objects.filter(
            user_roles__role__role_permissions__permission__in=permissions,
            user_roles__is_active=True,
            user_roles__effective_from__lte=current_time,
        ).filter(
            Q(user_roles__effective_to__isnull=True) | 
            Q(user_roles__effective_to__gte=current_time)
        ).distinct()
        
        # Get all users with direct GRANT permissions
        grant_users = HRMUser.objects.filter(
            userpermission__permission__in=permissions,
            userpermission__permission_type='GRANT',
            userpermission__is_active=True,
            userpermission__effective_from__lte=current_time,
        ).filter(
            Q(userpermission__effective_to__isnull=True) | 
            Q(userpermission__effective_to__gte=current_time)
        ).distinct()
        
        # Get all users with DENY permissions to exclude
        deny_users = HRMUser.objects.filter(
            userpermission__permission__in=permissions,
            userpermission__permission_type='DENY',
            userpermission__is_active=True,
            userpermission__effective_from__lte=current_time,
        ).filter(
            Q(userpermission__effective_to__isnull=True) | 
            Q(userpermission__effective_to__gte=current_time)
        ).distinct()
        
        # Combine role_users and grant_users, then exclude deny_users
        all_users = set(role_users) | set(grant_users)
        final_users = all_users - set(deny_users)
        
        return final_users