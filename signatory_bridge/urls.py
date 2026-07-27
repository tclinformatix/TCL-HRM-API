from django.urls import path

from .views import (
    SignatoryApproveView,
    SignatoryRejectView,
    SignatoryOverrideApproveView,
    SignatoryOverrideRejectView,
    SignatoryResetView,
)

urlpatterns = [
    path('<int:approval_pk>/approve/', SignatoryApproveView.as_view(), name='signatory-approve'),
    path('<int:approval_pk>/reject/', SignatoryRejectView.as_view(), name='signatory-reject'),
    path('override-approve/', SignatoryOverrideApproveView.as_view(), name='signatory-override-approve'),
    path('override-reject/', SignatoryOverrideRejectView.as_view(), name='signatory-override-reject'),
    path('reset/', SignatoryResetView.as_view(), name='signatory-reset'),
]
