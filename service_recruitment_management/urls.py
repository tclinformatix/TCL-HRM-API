from django.urls import path, include
from .views.job_posting import JobPostingViewSet

app_name='service_recruitment_management'

job_posting_routes=[
    path('fetch_all/', JobPostingViewSet.as_view({'get': 'fetch_all'}), name='fetch_all_job_postings'),
]

urlpatterns = [
    path('job_posting/', include((job_posting_routes, 'job_posting'), namespace='job_posting')),
]
