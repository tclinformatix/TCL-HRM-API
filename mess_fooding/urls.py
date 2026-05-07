from django.urls import path, include
from rest_framework.routers import DefaultRouter
from .view.mess_fooding_viewset import MessFoodingViewSet


# Create a router and register our viewset with it
router = DefaultRouter()
router.register('mess-fooding',MessFoodingViewSet,basename='mess-fooding')

urlpatterns = [
    path('', include(router.urls)),
]