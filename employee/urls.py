from django.urls import path, include
from rest_framework.routers import DefaultRouter
from .views.views import (
    EmployeeBasicInformationViewSet,
    EmployeePersonalInformationViewSet,
    EmployeeEducationalInformationViewSet,
    EmployeeWorkExperienceViewSet,
    EmployeeNationalityInformationViewSet,
    EmployeeContactInformationViewSet,
    EmployeeMedicalHistoryViewSet,
    EmployeePoliceCaseInformationViewSet,
    EmployeeBankInformationViewSet,
    EmployeeEmergencyContactInformationViewSet
)
from .views import employee_export_data_viewset
from employee.views.employee_hierarchy_viewset import EmployeeHierarchyViewSet
from .views_external_operations import ExternalOperationsViewSet
from .employee_work_schedule_views import EmployeeWorkScheduleViewSet
from .employee_resignation_viewset import EmployeeResignationViewset,CompanyTerminationViewset,TerminationSignatoryLayerViewSet,TerminationApprovalViewSet
from core_hr.reports.employee_information_download_viewsets import EmployeeAllInformationDownloadViewSet
from .employee_document_file_upload_viewset import EmployeeDocumentFileViewset
from .views.employee_attendance_records import EmployeeAttendanceRecordViewset
from .views.employee_newcomer_termination_count import EmployeeNewComerTerminationCountViewset
from .views.investment_signatory_layer import InvestmentSignatoryLayerViewSet
from .views.investment_signatory_approvals import InvestmentSignatoryApprovalViewSet
from .views.employee_investments_viewset import EmployeeInvestmentsViewSet
from .views.employee_working_location_transfer_signatory_layer_viewset import EmployeeWorkingLocationTransferSignatoryLayerViewset
from .views.employee_working_location_transfer_viewset import EmployeeWorkingLocationTransferRequestViewset
from .views.employee_working_location_transfer_signatory_approval_layer_viewset import EmployeeWorkingLocationTransferApprovalViewset
# Create the URL patterns for each viewset


######################################## LEGACY CODE ###########################################################################
# Employee Basic Information routes
employee_basic_info_routes = [
    path('utils/',EmployeeBasicInformationViewSet.as_view({'get':'utils'}),name='utils'),
    path('fetch-all/', EmployeeBasicInformationViewSet.as_view({'get': 'fetch_all'}), name='employee-fetch-all'),
    path('fetch-all-employees',EmployeeBasicInformationViewSet.as_view({'get':'fetch_all_employees'}),name='fetch-all-employees'),
    path('<str:pk>/fetch-employee/', EmployeeBasicInformationViewSet.as_view({'get': 'fetch_employee'}), name='employee-fetch'),
    path('<str:pk>/fetch-employee-detail/', EmployeeBasicInformationViewSet.as_view({'get': 'fetch_employee_detail'}), name='employee-fetch-detail'),
    path('create/', EmployeeBasicInformationViewSet.as_view({'post': 'create_employee'}), name='employee-create'),
    path('<str:pk>/update/', EmployeeBasicInformationViewSet.as_view({'put': 'update_employee'}), name='employee-update'),
    path('<str:pk>/delete/', EmployeeBasicInformationViewSet.as_view({'delete': 'delete_employee'}), name='employee-delete'),
    path('my-attendance-record/',EmployeeAttendanceRecordViewset.as_view({'get': 'my_attendance'}), name='my-attendance'),
    path('download-attendance-report/',EmployeeAttendanceRecordViewset.as_view({'get': 'attendance_report_download'}), name='attendance-report-download'),

    path('create-employee-user-account/',EmployeeBasicInformationViewSet.as_view({'post':'create_employee_user_account'}),name='create-employee-user-account')
]

