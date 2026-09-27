from django.core.cache import cache
from django.http import JsonResponse
from rest_framework_simplejwt.authentication import JWTAuthentication
from rest_framework.exceptions import AuthenticationFailed
from rest_framework_simplejwt.exceptions import InvalidToken, TokenError
from employee.models import EmployeeBasicInformation

# The status check runs on every authenticated request. Saves to the employee
# retire the entry at once (authentication.signals); the TTL only bounds changes
# made through queryset.update(), which sends no signal.
EMPLOYEE_STATUS_CACHE_TTL = 60


def employee_status_cache_key(employee_id):
    return f"active_employee_status:{employee_id}"


def _employee_status(employee_id):
    key = employee_status_cache_key(employee_id)
    status = cache.get(key)
    if status is None:
        status = (
            EmployeeBasicInformation.objects
            .filter(employee_id=employee_id)
            .values_list('employee_status', flat=True)
            .first()
        ) or ''  # '' = no employee row, which is refused exactly like an inactive one
        cache.set(key, status, EMPLOYEE_STATUS_CACHE_TTL)
    return status


class ActiveEmployeeMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        auth_header = request.META.get('HTTP_AUTHORIZATION', '')

        if auth_header.startswith('Bearer '):
            jwt_auth = JWTAuthentication()
            try:
                validated_token = jwt_auth.get_validated_token(
                    jwt_auth.get_raw_token(jwt_auth.get_header(request))
                )
                user = jwt_auth.get_user(validated_token)
            except (InvalidToken, TokenError, AuthenticationFailed):
                # Invalid, expired or refused (inactive user): the view's own
                # authentication answers 401. AuthenticationFailed used to escape
                # here and turn a deactivated user's request into a 500.
                return self.get_response(request)

            if user and not user.is_anonymous and not user.is_superuser:
                if _employee_status(user.username) != 'Active':
                    return JsonResponse(
                        {'error': 'Your Account is no longer Active. Please contact IT'},
                        status=401
                    )

        return self.get_response(request)
