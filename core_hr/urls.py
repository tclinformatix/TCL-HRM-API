from django.urls import path, include
from rest_framework.routers import DefaultRouter
from core_hr.views.document_viewset import DocumentCategoryViewset,DocumentTypeViewset
from core_hr.views.document_request_viewset import DocumentRequestViewset
from core_hr.views.document_recieved_viewset import DocumentRecievedViewset
from core_hr.views.document_file_viewset import DocumentFileViewSet
from core_hr.views.document_tag_viewset import DocumentTagViewSet
from core_hr.views.notice_viewset_creator_side import NoticeViewSet
from core_hr.views.document_generation_viewset import DocumentGenerationViewSet,DocumentTemplateViewSet,EmployeeDocumentTypeViewSet


app_name = 'core_hr'

router=DefaultRouter()
router.register(r'document-category', DocumentCategoryViewset, basename='document-category')
router.register(r'document-type',DocumentTypeViewset,basename='document-type')
router.register(r'document-request',DocumentRequestViewset,basename='document-requests')
router.register(r'document-recieved',DocumentRecievedViewset,basename='document-recieved')
router.register(r'document-file',DocumentFileViewSet,basename='document-file')
router.register(r'document-tag',DocumentTagViewSet,basename='document-tag')
router.register(
    r'document-types', EmployeeDocumentTypeViewSet,basename='employee-document-type'
)
router.register(
    r'document-templates', DocumentTemplateViewSet,basename='document-template'
)
router.register(
    r'document-generations',DocumentGenerationViewSet,basename='document-generation'
)

notice_routes=[
    # Basic CRUD operations
    path('fetch-all/', NoticeViewSet.as_view({'get': 'fetch_all_notices'}), name='notice-fetch-all'),
    path('<uuid:pk>/fetch-notice/', NoticeViewSet.as_view({'get': 'fetch_notice'}), name='notice-fetch'),
    path('create/', NoticeViewSet.as_view({'post': 'create_notice'}), name='notice-create'),

]


urlpatterns = [
    path('', include(router.urls)),
    path('notices/', include(notice_routes)),
]
