from django.urls import path, include
from rest_framework.routers import DefaultRouter
from core_hr.views.document_viewset import DocumentCategoryViewset,DocumentTypeViewset
from core_hr.views.document_request_viewset import DocumentRequestViewset
from core_hr.views.document_recieved_viewset import DocumentRecievedViewset
from core_hr.views.document_file_viewset import DocumentFileViewSet
from core_hr.views.document_tag_viewset import DocumentTagViewSet


app_name = 'core_hr'

router=DefaultRouter()
router.register(r'document-category', DocumentCategoryViewset, basename='document-category')
router.register(r'document-type',DocumentTypeViewset,basename='document-type')
router.register(r'document-request',DocumentRequestViewset,basename='document-requests')
router.register(r'document-recieved',DocumentRecievedViewset,basename='document-recieved')
router.register(r'document-file',DocumentFileViewSet,basename='document-file')
router.register(r'document-tag',DocumentTagViewSet,basename='document-tag')

urlpatterns = [
    path('', include(router.urls)),
]
