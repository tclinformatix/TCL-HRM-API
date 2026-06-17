
from ...models import SalaryAdvanceSignatoryLayer
from employee.models import EmployeeBasicInformation
from rest_framework.response import Response
from rest_framework import status
from ...serializers import SalaryAdvanceSignatoryLayerSerializer
from django.utils import timezone
from system_manager.utils.private_user_data import PrivateUserData
from business_company.models import Company
from employee.models import EmployeeBasicInformation
from business_company.serializers import CompanySerializer
from employee.serializers import EmployeeBasicInformationSerializer

class SalaryAdvanceSignatoryLayerUtils:

    def __init__(self,request):
        self.request=request

    def get_user_allowed_data(self,request):
        return PrivateUserData._get_user_company_and_location(request)
    
    def fetch_utils(self):
        try:
            companies = PrivateUserData._get_user_company_and_location(self.request)[0]
            companies_pk = [i.pk for i in companies]
            company = Company.objects.filter(pk__in=companies_pk)
            employee = EmployeeBasicInformation.objects.filter(employee_company__in=companies)

            data = {
                'companies':CompanySerializer(company,many=True).data,
                'employees': EmployeeBasicInformationSerializer(employee,many=True).data
            }
            return data
        except Exception as e:
            return {'error':f'Error fetching utils: {e}'}
    
    def create_salary_advance_signatory(self):
        try:
            data=self.request.data
            serializer=SalaryAdvanceSignatoryLayerSerializer(data=data)
            if serializer.is_valid():
                serializer.save()
                salary_advance_signatory_data=serializer.data
                return salary_advance_signatory_data
            else:
                return serializer.errors
            
        except Exception as e:
            return Response({'error':f"Error creating salary advance signatory : {str(e)}"},
                status=status.HTTP_400_BAD_REQUEST)
        
    def update_salary_advance_signatory(self,_signatory_pk):
        try:
            data = self.request.data

            try:
                salary_advance_signatory = SalaryAdvanceSignatoryLayer.objects.get(pk=_signatory_pk)
            except SalaryAdvanceSignatoryLayer.DoesNotExist:
                return {'error': 'Salary Advance Signatory not found.'}

            serializer = SalaryAdvanceSignatoryLayerSerializer(salary_advance_signatory, data=data, partial=True)

            if serializer.is_valid():
                serializer.save()
                salary_advance_signatory_data=serializer.data  
                return salary_advance_signatory_data
            else:
                return serializer.errors

        except Exception as e:
            return {'error': f"Error updating salary advance signatory: {str(e)}"}

    
    def delete_salary_advance_signatory(self,_signatory_pk):
        try:
            salary_advance_signatory = SalaryAdvanceSignatoryLayer.objects.get(pk=_signatory_pk)
            salary_advance_signatory.delete()
            return {"message": "Salary Advance signatory deleted successfully."}

        except SalaryAdvanceSignatoryLayer.DoesNotExist:
            return {"error":"Salary Advance signatory not found."}

        except Exception as e:
            return {"error": f"Error deleting salary advance signatory signatory: {str(e)}"}


    def get_individual_signatory(self,_signatory_pk):
        try:
            salary_advance_signatory = SalaryAdvanceSignatoryLayer.objects.get(pk=_signatory_pk)
            serializer = SalaryAdvanceSignatoryLayerSerializer(salary_advance_signatory)
            return serializer.data

        except SalaryAdvanceSignatoryLayer.DoesNotExist:
            return {'error': 'Salary Advance signatory not found.'}

        except Exception as e:
            return {'error': f"Error retrieving salary advance signatory: {str(e)}"}


    def get_all_signatory(self):
        try:
            companies= self.get_user_allowed_data(self.request)[0]
            salary_advance_signatories = SalaryAdvanceSignatoryLayer.objects.filter(company__in=companies).order_by('-id')
            serializer = SalaryAdvanceSignatoryLayerSerializer(salary_advance_signatories, many=True)
            return serializer.data

        except Exception as e:
            return {'error': f"Error retrieving salary advance signatory: {str(e)}"}