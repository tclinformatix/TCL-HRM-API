from django.urls import path, include
from rest_framework.routers import DefaultRouter
from .view.mess_fooding_viewset import MessFoodingViewSet
from .view.mess_fooding_header_viewset import MessFoodingHeaderViewSet
from .view.mess_fooding_credited_viewset import MessFoodingCreditedViewSet
from .view.mess_fooding_debited_viewset import MessFoodingDebitedViewSet
from .view.mess_fooding_debited_bulk_viewset import MessFoodingDebitedBulkUploadViewSet
from .utlity_views.utility_views import MessFoodingUtlityViewset


# Create a router and register our viewset with it
router = DefaultRouter()
router.register('mess-fooding',MessFoodingViewSet,basename='mess-fooding')
router.register('mess-fooding-header',MessFoodingHeaderViewSet,basename='mess-fooding-header')
router.register('mess-fooding-credited',MessFoodingCreditedViewSet,basename='mess-fooding-credited')
# Registered before 'mess-fooding-debited' so `bulk/...` is not read as a record pk.
router.register('mess-fooding-debited/bulk',MessFoodingDebitedBulkUploadViewSet,basename='mess-fooding-debited-bulk')
router.register('mess-fooding-debited',MessFoodingDebitedViewSet,basename='mess-fooding-debited')
router.register('mess-fooding-util',MessFoodingUtlityViewset,basename='mess-fooding-util')

urlpatterns = [
    path('', include(router.urls)),
]