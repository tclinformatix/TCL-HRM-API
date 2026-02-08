from rest_framework import status, generics, permissions
from rest_framework.decorators import api_view, permission_classes,action
from rest_framework.response import Response
from rest_framework import viewsets
from django.db.models import Count, Q
from django.utils import timezone
from datetime import timedelta
from .models import Notification, UserNotification, FCMDevice
from business_company.models import Company
from .serializers import (
    NotificationSerializer, UserNotificationSerializer, 
    FCMDeviceSerializer
)
from .utils.service import notification_service
import logging
from manage_permissions.manage_permission_decorators import require_permission
from django.views.decorators.cache import cache_page
from django.views.decorators.vary import vary_on_headers
from django.utils.decorators import method_decorator

logger = logging.getLogger(__name__)

class NotificationViewSet(viewsets.ViewSet):

    permission_classes = [permissions.IsAuthenticated]

    @require_permission(['restricted'],['view'])
    @action(detail=False,methods=['GET'],url_name='fetch-fcm',url_path='fetch-fcm')
    def fetch_fcm(self,request):

        if not request.user.is_staff:
            return Response({'error':'You are not allowed to do this action'},status=status.HTTP_403_FORBIDDEN)
        
        fcm = FCMDevice.objects.all()
        serailizer = FCMDeviceSerializer(fcm,many=True)
        return Response(serailizer.data,status=status.HTTP_200_OK)
    
    @require_permission(['restricted'],['view'])
    @action(detail=True,methods=['GET'],url_name='fetch-fcm-detail',url_path='fetch-fcm-detail')
    def fetch_fcm_detail(self,request,pk=None):
        if not request.user.is_staff:
            return Response({'error':'You are not allowed to do this action'},status=status.HTTP_403_FORBIDDEN)
        
        try:
            fcm = FCMDevice.objects.get(pk=pk)
            serailizer = FCMDeviceSerializer(fcm,many=True)
            return Response(serailizer.data,status=status.HTTP_200_OK)
        except:
            return Response({'error':'No FCM detail found'},status=status.HTTP_200_OK)
        
    @require_permission(['restricted'],['view'])
    @action(detail=False,methods=['GET'],url_name='fetch-all-notifications',url_path='fetch-all-notifications')
    def fetch_all_notifications(self,request):
        
        company_id = request.query_params.get('company_id','')

        if not request.user.is_staff:
            return Response({'error':'You are not allowed to do this action'},status=status.HTTP_403_FORBIDDEN)

            
        if company_id:
            try:
                company = Company.objects.get(id=company_id)
                notifications = Notification.objects.filter(company=company)
            except:
                return Response({'error':'No Company found with this id'},status=status.HTTP_400_BAD_REQUEST)
        else:
            notifications = Notification.objects.all()

        serializer = NotificationSerializer(notifications,many=True)
        return Response(serializer.data,status=status.HTTP_200_OK)
    
    @require_permission(['restricted'],['view'])
    @action(detail=True,methods=['GET'],url_name='fetch-notification',url_path='fetch-notification')
    def fetch_notification(self,request,pk=None):
        
        try:
            notifications = Notification.objects.get(pk=pk)
        except:
            return Response({'error':f'No Notification Found found with this pk, {pk}'},status=status.HTTP_400_BAD_REQUEST)
        serializer = NotificationSerializer(notifications,many=True)
        return Response(serializer.data,status=status.HTTP_200_OK)
    
    @method_decorator(vary_on_headers("Authorization"))
    @method_decorator(cache_page(60 * 15))
    @action(detail=False,methods=['GET'],url_name='fetch-user-notifications',url_path='fetch-user-notifications')
    def fetch_user_notifications(self,request):

        user = request.user
        notification = UserNotification.objects.filter(notification_to=user)
        serializer = UserNotificationSerializer(notification,many=True)
        return Response(serializer.data,status=status.HTTP_200_OK)
    
    @method_decorator(vary_on_headers("Authorization"))
    @method_decorator(cache_page(60 * 15))
    @action(detail=False,methods=['GET'],url_name='fetch-user-unread-notifications',url_path='fetch-user-unread-notifications')
    def fetch_user_unread_notification(self,request):

        user = request.user
        notification = UserNotification.objects.filter(notification_to=user,read=False)
        serializer = UserNotificationSerializer(notification,many=True)
        return Response(serializer.data,status=status.HTTP_200_OK)
    
    @action(detail=False,methods=['PUT'],url_name='mark-as-read',url_path='mark-as-read')
    def mark_as_read(self,request):

        notification_ids = request.data.getlist('notification_ids',[])
        mark_all = request.data.get('mark_all',False)
        if mark_all == 'true' or mark_all:
            mark_all = True
        if not notification_ids:
            return Response({'error':'Notification Id is required'},status=status.HTTP_400_BAD_REQUEST)
        try:
            if mark_all:
                count = notification_service.mark_all_as_read(request.user)
            else:
                count = notification_service.mark_as_read(request.user, notification_ids)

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
        