# Employee Personal Information routes
employee_personal_info_routes = [
    path('fetch-all/', EmployeePersonalInformationViewSet.as_view({'get': 'fetch_all'}), name='employee-personal-fetch-all'),
    path('<str:pk>/fetch-personal-info/', EmployeePersonalInformationViewSet.as_view({'get': 'fetch_personal_info'}), name='employee-personal-fetch'),
    path('create/', EmployeePersonalInformationViewSet.as_view({'post': 'create_personal_info'}), name='employee-personal-create'),
    path('<str:pk>/update/', EmployeePersonalInformationViewSet.as_view({'put': 'update_personal_info'}), name='employee-personal-update'),
    path('<str:pk>/delete/', EmployeePersonalInformationViewSet.as_view({'delete': 'delete_personal_info'}), name='employee-personal-delete'),
    path('personal-information-bulk-template-download/', EmployeePersonalInformationViewSet.as_view({'get': 'download_template'}), name='download-template'),
    path('personal-information-bulk-upload/', EmployeePersonalInformationViewSet.as_view({'post': 'bulk_upload'}), name='bulk-upload'),
]

# Employee Educational Information routes
employee_educational_info_routes = [
    path('fetch-all/', EmployeeEducationalInformationViewSet.as_view({'get': 'fetch_all'}), name='employee-educational-fetch-all'),
    path('<str:pk>/fetch-educational-info/', EmployeeEducationalInformationViewSet.as_view({'get': 'fetch_educational_info'}), name='employee-educational-fetch'),
    path('create/', EmployeeEducationalInformationViewSet.as_view({'post': 'create_educational_info'}), name='employee-educational-create'),
    path('<str:pk>/update/', EmployeeEducationalInformationViewSet.as_view({'put': 'update_educational_info'}), name='employee-educational-update'),
    path('<str:pk>/delete/', EmployeeEducationalInformationViewSet.as_view({'delete': 'delete_educational_info'}), name='employee-educational-delete'),
]

# Employee Work Experience routes
employee_work_experience_routes = [
    path('fetch-all/', EmployeeWorkExperienceViewSet.as_view({'get': 'fetch_all'}), name='employee-work-fetch-all'),
    path('<str:pk>/fetch-work-experience/', EmployeeWorkExperienceViewSet.as_view({'get': 'fetch_work_experience'}), name='employee-work-fetch'),
    path('create/', EmployeeWorkExperienceViewSet.as_view({'post': 'create_work_experience'}), name='employee-work-create'),
    path('<str:pk>/update/', EmployeeWorkExperienceViewSet.as_view({'put': 'update_work_experience'}), name='employee-work-update'),
    path('<str:pk>/delete/', EmployeeWorkExperienceViewSet.as_view({'delete': 'delete_work_experience'}), name='employee-work-delete'),
]

# Employee Nationality Information routes
employee_nationality_info_routes = [
    path('fetch-all/', EmployeeNationalityInformationViewSet.as_view({'get': 'fetch_all'}), name='employee-nationality-fetch-all'),
    path('<str:pk>/fetch-nationality-info/', EmployeeNationalityInformationViewSet.as_view({'get': 'fetch_nationality_info'}), name='employee-nationality-fetch'),
    path('create/', EmployeeNationalityInformationViewSet.as_view({'post': 'create_nationality_info'}), name='employee-nationality-create'),
    path('<str:pk>/update/', EmployeeNationalityInformationViewSet.as_view({'put': 'update_nationality_info'}), name='employee-nationality-update'),
    path('<str:pk>/delete/', EmployeeNationalityInformationViewSet.as_view({'delete': 'delete_nationality_info'}), name='employee-nationality-delete'),
]

# Employee Contact Information routes
employee_contact_info_routes = [
    path('fetch-all/', EmployeeContactInformationViewSet.as_view({'get': 'fetch_all'}), name='employee-contact-fetch-all'),
    path('<str:pk>/fetch-contact-info/', EmployeeContactInformationViewSet.as_view({'get': 'fetch_contact_info'}), name='employee-contact-fetch'),
    path('create/', EmployeeContactInformationViewSet.as_view({'post': 'create_contact_info'}), name='employee-contact-create'),
    path('<str:pk>/update/', EmployeeContactInformationViewSet.as_view({'put': 'update_contact_info'}), name='employee-contact-update'),
    path('<str:pk>/delete/', EmployeeContactInformationViewSet.as_view({'delete': 'delete_contact_info'}), name='employee-contact-delete'),
    path('contact-information-bulk-template-download/', EmployeeContactInformationViewSet.as_view({'get': 'download_template'}), name='download-template'),
    path('contact-information-bulk-upload/', EmployeeContactInformationViewSet.as_view({'post': 'bulk_upload'}), name='bulk-upload'),
]

