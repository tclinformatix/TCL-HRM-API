from authentication.models import HRMUser
from business_company.models import Company,CompanyLocation
from manage_permissions.models import UserRole, RoleExtentededPermission, UserExtentededPermission
from django.db.models import Prefetch

class PrivateUserData:
    def _get_client_ip(request):
        """Get client IP address from request"""
        x_forwarded_for = request.META.get('HTTP_X_FORWARDED_FOR')
        if x_forwarded_for:
            ip = x_forwarded_for.split(',')[0]
        else:
            ip = request.META.get('REMOTE_ADDR')
        return ip
    
    @staticmethod
    def _get_user_company_and_location(request):
        """
        Optimized version with fewer database queries
        """
        user = request.user
        
        if not user.is_authenticated:
            return [], []
        
        if user.is_superuser:
            return list(Company.objects.all()), list(CompanyLocation.objects.all())
        
        try:
            # Single query to get HRMUser with all related data
            hrm_user = HRMUser.objects.select_related(
                'employee_profile__employee_company',
                'employee_profile__employee_working_location'
            ).prefetch_related(
                Prefetch(
                    'user_roles',
                    queryset=UserRole.objects.filter(is_active=True).prefetch_related(
                        'role__role_extended_permission__companies',
                        'role__role_extended_permission__locations'
                    )
                ),
                Prefetch(
                    'user_extenden_permission',
                    queryset=UserExtentededPermission.objects.filter(is_active=True).prefetch_related(
                        'companies',
                        'locations'
                    )
                )
            ).get(username=user.username)
            
        except HRMUser.DoesNotExist:
            return [], []
        
        employee_profile = hrm_user.employee_profile
        if not employee_profile:
            return [], []
        
        companies = set()
        locations = set()
        
        # Add employee's base company and location
        if employee_profile.employee_company:
            companies.add(employee_profile.employee_company)
        if employee_profile.employee_working_location:
            locations.add(employee_profile.employee_working_location)
        
        # Add companies and locations from role permissions
        for user_role in hrm_user.user_roles.all():
            for role in user_role.role.all():
                try:
                    role_permissions = role.role_extended_permission.get(is_active=True)
                    companies.update(role_permissions.companies.all())
                    locations.update(role_permissions.locations.all())
                except RoleExtentededPermission.DoesNotExist:
                    continue
        
        # Add companies and locations from user-specific permissions
        #user check
        for user_permission in hrm_user.user_extenden_permission.all():
            companies.update(user_permission.companies.all())
            locations.update(user_permission.locations.all())
        
        return list(companies), list(locations)