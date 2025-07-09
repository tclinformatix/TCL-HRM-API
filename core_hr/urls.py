from django.urls import path, include
from rest_framework.routers import DefaultRouter
from core_hr.views.document_viewset import DocumentCategoryViewset,DocumentTypeViewset
from core_hr.views.document_request_viewset import DocumentRequestViewset


app_name = 'core_hr'

router=DefaultRouter()
router.register(r'document-category', DocumentCategoryViewset, basename='document-category')
router.register(r'document-type',DocumentTypeViewset,basename='document-type')
router.register(r'document-request',DocumentRequestViewset,basename='document-requests')

urlpatterns = [
    path('', include(router.urls)),
]