# Employee Medical History routes
employee_medical_history_routes = [
    path('fetch-all/', EmployeeMedicalHistoryViewSet.as_view({'get': 'fetch_all'}), name='employee-medical-fetch-all'),
    path('<str:pk>/fetch-medical-history/', EmployeeMedicalHistoryViewSet.as_view({'get': 'fetch_medical_history'}), name='employee-medical-fetch'),
    path('create/', EmployeeMedicalHistoryViewSet.as_view({'post': 'create_medical_history'}), name='employee-medical-create'),
    path('<str:pk>/update/', EmployeeMedicalHistoryViewSet.as_view({'put': 'update_medical_history'}), name='employee-medical-update'),
    path('<str:pk>/delete/', EmployeeMedicalHistoryViewSet.as_view({'delete': 'delete_medical_history'}), name='employee-medical-delete'),
]

# Employee Police Case Information routes
employee_police_case_info_routes = [
    path('fetch-all/', EmployeePoliceCaseInformationViewSet.as_view({'get': 'fetch_all'}), name='employee-police-fetch-all'),
    path('<str:pk>/fetch-police-case-info/', EmployeePoliceCaseInformationViewSet.as_view({'get': 'fetch_police_case_info'}), name='employee-police-fetch'),
    path('create/', EmployeePoliceCaseInformationViewSet.as_view({'post': 'create_police_case_info'}), name='employee-police-create'),
    path('<str:pk>/update/', EmployeePoliceCaseInformationViewSet.as_view({'put': 'update_police_case_info'}), name='employee-police-update'),
    path('<str:pk>/delete/', EmployeePoliceCaseInformationViewSet.as_view({'delete': 'delete_police_case_info'}), name='employee-police-delete'),
]

# Employee Bank Information routes
employee_bank_info_routes = [
    path('fetch-all/', EmployeeBankInformationViewSet.as_view({'get': 'fetch_all'}), name='employee-bank-fetch-all'),
    path('<str:pk>/fetch-bank-info/', EmployeeBankInformationViewSet.as_view({'get': 'fetch_bank_info'}), name='employee-bank-fetch'),
    path('create/', EmployeeBankInformationViewSet.as_view({'post': 'create_bank_info'}), name='employee-bank-create'),
    path('<str:pk>/update/', EmployeeBankInformationViewSet.as_view({'put': 'update_bank_info'}), name='employee-bank-update'),
    path('<str:pk>/delete/', EmployeeBankInformationViewSet.as_view({'delete': 'delete_bank_info'}), name='employee-bank-delete'),
    path('bank-bulk-template-download/', EmployeeBankInformationViewSet.as_view({'get': 'download_template'}), name='download-template'),
    path('bank-bulk-upload/', EmployeeBankInformationViewSet.as_view({'post': 'bulk_upload'}), name='bulk-upload'),
]

employee_work_schedule_routes = [
   
    path('<str:employee_code>/create/', EmployeeWorkScheduleViewSet.as_view({'post': 'create_employee_schedule'}), name='employee-schedule-create'),
    path('<str:employee_code>/update/', EmployeeWorkScheduleViewSet.as_view({'put': 'update_employee_schedule'}), name='employee-schedule-update-by-employee'),
    path('<str:employee_code>/delete/', EmployeeWorkScheduleViewSet.as_view({'delete': 'delete_employee_schedule'}), name='employee-schedule-delete-by-employee'),
    path('<str:employee_code>/current/', EmployeeWorkScheduleViewSet.as_view({'get': 'get_current_schedule'}), name='employee-current-schedule'),
    path('all-employees-schedules/', EmployeeWorkScheduleViewSet.as_view({'get': 'get_all_employees_schedules'}), name='company-all-schedules'),
]

