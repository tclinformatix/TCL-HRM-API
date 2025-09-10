from django.urls import path, include
from .views.job_posting import *
from .views.applicant_side_views import *
from .views.recruiter_side_views import *

app_name='service_recruitment_management'

applicant_routes=[
    path('fetch_all_published_jobs/',ApplicantJobViewSets.as_view({'get':'fetch_all_published_jobs'}),name='fetch_all_published_jobs'),
    path('fetch_job_details/',ApplicantJobViewSets.as_view({'get':'get_job_posting_details'}),name='get_job_posting_details'),
    path('submit_default_questionnaire/',ApplicantJobViewSets.as_view({'post':'submit_default_questionnaire'}),name='submit_default_questionnaire'),
    path('submit_questionnaire_response/',ApplicantJobViewSets.as_view({'post':'submit_questionnaire_response'}),name='submit_questionnaire_response'),   
]

job_posting_routes = [
    # ######################################## JobPosting #################################################
    # Fetch operations
    path('fetch_all/', JobPostingViewSet.as_view({'get': 'fetch_all'}), name='fetch_all_job_postings'),
    path('fetch_all_published_jobs/', JobPostingViewSet.as_view({'get': 'fetch_all_published_jobs'}), name='fetch_all_published_jobs'),
    path('fetch_all_unpublished_jobs/', JobPostingViewSet.as_view({'get': 'fetch_all_unpublished_jobs'}), name='fetch_all_unpublished_jobs'),
    path('fetch_particular_job/', JobPostingViewSet.as_view({'get': 'fetch_particular_job'}), name='fetch_particular_job'),
    
    # CRUD operations
    path('create_job_posting/', JobPostingViewSet.as_view({'post': 'create_job_posting'}), name='create_job_posting'),
    path('update_job_posting/<int:pk>/', JobPostingViewSet.as_view({'put': 'update_job_posting'}), name='update_job_posting'),
    
    # Publishing operations (bulk operations can be done with this as well)
    path('publish_job_posting/', JobPostingViewSet.as_view({'put': 'publish_job_posting'}), name='publish_job_posting'),
    path('unpublish_job_posting/', JobPostingViewSet.as_view({'put': 'unpublish_job_posting'}), name='unpublish_job_posting'),
    
    # Delete operation
    path('delete_job_posting/', JobPostingViewSet.as_view({'delete': 'delete_job_posting'}), name='delete_job_posting'),
    
    # Utility endpoints added in updated views
    path('statistics/', JobPostingViewSet.as_view({'get': 'statistics'}), name='job_posting_statistics'),
    path('duplicate_job/', JobPostingViewSet.as_view({'post': 'duplicate_job'}), name='duplicate_job_posting'),

    path('bulk_update_status/', JobPostingViewSet.as_view({'post': 'bulk_update_status'}), name='bulk_update_job_status'),
    
    # Audit history endpoint
    path('<int:pk>/audit_history/', JobPostingViewSet.as_view({'get': 'audit_history'}), name='job_posting_audit_history'),

    # ########################################### Questionnaire Section ##############################################
    
    path('fetch_questionnaire_section_by_job/',JobSpecificQuestionnaireSectionViewset.as_view({'get':'fetch_questionnaire_section_by_job'}),name='fetch_questionnaire_section_by_job'),
    path('create_questionnaire_section/',JobSpecificQuestionnaireSectionViewset.as_view({'post':'create_questionnaire_section'}),name='create_questionnaire_section'),
    path('update_questionnaire_section/<uuid:pk>/',JobSpecificQuestionnaireSectionViewset.as_view({'put':'update_questionnaire_section'}),name='update_questionnaire_section'),
    path('publish_questionnaire_section/',JobSpecificQuestionnaireSectionViewset.as_view({'put':'publish_questionnaire_section'}),name='publish_questionnaire_section'),
    path('update_status_questionnaire_section/<uuid:pk>/',JobSpecificQuestionnaireSectionViewset.as_view({'patch':'update_status_questionnaire_section'}),name='update_status_questionnaire_section'),
    path('delete_questionnaire_section/<uuid:pk>/',JobSpecificQuestionnaireSectionViewset.as_view({'delete':'delete_questionnaire_section'}),name='delete_questionnaire_section'),
    
    # ######################################### Question Section #######################################################
    
    path('fetch_question_by_questionnaire/',QuestionViewset.as_view({'get':'fetch_by_questionnaire'}),name='fetch_by_questionnaire'),
    path('create_question/',QuestionViewset.as_view({'post':'create_question'}),name='create_question'),
    path('update_question/<uuid:pk>/',QuestionViewset.as_view({'post':'update_question'}),name='update_question'),
    path('delete_question/<uuid:pk>/',QuestionViewset.as_view({'delete':'delete_question'}),name='delete_question'),
    
]

recruiter_routes=[
    path('fetch_job_cards/',RecruiterSideViewsets.as_view({'get':'fetch_job_cards_with_stats'}),name="fetch_job_cards_with_stats"),
    path('fetch_response_cards_by_job/',RecruiterSideViewsets.as_view({'get':'fetch_response_cards_by_job'}),name='fetch_response_cards_by_job'),
    path('fetch_response_details/',RecruiterSideViewsets.as_view({'get':'get_response_details'}),name='get_response_details'),
 ]

urlpatterns = [
    path('job_posting/', include((job_posting_routes, 'job_posting'), namespace='job_posting')),
    path('applicant/',include((applicant_routes,'applicant'),namespace='applicant')),
    path('recruiter/',include((recruiter_routes,'recruiter'),namespace='recruiter')),
]
