
from ..models import EncashmentSignatoryLayer
from employee.models import EmployeeBasicInformation
from rest_framework.response import Response
from rest_framework import status
from ..serializers import EncashmentSignatoryLayerSerializer
from django.utils import timezone
from system_manager.utils.private_user_data import PrivateUserData

class EncashmentSignatoryUtils:

    def __init__(self,request):
        self.request=request

    def get_user_allowed_data(self,request):
        return PrivateUserData._get_user_company_and_location(request)
    
    def create_encashment_signatory(self):
        try:
            data=self.request.data
            serializer=EncashmentSignatoryLayerSerializer(data=data)
            if serializer.is_valid():
                serializer.save()
                encashment_signatory_data=serializer.data
                return encashment_signatory_data
            else:
                return serializer.errors
            
        except Exception as e:
            return Response({'error':f"Error creating encashment signatory : {str(e)}"},
                            status=status.HTTP_400_BAD_REQUEST)
        
    def update_encashment_signatory(self, encashment_signatory_pk):
        try:
            data = self.request.data

            try:
                encashment_signatory = EncashmentSignatoryLayer.objects.get(pk=encashment_signatory_pk)
            except EncashmentSignatoryLayer.DoesNotExist:
                return {'error': 'Encashment signatory not found.'}

            serializer = EncashmentSignatoryLayerSerializer(encashment_signatory, data=data, partial=True)

            if serializer.is_valid():
                serializer.save()
                encashment_signatory_data=serializer.data  
                return encashment_signatory_data
            else:
                return serializer.errors

        except Exception as e:
            return {'error': f"Error updating encashment signatory: {str(e)}"}

    
    def delete_encashment_signatory(self, encashment_signatory_pk):
        try:
            encashment_signatory = EncashmentSignatoryLayer.objects.get(pk=encashment_signatory_pk)
            encashment_signatory.delete()
            return {"message": "Encashment signatory deleted successfully."}

        except EncashmentSignatoryLayer.DoesNotExist:
            return {"error": "Encashment signatory not found."}

        except Exception as e:
            return {"error": f"Error deleting encashment signatory: {str(e)}"}


    def get_individual_signatory(self, encashment_signatory_pk):
        try:
            encashment_signatory = EncashmentSignatoryLayer.objects.get(pk=encashment_signatory_pk)
            serializer = EncashmentSignatoryLayerSerializer(encashment_signatory)
            return serializer.data

        except EncashmentSignatoryLayer.DoesNotExist:
            return {'error': 'Encashment signatory not found.'}

        except Exception as e:
            return {'error': f"Error retrieving encashment signatory: {str(e)}"}


    def get_all_signatory(self):
        try:
            companies,locations = self.get_user_allowed_data(self.request)
            encashment_signatories = EncashmentSignatoryLayer.objects.filter(company__in=companies).order_by('-id')
            serializer = EncashmentSignatoryLayerSerializer(encashment_signatories, many=True)
            return serializer.data

        except Exception as e:
            return {'error': f"Error retrieving encashment signatories: {str(e)}"}