employee_resignation_routes = [
    
    path('create/', EmployeeResignationViewset.as_view({'post': 'create_resignation_request'}), name='employee-resignation-create'),
    path('<int:pk>/update/', EmployeeResignationViewset.as_view({'patch': 'update_resignation_request'}), name='employee-resignation-update'),
    path('<int:pk>/delete/', EmployeeResignationViewset.as_view({'delete': 'delete_resignation_request'}), name='employee-resignation-delete'),
    path('<int:pk>/detail/', EmployeeResignationViewset.as_view({'get': 'fetch_individual_resignation_request'}), name='employee-resignation-detail'),
    path('all-resignation-requests/', EmployeeResignationViewset.as_view({'get': 'fetch_all_resignation_requests'}), name='employee-resignation-list'),
  
]

comapny_resignation_routes=[
    path('create/',CompanyTerminationViewset.as_view({'post':'create_company_resignation_request'}),name='company-resignation-create'),
    path('<int:pk>/update/', CompanyTerminationViewset.as_view({'patch': 'update_company_resignation_request'}), name='company-resignation-update'),
    path('<int:pk>/detail/', CompanyTerminationViewset.as_view({'get': 'fetch_individual_company_resignation_request'}), name='employee-resignation-detail'),
    path('all-company-resignations/', CompanyTerminationViewset.as_view({'get': 'fetch_all_company_resignation_requests'}), name='company-all-resignations'),
    path('<int:pk>/delete/', CompanyTerminationViewset.as_view({'delete': 'delete_company_resignation_request'}), name='company-resignation-delete'),
]

termination_signatory_routes=[
    path('create/',TerminationSignatoryLayerViewSet.as_view({'post':'create_layer'}),name='termination-signatory-create'),
    path('<int:pk>/update/', TerminationSignatoryLayerViewSet.as_view({'patch': 'update_layer'}), name='termination-signatory-update'),
    path('<int:pk>/detail/', TerminationSignatoryLayerViewSet.as_view({'get': 'fetch_layer'}), name='termination-signatory-detail'),
    path('<int:pk>/delete/', TerminationSignatoryLayerViewSet.as_view({'delete': 'delete_layer'}), name='termination-signatory-delete'),
    path('all-termination-signatory/', TerminationSignatoryLayerViewSet.as_view({'get': 'fetch_all'}), name='all-termination-signatory'),\
    path('get-layers-dept/',TerminationSignatoryLayerViewSet.as_view({'get':'get_layers_by_department'}),name='termination-signatory-dept')
]

termination_approval_routes=[
    path('create/',TerminationApprovalViewSet.as_view({'post':'create_approval_workflow'}),name='termination-approval-create'),
    path('<int:pk>/approve/',TerminationApprovalViewSet.as_view({'patch':'approve_termination_request'}),name='termination-approval-approve'),
    path('<int:pk>/reject/',TerminationApprovalViewSet.as_view({'patch':'reject_termination_request'}),name='reject-termination-request'),
    path('<int:pk>/reverse/',TerminationApprovalViewSet.as_view({'patch':'reverse_termination_request'}),name='reverse-termination-request'),
    path('get-all-approvals/',TerminationApprovalViewSet.as_view({'get':'fetch_all_approvals'}),name='fetch-all-approvals'),
    path('<int:pk>/detail/',TerminationApprovalViewSet.as_view({'get':'fetch_individual_approval'}),name='fetch-individual-approvals'),
    path('pending/',TerminationApprovalViewSet.as_view({'get':'get_pending_approvals'}),name='get-pending-approvals'),
    path('get-pending-resignations/',TerminationApprovalViewSet.as_view({'get':'get_pending_resignation_requests'},name='get-pending-resignation')),
    path('get-company-terminations/',TerminationApprovalViewSet.as_view({'get':'get_pending_company_terminations'}),name='get-company-resignations'),
    path('approval-statistics/',TerminationApprovalViewSet.as_view({'get':'get_approval_statistics'}),name='get-approval-statistics')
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

    # Hierarchy-specific operations
    path('fetch-subordinates/', EmployeeHierarchyViewSet.as_view({'get': 'fetch_subordinates'}), name='employee-hierarchy-subordinates'),
    path('employees-by-level/', EmployeeHierarchyViewSet.as_view({'get': 'employees_by_level'}), name='employee-hierarchy-by-level'),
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

    # Legacy routes. Kept for one release so anything outside this repo still
    # pointing at the old paths gets an answer rather than a 404. `hierarchy-tree`
    # and `filter-hierarchy` both map onto `graph`, which is what they were: the
    # unfiltered and filtered halves of the same query.
    path('hierarchy-tree/', EmployeeHierarchyViewSet.as_view({'get': 'graph'}), name='employee-hierarchy-tree'),
    path('filter-hierarchy/', EmployeeHierarchyViewSet.as_view({'get': 'graph'}), name='employee-hierarchy-filter'),
    path('<int:pk>/fetch-hierarchy/', EmployeeHierarchyViewSet.as_view({'get': 'fetch_hierarchy'}), name='employee-hierarchy-fetch-legacy'),
    path('bulk-update/', EmployeeHierarchyViewSet.as_view({'post': 'bulk_assign'}), name='employee-hierarchy-bulk-update'),
    path('deactivate/', EmployeeHierarchyViewSet.as_view({'post': 'deactivate_hierarchy'}), name='employee-hierarchy-deactivate-legacy'),
]

