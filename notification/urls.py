from django.urls import path, include

notification_routes = [
    
]

# Main URL patterns
urlpatterns = [
    path('notification-settings/', include(notification_routes)),
]