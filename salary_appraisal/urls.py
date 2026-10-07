from django.urls import path,include
from rest_framework.routers import DefaultRouter


app_name='salary_appraisal'

from .views.employee_salary_increment_request import EmployeeSalaryIncrementViewSet
from .views.salary_increment_management_viewset import SalaryIncrementManagementViewSet
from .views.hr_salary_appraisal_viewset import HRSalaryAppraisalViewSet
from .views.generate_salary_appraisal_report_viewset import SalaryAppraisalReportViewSet
from .views.company_salary_appraisal_settings_viewset import CompanySalaryAppraisalSettingsViewSet
from .views.company_salary_appraisal_viewset import CompanySalaryAppraisalViewSet

router = DefaultRouter()
router.register('company-salary-appraisal-settings',CompanySalaryAppraisalSettingsViewSet,basename='company-salary-appraisal-settings')
router.register('company-salary-appraisal',CompanySalaryAppraisalViewSet,basename='company-salary-appraisal')
router.register('salary-appraisal', EmployeeSalaryIncrementViewSet,basename='salary-appraisal')
router.register('salary-increment-management',SalaryIncrementManagementViewSet,basename='salary-increment-management')
router.register('hr-salary-appraisal',HRSalaryAppraisalViewSet,basename='hr-salary-appraisal')
router.register('generate-report',SalaryAppraisalReportViewSet,basename='generate-report')

urlpatterns = [
    path('', include(router.urls)),
]