investments = [

    #creating signatory layers
    path('fetch-signatory-layers/',InvestmentSignatoryLayerViewSet.as_view({'get': 'fetch_all'}), name='fetch-all'),
    path('<int:pk>/fetch-signatory-layer/', InvestmentSignatoryLayerViewSet.as_view({'get': 'fetch_signatory_layer'}), name='fetch-signatory-layer'),
    path('create-layer/',InvestmentSignatoryLayerViewSet.as_view({'post': 'create_investment_signatory_layer'}), name='create--investment-signatory-layer'),
    path('<int:pk>/update-layer/',InvestmentSignatoryLayerViewSet.as_view({'put': 'update_investment_signatory_layer'}), name='update-investment-signatory-layer'),
    path('<int:pk>/delete-layer/',InvestmentSignatoryLayerViewSet.as_view({'delete': 'delete_investment_signatory_layer'}), name='delete-investment-signatory-layer'),

    #approval layers
    path('fetch-all-approval-layer-status/',InvestmentSignatoryApprovalViewSet.as_view({'get': 'fetch_all_investment_approval_status'}), name='fetch-all-investment-approval-status'),
    path('fetch-all-approval-layer/',InvestmentSignatoryApprovalViewSet.as_view({'get': 'fetch_all'}), name='fetch-all'),
    path('<int:pk>/fetch-approval/',InvestmentSignatoryApprovalViewSet.as_view({'get': 'fetch_approval'}), name='fetch-approval'),
    path('<int:pk>/approve/',InvestmentSignatoryApprovalViewSet.as_view({'post': 'approve'}), name='approve'),
    path('<int:pk>/reject/',InvestmentSignatoryApprovalViewSet.as_view({'post': 'reject'}), name='reject'),

]

employee_investments = [

    path('my-investments/',EmployeeInvestmentsViewSet.as_view({'get': 'get_my_investments'}), name='get-my-investments'),
    path('fetch-all/',EmployeeInvestmentsViewSet.as_view({'get': 'fetch_all'}), name='fetch-all'),
    path('<int:pk>/fetch-investment/',EmployeeInvestmentsViewSet.as_view({'get': 'fetch_investment'}), name='fetch_investment'),
    path('create-request/',EmployeeInvestmentsViewSet.as_view({'post': 'create_employee_investment'}), name='create-employee-investment'),
    path('<int:pk>/update-request/',EmployeeInvestmentsViewSet.as_view({'put': 'update_employee_investment'}), name='update-employee-investment'),
    path('<int:pk>/delete-request/',EmployeeInvestmentsViewSet.as_view({'delete': 'delete_employee_investment'}), name='delete-employee-investment'),

]


external_scripts_routes = [
    path('write-basic-info-in-employee-info/', ExternalOperationsViewSet.as_view({'post': 'write_basic_info_in_Employee_info'}), name='write-basic-info-in-employee-info'),
]

