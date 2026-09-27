from authentication.models import HRMUser
from business_company.models import Company,CompanyLocation
from manage_permissions.models import (UserRole, RoleExtentededPermission,
                                       UserExtentededPermission)
from django.utils import timezone
from rest_framework.exceptions import ValidationError
from django.utils import timezone


class PrivateUserData:
    def _get_client_ip(request):
        """
        The client's IP address.

        X-Forwarded-For is a list the client can start with anything it likes;
        each proxy appends the address it saw. Only the entries our own proxies
        added are trustworthy, so the address is read that many places from the
        end (TRUSTED_PROXY_COUNT, 1 for nginx in front). Taking the first entry,
        as before, let anyone pick their own IP and step around the per-IP
        login limits.
        """
        from django.conf import settings

        proxies = getattr(settings, 'TRUSTED_PROXY_COUNT', 1)
        x_forwarded_for = request.META.get('HTTP_X_FORWARDED_FOR')
        if x_forwarded_for and proxies > 0:
            hops = [part.strip() for part in x_forwarded_for.split(',') if part.strip()]
            if hops:
                return hops[-min(proxies, len(hops))]
        return request.META.get('REMOTE_ADDR')
    
    @staticmethod
    def _get_user_company_and_location(request,jsonify=False,only_id=False):
        """Get user company and location from request, cached on the request object per (jsonify, only_id) combo."""
        cache_key = f"_private_user_data_cache_{jsonify}_{only_id}"
        cached = getattr(request, cache_key, None)
        if cached is not None:
            return cached

        result = PrivateUserData._compute_user_company_and_location(request, jsonify=jsonify, only_id=only_id)
        setattr(request, cache_key, result)
        return result

    @staticmethod
    def _compute_user_company_and_location(request,jsonify=False,only_id=False):
        user = request.user
        if user.is_authenticated:
            if user.is_superuser:
                if only_id:
                    return list(Company.objects.values_list('id', flat=True)), list(CompanyLocation.objects.values_list('id', flat=True))
                else:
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
                    roles = list(employee_role.role.all())
                    role_permissions = RoleExtentededPermission.objects.filter(
                        role__in=roles
                    ).prefetch_related('companies', 'locations')
                    for role_extended_permissions in role_permissions:
                        for comp in role_extended_permissions.companies.all():
                            if comp not in company_list:
                                company_list.append(comp)
                        for loc in role_extended_permissions.locations.all():
                            if loc not in location_list:
                                location_list.append(loc)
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

                if only_id:
                    return [com.id for com in company_list], [loc.id for loc in location_list]
                else:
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

    @staticmethod
    def can_action(request,company_id,location_id=None,message=None):
        user_company_ids,user_location_ids = PrivateUserData._get_user_company_and_location(request=request,only_id=True)
        if str(company_id).strip() not in {str(c).strip() for c in user_company_ids}:
            if message:
                raise ValidationError(message)
            raise ValidationError("You do not have permission for this company")
        if location_id and str(location_id).strip() not in {str(l).strip() for l in user_location_ids}:
            if message:
                raise ValidationError(message)
            raise ValidationError("You do not have permission for this location")

    @staticmethod
    def can_action_bulk(request,company_list,location_list=None,message=None):
        user_company_ids,user_location_ids = PrivateUserData._get_user_company_and_location(request=request,only_id=True)
        user_company_ids = {str(c) for c in user_company_ids}
        user_location_ids = {str(l) for l in user_location_ids}

        for company_id in company_list:
            if str(company_id) not in user_company_ids:
                if message:
                    raise ValidationError(message) 
                raise ValidationError("You do not have permission for this company")

        if location_list:
            for location_id in location_list:
                if str(location_id) not in user_location_ids:
                    if message:
                        raise ValidationError(message)   
                    raise ValidationError("You do not have permission for this location")
        