from django.urls import path, include
from rest_framework.routers import DefaultRouter
from .views_company import *
from .views_company_group import *
from .holiday_viewsets import HolidayViewset
from .views.industry_viewset import IndustryViewset_
from .views.company_group_viewset import CompanyGroupViewset_
from .views.company_viewset import CompanyViewset_
from .views.company_location_viewset import CompanyLocationViewset_
from .views.department_type_viewset import DepartmentTypeViewset_
from .views.company_department_viewset import CompanyDepartmentViewset_
from .views.company_designation_viewset import CompanyDesignationViewset_
from .views.employee_id_settings_viewset import CompanyEmployeeIdSettingsViewset_
from .views.company_relationship_viewset import CompanyRelationshipViewset_

app_name = 'business_company'

router=DefaultRouter()
router.register(r'industry', IndustryViewset_, basename='industry')
router.register(r'company-group', CompanyGroupViewset_, basename='company-group')
router.register(r'company', CompanyViewset_, basename='company')
router.register(r'company-location', CompanyLocationViewset_, basename='company-location')
router.register(r'company-department-type',DepartmentTypeViewset_,basename='company-department-type')
router.register(r'company-department', CompanyDepartmentViewset_, basename='company-department')
router.register(r'company-designation', CompanyDesignationViewset_, basename='company-designation')
router.register(r'company-employee-id-settings', CompanyEmployeeIdSettingsViewset_, basename='company-employee-id-settings')
router.register(r'company-employeeID-settings', CompanyEmployeeIdSettingsViewset_, basename='company-employeeid-settings')
router.register(r'company-relationship', CompanyRelationshipViewset_, basename='company-relationship')
router.register(r'holidays',HolidayViewset,basename='holidays')

urlpatterns = [
    path('', include(router.urls)),

]
