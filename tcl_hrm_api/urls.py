"""
URL configuration for tcl_hrm_api project.

The `urlpatterns` list routes URLs to views. For more information please see:
    https://docs.djangoproject.com/en/5.2/topics/http/urls/
Examples:
Function views
    1. Add an import:  from my_app import views
    2. Add a URL to urlpatterns:  path('', views.home, name='home')
Class-based views
    1. Add an import:  from other_app.views import Home
    2. Add a URL to urlpatterns:  path('', Home.as_view(), name='home')
Including another URLconf
    1. Import the include() function: from django.urls import include, path
    2. Add a URL to urlpatterns:  path('blog/', include('blog.urls'))
"""
from django.contrib import admin
from django.urls import path,include
from django.conf import settings
from django.conf.urls.static import static

urlpatterns = [
    path('admin/', admin.site.urls),
    path('api/auth/', include('authentication.urls')),
    path('api/audit/', include('audit.urls')),
    path('api/business_company/', include('business_company.urls')),
    path('api/employee/', include('employee.urls')),
    path('api/service_leave_management/', include('service_leave_management.urls')),
    path('api/service_attendance/',include('attendance.urls')),
    path('api/service_payroll/', include('service_payroll.urls')),
    path('api/service_notification/',include('notification.urls')),
    path('api/service_permission/',include('manage_permissions.urls')),
    path('api/service_recruitment_management/', include('service_recruitment_management.urls')),
    path('api/core_hr/',include('core_hr.urls')),
    path('api/dashboard/',include('dashboard.urls')),
    path('api/ai-access/', include('ai_access.urls')),
    path('api/salary_appraisal/',include('salary_appraisal.urls')),
    path('api/sync_provider/', include('sync_provider.urls')),
    path('api/system_manager/', include('system_manager.urls')),
    path('api/mess-fooding/',include('mess_fooding.urls')),
    path('api/signatory/', include('signatory_bridge.urls')),
]
urlpatterns += static(settings.MEDIA_URL, document_root=settings.MEDIA_ROOT)
urlpatterns += static(settings.STATIC_URL, document_root=settings.STATIC_ROOT)
