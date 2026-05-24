from django.http import JsonResponse
from rest_framework_simplejwt.authentication import JWTAuthentication
from rest_framework_simplejwt.exceptions import InvalidToken, TokenError
from employee.models import EmployeeBasicInformation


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
            except (InvalidToken, TokenError):
                return self.get_response(request)

            if user and not user.is_anonymous and not user.is_superuser:
                try:
                    employee = EmployeeBasicInformation.objects.get(
                        employee_id=user.username
                    )
                    if employee.employee_status != 'Active':
                        return JsonResponse(
                            {'error': 'Your Account is no longer Active. Please contact IT'},
                            status=401
                        )
                except EmployeeBasicInformation.DoesNotExist:
                    return JsonResponse(
                        {'error': 'Your Account is no longer Active. Please contact IT'},
                        status=401
                    )

        return self.get_response(request)
