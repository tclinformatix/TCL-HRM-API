from rest_framework import serializers
from .models import Notification, UserNotification, FCMDevice
from authentication.models import HRMUser

class FCMDeviceSerializer(serializers.ModelSerializer):
    username = serializers.CharField(source='user.username', read_only=True)
    
    class Meta:
        model = FCMDevice
        fields = ['id', 'token', 'device_type', 'device_name', 'is_active', 'username', 'created_at']
        read_only_fields = ['id', 'created_at', 'username']
    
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
    time_ago = serializers.SerializerMethodField()
    
    class Meta:
        model = UserNotification
        fields = [
            'id', 'notification', 'notification_to', 'notification_to_name', 
            'read', 'read_at', 'push_sent', 'push_sent_at', 'created_at', 'time_ago'
        ]
        read_only_fields = ['id', 'created_at', 'notification_to_name', 'time_ago']
    
    def get_time_ago(self, obj):
        from django.utils.timesince import timesince
        return timesince(obj.created_at)

class CreateNotificationSerializer(serializers.Serializer):
    notification_type = serializers.ChoiceField(
        choices=Notification.NOTIFICATION_TYPES,
        default='info'
    )
    title = serializers.CharField(max_length=255)
    description = serializers.CharField()
    link = serializers.URLField(required=False, allow_blank=True)
    
    # Targeting options
    employee_ids = serializers.ListField(
        child=serializers.CharField(),
        required=False,
        allow_empty=False
    )
    user_ids = serializers.ListField(
        child=serializers.IntegerField(),
        required=False,
        allow_empty=False
    )
    company_id = serializers.IntegerField(required=False)
    department_id = serializers.IntegerField(required=False)
    location_id = serializers.IntegerField(required=False)
    send_to_all_company = serializers.BooleanField(default=False)

    def validate(self, data):
        targeting_options = [
            data.get('employee_ids'),
            data.get('user_ids'),
            data.get('company_id'),
            data.get('department_id'),
            data.get('location_id'),
            data.get('send_to_all_company')
        ]
        
        if not any(targeting_options):
            raise serializers.ValidationError(
                "Must specify at least one targeting option"
            )
        
        if data.get('send_to_all_company') and not data.get('company_id'):
            raise serializers.ValidationError(
                "company_id is required when send_to_all_company is True"
            )
        
        return data

class MarkAsReadSerializer(serializers.Serializer):
    notification_ids = serializers.ListField(
        child=serializers.UUIDField(),
        required=False,
        allow_empty=False
    )
    mark_all = serializers.BooleanField(default=False)
    
    def validate(self, data):
        if not data.get('mark_all') and not data.get('notification_ids'):
            raise serializers.ValidationError(
                "Either mark_all=True or provide notification_ids"
            )
        return data

class NotificationStatsSerializer(serializers.Serializer):
    total_notifications = serializers.IntegerField()
    unread_count = serializers.IntegerField()
    read_count = serializers.IntegerField()
    today_count = serializers.IntegerField()
    this_week_count = serializers.IntegerField()
    by_type = serializers.DictField()