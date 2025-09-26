from django.urls import path, include
from rest_framework.routers import DefaultRouter
from core_hr.views.document_viewset import DocumentCategoryViewset,DocumentTypeViewset
from core_hr.views.document_request_viewset import DocumentRequestViewset
from core_hr.views.document_recieved_viewset import DocumentRecievedViewset
from core_hr.views.document_file_viewset import DocumentFileViewSet
from core_hr.views.document_tag_viewset import DocumentTagViewSet
from core_hr.views.notice_viewset_creator_side import NoticeViewSet
from core_hr.views.document_generation_viewset import DocumentGenerationViewSet,DocumentTemplateViewSet,EmployeeDocumentTypeViewSet
from core_hr.views.test_views import Test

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
    path('<uuid:pk>/update/', NoticeViewSet.as_view({'put': 'update_notice'}), name='notice-update'),
    path('<uuid:pk>/delete/', NoticeViewSet.as_view({'delete': 'delete_notice'}), name='notice-delete'),
    # Notice Publish
    path('<uuid:pk>/publish/', NoticeViewSet.as_view({'patch': 'publish_notice'}), name='notice-publish'),

    # Notice Attachment
    path('<uuid:pk>/add-attachment/', NoticeViewSet.as_view({'post': 'add_attachment'}), name='notice-add-attachment'),
    path('<uuid:pk>/remove-attachment/<int:attachment_id>/', NoticeViewSet.as_view({'delete': 'remove_attachment'}), name='notice-remove-attachment'),

    # Stats path
    path('statistics/', NoticeViewSet.as_view({'get': 'statistics'}), name='notice-statistics'),

    # Bulk action
    path('bulk-action/', NoticeViewSet.as_view({'post': 'bulk_action'}), name='bulk-action'),
    
    # User notice
    path('my-notices/', NoticeViewSet.as_view({'get': 'my_notices'}), name='notice-my-notices'),

    # Test
    path('test/',Test.as_view({'get':'test'}),name='test')
]


urlpatterns = [
    path('', include(router.urls)),
    path('notices/', include(notice_routes)),
]
