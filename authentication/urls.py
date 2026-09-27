from django.urls import path, include
from .views import (
    SignupView,
    VerifyEmailView,ServiceHealthCheck,
    LoginView,ResendVerificationView,LogoutView,PasswordResetRequestView,PasswordResetConfirmView,
    AuthenticatedUser, CookieTokenRefreshView, WebSocketTicketView,
)
from .utils.service_auth import TokenValidationView

app_name='authentication'

urlpatterns = [
    # Auth endpoints
    path('signup/', SignupView.as_view(), name='signup'),
    path('login/', LoginView.as_view(), name='login'),
    path('logout/', LogoutView.as_view(), name='logout'),
    path('token/refresh/', CookieTokenRefreshView.as_view(), name='token-refresh'),
    path('ws-ticket/', WebSocketTicketView.as_view(), name='ws-ticket'),

    # Email verification
    path('verify-email/', VerifyEmailView.as_view(), name='verify_email'),
    path('resend-verification/', ResendVerificationView.as_view(), name='resend-verification'),
    
    # Password reset views
    path('password-reset/request/', PasswordResetRequestView.as_view(), name='password-reset-request'),
    path('password-reset/confirm/', PasswordResetConfirmView.as_view(), name='password-reset-confirm'),

    #auth user details
    path('get-user-details/', AuthenticatedUser.as_view({'get': 'get_user_details'}), name='get_user_details'),
    path('change-password/',AuthenticatedUser.as_view({'post':'change_password'}),name='change_password'),
    path('update-profile/', AuthenticatedUser.as_view({'post': 'update_profile'}), name='update_profile'),

    # Service token validation
    path('service/validate-token/', TokenValidationView.as_view(), name='service-validate-token'),

    # HRM Service Health check
    path('health/',view=ServiceHealthCheck.as_view({'get':'health'}),name='service-health-check'),
]
