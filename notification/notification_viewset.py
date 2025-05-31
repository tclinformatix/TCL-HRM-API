from rest_framework import status, generics, permissions
from rest_framework.decorators import api_view, permission_classes
from rest_framework.response import Response
from rest_framework.views import APIView
from django.db.models import Count, Q
from django.utils import timezone
from datetime import timedelta
from .models import Notification, UserNotification, FCMDevice
from .serializers import (
    NotificationSerializer, UserNotificationSerializer, 
    CreateNotificationSerializer, FCMDeviceSerializer, 
    MarkAsReadSerializer, NotificationStatsSerializer
)
from .service import notification_service
import logging

logger = logging.getLogger(__name__)

class FCMDeviceListCreateView(generics.ListCreateAPIView):
    serializer_class = FCMDeviceSerializer
    permission_classes = [permissions.IsAuthenticated]
    
    def get_queryset(self):
        return FCMDevice.objects.filter(user=self.request.user)

class FCMDeviceDetailView(generics.RetrieveUpdateDestroyAPIView):
    serializer_class = FCMDeviceSerializer
    permission_classes = [permissions.IsAuthenticated]
    
    def get_queryset(self):
        return FCMDevice.objects.filter(user=self.request.user)

class NotificationListCreateView(APIView):
    permission_classes = [permissions.IsAuthenticated]
    
    def get(self, request):
        """Get all notifications (admin/staff only)"""
        if not request.user.is_staff:
            return Response(
                {'error': 'Permission denied'}, 
                status=status.HTTP_403_FORBIDDEN
            )
        
        notifications = Notification.objects.all().order_by('-created_at')
        
        # Filter by company if provided
        company_id = request.query_params.get('company_id')
        if company_id:
            notifications = notifications.filter(company_id=company_id)
        
        serializer = NotificationSerializer(notifications, many=True)
        return Response(serializer.data)

# User's Notifications
class MyNotificationsView(generics.ListAPIView):
    serializer_class = UserNotificationSerializer
    permission_classes = [permissions.IsAuthenticated]
    
    def get_queryset(self):
        queryset = UserNotification.objects.filter(
            notification_to=self.request.user
        ).select_related('notification').order_by('-created_at')
        
        # Filter by read status
        unread_only = self.request.query_params.get('unread_only', '').lower() == 'true'
        if unread_only:
            queryset = queryset.filter(read=False)
        
        # Filter by notification type
        notification_type = self.request.query_params.get('type')
        if notification_type:
            queryset = queryset.filter(notification__notification_type=notification_type)
        
        return queryset

class NotificationDetailView(generics.RetrieveAPIView):
    serializer_class = UserNotificationSerializer
    permission_classes = [permissions.IsAuthenticated]
    
    def get_queryset(self):
        return UserNotification.objects.filter(notification_to=self.request.user)

class MarkNotificationsAsReadView(APIView):
    permission_classes = [permissions.IsAuthenticated]
    
    def post(self, request):
        serializer = MarkAsReadSerializer(data=request.data)
        if not serializer.is_valid():
            return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)
        
        data = serializer.validated_data
        
        try:
            if data.get('mark_all'):
                count = notification_service.mark_all_as_read(request.user)
            else:
                count = notification_service.mark_as_read(request.user, data['notification_ids'])
            
            return Response({
                'success': True,
                'marked_count': count,
                'message': f'Marked {count} notifications as read'
            })
            
        except Exception as e:
            logger.error(f"Error marking notifications as read: {e}")
            return Response(
                {'error': 'Failed to mark notifications as read'}, 
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )


@api_view(['GET'])
@permission_classes([permissions.IsAuthenticated])
def unread_count(request):
    """Get unread notification count for current user"""
    count = notification_service.get_unread_count(request.user)
    return Response({'unread_count': count})

@api_view(['POST'])
@permission_classes([permissions.IsAuthenticated])
def mark_single_as_read(request, notification_id):
    """Mark a single notification as read"""
    try:
        user_notification = UserNotification.objects.get(
            notification__id=notification_id,
            notification_to=request.user
        )
        user_notification.mark_as_read()
        
        return Response({
            'success': True,
            'message': 'Notification marked as read'
        })
        
    except UserNotification.DoesNotExist:
        return Response(
            {'error': 'Notification not found'}, 
            status=status.HTTP_404_NOT_FOUND
        )
    except Exception as e:
        logger.error(f"Error marking notification as read: {e}")
        return Response(
            {'error': 'Failed to mark notification as read'}, 
            status=status.HTTP_500_INTERNAL_SERVER_ERROR
        )

@api_view(['DELETE'])
@permission_classes([permissions.IsAuthenticated])
def delete_notification(request, notification_id):
    """Delete a notification (admin only)"""
    if not request.user.is_staff:
        return Response(
            {'error': 'Permission denied'}, 
            status=status.HTTP_403_FORBIDDEN
        )
    
    try:
        success = notification_service.delete_notification(notification_id)
        if success:
            return Response({
                'success': True,
                'message': 'Notification deleted successfully'
            })
        else:
            return Response(
                {'error': 'Notification not found'}, 
                status=status.HTTP_404_NOT_FOUND
            )
    except Exception as e:
        logger.error(f"Error deleting notification: {e}")
        return Response(
            {'error': 'Failed to delete notification'}, 
            status=status.HTTP_500_INTERNAL_SERVER_ERROR
        )