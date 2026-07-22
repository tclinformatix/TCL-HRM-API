
from ...models import SalaryAdvanceSignatoryLayer
from rest_framework.response import Response
from rest_framework import status
from ...serializers import SalaryAdvanceSignatoryLayerSerializer
from system_manager.utils.private_user_data import PrivateUserData
from business_company.serializers import CompanyListSerializer
from system_manager.utils.metadata_builder import MetadataBuilder
from system_manager.utils.pagination import Pagination
from rest_framework.exceptions import ValidationError

class SalaryAdvanceSignatoryLayerUtils:

    def __init__(self,request):
        self.request=request

    def get_user_allowed_data(self,request):
        return PrivateUserData._get_user_company_and_location(request)
    
    def fetch_utils(self):
        builder = MetadataBuilder(self.request)
        static = self.request.query_params.get("static","false")
        employee = self.request.query_params.get("employee","false")

        if static == "true":
            companies = PrivateUserData._get_user_company_and_location(self.request)[0]
            builder.add_serializer("companies",companies,CompanyListSerializer)
        if employee == "true":
            builder.add_employee()

        return builder.build()
    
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
            company_id = self.request.query_params.get('company_id')
            if not company_id:
                raise ValidationError("Company ID is required")
            qs = SalaryAdvanceSignatoryLayer.objects.filter(company__id=company_id).order_by('-id')
            paginator = Pagination()
            page = paginator.paginate_queryset(qs, self.request)
            serializer = SalaryAdvanceSignatoryLayerSerializer(page, many=True)
            data = paginator.get_paginated_response(serializer.data)
            return data
        except Exception as e:
            return {'error': f"Error retrieving salary advance signatory: {str(e)}"}