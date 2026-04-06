from system_manager.utils.private_user_data import PrivateUserData
from business_company.models import Company
from business_company.serializers import CompanySerializer
from ...serializers import SalaryAdvanceSettingsSerializer
from ...models import SalaryAdvanceSettings
from rest_framework.response import Response
from rest_framework import status

class SalaryAdvanceSettingsUtils:

    def __init__(self,request):
        self.request = request

    def get_user_allowed_data(self,request):
        return PrivateUserData._get_user_company_and_location(request)
    
    def fetch_utils(self):
        try:
            #company
            companies= PrivateUserData._get_user_company_and_location(self.request)[0]
            companies_pk = [i.pk for i in companies]
            company = Company.objects.filter(pk__in=companies_pk)

            data = {
                'companies':CompanySerializer(company,many=True).data,
            }
            return data

        except Exception as e:
            return {'error':f'Error fetching Salary Advance Settings Utils: {str(e)}'}
        
    def fetch_salary_advance_settings(self):
        try:
            companies= PrivateUserData._get_user_company_and_location(self.request)[0]
            salary_advances = SalaryAdvanceSettings.objects.filter(company__in=companies)
            return SalaryAdvanceSettingsSerializer(salary_advances,many=True).data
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
        