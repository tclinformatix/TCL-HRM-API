from authentication.models import HRMUser
from business_company.models import Company,CompanyLocation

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
        """Get user company and location from request"""
        user = request.user
        if user.is_authenticated:
            if user.is_superuser:
                return list(Company.objects.all()), list(CompanyLocation.objects.all())
            
            hrm_user = HRMUser.objects.filter(username=user.username).first()
            employee_profile = getattr(hrm_user, 'employee_profile', None)
            if employee_profile:
                company = employee_profile.employee_company
                location = employee_profile.employee_working_location
                return [company] if company else [], [location] if location else []
        
        return [], []