# TODO: Remove legacy endpoints and code
employee_export_data_routes =[
    path('export-formats/', employee_export_data_viewset.EmployeeExportViewSet.as_view({'get': 'export_formats'}), name='employee-export-formats'),
    path('export-preview/', employee_export_data_viewset.EmployeeExportViewSet.as_view({'get': 'export_preview'}), name='employee-export-preview'),
    path('export-csv/', employee_export_data_viewset.EmployeeExportViewSet.as_view({'get': 'export_csv'}), name='employee-export-csv'),
    path('export-excel/', employee_export_data_viewset.EmployeeExportViewSet.as_view({'get': 'export_excel'}), name='employee-export-excel'),
    path('export-pdf/', employee_export_data_viewset.EmployeeExportViewSet.as_view({'get': 'export_pdf'}), name='employee-export-pdf'),
]

employee_information_download_routes = [
    path('download-employee-all-information/', EmployeeAllInformationDownloadViewSet.as_view({'get': 'download_employee_all_information'}), name='download-employee-all-information'),
]
employee_document_routes=[
    path('upload-documents/',EmployeeDocumentFileViewset.as_view({'post':'upload_documents'}),name='employee-upload-documents')
]

employee_newcomer_routes=[
    path('count/',EmployeeNewComerTerminationCountViewset.as_view({'get':'get_newcomer_termination_count'}),name='employee-newcomer-termination-count')
]

employee_emergency_contact = [

    path('fetch-all/', EmployeeEmergencyContactInformationViewSet.as_view({'get': 'fetch_all'}), name='fetch-all'),
    path('create/', EmployeeEmergencyContactInformationViewSet.as_view({'post': 'create_emergency_contact'}), name='create-emergency-contact'),
    path('<int:pk>/update/', EmployeeEmergencyContactInformationViewSet.as_view({'put': 'update_emergency_contact'}), name='update-emergency-contact'),
    path('<int:pk>/delete/', EmployeeEmergencyContactInformationViewSet.as_view({'delete': 'delete_emergency_contact'}), name='delete-emergency-contact')
]


employee_working_location_transfer_signatory_layer_routes = [

    path('fetch-utils/',EmployeeWorkingLocationTransferSignatoryLayerViewset.as_view({'get': 'fetch_utils'}), name='fetch-utils'),
    path('fetch-all-signatory-layer/', EmployeeWorkingLocationTransferSignatoryLayerViewset.as_view({'get': 'get_all_signatory_layers'}), name='get-all-signatory-layers'),
    path('<int:pk>/fetch-signatory-layer/',EmployeeWorkingLocationTransferSignatoryLayerViewset.as_view({'get':'get_individual_signatory_layer'}),name='get-individual-signatory-layer'),
    path('create-signatory-layer/',EmployeeWorkingLocationTransferSignatoryLayerViewset.as_view({'post':'create_employee_working_location_transfer_signatory_layer'}),name='create-employee-working-location-transfer-signatory-layer'),
    path('<int:pk>/update-signatory-layer/',EmployeeWorkingLocationTransferSignatoryLayerViewset.as_view({'patch':'update_employee_working_location_transfer_signatory_layer'}),name='update-employee-working-location-transfer-signatory-layer'),
    path('<int:pk>/delete-signatory-layer/',EmployeeWorkingLocationTransferSignatoryLayerViewset.as_view({'delete':'delete_employee_working_location_transfer_signatory_layer'}),name='delete-employee-working-location-transfer-signatory-layer')

]


