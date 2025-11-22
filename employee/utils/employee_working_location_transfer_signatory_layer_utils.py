
from ..models import EmployeeWorkingLocationTransferSignatoryLayer
from employee.models import EmployeeBasicInformation
from rest_framework.response import Response
from rest_framework import status
from ..serializers import EmployeeWorkingLocationTransferSignatoryLayerSerializer
from django.utils import timezone
from system_manager.utils import PrivateUserData

class EmployeeWorkingLocationTransferSignatoryLayerUtils:

    def __init__(self,request):
        self.request=request

    def get_user_allowed_data(self,request):
        return PrivateUserData._get_user_company_and_location(request)
    
    def create_employee_working_location_transfer_signatory(self):
        try:
            data=self.request.data
            serializer=EmployeeWorkingLocationTransferSignatoryLayerSerializer(data=data)
            if serializer.is_valid():
                serializer.save()
                employee_working_location_transfer_signatory_data=serializer.data
                return employee_working_location_transfer_signatory_data
            else:
                return serializer.errors
            
        except Exception as e:
            return Response({'error':f"Error creating employee working location transfer signatory : {str(e)}"},
                status=status.HTTP_400_BAD_REQUEST)
        
    def update_employee_working_location_transfer_signatory(self,_signatory_pk):
        try:
            data = self.request.data

            try:
                employee_working_location_transfer_signatory = EmployeeWorkingLocationTransferSignatoryLayer.objects.get(pk=_signatory_pk)
            except EmployeeWorkingLocationTransferSignatoryLayer.DoesNotExist:
                return {'error': 'Employee Working Location Transfer Signatory not found.'}

            serializer = EmployeeWorkingLocationTransferSignatoryLayerSerializer(employee_working_location_transfer_signatory, data=data, partial=True)

            if serializer.is_valid():
                serializer.save()
                employee_working_location_transfer_signatory_data=serializer.data  
                return employee_working_location_transfer_signatory_data
            else:
                return serializer.errors

        except Exception as e:
            return {'error': f"Error updating employee working location transfer signatory: {str(e)}"}

    
    def delete_employee_working_location_transfer_signatory(self,_signatory_pk):
        try:
            employee_working_location_transfer_signatory = EmployeeWorkingLocationTransferSignatoryLayer.objects.get(pk=_signatory_pk)
            employee_working_location_transfer_signatory.delete()
            return {"message": "Employee Working Location Transfer signatory deleted successfully."}

        except EmployeeWorkingLocationTransferSignatoryLayer.DoesNotExist:
            return {"error":"Employee Working Location Transfer signatory not found."}

        except Exception as e:
            return {"error": f"Error deleting encashment Employee Working Location Transfer signatory: {str(e)}"}


    def get_individual_signatory(self,_signatory_pk):
        try:
            employee_working_location_transfer_signatory = EmployeeWorkingLocationTransferSignatoryLayer.objects.get(pk=_signatory_pk)
            serializer = EmployeeWorkingLocationTransferSignatoryLayerSerializer(employee_working_location_transfer_signatory)
            return serializer.data

        except EmployeeWorkingLocationTransferSignatoryLayer.DoesNotExist:
            return {'error': 'Employee Working Location Transfer signatory not found.'}

        except Exception as e:
            return {'error': f"Error retrieving Employee Working Location Transfer signatory: {str(e)}"}


    def get_all_signatory(self):
        try:
            companies,locations = self.get_user_allowed_data(self.request)
            employee_working_location_transfer_signatories = EmployeeWorkingLocationTransferSignatoryLayer.objects.filter(company__in=companies).order_by('-id')
            serializer = EmployeeWorkingLocationTransferSignatoryLayerSerializer(employee_working_location_transfer_signatories, many=True)
            return serializer.data

        except Exception as e:
            return {'error': f"Error retrieving Employee Working Location Transfer signatory: {str(e)}"}
