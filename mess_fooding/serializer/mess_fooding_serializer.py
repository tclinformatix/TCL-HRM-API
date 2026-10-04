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
        if attrs['location'].company_id != attrs['company'].pk:
            raise serializers.ValidationError("Location does not belong to the selected company")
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
        # A partial update sends one of the two; the other is the instance's own.
        company = attrs.get('company', self.instance.company if self.instance else None)
        location = attrs.get('location', self.instance.location if self.instance else None)

        if company and location and location.company_id != company.pk:
            raise serializers.ValidationError("Location does not belong to the selected company")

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
    
