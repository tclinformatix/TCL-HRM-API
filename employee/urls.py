from django.urls import path, include
from rest_framework.routers import DefaultRouter
from .views.views import EmployeeBasicInformationViewSet
from employee.views.employee_hierarchy_viewset import EmployeeHierarchyViewSet
from core_hr.reports.employee_information_download_viewsets import EmployeeAllInformationDownloadViewSet
from .views.employee_attendance_records import EmployeeAttendanceRecordViewset
# Create the URL patterns for each viewset


######################################## LEGACY CODE ###########################################################################
# Employee Basic Information routes
employee_basic_info_routes = [
    path('fetch-all/', EmployeeBasicInformationViewSet.as_view({'get': 'fetch_all'}), name='employee-fetch-all'),
    path('download-attendance-report/',EmployeeAttendanceRecordViewset.as_view({'get': 'attendance_report_download'}), name='attendance-report-download'),

]

# Employee Reporting Hierarchy routes
employee_hierarchy_routes = [
    # Metadata for the filter bar and the create/edit forms
    path('utils/', EmployeeHierarchyViewSet.as_view({'get': 'utils'}), name='employee-hierarchy-utils'),

    # Basic CRUD operations
    path('fetch-all/', EmployeeHierarchyViewSet.as_view({'get': 'fetch_all'}), name='employee-hierarchy-fetch-all'),
    path('<int:pk>/fetch/', EmployeeHierarchyViewSet.as_view({'get': 'fetch_hierarchy'}), name='employee-hierarchy-fetch'),
    path('fetch-by-employee/', EmployeeHierarchyViewSet.as_view({'get': 'fetch_by_employee'}), name='employee-hierarchy-by-employee'),
    path('create/', EmployeeHierarchyViewSet.as_view({'post': 'create_hierarchy'}), name='employee-hierarchy-create'),
    path('<int:pk>/update/', EmployeeHierarchyViewSet.as_view({'patch': 'update_hierarchy', 'put': 'update_hierarchy'}), name='employee-hierarchy-update'),
    path('<int:pk>/delete/', EmployeeHierarchyViewSet.as_view({'delete': 'delete_hierarchy'}), name='employee-hierarchy-delete'),
    path('<int:pk>/deactivate/', EmployeeHierarchyViewSet.as_view({'post': 'deactivate_hierarchy'}), name='employee-hierarchy-deactivate'),

    path('bulk-assign/', EmployeeHierarchyViewSet.as_view({'post': 'bulk_assign'}), name='employee-hierarchy-bulk-assign'),
    path('reassign-manager/', EmployeeHierarchyViewSet.as_view({'post': 'reassign_manager'}), name='employee-hierarchy-reassign-manager'),

    # Graph. One endpoint for the company, department and per-employee views --
    # they select different subsets of the same graph, so they are one route with
    # query parameters rather than three that drift apart.
    path('graph/', EmployeeHierarchyViewSet.as_view({'get': 'graph'}), name='employee-hierarchy-graph'),

    # Analytics and reporting
    path('analytics/', EmployeeHierarchyViewSet.as_view({'get': 'analytics'}), name='employee-hierarchy-analytics'),
    path('integrity/', EmployeeHierarchyViewSet.as_view({'get': 'integrity'}), name='employee-hierarchy-integrity'),

    # Audit
    path('<int:pk>/history/', EmployeeHierarchyViewSet.as_view({'get': 'get_history'}), name='employee-hierarchy-history'),
    path('model-history/', EmployeeHierarchyViewSet.as_view({'get': 'get_model_history'}), name='employee-hierarchy-model-history'),

    path('deactivate/', EmployeeHierarchyViewSet.as_view({'post': 'deactivate_hierarchy'}), name='employee-hierarchy-deactivate-legacy'),
]

employee_information_download_routes = [
    path('download-employee-all-information/', EmployeeAllInformationDownloadViewSet.as_view({'get': 'download_employee_all_information'}), name='download-employee-all-information'),
]

##########################################################################################################################################################
from .views.employee_viewset import (EmployeeBasicInformationViewSet_,
                                     EmployeePersonalInformationViewSet_,
                                     EmployeeContactInformationViewSet_,
                                     EmployeeEducationalInformationViewSet_,
                                     EmployeeWorkExperienceViewSet_,
                                     EmployeeNationalityInformationViewSet_,
                                     EmployeeMedicalHistoryViewSet_,
                                     EmployeePoliceCaseInformationViewSet_,
                                     EmployeeBankInformationViewSet_,
                                     EmployeeWorkScheduleViewSet_,
                                     EmployeeEmergencyContactInformationViewSet_,
                                     EmployeeSalaryStructureViewSet_)
