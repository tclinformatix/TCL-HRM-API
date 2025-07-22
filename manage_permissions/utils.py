from django.utils import timezone
from .models import UserRole, UserPermission
from django.db.models import Q

class ManagePermission:

    @staticmethod
    def get_users_with_permission(permissions):

        current_time = timezone.now()
        users = set()
        
        for permission in permissions:
            # Users with permission through active roles
            userroles = UserRole.objects.filter(
                role__role_permissions__permission=permission,
                is_active=True,
                effective_from__lte=current_time,
            ).filter(
                Q(effective_to__isnull=True) | Q(effective_to__gte=current_time)
            ).distinct()
            
            for ur in userroles:
                users.add(ur.user)

            # Users with direct GRANT permissions
            userpermissions = UserPermission.objects.filter(
                permission=permission,
                permission_type='GRANT',
                is_active=True,
                effective_from__lte=current_time,
            ).filter(
                Q(effective_to__isnull=True) | Q(effective_to__gte=current_time)
            ).distinct()
            
            for up in userpermissions:
                users.add(up.user)
                
            # Remove users with direct DENY permissions
            deny_permissions = UserPermission.objects.filter(
                permission=permission,
                permission_type='DENY',
                is_active=True,
                effective_from__lte=current_time,
            ).filter(
                Q(effective_to__isnull=True) | Q(effective_to__gte=current_time)
            ).distinct()
            
            for up in deny_permissions:
                users.discard(up.user)

        return users