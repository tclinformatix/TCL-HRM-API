from django.urls import path, include
from rest_framework.routers import DefaultRouter
from .inventory_viewset import *

app_name = 'service_inventory'

router=DefaultRouter()

# router.register(r'category', CategoryViewset, basename='category')
# router.register(r'item',ItemViewset,basename='item')
# router.register(r'item-request',ItemRequestViewSet,basename='item-request')
# router.register(r'item-assignments',ItemAssignmentViewSet,basename='item-assignment'),
# router.register(r'store',StoreViewset,basename='stores')
urlpatterns = [
    # path('', include(router.urls)),
]