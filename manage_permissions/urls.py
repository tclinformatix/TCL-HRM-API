from django.urls import path, include
from rest_framework.routers import DefaultRouter
from .permission_viewset import *


router = DefaultRouter()
# router.register('feature',FeatureViewSet,basename='feature')
# router.register('action',ActionViewSet,basename='action')
# router.register('permission',PermissionViewSet,basename='permission')
# router.register('role',RoleViewSet,basename='role')
# router.register('role-permission',RolePermissionViewSet,basename='role-permission')
# router.register('user-role',UserRoleViewSet,basename='user-role')
# router.register('user-permission',UserPermissionViewSet,basename='user-permission')
# router.register('check-permission',PermissionCheckViewSet,basename='check-permission')

urlpatterns = [
    # path('', include(router.urls)),
]
