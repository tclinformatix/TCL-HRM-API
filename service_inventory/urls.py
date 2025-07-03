from django.urls import path, include
from rest_framework.routers import DefaultRouter
from service_inventory.views.store_viewsets import StoreViewSet
from service_inventory.views.item_category_viewset import ItemCategoryViewSet
from service_inventory.views.item_sub_category_viewset import ItemSubCategoryViewSet
from service_inventory.views.units_viewset import UnitsViewSet
from service_inventory.views.item_viewset import ItemViewSet

app_name = 'service_inventory'

router=DefaultRouter()
router.register(r'stores', StoreViewSet, basename='store')
router.register(r'categories', ItemCategoryViewSet, basename='itemcategory')
router.register(r'subcategories', ItemSubCategoryViewSet, basename='itemsubcategory')
router.register(r'units', UnitsViewSet, basename='units')
router.register(r'items', ItemViewSet, basename='item')

urlpatterns = [
    
    # Store endpoints
    path('stores/fetch-all/', StoreViewSet.as_view({'get': 'fetch_all'}), name='store-fetch-all'),
    path('stores/<int:pk>/fetch-store/', StoreViewSet.as_view({'get': 'fetch_store'}), name='store-fetch-single'),
    path('stores/fetch-by-company/', StoreViewSet.as_view({'get': 'fetch_by_company'}), name='store-fetch-by-company'),
    path('stores/fetch-by-location/', StoreViewSet.as_view({'get': 'fetch_by_location'}), name='store-fetch-by-location'),
    path('stores/create/', StoreViewSet.as_view({'post': 'create_store'}), name='store-create'),
    path('stores/<int:pk>/update/', StoreViewSet.as_view({'put': 'update_store'}), name='store-update'),
    path('stores/<int:pk>/delete/', StoreViewSet.as_view({'delete': 'delete_store'}), name='store-delete'),
    path('stores/<int:pk>/toggle-active/', StoreViewSet.as_view({'patch': 'toggle_active'}), name='store-toggle-active'),
    
    # Item Category endpoints
    path('categories/fetch-all/', ItemCategoryViewSet.as_view({'get': 'fetch_all'}), name='category-fetch-all'),
    path('categories/<int:pk>/fetch-category/', ItemCategoryViewSet.as_view({'get': 'fetch_category'}), name='category-fetch-single'),
    path('categories/search/', ItemCategoryViewSet.as_view({'get': 'search_categories'}), name='category-search'),
    path('categories/create/', ItemCategoryViewSet.as_view({'post': 'create_category'}), name='category-create'),
    path('categories/<int:pk>/update/', ItemCategoryViewSet.as_view({'put': 'update_category'}), name='category-update'),
    path('categories/<int:pk>/delete/', ItemCategoryViewSet.as_view({'delete': 'delete_category'}), name='category-delete'),
    
    # Item SubCategory endpoints
    path('subcategories/fetch-all/', ItemSubCategoryViewSet.as_view({'get': 'fetch_all'}), name='subcategory-fetch-all'),
    path('subcategories/<int:pk>/fetch-subcategory/', ItemSubCategoryViewSet.as_view({'get': 'fetch_subcategory'}), name='subcategory-fetch-single'),
    path('subcategories/fetch-by-category/', ItemSubCategoryViewSet.as_view({'get': 'fetch_by_category'}), name='subcategory-fetch-by-category'),
    path('subcategories/create/', ItemSubCategoryViewSet.as_view({'post': 'create_subcategory'}), name='subcategory-create'),
    path('subcategories/<int:pk>/update/', ItemSubCategoryViewSet.as_view({'put': 'update_subcategory'}), name='subcategory-update'),
    path('subcategories/<int:pk>/delete/', ItemSubCategoryViewSet.as_view({'delete': 'delete_subcategory'}), name='subcategory-delete'),
    
    # Units endpoints
    path('units/fetch-all/', UnitsViewSet.as_view({'get': 'fetch_all'}), name='units-fetch-all'),
    path('units/<int:pk>/fetch-unit/', UnitsViewSet.as_view({'get': 'fetch_unit'}), name='units-fetch-single'),
    path('units/search/', UnitsViewSet.as_view({'get': 'search_units'}), name='units-search'),
    path('units/create/', UnitsViewSet.as_view({'post': 'create_unit'}), name='units-create'),
    path('units/<int:pk>/update/', UnitsViewSet.as_view({'put': 'update_unit'}), name='units-update'),
    path('units/<int:pk>/delete/', UnitsViewSet.as_view({'delete': 'delete_unit'}), name='units-delete'),
    
    # Item endpoints
    path('items/fetch-all/', ItemViewSet.as_view({'get': 'fetch_all'}), name='item-fetch-all'),
    path('items/<int:pk>/fetch-item/', ItemViewSet.as_view({'get': 'fetch_item'}), name='item-fetch-single'),
    path('items/fetch-by-category/', ItemViewSet.as_view({'get': 'fetch_by_category'}), name='item-fetch-by-category'),
    path('items/fetch-by-subcategory/', ItemViewSet.as_view({'get': 'fetch_by_subcategory'}), name='item-fetch-by-subcategory'),
    path('items/search/', ItemViewSet.as_view({'get': 'search_items'}), name='item-search'),
    path('items/create/', ItemViewSet.as_view({'post': 'create_item'}), name='item-create'),
    path('items/<int:pk>/update/', ItemViewSet.as_view({'put': 'update_item'}), name='item-update'),
    path('items/<int:pk>/delete/', ItemViewSet.as_view({'delete': 'delete_item'}), name='item-delete'),
    
    # Include router URLs for additional functionality
    path('', include(router.urls)),
]