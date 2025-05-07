from django.urls import path, include
from rest_framework_simplejwt.views import TokenRefreshView

from .views import (
    SignupView,
    VerifyEmailView,
    LoginView,
)

app_name='authentication'

urlpatterns = [
    # Auth endpoints
    path('signup/', SignupView.as_view(), name='signup'),
    path('verify-email/', VerifyEmailView.as_view(), name='verify_email'),
    path('login/', LoginView.as_view(), name='login'),

]
