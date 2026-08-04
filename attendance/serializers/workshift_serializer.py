from rest_framework import serializers
from ..models import WorkShift

class WorkShiftListSerializer(serializers.ModelSerializer):

    company = serializers.SerializerMethodField()
    department = serializers.SerializerMethodField()
    location = serializers.SerializerMethodField()

    class Meta:
        model = WorkShift
        fields = ['id','company','department','location','start_time','end_time','created_at',
                  'name']

    def get_company(self,obj):
        if obj.company:
            return [
                {
                    'id':com.id,
                    'name':com.name
                } for com in obj.company.all()
            ]
        return []

    def get_department(self,obj):
        if obj.department:
            return [
                {
                    'id':dept.id,
                    'name':dept.name
                } for dept in obj.department.all()
            ]
        return []

    def get_location(self,obj):
        if obj.location:
            return [
                {
                    'id':loc.id,
                    'name':loc.name
                } for loc in obj.location.all()
            ]

class WorkShiftSerializer(serializers.ModelSerializer):
    is_24_hour_shift = serializers.SerializerMethodField()
    company_details = serializers.SerializerMethodField()
    department_details = serializers.SerializerMethodField()
    location_details = serializers.SerializerMethodField()
    class Meta:
        model = WorkShift
        fields = [
            'id',
            'company',
            'company_details',
            'department',
            'department_details',
            'location',
            'location_details',
            'name',
            'start_time',
            'end_time',
            'break_duration_minutes',
            'flexible_hours',
            'grace_period_minutes',
            'is_night_shift',
            'repeat_late_schedule',
            'is_24_hour_shift',
            'created_at',
            'updated_at'
        ]
    def get_company_details(self,obj):
        if obj.company:
            return [
                {
                    'id':com.id,
                    'name':com.name
                } for com in obj.company.all()
            ]
        return []

    def get_department_details(self,obj):
        if obj.department:
            return [
                {
                    'id':dept.id,
                    'name':dept.name
                } for dept in obj.department.all()
            ]
        return []

    def get_location_details(self,obj):
        if obj.location:
            return [
                {
                    'id':loc.id,
                    'name':loc.name
                } for loc in obj.location.all()
            ]

    def get_is_24_hour_shift(self, obj):
        return obj.is_24_hour_shift
        
    def validate(self, data):
        validated_data = super().validate(data)
        break_minutes = validated_data.get('break_duration_minutes')
        if break_minutes is not None and break_minutes < 0:
            raise serializers.ValidationError("Break duration cannot be negative")

        return validated_data

    def create(self, validated_data):
        companies = validated_data.pop('company', [])
        departments = validated_data.pop('department', [])
        locations = validated_data.pop('location', [])

        workshift = WorkShift.objects.create(**validated_data)
        workshift.company.set(companies)
        workshift.department.set(departments)
        workshift.location.set(locations)
        return workshift