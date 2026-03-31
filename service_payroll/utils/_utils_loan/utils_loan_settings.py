from system_manager.utils.private_user_data import PrivateUserData
from business_company.models import Company
from business_company.serializers import CompanySerializer
from ...serializers import LoanSettingsSerializer
from ...models import LoanSettings

class LoanSettingsUtils:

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
            return {'error':f'Error fetching Loan Settings Utils: {str(e)}'}
        
    def fetch_loan_settings(self):
        try:
            companies= PrivateUserData._get_user_company_and_location(self.request)[0]
            loan_settings= LoanSettings.objects.filter(company__in=companies)
            return LoanSettingsSerializer(loan_settings,many=True).data
        except Exception as e:
            return {'error':f'Error fetching Loan Settings: {str(e)}'}

    def create_loan_settings(self):
        try:
            data = self.request.data
            serializer = LoanSettingsSerializer(data=data)
            if serializer.is_valid():
                serializer.save()
                loan_settings_data = serializer.data
                return loan_settings_data
            else:
                return serializer.errors

        except Exception as e:
            return {'error':f'Error creating loan settings: {str(e)}'}
        
    def update_loan_settings(self,loan_settings_pk):
        try:
            data = self.request.data
            instance = LoanSettings.objects.get(pk=loan_settings_pk)
            serializer = LoanSettingsSerializer(instance=instance,data=data, partial=True)
            if serializer.is_valid():
                serializer.save()
                return dict(serializer.data)  
            else:
                return {'error': serializer.errors}      
        except LoanSettings.DoesNotExist:
            return {'error': 'Loan Settings not found'}
        except Exception as e:
            return {'error': f'Error updating loan settings: {str(e)}'}
        
    def delete_loan_settings(self,loan_settings_pk):
        try:
            instance = LoanSettings.objects.get(pk=loan_settings_pk)
            instance.delete()
            return {'id':f'id:{loan_settings_pk} deleted'}
        except Exception as e:
            return {'error':f'Error deleting loan settings: {str(e)}'}
        