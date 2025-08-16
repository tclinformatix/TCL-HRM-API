from rest_framework import serializers
from .models import *

class JobPostingSerializer(serializers.ModelSerializer):
    class Meta:
        model = JobPosting
        fields = '__all__'
        read_only_fields = ('created_at', 'updated_at')