from .views.employee_bulk_views import EmployeeBulkUploadViewSet
from .views.employee_resignation_request_viewset import EmployeeResignationRequestViewSet_
from .views.employee_resignation_mangement_viewset import EmployeeResignationManagementViewSet_
from .views.employee_investment_request_viewset import EmployeeInvestmentRequestViewSet_
from .views.employee_investment_management_viewset import EmployeeInvestmentManagementViewSet_
from .views.company_resignation_policy_settings_viewset import CompanyResignationPolicySettingsViewSet_
from .views.employee_termination_management_viewset import EmployeeTerminationManagementViewSet_
from .views.company_termination_policy_settings_viewset import CompanyTerminationPolicySettingsViewSet_
from .views.employee_working_location_transfer_request_viewset import EmployeeWorkingLocationTransferRequestViewSet_
from .views.employee_working_location_transfer_management_viewset import EmployeeWorkingLocationTransferManagementViewSet_
from .views.employee_onboarding_request_viewset import EmployeeOnboardingRequestViewSet_

router = DefaultRouter()
router.register('employee/bulk', EmployeeBulkUploadViewSet, basename='employee-bulk')
router.register('employee', EmployeeBasicInformationViewSet_,basename='employee'),
router.register('employee/personal-information',EmployeePersonalInformationViewSet_,basename='employee-personal-information')
router.register('employee/contact-information', EmployeeContactInformationViewSet_,basename='employee-contact-information')
router.register('employee/educational-information', EmployeeEducationalInformationViewSet_,basename='employee-educational-information')
router.register('employee/work-experience-information', EmployeeWorkExperienceViewSet_,basename='employee-work-experience-information')
router.register('employee/nationality-information', EmployeeNationalityInformationViewSet_,basename='employee-nationality-information')
router.register('employee/medical-history-information', EmployeeMedicalHistoryViewSet_,basename='employee-medical-information')
router.register('employee/police-case-information', EmployeePoliceCaseInformationViewSet_,basename='employee-police-case-information')
router.register('employee/bank-information', EmployeeBankInformationViewSet_,basename='employee-bank-information')
router.register('employee/work-schedule', EmployeeWorkScheduleViewSet_,basename='employee-work-schedule-information')
router.register('employee/emergency-contact-information', EmployeeEmergencyContactInformationViewSet_,basename='employee-emergency-contact-information')
router.register('employee/salary-structure', EmployeeSalaryStructureViewSet_,basename='employee-salary-structure-information')
router.register('employee/employee-resignation-requests',EmployeeResignationRequestViewSet_,basename='employee-resignation-request')
router.register('employee/employee-resignation-management',EmployeeResignationManagementViewSet_,basename='employee-resignation-management')
router.register('employee/employee-investment-requests',EmployeeInvestmentRequestViewSet_,basename='employee-investment-request')
router.register('employee/employee-investment-management',EmployeeInvestmentManagementViewSet_,basename='employee-investment-management')
router.register('employee/company-resignation-policy-settings',CompanyResignationPolicySettingsViewSet_,basename='company-resignation-policy-settings')
router.register('employee/employee-termination-management',EmployeeTerminationManagementViewSet_,basename='employee-termination-management')
router.register('employee/company-termination-policy-settings',CompanyTerminationPolicySettingsViewSet_,basename='company-termination-policy-settings')
router.register('employee/employee-working-location-transfer-requests',EmployeeWorkingLocationTransferRequestViewSet_,basename='employee-working-location-transfer-request')
router.register('employee/employee-working-location-transfer-management',EmployeeWorkingLocationTransferManagementViewSet_,basename='employee-working-location-transfer-management')
router.register('employee/employee-onboarding-requests',EmployeeOnboardingRequestViewSet_,basename='employee-onboarding-request')

# Combine all routes under their respective paths
from .reports.urls import employee_report_routes

urlpatterns = [
    path('reports/', include(employee_report_routes)),

    # TODO: REMOVE LEGACY ENDPOINTS
    path('employees/', include(employee_basic_info_routes)),
    path('employee-hierarchy/',include(employee_hierarchy_routes)),
    path('employee-information-download/', include(employee_information_download_routes)),


    path('', include(router.urls)),

    
]