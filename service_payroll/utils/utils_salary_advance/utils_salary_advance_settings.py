from system_manager.utils.private_user_data import PrivateUserData
from ...serializers import SalaryAdvanceSettingsSerializer
from ...models import SalaryAdvanceSettings
from system_manager.utils.metadata_builder import MetadataBuilder
from business_company.serializers import CompanyListSerializer
from system_manager.utils.pagination import Pagination
from rest_framework.exceptions import ValidationError

class SalaryAdvanceSettingsUtils:

    def __init__(self,request):
        self.request = request

    def get_user_allowed_data(self,request):
        return PrivateUserData._get_user_company_and_location(request)
    
    def fetch_utils(self):
        builder = MetadataBuilder(self.request)
        static = self.request.query_params.get("static","false")
        if static == "true":
            companies = PrivateUserData._get_user_company_and_location(self.request)[0]
            builder.add_serializer("companies",companies,CompanyListSerializer)

        return builder.build()
        
    def fetch_salary_advance_settings(self):
        try:
            company_id = self.request.query_params.get('company_id')
            if not company_id:
                raise ValidationError("Company ID is required")
            qs = SalaryAdvanceSettings.objects.filter(company__id=company_id)
            paginator = Pagination()
            page = paginator.paginate_queryset(qs, self.request)
            serializer = SalaryAdvanceSettingsSerializer(page,many=True)
            data = paginator.get_paginated_response(serializer.data)
            return data
        except Exception as e:
            return {'error':f'Error fetching Salary Advance Settings: {str(e)}'}

    def create_salary_advance_settings(self):
        try:
            data = self.request.data
            serializer = SalaryAdvanceSettingsSerializer(data=data)
            if serializer.is_valid():
                serializer.save()
                salary_advance_settings_data = serializer.data
                return salary_advance_settings_data
            else:
                return serializer.errors

        except Exception as e:
            return {'error':f'Error creating salary advance settings: {str(e)}'}
        
    def update_salary_advance_settings(self, salary_advance_settings_pk):
        try:
            data = self.request.data
            instance = SalaryAdvanceSettings.objects.get(pk=salary_advance_settings_pk)
            serializer = SalaryAdvanceSettingsSerializer(instance=instance,data=data, partial=True)
            if serializer.is_valid():
                serializer.save()
                return dict(serializer.data)  
            else:
                return {'error': serializer.errors}      
        except SalaryAdvanceSettings.DoesNotExist:
            return {'error': 'Salary Advance Settings not found'}
        except Exception as e:
            return {'error': f'Error updating salary advance settings: {str(e)}'}
        
    def delete_salary_advance_settings(self,salary_advance_settings_pk):
        try:
            instance = SalaryAdvanceSettings.objects.get(pk=salary_advance_settings_pk)
            instance.delete()
            return {'id':f'id:{salary_advance_settings_pk} deleted'}
        except Exception as e:
            return {'error':f'Error deleting salary advance settings: {str(e)}'}
        