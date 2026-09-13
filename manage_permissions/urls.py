from django.urls import path, include
from rest_framework.routers import DefaultRouter
from .manage_permissions_viewset import *

router = DefaultRouter()
router.register('feature',FeatureViewSet,basename='feature')
router.register('action',ActionViewSet,basename='action')
router.register('permission',PermissionViewSet,basename='permission')
router.register('role',RoleViewSet,basename='role')
router.register('role-permission',RolePermissionViewSet,basename='role-permission')
router.register('user-role',UserRoleViewSet,basename='user-role')
router.register('user-permission',UserPermissionViewSet,basename='user-permission')
router.register('permission-check',PermissionCheckViewSet,basename='permission-check')
router.register('role-extended-permission', RoleExtentededPermissionViewSet, basename='role-extended-permission')
router.register('user-extended-permission', UserExtentededPermissionViewSet, basename='user-extended-permission')
router.register('bulk-operation', PermissionBulkOperationViewSet, basename='bulk-operation')
router.register('default-permission', DefaultPermissionViewSet, basename='default-permission')

urlpatterns = [
    path('', include(router.urls)),
]
