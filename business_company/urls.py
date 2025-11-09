from django.urls import path, include
from rest_framework.routers import DefaultRouter
from .views_company import *
from .views_company_group import *
from .holiday_viewsets import HolidayViewset,EmployeeSpecificHolidayViewset

app_name = 'business_company'

router=DefaultRouter()
router.register(r'industry', IndustryViewSet, basename='industry')
router.register(r'company-group', CompanyGroupViewSet, basename='company-group')
router.register(r'company-relationship',CompanyRelationshipViewSet,basename='company-relationship')
router.register(r'company', CompanyViewSet, basename='company')
router.register(r'company-location', CompanyLocationViewSet, basename='company-location')
router.register(r'company-department-type',CompanyDepartmentTypeViewSet,basename='company-department-type')
router.register(r'company-department', CompanyDepartmentViewSet, basename='company-department')
router.register(r'company-designation', DesignationViewSet, basename='company-designation')
router.register(r'company-employeeID-settings', EmployeeIDSettings, basename='company-employeeid-settings')
router.register(r'holidays',HolidayViewset,basename='holidays')
router.register(r'employee-specific',EmployeeSpecificHolidayViewset,basename='employee-specific')

urlpatterns = [
    path('', include(router.urls)),

]
