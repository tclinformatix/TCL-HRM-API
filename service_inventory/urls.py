from django.urls import path, include
from rest_framework.routers import DefaultRouter
from .inventory_viewset import *

app_name = 'service_inventory'

router=DefaultRouter()

router.register(r'category', CategoryViewset, basename='category')
urlpatterns = [
    path('', include(router.urls)),
]