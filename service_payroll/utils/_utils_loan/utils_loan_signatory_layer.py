
from ...models import LoanSignatoryLayer
from employee.models import EmployeeBasicInformation
from rest_framework.response import Response
from rest_framework import status
from ...serializers import LoanSignatoryLayerSerializer
from django.utils import timezone
from system_manager.utils.private_user_data import PrivateUserData
from business_company.models import Company
from employee.models import EmployeeBasicInformation
from business_company.serializers import CompanySerializer
from employee.serializers import EmployeeBasicInformationSerializer

class LoanSignatoryLayerUtils:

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
    
    def create_loan_signatory(self):
        try:
            data=self.request.data
            serializer=LoanSignatoryLayerSerializer(data=data)
            if serializer.is_valid():
                serializer.save()
                loan_signatory_data=serializer.data
                return loan_signatory_data
            else:
                return serializer.errors
            
        except Exception as e:
            return Response({'error':f"Error creating loan signatory : {str(e)}"},
                status=status.HTTP_400_BAD_REQUEST)
        
    def update_loan_signatory(self,_signatory_pk):
        try:
            data = self.request.data

            try:
                loan_signatory = LoanSignatoryLayer.objects.get(pk=_signatory_pk)
            except LoanSignatoryLayer.DoesNotExist:
                return {'error': 'Loan Signatory not found.'}

            serializer = LoanSignatoryLayerSerializer(loan_signatory, data=data, partial=True)

            if serializer.is_valid():
                serializer.save()
                loan_signatory_data=serializer.data  
                return loan_signatory_data
            else:
                return serializer.errors

        except Exception as e:
            return {'error': f"Error updating loan signatory: {str(e)}"}

    
    def delete_loan_signatory(self,_signatory_pk):
        try:
            loan_signatory = LoanSignatoryLayer.objects.get(pk=_signatory_pk)
            loan_signatory.delete()
            return {"message": "Loan signatory deleted successfully."}

        except LoanSignatoryLayer.DoesNotExist:
            return {"error":"Loan signatory not found."}

        except Exception as e:
            return {"error": f"Error deleting loan signatory signatory: {str(e)}"}


    def get_individual_signatory(self,_signatory_pk):
        try:
            loan_signatory = LoanSignatoryLayer.objects.get(pk=_signatory_pk)
            serializer = LoanSignatoryLayerSerializer(loan_signatory)
            return serializer.data

        except LoanSignatoryLayer.DoesNotExist:
            return {'error': 'Loan signatory not found.'}

        except Exception as e:
            return {'error': f"Error retrieving loan signatory: {str(e)}"}


    def get_all_signatory(self):
        try:
            companies= self.get_user_allowed_data(self.request)[0]
            loan_signatories = LoanSignatoryLayer.objects.filter(company__in=companies).order_by('-id')
            serializer = LoanSignatoryLayerSerializer(loan_signatories, many=True)
            return serializer.data

        except Exception as e:
            return {'error': f"Error retrieving loan signatory: {str(e)}"}