from django.urls import path, include
from rest_framework.routers import DefaultRouter
from .views import *

app_name = 'business_company'

router=DefaultRouter()
router.register(r'industry', IndustryViewSet, basename='industry')

urlpatterns = [
    path('', include(router.urls)),
]
