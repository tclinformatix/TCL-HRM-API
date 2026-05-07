from django.urls import path, include
from rest_framework.routers import DefaultRouter
from .view.mess_fooding_viewset import MessFoodingViewSet
from .view.mess_fooding_header_viewset import MessFoodingHeaderViewSet


# Create a router and register our viewset with it
router = DefaultRouter()
router.register('mess-fooding',MessFoodingViewSet,basename='mess-fooding')
router.register('mess-fooding-header',MessFoodingHeaderViewSet,basename='mess-fooding-header')

urlpatterns = [
    path('', include(router.urls)),
]