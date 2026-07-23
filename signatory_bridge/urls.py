from django.urls import path

from .views import SignatoryApproveView, SignatoryRejectView, SignatoryOverrideView

urlpatterns = [
    path('<int:approval_pk>/approve/', SignatoryApproveView.as_view(), name='signatory-approve'),
    path('<int:approval_pk>/reject/', SignatoryRejectView.as_view(), name='signatory-reject'),
    path('override/', SignatoryOverrideView.as_view(), name='signatory-override'),
]
