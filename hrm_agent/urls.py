from django.urls import path,include
from rest_framework.routers import DefaultRouter
from .views.leave.views import AgenticLeaveViewSet


app_name='hrm_agent'

router = DefaultRouter()
router.register('leave',AgenticLeaveViewSet,basename='leave')


urlpatterns = [
    path('', include(router.urls)),
]
