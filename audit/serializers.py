from rest_framework import serializers
from django.contrib.auth import get_user_model
from .models import CRUDLog

User = get_user_model()

class UserMinimalSerializer(serializers.ModelSerializer):
    """Minimal serializer for User model to include in CRUD log records"""
    class Meta:
        model = User
        fields = ['id', 'username']

class CRUDLogSerializer(serializers.ModelSerializer):
    """Serializer for CRUD log entries"""
    user = UserMinimalSerializer(read_only=True)
    action_display = serializers.CharField(source='get_action_display', read_only=True)
    
    class Meta:
        model = CRUDLog
        fields = [
            'id', 
            'user', 
            'action', 
            'action_display',
            'model_name', 
            'record_id', 
            'timestamp', 
            'ip_address', 
            'changes'
        ]
        read_only_fields = fields  # All fields are read-only for audit logs

class CRUDLogHistorySerializer(serializers.Serializer):
    """
    Serializer for presenting object history with before and after states
    This is used to show change history for a particular record
    """
    id = serializers.UUIDField(read_only=True)
    user = UserMinimalSerializer(read_only=True)
    timestamp = serializers.DateTimeField(read_only=True)
    action = serializers.CharField(read_only=True)
    action_display = serializers.CharField(read_only=True)
    
    # For changes display
    before_state = serializers.JSONField(read_only=True)
    after_state = serializers.JSONField(read_only=True)
    changed_fields = serializers.ListField(
        child=serializers.CharField(),
        read_only=True
    )
    
    def to_representation(self, instance):
        """
        Custom representation to calculate before and after states
        """
        representation = super().to_representation(instance)
        
        # Set action display
        representation['action_display'] = dict(CRUDLog.ACTION_CHOICES).get(instance.action)
        
        # Handle different action types
        if instance.action == 'CREATE':
            representation['before_state'] = None
            representation['after_state'] = instance.changes
            representation['changed_fields'] = list(instance.changes.keys()) if instance.changes else []
            
        elif instance.action == 'UPDATE':
            # For updates, the changes field contains only the modified fields
            representation['before_state'] = None  # We don't store the full before state
            representation['after_state'] = instance.changes
            representation['changed_fields'] = list(instance.changes.keys()) if instance.changes else []
            
        elif instance.action == 'DELETE':
            representation['before_state'] = instance.changes
            representation['after_state'] = None
            representation['changed_fields'] = list(instance.changes.keys()) if instance.changes else []
            
        elif instance.action == 'READ':
            representation['before_state'] = None
            representation['after_state'] = None
            representation['changed_fields'] = []
            
        return representation