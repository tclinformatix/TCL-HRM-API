from django.urls import path, include
from rest_framework.routers import DefaultRouter

app_name = 'dashboard'

router=DefaultRouter()
#router.register(r'document-category', DocumentCategoryViewset, basename='document-category')

urlpatterns = [
    path('', include(router.urls)),
]
