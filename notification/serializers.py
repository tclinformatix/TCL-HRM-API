from rest_framework import serializers
from .models import Notification, UserNotification, FCMDevice
from authentication.models import HRMUser

class FCMDeviceSerializer(serializers.ModelSerializer):
    username = serializers.CharField(source='user.username', read_only=True)
    
    class Meta:
        model = FCMDevice
        fields = ['id', 'token', 'device_type', 'device_name', 'device_id', 'app_version', 'is_active', 'username', 'created_at', 'updated_at']
        read_only_fields = ['id', 'created_at', 'updated_at', 'username']
    
    def create(self, validated_data):
        validated_data['user'] = self.context['request'].user
        return super().create(validated_data)

class NotificationSerializer(serializers.ModelSerializer):
    company_name = serializers.CharField(source='company.name', read_only=True)
    created_by_name = serializers.CharField(source='created_by.username', read_only=True)
    
    class Meta:
        model = Notification
        fields = [
            'id', 'notification_type', 'title', 'description', 'link', 
            'company', 'company_name', 'created_by', 'created_by_name',
            'created_at', 'updated_at'
        ]
        read_only_fields = ['id', 'created_at', 'updated_at', 'company_name', 'created_by_name']

class UserNotificationSerializer(serializers.ModelSerializer):
    notification = NotificationSerializer(read_only=True)
    notification_to_name = serializers.CharField(source='notification_to.username', read_only=True)
    created_at = serializers.SerializerMethodField()
    read_at = serializers.SerializerMethodField()
    time_ago = serializers.SerializerMethodField()
    
    class Meta:
        model = UserNotification
        fields = [
            'id',
            'notification',
            'notification_to',
            'notification_to_name',
            'read',
            'read_at',
            'push_sent',
            'push_sent_at',
            'created_at',
            'time_ago',
        ]
        read_only_fields = [
            'id',
            'created_at',
            'notification_to_name',
            'time_ago',
        ]

    def get_created_at(self, obj):
        return obj.created_at.strftime('%d/%m/%Y') if obj.created_at else None

    def get_read_at(self, obj):
        return obj.read_at.strftime('%d/%m/%Y') if obj.read_at else None

    def get_time_ago(self, obj):
        from django.utils.timesince import timesince
        return timesince(obj.created_at)