from django.urls import path, include
from .views.job_posting import JobPostingViewSet

app_name='service_recruitment_management'

job_posting_routes=[
    path('fetch_all/', JobPostingViewSet.as_view({'get': 'fetch_all'}), name='fetch_all_job_postings'),
    path('fetch_all_published_jobs/', JobPostingViewSet.as_view({'get': 'fetch_all_published_jobs'}), name='fetch_all_published_jobs'),
    path('fetch_all_unpublished_jobs/', JobPostingViewSet.as_view({'get': 'fetch_all_unpublished_jobs'}), name='fetch_all_unpublished_jobs'),
    path('fetch_particular_job/', JobPostingViewSet.as_view({'get': 'fetch_particular_job'}), name='fetch_particular_job'),
    path('create_job_posting/', JobPostingViewSet.as_view({'post': 'create_job_posting'}), name='create_job_posting'),
    path('update_job_posting/<int:pk>/', JobPostingViewSet.as_view({'put': 'update_job_posting'}), name='update_job_posting'),
    path('publish_job_posting/', JobPostingViewSet.as_view({'put': 'publish_job_posting'}), name='publish_job_posting'),
    path('unpublish_job_posting/', JobPostingViewSet.as_view({'put': 'unpublish_job_posting'}), name='unpublish_job_posting'),
    path('delete_job_posting/<int:pk>/', JobPostingViewSet.as_view({'delete': 'delete_job_posting'}), name='delete_job_posting'),
]

urlpatterns = [
    path('job_posting/', include((job_posting_routes, 'job_posting'), namespace='job_posting')),
]
