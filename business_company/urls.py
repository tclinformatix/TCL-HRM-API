from django.urls import path, include
from rest_framework.routers import DefaultRouter
from .views_company import *

app_name = 'business_company'

router=DefaultRouter()
router.register(r'industry', IndustryViewSet, basename='industry')
router.register(r'company', CompanyViewSet, basename='company')

urlpatterns = [
    path('', include(router.urls)),
]
