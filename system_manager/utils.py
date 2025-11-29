from authentication.models import HRMUser
from business_company.models import Company,CompanyLocation
from manage_permissions.models import (UserRole, RoleExtentededPermission,
                                       UserExtentededPermission,RolePermission,UserPermission)
from django.utils import timezone
from functools import wraps
from rest_framework.response import Response
from rest_framework import status
from django.utils import timezone
from django.db.models import Q, Exists, OuterRef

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
    def _get_user_company_and_location(request,jsonify=False):
        """Get user company and location from request"""
        user = request.user
        if user.is_authenticated:
            if user.is_superuser:
                return list(Company.objects.all()), list(CompanyLocation.objects.all())
            
            hrm_user = HRMUser.objects.filter(username=user.username).first()
            employee_profile = getattr(hrm_user, 'employee_profile', None)
            if employee_profile:
                company_list = []
                location_list = []
                company = employee_profile.employee_company
                if company:
                    company_list.append(company)
                location = employee_profile.employee_working_location
                if location:
                    location_list.append(location)

                try:
                    current_time = timezone.now()
                    employee_role = UserRole.objects.get(user=hrm_user,is_active=True,effective_from__lte=current_time)
                    employee_roles = employee_role.role.all()
                    for role in employee_roles:
                        try:
                            role_extended_permissions = RoleExtentededPermission.objects.get(role=role)
                            companies = role_extended_permissions.companies.all()
                            for comp in companies:
                                if comp not in company_list:
                                    company_list.append(comp)
                            locations = role_extended_permissions.locations.all()
                            for loc in locations:
                                if loc not in location_list:
                                    location_list.append(loc)
                        except:
                            continue
                except:
                    pass

                try:
                    user_extended_permissions = UserExtentededPermission.objects.get(user=hrm_user)
                    companies = user_extended_permissions.companies.all()
                    for comp in companies:
                        if comp not in company_list:
                            company_list.append(comp)
                    locations = user_extended_permissions.locations.all()
                    for loc in locations:
                        if loc not in location_list:
                            location_list.append(loc)
                except:
                    pass

                return company_list, location_list
        
        return [], []
    
    @staticmethod
    def _get_user_company_and_location_by_username(username,jsonify=False):
        company_list = []
        location_list = []

        # Get HRMUser
        hrm_user = HRMUser.objects.filter(username=username).first()
        if not hrm_user:
            return [], []

        # Check superuser
        if hrm_user.is_superuser:
            return (
                list(Company.objects.all()),
                list(CompanyLocation.objects.all())
            )

        # Get employee profile
        employee_profile = getattr(hrm_user, 'employee_profile', None)
        if employee_profile:
            # Employee primary company & location
            company = employee_profile.employee_company
            if company:
                company_list.append(company)

            location = employee_profile.employee_working_location
            if location:
                location_list.append(location)

            # Role-based extended permissions
            try:
                current_time = timezone.now()
                employee_role = UserRole.objects.get(
                    user=hrm_user,
                    is_active=True,
                    effective_from__lte=current_time
                )
                employee_roles = employee_role.role.all()

                for role in employee_roles:
                    try:
                        role_ext_perm = RoleExtentededPermission.objects.get(role=role)

                        # Add companies
                        for comp in role_ext_perm.companies.all():
                            if comp not in company_list:
                                company_list.append(comp)

                        # Add locations
                        for loc in role_ext_perm.locations.all():
                            if loc not in location_list:
                                location_list.append(loc)

                    except RoleExtentededPermission.DoesNotExist:
                        continue
            except UserRole.DoesNotExist:
                pass

            # User-based extended permissions
            try:
                user_ext_perm = UserExtentededPermission.objects.get(user=hrm_user)

                for comp in user_ext_perm.companies.all():
                    if comp not in company_list:
                        company_list.append(comp)

                for loc in user_ext_perm.locations.all():
                    if loc not in location_list:
                        location_list.append(loc)

            except UserExtentededPermission.DoesNotExist:
                pass
        
        if jsonify:
            temp_comp_list = [c.pk for c in company_list]
            temp_loc_list = [l.pk for l in location_list]

            company_list = temp_comp_list
            location_list = temp_loc_list

        return company_list, location_list