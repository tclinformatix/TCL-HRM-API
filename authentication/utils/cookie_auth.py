from django.conf import settings
from rest_framework_simplejwt.authentication import JWTAuthentication
from rest_framework_simplejwt.exceptions import InvalidToken, AuthenticationFailed

class CookieJWTAuthentication(JWTAuthentication):
    def authenticate(self, request):
        cfg = settings.JWT_COOKIE
        access_token = request.COOKIES.get(cfg['ACCESS_TOKEN_NAME'])
        
        if not access_token:
            return super().authenticate(request)
        
        try:
            validated_token = self.get_validated_token(access_token)
            return self.get_user(validated_token), validated_token
        except InvalidToken:
            raise AuthenticationFailed('Invalid or expired token')