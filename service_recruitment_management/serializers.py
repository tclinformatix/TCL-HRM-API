import os

from rest_framework import serializers
from .models import *

class JobPostingSerializer(serializers.ModelSerializer):
    class Meta:
        model = JobPosting
        fields = '__all__'
        read_only_fields = ('created_at', 'updated_at')
    
    
    def update(self, instance, validated_data):
        if 'cover_image' in validated_data and validated_data['cover_image']:
            if instance.cover_image:
                old_photo_path = instance.cover_image.path
                if os.path.isfile(old_photo_path):
                    try:
                        os.remove(old_photo_path)
                    except OSError as e:
                        print(f"Error deleting old cover image: {e}")
        return super().update(instance, validated_data)