employee_working_location_transfer_signatory_approval_layer_routes = [

    path('fetch-signatory-request/', EmployeeWorkingLocationTransferApprovalViewset.as_view({'get': 'fetch_signatory_requests'}), name='fetch-signatory-requests'),
    path('<int:pk>/fetch-request/', EmployeeWorkingLocationTransferApprovalViewset.as_view({'get': 'fetch_request'}), name='fetch-request'),
    path('can-override/',EmployeeWorkingLocationTransferApprovalViewset.as_view({'get':'fetch_can_override'}),name='fetch-can-override'),
    path('<int:pk>/can-approve-or-reject/',EmployeeWorkingLocationTransferApprovalViewset.as_view({'get':'can_approve_or_reject'}),name='can-approve-or-reject'),
    path('<int:pk>/approve/',EmployeeWorkingLocationTransferApprovalViewset.as_view({'post':'approve'}),name='approve'),
    path('<int:pk>/reject/',EmployeeWorkingLocationTransferApprovalViewset.as_view({'post':'reject'}),name='reject'),
    path('<int:pk>/override/',EmployeeWorkingLocationTransferApprovalViewset.as_view({'post':'override'}),name='override'),

]

employee_working_location_transfer_requests_rooutes = [

    path('fetch-utils/',EmployeeWorkingLocationTransferRequestViewset.as_view({'get': 'fetch_utils'}), name='fetch-utils'),
    path('fetch-request/',EmployeeWorkingLocationTransferRequestViewset.as_view({'get': 'fetch_initiator_request'}), name='fetch-initiator-request'),
    path('<int:pk>/fetch-a-request/',EmployeeWorkingLocationTransferRequestViewset.as_view({'get':'fetch_request'}), name='fetch-a-request'),
    path('fetch-location-request/',EmployeeWorkingLocationTransferRequestViewset.as_view({'get': 'fetch_location_transfer_history'}), name='fetch-location-transfer-history'),
    path('create/',EmployeeWorkingLocationTransferRequestViewset.as_view({'post': 'create_transfer_request'}), name='create-transfer-request'),
    path('<int:pk>/update/',EmployeeWorkingLocationTransferRequestViewset.as_view({'put': 'update_transfer_request'}), name='update-transfer-request'),
    path('<int:pk>/delete/',EmployeeWorkingLocationTransferRequestViewset.as_view({'delete': 'delete_transfer_request'}), name='delete-transfer-request'),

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

# Combine all routes under their respective paths
from .reports.urls import employee_report_routes

urlpatterns = [
    path('reports/', include(employee_report_routes)),

    # TODO: REMOVE LEGACY ENDPOINTS
    path('external-scripts/', include(external_scripts_routes)),
    path('employees/', include(employee_basic_info_routes)),
    path('employee-personal-info/', include(employee_personal_info_routes)),
    path('employee-educational-info/', include(employee_educational_info_routes)),
    path('employee-work-experience/', include(employee_work_experience_routes)),
    path('employee-nationality-info/', include(employee_nationality_info_routes)),
    path('employee-contact-info/', include(employee_contact_info_routes)),
    path('employee-medical-history/', include(employee_medical_history_routes)),
    path('employee-police-case-info/', include(employee_police_case_info_routes)),
    path('employee-bank-info/', include(employee_bank_info_routes)),
    path('employee-work-schedule/', include(employee_work_schedule_routes)),
    path('employee-resignations/',include(employee_resignation_routes)),
    path('company-resignation/',include(comapny_resignation_routes)),
    path('termination-signatory/',include(termination_signatory_routes)),
    path('termination-approval/',include(termination_approval_routes)),
    path('employee-hierarchy/',include(employee_hierarchy_routes)),
    path('employee-export-data/', include(employee_export_data_routes)),
    path('employee-document-uploads/',include(employee_document_routes)),
    path('employee-information-download/', include(employee_information_download_routes)),
    path('employee-document-uploads/',include(employee_document_routes)),
    path('employee-newcomer/',include(employee_newcomer_routes)),
    path('investments/',include(investments)),
    path('employee-investments/',include(employee_investments)),
    path('employee-emergency-contacts/', include(employee_emergency_contact)),


    #employee working location transfer
    path('employee-working-location-transfer-signatory-layer/',include(employee_working_location_transfer_signatory_layer_routes)),
    path('employee-working-location-transfer-signatory-approval-layer/',include(employee_working_location_transfer_signatory_approval_layer_routes)),
    path('employee-working-location-transfer-request-layer/',include(employee_working_location_transfer_requests_rooutes)),


    path('', include(router.urls)),

    
]