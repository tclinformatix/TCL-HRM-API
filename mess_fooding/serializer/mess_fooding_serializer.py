from rest_framework import serializers
from ..models import MessFooding
from business_company.serializers import (CompanyListSerializer,CompanyLocationListSerializer)

class MessFoodingListSerializer(serializers.ModelSerializer):
    company_name = serializers.CharField(source='company.name',read_only=True)
    location_name = serializers.CharField(source='location.name',read_only=True)
    
    class Meta:
        model = MessFooding
        fields = ['pk','company_name','location_name']

class MessFoodingDetailSerializer(serializers.ModelSerializer):
    company_information = serializers.SerializerMethodField()
    location_information = serializers.SerializerMethodField()

    class Meta:
        model = MessFooding
        fields = ['pk','company_information','location_information']

    def get_company_information(self,obj):
        return CompanyListSerializer(obj.company).data
    
    def get_location_information(self,obj):
        return CompanyLocationListSerializer(obj.location).data
    
class MessFoodingCreateSerializer(serializers.ModelSerializer):

    class Meta:
        model = MessFooding
        fields = ['company','location']

    def validate_company(self,value):
        if not value:
            raise serializers.ValidationError("Company is required")
        return value
    
    def validate_location(self,value):
        if not value:
            raise serializers.ValidationError("Location is required")
        return value
    
    def validate(self, attrs):
        if MessFooding.objects.filter(company=attrs['company'],location=attrs['location']).exists():
            raise serializers.ValidationError("Mess Fooding for this company and location already exists")
        return attrs
    
class MessFoodingUpdateSerializer(serializers.ModelSerializer):

    class Meta:
        model = MessFooding
        fields = ['company', 'location']

    def validate_company(self, value):
        if not value:
            raise serializers.ValidationError("Company is required")
        return value
    
    def validate_location(self, value):
        if not value:
            raise serializers.ValidationError("Location is required")
        return value

    def validate(self, attrs):
        company = attrs.get('company')
        location = attrs.get('location')

        queryset = MessFooding.objects.filter(
            company=company,
            location=location
        )
        
        if self.instance:
            queryset = queryset.exclude(pk=self.instance.pk)

        if queryset.exists():
            raise serializers.ValidationError(
                "Mess Fooding for this company and location already exists"
            )

        return attrs
    
