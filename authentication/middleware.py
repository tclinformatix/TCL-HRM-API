from django.core.cache import cache
from django.http import JsonResponse
from rest_framework_simplejwt.authentication import JWTAuthentication
from rest_framework.exceptions import AuthenticationFailed
from rest_framework_simplejwt.exceptions import InvalidToken, TokenError
from employee.models import EmployeeBasicInformation

from .employee_access import EXIT_DATE_FIELDS, status_grants_access

# The status check runs on every authenticated request. Saves to the employee
# retire the entry at once (authentication.signals); the TTL only bounds changes
# made through queryset.update(), which sends no signal.
EMPLOYEE_STATUS_CACHE_TTL = 60


def employee_status_cache_key(employee_id):
    return f"active_employee_status:{employee_id}"


def _employee_has_access(employee_id):
    key = employee_status_cache_key(employee_id)
    cached = cache.get(key)
    if cached is None:
        row = (
            EmployeeBasicInformation.objects
            .filter(employee_id=employee_id)
            .values('employee_status', *EXIT_DATE_FIELDS.values())
            .first()
        )
        if row is None:
            cached = ('', None)  # no employee row, which is refused exactly like an inactive one
        else:
            status = row['employee_status']
            cached = (status, row.get(EXIT_DATE_FIELDS.get(status)))
        cache.set(key, cached, EMPLOYEE_STATUS_CACHE_TTL)
    # The status and exit date are cached, not the verdict, so an exit date
    # takes effect at midnight rather than when the entry expires.
    status, exit_date = cached
    return status_grants_access(status, exit_date)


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
                if not _employee_has_access(user.username):
                    return JsonResponse(
                        {'error': 'Your Account is no longer Active. Please contact IT'},
                        status=401
                    )

        return self.get_response(request)
